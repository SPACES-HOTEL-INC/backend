import hashlib
import hmac
import time
import uuid
from decimal import Decimal
from typing import Any

import httpx

from ..config import settings


def make_tx_ref(prefix: str = "spaces") -> str:
    """Build a transaction reference that is unique and human-readable."""
    stamp = int(time.time())
    random_part = uuid.uuid4().hex[:8]
    return f"{prefix}-{stamp}-{random_part}"


def verify_webhook_signature(payload: bytes | str, signature: str | None, secret: str) -> bool:
    """Validate a Flutterwave webhook using the gateway secret.

    Flutterwave sends a ``verif-hash`` header whose value is the exact webhook
    secret configured in the dashboard. HMAC verification is retained as a
    compatibility fallback for callers that use signed payloads.
    """
    if not secret or not signature:
        return False

    if hmac.compare_digest(signature, secret):
        return True

    if isinstance(payload, str):
        payload_bytes = payload.encode("utf-8")
    else:
        payload_bytes = payload

    expected = hmac.new(secret.encode("utf-8"), payload_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(signature.lower(), expected.lower())


def build_checkout_payload(
    *,
    amount: float | int | Decimal,
    currency: str,
    email: str,
    tx_ref: str,
    booking_id: str | None = None,
    user_id: str,
    payment_options: str = "card",
    redirect_url: str | None = None,
    customer_name: str | None = None,
    description: str = "Booking payment",
    client_reference: str | None = None,
) -> dict[str, Any]:
    """Create a standard Flutterwave checkout payload for server-side initiation."""
    amount_value = float(amount)
    if amount_value.is_integer():
        amount_value = int(amount_value)

    meta = {"user_id": str(user_id)}
    if booking_id:
        meta["booking_id"] = str(booking_id)
    if client_reference:
        meta["client_reference"] = client_reference

    return {
        "amount": amount_value,
        "currency": (currency or "NGN").upper(),
        "tx_ref": tx_ref,
        "redirect_url": redirect_url or "https://example.com/payment/callback",
        "payment_options": payment_options,
        "customer": {
            "email": email,
            "name": customer_name or email,
        },
        "customizations": {
            "title": "Spaces wallet funding" if description == "Wallet funding" else "Spaces booking payment",
            "description": description,
            "logo": "https://example.com/logo.png",
        },
        "meta": meta,
    }


def create_flutterwave_payment(payload: dict[str, Any]) -> dict[str, Any]:
    """Initialize a payment request against the Flutterwave API."""
    if not settings.FLW_SECRET_KEY:
        raise RuntimeError("FLW_SECRET_KEY is not configured")

    base_url = settings.FLW_BASE_URL.rstrip("/")
    headers = {
        "Authorization": f"Bearer {settings.FLW_SECRET_KEY}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    try:
        response = httpx.post(f"{base_url}/payments", json=payload, headers=headers, timeout=30)
        response.raise_for_status()
    except httpx.HTTPStatusError as exc:
        failed_response = exc.response
        response_text = failed_response.text
        content_type = failed_response.headers.get("content-type", "").lower()
        cloudflare_ray = failed_response.headers.get("cf-ray")
        if cloudflare_ray or "cloudflare" in response_text.lower():
            detail = (
                "The request was blocked by Cloudflare. Confirm FLW_BASE_URL is "
                "https://api.flutterwave.com/v3; if it is, contact Flutterwave support "
                "with the Cloudflare Ray ID"
            )
            if cloudflare_ray:
                detail += f" {cloudflare_ray}"
        elif "json" in content_type:
            try:
                body = failed_response.json()
            except ValueError:
                body = {}
            detail = body.get("message") if isinstance(body, dict) else None
            detail = detail or f"HTTP {failed_response.status_code} from the payment gateway"
        else:
            detail = f"HTTP {failed_response.status_code} from the payment gateway"
        raise RuntimeError(f"Flutterwave rejected the payment request: {detail}") from exc
    return response.json()


def verify_flutterwave_transaction(transaction_id: str | int) -> dict[str, Any]:
    """Look up the current gateway status for a payment reference."""
    if not settings.FLW_SECRET_KEY:
        raise RuntimeError("FLW_SECRET_KEY is not configured")

    base_url = settings.FLW_BASE_URL.rstrip("/")
    headers = {
        "Authorization": f"Bearer {settings.FLW_SECRET_KEY}",
        "Accept": "application/json",
    }

    response = httpx.get(f"{base_url}/transactions/{transaction_id}/verify", headers=headers, timeout=30)
    response.raise_for_status()
    return response.json()


def verify_flutterwave_transaction_by_reference(tx_ref: str) -> dict[str, Any]:
    """Verify a Flutterwave transaction when its numeric ID is unavailable."""
    if not settings.FLW_SECRET_KEY:
        raise RuntimeError("FLW_SECRET_KEY is not configured")

    base_url = settings.FLW_BASE_URL.rstrip("/")
    headers = {
        "Authorization": f"Bearer {settings.FLW_SECRET_KEY}",
        "Accept": "application/json",
    }
    response = httpx.get(
        f"{base_url}/transactions/verify_by_reference",
        params={"tx_ref": tx_ref},
        headers=headers,
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def normalize_payment_response(response: dict[str, Any], *, payment_method: str = "flutterwave") -> dict[str, Any]:
    """Return provider response plus predictable checkout/transfer aliases."""
    normalized = dict(response)
    data_value = response.get("data")
    data: dict[str, Any] = data_value if isinstance(data_value, dict) else {}

    if data:
        normalized.update({
            "id": data.get("id"),
            "transaction_ref": data.get("tx_ref") or data.get("reference") or data.get("flw_ref"),
            "amount": data.get("amount", response.get("amount")),
            "currency": data.get("currency", response.get("currency", "NGN")),
            "status": data.get("status", normalized.get("status")),
            "payment_method": data.get("payment_type", payment_method),
        })
        normalized = {key: value for key, value in normalized.items() if key not in {"created_at", "updated_at", "data"} and value is not None}

    gateway_details = dict(normalized.get("gateway_response") or {})
    checkout_url = data.get("link") or data.get("checkout_url") or data.get("authorization_url")
    if checkout_url:
        gateway_details["checkout_url"] = checkout_url
        normalized["checkout_url"] = checkout_url

    if payment_method == "bank_transfer":
        transfer = {
            "account_number": data.get("account_number") or data.get("account"),
            "bank_name": data.get("bank_name") or data.get("bank"),
            "amount": data.get("amount") or normalized.get("amount"),
            "reference": data.get("reference") or data.get("tx_ref") or data.get("flw_ref"),
        }
        transfer = {key: value for key, value in transfer.items() if value is not None}
        gateway_details.update(transfer)
        normalized["bank_transfer"] = transfer

    if gateway_details:
        normalized["gateway_response"] = gateway_details

    return normalized
