"""Керування вебхуком Telegram-бота: `set`, `info` або `delete`.

Запуск (змінні беруться з `.env` контейнера):
    docker compose exec api python -m scripts.telegram_webhook set

Токен бота у вивід не потрапляє.
"""

import argparse
import json
import sys
from urllib import error, request

from src.config import NotificationSettings
from src.integrations.telegram import API_ROOT, SEND_TIMEOUT_SECONDS

WEBHOOK_PATH = "/api/v1/telegram/webhook"


def _call(token: str, method: str, payload: dict) -> dict:
    req = request.Request(  # noqa: S310 - фіксований https-хост
        f"{API_ROOT}/bot{token}/{method}",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with request.urlopen(  # nosec B310  # noqa: S310
            req, timeout=SEND_TIMEOUT_SECONDS
        ) as response:
            return json.load(response)
    except error.HTTPError as exc:
        return {"ok": False, "error_code": exc.code}
    except (error.URLError, TimeoutError, OSError) as exc:
        return {"ok": False, "error": type(exc).__name__}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["set", "info", "delete"])
    action = parser.parse_args(argv).action
    cfg = NotificationSettings.from_env()
    if not cfg.telegram_bot_token:
        print("Не задано TELEGRAM_BOT_TOKEN", file=sys.stderr)
        return 2
    if action == "set":
        if not cfg.telegram_enabled:
            print(
                "Потрібні TELEGRAM_BOT_TOKEN, TELEGRAM_BOT_USERNAME і "
                "TELEGRAM_WEBHOOK_SECRET",
                file=sys.stderr,
            )
            return 2
        if not cfg.app_url.startswith("https://"):
            print("FRONTEND_URL має бути https:// адресою сайту", file=sys.stderr)
            return 2
        url = f"{cfg.app_url}{WEBHOOK_PATH}"
        result = _call(
            cfg.telegram_bot_token,
            "setWebhook",
            {
                "url": url,
                "secret_token": cfg.telegram_webhook_secret,
                "allowed_updates": ["message"],
            },
        )
        print(f"Вебхук {url}: {result}")
    elif action == "delete":
        result = _call(cfg.telegram_bot_token, "deleteWebhook", {})
        print(result)
    else:
        info = _call(cfg.telegram_bot_token, "getWebhookInfo", {})
        print(json.dumps(info, ensure_ascii=False, indent=2))
        result = info
    return 0 if result.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
