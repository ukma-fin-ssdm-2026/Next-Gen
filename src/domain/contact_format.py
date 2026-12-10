"""Формат контакту оголошення: основний рядок плюс телефон і локація окремими рядками.

Той самий формат пакує фронтенд (`packContact` в App.tsx).
"""

import re

from src.domain.users import User

PHONE_PREFIX = "Тел.: "
LOCATION_PREFIX = "Локація: "

PHONE_ERROR = "Перевірте номер телефону"
_PHONE_CHARS = re.compile(r"^\+?[0-9\s()\-]+$")


def phone_error(raw: str) -> str | None:
    """Текст помилки для номера телефону або None, якщо номер правдоподібний.

    Той самий розбір робить фронтенд (`phoneError` в phone.ts). Номер може бути
    будь-якої країни: лише цифри, пробіли, дужки, дефіс і «+» на початку, від 7
    до 15 цифр, не самі нулі. Єдина країнова перевірка — для +380
    (рівно 12 цифр), щоб відсікати очевидні помилки в українських номерах.
    """
    value = raw.strip()
    if not value:
        return None
    if not _PHONE_CHARS.match(value):
        return PHONE_ERROR
    digits = re.sub(r"\D", "", value)
    if not 7 <= len(digits) <= 15 or not digits.strip("0"):
        return PHONE_ERROR
    if value.startswith("+380") and (len(digits) != 12 or not digits[3:].strip("0")):
        return PHONE_ERROR
    return None


def validate_contact_phone(contact: str) -> str:
    """Перевіряє рядок телефону всередині пакованого контакту (pydantic)."""
    for line in contact.split("\n"):
        value = line.strip()
        if value.startswith(PHONE_PREFIX):
            message = phone_error(value[len(PHONE_PREFIX) :])
            if message:
                raise ValueError(message)
    return contact


def filter_contact(raw: str, seller: User) -> str:
    """Прибирає з контакту оголошення те, що продавець приховав у профілі."""
    handle = (
        f"@{seller.telegram_username}".casefold() if seller.telegram_username else ""
    )
    kept: list[str] = []
    for line in raw.split("\n"):
        value = line.strip()
        if not value:
            continue
        if value.startswith(PHONE_PREFIX):
            if seller.phone_contact_hidden:
                continue
        elif value.startswith(LOCATION_PREFIX):
            if seller.location_contact_hidden:
                continue
        elif seller.email_is_hidden() and value.casefold() == seller.email.casefold():
            continue
        elif seller.telegram_contact_hidden and handle and value.casefold() == handle:
            continue
        kept.append(value)
    return "\n".join(kept)
