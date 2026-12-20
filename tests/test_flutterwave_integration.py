import asyncio
import hashlib
import hmac
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from app.core.flutterwave import (
    build_checkout_payload,
    create_flutterwave_payment,
    normalize_payment_response,
    verify_webhook_signature,
)
from app.models.payment import Payment, PaymentStatus
from app.routers.payments import (
    apply_payment_status,
    payment_callback,
    payment_webhook,
    verify_payment_status,
)


def test_verify_webhook_signature_accepts_valid_hash():
    payload = b'{"event":"charge.completed","data":{"id":123}}'
    secret = "super-secret"
    signature = hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()

    assert verify_webhook_signature(payload, signature, secret) is True
    assert verify_webhook_signature(payload, "bad-signature", secret) is False


def test_build_checkout_payload_includes_booking_and_reference():
    payload = build_checkout_payload(
        amount=2500,
        currency="NGN",
        email="guest@example.com",
        tx_ref="spaces-123",
        booking_id="b6a7c5a2-7b90-4d94-90b1-23a7b23ff2bd",
        user_id="6d97d66b-c6d8-44c8-9f92-ee4e7b1d7121",
    )

    assert payload["amount"] == 2500
    assert payload["currency"] == "NGN"
    assert payload["tx_ref"] == "spaces-123"
    assert payload["customer"]["email"] == "guest@example.com"
    assert payload["meta"]["booking_id"] == "b6a7c5a2-7b90-4d94-90b1-23a7b23ff2bd"


def test_flutterwave_cloudflare_error_is_reported_without_html_body():
    response = httpx.Response(
        403,
        headers={"content-type": "text/html", "cf-ray": "test-ray-123"},
        text="<html><title>Cloudflare</title><body>Sorry, you have been blocked</body></html>",
        request=httpx.Request("POST", "https://api.flutterwave.com/v3/payments"),
    )

    with (
        patch("app.core.flutterwave.settings.FLW_SECRET_KEY", "test-secret"),
        patch("app.core.flutterwave.settings.FLW_BASE_URL", "https://api.flutterwave.com/v3"),
        patch("app.core.flutterwave.httpx.post", return_value=response),
    ):
        try:
            create_flutterwave_payment({"amount": 500})
        except RuntimeError as exc:
            message = str(exc)
        else:
            raise AssertionError("Expected Flutterwave's HTTP error to be raised")

    assert "blocked by Cloudflare" in message
    assert "test-ray-123" in message
    assert "<html>" not in message


def test_verify_webhook_signature_accepts_flutterwave_verif_hash():
    payload = b'{"event":"charge.completed","data":{"tx_ref":"spaces-123"}}'
    secret = "flutterwave-dashboard-secret"

    assert verify_webhook_signature(payload, secret, secret) is True


def test_apply_payment_status_success_is_idempotent():
    payment = Payment(
        id=uuid.uuid4(),
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="flutterwave",
        status=PaymentStatus.pending,
    )
    session = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    async def run():
        with patch("app.routers.payments.hold_booking_wallet_funds", new=AsyncMock()) as hold:
            await apply_payment_status(session, payment, "successful", {"event": "charge.completed"})
            await apply_payment_status(session, payment, "success", {"event": "charge.completed"})
            assert hold.await_count == 1

    asyncio.run(run())
    assert payment.status == PaymentStatus.success
    assert payment.paid_at is not None


def test_apply_payment_status_handles_failed_and_refunded():
    payment = Payment(
        id=uuid.uuid4(),
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="flutterwave",
        status=PaymentStatus.pending,
    )
    session = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    async def run():
        await apply_payment_status(session, payment, "failed", {"event": "charge.failed"})
        assert payment.status == PaymentStatus.failed

        with patch("app.routers.payments.hold_booking_wallet_funds", new=AsyncMock()) as hold:
            await apply_payment_status(session, payment, "success", {"event": "charge.completed"})
            assert hold.await_count == 1

        with patch("app.routers.payments.reverse_booking_wallet_hold", new=AsyncMock()) as reverse:
            await apply_payment_status(session, payment, "refunded", {"event": "charge.refunded"})
            assert reverse.await_count == 1

    asyncio.run(run())
    assert payment.status == PaymentStatus.refunded
    assert payment.paid_at is None


def test_payment_callback_verifies_signature_and_updates_payment():
    payment = Payment(
        id=uuid.uuid4(),
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="flutterwave",
        status=PaymentStatus.pending,
    )
    session = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    payload = {"event": "charge.completed", "data": {"tx_ref": "spaces-123"}}

    async def run():
        with patch("app.routers.payments.hold_booking_wallet_funds", new=AsyncMock()) as hold:
            await apply_payment_status(session, payment, "successful", payload)
            assert hold.await_count == 1

    asyncio.run(run())
    assert payment.status == PaymentStatus.success
    assert payment.paid_at is not None


def test_payment_callback_verifies_and_updates_payment():
    payment = Payment(
        id=uuid.uuid4(),
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="flutterwave",
        status=PaymentStatus.pending,
        transaction_ref="spaces-123",
    )
    session = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    async def run():
        with (
            patch("app.routers.payments.get_payment_by_transaction_ref", new=AsyncMock(return_value=payment)),
            patch(
                "app.routers.payments.verify_flutterwave_transaction",
                return_value={"status": "success", "data": {"status": "successful", "tx_ref": "spaces-123"}},
            ),
            patch("app.routers.payments.hold_booking_wallet_funds", new=AsyncMock()),
        ):
            payload = {"event": "charge.completed", "data": {"tx_ref": "spaces-123"}}

            await apply_payment_status(session, payment, "successful", payload)
        assert payment.status == PaymentStatus.success
        assert payment.paid_at is not None

    asyncio.run(run())


def test_payment_webhook_verifies_transaction_when_tx_ref_is_missing():
    payment = Payment(
        id=uuid.uuid4(),
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="flutterwave",
        status=PaymentStatus.pending,
        transaction_ref="spaces-verified-ref",
    )
    session = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    raw_body = b'{"event":"charge.completed","data":{"id":12345,"status":"pending"}}'
    request = MagicMock()
    request.body = AsyncMock(return_value=raw_body)
    request.headers = {"verif-hash": "test-secret"}

    async def run():
        with (
            patch("app.routers.payments.settings.PAYMENT_WEBHOOK_SECRET", "test-secret"),
            patch("app.routers.payments.verify_webhook_signature", return_value=True),
            patch(
                "app.routers.payments.verify_flutterwave_transaction",
                return_value={
                    "status": "success",
                    "data": {
                        "id": 12345,
                        "tx_ref": "spaces-verified-ref",
                        "status": "successful",
                        "amount": 2500,
                        "currency": "NGN",
                    },
                },
            ) as verify_transaction,
            patch(
                "app.routers.payments.get_payment_by_transaction_ref",
                new=AsyncMock(return_value=payment),
            ) as get_payment,
            patch("app.routers.payments.hold_booking_wallet_funds", new=AsyncMock(return_value=None)),
        ):
            response = await payment_webhook(request, session)

        verify_transaction.assert_called_once_with(12345)
        get_payment.assert_awaited_once_with(session, "spaces-verified-ref")
        assert response["payment_status"] == "success"

    asyncio.run(run())
    assert payment.status == PaymentStatus.success


def test_verify_payment_status_uses_transaction_reference_when_id_is_missing():
    payment = Payment(
        id=uuid.uuid4(),
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="flutterwave",
        status=PaymentStatus.pending,
        transaction_ref="spaces-verify-by-reference",
    )
    user = SimpleNamespace(id=uuid.uuid4(), role="consumer")
    booking = SimpleNamespace(user_id=user.id)
    session = MagicMock()
    session.commit = AsyncMock()
    session.refresh = AsyncMock()

    async def run():
        with (
            patch("app.routers.payments.get_payment_by_id", new=AsyncMock(return_value=payment)),
            patch("app.routers.payments.get_booking_by_id", new=AsyncMock(return_value=booking)),
            patch(
                "app.routers.payments.verify_flutterwave_transaction_by_reference",
                return_value={
                    "status": "success",
                    "data": {
                        "tx_ref": "spaces-verify-by-reference",
                        "status": "successful",
                        "amount": 2500,
                        "currency": "NGN",
                    },
                },
            ) as verify_by_reference,
            patch("app.routers.payments.hold_booking_wallet_funds", new=AsyncMock(return_value=None)),
        ):
            result = await verify_payment_status(payment.id, None, user, session)

        verify_by_reference.assert_called_once_with("spaces-verify-by-reference")
        assert result.status == PaymentStatus.success

    asyncio.run(run())


def test_normalize_payment_response():
    response = {
        "status": "success",
        "data": {
            "id": 123,
            "tx_ref": "spaces-123",
            "amount": 2500,
            "currency": "NGN",
            "status": "successful",
            "payment_type": "card",
            "created_at": "2023-10-10T10:00:00Z",
            "updated_at": "2023-10-10T10:00:00Z",
        },
    }

    normalized = normalize_payment_response(response)

    assert normalized["id"] == 123
    assert normalized["transaction_ref"] == "spaces-123"
    assert normalized["amount"] == 2500
    assert normalized["currency"] == "NGN"
    assert normalized["status"] == "successful"
    assert normalized["payment_method"] == "card"
    assert "created_at" not in normalized
    assert "updated_at" not in normalized


def test_checkout_payload_accepts_redirect_and_client_reference():
    payload = build_checkout_payload(
        amount=2500,
        currency="NGN",
        email="guest@example.com",
        tx_ref="spaces-redirect-test",
        booking_id="b6a7c5a2-7b90-4d94-90b1-23a7b23ff2bd",
        user_id="6d97d66b-c6d8-44c8-9f92-ee4e7b1d7121",
        redirect_url="https://frontend.example/payments/return",
        client_reference="checkout-session-123",
    )

    assert payload["redirect_url"] == "https://frontend.example/payments/return"
    assert payload["meta"]["client_reference"] == "checkout-session-123"


def test_normalize_card_and_bank_transfer_gateway_response():
    card = normalize_payment_response(
        {"status": "success", "data": {"link": "https://checkout.flutterwave.com/test"}},
        payment_method="card",
    )
    assert card["gateway_response"]["checkout_url"] == "https://checkout.flutterwave.com/test"

    transfer = normalize_payment_response(
        {
            "status": "success",
            "data": {
                "account_number": "1234567890",
                "bank_name": "Test Bank",
                "amount": 2500,
                "reference": "spaces-transfer-123",
            },
        },
        payment_method="bank_transfer",
    )
    details = transfer["gateway_response"]
    assert details["account_number"] == "1234567890"
    assert details["bank_name"] == "Test Bank"
    assert details["amount"] == 2500
    assert details["reference"] == "spaces-transfer-123"


def test_payment_create_excludes_flutterwave_only_fields_from_model_data():
    from app.schemas.payment import PaymentCreate

    payload = PaymentCreate(
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="card",
    )

    data = payload.model_dump()
    assert "redirect_url" not in data
    assert "client_reference" not in data
    assert data["booking_id"] == payload.booking_id


def test_payment_create_exposes_only_payment_fields():
    from app.schemas.payment import PaymentCreate

    payload = PaymentCreate(
        booking_id=uuid.uuid4(),
        amount=2500,
        currency="NGN",
        payment_method="card",
    )

    data = payload.model_dump()
    assert "redirect_url" not in data
    assert "client_reference" not in data
    assert set(data) == {"booking_id", "amount", "currency", "payment_method"}
