"""Ліміт частоти сповіщень: не частіше одного на розмову за інтервал."""

from datetime import datetime, timedelta
from threading import Lock
from typing import Protocol
from uuid import UUID


class NotificationThrottle(Protocol):
    """Контракт: атомарно вирішує, чи можна сповіщати одержувача про розмову."""

    def try_acquire(
        self,
        recipient_id: UUID,
        conversation_id: UUID,
        now: datetime,
        min_interval: timedelta,
    ) -> bool:
        """True, якщо сповіщення дозволено, і фіксує `now` як останнє."""
        ...


class InMemoryNotificationThrottle:
    """Ізольований ліміт для тестів і запуску без PostgreSQL."""

    def __init__(self) -> None:
        self._last: dict[tuple[UUID, UUID], datetime] = {}
        self._lock = Lock()

    def try_acquire(
        self,
        recipient_id: UUID,
        conversation_id: UUID,
        now: datetime,
        min_interval: timedelta,
    ) -> bool:
        key = (recipient_id, conversation_id)
        with self._lock:
            last = self._last.get(key)
            if last is not None and now - last < min_interval:
                return False
            self._last[key] = now
            return True
