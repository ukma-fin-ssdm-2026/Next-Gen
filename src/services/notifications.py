"""Сповіщення про нові повідомлення чату (email і Telegram) та їх налаштування.

Рішення «кого сповіщати» приймається синхронно в межах запиту (читання
користувача й ліміт у БД), а мережеві відправки йдуть у фоновому пулі, щоб
повільний SMTP чи Telegram не затримували чат. Текст повідомлення чату у
сповіщення не потрапляє: лише ім'я відправника й посилання.
"""

import hashlib
import hmac
import logging
import secrets
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID, uuid5

from src.config import NotificationSettings
from src.domain.exceptions import ProfileNotFoundError
from src.domain.notifications import (
    ContactRequiredError,
    InvalidLinkTokenError,
    TelegramAlreadyLinkedError,
    TelegramNotConfiguredError,
)
from src.domain.users import CurrentUser, User, utc_now
from src.repositories.notification_throttle import NotificationThrottle
from src.repositories.telegram_links import TelegramLinkRepository
from src.repositories.users import UserRepository

logger = logging.getLogger(__name__)

_pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="notify")

# Простір імен для ключів ліміту службових сповіщень (рядок throttle без FK на розмову).
_ALERT_NAMESPACE = UUID("6f1f5f0e-0b57-4d8a-9c3e-3c1b8a2f4d10")
LINK_TOKEN_TTL_SECONDS = 600
_START_COMMAND = "/start"
DEV_BOT_USERNAME = "dev_fake_bot"
# Лише для DEV_FAKE_NOTIFICATIONS: хто свідомо відключив фейковий Telegram.
_dev_unlinked: set[UUID] = set()


def submit_in_background(job: Callable[[], object]) -> None:
    """Відкладає мережеву відправку; збій не повертається до запиту."""
    _pool.submit(job)


class EmailChannel(Protocol):
    def send(self, to_address: str, subject: str, body: str) -> bool: ...


class TelegramChannel(Protocol):
    def send(
        self,
        telegram_id: int,
        text: str,
        buttons: list[list[tuple[str, str]]] | None = None,
    ) -> bool: ...


class AlertNotifier(Protocol):
    """Службові Telegram-сповіщення: рішення модератора, черга, скарги (FR-023)."""

    def notify_admins(
        self, kind: str, text: str, path: str, button: str, key: str = ""
    ) -> int: ...

    def notify_user(
        self, user_id: UUID, kind: str, key: str, text: str, path: str, button: str
    ) -> bool: ...


class NotificationService:
    """Сповіщає одержувача про нове повідомлення і керує його налаштуваннями."""

    def __init__(
        self,
        users: UserRepository,
        throttle: NotificationThrottle,
        links: TelegramLinkRepository,
        settings: NotificationSettings,
        email: EmailChannel | None = None,
        telegram: TelegramChannel | None = None,
        dispatch: Callable[[Callable[[], object]], None] = submit_in_background,
        clock: Callable[[], datetime] = utc_now,
        unread_counter: Callable[[UUID], int] | None = None,
    ) -> None:
        self._unread_counter = unread_counter
        self._users = users
        self._throttle = throttle
        self._links = links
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
            self._queue_telegram(
                recipient.telegram_id,
                sender.display_name,
                link,
                self._unread_for(recipient_id),
            )
        return True

    # -- службові сповіщення (модерація, скарги; FR-023) ----------------------

    def notify_admins(
        self, kind: str, text: str, path: str, button: str, key: str = ""
    ) -> int:
        """Сповіщає в Telegram усіх адміністраторів із підключеним ботом.

        `kind` (+ необов'язковий `key`) задає ключ ліміту: однотипні сповіщення
        не частіше, ніж раз на `admin_alert_interval_seconds`, щоб потік скарг
        не засипав адміністраторів. Повертає кількість поставлених відправок.
        Збій сповіщення ніколи не повертається до запиту, що його викликав.
        """
        try:
            return sum(
                self._alert_user(admin, kind, key, text, path, button)
                for admin in self._users.list_admins()
            )
        except Exception:  # noqa: BLE001 - сповіщення не має ламати основну дію
            logger.exception("Не вдалося сповістити адміністраторів: %s", kind)
            return 0

    def notify_user(
        self, user_id: UUID, kind: str, key: str, text: str, path: str, button: str
    ) -> bool:
        """Одне службове Telegram-сповіщення користувачу (наприклад, рішення модератора)."""
        try:
            user = self._users.get_by_id(user_id)
            if user is None:
                return False
            return bool(self._alert_user(user, kind, key, text, path, button))
        except Exception:  # noqa: BLE001
            logger.exception("Не вдалося сповістити користувача: %s", kind)
            return False

    def _alert_user(
        self, user: User, kind: str, key: str, text: str, path: str, button: str
    ) -> int:
        channel = self._telegram
        if (
            channel is None
            or user.is_blocked
            or not user.notify_telegram
            or user.telegram_id is None
        ):
            return 0
        interval = timedelta(seconds=self._settings.admin_alert_interval_seconds)
        slot = uuid5(_ALERT_NAMESPACE, f"{kind}:{key}")
        if not self._throttle.try_acquire(user.user_id, slot, self._clock(), interval):
            return 0
        link = f"{self._settings.app_url}{path}"
        telegram_id = user.telegram_id
        if link.startswith("https://"):
            buttons: list[list[tuple[str, str]]] | None = [[(button, link)]]
            body = text
        else:
            # Telegram приймає в кнопках лише https; локально посилання йде в тексті.
            buttons = None
            body = f"{text}\n{link}"
        self._dispatch(lambda: channel.send(telegram_id, body, buttons))
        return 1

    def _unread_for(self, user_id: UUID) -> int | None:
        """Кількість непрочитаних; збій підрахунку не має псувати сповіщення."""
        if self._unread_counter is None:
            return None
        try:
            return self._unread_counter(user_id)
        except Exception:  # noqa: BLE001 - кнопка лічильника необов'язкова
            logger.exception("Не вдалося порахувати непрочитані")
            return None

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

    def _queue_telegram(
        self, telegram_id: int, sender_name: str, link: str, unread: int | None
    ) -> None:
        channel = self._telegram
        text = f"💬 Нове повідомлення від {sender_name}"
        base = self._settings.app_url
        if link.startswith("https://"):
            buttons = [[("Відкрити розмову", link)]]
            if unread:
                buttons.append([(f"📩 Непрочитаних: {unread}", f"{base}/messages")])
        else:
            # Telegram приймає в кнопках лише https; локально — посилання в тексті.
            buttons = None
            text = f"{text}\n{link}"
        self._dispatch(lambda: channel.send(telegram_id, text, buttons))

    # -- налаштування ---------------------------------------------------------

    def _get(self, user_id: UUID) -> User:
        user = self._users.get_by_id(user_id)
        if user is None:
            raise ProfileNotFoundError("Профіль користувача не знайдено")
        return user

    def get_user(self, actor: CurrentUser) -> User:
        user = self._get(actor.user_id)
        if (
            self._settings.dev_fake
            and user.telegram_id is None
            and user.user_id not in _dev_unlinked
        ):
            user = self._dev_link(user)
        return user

    def _dev_link(self, user: User) -> User:
        """Локально «підключає» тестовий Telegram без бота."""
        handle = "".join(c for c in user.email.split("@")[0].lower() if c.isalnum())
        user.telegram_id = 9_000_000_000 + user.user_id.int % 1_000_000_000
        user.telegram_username = f"dev_{handle}"[:32]
        user.telegram_linked_at = self._clock()
        return self._users.save(user)

    @property
    def telegram_available(self) -> bool:
        return self._settings.telegram_enabled

    @property
    def email_available(self) -> bool:
        return self._settings.email_enabled

    @property
    def bot_username(self) -> str | None:
        if self._settings.dev_fake:
            return self._settings.telegram_bot_username or DEV_BOT_USERNAME
        return self._settings.telegram_bot_username or None

    def update_preferences(
        self,
        actor: CurrentUser,
        *,
        notify_email: bool | None = None,
        notify_telegram: bool | None = None,
        telegram_contact_hidden: bool | None = None,
        email_contact_hidden: bool | None = None,
        phone_contact_hidden: bool | None = None,
        location_contact_hidden: bool | None = None,
    ) -> User:
        user = self._get(actor.user_id)
        if notify_email is not None:
            user.notify_email = notify_email
        if notify_telegram is not None:
            user.notify_telegram = notify_telegram
        before = (user.telegram_contact_hidden, user.email_contact_hidden)
        if telegram_contact_hidden is not None:
            user.telegram_contact_hidden = telegram_contact_hidden
        if email_contact_hidden is not None:
            user.email_contact_hidden = email_contact_hidden
        if user.email_contact_hidden and user.public_telegram_handle() is None:
            user.telegram_contact_hidden, user.email_contact_hidden = before
            raise ContactRequiredError(
                "Має лишатися хоча б один контакт: пошта або Telegram"
            )
        if phone_contact_hidden is not None:
            user.phone_contact_hidden = phone_contact_hidden
        if location_contact_hidden is not None:
            user.location_contact_hidden = location_contact_hidden
        return self._users.save(user)

    @staticmethod
    def _hash_token(token: str) -> str:
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def start_telegram_link(self, actor: CurrentUser) -> tuple[str, int]:
        """Видає одноразове посилання на бота; повертає (url, секунди життя)."""
        if not self._settings.telegram_enabled:
            raise TelegramNotConfiguredError("Telegram-бот не налаштовано")
        user = self._get(actor.user_id)
        if self._settings.dev_fake:
            _dev_unlinked.discard(user.user_id)
            self._dev_link(user)
            return f"https://t.me/{DEV_BOT_USERNAME}", LINK_TOKEN_TTL_SECONDS
        token = secrets.token_urlsafe(24)
        now = self._clock()
        self._links.issue(
            user.user_id,
            self._hash_token(token),
            now + timedelta(seconds=LINK_TOKEN_TTL_SECONDS),
            now,
        )
        url = f"https://t.me/{self._settings.telegram_bot_username}?start={token}"
        return url, LINK_TOKEN_TTL_SECONDS

    def complete_telegram_link(
        self, token: str, telegram_id: int, username: str | None
    ) -> User:
        """Прив'язує Telegram до власника токена; токен діє один раз."""
        user_id = self._links.consume(self._hash_token(token), self._clock())
        if user_id is None:
            raise InvalidLinkTokenError("Посилання недійсне або застаріло")
        other = self._users.get_by_telegram_id(telegram_id)
        if other is not None and other.user_id != user_id:
            raise TelegramAlreadyLinkedError(
                "Цей Telegram уже прив'язано до іншого акаунта"
            )
        user = self._get(user_id)
        user.telegram_id = telegram_id
        user.telegram_username = username or None
        user.telegram_linked_at = self._clock()
        return self._users.save(user)

    def webhook_secret_matches(self, received: str | None) -> bool:
        expected = self._settings.telegram_webhook_secret
        return bool(expected and received) and hmac.compare_digest(
            expected, received or ""
        )

    def handle_bot_update(self, update: dict) -> None:
        """Обробляє оновлення бота: `/start <токен>` прив'язує акаунт."""
        message = update.get("message")
        if not isinstance(message, dict):
            return
        chat, sender = message.get("chat"), message.get("from")
        text = message.get("text")
        if not (isinstance(chat, dict) and isinstance(sender, dict)):
            return
        if chat.get("type") != "private" or not isinstance(text, str):
            return
        telegram_id = sender.get("id")
        if not isinstance(telegram_id, int) or chat.get("id") != telegram_id:
            return
        parts = text.split()
        if not parts or parts[0].split("@")[0] != _START_COMMAND:
            return
        if len(parts) < 2:
            self._reply(
                telegram_id,
                "Щоб підключити сповіщення, відкрийте профіль на сайті Барахолки "
                "й натисніть «Підключити Telegram».",
            )
            return
        username = sender.get("username")
        try:
            self.complete_telegram_link(
                parts[1],
                telegram_id,
                username if isinstance(username, str) else None,
            )
        except InvalidLinkTokenError:
            self._reply(
                telegram_id,
                "Посилання застаріло або вже використане. Створіть нове в профілі.",
            )
        except TelegramAlreadyLinkedError:
            self._reply(
                telegram_id, "Цей Telegram уже підключено до іншого акаунта Барахолки."
            )
        else:
            self._reply(
                telegram_id,
                "Готово ✅ Telegram підключено до Барахолки НаУКМА. Повідомлення "
                "про нові листування приходитимуть сюди.",
            )

    def _reply(self, telegram_id: int, text: str) -> None:
        channel = self._telegram
        if channel is not None:
            self._dispatch(lambda: channel.send(telegram_id, text))

    def unlink_telegram(self, actor: CurrentUser) -> User:
        user = self._get(actor.user_id)
        user.telegram_id = None
        user.telegram_username = None
        user.telegram_linked_at = None
        user.telegram_contact_hidden = False
        user.email_contact_hidden = False
        if self._settings.dev_fake:
            _dev_unlinked.add(user.user_id)
        return self._users.save(user)
