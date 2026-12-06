"""add manual shipment tracking

Revision ID: 5c3b1f4a2d90
Revises: c8f9d01e2345
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5c3b1f4a2d90"
down_revision: str | None = "c8f9d01e2345"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("orders") as batch_op:
        batch_op.add_column(sa.Column("carrier_name", sa.String(length=120), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("tracking_number", sa.String(length=160), nullable=False, server_default=""))
        batch_op.add_column(sa.Column("tracking_url", sa.String(length=1000), nullable=False, server_default=""))


def downgrade() -> None:
    with op.batch_alter_table("orders") as batch_op:
        batch_op.drop_column("tracking_url")
        batch_op.drop_column("tracking_number")
        batch_op.drop_column("carrier_name")
