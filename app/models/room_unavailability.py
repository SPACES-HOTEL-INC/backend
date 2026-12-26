"""Date-ranged inventory blocks created by hotel staff, e.g. walk-ins."""

import uuid

from sqlalchemy import CheckConstraint, Column, Date, DateTime, ForeignKey, Integer, func
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from ..database import Base


class RoomUnavailability(Base):
    __tablename__ = "room_unavailabilities"
    __table_args__ = (
        CheckConstraint("quantity >= 1", name="ck_room_unavailabilities_quantity_positive"),
        CheckConstraint("check_out_date > check_in_date", name="ck_room_unavailabilities_valid_dates"),
    )

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id = Column(UUID(as_uuid=True), ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    check_in_date = Column(Date, nullable=False)
    check_out_date = Column(Date, nullable=False)
    quantity = Column(Integer, nullable=False, default=1)
    created_at: Mapped[object] = mapped_column(DateTime(timezone=True), server_default=func.now(), nullable=False)