"""PostgreSQL-сховища сесій і OIDC-стану, спільні для всіх воркерів API.

Токен сесії віддається клієнту лише в cookie; у БД лежить sha256-хеш, тож витік
таблиці не дає змоги підробити сесію. Кожна змінювальна дія комітить одразу: відповідь
(наприклад, редірект із новим cookie) може дійти до браузера раніше, ніж закриється
транзакція запиту, і наступний запит не знайшов би щойно створену сесію.
"""

import hashlib
from datetime import datetime, timedelta, timezone
from secrets import token_urlsafe
from typing import Any
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from src.db.models import AuthSessionRow, OidcFlowRow

SESSION_KIND = "session"
NOTICE_KIND = "notice"


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _now() -> datetime:
    return datetime.now(timezone.utc)


class PostgresAuthSessionStore:
    """Серверні сесії одного виду (`session` або `notice`) у таблиці `auth_sessions`."""

    def __init__(
        self,
        session: Session,
        ttl_seconds: int = 8 * 60 * 60,
        kind: str = SESSION_KIND,
    ) -> None:
        self._session = session
        self._ttl = timedelta(seconds=ttl_seconds)
        self._kind = kind

    def create(self, user_id: UUID) -> str:
        token = token_urlsafe(32)
        now = _now()
        self._session.execute(
            delete(AuthSessionRow).where(AuthSessionRow.expires_at <= now)
        )
        self._session.add(
            AuthSessionRow(
                token_hash=_hash(token),
                kind=self._kind,
                user_id=user_id,
                expires_at=now + self._ttl,
            )
        )
        self._session.commit()
        return token

    def resolve(self, token: str) -> UUID | None:
        return self._session.execute(
            select(AuthSessionRow.user_id).where(
                AuthSessionRow.token_hash == _hash(token),
                AuthSessionRow.kind == self._kind,
                AuthSessionRow.expires_at > _now(),
            )
        ).scalar_one_or_none()

    def revoke(self, token: str) -> None:
        self._session.execute(
            delete(AuthSessionRow).where(
                AuthSessionRow.token_hash == _hash(token),
                AuthSessionRow.kind == self._kind,
            )
        )
        self._session.commit()

    def revoke_user(self, user_id: UUID) -> int:
        """Відкликає всі сесії користувача й повертає їх кількість (FR-013)."""
        result = self._session.execute(
            delete(AuthSessionRow).where(
                AuthSessionRow.user_id == user_id,
                AuthSessionRow.kind == self._kind,
            )
        )
        self._session.commit()
        return result.rowcount or 0


class PostgresOidcFlowStore:
    """Стан OIDC-входу в таблиці `oidc_flows`; `pop` — один атомарний DELETE."""

    def __init__(self, session: Session, ttl_seconds: int = 600) -> None:
        self._session = session
        self._ttl = timedelta(seconds=ttl_seconds)

    def save(self, state: str, flow: dict[str, Any]) -> None:
        now = _now()
        self._session.execute(delete(OidcFlowRow).where(OidcFlowRow.expires_at <= now))
        self._session.merge(
            OidcFlowRow(state_hash=_hash(state), flow=flow, expires_at=now + self._ttl)
        )
        self._session.commit()

    def pop(self, state: str) -> dict[str, Any] | None:
        row = self._session.execute(
            delete(OidcFlowRow)
            .where(OidcFlowRow.state_hash == _hash(state))
            .returning(OidcFlowRow.flow, OidcFlowRow.expires_at)
        ).first()
        self._session.commit()
        if row is None:
            return None
        expires_at = row.expires_at
        if expires_at.tzinfo is None:
            expires_at = expires_at.replace(tzinfo=timezone.utc)
        return row.flow if expires_at > _now() else None
