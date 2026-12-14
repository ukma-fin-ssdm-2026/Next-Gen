"""Автоматичне позначення повідомлень чату (FR-024): скарга без автора.

`message_reports.reporter_id` стає необов'язковим: `NULL` означає, що запис створила
система (`reason = 'AUTO'`), а не учасник розмови.

Revision ID: 0016_message_report_auto_flag
Revises: 0015_listing_auto_moderation
"""

from __future__ import annotations

from sqlalchemy.dialects import postgresql
from alembic import op

revision: str = "0016_message_report_auto_flag"
down_revision: str | None = "0015_listing_auto_moderation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("message_reports") as batch:
        batch.alter_column("reporter_id", existing_type=postgresql.UUID(as_uuid=True), nullable=True)


def downgrade() -> None:
    # Записи без автора не мають сенсу в старій схемі.
    op.execute("DELETE FROM message_reports WHERE reporter_id IS NULL")
    with op.batch_alter_table("message_reports") as batch:
        batch.alter_column("reporter_id", existing_type=postgresql.UUID(as_uuid=True), nullable=False)
