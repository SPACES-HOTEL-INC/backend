import uuid
from datetime import datetime, timezone

from app.models.booking import Booking, BookingStatus
from app.models.payment import Payment, PaymentStatus
from app.schemas.booking import BookingCheckIn, BookingReadWithRelations


def test_booking_supports_checked_in_state_and_spc_code():
    booking = Booking(
        id=uuid.uuid4(),
        room_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        status=BookingStatus.CHECKED_IN,
        spc_code="SPC-AB12",
    )

    assert booking.status == BookingStatus.CHECKED_IN
    assert booking.spc_code == "SPC-AB12"


def test_host_booking_response_excludes_spc_and_exposes_payment_status():
    booking_id = uuid.uuid4()
    booking = Booking(
        id=booking_id,
        room_id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        status=BookingStatus.CONFIRMED,
        spc_code="SPC-AB12",
        check_in=None,
        check_out=None,
        created_at=datetime.now(timezone.utc),
    )
    booking.payment = [Payment(
        id=uuid.uuid4(),
        booking_id=booking_id,
        amount=2500,
        currency="NGN",
        payment_method="card",
        status=PaymentStatus.success,
    )]

    result = BookingReadWithRelations.model_validate(booking)
    dumped = result.model_dump()

    assert "spc_code" not in dumped
    assert dumped["payment_status"] == "success"


def test_check_in_request_requires_booking_id_and_spc_code():
    booking_id = uuid.uuid4()
    payload = BookingCheckIn(booking_id=booking_id, spc_code="SPC-AB12")

    assert payload.booking_id == booking_id
    assert payload.spc_code == "SPC-AB12"
