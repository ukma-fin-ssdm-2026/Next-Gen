"""Прапорець приховування пошти в контактах оголошень."""

import sqlalchemy as sa
from alembic import op

revision = "0012_email_contact_hidden"
down_revision = "0011_telegram_link_tokens"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "email_contact_hidden",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )


def downgrade() -> None:
    op.drop_column("users", "email_contact_hidden")
