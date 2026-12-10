"""Контракт формату контакту між бекендом і фронтендом (FR-010)."""

import re
from pathlib import Path

from src.domain.contact_format import LOCATION_PREFIX, PHONE_PREFIX

FRONTEND_FORMAT = Path(__file__).resolve().parents[1] / "frontend/src/contactFormat.ts"


def _frontend_constant(name: str) -> str:
    source = FRONTEND_FORMAT.read_text(encoding="utf-8")
    match = re.search(rf'export const {name} = "([^"]*)";', source)
    assert match, f"{name} не знайдено у contactFormat.ts"
    return match.group(1)


def test_prefixes_match_frontend() -> None:
    """[FR-010] Префікси телефону й локації однакові на сервері та у фронтенді."""
    assert _frontend_constant("PHONE_PREFIX") == PHONE_PREFIX
    assert _frontend_constant("LOCATION_PREFIX") == LOCATION_PREFIX
