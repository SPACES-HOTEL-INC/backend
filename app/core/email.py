"""Resend transactional email transport.

This module keeps provider details in one place and exposes simple helpers for
OTP, security, booking, and payment notifications.
"""

import asyncio
import html
import logging

import resend
from resend.exceptions import ResendError

from ..config import settings

logger = logging.getLogger(__name__)


class EmailDeliveryError(RuntimeError):
    """Raised when Resend rejects or fails to accept a message."""


def is_email_configured() -> bool:
    return bool(settings.RESEND_API_KEY and settings.EMAILS_FROM)


def _from_address() -> str:
    return settings.EMAILS_FROM or f"{settings.EMAILS_FROM_NAME} <onboarding@resend.dev>"


def _send_sync(params: dict) -> dict:
    resend.api_key = settings.RESEND_API_KEY
    try:
        return resend.Emails.send(params)
    except ResendError as exc:
        raise EmailDeliveryError(f"Resend rejected the message: {exc}") from exc
    except Exception as exc:
        raise EmailDeliveryError(f"Resend request failed: {exc}") from exc


async def send_notification(
    recipient: str,
    subject: str,
    html_body: str,
    text_body: str | None = None,
) -> dict:
    """Send an HTML transactional email through Resend."""
    if not settings.RESEND_API_KEY:
        raise EmailDeliveryError("RESEND_API_KEY is not configured")
    if not settings.EMAILS_FROM:
        raise EmailDeliveryError("EMAILS_FROM is not configured")

    params = {
        "from": _from_address(),
        "to": [recipient],
        "subject": subject,
        "html": html_body,
    }
    if text_body:
        params["text"] = text_body

    result = await asyncio.to_thread(_send_sync, params)
    logger.info("Email dispatched to %s via Resend", recipient)
    return result


def build_otp_email(recipient: str, code: str) -> dict:
    """Compose the email verification message for a freshly issued OTP."""
    minutes = settings.OTP_EXPIRY_MINUTES
    text = (
        f"Your email verification code is {code}.\n\n"
        f"It expires in {minutes} minutes. "
        "If you did not create a Spaces account, ignore this message."
    )
    body = (
        "<p>Your email verification code is:</p>"
        f'<p style="font-size:28px;font-weight:700;letter-spacing:4px;margin:16px 0;">{html.escape(code)}</p>'
        f"<p>It expires in {minutes} minutes.</p>"
        "<p>If you did not create a Spaces account, ignore this message.</p>"
    )
    return {"subject": "Verify your Spaces account", "text": text, "html": body}


async def send_email(recipient: str, code: str) -> dict:
    """Send the OTP email to recipient through Resend."""
    message = build_otp_email(recipient, code)
    return await send_notification(
        recipient=recipient,
        subject=message["subject"],
        html_body=message["html"],
        text_body=message["text"],
    )


async def send_password_reset_email(recipient: str, reset_token: str) -> dict:
    """Send a password-reset link through Resend."""
    frontend_url = settings.FRONTEND_URL.rstrip("/")
    reset_url = f"{frontend_url}/reset-password?token={html.escape(reset_token, quote=True)}"
    subject = "Reset your Spaces password"
    text = f"Reset your password using this link: {reset_url}\nIf you did not request this, ignore it."
    body = (
        "<p>We received a request to reset your Spaces password.</p>"
        f'<p><a href="{reset_url}" style="display:inline-block;padding:12px 18px;background:#111827;color:#fff;text-decoration:none;border-radius:6px;">Reset password</a></p>'
        "<p>If you did not request this, ignore this message.</p>"
    )
    return await send_notification(recipient, subject, body, text)


async def send_password_changed_email(recipient: str) -> dict:
    subject = "Your Spaces password has changed"
    text = "Your Spaces password was changed. If this was not you, reset your password immediately."
    body = (
        "<p>Your Spaces password was changed successfully.</p>"
        "<p>If this was not you, reset your password immediately.</p>"
    )
    return await send_notification(recipient, subject, body, text)


async def send_login_email(recipient: str, name: str | None = None) -> dict:
    subject = "New login to your Spaces account"
    display_name = html.escape(name or "there")
    text = "A successful login to your Spaces account was recorded."
    body = f"<p>Hello {display_name},</p><p>A successful login to your Spaces account was recorded.</p>"
    return await send_notification(recipient, subject, body, text)


async def send_booking_email(
    recipient: str,
    *,
    booking_id: str,
    status_name: str,
    spc_code: str | None = None,
) -> dict:
    subject = f"Your Spaces booking is {status_name}"
    code_line = f"<p><strong>SPC/receipt code:</strong> {html.escape(spc_code)}</p>" if spc_code else ""
    text_code = f"\nSPC/receipt code: {spc_code}" if spc_code else ""
    text = f"Booking {booking_id} is {status_name}.{text_code}"
    body = (
        f"<p>Your booking <strong>{html.escape(str(booking_id))}</strong> is "
        f"<strong>{html.escape(status_name)}</strong>.</p>{code_line}"
    )
    return await send_notification(recipient, subject, body, text)
