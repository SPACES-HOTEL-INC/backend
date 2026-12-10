from decimal import Decimal

from app.models.user import User
from app.models.wallet import WalletTransaction, WalletTransactionType
from app.schemas.payment import WalletFundRequest, WalletPayRequest


def test_wallet_models_and_requests_exist():
    user = User(email="wallet@example.com", hashed_password="x", wallet_balance=Decimal("250.00"))
    assert Decimal(str(user.wallet_balance)) == Decimal("250.00")

    fund = WalletFundRequest(amount=500, reference="fund-1")
    pay = WalletPayRequest(booking_id="00000000-0000-0000-0000-000000000001")
    assert fund.amount == 500
    assert str(pay.booking_id) == "00000000-0000-0000-0000-000000000001"


def test_wallet_transaction_type_values():
    assert WalletTransactionType.credit.value == "credit"
    assert WalletTransactionType.debit.value == "debit"
    assert WalletTransactionType.refund.value == "refund"
