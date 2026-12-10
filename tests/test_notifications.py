"""Тести сповіщень про нові повідомлення, Telegram-прив'язки й контакту.

Покривають: підпис Telegram Login, вибір каналів і налаштування, ліміт частоти,
приховування Telegram у контакті продавця, хук чату та HTTP-ендпоінти.
"""

import hashlib
import hmac
from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.deps import get_notification_service
from src.api.main import app
from src.config import ConfigurationError, NotificationSettings
from src.domain.exceptions import ListingUnauthorizedError
from src.domain.listings import SEED_LISTING_ID, SEED_OWNER_ID
from src.domain.notifications import (
    InvalidTelegramLoginError,
    TelegramAlreadyLinkedError,
    TelegramNotConfiguredError,
)
from src.domain.users import CurrentUser, User, UserRole
from src.integrations.telegram import verify_login
from src.repositories.notification_throttle import InMemoryNotificationThrottle
from src.repositories.users import InMemoryUserRepository
from src.services.contacts import SellerContactService
from src.services.notifications import NotificationService
from tests.test_conversations import T0, _Chat

BOT_TOKEN = "123456:TEST-TOKEN"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

BOTH = NotificationSettings(
    smtp_host="smtp.test",
    smtp_from="no-reply@test",
    telegram_bot_token=BOT_TOKEN,
    telegram_bot_username="baraholka_test_bot",
    min_interval_seconds=600,
    app_url="https://baraholka.test",
)


def signed(fields: dict, token: str = BOT_TOKEN) -> dict:
    """Підписує поля так, як це робить Telegram Login Widget."""
    check = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    key = hashlib.sha256(token.encode()).digest()
    digest = hmac.new(key, check.encode(), hashlib.sha256).hexdigest()
    return {**fields, "hash": digest}


def login_fields(telegram_id: int = 777, username: str | None = "student") -> dict:
    fields: dict = {
        "id": telegram_id,
        "first_name": "Студент",
        "auth_date": int(NOW.timestamp()),
    }
    if username:
        fields["username"] = username
    return fields


class _Sent:
    """Збирає відправки замість мережі; dispatch виконується одразу."""

    def __init__(self) -> None:
        self.emails: list[tuple[str, str, str]] = []
        self.telegrams: list[tuple[int, str]] = []

    def send_email(self, to_address: str, subject: str, body: str) -> bool:
        self.emails.append((to_address, subject, body))
        return True

    def send_telegram(self, telegram_id: int, text: str) -> bool:
        self.telegrams.append((telegram_id, text))
        return True


class _EmailChannel:
    def __init__(self, sent: _Sent) -> None:
        self._sent = sent

    def send(self, to_address: str, subject: str, body: str) -> bool:
        return self._sent.send_email(to_address, subject, body)


class _TelegramChannel:
    def __init__(self, sent: _Sent) -> None:
        self._sent = sent

    def send(self, telegram_id: int, text: str) -> bool:
        return self._sent.send_telegram(telegram_id, text)


def make_user(**overrides) -> User:
    fields = {"display_name": "Отримувач", "notify_email": True, **overrides}
    return User(
        tenant_id=uuid4(),
        entra_object_id=uuid4(),
        email=f"{uuid4().hex[:8]}@ukma.edu.ua",
        **fields,
    )


def current(user: User) -> CurrentUser:
    return CurrentUser(
        user_id=user.user_id,
        tenant_id=user.tenant_id,
        entra_object_id=user.entra_object_id,
        email=user.email,
        display_name=user.display_name,
        role=UserRole.USER,
    )


class _Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def make_service(
    users: InMemoryUserRepository,
    sent: _Sent,
    settings: NotificationSettings = BOTH,
    clock: _Clock | None = None,
) -> NotificationService:
    return NotificationService(
        users,
        InMemoryNotificationThrottle(),
        settings,
        email=_EmailChannel(sent),
        telegram=_TelegramChannel(sent),
        dispatch=lambda job: job(),
        clock=clock or _Clock(),
    )


# -- підпис Telegram Login ----------------------------------------------------


def test_telegram_login_valid_signature_is_accepted() -> None:
    """[FR-014] [SEC-001] Підписані Telegram дані дають ідентичність користувача."""
    identity = verify_login(signed(login_fields()), BOT_TOKEN, now=NOW)
    assert identity.telegram_id == 777
    assert identity.username == "student"


def test_telegram_login_without_username_is_accepted() -> None:
    """[FR-014] Акаунт без username прив'язується, але handle немає."""
    identity = verify_login(signed(login_fields(username=None)), BOT_TOKEN, now=NOW)
    assert identity.username is None


@pytest.mark.parametrize(
    "mutate",
    [
        lambda data: {**data, "id": 778},
        lambda data: {**data, "username": "hacker"},
        lambda data: {k: v for k, v in data.items() if k != "hash"},
        lambda data: {**data, "hash": "0" * 64},
    ],
    ids=["changed-id", "changed-username", "no-hash", "wrong-hash"],
)
def test_telegram_login_tampering_is_rejected(mutate) -> None:
    """[FR-014] [SEC-001] Змінені або непідписані дані відхиляються."""
    with pytest.raises(InvalidTelegramLoginError):
        verify_login(mutate(signed(login_fields())), BOT_TOKEN, now=NOW)


def test_telegram_login_with_other_bot_token_is_rejected() -> None:
    """[FR-014] [SEC-001] Підпис чужого бота не приймається."""
    with pytest.raises(InvalidTelegramLoginError):
        verify_login(signed(login_fields(), "999:OTHER"), BOT_TOKEN, now=NOW)


def test_telegram_login_expires_after_a_day() -> None:
    """[FR-014] [SEC-001] Застарілі дані входу (понад добу) відхиляються."""
    data = signed(login_fields())
    with pytest.raises(InvalidTelegramLoginError):
        verify_login(data, BOT_TOKEN, now=NOW + timedelta(days=1, seconds=1))
    verify_login(data, BOT_TOKEN, now=NOW + timedelta(hours=23))


# -- налаштування з середовища ------------------------------------------------


def test_settings_channels_are_off_without_configuration(monkeypatch) -> None:
    """[FR-022] Без SMTP_*/TELEGRAM_* відповідні канали вимкнені."""
    for name in ("SMTP_HOST", "SMTP_FROM", "TELEGRAM_BOT_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    settings = NotificationSettings.from_env()
    assert not settings.email_enabled
    assert not settings.telegram_enabled
    assert settings.min_interval_seconds == 600


def test_settings_read_env_and_validate(monkeypatch) -> None:
    """[FR-022] Змінні середовища читаються, некоректні значення зупиняють запуск."""
    monkeypatch.setenv("SMTP_HOST", "smtp.example.com")
    monkeypatch.setenv("SMTP_FROM", "no-reply@example.com")
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "1:abc")
    monkeypatch.setenv("TELEGRAM_BOT_USERNAME", "@my_bot")
    monkeypatch.setenv("NOTIFY_MIN_INTERVAL_SECONDS", "30")
    settings = NotificationSettings.from_env()
    assert settings.email_enabled and settings.telegram_enabled
    assert settings.telegram_bot_username == "my_bot"
    assert settings.min_interval_seconds == 30
    monkeypatch.setenv("SMTP_PORT", "abc")
    with pytest.raises(ConfigurationError):
        NotificationSettings.from_env()
    monkeypatch.setenv("SMTP_PORT", "587")
    monkeypatch.setenv("NOTIFY_MIN_INTERVAL_SECONDS", "-1")
    with pytest.raises(ConfigurationError):
        NotificationSettings.from_env()
    monkeypatch.setenv("NOTIFY_MIN_INTERVAL_SECONDS", "10")
    monkeypatch.setenv("SMTP_STARTTLS", "maybe")
    with pytest.raises(ConfigurationError):
        NotificationSettings.from_env()


# -- розсилка -----------------------------------------------------------------


def _pair(**recipient_overrides) -> tuple[InMemoryUserRepository, User, User]:
    repo = InMemoryUserRepository()
    sender = repo.save(make_user(display_name="Відправник"))
    recipient = repo.save(make_user(**recipient_overrides))
    return repo, sender, recipient


def test_new_message_notifies_by_email_and_telegram() -> None:
    """[FR-022] Одержувач отримує лист і Telegram з іменем і посиланням, без тексту."""
    repo, sender, recipient = _pair(telegram_id=555)
    sent = _Sent()
    conversation_id = uuid4()
    service = make_service(repo, sent)

    assert service.notify_new_message(
        current(sender), recipient.user_id, conversation_id
    )

    [(address, subject, body)] = sent.emails
    assert address == recipient.email
    assert "Відправник" in body
    assert f"https://baraholka.test/messages/{conversation_id}" in body
    [(telegram_id, text)] = sent.telegrams
    assert telegram_id == 555
    assert "Відправник" in text and str(conversation_id) in text


def test_notification_respects_channel_preferences() -> None:
    """[FR-022] Вимкнений канал не використовується; без каналів сповіщення немає."""
    repo, sender, recipient = _pair(telegram_id=555, notify_email=False)
    sent = _Sent()
    service = make_service(repo, sent)
    assert service.notify_new_message(current(sender), recipient.user_id, uuid4())
    assert sent.emails == [] and len(sent.telegrams) == 1

    recipient.notify_telegram = False
    assert not service.notify_new_message(current(sender), recipient.user_id, uuid4())
    assert len(sent.telegrams) == 1


def test_telegram_needs_linked_account() -> None:
    """[FR-022] Без прив'язаного Telegram сповіщення йде лише на email."""
    repo, sender, recipient = _pair()
    sent = _Sent()
    make_service(repo, sent).notify_new_message(
        current(sender), recipient.user_id, uuid4()
    )
    assert len(sent.emails) == 1 and sent.telegrams == []


def test_unconfigured_channels_are_never_used() -> None:
    """[FR-022] Канал без налаштування на сервері не використовується."""
    repo, sender, recipient = _pair(telegram_id=555)
    sent = _Sent()
    service = make_service(repo, sent, NotificationSettings())
    assert not service.notify_new_message(current(sender), recipient.user_id, uuid4())
    assert sent.emails == [] and sent.telegrams == []


def test_blocked_unknown_and_self_are_not_notified() -> None:
    """[FR-022] [SEC-001] Заблокованого, невідомого й самого себе не сповіщаємо."""
    repo, sender, recipient = _pair(is_blocked=True)
    sent = _Sent()
    service = make_service(repo, sent)
    assert not service.notify_new_message(current(sender), recipient.user_id, uuid4())
    assert not service.notify_new_message(current(sender), uuid4(), uuid4())
    assert not service.notify_new_message(current(sender), sender.user_id, uuid4())
    assert sent.emails == [] and sent.telegrams == []


def test_notifications_are_throttled_per_conversation() -> None:
    """[FR-022] Не частіше одного сповіщення на розмову за інтервал.

    Інша розмова має власний ліміт.
    """
    repo, sender, recipient = _pair()
    sent = _Sent()
    clock = _Clock()
    service = make_service(repo, sent, clock=clock)
    conversation_id = uuid4()
    me = current(sender)

    assert service.notify_new_message(me, recipient.user_id, conversation_id)
    clock.now += timedelta(seconds=599)
    assert not service.notify_new_message(me, recipient.user_id, conversation_id)
    assert service.notify_new_message(me, recipient.user_id, uuid4())
    clock.now += timedelta(seconds=2)
    assert service.notify_new_message(me, recipient.user_id, conversation_id)
    assert len(sent.emails) == 3


def test_throttled_message_does_not_consume_slot_without_channel() -> None:
    """[FR-022] Якщо каналів немає, ліміт не витрачається."""
    repo, sender, recipient = _pair(notify_email=False)
    sent = _Sent()
    service = make_service(repo, sent)
    conversation_id = uuid4()
    assert not service.notify_new_message(
        current(sender), recipient.user_id, conversation_id
    )
    recipient.notify_email = True
    assert service.notify_new_message(
        current(sender), recipient.user_id, conversation_id
    )


# -- прив'язка Telegram і налаштування ----------------------------------------


def test_link_update_and_unlink_telegram() -> None:
    """[FR-014] Прив'язка, приховування лише контакту й відв'язування."""
    repo, _, user = _pair()
    service = make_service(repo, _Sent())
    me = current(user)

    linked = service.link_telegram(me, signed(login_fields()))
    assert linked.telegram_id == 777 and linked.telegram_username == "student"
    assert linked.public_telegram_handle() == "@student"

    hidden = service.update_preferences(me, telegram_contact_hidden=True)
    assert hidden.public_telegram_handle() is None
    assert hidden.telegram_username == "student"

    off = service.update_preferences(me, notify_email=False, notify_telegram=False)
    assert off.notify_email is False and off.notify_telegram is False

    unlinked = service.unlink_telegram(me)
    assert unlinked.telegram_id is None and unlinked.telegram_username is None
    assert unlinked.telegram_contact_hidden is False


def test_telegram_cannot_be_linked_to_two_accounts() -> None:
    """[FR-014] [SEC-001] Один Telegram — один акаунт; повторна прив'язка свого ок."""
    repo, first, second = _pair()
    service = make_service(repo, _Sent())
    service.link_telegram(current(first), signed(login_fields()))
    service.link_telegram(current(first), signed(login_fields()))
    with pytest.raises(TelegramAlreadyLinkedError):
        service.link_telegram(current(second), signed(login_fields()))


def test_link_requires_configured_bot_and_valid_signature() -> None:
    """[FR-014] Без бота — помилка конфігурації, з хибним підписом — відмова."""
    repo, _, user = _pair()
    with pytest.raises(TelegramNotConfiguredError):
        make_service(repo, _Sent(), NotificationSettings()).link_telegram(
            current(user), signed(login_fields())
        )
    with pytest.raises(InvalidTelegramLoginError):
        make_service(repo, _Sent()).link_telegram(
            current(user), {**login_fields(), "hash": "bad"}
        )


# -- контакт продавця ---------------------------------------------------------


def test_seller_contact_includes_visible_telegram(contact_service, listing_repository):
    """[FR-010] [SEC-002] Прив'язаний і не прихований Telegram додається до контакту."""
    users = InMemoryUserRepository()
    seller = users.save(make_user(telegram_id=1, telegram_username="seller_tg"))
    seller.user_id = SEED_OWNER_ID
    users.save(seller)
    service = SellerContactService(listing_repository, users)

    contact = service.get_contact(uuid4(), SEED_LISTING_ID)
    assert contact.telegram == "@seller_tg"
    seller.telegram_contact_hidden = True
    assert service.get_contact(uuid4(), SEED_LISTING_ID).telegram is None
    with pytest.raises(ListingUnauthorizedError):
        service.get_contact(None, SEED_LISTING_ID)


def test_seller_contact_without_users_repo_has_no_telegram(contact_service) -> None:
    """[FR-010] Без репозиторію користувачів поведінка не змінюється."""
    assert contact_service.get_contact(uuid4(), SEED_LISTING_ID).telegram is None


# -- хук у чаті ---------------------------------------------------------------


class _RecordingNotifier:
    def __init__(self, fail: bool = False) -> None:
        self.calls: list[tuple] = []
        self._fail = fail

    def notify_new_message(self, sender, recipient_id, conversation_id) -> bool:
        self.calls.append((sender.user_id, recipient_id, conversation_id))
        if self._fail:
            raise RuntimeError("smtp down")
        return True


def test_chat_notifies_the_other_participant() -> None:
    """[FR-022] Перше і наступні повідомлення сповіщають саме співрозмовника."""
    chat = _Chat()
    notifier = _RecordingNotifier()
    chat.service._notifier = notifier
    seller, buyer = chat.user("Продавець"), chat.user("Покупець")
    listing = chat.listing(seller)

    start = chat.service.start_from_listing(buyer, listing.id, "Привіт")
    chat.service.send_message(seller, start.conversation_id, "Так")
    chat.service.send_message(buyer, start.conversation_id, "Дякую")

    assert notifier.calls == [
        (buyer.user_id, seller.user_id, start.conversation_id),
        (seller.user_id, buyer.user_id, start.conversation_id),
        (buyer.user_id, seller.user_id, start.conversation_id),
    ]


def test_chat_send_survives_notifier_failure() -> None:
    """[FR-022] Збій сповіщення не ламає надсилання повідомлення."""
    chat = _Chat()
    chat.service._notifier = _RecordingNotifier(fail=True)
    seller, buyer = chat.user("Продавець"), chat.user("Покупець")
    result = chat.service.start_from_listing(buyer, chat.listing(seller).id, "Привіт")
    assert result.created is True
    assert chat.clock.now == T0


# -- HTTP ---------------------------------------------------------------------


@pytest.fixture
def notifications_api(client: TestClient, login_as):
    """Підміняє сервіс сповіщень на in-memory з перехопленням відправок."""
    state: dict = {}

    def _setup(settings: NotificationSettings = BOTH):
        user = login_as()
        repo = InMemoryUserRepository([user])
        service = make_service(repo, _Sent(), settings)
        app.dependency_overrides[get_notification_service] = lambda: service
        state.update(user=user, repo=repo, service=service)
        return user

    yield _setup
    app.dependency_overrides.pop(get_notification_service, None)


def test_api_requires_session(client: TestClient) -> None:
    """[FR-014] [SEC-001] Без сесії налаштування сповіщень недоступні (401)."""
    assert client.get("/api/v1/me/notifications").status_code == 401
    assert client.patch("/api/v1/me/notifications", json={}).status_code == 401
    assert client.put("/api/v1/me/telegram", json={}).status_code == 401
    assert client.delete("/api/v1/me/telegram").status_code == 401


def test_api_blocked_user_gets_403(client: TestClient, login_as) -> None:
    """[FR-014] [SEC-001] Заблокований користувач отримує 403."""
    login_as(is_blocked=True)
    assert client.get("/api/v1/me/notifications").status_code == 403


def test_api_get_and_patch_settings(client: TestClient, notifications_api) -> None:
    """[FR-014] GET показує стан, PATCH частково змінює налаштування."""
    user = notifications_api()
    state = client.get("/api/v1/me/notifications")
    assert state.status_code == 200
    assert state.headers["cache-control"] == "no-store"
    body = state.json()
    assert body["email"] == user.email
    assert body["email_enabled"] is False and body["telegram_enabled"] is True
    assert body["telegram"]["available"] is True
    assert body["telegram"]["bot_username"] == "baraholka_test_bot"
    assert body["telegram"]["linked"] is False

    patched = client.patch("/api/v1/me/notifications", json={"email_enabled": True})
    assert patched.status_code == 200
    assert patched.json()["email_enabled"] is True
    assert patched.json()["telegram_enabled"] is True


def test_api_link_hide_and_unlink_telegram(
    client: TestClient, notifications_api
) -> None:
    """[FR-014] Прив'язка через підпис, приховування в контактах, відв'язування."""
    notifications_api()
    linked = client.put("/api/v1/me/telegram", json=signed(login_fields()))
    assert linked.status_code == 200
    assert linked.json()["telegram"]["linked"] is True
    assert linked.json()["telegram"]["username"] == "student"

    hidden = client.patch(
        "/api/v1/me/notifications", json={"telegram_contact_hidden": True}
    )
    assert hidden.json()["telegram"]["contact_hidden"] is True

    unlinked = client.delete("/api/v1/me/telegram")
    assert unlinked.json()["telegram"]["linked"] is False
    assert unlinked.json()["telegram"]["contact_hidden"] is False


def test_api_link_error_codes(client: TestClient, notifications_api) -> None:
    """[FR-014] [SEC-001] Хибний підпис — 400, ненастроєний бот — 503."""
    notifications_api()
    bad = client.put("/api/v1/me/telegram", json={**login_fields(), "hash": "bad"})
    assert bad.status_code == 400
    notifications_api(NotificationSettings())
    unavailable = client.put("/api/v1/me/telegram", json=signed(login_fields()))
    assert unavailable.status_code == 503


def test_api_link_conflict_is_409(client: TestClient, notifications_api) -> None:
    """[FR-014] [SEC-001] Telegram, прив'язаний до іншого акаунта, дає 409."""
    user = notifications_api()
    other = make_user(telegram_id=777, telegram_username="student")
    service = app.dependency_overrides[get_notification_service]()
    service._users.save(other)
    assert user.user_id != other.user_id
    response = client.put("/api/v1/me/telegram", json=signed(login_fields()))
    assert response.status_code == 409


def test_api_contact_exposes_visible_telegram_only(
    client: TestClient, notifications_api, listing_repository
) -> None:
    """[FR-010] [SEC-002] Telegram у контакті лише коли прив'язаний і не прихований."""
    from src.api.deps import get_contact_service

    notifications_api()
    users = InMemoryUserRepository()
    seller = make_user(telegram_id=1, telegram_username="seller_tg")
    seller.user_id = SEED_OWNER_ID
    users.save(seller)
    contact_service = SellerContactService(listing_repository, users)
    app.dependency_overrides[get_contact_service] = lambda: contact_service
    url = f"/api/v1/listings/{SEED_LISTING_ID}/contact"

    shown = client.get(url).json()
    assert shown["telegram"] == "@seller_tg"
    seller.telegram_contact_hidden = True
    assert "telegram" not in client.get(url).json()


def test_email_notifications_are_off_by_default() -> None:
    """[FR-022] Новий користувач не отримує листів, доки сам їх не ввімкне."""
    repo = InMemoryUserRepository()
    sender = repo.save(make_user(display_name="Відправник"))
    recipient = repo.save(
        User(
            tenant_id=uuid4(),
            entra_object_id=uuid4(),
            email="new@ukma.edu.ua",
            display_name="Новий",
        )
    )
    assert recipient.notify_email is False
    sent = _Sent()
    service = make_service(repo, sent)
    assert not service.notify_new_message(current(sender), recipient.user_id, uuid4())
    service.update_preferences(current(recipient), notify_email=True)
    assert service.notify_new_message(current(sender), recipient.user_id, uuid4())
    assert len(sent.emails) == 1
