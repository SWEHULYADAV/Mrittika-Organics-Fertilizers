"""add customer OTP codes table

Revision ID: b4e8a7c31d52
Revises: 83b7ad926e11
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4e8a7c31d52"
down_revision: str | None = "83b7ad926e11"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customer_otp_codes",
        sa.Column("phone", sa.String(length=30), nullable=False),
        sa.Column("otp_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("last_sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("send_history_json", sa.JSON(), nullable=False, server_default="[]"),
        sa.PrimaryKeyConstraint("phone"),
    )
    op.create_index(op.f("ix_customer_otp_codes_expires_at"), "customer_otp_codes", ["expires_at"])


def downgrade() -> None:
    op.drop_index(op.f("ix_customer_otp_codes_expires_at"), table_name="customer_otp_codes")
    op.drop_table("customer_otp_codes")
