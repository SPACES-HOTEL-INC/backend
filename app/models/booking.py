"""Booking model: a guest's reservation of one room for a date range."""

import uuid
from datetime import datetime, timezone
from decimal import Decimal
from enum import Enum as PyEnum

from sqlalchemy import Column, DateTime, Enum as SQLEnum, ForeignKey, Numeric, String, func, inspect
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.orm.base import NO_VALUE

from ..database import Base


class BookingStatus(str, PyEnum):
    """Lifecycle of a reservation.

    New bookings start PENDING; once the hotel confirms the stay it becomes
    CONFIRMED. When reception validates the guest's SPC code, it moves to
    CHECKED_IN and the stay is in progress. Later it can become COMPLETED or
    CANCELLED / NO_SHOW if the stay does not happen.
    """

    PENDING = "pending"
    CONFIRMED = "confirmed"
    CHECKED_IN = "checked_in"
    CANCELLED = "cancelled"
    COMPLETED = "completed"
    NO_SHOW = "no_show"


class Booking(Base):
    __tablename__ = "bookings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # The room reserved, and the guest who reserved it.
    room_id = Column(UUID(as_uuid=True), ForeignKey("rooms.id"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id"), nullable=False)
    status = Column(
        # native_enum=False stores this as VARCHAR + a CHECK constraint rather
        # than a Postgres enum, so adding a status does not need a type migration.
        SQLEnum(
            BookingStatus,
            native_enum=False,
            values_callable=lambda enum_class: [member.value for member in enum_class],
        ),
        nullable=False,
        default=BookingStatus.PENDING,
    )
    # Stored as timestamps, though the API accepts and returns dates.
    # Overlap queries treat them as a half-open range: [check_in, check_out).
    check_in = Column(DateTime(timezone=True), nullable=True)
    check_out = Column(DateTime(timezone=True), nullable=True)
    # Hotel staff verify the guest with an SPC code when they arrive.
    spc_code: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    checked_in_at = Column(DateTime(timezone=True), nullable=True)
    # Priced at creation time so later rate changes do not alter past bookings.
    total_price: Mapped[Decimal | None] = mapped_column(Numeric(10, 2), nullable=True)
    # Database-side default as well, so rows created outside the app still get one.
    created_at = Column(
        DateTime(timezone=True),
        server_default=func.now(),
        default=lambda: datetime.now(timezone.utc),
    )

    room = relationship("Room", back_populates="bookings", lazy="joined")
    user = relationship("User", back_populates="bookings")
    # One-to-one: a booking has at most one payment attempt and one review.
    payment = relationship("Payment", back_populates="booking")
    review = relationship("Review", back_populates="booking")

    @property
    def check_in_date(self):
        if self.check_in is None:
            return None
        return self.check_in.date() if hasattr(self.check_in, "date") else self.check_in

    @property
    def check_out_date(self):
        if self.check_out is None:
            return None
        return self.check_out.date() if hasattr(self.check_out, "date") else self.check_out

    @property
    def property_id(self):
        """Expose the property for the booked room without changing the DB schema."""
        return self.room.property_id if self.room else None

    @property
    def num_nights(self):
        if self.check_in is None or self.check_out is None:
            return None
        return (self.check_out - self.check_in).days

    @property
    def guest_id(self):
        """Alias of `user_id`, kept for older call sites."""
        return self.user_id

    @guest_id.setter
    def guest_id(self, value):
        self.user_id = value

    @property
    def payment_status(self):
        """Latest payment state for host dashboards, without exposing SPC codes."""
        try:
            state = inspect(self).attrs.payment.loaded_value
        except (AttributeError, KeyError):
            return None
        if state is NO_VALUE or state is None:
            return None
        if not hasattr(state, "__iter__") or isinstance(state, (str, dict)):
            payment_obj = state
        else:
            payments = list(state)
            if not payments:
                return None
            payment_obj = payments[0]
        status = getattr(payment_obj, "status", None)
        return getattr(status, "value", status)