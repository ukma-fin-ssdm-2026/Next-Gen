"""Сховище одноразових токенів прив'язки Telegram (зберігається лише хеш)."""

from datetime import datetime
from threading import Lock
from typing import Protocol
from uuid import UUID


class TelegramLinkRepository(Protocol):
    """Один активний токен на користувача; використання знищує його."""

    def issue(
        self, user_id: UUID, token_hash: str, expires_at: datetime, now: datetime
    ) -> None:
        """Замінює активний токен користувача новим і прибирає прострочені."""
        ...

    def consume(self, token_hash: str, now: datetime) -> UUID | None:
        """Атомарно знищує непростроченого токена й повертає його користувача."""
        ...


class InMemoryTelegramLinkRepository:
    """Ізольоване сховище для тестів і запуску без PostgreSQL."""

    def __init__(self) -> None:
        self._by_hash: dict[str, tuple[UUID, datetime]] = {}
        self._lock = Lock()

    def issue(
        self, user_id: UUID, token_hash: str, expires_at: datetime, now: datetime
    ) -> None:
        with self._lock:
            self._by_hash = {
                key: value
                for key, value in self._by_hash.items()
                if value[0] != user_id and value[1] > now
            }
            self._by_hash[token_hash] = (user_id, expires_at)

    def consume(self, token_hash: str, now: datetime) -> UUID | None:
        with self._lock:
            entry = self._by_hash.pop(token_hash, None)
        if entry is None or entry[1] <= now:
            return None
        return entry[0]
