"""Тест надійності очищення файлів зображень (Лаб 9, REL-06).

Несправність: помилка видалення файлу ковталася порожнім `except: pass`.
Обрано безпечну відмову з журналом: основна операція користувача не падає,
але оператор бачить, що файл лишився на диску.
"""

import logging

import pytest

from src.repositories.image_storage import InMemoryImageStorage


def test_failed_blob_delete_is_logged_not_raised(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """[FR-002] [TP-037]
    Збій видалення файлу не зриває операцію, але потрапляє в журнал (REL-06).
    """
    storage = InMemoryImageStorage()

    def failing_delete(key: str) -> None:
        raise PermissionError("read-only volume")

    storage._delete_blob = failing_delete  # type: ignore[method-assign]

    with caplog.at_level(logging.WARNING, logger="src.repositories.image_storage"):
        storage._safe_delete_blob("images/orphan.webp")

    assert "images/orphan.webp" in caplog.text
