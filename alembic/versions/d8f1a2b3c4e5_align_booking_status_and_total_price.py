"""align booking status values and total price with application models

Revision ID: d8f1a2b3c4e5
Revises: b7e1c4f2a9d3
Create Date: 2026-12-02
"""

from typing import Sequence, Union

from alembic import op

revision: str = "d8f1a2b3c4e5"
down_revision: Union[str, Sequence[str], None] = "b7e1c4f2a9d3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("ALTER TABLE bookings DROP CONSTRAINT IF EXISTS bookings_status_check;")
    op.execute("ALTER TABLE bookings ALTER COLUMN status TYPE VARCHAR(20) USING lower(status::text);")
    op.execute(
        "ALTER TABLE bookings ADD CONSTRAINT bookings_status_check "
        "CHECK (status IN ('pending', 'confirmed', 'checked_in', 'cancelled', 'completed', 'no_show'));"
    )
    op.execute("ALTER TABLE bookings ALTER COLUMN total_price TYPE NUMERIC(10, 2) USING total_price::numeric(10,2);")


def downgrade() -> None:
    op.execute("ALTER TABLE bookings DROP CONSTRAINT IF EXISTS bookings_status_check;")
    op.execute("ALTER TABLE bookings ALTER COLUMN status TYPE bookingstatus USING upper(status)::bookingstatus;")
