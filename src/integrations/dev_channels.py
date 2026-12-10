"""Локальні заглушки каналів сповіщень: пишуть у лог замість мережі."""

import logging

logger = logging.getLogger(__name__)


class DevEmailSender:
    def send(self, to_address: str, subject: str, body: str) -> bool:
        logger.warning("[DEV email] кому=%s тема=%r\n%s", to_address, subject, body)
        return True


class DevTelegramSender:
    def send(
        self,
        telegram_id: int,
        text: str,
        buttons: list[list[tuple[str, str]]] | None = None,
    ) -> bool:
        logger.warning(
            "[DEV telegram] chat=%s текст=%r кнопки=%s", telegram_id, text, buttons
        )
        return True
