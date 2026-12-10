"""Перевірка телефону в контактах (FR-010, FR-014)."""

import pytest
from pydantic import ValidationError

from src.api.schemas.listings import ListingUpdate
from src.api.schemas.users import ProfileUpdate

from src.domain.contact_format import PHONE_PREFIX, phone_error, validate_contact_phone


@pytest.mark.parametrize(
    "value",
    [
        "+380501234567",
        "+38 (050) 123-45-67",
        "0501234567",
        "050 123 45 67",
        "+48 600 123 456",
        "+380777777777",
        "+380 77 777 77 77",
        "+1 (415) 555-2671",
        "4155552671",
        "",
    ],
)
def test_valid_phone_numbers(value: str) -> None:
    """[FR-010] Правдоподібні українські та міжнародні номери проходять."""
    assert phone_error(value) is None


@pytest.mark.parametrize(
    "value",
    [
        "+3800000000000",
        "+380000000000",
        "0000000000",
        "+380501234",
        "123456",
        "+1234567890123456",
        "+1",
        "телефон",
        "+380 50 123 45 6a",
    ],
)
def test_invalid_phone_numbers(value: str) -> None:
    """[FR-010] Нулі, зайві/бракуючі цифри й літери відхиляються."""
    assert phone_error(value)


def test_validate_contact_phone_checks_only_phone_line() -> None:
    """[FR-010] Перевіряється лише рядок телефону пакованого контакту."""
    ok = f"user@ukma.edu.ua\n{PHONE_PREFIX}+380501234567\nЛокація: Київ"
    assert validate_contact_phone(ok) == ok
    with pytest.raises(ValueError):
        validate_contact_phone(f"user@ukma.edu.ua\n{PHONE_PREFIX}+3800000000000")


def test_schemas_reject_bad_phone() -> None:
    """[FR-010] [FR-014] Схеми профілю й оголошення відхиляють хибний номер."""
    bad = f"a@ukma.edu.ua\n{PHONE_PREFIX}+3800000000000"
    with pytest.raises(ValidationError):
        ProfileUpdate(contact=bad)
    with pytest.raises(ValidationError):
        ListingUpdate(contact=bad)
    assert ProfileUpdate(contact=None).contact is None
    good = f"a@ukma.edu.ua\n{PHONE_PREFIX}0501234567"
    assert ListingUpdate(contact=good).contact == good
