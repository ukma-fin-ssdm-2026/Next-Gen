"""Авто-модерація оголошень (FR-021): статус PENDING_REVIEW, причина, відбиток змісту.

Revision ID: 0015_listing_auto_moderation
Revises: 0014_auth_sessions_oidc_flows
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision: str = "0015_listing_auto_moderation"
down_revision: str | None = "0014_auth_sessions_oidc_flows"
branch_labels = None
depends_on = None


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if _is_postgres():
        # ADD VALUE не можна поєднувати з використанням нового значення в одній
        # транзакції, тому окремий autocommit-блок (як у 0004).
        with op.get_context().autocommit_block():
            op.execute(
                "ALTER TYPE listing_status ADD VALUE IF NOT EXISTS 'PENDING_REVIEW'"
            )
            op.execute(
                "ALTER TYPE moderation_action_type "
                "ADD VALUE IF NOT EXISTS 'APPROVE_LISTING'"
            )
            op.execute(
                "ALTER TYPE moderation_action_type "
                "ADD VALUE IF NOT EXISTS 'REJECT_LISTING'"
            )
    op.add_column("listings", sa.Column("review_reason", sa.String(500), nullable=True))
    op.add_column(
        "listings", sa.Column("content_fingerprint", sa.String(64), nullable=True)
    )
    op.create_index(
        "ix_listings_content_fingerprint", "listings", ["content_fingerprint"]
    )
    _backfill_fingerprints()


def _backfill_fingerprints() -> None:
    """Відбитки наявних оголошень, щоб дублікати знаходились і серед старих."""
    from src.domain.auto_moderation import content_fingerprint

    bind = op.get_bind()
    rows = bind.execute(sa.text("SELECT listing_id, title, description FROM listings"))
    for listing_id, title, description in rows.fetchall():
        fingerprint = content_fingerprint(title, description)
        if fingerprint is not None:
            bind.execute(
                sa.text(
                    "UPDATE listings SET content_fingerprint = :fp "
                    "WHERE listing_id = :id"
                ),
                {"fp": fingerprint, "id": listing_id},
            )


def downgrade() -> None:
    # Оголошення в черзі повертаємо до зняття з публікації, щоб старий код не
    # зустрів невідомого статусу (значення з enum у PostgreSQL видалити не можна).
    op.execute(
        "UPDATE listings SET status = 'WITHDRAWN' WHERE status = 'PENDING_REVIEW'"
    )
    op.drop_index("ix_listings_content_fingerprint", table_name="listings")
    op.drop_column("listings", "content_fingerprint")
    op.drop_column("listings", "review_reason")
