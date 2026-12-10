"""add consumer wallet balance and transaction ledger

Revision ID: 4f9a8c2d1e77
Revises: e6a8c2d1f4b7
Create Date: 2026-12-10
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "4f9a8c2d1e77"
down_revision: Union[str, Sequence[str], None] = "e6a8c2d1f4b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column("wallet_balance", sa.Numeric(precision=12, scale=2), nullable=False, server_default="0"),
    )

    op.execute("DO $$ BEGIN ALTER TYPE paymentmethod ADD VALUE IF NOT EXISTS 'wallet'; EXCEPTION WHEN undefined_object THEN NULL; END $$;")

    wallet_type = postgresql.ENUM("credit", "debit", "refund", name="wallettransactiontype", create_type=False)
    wallet_status = postgresql.ENUM("success", "failed", name="wallettransactionstatus", create_type=False)
    wallet_type.create(op.get_bind(), checkfirst=True)
    wallet_status.create(op.get_bind(), checkfirst=True)

    op.create_table(
        "wallet_transactions",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("user_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("booking_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("transaction_type", wallet_type, nullable=False),
        sa.Column("status", wallet_status, nullable=False),
        sa.Column("amount", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("balance_before", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("balance_after", sa.Numeric(precision=12, scale=2), nullable=False),
        sa.Column("reference", sa.String(length=255), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=True),
        sa.Column("gateway_response", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["booking_id"], ["bookings.id"]),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("reference"),
    )
    op.create_index("ix_wallet_transactions_user_id", "wallet_transactions", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_wallet_transactions_user_id", table_name="wallet_transactions")
    op.drop_table("wallet_transactions")
    op.execute("DROP TYPE IF EXISTS wallettransactionstatus")
    op.execute("DROP TYPE IF EXISTS wallettransactiontype")
    op.drop_column("users", "wallet_balance")
