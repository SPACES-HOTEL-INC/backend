"""Payment model: money collected against a booking."""

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, Enum, ForeignKey, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from ..database import Base

if TYPE_CHECKING:
    from .booking import Booking


class PaymentMethod(str, enum.Enum):
    """Supported payment rails. Added here means a migration to widen the enum."""
    card = "card"
    bank_transfer = "bank_transfer"
    ussd = "ussd"
    paystack = "paystack"
    flutterwave = "flutterwave"
    wallet = "wallet"


class PaymentStatus(str, enum.Enum):
    pending = "pending"
    success = "success"
    failed = "failed"
    refunded = "refunded"


class Payment(Base):
    __tablename__ = "payments"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    booking_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("bookings.id"), nullable=False)
    # Money, so Numeric (exact) rather than Float (rounding).
    amount: Mapped[Decimal] = mapped_column(Numeric(12, 2), nullable=False)
    currency: Mapped[str] = mapped_column(String(16), nullable=False, default="NGN")
    payment_method: Mapped[PaymentMethod] = mapped_column(Enum(PaymentMethod), nullable=False)
    status: Mapped[PaymentStatus] = mapped_column(Enum(PaymentStatus), nullable=False, default=PaymentStatus.pending)
    # The gateway's own reference, used to match webhooks back to this row.
    # Unique so a gateway event cannot be applied twice.
    transaction_ref: Mapped[str | None] = mapped_column(String(255), unique=True, nullable=True)
    # Raw provider response, kept for debugging disputes.
    gateway_response: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    # Set once the status becomes success; null while unpaid.
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # NOTE: utcnow returns a naive UTC datetime, unlike the other models which
    # use a timezone-aware default. Pre-existing inconsistency, left as-is so
    # existing rows are not reinterpreted.
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=datetime.utcnow, onupdate=datetime.utcnow, nullable=False)

    booking: Mapped["Booking"] = relationship("Booking", back_populates="payment")
