"""Конфігурація застосунку зі змінних середовища."""

from dataclasses import dataclass
import os
from pathlib import Path
import tempfile
from urllib.parse import urlparse
from uuid import UUID


class ConfigurationError(RuntimeError):
    """Обов'язкова конфігурація відсутня або некоректна."""


def _required(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise ConfigurationError(f"Не задано {name}")
    return value


def _validate_url(value: str, name: str, *, allow_local_http: bool) -> str:
    parsed = urlparse(value)
    if not parsed.scheme or not parsed.netloc:
        raise ConfigurationError(f"{name} має бути абсолютним URL")
    is_local = parsed.hostname in {"localhost", "127.0.0.1"}
    if parsed.scheme != "https" and not (
        allow_local_http and parsed.scheme == "http" and is_local
    ):
        raise ConfigurationError(f"{name} має використовувати HTTPS")
    return value


def get_image_storage_dir() -> Path:
    """Повертає шлях до каталогу сховища зображень (поза writable layer контейнера)."""
    env_dir = os.getenv("IMAGE_STORAGE_DIR", "").strip()
    if env_dir:
        return Path(env_dir).resolve()
    return (Path(tempfile.gettempdir()) / "baraholka-uploads").resolve()


def get_review_min_count_to_display() -> int:
    """Мінімальна кількість видимих оцінок для публікації середнього."""
    name = "REVIEW_MIN_COUNT_TO_DISPLAY"
    raw = os.getenv(name, "1").strip()
    try:
        count = int(raw)
    except ValueError:
        raise ConfigurationError(f"{name} має бути додатним цілим числом") from None
    if count < 1:
        raise ConfigurationError(f"{name} має бути додатним цілим числом")
    return count


def get_admin_emails() -> frozenset[str]:
    """Читає ADMIN_EMAILS: адреси @ukma.edu.ua через кому, пробіл чи крапку з комою.

    Порожня або відсутня змінна означає, що адміністраторів немає. Некоректна
    адреса зупиняє роботу, щоб помилка в списку не залишилась непоміченою.
    """
    raw = os.getenv("ADMIN_EMAILS", "")
    emails: set[str] = set()
    for item in raw.replace(";", ",").replace("\n", ",").replace(" ", ",").split(","):
        email = item.strip().casefold()
        if not email:
            continue
        local_part, separator, domain = email.partition("@")
        if not local_part or separator != "@" or domain != "ukma.edu.ua":
            raise ConfigurationError(
                "ADMIN_EMAILS має містити лише адреси @ukma.edu.ua"
            )
        emails.add(email)
    return frozenset(emails)


def development_auth_enabled(settings: "EntraSettings") -> bool:
    """Allows the local login shortcut only in an explicitly local environment."""
    enabled = os.getenv("DEV_AUTH_ENABLED", "false").strip().casefold()
    if enabled not in {"1", "true", "yes"}:
        return False

    if os.getenv("APP_ENV", "").strip().casefold() != "development":
        raise ConfigurationError(
            "DEV_AUTH_ENABLED дозволено лише з APP_ENV=development"
        )

    local_hosts = {"localhost", "127.0.0.1"}
    frontend_host = urlparse(settings.frontend_url).hostname
    callback_host = urlparse(settings.redirect_uri).hostname
    if frontend_host not in local_hosts or callback_host not in local_hosts:
        raise ConfigurationError("Development auth дозволено лише для localhost URL")
    return True


@dataclass(frozen=True)
class EntraSettings:
    tenant_id: UUID
    client_id: str
    client_secret: str
    redirect_uri: str
    frontend_url: str
    session_cookie_secure: bool
    session_ttl_seconds: int = 8 * 60 * 60
    oidc_flow_ttl_seconds: int = 10 * 60

    @property
    def issuer(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}/v2.0"

    @property
    def authority(self) -> str:
        return f"https://login.microsoftonline.com/{self.tenant_id}"

    @classmethod
    def from_env(cls) -> "EntraSettings":
        try:
            tenant_id = UUID(_required("MICROSOFT_TENANT_ID"))
        except ValueError as exc:
            raise ConfigurationError("MICROSOFT_TENANT_ID має бути UUID") from exc

        redirect_uri = _validate_url(
            _required("MICROSOFT_REDIRECT_URI"),
            "MICROSOFT_REDIRECT_URI",
            allow_local_http=True,
        )
        frontend_url = _validate_url(
            os.getenv("FRONTEND_URL", "http://localhost:5173").strip(),
            "FRONTEND_URL",
            allow_local_http=True,
        )
        secure_value = os.getenv("SESSION_COOKIE_SECURE")
        if secure_value is None:
            cookie_secure = redirect_uri.startswith("https://")
        elif secure_value.casefold() in {"1", "true", "yes"}:
            cookie_secure = True
        elif secure_value.casefold() in {"0", "false", "no"}:
            cookie_secure = False
        else:
            raise ConfigurationError("SESSION_COOKIE_SECURE має бути true або false")
        if redirect_uri.startswith("https://") and not cookie_secure:
            raise ConfigurationError(
                "HTTPS redirect URI вимагає SESSION_COOKIE_SECURE=true"
            )
        return cls(
            tenant_id=tenant_id,
            client_id=_required("MICROSOFT_CLIENT_ID"),
            client_secret=_required("MICROSOFT_CLIENT_SECRET"),
            redirect_uri=redirect_uri,
            frontend_url=frontend_url,
            session_cookie_secure=cookie_secure,
        )


@dataclass(frozen=True)
class NotificationSettings:
    """Канали сповіщень про нові повідомлення; кожен канал вмикається змінними.

    Без `SMTP_HOST` не надсилається email, без `TELEGRAM_BOT_TOKEN` — Telegram.
    """

    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_starttls: bool = True
    telegram_bot_token: str = ""
    telegram_bot_username: str = ""
    telegram_webhook_secret: str = ""
    min_interval_seconds: int = 600
    # Мінімальний інтервал між однотипними сповіщеннями адміністраторів у Telegram
    # (оголошення в черзі, скарги), щоб потік скарг не засипав їх.
    admin_alert_interval_seconds: int = 60
    app_url: str = "http://localhost:5173"
    # Лише локально: обидва канали «підключені», а відправки пишуться в лог.
    dev_fake: bool = False

    @property
    def email_enabled(self) -> bool:
        return self.dev_fake or bool(self.smtp_host and self.smtp_from)

    @property
    def telegram_enabled(self) -> bool:
        return self.dev_fake or bool(
            self.telegram_bot_token
            and self.telegram_bot_username
            and self.telegram_webhook_secret
        )

    @classmethod
    def from_env(cls) -> "NotificationSettings":
        def _int(name: str, default: int, minimum: int) -> int:
            raw = os.getenv(name, str(default)).strip()
            try:
                value = int(raw)
            except ValueError:
                raise ConfigurationError(f"{name} має бути цілим числом") from None
            if value < minimum:
                raise ConfigurationError(f"{name} має бути не менше {minimum}")
            return value

        starttls = os.getenv("SMTP_STARTTLS", "true").strip().casefold()
        if starttls not in {"1", "true", "yes", "0", "false", "no"}:
            raise ConfigurationError("SMTP_STARTTLS має бути true або false")
        dev_fake = os.getenv("DEV_FAKE_NOTIFICATIONS", "false").strip().casefold()
        if dev_fake in {"1", "true", "yes"} and (
            os.getenv("APP_ENV", "").strip().casefold() != "development"
        ):
            raise ConfigurationError(
                "DEV_FAKE_NOTIFICATIONS дозволено лише з APP_ENV=development"
            )
        return cls(
            dev_fake=dev_fake in {"1", "true", "yes"},
            smtp_host=os.getenv("SMTP_HOST", "").strip(),
            smtp_port=_int("SMTP_PORT", 587, 1),
            smtp_user=os.getenv("SMTP_USER", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", ""),
            smtp_from=os.getenv("SMTP_FROM", "").strip(),
            smtp_starttls=starttls in {"1", "true", "yes"},
            telegram_bot_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_bot_username=os.getenv("TELEGRAM_BOT_USERNAME", "")
            .strip()
            .lstrip("@"),
            telegram_webhook_secret=os.getenv("TELEGRAM_WEBHOOK_SECRET", "").strip(),
            min_interval_seconds=_int("NOTIFY_MIN_INTERVAL_SECONDS", 600, 0),
            admin_alert_interval_seconds=_int("ADMIN_ALERT_INTERVAL_SECONDS", 60, 0),
            app_url=os.getenv("FRONTEND_URL", "http://localhost:5173")
            .strip()
            .rstrip("/"),
        )


@dataclass(frozen=True)
class AutoModerationSettings:
    """Налаштування авто-модерації оголошень (FR-023).

    Вимкнення (`AUTO_MODERATION_ENABLED=false`) повертає стару поведінку:
    нові оголошення одразу публікуються. Це аварійний вимикач на випадок
    хибних спрацювань.
    """

    enabled: bool = True
    max_listings_per_hour: int = 10
    allowed_hosts: tuple[str, ...] = ()
    # Скільки різних розмов за годину з однаковим довгим текстом — «розсилка» (FR-024).
    chat_mass_threshold: int = 5

    @classmethod
    def from_env(cls) -> "AutoModerationSettings":
        enabled = os.getenv("AUTO_MODERATION_ENABLED", "true").strip().casefold()
        if enabled not in {"1", "true", "yes", "0", "false", "no"}:
            raise ConfigurationError("AUTO_MODERATION_ENABLED має бути true або false")
        raw = os.getenv("AUTO_MODERATION_MAX_LISTINGS_PER_HOUR", "10").strip()
        try:
            limit = int(raw)
        except ValueError:
            raise ConfigurationError(
                "AUTO_MODERATION_MAX_LISTINGS_PER_HOUR має бути цілим числом"
            ) from None
        if limit < 1:
            raise ConfigurationError(
                "AUTO_MODERATION_MAX_LISTINGS_PER_HOUR має бути не менше 1"
            )
        raw_mass = os.getenv("AUTO_MODERATION_CHAT_MASS_THRESHOLD", "5").strip()
        try:
            mass = int(raw_mass)
        except ValueError:
            raise ConfigurationError(
                "AUTO_MODERATION_CHAT_MASS_THRESHOLD має бути цілим числом"
            ) from None
        if mass < 2:
            raise ConfigurationError(
                "AUTO_MODERATION_CHAT_MASS_THRESHOLD має бути не менше 2"
            )
        # Посилання на власний сайт не вважається спамом.
        host = urlparse(os.getenv("FRONTEND_URL", "").strip()).hostname
        return cls(
            enabled=enabled in {"1", "true", "yes"},
            max_listings_per_hour=limit,
            allowed_hosts=(host,) if host else (),
            chat_mass_threshold=mass,
        )
