"""Сповіщення про нові повідомлення чату (email і Telegram) та їх налаштування.

Рішення «кого сповіщати» приймається синхронно в межах запиту (читання
користувача й ліміт у БД), а мережеві відправки йдуть у фоновому пулі, щоб
повільний SMTP чи Telegram не затримували чат. Текст повідомлення чату у
сповіщення не потрапляє: лише ім'я відправника й посилання.
"""

import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from src.config import NotificationSettings
from src.domain.exceptions import ProfileNotFoundError
from src.domain.notifications import (
    InvalidTelegramLoginError,
    TelegramAlreadyLinkedError,
    TelegramNotConfiguredError,
)
from src.domain.users import CurrentUser, User, utc_now
from src.integrations.telegram import verify_login
from src.repositories.notification_throttle import NotificationThrottle
from src.repositories.users import UserRepository

logger = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notify")


def submit_in_background(job: Callable[[], object]) -> None:
    """Відкладає мережеву відправку; збій не повертається до запиту."""
    _pool.submit(job)


class EmailChannel(Protocol):
    def send(self, to_address: str, subject: str, body: str) -> bool: ...


class TelegramChannel(Protocol):
    def send(self, telegram_id: int, text: str) -> bool: ...


class NotificationService:
    """Сповіщає одержувача про нове повідомлення і керує його налаштуваннями."""

    def __init__(
        self,
        users: UserRepository,
        throttle: NotificationThrottle,
        settings: NotificationSettings,
        email: EmailChannel | None = None,
        telegram: TelegramChannel | None = None,
        dispatch: Callable[[Callable[[], object]], None] = submit_in_background,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._users = users
        self._throttle = throttle
        self._settings = settings
        self._email = email if settings.email_enabled else None
        self._telegram = telegram if settings.telegram_enabled else None
        self._dispatch = dispatch
        self._clock = clock

    # -- сповіщення -----------------------------------------------------------

    def notify_new_message(
        self, sender: CurrentUser, recipient_id: UUID, conversation_id: UUID
    ) -> bool:
        """Ставить відправки в чергу; повертає True, якщо хоч один канал спрацював."""
        if recipient_id == sender.user_id:
            return False
        recipient = self._users.get_by_id(recipient_id)
        if recipient is None or recipient.is_blocked:
            return False
        want_email = self._email is not None and recipient.notify_email
        want_telegram = (
            self._telegram is not None
            and recipient.notify_telegram
            and recipient.telegram_id is not None
        )
        if not (want_email or want_telegram):
            return False
        interval = timedelta(seconds=self._settings.min_interval_seconds)
        if not self._throttle.try_acquire(
            recipient_id, conversation_id, self._clock(), interval
        ):
            return False
        link = f"{self._settings.app_url}/messages/{conversation_id}"
        if want_email and self._email is not None:
            self._queue_email(recipient.email, sender.display_name, link)
        if want_telegram and self._telegram is not None and recipient.telegram_id:
            self._queue_telegram(recipient.telegram_id, sender.display_name, link)
        return True

    def _queue_email(self, address: str, sender_name: str, link: str) -> None:
        channel = self._email
        subject = "Нове повідомлення у Барахолці НаУКМА"
        body = (
            f"{sender_name} написав(ла) вам у Барахолці НаУКМА.\n\n"
            f"Відкрити розмову: {link}\n\n"
            "Лист надсилається не частіше одного разу на розмову за кілька "
            "хвилин. Вимкнути сповіщення можна в налаштуваннях профілю."
        )
        self._dispatch(lambda: channel.send(address, subject, body))

    def _queue_telegram(self, telegram_id: int, sender_name: str, link: str) -> None:
        channel = self._telegram
        text = f"💬 Нове повідомлення від {sender_name} у Барахолці НаУКМА\n{link}"
        self._dispatch(lambda: channel.send(telegram_id, text))

    # -- налаштування ---------------------------------------------------------

    def _get(self, user_id: UUID) -> User:
        user = self._users.get_by_id(user_id)
        if user is None:
            raise ProfileNotFoundError("Профіль користувача не знайдено")
        return user

    def get_user(self, actor: CurrentUser) -> User:
        return self._get(actor.user_id)

    @property
    def telegram_available(self) -> bool:
        return self._settings.telegram_enabled

    @property
    def email_available(self) -> bool:
        return self._settings.email_enabled

    @property
    def bot_username(self) -> str | None:
        return self._settings.telegram_bot_username or None

    def update_preferences(
        self,
        actor: CurrentUser,
        *,
        notify_email: bool | None = None,
        notify_telegram: bool | None = None,
        telegram_contact_hidden: bool | None = None,
    ) -> User:
        user = self._get(actor.user_id)
        if notify_email is not None:
            user.notify_email = notify_email
        if notify_telegram is not None:
            user.notify_telegram = notify_telegram
        if telegram_contact_hidden is not None:
            user.telegram_contact_hidden = telegram_contact_hidden
        return self._users.save(user)

    def link_telegram(self, actor: CurrentUser, login_data: dict[str, object]) -> User:
        """Прив'язує Telegram після перевірки підпису Login Widget."""
        if not self._settings.telegram_enabled:
            raise TelegramNotConfiguredError("Telegram-бот не налаштовано")
        identity = verify_login(
            login_data, self._settings.telegram_bot_token, now=self._clock()
        )
        other = self._users.get_by_telegram_id(identity.telegram_id)
        if other is not None and other.user_id != actor.user_id:
            raise TelegramAlreadyLinkedError(
                "Цей Telegram уже прив'язано до іншого акаунта"
            )
        user = self._get(actor.user_id)
        user.telegram_id = identity.telegram_id
        user.telegram_username = identity.username
        user.telegram_linked_at = self._clock()
        return self._users.save(user)

    def unlink_telegram(self, actor: CurrentUser) -> User:
        user = self._get(actor.user_id)
        user.telegram_id = None
        user.telegram_username = None
        user.telegram_linked_at = None
        user.telegram_contact_hidden = False
        return self._users.save(user)


__all__ = ["NotificationService", "InvalidTelegramLoginError"]
