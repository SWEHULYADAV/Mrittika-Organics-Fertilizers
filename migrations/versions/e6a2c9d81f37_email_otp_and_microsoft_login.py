"""switch customer login to email OTP + microsoft account support

Revision ID: e6a2c9d81f37
Revises: d5e1f8b72a04
Create Date: 2026-09-09 21:40:00.000000

Phone OTP sign-in is retired (kept: Customer.phone as a plain delivery-contact
field). customer_otp_codes.phone becomes customer_otp_codes.identifier, widened
to fit an email address, and is now keyed by whatever channel is signing in.
"""

import sqlalchemy as sa
from alembic import op

revision = "e6a2c9d81f37"
down_revision = "d5e1f8b72a04"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("customers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("microsoft_id", sa.String(length=120), nullable=True))
        batch_op.create_index(op.f("ix_customers_microsoft_id"), ["microsoft_id"])

    with op.batch_alter_table("customer_otp_codes", schema=None) as batch_op:
        batch_op.alter_column("phone", new_column_name="identifier", type_=sa.String(length=320))


def downgrade() -> None:
    with op.batch_alter_table("customer_otp_codes", schema=None) as batch_op:
        batch_op.alter_column("identifier", new_column_name="phone", type_=sa.String(length=30))

    with op.batch_alter_table("customers", schema=None) as batch_op:
        batch_op.drop_index(op.f("ix_customers_microsoft_id"))
        batch_op.drop_column("microsoft_id")
