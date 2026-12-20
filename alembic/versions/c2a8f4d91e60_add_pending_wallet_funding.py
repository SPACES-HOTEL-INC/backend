"""support pending Flutterwave wallet funding transactions

Revision ID: c2a8f4d91e60
Revises: 4f9a8c2d1e77
Create Date: 2026-12-20
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "c2a8f4d91e60"
down_revision: Union[str, Sequence[str], None] = "4f9a8c2d1e77"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute(
        "ALTER TYPE wallettransactionstatus "
        "ADD VALUE IF NOT EXISTS 'pending'"
    )
    op.add_column(
        "wallet_transactions",
        sa.Column("currency", sa.String(length=16), nullable=False, server_default="NGN"),
    )


def downgrade() -> None:
    op.drop_column("wallet_transactions", "currency")
    # PostgreSQL does not support removing a value from an enum safely; keep
    # the added value in the database type during downgrade.
