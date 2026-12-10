"""Telegram Bot API: надсилання повідомлень ботом."""

import json
import logging
from urllib import error, request

logger = logging.getLogger(__name__)

SEND_TIMEOUT_SECONDS = 10
API_ROOT = "https://api.telegram.org"


def call_bot_api(bot_token: str, method: str, payload: dict) -> bool:
    """Викликає метод Bot API; токен є в URL, тому помилки логуються без нього."""
    req = request.Request(  # noqa: S310 - фіксований https-хост
        f"{API_ROOT}/bot{bot_token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(  # nosec B310  # noqa: S310
            req, timeout=SEND_TIMEOUT_SECONDS
        ):
            return True
    except (error.URLError, TimeoutError, OSError) as exc:
        logger.warning("Telegram %s не вдалося: %s", method, type(exc).__name__)
        return False


class TelegramSender:
    """Надсилає текст користувачу через Bot API; помилки лише логуються."""

    def __init__(self, bot_token: str) -> None:
        self._token = bot_token

    def send(
        self,
        telegram_id: int,
        text: str,
        buttons: list[list[tuple[str, str]]] | None = None,
    ) -> bool:
        """`buttons` — рядки кнопок-посилань `(підпис, https-url)` під текстом."""
        payload: dict = {
            "chat_id": telegram_id,
            "text": text,
            "disable_web_page_preview": True,
        }
        if buttons:
            payload["reply_markup"] = {
                "inline_keyboard": [
                    [{"text": label, "url": url} for label, url in row]
                    for row in buttons
                ]
            }
        return call_bot_api(self._token, "sendMessage", payload)
