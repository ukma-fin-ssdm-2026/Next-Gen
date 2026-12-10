"""Доменні помилки сповіщень і Telegram-прив'язки."""


class NotificationError(Exception):
    """Базова помилка сповіщень."""


class TelegramNotConfiguredError(NotificationError):
    """Telegram-бот не налаштовано на сервері."""


class InvalidTelegramLoginError(NotificationError):
    """Підпис Telegram Login відсутній, хибний або застарілий."""


class TelegramAlreadyLinkedError(NotificationError):
    """Цей Telegram-акаунт уже прив'язано до іншого користувача."""
