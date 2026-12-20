"""Payment endpoints.

The app creates a gateway payment reference on initiation and verifies the
callback signature before updating the local payment record.
"""

import json
import logging
import os
import uuid
from datetime import datetime, timezone
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Request, status, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from ..config import settings
from ..core.dependencies import get_current_user
from ..core.flutterwave import (
    build_checkout_payload,
    create_flutterwave_payment,
    make_tx_ref,
    normalize_payment_response,
    verify_flutterwave_transaction,
    verify_flutterwave_transaction_by_reference,
    verify_webhook_signature,
)
from ..crud.booking import (
    get_booking_by_id,
    hold_booking_wallet_funds,
    reverse_booking_wallet_hold,
)
from ..crud.payment import (
    create_payment,
    get_payment_by_id,
    get_payment_by_transaction_ref,
    list_payments_for_guest,
)
from ..database import get_async_session
from ..models.payment import Payment, PaymentStatus
from ..models.wallet import WalletTransaction, WalletTransactionType, WalletTransactionStatus
from ..models.user import User, UserRole
from ..schemas.payment import (
    PaymentCreate, PaymentRead,
    WalletFundRequest, WalletPayRequest, WalletBalanceRead, WalletTransactionRead,
)
from ..core.email import send_booking_email

router = APIRouter(prefix="/api/v1/payments", tags=["payments"])
callback_router = APIRouter(tags=["payments"])
logger = logging.getLogger(__name__)


@router.post("/initiate", response_model=PaymentRead, status_code=status.HTTP_201_CREATED)
async def initiate_payment(
    payment_in: PaymentCreate,
    request: Request,
    user=Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Start a payment against one of the caller's own bookings."""
    booking = await get_booking_by_id(session, payment_in.booking_id)
    if not booking or str(booking.user_id) != str(user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found or not authorized")

    if booking.total_price is not None:
        booking_total = float(booking.total_price)
        request_total = float(payment_in.amount)
        if abs(request_total - booking_total) > 0.01:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payment amount does not match the booking total")

    payment = await create_payment(session, payment_in)
    tx_ref = make_tx_ref("spaces")
    redirect_url = settings.PAYMENT_REDIRECT_URL or os.getenv("PAYMENT_REDIRECT_URL")
    if not redirect_url:
        forwarded_proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        forwarded_host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        public_host = forwarded_host or request.url.netloc
        redirect_url = f"{forwarded_proto}://{public_host}/payment/callback"

    payment_options_by_method = {
        "card": "card",
        "bank_transfer": "account",
        "ussd": "ussd",
        "paystack": "card",
        "flutterwave": "card,account,ussd",
    }
    payload = build_checkout_payload(
        amount=payment.amount,
        currency=payment.currency,
        email=user.email,
        tx_ref=tx_ref,
        booking_id=str(payment.booking_id),
        user_id=str(user.id),
        payment_options=payment_options_by_method.get(payment_in.payment_method, "card,account,ussd"),
        redirect_url=redirect_url,
        customer_name=user.full_name or user.email,
    )

    try:
        gateway_response = create_flutterwave_payment(payload)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - network failure path
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Flutterwave payment initialization failed: {exc}") from exc

    if gateway_response.get("status") != "success":
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=gateway_response.get("message", "Flutterwave rejected the payment initialization"))

    gateway_response = normalize_payment_response(gateway_response, payment_method=payment_in.payment_method)
    payment.transaction_ref = tx_ref
    payment.gateway_response = gateway_response
    session.add(payment)
    await session.commit()
    await session.refresh(payment)
    return payment


@router.get("/mine", response_model=list[PaymentRead])
async def read_my_payments(user=Depends(get_current_user), session: AsyncSession = Depends(get_async_session)):
    """Every payment the signed-in guest made, across their bookings."""
    return await list_payments_for_guest(session, str(user.id))


@router.get("/{payment_id}", response_model=PaymentRead)
async def read_payment(payment_id: uuid.UUID, user=Depends(get_current_user), session: AsyncSession = Depends(get_async_session)):
    """Fetch one payment. Only the booking's guest or an admin may read it.

    Ownership is resolved through the related booking, since a payment row has
    no user column of its own.
    """
    result = await session.execute(
        select(Payment).options(selectinload(Payment.booking)).where(Payment.id == payment_id)
    )
    payment = result.scalar_one_or_none()
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")
    if str(payment.booking.user_id) != str(user.id) and user.role != "admin":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")
    return payment


@router.post("/webhook")
async def payment_webhook(request: Request, session: AsyncSession = Depends(get_async_session)):
    """Handle gateway callback events and update the local payment row."""
    raw_body = await request.body()
    payload = json.loads(raw_body) if raw_body else {}
    signature = request.headers.get("verif-hash") or request.headers.get("X-Webhook-Secret")
    webhook_secret = settings.PAYMENT_WEBHOOK_SECRET or os.getenv("PAYMENT_WEBHOOK_SECRET")

    if not webhook_secret:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Webhook verification is temporarily unavailable")
    if not verify_webhook_signature(raw_body, signature, webhook_secret):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Invalid webhook signature")

    event_data = payload.get("data", {}) if isinstance(payload, dict) else {}
    if not isinstance(event_data, dict):
        event_data = {}

    tx_ref = event_data.get("tx_ref")
    status_value = str(event_data.get("status", ""))
    payment_payload = payload
    if not tx_ref:
        transaction_id = event_data.get("id") or event_data.get("transaction_id")
        if not isinstance(transaction_id, (str, int)) or not str(transaction_id).strip():
            event_name = payload.get("event", "unknown") if isinstance(payload, dict) else "unknown"
            logger.warning(
                "Ignoring Flutterwave webhook without a transaction reference or transaction id: event=%s data_keys=%s",
                event_name,
                sorted(event_data.keys()),
            )
            return {"status": "ignored", "message": "No transaction reference or id in webhook payload"}

        try:
            verification = verify_flutterwave_transaction(transaction_id)
        except Exception as exc:
            logger.exception("Could not verify Flutterwave webhook transaction id=%s", transaction_id)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Flutterwave transaction verification failed",
            ) from exc

        verified_data = verification.get("data", {}) if isinstance(verification, dict) else {}
        if not isinstance(verified_data, dict):
            verified_data = {}
        tx_ref = verified_data.get("tx_ref")
        if not tx_ref:
            logger.warning(
                "Ignoring Flutterwave webhook: transaction verification returned no tx_ref for id=%s",
                transaction_id,
            )
            return {"status": "ignored", "message": "Verified transaction has no transaction reference"}

        # Use the provider's verified status and payload, not the unverified
        # status in the webhook event, when the event omitted its own tx_ref.
        status_value = str(verified_data.get("status", ""))
        payment_payload = verification

    wallet_transaction = None
    if str(tx_ref).startswith("wallet-"):
        wallet_transaction = await get_wallet_transaction_by_reference(session, str(tx_ref))
    if wallet_transaction:
        try:
            verification = verify_flutterwave_transaction_by_reference(str(tx_ref))
        except Exception as exc:
            logger.exception("Could not verify wallet funding transaction tx_ref=%s", tx_ref)
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="Flutterwave transaction verification failed",
            ) from exc
        return await verify_and_apply_wallet_funding(session, wallet_transaction, verification)

    payment = await get_payment_by_transaction_ref(session, tx_ref)
    if not payment:
        logger.warning("Ignoring Flutterwave webhook: no payment matches tx_ref=%s", tx_ref)
        return {"status": "ignored", "message": "Payment not found for transaction reference"}

    previous_status = payment.status.value
    await apply_payment_status(session, payment, status_value, payment_payload)
    logger.info(
        "Processed Flutterwave webhook: payment_id=%s tx_ref=%s gateway_status=%s local_status=%s previous_status=%s",
        payment.id,
        tx_ref,
        status_value or "<missing>",
        payment.status.value,
        previous_status,
    )

    return {"status": "ok", "payment_id": str(payment.id), "payment_status": payment.status.value}


async def apply_payment_status(session: AsyncSession, payment: Payment, status_value: str, payload: dict) -> Payment:
    """Apply a gateway status once; repeated callbacks must not duplicate wallet holds."""
    normalized = str(status_value).lower()

    if normalized in {"successful", "success", "completed", "paid"}:
        if payment.status not in {PaymentStatus.success, PaymentStatus.refunded}:
            payment.status = PaymentStatus.success
            payment.paid_at = datetime.now(timezone.utc)
            confirmed_booking = await hold_booking_wallet_funds(session, payment.booking_id)
            if confirmed_booking:
                guest_result = session.get(User, confirmed_booking.user_id)
                guest = await guest_result if hasattr(guest_result, "__await__") else guest_result
                if isinstance(guest, User) and guest.email:
                    try:
                        await send_booking_email(
                            guest.email,
                            booking_id=str(payment.booking_id),
                            status_name="confirmed",
                            spc_code=confirmed_booking.spc_code,
                            name=guest.full_name,
                        )
                    except Exception:
                        pass
    elif normalized in {"failed", "failure", "cancelled", "canceled"}:
        if payment.status == PaymentStatus.pending:
            payment.status = PaymentStatus.failed
            payment.paid_at = None
    elif normalized in {"refunded", "chargeback", "reverse"}:
        if payment.status != PaymentStatus.refunded:
            was_successful = payment.status == PaymentStatus.success
            payment.status = PaymentStatus.refunded
            payment.paid_at = None
            if was_successful:
                await reverse_booking_wallet_hold(session, payment.booking_id)
    else:
        payment.status = PaymentStatus.pending

    payment.gateway_response = payload
    session.add(payment)
    await session.commit()
    await session.refresh(payment)
    return payment


async def get_wallet_transaction_by_reference(
    session: AsyncSession,
    reference: str,
) -> WalletTransaction | None:
    """Find and lock a wallet funding ledger entry by its provider reference."""
    result = await session.execute(
        select(WalletTransaction)
        .where(WalletTransaction.reference == reference)
        .with_for_update()
    )
    return result.scalar_one_or_none()


async def verify_and_apply_wallet_funding(
    session: AsyncSession,
    wallet_transaction: WalletTransaction,
    verification: dict,
) -> WalletTransaction:
    """Validate Flutterwave's transaction details, then apply the wallet credit once."""
    data = verification.get("data", {}) if isinstance(verification, dict) else {}
    if not isinstance(data, dict) or not data:
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="Flutterwave returned no transaction details",
        )
    if data.get("tx_ref") != wallet_transaction.reference:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Transaction reference mismatch")

    data_currency = data.get("currency")
    if not data_currency or str(data_currency).upper() != wallet_transaction.currency.upper():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Wallet funding currency mismatch")

    data_amount = data.get("amount")
    if data_amount is None or Decimal(str(data_amount)) < wallet_transaction.amount:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Verified payment amount is less than the funding amount")

    return await apply_wallet_funding_status(
        session,
        wallet_transaction,
        str(data.get("status", "")),
        verification,
    )


async def apply_wallet_funding_status(
    session: AsyncSession,
    wallet_transaction: WalletTransaction,
    status_value: str,
    payload: dict,
) -> WalletTransaction:
    """Apply a verified wallet-funding result without duplicating a credit."""
    normalized = str(status_value).lower()
    if normalized in {"successful", "success", "completed", "paid"}:
        if wallet_transaction.status != WalletTransactionStatus.success:
            result = await session.execute(
                select(User).where(User.id == wallet_transaction.user_id).with_for_update()
            )
            wallet_user = result.scalar_one_or_none()
            if wallet_user is None:
                raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Wallet owner not found")

            before = Decimal(str(wallet_user.wallet_balance or 0)).quantize(Decimal("0.01"))
            amount = Decimal(str(wallet_transaction.amount)).quantize(Decimal("0.01"))
            wallet_user.wallet_balance = before + amount
            wallet_transaction.balance_before = before
            wallet_transaction.balance_after = before + amount
            wallet_transaction.status = WalletTransactionStatus.success
            session.add(wallet_user)
    elif normalized in {"failed", "failure", "cancelled", "canceled"}:
        if wallet_transaction.status != WalletTransactionStatus.success:
            wallet_transaction.status = WalletTransactionStatus.failed

    wallet_transaction.gateway_response = payload
    session.add(wallet_transaction)
    await session.commit()
    await session.refresh(wallet_transaction)
    return wallet_transaction


@router.post("/{payment_id}/verify", response_model=PaymentRead)
async def verify_payment_status(
    payment_id: uuid.UUID,
    transaction_id: str | None = Query(default=None, min_length=1),
    user=Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Verify an initiated Flutterwave transaction against the provider."""
    payment = await get_payment_by_id(session, payment_id)
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")
    booking = await get_booking_by_id(session, payment.booking_id)
    if not booking or (str(booking.user_id) != str(user.id) and user.role != "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Access denied")

    try:
        if transaction_id:
            result = verify_flutterwave_transaction(transaction_id)
        elif payment.transaction_ref:
            result = verify_flutterwave_transaction_by_reference(payment.transaction_ref)
        else:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Payment has no transaction reference to verify",
            )
    except HTTPException:
        raise
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Flutterwave verification failed: {exc}") from exc

    data = result.get("data", {}) if isinstance(result, dict) else {}
    if not isinstance(data, dict) or not data:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail="Flutterwave returned no transaction details")

    data_tx_ref = data.get("tx_ref")
    if not payment.transaction_ref or data_tx_ref != payment.transaction_ref:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Transaction reference mismatch")

    data_currency = data.get("currency")
    if data_currency and str(data_currency).upper() != payment.currency.upper():
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Payment currency mismatch")

    data_amount = data.get("amount")
    if data_amount is not None and Decimal(str(data_amount)) < payment.amount:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Verified payment amount is less than the booking total")

    return await apply_payment_status(session, payment, str(data.get("status", "")), result)


@callback_router.get("/payment/callback")
@callback_router.get("/api/v1/payments/callback")
async def payment_callback(
    status_value: str | None = Query(default=None, alias="status"),
    tx_ref: str | None = Query(default=None),
    transaction_id: str | None = Query(default=None),
    session: AsyncSession = Depends(get_async_session),
):
    """Handle Flutterwave's browser redirect after checkout.

    Browser redirects are not authenticated API requests, so completion is
    made safe by looking up the local transaction reference and independently
    verifying the gateway's transaction id.
    """
    if not tx_ref:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing tx_ref")
    if not transaction_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Missing transaction_id")

    wallet_transaction = None
    if tx_ref.startswith("wallet-"):
        wallet_transaction = await get_wallet_transaction_by_reference(session, tx_ref)
    if wallet_transaction:
        try:
            result = verify_flutterwave_transaction(transaction_id)
        except RuntimeError as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Flutterwave verification failed: {exc}") from exc
        wallet_transaction = await verify_and_apply_wallet_funding(session, wallet_transaction, result)
        return {
            "status": "ok",
            "wallet_transaction_id": str(wallet_transaction.id),
            "wallet_transaction_status": wallet_transaction.status.value,
        }

    payment = await get_payment_by_transaction_ref(session, tx_ref)
    if not payment:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Payment not found")

    try:
        result = verify_flutterwave_transaction(transaction_id)
    except RuntimeError as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Flutterwave verification failed: {exc}") from exc

    data = result.get("data", {}) if isinstance(result, dict) else {}
    data_tx_ref = data.get("tx_ref")
    if data_tx_ref and data_tx_ref != payment.transaction_ref:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Transaction reference mismatch")

    verified_status = str(data.get("status") or status_value or "")
    await apply_payment_status(session, payment, verified_status, result)
    return {"status": "ok", "payment_id": str(payment.id), "payment_status": payment.status.value}


@router.get("/wallet/balance", response_model=WalletBalanceRead)
async def get_wallet_balance(user=Depends(get_current_user), session: AsyncSession = Depends(get_async_session)):
    """Return the signed-in user's available SpaceAeon balance."""
    result = await session.execute(select(User).where(User.id == user.id).with_for_update())
    wallet_user = result.scalar_one()
    return WalletBalanceRead(balance=float(wallet_user.wallet_balance or 0), currency="NGN")


@router.get("/wallet/transactions", response_model=list[WalletTransactionRead])
async def list_wallet_transactions(user=Depends(get_current_user), session: AsyncSession = Depends(get_async_session)):
    """Return wallet credits, debits, and refunds for the signed-in user."""
    result = await session.execute(
        select(WalletTransaction)
        .where(WalletTransaction.user_id == user.id)
        .order_by(WalletTransaction.created_at.desc())
    )
    return list(result.scalars().all())


@router.post("/wallet/fund", response_model=WalletTransactionRead, status_code=status.HTTP_201_CREATED)
async def fund_wallet(
    payload: WalletFundRequest,
    request: Request,
    user=Depends(get_current_user),
    session: AsyncSession = Depends(get_async_session),
):
    """Start a Flutterwave checkout; only a verified payment credits the wallet."""
    if not user.has_role(UserRole.CONSUMER):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Only consumers can fund a wallet")

    amount = Decimal(str(payload.amount)).quantize(Decimal("0.01"))
    if amount <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Funding amount must be greater than zero")
    currency = payload.currency.upper()
    if currency != "NGN":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Wallet funding is only supported in NGN")

    result = await session.execute(select(User).where(User.id == user.id).with_for_update())
    wallet_user = result.scalar_one_or_none()
    if wallet_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    before = Decimal(str(wallet_user.wallet_balance or 0)).quantize(Decimal("0.01"))
    tx_ref = make_tx_ref("wallet")
    wallet_transaction = WalletTransaction(
        id=uuid.uuid4(),
        user_id=user.id,
        amount=amount,
        currency=currency,
        balance_before=before,
        balance_after=before,
        status=WalletTransactionStatus.pending,
        transaction_type=WalletTransactionType.credit,
        reference=tx_ref,
        description="Wallet funding",
        created_at=datetime.now(timezone.utc),
    )
    session.add(wallet_transaction)
    await session.commit()
    await session.refresh(wallet_transaction)

    redirect_url = settings.PAYMENT_REDIRECT_URL or os.getenv("PAYMENT_REDIRECT_URL")
    if not redirect_url:
        forwarded_proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        forwarded_host = request.headers.get("x-forwarded-host") or request.headers.get("host")
        public_host = forwarded_host or request.url.netloc
        redirect_url = f"{forwarded_proto}://{public_host}/payment/callback"
    payment_options_by_method = {
        "card": "card",
        "bank_transfer": "account",
        "ussd": "ussd",
        "paystack": "card",
        "flutterwave": "card,account,ussd",
    }
    checkout_payload = build_checkout_payload(
        amount=amount,
        currency=currency,
        email=user.email,
        tx_ref=tx_ref,
        user_id=str(user.id),
        payment_options=payment_options_by_method[payload.payment_method],
        redirect_url=redirect_url,
        customer_name=user.full_name or user.email,
        description="Wallet funding",
        client_reference=payload.reference,
    )
    try:
        gateway_response = create_flutterwave_payment(checkout_payload)
    except RuntimeError as exc:
        wallet_transaction.status = WalletTransactionStatus.failed
        wallet_transaction.gateway_response = {"error": str(exc)}
        await session.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=str(exc)) from exc
    except Exception as exc:  # pragma: no cover - network failure path
        wallet_transaction.status = WalletTransactionStatus.failed
        wallet_transaction.gateway_response = {"error": str(exc)}
        await session.commit()
        raise HTTPException(status_code=status.HTTP_502_BAD_GATEWAY, detail=f"Flutterwave payment initialization failed: {exc}") from exc

    if gateway_response.get("status") != "success":
        wallet_transaction.status = WalletTransactionStatus.failed
        wallet_transaction.gateway_response = gateway_response
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=gateway_response.get("message", "Flutterwave rejected the payment initialization"),
        )

    wallet_transaction.gateway_response = normalize_payment_response(
        gateway_response,
        payment_method=payload.payment_method,
    )
    await session.commit()
    await session.refresh(wallet_transaction)
    return wallet_transaction


@router.post("/wallet/pay", response_model=WalletTransactionRead, status_code=status.HTTP_201_CREATED)
async def pay_with_wallet(payload: WalletPayRequest, user=Depends(get_current_user), session: AsyncSession = Depends(get_async_session)):
    """Pay for a booking using wallet funds."""
    booking = await get_booking_by_id(session, payload.booking_id)
    if not booking or str(booking.user_id) != str(user.id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Booking not found or not authorized")

    if booking.total_price is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Booking has no payable total")

    amount = Decimal(str(booking.total_price)).quantize(Decimal("0.01"))
    if amount <= 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Payment amount must be greater than zero")

    result = await session.execute(select(User).where(User.id == user.id).with_for_update())
    wallet_user = result.scalar_one_or_none()
    if wallet_user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    if wallet_user.wallet_balance is None or Decimal(str(wallet_user.wallet_balance)).quantize(Decimal("0.01")) < amount:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Insufficient wallet balance")

    payment = await create_payment(session, PaymentCreate(
        amount=float(amount),
        currency="NGN",
        payment_method="wallet",
        booking_id=payload.booking_id,
    ))
    payment.status = PaymentStatus.success
    payment.paid_at = datetime.now(timezone.utc)
    session.add(payment)
    await send_booking_email(
        user.email,
        booking_id=str(payment.booking_id),
        status_name="confirmed",
        spc_code=booking.spc_code,
        name=user.full_name,
    )

    wallet_transaction = WalletTransaction(
        id=uuid.uuid4(),
        user_id=user.id,
        amount=-amount,
        balance_before=wallet_user.wallet_balance,
        balance_after=wallet_user.wallet_balance - amount,
        status=WalletTransactionStatus.success,
        transaction_type=WalletTransactionType.debit,
        reference=f"BOOKING-{payment.id}",
        created_at=datetime.now(timezone.utc),
    )
    session.add(wallet_transaction)

    wallet_user.wallet_balance -= amount
    session.add(wallet_user)

    await session.commit()
    await session.refresh(payment)
    return payment
