"""Resend transactional email transport.

All messages share a responsive branded layout and include support contacts.
"""

import asyncio
import html
import logging
import base64
from pathlib import Path

import resend
from resend.exceptions import ResendError

from ..config import settings

logger = logging.getLogger(__name__)

SUPPORT_EMAILS = ("info@spaceaeon.online", "info2@spaceaeon.online")
LOGO_PATH = Path(__file__).resolve().parents[2] / "SpaceAeon Logo.png"
LOGO_CONTENT_ID = "spaceaeon-logo"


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


def _display_name(name: str | None = None, recipient: str | None = None) -> str:
    if name and name.strip():
        return name.strip().split()[0]
    if recipient:
        local_part = recipient.split("@", 1)[0].replace(".", " ").replace("_", " ").replace("-", " ").strip()
        if local_part:
            return local_part[:1].upper() + local_part[1:].lower()
    return "there"


def _brand_email_html(title: str, content: str, preheader: str = "") -> str:
    logo = _logo_attachment()
    logo_html = (
        f'<img src="cid:{LOGO_CONTENT_ID}" width="72" height="72" alt="SpaceAeon" '
        'style="display:block;width:72px;height:72px;margin:0 auto 12px;border-radius:16px;">'
        if logo else ""
    )
    support_links = " &nbsp;|&nbsp; ".join(
        f'<a href="mailto:{address}" style="color:#52736d;text-decoration:none;">{address}</a>'
        for address in SUPPORT_EMAILS
    )
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width,initial-scale=1">
  <title>{html.escape(title)}</title>
</head>
<body style="margin:0;padding:0;background:#f3f7f6;font-family:Arial,'Segoe UI',sans-serif;color:#17233c;">
  <div style="display:none;max-height:0;overflow:hidden;opacity:0;">{html.escape(preheader)}</div>
  <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="background:#f3f7f6;padding:32px 12px;">
    <tr><td align="center">
      <table role="presentation" width="100%" cellspacing="0" cellpadding="0" border="0" style="max-width:600px;background:#ffffff;border-radius:18px;overflow:hidden;box-shadow:0 8px 28px rgba(23,35,60,.08);">
        <tr><td style="padding:28px 36px 20px;text-align:center;border-bottom:1px solid #edf2f1;">
          {logo_html}
          <div style="font-size:22px;font-weight:700;color:#17233c;letter-spacing:.2px;">SpaceAeon</div>
        </td></tr>
        <tr><td style="padding:34px 36px 38px;font-size:16px;line-height:1.65;color:#354052;">
          {content}
        </td></tr>
        <tr><td style="padding:22px 36px;background:#f8faf9;text-align:center;border-top:1px solid #edf2f1;font-size:13px;line-height:1.7;color:#66756f;">
          Need help? Contact us at<br>{support_links}<br>
          <span style="color:#94a19d;">&copy; SpaceAeon. Your stay, made simple.</span>
        </td></tr>
      </table>
    </td></tr>
  </table>
</body>
</html>"""


def _logo_attachment() -> dict | None:
    try:
        data = LOGO_PATH.read_bytes()
        return {
            "content": base64.b64encode(data).decode("ascii"),
            "filename": "spaceaeon-logo.png",
            "content_type": "image/png",
            "content_id": LOGO_CONTENT_ID,
        }
    except OSError:
        return None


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
        "html": _brand_email_html(subject, html_body),
    }
    if text_body:
        params["text"] = text_body

    logo_attachment = _logo_attachment()
    if logo_attachment:
        params["attachments"] = [logo_attachment]

    result = await asyncio.to_thread(_send_sync, params)
    logger.info("Email dispatched to %s via Resend", recipient)
    return result


def build_otp_email(recipient: str, code: str, name: str | None = None) -> dict:
    """Compose the email verification message for a freshly issued OTP."""
    minutes = settings.OTP_EXPIRY_MINUTES
    first_name = html.escape(_display_name(name, recipient))
    safe_code = html.escape(code)
    text = (
        f"Hi {first_name},\n\nYour email verification code is {code}.\n\n"
        f"It expires in {minutes} minutes. "
        "If you did not create a SpaceAeon account, ignore this message."
    )
    body = (
        f"<p>Hi <strong>{first_name}</strong>,</p>"
        "<p>Use this code to verify your SpaceAeon account:</p>"
        f'<div style="margin:24px 0;padding:18px;background:#eff7f5;border:1px solid #d8e9e5;'
        r'border-radius:12px;text-align:center;font-size:30px;font-weight:700;letter-spacing:7px;color:#17233c;">'
        f"{safe_code}</div>"
        f"<p>This code expires in <strong>{minutes} minutes</strong>.</p>"
        "<p>If you did not create a SpaceAeon account, you can safely ignore this email.</p>"
    )
    return {"subject": "Verify your SpaceAeon account", "text": text, "html": body}


async def send_email(recipient: str, code: str, name: str | None = None) -> dict:
    """Send the OTP email to recipient through Resend."""
    message = build_otp_email(recipient, code, name)
    return await send_notification(recipient, message["subject"], message["html"], message["text"])


async def send_password_reset_email(recipient: str, reset_token: str, name: str | None = None) -> dict:
    """Send a password-reset link through Resend."""
    frontend_url = settings.FRONTEND_URL.rstrip("/")
    reset_url = f"{frontend_url}/reset-password?token={html.escape(reset_token, quote=True)}"
    first_name = html.escape(_display_name(name, recipient))
    subject = "Reset your SpaceAeon password"
    text = f"Hi {first_name},\n\nReset your password using this link: {reset_url}\n\nIf you did not request this, ignore it."
    body = (
        f"<p>Hi <strong>{first_name}</strong>,</p>"
        "<p>We received a request to reset your SpaceAeon password.</p>"
        f'<p style="margin:26px 0;"><a href="{reset_url}" style="display:inline-block;padding:13px 22px;background:#60c3ad;color:#ffffff;text-decoration:none;border-radius:8px;font-weight:700;">Reset password</a></p>'
        "<p>If you did not request this change, you can safely ignore this email.</p>"
    )
    return await send_notification(recipient, subject, body, text)


async def send_password_changed_email(recipient: str, name: str | None = None) -> dict:
    first_name = html.escape(_display_name(name, recipient))
    subject = "Your SpaceAeon password has changed"
    text = f"Hi {first_name},\n\nYour SpaceAeon password was changed successfully. If this was not you, reset your password immediately or contact info@spaceaeon.online."
    body = (
        f"<p>Hi <strong>{first_name}</strong>,</p>"
        "<p>Your SpaceAeon password was changed successfully.</p>"
        '<div style="margin:22px 0;padding:16px 18px;background:#fff7ed;border-left:4px solid #f59e0b;border-radius:6px;">'
        "If this wasn't you, reset your password immediately or contact us at <a href=\"mailto:info@spaceaeon.online\" style=\"color:#52736d;\">info@spaceaeon.online</a>."
        "</div>"
    )
    return await send_notification(recipient, subject, body, text)


async def send_login_email(recipient: str, name: str | None = None) -> dict:
    first_name = html.escape(_display_name(name, recipient))
    subject = "New login to your SpaceAeon account"
    text = f"Hi {first_name},\n\nA successful login to your SpaceAeon account was recorded. If this wasn't you, reset your password immediately."
    body = (
        f"<p>Hi <strong>{first_name}</strong>,</p>"
        "<p>A successful login to your SpaceAeon account was recorded.</p>"
        '<div style="margin:22px 0;padding:16px 18px;background:#eff7f5;border-radius:8px;">'
        "If this wasn't you, reset your password immediately or contact our support team."
        "</div>"
    )
    return await send_notification(recipient, subject, body, text)


async def send_booking_email(
    recipient: str,
    *,
    booking_id: str,
    status_name: str,
    spc_code: str | None = None,
    name: str | None = None,
) -> dict:
    first_name = html.escape(_display_name(name, recipient))
    safe_status = html.escape(status_name)
    safe_booking = html.escape(str(booking_id))
    subject = f"Your SpaceAeon booking is {status_name}"
    code_line = f"\nSPC/receipt code: {spc_code}" if spc_code else ""
    text = f"Hi {first_name},\n\nBooking {booking_id} is {status_name}.{code_line}\n\nNeed help? Email info@spaceaeon.online or info2@spaceaeon.online."
    code_card = (
        f'<div style="margin:18px 0;padding:16px 18px;background:#eff7f5;border-radius:8px;"><strong>SPC/receipt code:</strong> {html.escape(spc_code)}</div>'
        if spc_code else ""
    )
    body = (
        f"<p>Hi <strong>{first_name}</strong>,</p>"
        f"<p>Your booking <strong>{safe_booking}</strong> is <strong>{safe_status}</strong>.</p>"
        f"{code_card}"
        "<p>You can view and manage your booking in your SpaceAeon account.</p>"
    )
    return await send_notification(recipient, subject, body, text)
