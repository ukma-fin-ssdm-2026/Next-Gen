"""Схеми налаштувань сповіщень і Telegram-прив'язки."""

from pydantic import BaseModel, Field


class TelegramState(BaseModel):
    available: bool = Field(..., description="Чи налаштовано Telegram-бота на сервері")
    bot_username: str | None = Field(
        None, description="Username бота для віджета входу"
    )
    linked: bool = Field(..., description="Чи прив'язано Telegram до акаунта")
    username: str | None = Field(None, description="Telegram username без @")
    contact_hidden: bool = Field(
        ..., description="Чи прихований Telegram у контактах оголошень"
    )


class NotificationSettingsResponse(BaseModel):
    email_available: bool = Field(..., description="Чи налаштовано SMTP на сервері")
    email: str = Field(..., description="Адреса, на яку надходять листи")
    email_enabled: bool = Field(..., description="Чи ввімкнено сповіщення на email")
    telegram_enabled: bool = Field(
        ..., description="Чи ввімкнено сповіщення в Telegram"
    )
    email_contact_hidden: bool = Field(
        ..., description="Чи прихована пошта в контактах (коли видно Telegram)"
    )
    phone_contact_hidden: bool = Field(
        ..., description="Чи прихований телефон у контактах оголошень"
    )
    location_contact_hidden: bool = Field(
        ..., description="Чи прихована локація у контактах оголошень"
    )
    telegram: TelegramState


class NotificationSettingsUpdate(BaseModel):
    """Часткове оновлення: передані поля змінюються."""

    email_enabled: bool | None = None
    telegram_enabled: bool | None = None
    telegram_contact_hidden: bool | None = Field(
        None, description="Лише приховати/показати Telegram; змінити його не можна"
    )
    email_contact_hidden: bool | None = Field(
        None,
        description="Приховати пошту акаунта в контактах оголошень",
    )
    phone_contact_hidden: bool | None = Field(
        None, description="Приховати телефон у контактах оголошень"
    )
    location_contact_hidden: bool | None = Field(
        None, description="Приховати локацію в контактах оголошень"
    )


class TelegramLinkResponse(BaseModel):
    """Одноразове посилання на бота для прив'язки Telegram."""

    url: str = Field(..., description="Посилання t.me на бота з одноразовим токеном")
    expires_in_seconds: int = Field(..., description="Скільки секунд посилання діє")
