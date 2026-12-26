"""add staff-created room inventory blocks

Revision ID: f8d2a6c1b903
Revises: c2a8f4d91e60
Create Date: 2026-12-26
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "f8d2a6c1b903"
down_revision: Union[str, Sequence[str], None] = "c2a8f4d91e60"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "room_unavailabilities",
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("room_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("created_by", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("check_in_date", sa.Date(), nullable=False),
        sa.Column("check_out_date", sa.Date(), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint("quantity >= 1", name="ck_room_unavailabilities_quantity_positive"),
        sa.CheckConstraint("check_out_date > check_in_date", name="ck_room_unavailabilities_valid_dates"),
        sa.ForeignKeyConstraint(["created_by"], ["users.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["room_id"], ["rooms.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_room_unavailabilities_room_id", "room_unavailabilities", ["room_id"])


def downgrade() -> None:
    op.drop_index("ix_room_unavailabilities_room_id", table_name="room_unavailabilities")
    op.drop_table("room_unavailabilities")