"""Тести авто-перевірки особистих повідомлень чату (FR-024).

Повідомлення не блокується: підозріле дістає для адміністратора запис скарги без
автора (`AUTO`) зі знімком тексту та Telegram-сповіщення без цього тексту.
"""

import pytest

from src.config import AutoModerationSettings
from src.domain.exceptions import InvalidComplaintError
from src.domain.message_reports import MessageReportReason, MessageReportStatus
from src.domain.users import CurrentUser, UserRole
from src.repositories.message_reports import InMemoryMessageReportRepository
from src.repositories.moderation import InMemoryModerationActionRepository
from src.services.activity import ActivityLogService
from src.services.chat_screening import ChatScreeningService
from src.services.conversations import ConversationService
from src.services.message_reports import MessageReportService
from tests.test_conversations import _Chat

LONG_TEXT = "Привіт! Продаю термінову знижку на всі товари, пиши мені в особисті."


class FakeAlerts:
    def __init__(self) -> None:
        self.admin_calls: list[dict] = []

    def notify_admins(self, kind, text, path, button, key="") -> int:
        self.admin_calls.append({"kind": kind, "text": text, "path": path})
        return 1

    def notify_user(self, *args, **kwargs) -> bool:
        return True


class Screened:
    """Чат із підключеною авто-перевіркою й сховищем скарг."""

    def __init__(self, settings: AutoModerationSettings | None = None) -> None:
        self.chat = _Chat()
        self.reports = InMemoryMessageReportRepository()
        self.alerts = FakeAlerts()
        self.screening = ChatScreeningService(
            self.chat.repo,
            self.reports,
            settings or AutoModerationSettings(chat_mass_threshold=5),
            notifier=self.alerts,
            clock=self.chat.clock,
        )
        self.service = ConversationService(
            self.chat.repo,
            self.chat.listings,
            self.chat.users,
            ActivityLogService(
                self.chat.events,
                self.chat.users,
                InMemoryModerationActionRepository(),
            ),
            clock=self.chat.clock,
            screener=self.screening.screen,
        )

    def start(self, buyer: CurrentUser, text: str, seller_name: str = "Продавець"):
        seller = self.chat.user(seller_name)
        listing = self.chat.listing(seller)
        return self.service.start_from_listing(buyer, listing.id, text)


def test_stop_word_message_is_flagged_for_admin_but_still_delivered() -> None:
    """[TP-061] [FR-024] Шахрайське повідомлення доходить, а адмін отримує позначку."""
    env = Screened()
    buyer = env.chat.user("Покупець")
    result = env.start(buyer, "Потрібна передоплата на картку, тоді відправлю")
    [report] = env.reports.list_all()
    assert report.reason == MessageReportReason.AUTO
    assert report.reporter_id is None
    assert report.reported_user_id == buyer.user_id
    assert report.status == MessageReportStatus.OPEN
    assert "передоплата" in report.body_snapshot
    assert "Ознаки шахрайства" in report.details
    assert result.created is True  # повідомлення не заблоковано
    [alert] = env.alerts.admin_calls
    assert alert["kind"] == "chat_auto_flag"
    assert alert["path"] == "/admin/message-reports"
    assert "передоплата" not in alert["text"]  # тексту чату в сповіщенні немає


def test_clean_message_creates_no_report() -> None:
    """[TP-061] [FR-024] Звичайне повідомлення не позначається."""
    env = Screened()
    buyer = env.chat.user("Покупець")
    env.start(buyer, "Добрий день! Калькулятор ще актуальний?")
    assert env.reports.list_all() == []
    assert env.alerts.admin_calls == []


def test_mass_messaging_is_flagged_on_threshold() -> None:
    """[TP-061] [FR-024] Той самий довгий текст у 5 різних розмовах — розсилка."""
    env = Screened()
    buyer = env.chat.user("Розсилальник")
    for index in range(4):
        env.start(buyer, LONG_TEXT, f"Продавець {index}")
        assert env.reports.list_all() == []
    env.start(buyer, LONG_TEXT, "Продавець 4")
    [report] = env.reports.list_all()
    assert "Масова розсилка" in report.details
    assert report.reported_user_id == buyer.user_id


def test_short_repeated_greeting_is_not_mass_messaging() -> None:
    """[TP-061] [FR-024] «Ще актуально?» різним продавцям не вважається розсилкою."""
    env = Screened()
    buyer = env.chat.user("Покупець")
    for index in range(7):
        env.start(buyer, "Ще актуально?", f"Продавець {index}")
    assert env.reports.list_all() == []


def test_screening_is_idempotent_per_message() -> None:
    """[TP-061] [FR-024] Повторна перевірка того самого повідомлення не дублює запис."""
    env = Screened()
    buyer = env.chat.user("Покупець")
    result = env.start(buyer, "Куплю зброю недорого")
    message = env.chat.repo.get_message(
        result.conversation_id, result.message.message_id
    )
    assert env.screening.screen(message) is None
    assert len(env.reports.list_all()) == 1


def test_disabled_screening_flags_nothing() -> None:
    """[TP-061] [FR-024] AUTO_MODERATION_ENABLED=false вимикає й перевірку чату."""
    env = Screened(AutoModerationSettings(enabled=False))
    buyer = env.chat.user("Покупець")
    env.start(buyer, "Потрібна передоплата")
    assert env.reports.list_all() == []


def test_screening_failure_never_breaks_sending() -> None:
    """[TP-061] [FR-024] Збій перевірки не заважає надіслати повідомлення."""
    env = Screened()

    def broken(message):
        raise RuntimeError("boom")

    env.service._screener = broken
    buyer = env.chat.user("Покупець")
    assert env.start(buyer, "Привіт, цікавить калькулятор").created is True


def test_admin_sees_auto_flag_without_reporter_and_users_cannot_forge_it() -> None:
    """[TP-061] [FR-024] [SEC-003] AUTO без автора видно адміну; вручну не подати."""
    env = Screened()
    buyer = env.chat.user("Покупець")
    result = env.start(buyer, "Допоможу зі шахрайством, швидкий заробіток")
    admin = CurrentUser(
        user_id=env.chat.user("Адмін").user_id,
        tenant_id=buyer.tenant_id,
        entra_object_id=buyer.entra_object_id,
        email="admin@ukma.edu.ua",
        display_name="Адмін",
        role=UserRole.ADMIN,
    )
    reports = MessageReportService(env.reports, env.chat.repo, env.chat.users)
    [view] = reports.list_reports(admin)
    assert view.reporter_name is None
    assert view.reported_name == "Покупець"
    seller = env.chat.repo.get(result.conversation_id)
    assert seller is not None
    participant_id = (
        seller.user_high_id
        if seller.user_low_id == buyer.user_id
        else seller.user_low_id
    )
    participant = CurrentUser(
        user_id=participant_id,
        tenant_id=buyer.tenant_id,
        entra_object_id=buyer.entra_object_id,
        email="p@ukma.edu.ua",
        display_name="Продавець",
        role=UserRole.USER,
    )
    with pytest.raises(InvalidComplaintError):
        reports.submit(
            participant,
            result.conversation_id,
            result.message.message_id,
            MessageReportReason.AUTO,
        )
