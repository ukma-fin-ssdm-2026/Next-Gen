"""Схеми налаштувань сповіщень і Telegram-прив'язки."""

from pydantic import BaseModel, ConfigDict, Field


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
    telegram: TelegramState


class NotificationSettingsUpdate(BaseModel):
    """Часткове оновлення: передані поля змінюються."""

    email_enabled: bool | None = None
    telegram_enabled: bool | None = None
    telegram_contact_hidden: bool | None = Field(
        None, description="Лише приховати/показати Telegram; змінити його не можна"
    )


class TelegramLoginPayload(BaseModel):
    """Дані Telegram Login Widget; додаткові поля потрібні для перевірки підпису."""

    model_config = ConfigDict(extra="allow")

    id: int = Field(..., description="Telegram ID")
    auth_date: int = Field(..., description="Час входу (unix)")
    hash: str = Field(..., min_length=1, max_length=128, description="Підпис Telegram")
    first_name: str | None = Field(None, max_length=256)
    last_name: str | None = Field(None, max_length=256)
    username: str | None = Field(None, max_length=64)
    photo_url: str | None = Field(None, max_length=500)
