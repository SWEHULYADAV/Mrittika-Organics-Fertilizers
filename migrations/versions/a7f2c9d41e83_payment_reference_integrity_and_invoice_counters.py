"""payment reference integrity and invoice counters

Revision ID: a7f2c9d41e83
Revises: b4e8a7c31d52
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7f2c9d41e83"
down_revision: str | None = "b4e8a7c31d52"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Enforce one verified payment reference per order and sequential invoices."""
    op.create_table(
        "invoice_counters",
        sa.Column("series_key", sa.String(length=30), nullable=False),
        sa.Column("last_number", sa.Integer(), nullable=False, server_default="0"),
        sa.PrimaryKeyConstraint("series_key"),
    )
    # A verified UPI reference may belong to exactly one order. Partial unique
    # indexes leave historical unverified/empty rows untouched. The WHERE clause
    # is dialect-specific because Postgres compares booleans natively while
    # SQLite stores them as integers.
    op.create_index(
        "uq_payment_events_verified_reference",
        "payment_events",
        ["reference"],
        unique=True,
        postgresql_where=sa.text("is_verified AND reference <> ''"),
        sqlite_where=sa.text("is_verified = 1 AND reference <> ''"),
    )


def downgrade() -> None:
    op.drop_index("uq_payment_events_verified_reference", table_name="payment_events")
    op.drop_table("invoice_counters")
