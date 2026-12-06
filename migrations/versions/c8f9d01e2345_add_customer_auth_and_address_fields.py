"""add customer auth and address fields

Revision ID: c8f9d01e2345
Revises: 0930e99fca69
Create Date: 2026-08-09 18:15:00.000000

"""

import sqlalchemy as sa
from alembic import op

revision = "c8f9d01e2345"
down_revision = "0930e99fca69"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("customers", schema=None) as batch_op:
        batch_op.add_column(sa.Column("auth_provider", sa.String(length=50), nullable=True, server_default="phone_otp"))
        batch_op.add_column(sa.Column("google_id", sa.String(length=120), nullable=True))
        batch_op.add_column(sa.Column("is_verified", sa.Boolean(), nullable=True, server_default="1"))
        batch_op.add_column(sa.Column("saved_address", sa.Text(), nullable=True, server_default=""))
        batch_op.add_column(sa.Column("saved_city", sa.String(length=120), nullable=True, server_default=""))
        batch_op.add_column(sa.Column("saved_district", sa.String(length=120), nullable=True, server_default=""))
        batch_op.add_column(sa.Column("saved_pincode", sa.String(length=10), nullable=True, server_default=""))
        batch_op.add_column(sa.Column("created_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True))

    with op.batch_alter_table("orders", schema=None) as batch_op:
        batch_op.add_column(sa.Column("customer_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_orders_customer_id", "customers", ["customer_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("orders", schema=None) as batch_op:
        batch_op.drop_constraint("fk_orders_customer_id", type_="foreignkey")
        batch_op.drop_column("customer_id")

    with op.batch_alter_table("customers", schema=None) as batch_op:
        batch_op.drop_column("updated_at")
        batch_op.drop_column("created_at")
        batch_op.drop_column("saved_pincode")
        batch_op.drop_column("saved_district")
        batch_op.drop_column("saved_city")
        batch_op.drop_column("saved_address")
        batch_op.drop_column("is_verified")
        batch_op.drop_column("google_id")
        batch_op.drop_column("auth_provider")
