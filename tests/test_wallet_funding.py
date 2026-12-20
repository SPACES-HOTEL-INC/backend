import asyncio
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException

from app.models.user import User, UserRole
from app.models.wallet import WalletTransaction, WalletTransactionStatus, WalletTransactionType
from app.routers.payments import fund_wallet, verify_and_apply_wallet_funding
from app.schemas.payment import WalletFundRequest


def test_wallet_fund_starts_flutterwave_checkout_without_crediting_balance():
    user = User(
        email="consumer@example.com",
        full_name="Wallet Consumer",
        role=UserRole.CONSUMER,
        wallet_balance=Decimal("125.00"),
    )
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: user)
    )
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    request = SimpleNamespace(
        headers={},
        url=SimpleNamespace(scheme="https", netloc="api.example.com"),
    )

    async def run():
        with (
            patch("app.routers.payments.make_tx_ref", return_value="wallet-ref-123"),
            patch(
                "app.routers.payments.create_flutterwave_payment",
                return_value={
                    "status": "success",
                    "data": {"link": "https://checkout.example/wallet"},
                },
            ) as create_checkout,
        ):
            transaction = await fund_wallet(
                WalletFundRequest(amount=500, currency="NGN", payment_method="card"),
                request,
                user,
                session,
            )
        return transaction, create_checkout

    transaction, create_checkout = asyncio.run(run())

    assert transaction.status == WalletTransactionStatus.pending
    assert transaction.reference == "wallet-ref-123"
    assert transaction.amount == Decimal("500.00")
    assert transaction.balance_before == Decimal("125.00")
    assert transaction.balance_after == Decimal("125.00")
    assert "checkout_url" in transaction.gateway_response
    assert user.wallet_balance == Decimal("125.00")
    checkout_payload = create_checkout.call_args.args[0]
    assert checkout_payload["amount"] == 500
    assert checkout_payload["currency"] == "NGN"
    assert checkout_payload["tx_ref"] == "wallet-ref-123"
    assert checkout_payload["payment_options"] == "card"
    assert checkout_payload["meta"] == {"user_id": str(user.id)}
    assert checkout_payload["customizations"]["description"] == "Wallet funding"


def test_only_consumers_can_start_wallet_funding():
    user = User(email="host@example.com", hashed_password="x", role=UserRole.HOST)
    session = MagicMock()
    session.execute = AsyncMock()

    async def run():
        with pytest.raises(HTTPException) as exc_info:
            await fund_wallet(
                WalletFundRequest(amount=500),
                SimpleNamespace(),
                user,
                session,
            )
        assert exc_info.value.status_code == 403

    asyncio.run(run())
    session.execute.assert_not_awaited()


def test_account_with_consumer_role_can_start_wallet_funding():
    user = User(
        email="dual-role@example.com",
        hashed_password="x",
        role=UserRole.HOST,
        roles=[UserRole.CONSUMER.value],
        wallet_balance=Decimal("0.00"),
    )
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: user)
    )
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    request = SimpleNamespace(
        headers={},
        url=SimpleNamespace(scheme="https", netloc="api.example.com"),
    )

    async def run():
        with (
            patch("app.routers.payments.make_tx_ref", return_value="wallet-dual-role"),
            patch(
                "app.routers.payments.create_flutterwave_payment",
                return_value={"status": "success", "data": {"link": "https://checkout.example/wallet"}},
            ),
        ):
            return await fund_wallet(WalletFundRequest(amount=500), request, user, session)

    transaction = asyncio.run(run())
    assert transaction.status == WalletTransactionStatus.pending


def test_verified_wallet_funding_credits_once():
    user = User(
        email="consumer@example.com",
        role=UserRole.CONSUMER,
        wallet_balance=Decimal("20.00"),
    )
    transaction = WalletTransaction(
        id=__import__("uuid").uuid4(),
        user_id=user.id,
        amount=Decimal("75.00"),
        currency="NGN",
        balance_before=Decimal("20.00"),
        balance_after=Decimal("20.00"),
        status=WalletTransactionStatus.pending,
        transaction_type=WalletTransactionType.credit,
        reference="wallet-ref-456",
        description="Wallet funding",
    )
    session = MagicMock()
    session.execute = AsyncMock(
        return_value=SimpleNamespace(scalar_one_or_none=lambda: user)
    )
    session.commit = AsyncMock()
    session.refresh = AsyncMock()
    verified = {
        "status": "success",
        "data": {
            "tx_ref": "wallet-ref-456",
            "status": "successful",
            "amount": 75,
            "currency": "NGN",
        },
    }

    async def run():
        await verify_and_apply_wallet_funding(session, transaction, verified)
        await verify_and_apply_wallet_funding(session, transaction, verified)

    asyncio.run(run())

    assert transaction.status == WalletTransactionStatus.success
    assert user.wallet_balance == Decimal("95.00")
    assert transaction.balance_before == Decimal("20.00")
    assert transaction.balance_after == Decimal("95.00")
    assert session.execute.await_count == 1
    assert session.commit.await_count == 2
