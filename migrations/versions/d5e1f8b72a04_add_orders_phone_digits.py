"""add orders.phone_digits and backfill from raw phone numbers

Revision ID: d5e1f8b72a04
Revises: a7f2c9d41e83
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d5e1f8b72a04"
down_revision: str | None = "a7f2c9d41e83"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _backfill_phone_digits() -> None:
    """Populate phone_digits for existing rows.

    Done row-by-row in Python because stripping non-digits portably is not
    expressible in SQLite SQL, and the orders table is small at this scale.
    """
    connection = op.get_bind()
    rows = connection.execute(sa.text("SELECT id, phone FROM orders")).fetchall()
    updates = [
        {"oid": row_id, "digits": "".join(ch for ch in (phone or "") if ch.isdigit())[:20]}
        for row_id, phone in rows
    ]
    if updates:
        connection.execute(
            sa.text("UPDATE orders SET phone_digits = :digits WHERE id = :oid"),
            updates,
        )


def upgrade() -> None:
    op.add_column("orders", sa.Column("phone_digits", sa.String(length=20), nullable=False, server_default=""))
    op.create_index(op.f("ix_orders_phone_digits"), "orders", ["phone_digits"])
    _backfill_phone_digits()


def downgrade() -> None:
    op.drop_index(op.f("ix_orders_phone_digits"), table_name="orders")
    op.drop_column("orders", "phone_digits")
