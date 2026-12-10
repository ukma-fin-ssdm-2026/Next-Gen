"""Доменні помилки сповіщень і Telegram-прив'язки."""


class NotificationError(Exception):
    """Базова помилка сповіщень."""


class TelegramNotConfiguredError(NotificationError):
    """Telegram-бот не налаштовано на сервері."""


class InvalidLinkTokenError(NotificationError):
    """Токен прив'язки Telegram невідомий, використаний або прострочений."""


class TelegramAlreadyLinkedError(NotificationError):
    """Цей Telegram-акаунт уже прив'язано до іншого користувача."""


class ContactRequiredError(NotificationError):
    """Не можна сховати і пошту, і Telegram: покупець має бачити хоч один."""
