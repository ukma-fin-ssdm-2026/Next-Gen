"""Telegram: перевірка підпису Login Widget і надсилання повідомлень ботом."""

import hashlib
import hmac
import json
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from urllib import error, request

from src.domain.notifications import InvalidTelegramLoginError

logger = logging.getLogger(__name__)

LOGIN_MAX_AGE_SECONDS = 24 * 60 * 60
SEND_TIMEOUT_SECONDS = 10
_API_ROOT = "https://api.telegram.org"


@dataclass(frozen=True)
class TelegramIdentity:
    """Перевірена ідентичність із Telegram Login Widget."""

    telegram_id: int
    username: str | None
    first_name: str


def verify_login(
    data: Mapping[str, object],
    bot_token: str,
    *,
    now: datetime,
    max_age_seconds: int = LOGIN_MAX_AGE_SECONDS,
) -> TelegramIdentity:
    """Перевіряє HMAC-підпис за https://core.telegram.org/widgets/login.

    Підписаний рядок — усі поля, крім `hash`, відсортовані за ключем у вигляді
    `key=value` через `\\n`; ключ HMAC — SHA-256 від токена бота.
    """
    received = str(data.get("hash", ""))
    if not received:
        raise InvalidTelegramLoginError("Немає підпису Telegram")
    fields = {k: v for k, v in data.items() if k != "hash" and v is not None}
    check_string = "\n".join(f"{key}={fields[key]}" for key in sorted(fields))
    secret = hashlib.sha256(bot_token.encode("utf-8")).digest()
    expected = hmac.new(secret, check_string.encode("utf-8"), hashlib.sha256)
    if not hmac.compare_digest(expected.hexdigest(), received):
        raise InvalidTelegramLoginError("Некоректний підпис Telegram")
    try:
        auth_date = int(str(fields["auth_date"]))
        telegram_id = int(str(fields["id"]))
    except (KeyError, ValueError):
        raise InvalidTelegramLoginError("Некоректні дані Telegram") from None
    if now.timestamp() - auth_date > max_age_seconds:
        raise InvalidTelegramLoginError("Дані входу Telegram застаріли")
    username = str(fields["username"]) if fields.get("username") else None
    return TelegramIdentity(
        telegram_id=telegram_id,
        username=username,
        first_name=str(fields.get("first_name", "")),
    )


class TelegramSender:
    """Надсилає текст користувачу через Bot API; помилки лише логуються."""

    def __init__(self, bot_token: str) -> None:
        self._token = bot_token

    def send(self, telegram_id: int, text: str) -> bool:
        payload = json.dumps(
            {"chat_id": telegram_id, "text": text, "disable_web_page_preview": True}
        ).encode("utf-8")
        req = request.Request(  # noqa: S310 - фіксований https-хост
            f"{_API_ROOT}/bot{self._token}/sendMessage",
            data=payload,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with request.urlopen(  # nosec B310  # noqa: S310
                req, timeout=SEND_TIMEOUT_SECONDS
            ):
                return True
        except (error.URLError, TimeoutError, OSError) as exc:
            # Токен є в URL, тому логуємо лише тип помилки, а не саму помилку.
            logger.warning("Telegram sendMessage не вдалося: %s", type(exc).__name__)
            return False
