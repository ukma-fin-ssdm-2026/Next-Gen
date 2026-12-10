"""Прапорці приховування телефону й локації в контактах оголошень."""

import sqlalchemy as sa
from alembic import op

revision = "0013_phone_location_hidden"
down_revision = "0012_email_contact_hidden"
branch_labels = None
depends_on = None

_COLUMNS = ("phone_contact_hidden", "location_contact_hidden")


def upgrade() -> None:
    for name in _COLUMNS:
        op.add_column(
            "users",
            sa.Column(name, sa.Boolean(), nullable=False, server_default=sa.false()),
        )


def downgrade() -> None:
    for name in reversed(_COLUMNS):
        op.drop_column("users", name)
