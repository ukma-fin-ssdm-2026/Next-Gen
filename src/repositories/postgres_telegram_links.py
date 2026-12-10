"""PostgreSQL-сховище токенів прив'язки Telegram, спільне для всіх воркерів."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import delete
from sqlalchemy.orm import Session

from src.db.models import TelegramLinkTokenRow
from src.domain.conversations import as_utc


class PostgresTelegramLinkRepository:
    """`consume` — один атомарний `DELETE ... RETURNING`."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def issue(
        self, user_id: UUID, token_hash: str, expires_at: datetime, now: datetime
    ) -> None:
        self._session.execute(
            delete(TelegramLinkTokenRow).where(
                (TelegramLinkTokenRow.user_id == user_id)
                | (TelegramLinkTokenRow.expires_at <= now)
            )
        )
        self._session.add(
            TelegramLinkTokenRow(
                token_hash=token_hash, user_id=user_id, expires_at=expires_at
            )
        )
        self._session.flush()

    def consume(self, token_hash: str, now: datetime) -> UUID | None:
        row = self._session.execute(
            delete(TelegramLinkTokenRow)
            .where(TelegramLinkTokenRow.token_hash == token_hash)
            .returning(TelegramLinkTokenRow.user_id, TelegramLinkTokenRow.expires_at)
        ).first()
        if row is None or as_utc(row.expires_at) <= now:
            return None
        return row.user_id
