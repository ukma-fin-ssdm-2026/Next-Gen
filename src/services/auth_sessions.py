"""Короткоживучі OIDC-потоки та непрозорі серверні сесії."""

from dataclasses import dataclass
from secrets import token_urlsafe
from threading import Lock
import time
from typing import Any, Protocol
from uuid import UUID


class AuthSessionStore(Protocol):
    """Сховище серверних сесій: у пам'яті (тести) або в PostgreSQL (воркери)."""

    def create(self, user_id: UUID) -> str: ...

    def resolve(self, token: str) -> UUID | None: ...

    def revoke(self, token: str) -> None: ...

    def revoke_user(self, user_id: UUID) -> int: ...


class OidcFlowStore(Protocol):
    """Сховище стану OIDC-входу між редіректом на Microsoft і поверненням."""

    def save(self, state: str, flow: dict[str, Any]) -> None: ...

    def pop(self, state: str) -> dict[str, Any] | None: ...


@dataclass(frozen=True)
class _ExpiringValue:
    value: Any
    expires_at: float


class InMemoryOidcFlowStore:
    """Зберігає MSAL flow на сервері; для production замінюється Redis."""

    def __init__(self, ttl_seconds: int = 600) -> None:
        self._ttl_seconds = ttl_seconds
        self._flows: dict[str, _ExpiringValue] = {}
        self._lock = Lock()

    def save(self, state: str, flow: dict[str, Any]) -> None:
        now = time.monotonic()
        with self._lock:
            self._purge_expired(now)
            self._flows[state] = _ExpiringValue(
                value=flow,
                expires_at=now + self._ttl_seconds,
            )

    def pop(self, state: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._flows.pop(state, None)
        if item is None or item.expires_at <= time.monotonic():
            return None
        return item.value

    def _purge_expired(self, now: float) -> None:
        """Прибирає покинуті потоки, щоб словник не ріс без меж (REL-07)."""
        expired = [key for key, item in self._flows.items() if item.expires_at <= now]
        for key in expired:
            del self._flows[key]


class InMemoryAuthSessionStore:
    """Зберігає на сервері зв'язок cookie із локальним User."""

    def __init__(self, ttl_seconds: int = 8 * 60 * 60) -> None:
        self._ttl_seconds = ttl_seconds
        self._sessions: dict[str, _ExpiringValue] = {}
        self._lock = Lock()

    def create(self, user_id: UUID) -> str:
        token = token_urlsafe(32)
        with self._lock:
            self._sessions[token] = _ExpiringValue(
                value=user_id,
                expires_at=time.monotonic() + self._ttl_seconds,
            )
        return token

    def resolve(self, token: str) -> UUID | None:
        with self._lock:
            item = self._sessions.get(token)
            if item is not None and item.expires_at <= time.monotonic():
                self._sessions.pop(token, None)
                item = None
        return None if item is None else item.value

    def revoke(self, token: str) -> None:
        with self._lock:
            self._sessions.pop(token, None)

    def revoke_user(self, user_id: UUID) -> int:
        """Відкликає всі сесії користувача і повертає їх кількість (FR-013)."""
        with self._lock:
            tokens = [
                token for token, item in self._sessions.items() if item.value == user_id
            ]
            for token in tokens:
                self._sessions.pop(token, None)
        return len(tokens)
