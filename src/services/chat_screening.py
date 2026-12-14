"""Авто-перевірка особистих повідомлень чату (FR-024).

Повідомлення нікуди не блокується й не змінюється: якщо воно спрацювало на правила
(стоп-слова, шахрайські фрази, масова розсилка), система створює для адміністратора
запис скарги без автора (`reason=AUTO`) зі знімком тексту й сповіщає адмінів у
Telegram. Це єдиний випадок, коли адміністратор бачить текст особистої розмови без
скарги учасника, тож він описаний у політиці конфіденційності (`/privacy`).
Текст повідомлення ніколи не потрапляє у сповіщення.
"""

import logging
from datetime import datetime, timedelta
from typing import Callable

from src.config import AutoModerationSettings
from src.domain.auto_moderation import (
    MASS_MESSAGE_WINDOW_MINUTES,
    ModerationFinding,
    ModerationVerdict,
    evaluate_chat_message,
    mass_message_finding,
)
from src.domain.conversations import Message
from src.domain.listings import utc_now
from src.domain.message_reports import (
    MESSAGE_REPORT_DETAILS_MAX_LENGTH,
    MessageReport,
    MessageReportReason,
    MessageReportStatus,
)
from src.repositories.conversations import ConversationRepository
from src.repositories.message_reports import MessageReportRepository
from src.services.notifications import AlertNotifier

logger = logging.getLogger(__name__)

# Скільки недавніх повідомлень відправника переглядаємо для виявлення розсилки.
RECENT_MESSAGES_LIMIT = 100


class ChatScreeningService:
    """Позначає підозрілі повідомлення для адміністратора (без блокування)."""

    def __init__(
        self,
        conversations: ConversationRepository,
        reports: MessageReportRepository,
        settings: AutoModerationSettings | None = None,
        notifier: AlertNotifier | None = None,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        self._conversations = conversations
        self._reports = reports
        self._settings = settings or AutoModerationSettings()
        self._notifier = notifier
        self._clock = clock

    def screen(self, message: Message) -> MessageReport | None:
        """Перевіряє щойно надіслане повідомлення; повертає створену позначку.

        Збій перевірки ніколи не ламає надсилання: помилки лише логуються.
        """
        if not self._settings.enabled:
            return None
        try:
            verdict = self._evaluate(message)
            if not verdict.flagged:
                return None
            if self._reports.find(message.message_id, None) is not None:
                return None
            report = self._reports.add(
                MessageReport(
                    message_id=message.message_id,
                    conversation_id=message.conversation_id,
                    reporter_id=None,
                    reported_user_id=message.sender_id,
                    body_snapshot=message.body,
                    reason=MessageReportReason.AUTO,
                    details=(verdict.reason_text() or "")[
                        :MESSAGE_REPORT_DETAILS_MAX_LENGTH
                    ],
                )
            )
            self._alert_admins(verdict)
            return report
        except Exception:  # noqa: BLE001 - перевірка другорядна для надсилання
            logger.exception("Не вдалося перевірити повідомлення чату")
            return None

    def _evaluate(self, message: Message) -> ModerationVerdict:
        verdict = evaluate_chat_message(message.body)
        since = self._clock() - timedelta(minutes=MASS_MESSAGE_WINDOW_MINUTES)
        recent = self._conversations.recent_sent(
            message.sender_id, since, RECENT_MESSAGES_LIMIT
        )
        mass: ModerationFinding | None = mass_message_finding(
            message.body,
            message.conversation_id,
            recent,
            self._settings.chat_mass_threshold,
        )
        if mass is None:
            return verdict
        return ModerationVerdict((*verdict.findings, mass))

    def _alert_admins(self, verdict: ModerationVerdict) -> None:
        """Telegram-сповіщення без тексту повідомлення."""
        if self._notifier is None:
            return
        open_count = len(self._reports.list_all(MessageReportStatus.OPEN))
        labels = ", ".join(sorted({item.label for item in verdict.findings}))
        self._notifier.notify_admins(
            "chat_auto_flag",
            f"🕵️ Автоматично позначено повідомлення в чаті ({labels}). "
            f"Відкритих скарг на чат: {open_count}.",
            "/admin/message-reports",
            "Відкрити скарги на чат",
        )
