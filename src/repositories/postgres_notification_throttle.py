"""PostgreSQL-ліміт частоти сповіщень, спільний для всіх воркерів."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import or_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from src.db.models import NotificationThrottleRow


class PostgresNotificationThrottle:
    """Атомарний upsert: рядок оновлюється лише коли інтервал минув."""

    def __init__(self, session: Session) -> None:
        self._session = session

    def try_acquire(
        self,
        recipient_id: UUID,
        conversation_id: UUID,
        now: datetime,
        min_interval: timedelta,
    ) -> bool:
        stmt = (
            insert(NotificationThrottleRow)
            .values(
                recipient_id=recipient_id,
                conversation_id=conversation_id,
                last_sent_at=now,
            )
            .on_conflict_do_update(
                index_elements=[
                    NotificationThrottleRow.recipient_id,
                    NotificationThrottleRow.conversation_id,
                ],
                set_={"last_sent_at": now},
                where=or_(NotificationThrottleRow.last_sent_at <= now - min_interval),
            )
            .returning(NotificationThrottleRow.recipient_id)
        )
        return self._session.execute(stmt).first() is not None
