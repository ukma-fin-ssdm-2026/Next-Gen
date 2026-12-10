"""Тести сповіщень про нові повідомлення, Telegram-прив'язки й контакту.

Покривають: підпис Telegram Login, вибір каналів і налаштування, ліміт частоти,
приховування Telegram у контакті продавця, хук чату та HTTP-ендпоінти.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from src.api.deps import get_notification_service
from src.api.main import app
from src.config import ConfigurationError, NotificationSettings
from src.domain.contact_format import filter_contact
from src.domain.notifications import ContactRequiredError
from src.integrations.dev_channels import DevEmailSender, DevTelegramSender
from src.domain.exceptions import ListingUnauthorizedError
from src.domain.listings import SEED_LISTING_ID, SEED_OWNER_ID
from src.domain.notifications import (
    InvalidLinkTokenError,
    TelegramAlreadyLinkedError,
    TelegramNotConfiguredError,
)
from src.domain.users import CurrentUser, User, UserRole
from src.repositories.notification_throttle import InMemoryNotificationThrottle
from src.repositories.telegram_links import InMemoryTelegramLinkRepository
from src.repositories.users import InMemoryUserRepository
from src.services.contacts import SellerContactService
from src.services.notifications import LINK_TOKEN_TTL_SECONDS, NotificationService
from tests.test_conversations import T0, _Chat

WEBHOOK_SECRET = "test-webhook-secret"
NOW = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)

BOTH = NotificationSettings(
    smtp_host="smtp.test",
    smtp_from="no-reply@test",
    telegram_bot_token="123456:TEST-TOKEN",
    telegram_bot_username="baraholka_test_bot",
    telegram_webhook_secret=WEBHOOK_SECRET,
    min_interval_seconds=600,
    app_url="https://baraholka.test",
)


class _Sent:
    """Збирає відправки замість мережі; dispatch виконується одразу."""

    def __init__(self) -> None:
        self.emails: list[tuple[str, str, str]] = []
        self.telegrams: list[tuple[int, str]] = []
        self.buttons: list[list[list[tuple[str, str]]] | None] = []

    def send_email(self, to_address: str, subject: str, body: str) -> bool:
        self.emails.append((to_address, subject, body))
        return True

    def send_telegram(self, telegram_id: int, text: str, buttons=None) -> bool:
        self.telegrams.append((telegram_id, text))
        self.buttons.append(buttons)
        return True


class _EmailChannel:
    def __init__(self, sent: _Sent) -> None:
        self._sent = sent

    def send(self, to_address: str, subject: str, body: str) -> bool:
        return self._sent.send_email(to_address, subject, body)


class _TelegramChannel:
    def __init__(self, sent: _Sent) -> None:
        self._sent = sent

    def send(self, telegram_id: int, text: str, buttons=None) -> bool:
        return self._sent.send_telegram(telegram_id, text, buttons)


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
    unread_counter=None,
) -> NotificationService:
    return NotificationService(
        users,
        InMemoryNotificationThrottle(),
        InMemoryTelegramLinkRepository(),
        settings,
        email=_EmailChannel(sent),
        telegram=_TelegramChannel(sent),
        dispatch=lambda job: job(),
        clock=clock or _Clock(),
        unread_counter=unread_counter,
    )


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
    monkeypatch.setenv("TELEGRAM_WEBHOOK_SECRET", "s3cret")
    monkeypatch.setenv("NOTIFY_MIN_INTERVAL_SECONDS", "30")
    settings = NotificationSettings.from_env()
    assert settings.email_enabled and settings.telegram_enabled
    assert settings.telegram_bot_username == "my_bot"
    assert settings.telegram_webhook_secret == "s3cret"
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
    assert text == "💬 Нове повідомлення від Відправник"
    assert str(conversation_id) not in text


def test_telegram_message_has_link_and_unread_buttons() -> None:
    """[FR-022] Посилання й лічильник непрочитаних — кнопки під коротким текстом."""
    repo, sender, recipient = _pair(telegram_id=555)
    sent = _Sent()
    conversation_id = uuid4()
    service = make_service(repo, sent, unread_counter=lambda user_id: 3)

    service.notify_new_message(current(sender), recipient.user_id, conversation_id)

    assert sent.buttons == [
        [
            [
                (
                    "Відкрити розмову",
                    f"https://baraholka.test/messages/{conversation_id}",
                )
            ],
            [("📩 Непрочитаних: 3", "https://baraholka.test/messages")],
        ]
    ]


def test_telegram_falls_back_to_text_link_without_https() -> None:
    """[FR-022] Без https кнопки Telegram не приймає, тож посилання йде в тексті."""
    repo, sender, recipient = _pair(telegram_id=555)
    sent = _Sent()
    conversation_id = uuid4()
    local = NotificationSettings(
        telegram_bot_token="1:a",
        telegram_bot_username="bot",
        telegram_webhook_secret="s",
        app_url="http://localhost:5173",
    )
    service = make_service(repo, sent, local)

    service.notify_new_message(current(sender), recipient.user_id, conversation_id)

    assert sent.buttons == [None]
    assert sent.telegrams[0][1].endswith(f"/messages/{conversation_id}")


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


# -- прив'язка Telegram через бота ---------------------------------------------


def _token_from(url: str) -> str:
    return url.split("?start=", 1)[1]


def _start_update(telegram_id: int, text: str, username: str | None = "student"):
    sender = {"id": telegram_id, "first_name": "Студент"}
    if username:
        sender["username"] = username
    return {
        "message": {
            "text": text,
            "from": sender,
            "chat": {"id": telegram_id, "type": "private"},
        }
    }


def test_link_flow_via_bot_start_command() -> None:
    """[FR-014] Посилання на бота прив'язує Telegram після /start із токеном."""
    repo, _, user = _pair()
    sent = _Sent()
    service = make_service(repo, sent)
    url, ttl = service.start_telegram_link(current(user))
    assert url.startswith("https://t.me/baraholka_test_bot?start=")
    assert ttl == LINK_TOKEN_TTL_SECONDS

    service.handle_bot_update(_start_update(777, f"/start {_token_from(url)}"))

    assert user.telegram_id == 777 and user.telegram_username == "student"
    assert user.public_telegram_handle() == "@student"
    [(chat_id, text)] = sent.telegrams
    assert chat_id == 777 and "підключено" in text


def test_link_token_is_single_use_and_expires() -> None:
    """[FR-014] [SEC-001] Токен діє один раз і лише 10 хвилин."""
    repo, _, user = _pair()
    clock = _Clock()
    sent = _Sent()
    service = make_service(repo, sent, clock=clock)
    token = _token_from(service.start_telegram_link(current(user))[0])
    service.complete_telegram_link(token, 777, "student")
    with pytest.raises(InvalidLinkTokenError):
        service.complete_telegram_link(token, 778, "other")
    assert user.telegram_id == 777

    stale = _token_from(service.start_telegram_link(current(user))[0])
    clock.now += timedelta(seconds=LINK_TOKEN_TTL_SECONDS + 1)
    with pytest.raises(InvalidLinkTokenError):
        service.complete_telegram_link(stale, 777, "student")


def test_new_link_replaces_previous_one() -> None:
    """[FR-014] Другий запит посилання скасовує перше."""
    repo, _, user = _pair()
    service = make_service(repo, _Sent())
    first = _token_from(service.start_telegram_link(current(user))[0])
    second = _token_from(service.start_telegram_link(current(user))[0])
    with pytest.raises(InvalidLinkTokenError):
        service.complete_telegram_link(first, 777, "student")
    service.complete_telegram_link(second, 777, "student")


def test_telegram_cannot_be_linked_to_two_accounts() -> None:
    """[FR-014] [SEC-001] Один Telegram — один акаунт; свій же можна оновити."""
    repo, first, second = _pair()
    service = make_service(repo, _Sent())
    for user in (first, first):
        token = _token_from(service.start_telegram_link(current(user))[0])
        service.complete_telegram_link(token, 777, "student")
    token = _token_from(service.start_telegram_link(current(second))[0])
    with pytest.raises(TelegramAlreadyLinkedError):
        service.complete_telegram_link(token, 777, "student")


def test_bot_replies_to_bad_or_missing_token() -> None:
    """[FR-014] Бот пояснює, що робити, якщо токен хибний або відсутній."""
    repo, _, user = _pair()
    sent = _Sent()
    service = make_service(repo, sent)
    service.handle_bot_update(_start_update(777, "/start nonsense"))
    service.handle_bot_update(_start_update(777, "/start"))
    assert user.telegram_id is None
    assert "застаріло" in sent.telegrams[0][1]
    assert "профіль" in sent.telegrams[1][1]


@pytest.mark.parametrize(
    "update",
    [
        {},
        {"message": "x"},
        {"message": {"text": "/start t", "from": {"id": 1}, "chat": {"id": 2}}},
        {
            "message": {
                "text": "/start t",
                "from": {"id": 1},
                "chat": {"id": 1, "type": "group"},
            }
        },
        {"message": {"text": "привіт", "from": {"id": 1}, "chat": {"id": 1}}},
        {"message": {"from": {"id": "x"}, "chat": {"id": 1, "type": "private"}}},
    ],
    ids=["empty", "not-dict", "chat-mismatch", "group", "not-command", "bad-id"],
)
def test_bot_ignores_unrelated_updates(update) -> None:
    """[FR-014] [SEC-001] Чужі оновлення й групові чати ігноруються без відповіді."""
    repo, _, user = _pair()
    sent = _Sent()
    make_service(repo, sent).handle_bot_update(update)
    assert sent.telegrams == [] and user.telegram_id is None


def test_start_link_requires_configured_bot() -> None:
    """[FR-014] Без налаштованого бота посилання не видається."""
    repo, _, user = _pair()
    with pytest.raises(TelegramNotConfiguredError):
        make_service(repo, _Sent(), NotificationSettings()).start_telegram_link(
            current(user)
        )
    no_secret = NotificationSettings(
        telegram_bot_token="1:a", telegram_bot_username="bot"
    )
    assert not no_secret.telegram_enabled


def test_update_preferences_and_unlink() -> None:
    """[FR-014] Приховування лише контакту, вимкнення каналів і відв'язування."""
    repo, _, user = _pair(telegram_id=5, telegram_username="student")
    service = make_service(repo, _Sent())
    me = current(user)
    hidden = service.update_preferences(me, telegram_contact_hidden=True)
    assert hidden.public_telegram_handle() is None
    assert hidden.telegram_username == "student"
    off = service.update_preferences(me, notify_email=False, notify_telegram=False)
    assert off.notify_email is False and off.notify_telegram is False
    unlinked = service.unlink_telegram(me)
    assert unlinked.telegram_id is None and unlinked.telegram_username is None
    assert unlinked.telegram_contact_hidden is False


def test_at_least_email_or_telegram_always_stays_visible() -> None:
    """[FR-010] [FR-014] Сховати і пошту, і Telegram одночасно не можна."""
    repo, _, user = _pair(telegram_id=5, telegram_username="student")
    service = make_service(repo, _Sent())
    me = current(user)
    assert user.public_email() == user.email

    service.update_preferences(me, email_contact_hidden=True, phone_contact_hidden=True)
    assert user.public_email() is None and user.public_telegram_handle()

    with pytest.raises(ContactRequiredError):
        service.update_preferences(me, telegram_contact_hidden=True)
    assert user.telegram_contact_hidden is False and user.email_contact_hidden is True

    service.update_preferences(
        me, telegram_contact_hidden=True, email_contact_hidden=False
    )
    assert user.public_email() == user.email and user.public_telegram_handle() is None

    service.unlink_telegram(me)
    with pytest.raises(ContactRequiredError):
        service.update_preferences(me, email_contact_hidden=True)
    assert user.public_email() == user.email


def test_filter_contact_strips_hidden_parts_only() -> None:
    """[FR-010] [SEC-002] З контакту оголошення зникає лише приховане продавцем."""
    user = make_user(telegram_id=5, telegram_username="Student")
    raw = f"{user.email}\nТел.: +380501234567\nЛокація: Київ"
    assert filter_contact(raw, user) == raw
    user.email_contact_hidden = True
    user.phone_contact_hidden = True
    assert filter_contact(raw, user) == "Локація: Київ"
    user.telegram_contact_hidden = True
    assert filter_contact(raw, user) == f"{user.email}\nЛокація: Київ"
    user.telegram_contact_hidden = False
    user.location_contact_hidden = True
    assert filter_contact(raw, user) == ""
    custom = make_user(telegram_id=6, telegram_username="seller")
    custom.telegram_contact_hidden = True
    assert filter_contact("@Seller\nІнший контакт", custom) == "Інший контакт"


def test_webhook_secret_comparison() -> None:
    """[SEC-001] Секрет вебхука порівнюється точно; без секрету сервера — завжди ні."""
    repo = InMemoryUserRepository()
    service = make_service(repo, _Sent())
    assert service.webhook_secret_matches(WEBHOOK_SECRET)
    assert not service.webhook_secret_matches("wrong")
    assert not service.webhook_secret_matches(None)
    assert not service.webhook_secret_matches("")
    unset = make_service(repo, _Sent(), NotificationSettings())
    assert not unset.webhook_secret_matches("")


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
    assert contact.email == seller.email
    seller.email_contact_hidden = True
    assert service.get_contact(uuid4(), SEED_LISTING_ID).email is None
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
    assert client.post("/api/v1/me/telegram/link").status_code == 401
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
    assert body["email_contact_hidden"] is False
    refused = client.patch(
        "/api/v1/me/notifications", json={"email_contact_hidden": True}
    )
    assert refused.status_code == 409
    phone = client.patch(
        "/api/v1/me/notifications", json={"phone_contact_hidden": True}
    )
    assert phone.json()["phone_contact_hidden"] is True


def test_api_link_via_bot_and_unlink(client: TestClient, notifications_api) -> None:
    """[FR-014] Посилання, /start у боті (вебхук), приховати, відв'язати."""
    notifications_api()
    link = client.post("/api/v1/me/telegram/link")
    assert link.status_code == 201
    assert link.headers["cache-control"] == "no-store"
    assert link.json()["url"].startswith("https://t.me/baraholka_test_bot?start=")
    assert link.json()["expires_in_seconds"] == LINK_TOKEN_TTL_SECONDS

    hook = client.post(
        "/api/v1/telegram/webhook",
        json=_start_update(777, f"/start {_token_from(link.json()['url'])}"),
        headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET},
    )
    assert hook.status_code == 200 and hook.json() == {"ok": True}

    state = client.get("/api/v1/me/notifications").json()["telegram"]
    assert state["linked"] is True and state["username"] == "student"

    hidden = client.patch(
        "/api/v1/me/notifications", json={"telegram_contact_hidden": True}
    )
    assert hidden.json()["telegram"]["contact_hidden"] is True

    unlinked = client.delete("/api/v1/me/telegram")
    assert unlinked.json()["telegram"]["linked"] is False
    assert unlinked.json()["telegram"]["contact_hidden"] is False


def test_api_link_requires_session_and_configured_bot(
    client: TestClient, notifications_api
) -> None:
    """[FR-014] [SEC-001] Без бота — 503; старий PUT-віджет більше не існує."""
    notifications_api(NotificationSettings())
    assert client.post("/api/v1/me/telegram/link").status_code == 503
    assert client.put("/api/v1/me/telegram", json={}).status_code == 405


def test_webhook_rejects_wrong_or_missing_secret(
    client: TestClient, notifications_api
) -> None:
    """[SEC-001] Вебхук без вірного секрету — 403 і нічого не обробляє."""
    user = notifications_api()
    token = _token_from(client.post("/api/v1/me/telegram/link").json()["url"])
    body = _start_update(777, f"/start {token}")
    assert client.post("/api/v1/telegram/webhook", json=body).status_code == 403
    wrong = client.post(
        "/api/v1/telegram/webhook",
        json=body,
        headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
    )
    assert wrong.status_code == 403
    assert user.telegram_id is None


def test_webhook_is_hidden_from_openapi(client: TestClient) -> None:
    """[SEC-001] Службовий вебхук не потрапляє в публічну документацію API."""
    paths = client.get("/openapi.json").json()["paths"]
    assert "/api/v1/telegram/webhook" not in paths
    assert "/api/v1/me/telegram/link" in paths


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


# -- локальний режим DEV_FAKE_NOTIFICATIONS -------------------------------------

DEV_FAKE = NotificationSettings(dev_fake=True)


def test_dev_fake_links_telegram_without_bot_and_respects_unlink() -> None:
    """[FR-014] Локально обидва канали «підключені»; відключення не скасовується."""
    repo, _, user = _pair()
    service = make_service(repo, _Sent(), DEV_FAKE)
    me = current(user)

    assert service.email_available and service.telegram_available
    assert service.bot_username == "dev_fake_bot"
    linked = service.get_user(me)
    assert linked.telegram_id is not None
    assert linked.public_telegram_handle().startswith("@dev_")

    service.unlink_telegram(me)
    assert service.get_user(me).telegram_id is None

    url, _ = service.start_telegram_link(me)
    assert url == "https://t.me/dev_fake_bot"
    assert service.get_user(me).telegram_id is not None


def test_dev_fake_requires_development_environment(monkeypatch) -> None:
    """[SEC-001] Фейкові сповіщення неможливо ввімкнути поза APP_ENV=development."""
    monkeypatch.setenv("DEV_FAKE_NOTIFICATIONS", "true")
    monkeypatch.setenv("APP_ENV", "production")
    with pytest.raises(ConfigurationError):
        NotificationSettings.from_env()
    monkeypatch.setenv("APP_ENV", "development")
    assert NotificationSettings.from_env().dev_fake is True


def test_dev_channels_only_log(caplog) -> None:
    """[FR-022] Заглушки каналів повертають True й нічого не надсилають."""
    assert DevEmailSender().send("a@ukma.edu.ua", "Тема", "Текст") is True
    assert DevTelegramSender().send(1, "Привіт", [[("Кнопка", "https://x")]]) is True


def test_owner_gets_unfiltered_contact_for_editing(listing_repository) -> None:
    """[FR-010] Власник бачить контакт повністю, редагування не стирає приховане."""
    users = InMemoryUserRepository()
    seller = make_user(phone_contact_hidden=True, location_contact_hidden=True)
    seller.user_id = SEED_OWNER_ID
    users.save(seller)
    listing = listing_repository.get(SEED_LISTING_ID)
    listing.contact = f"{seller.email}\nТел.: +380501234567\nЛокація: Київ"
    service = SellerContactService(listing_repository, users)

    public = service.get_contact(uuid4(), SEED_LISTING_ID)
    assert "Тел." not in public.contact and "Локація" not in public.contact
    owner = service.get_contact(SEED_OWNER_ID, SEED_LISTING_ID)
    assert "Тел.: +380501234567" in owner.contact
    assert "Локація: Київ" in owner.contact
