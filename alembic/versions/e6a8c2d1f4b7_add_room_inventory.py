"""add room inventory

Revision ID: e6a8c2d1f4b7
Revises: d8f1a2b3c4e5
Create Date: 2026-12-07
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "e6a8c2d1f4b7"
down_revision: Union[str, Sequence[str], None] = "d8f1a2b3c4e5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "rooms",
        sa.Column("inventory", sa.Integer(), nullable=False, server_default=sa.text("1")),
    )
    op.create_check_constraint(
        "ck_rooms_inventory_positive",
        "rooms",
        "inventory >= 1",
    )


def downgrade() -> None:
    op.drop_constraint("ck_rooms_inventory_positive", "rooms", type_="check")
    op.drop_column("rooms", "inventory")
