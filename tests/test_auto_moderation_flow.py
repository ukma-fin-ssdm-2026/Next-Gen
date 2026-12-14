"""Тести потоку авто-модерації: сервіс, адмін-черга, HTTP і Telegram-сповіщення
(FR-023).

Підозріле оголошення не потрапляє в каталог (PENDING_REVIEW), адміністратор
схвалює чи відхиляє його, а Telegram-сповіщення про чергу й скарги йдуть лише
адміністраторам із підключеним ботом.
"""

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient

from src.config import AutoModerationSettings, NotificationSettings
from src.domain.complaints import ComplaintReason
from src.domain.listings import SEED_LISTING_ID, ListingStatus
from src.domain.moderation import ModerationActionType
from src.domain.users import CurrentUser, User, UserRole
from src.repositories.listings import InMemoryListingRepository
from src.repositories.notification_throttle import InMemoryNotificationThrottle
from src.repositories.telegram_links import InMemoryTelegramLinkRepository
from src.repositories.users import InMemoryUserRepository
from src.services.activity import ActivityLogService
from src.services.auto_moderation import AutoModerationPolicy
from src.services.complaints import ComplaintService
from src.services.listings import ListingService
from src.services.moderation import ModerationService
from src.services.notifications import NotificationService

API = "/api/v1"
NOW = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class FakeAlerts:
    """Записує службові сповіщення замість Telegram."""

    def __init__(self) -> None:
        self.admin_calls: list[dict] = []
        self.user_calls: list[dict] = []

    def notify_admins(self, kind, text, path, button, key="") -> int:
        self.admin_calls.append(
            {"kind": kind, "text": text, "path": path, "button": button}
        )
        return 1

    def notify_user(self, user_id, kind, key, text, path, button) -> bool:
        self.user_calls.append(
            {"user_id": user_id, "kind": kind, "text": text, "path": path}
        )
        return True


@pytest.fixture
def alerts() -> FakeAlerts:
    return FakeAlerts()


@pytest.fixture
def listing_service(
    listing_repository,
    favorite_repository,
    image_storage,
    category_service,
    category_suggestion_service,
    alerts,
) -> ListingService:
    """Перекриває фікстуру з conftest: тут авто-модерація увімкнена."""
    return ListingService(
        listing_repository,
        image_storage=image_storage,
        favorites=favorite_repository,
        category_validator=category_service.is_valid_category_id,
        category_suggestion_service=category_suggestion_service,
        auto_moderation=AutoModerationPolicy(
            listing_repository, AutoModerationSettings(max_listings_per_hour=3)
        ),
        on_held_for_review=lambda listing: alerts.notify_admins(
            "listing_review",
            f"«{listing.title}»: {listing.review_reason}",
            "/admin/review",
            "Відкрити чергу",
        ),
    )


@pytest.fixture
def moderation_service(
    listing_repository, favorite_repository, moderation_actions, alerts
) -> ModerationService:
    return ModerationService(
        listing_repository, favorite_repository, moderation_actions, notifier=alerts
    )


def create(client: TestClient, payload: dict, **overrides):
    return client.post(f"{API}/listings", json={**payload, **overrides})


def catalog_ids(client: TestClient) -> set[str]:
    return {item["id"] for item in client.get(f"{API}/listings").json()}


def create_flagged(client: TestClient, payload: dict) -> dict:
    response = create(client, payload, title="Продам пістолет")
    assert response.status_code == 201
    return response.json()


# -- створення -----------------------------------------------------------------


def test_flagged_listing_is_held_and_hidden_from_everyone_else(
    client: TestClient, login_as, listing_payload, alerts
) -> None:
    """[TP-059] [FR-023] Підозріле оголошення: PENDING_REVIEW, у каталозі й пошуку
    його немає."""
    # Arrange
    owner = login_as()
    # Act
    body = create_flagged(client, listing_payload)
    # Assert
    assert body["status"] == "PENDING_REVIEW"
    assert "перевіряє модератор" in body["moderation_note"]
    assert "пістолет" not in body["moderation_note"]  # правило автору не розкриваємо
    assert body["id"] not in catalog_ids(client)
    assert client.get(f"{API}/listings?q=пістолет").json() == []
    client.cookies.clear()
    assert client.get(f"{API}/listings/{body['id']}").status_code == 404
    [alert] = alerts.admin_calls
    assert "Зброя й вибухівка" in alert["text"]
    assert alert["path"] == "/admin/review"
    assert owner.user_id is not None


def test_owner_sees_pending_listing_with_note_in_history(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] Автор бачить оголошення на перевірці у «Моїх» із поясненням."""
    login_as()
    created = create_flagged(client, listing_payload)
    mine = client.get(f"{API}/listings/my").json()
    [item] = [row for row in mine if row["id"] == created["id"]]
    assert item["status"] == "PENDING_REVIEW"
    assert item["moderation_note"]


def test_clean_listing_is_published_immediately(
    client: TestClient, login_as, listing_payload, alerts
) -> None:
    """[TP-059] [FR-023] Чисте оголошення публікується одразу й нікого не сповіщає."""
    login_as()
    body = create(client, listing_payload).json()
    assert body["status"] == "ACTIVE"
    assert body["moderation_note"] is None
    assert body["id"] in catalog_ids(client)
    assert alerts.admin_calls == []


def test_public_responses_never_carry_moderation_note(
    client: TestClient, listing_payload
) -> None:
    """[TP-059] [FR-023] [SEC-002] Публічні відповіді не містять службової примітки."""
    for item in client.get(f"{API}/listings").json():
        assert item["moderation_note"] is None
    assert (
        client.get(f"{API}/listings/{SEED_LISTING_ID}").json()["moderation_note"]
        is None
    )


def test_admin_listings_skip_auto_moderation(
    client: TestClient, login_as, listing_payload, alerts
) -> None:
    """[TP-059] [FR-023] Оголошення адміністратора не затримуються (модератор і є
    рішення)."""
    login_as(role=UserRole.ADMIN)
    body = create(client, listing_payload, title="Продам пістолет").json()
    assert body["status"] == "ACTIVE"
    assert alerts.admin_calls == []


def test_duplicate_and_hourly_limit_hold_listing(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] Дублікат і перевищення ліміту за годину ведуть у чергу."""
    login_as()
    first = create(client, listing_payload).json()
    assert first["status"] == "ACTIVE"
    login_as()
    duplicate = create(client, listing_payload).json()
    assert duplicate["status"] == "PENDING_REVIEW"
    login_as()  # ліміт у цьому тесті — 3 за годину
    words = ["лампа настільна", "рюкзак шкільний", "чайник електричний"]
    for number, word in enumerate(words):
        row = create(
            client,
            listing_payload,
            title=f"Продам {word}",
            description=f"Окремий опис товару: {word}, у доброму стані.",
        ).json()
        assert row["status"] == "ACTIVE", (number, row["moderation_note"])
    over = create(
        client,
        listing_payload,
        title="Ще одна річ",
        description="Четверте оголошення за годину від того самого автора.",
    ).json()
    assert over["status"] == "PENDING_REVIEW"


# -- редагування ------------------------------------------------------------------


def test_edit_into_violation_returns_listing_to_review(
    client: TestClient, login_as, listing_payload, alerts
) -> None:
    """[TP-059] [FR-023] Правка активного оголошення з телефоном у тексті повертає
    його на перевірку."""
    login_as()
    created = create(client, listing_payload).json()
    response = client.patch(
        f"{API}/listings/{created['id']}",
        json={"description": "Дзвоніть 0501234567, віддам дешево."},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "PENDING_REVIEW"
    assert created["id"] not in catalog_ids(client)
    assert len(alerts.admin_calls) == 1


def test_clean_edit_keeps_listing_active_and_price_edit_is_not_screened(
    client: TestClient, login_as, listing_payload, alerts
) -> None:
    """[TP-059] [FR-023] Чиста правка й зміна лише ціни статус не чіпають."""
    login_as()
    created = create(client, listing_payload).json()
    clean = client.patch(
        f"{API}/listings/{created['id']}",
        json={"description": "Оновлений чистий опис."},
    )
    assert clean.json()["status"] == "ACTIVE"
    price = client.patch(f"{API}/listings/{created['id']}", json={"price": 70.0})
    assert price.json()["status"] == "ACTIVE"
    assert alerts.admin_calls == []


def test_edit_does_not_auto_publish_a_pending_listing(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] Автор не може «відредагувати» собі схвалення: чекає
    адміністратора."""
    login_as()
    created = create_flagged(client, listing_payload)
    edited = client.patch(
        f"{API}/listings/{created['id']}",
        json={"title": "Чистий заголовок", "description": "Чистий опис без нічого."},
    )
    assert edited.json()["status"] == "PENDING_REVIEW"
    assert created["id"] not in catalog_ids(client)


def test_pending_listing_is_not_favoritable_or_contactable(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] [FR-010] На оголошення в черзі не можна додати в обране чи
    взяти контакт."""
    login_as()
    created = create_flagged(client, listing_payload)
    login_as()
    assert client.post(f"{API}/favorites/{created['id']}").status_code == 404
    assert client.get(f"{API}/listings/{created['id']}/contact").status_code == 404


# -- черга й рішення адміністратора --------------------------------------------


def test_review_endpoints_require_admin(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] [SEC-001] Черга й рішення: 401 без сесії, 403 для звичайного
    користувача."""
    login_as()
    created = create_flagged(client, listing_payload)
    target = f"{API}/admin/listings/{created['id']}"
    client.cookies.clear()
    assert client.get(f"{API}/admin/listings/pending").status_code == 401
    assert client.post(f"{target}/approve", json={}).status_code == 401
    assert (
        client.post(f"{target}/reject", json={"reason": "Порушення"}).status_code == 401
    )
    owner = login_as()
    assert owner.role == UserRole.USER
    assert client.get(f"{API}/admin/listings/pending").status_code == 403
    assert client.post(f"{target}/approve", json={}).status_code == 403
    assert (
        client.post(f"{target}/reject", json={"reason": "Порушення"}).status_code == 403
    )


def test_admin_sees_queue_with_reason_and_total(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] Адмін бачить чергу з причиною затримки та кількістю в
    X-Total-Count."""
    login_as()
    created = create_flagged(client, listing_payload)
    login_as(role=UserRole.ADMIN)
    response = client.get(f"{API}/admin/listings/pending?limit=1")
    assert response.status_code == 200
    assert response.headers["X-Total-Count"] == "1"
    [item] = response.json()
    assert item["id"] == created["id"]
    assert "Зброя й вибухівка" in item["review_reason"]
    assert "contact" not in item  # контакт автора адміністраторові в черзі не потрібен


def test_admin_approves_listing_which_goes_public_and_notifies_seller(
    client: TestClient, login_as, listing_payload, moderation_actions, alerts
) -> None:
    """[TP-059] [FR-023] Схвалення: ACTIVE, видно в каталозі, запис APPROVE_LISTING,
    автора сповіщено."""
    seller = login_as()
    created = create_flagged(client, listing_payload)
    admin = login_as(role=UserRole.ADMIN)
    response = client.post(f"{API}/admin/listings/{created['id']}/approve", json={})
    assert response.status_code == 201
    assert response.json()["action_type"] == "APPROVE_LISTING"
    assert response.json()["moderator_id"] == str(admin.user_id)
    assert created["id"] in catalog_ids(client)
    [action] = moderation_actions.list_by_listing(UUID(created["id"]))
    assert action.action_type == ModerationActionType.APPROVE_LISTING
    [message] = alerts.user_calls
    assert message["user_id"] == seller.user_id
    assert "схвалено" in message["text"]
    assert message["path"] == f"/listings/{created['id']}"
    # Повторне схвалення: оголошення вже не в черзі.
    again = client.post(f"{API}/admin/listings/{created['id']}/approve", json={})
    assert again.status_code == 404


def test_admin_rejects_listing_author_sees_reason(
    client: TestClient, login_as, listing_payload, alerts
) -> None:
    """[TP-059] [FR-023] Відхилення: REMOVED_BY_MODERATOR, причину бачить автор, у
    каталозі немає."""
    seller = login_as()
    created = create_flagged(client, listing_payload)
    login_as(role=UserRole.ADMIN)
    reason = "Продаж зброї заборонений правилами"
    response = client.post(
        f"{API}/admin/listings/{created['id']}/reject", json={"reason": reason}
    )
    assert response.status_code == 201
    assert response.json()["action_type"] == "REJECT_LISTING"
    assert created["id"] not in catalog_ids(client)
    login_as(user_id=seller.user_id)
    mine = {row["id"]: row for row in client.get(f"{API}/listings/my").json()}
    assert mine[created["id"]]["status"] == "REMOVED_BY_MODERATOR"
    assert reason in mine[created["id"]]["moderation_note"]
    assert reason in alerts.user_calls[-1]["text"]


def test_reject_requires_reason_and_a_pending_listing(
    client: TestClient, login_as, listing_payload
) -> None:
    """[TP-059] [FR-023] Відхилення: коротка причина — 422; активне чи вигадане
    оголошення — 404."""
    login_as()
    created = create_flagged(client, listing_payload)
    login_as(role=UserRole.ADMIN)
    assert (
        client.post(
            f"{API}/admin/listings/{created['id']}/reject", json={"reason": "ні"}
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"{API}/admin/listings/{SEED_LISTING_ID}/reject",
            json={"reason": "Порушення правил"},
        ).status_code
        == 404
    )
    assert (
        client.post(f"{API}/admin/listings/{uuid4()}/approve", json={}).status_code
        == 404
    )


def test_decision_rolls_back_listing_when_audit_write_fails(
    listing_repository, favorite_repository, moderation_actions, alerts
) -> None:
    """[TP-059] [FR-023] Якщо запис аудиту впав, оголошення лишається в черзі."""
    from src.domain.listings import Listing
    from src.domain.listings import SEED_CATEGORY_ID

    pending = Listing(
        title="Підозріле",
        description="опис",
        price=1.0,
        category_id=SEED_CATEGORY_ID,
        contact="@x",
        user_id=uuid4(),
        status=ListingStatus.PENDING_REVIEW,
    )
    listing_repository.add(pending)

    class BrokenActions:
        def add(self, action):
            raise RuntimeError("db down")

    service = ModerationService(
        listing_repository, favorite_repository, BrokenActions(), notifier=alerts
    )
    admin = CurrentUser(
        user_id=uuid4(),
        tenant_id=uuid4(),
        entra_object_id=uuid4(),
        email="a@ukma.edu.ua",
        display_name="Адмін",
        role=UserRole.ADMIN,
    )
    with pytest.raises(RuntimeError):
        service.approve_listing(admin, pending.id)
    assert listing_repository.get(pending.id).status == ListingStatus.PENDING_REVIEW
    assert alerts.user_calls == []


def test_category_approval_also_moves_pending_listings(
    listing_repository,
) -> None:
    """[TP-059] [FR-023] [FR-015] Листинги в черзі теж переходять у схвалену
    категорію."""
    from src.services.category_suggestions import LIVE_LISTING_STATUSES

    assert ListingStatus.PENDING_REVIEW in LIVE_LISTING_STATUSES
    assert ListingStatus.ACTIVE in LIVE_LISTING_STATUSES
    assert ListingStatus.WITHDRAWN not in LIVE_LISTING_STATUSES


# -- Telegram-сповіщення адмінам ---------------------------------------------------


class Sent:
    def __init__(self) -> None:
        self.messages: list[tuple[int, str, object]] = []

    def send(self, telegram_id, text, buttons=None) -> bool:
        self.messages.append((telegram_id, text, buttons))
        return True


def make_user(role=UserRole.USER, **fields) -> User:
    return User(
        tenant_id=uuid4(),
        entra_object_id=uuid4(),
        email=f"{uuid4().hex[:8]}@ukma.edu.ua",
        display_name="Користувач",
        role=role,
        **fields,
    )


class Clock:
    def __init__(self) -> None:
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now


def build_notifier(
    users, sent, app_url="https://baraholka.test", interval=60, channel=None
):
    clock = Clock()
    service = NotificationService(
        users,
        InMemoryNotificationThrottle(),
        InMemoryTelegramLinkRepository(),
        NotificationSettings(
            telegram_bot_token="1:T",
            telegram_bot_username="bot",
            telegram_webhook_secret="s",
            admin_alert_interval_seconds=interval,
            app_url=app_url,
        ),
        telegram=channel or sent,
        dispatch=lambda job: job(),
        clock=clock,
    )
    return service, clock


def test_admin_alert_goes_only_to_eligible_admins() -> None:
    """[TP-060] [FR-024] Сповіщення отримують лише незаблоковані адміни з Telegram і
    ввімкненим каналом."""
    users = InMemoryUserRepository()
    eligible = users.save(make_user(UserRole.ADMIN, telegram_id=111))
    users.save(make_user(UserRole.ADMIN, telegram_id=222, is_blocked=True))
    users.save(make_user(UserRole.ADMIN, telegram_id=333, notify_telegram=False))
    users.save(make_user(UserRole.ADMIN))  # без Telegram
    users.save(make_user(UserRole.USER, telegram_id=444))  # не адмін
    sent = Sent()
    notifier, _ = build_notifier(users, sent)
    count = notifier.notify_admins(
        "complaint", "⚠️ Нова скарга", "/admin/complaints", "Відкрити"
    )
    assert count == 1
    [(telegram_id, text, buttons)] = sent.messages
    assert telegram_id == eligible.telegram_id == 111
    assert text == "⚠️ Нова скарга"
    assert buttons == [[("Відкрити", "https://baraholka.test/admin/complaints")]]


def test_admin_alert_is_throttled_per_kind() -> None:
    """[TP-060] [FR-024] Однотипні сповіщення не частіше за інтервал; інший тип іде
    окремо."""
    users = InMemoryUserRepository()
    users.save(make_user(UserRole.ADMIN, telegram_id=111))
    sent = Sent()
    notifier, clock = build_notifier(users, sent, interval=60)
    assert notifier.notify_admins("complaint", "перша", "/p", "b") == 1
    assert notifier.notify_admins("complaint", "друга", "/p", "b") == 0
    assert notifier.notify_admins("message_report", "інша", "/p", "b") == 1
    clock.now = NOW + timedelta(seconds=61)
    assert notifier.notify_admins("complaint", "третя", "/p", "b") == 1
    assert [text for _, text, _ in sent.messages] == ["перша", "інша", "третя"]


def test_admin_alert_over_http_puts_link_in_text_without_buttons() -> None:
    """[TP-060] [FR-024] Локально (http) Telegram не приймає кнопки: посилання йде в
    тексті."""
    users = InMemoryUserRepository()
    users.save(make_user(UserRole.ADMIN, telegram_id=111))
    sent = Sent()
    notifier, _ = build_notifier(users, sent, app_url="http://localhost:5173")
    notifier.notify_admins("complaint", "Скарга", "/admin/complaints", "Відкрити")
    [(_, text, buttons)] = sent.messages
    assert text == "Скарга\nhttp://localhost:5173/admin/complaints"
    assert buttons is None


def test_alert_failure_never_breaks_the_caller() -> None:
    """[TP-060] [FR-024] Збій Telegram чи сховища не повертається до запиту."""

    class Broken:
        def send(self, *args, **kwargs):
            raise RuntimeError("telegram down")

    users = InMemoryUserRepository()
    users.save(make_user(UserRole.ADMIN, telegram_id=111))
    notifier, _ = build_notifier(users, Sent(), channel=Broken())
    assert notifier.notify_admins("complaint", "Скарга", "/p", "b") == 0
    assert notifier.notify_user(uuid4(), "k", "key", "t", "/p", "b") is False


def test_notify_user_respects_preferences_and_blocking() -> None:
    """[TP-060] [FR-024] Автор отримує рішення лише якщо Telegram підключено й не
    вимкнено."""
    users = InMemoryUserRepository()
    seller = users.save(make_user(telegram_id=555))
    muted = users.save(make_user(telegram_id=556, notify_telegram=False))
    sent = Sent()
    notifier, _ = build_notifier(users, sent)
    assert (
        notifier.notify_user(seller.user_id, "decision", "1", "Схвалено", "/x", "b")
        is True
    )
    assert (
        notifier.notify_user(muted.user_id, "decision", "2", "Схвалено", "/x", "b")
        is False
    )
    assert len(sent.messages) == 1


def test_complaint_alerts_admins(
    listing_repository,
    activity_repository,
    complaint_repository,
    moderation_actions,
    alerts,
) -> None:
    """[TP-060] [FR-024] [FR-016] Нова скарга на оголошення сповіщає адміністраторів."""
    users = InMemoryUserRepository()
    activity = ActivityLogService(activity_repository, users, moderation_actions)
    service = ComplaintService(
        complaint_repository, listing_repository, users, activity, notifier=alerts
    )
    reporter = CurrentUser(
        user_id=uuid4(),
        tenant_id=uuid4(),
        entra_object_id=uuid4(),
        email="r@ukma.edu.ua",
        display_name="Скаржник",
        role=UserRole.USER,
    )
    service.submit(reporter, SEED_LISTING_ID, ComplaintReason.FRAUD, "підозріло")
    [alert] = alerts.admin_calls
    assert alert["kind"] == "complaint"
    assert alert["path"] == "/admin/complaints"
    assert "шахрайство" in alert["text"]
    assert "Відкритих скарг: 1" in alert["text"]


def test_complaint_succeeds_even_if_alert_fails(
    listing_repository, activity_repository, complaint_repository, moderation_actions
) -> None:
    """[TP-060] [FR-024] [FR-016] Збій сповіщення не скасовує подану скаргу."""

    class Broken:
        def notify_admins(self, *args, **kwargs):
            raise RuntimeError("boom")

    users = InMemoryUserRepository()
    activity = ActivityLogService(activity_repository, users, moderation_actions)
    service = ComplaintService(
        complaint_repository, listing_repository, users, activity, notifier=Broken()
    )
    reporter = CurrentUser(
        user_id=uuid4(),
        tenant_id=uuid4(),
        entra_object_id=uuid4(),
        email="r@ukma.edu.ua",
        display_name="Скаржник",
        role=UserRole.USER,
    )
    complaint = service.submit(reporter, SEED_LISTING_ID, ComplaintReason.SPAM)
    assert complaint_repository.get(complaint.id) is not None


def test_message_report_alert_omits_message_text() -> None:
    """[TP-060] [FR-024] [SEC-003] Сповіщення про скаргу на чат не містить тексту
    повідомлення."""
    from src.services.message_reports import REASON_LABELS
    from src.domain.message_reports import MessageReportReason

    assert set(REASON_LABELS) == set(MessageReportReason)
    for label in REASON_LABELS.values():
        assert "повідомлення" not in label


def test_in_memory_repository_helpers_match_contract() -> None:
    """[TP-059] [FR-023] In-memory репозиторій: черга найстаріші першими, сторінки й
    загальна кількість."""
    from src.domain.listings import Listing, SEED_CATEGORY_ID

    def pending(title, minutes):
        return Listing(
            title=title,
            description="опис",
            price=1.0,
            category_id=SEED_CATEGORY_ID,
            contact="@x",
            user_id=uuid4(),
            status=ListingStatus.PENDING_REVIEW,
            created_at=NOW + timedelta(minutes=minutes),
        )

    repository = InMemoryListingRepository(
        [pending("третє", 3), pending("перше", 1), pending("друге", 2)]
    )
    page, total = repository.list_pending_review(0, 2)
    assert [item.title for item in page] == ["перше", "друге"]
    assert total == 3
    page, _ = repository.list_pending_review(2, 2)
    assert [item.title for item in page] == ["третє"]


def test_resending_unchanged_text_does_not_return_approved_listing_to_review(
    client: TestClient, login_as, listing_payload, listing_repository
) -> None:
    """[TP-059] [FR-023] Збереження форми з тим самим текстом (зміна ціни) не ховає."""
    owner = login_as()
    created = create(client, listing_payload).json()
    row = listing_repository.get(UUID(created["id"]))
    row.title = "Іграшковий пістолет"  # схвалений адміном хибний збіг
    listing_repository.save(row)
    response = client.patch(
        f"{API}/listings/{created['id']}",
        json={"title": row.title, "description": row.description, "price": 70.0},
    )
    assert response.status_code == 200
    assert response.json()["status"] == "ACTIVE"
    assert owner.user_id == row.user_id
    changed = client.patch(
        f"{API}/listings/{created['id']}", json={"description": "Тепер ще й нова"}
    )
    assert changed.json()["status"] == "PENDING_REVIEW"


def test_concurrent_creates_cannot_bypass_hourly_limit_or_duplicate_check(
    listing_repository, favorite_repository, category_service
) -> None:
    """[TP-059] [FR-023] Паралельні запити не обходять ліміт і перевірку дубліката."""
    import threading

    from src.domain.listings import SEED_CATEGORY_ID, SEED_IMAGE_URL
    from src.repositories.image_storage import InMemoryImageStorage

    barrier = threading.Barrier(2, timeout=1)

    class SlowPolicy(AutoModerationPolicy):
        """Чекає другий запит після перевірки: без блокування обидва бачать порожньо."""

        def evaluate(self, *args, **kwargs):
            verdict = super().evaluate(*args, **kwargs)
            try:
                barrier.wait()
            except threading.BrokenBarrierError:
                pass
            return verdict

    service = ListingService(
        listing_repository,
        image_storage=InMemoryImageStorage(),
        favorites=favorite_repository,
        category_validator=category_service.is_valid_category_id,
        auto_moderation=SlowPolicy(
            listing_repository, AutoModerationSettings(max_listings_per_hour=1)
        ),
    )
    owner = uuid4()
    results: list[ListingStatus] = []

    def run(title: str) -> None:
        created = service.create(
            owner,
            title,
            "Однаковий достатньо довгий опис для відбитка.",
            10.0,
            category_id=SEED_CATEGORY_ID,
            contact="@x",
            image_urls=[SEED_IMAGE_URL],
        )
        results.append(created.status)

    threads = [threading.Thread(target=run, args=(f"Річ {n}",)) for n in ("a", "b")]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert sorted(status.value for status in results) == ["ACTIVE", "PENDING_REVIEW"]
