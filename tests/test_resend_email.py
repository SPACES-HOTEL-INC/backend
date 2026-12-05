import asyncio
from unittest.mock import patch

from app.core.email import build_otp_email, send_notification


def test_build_otp_email_contains_code():
    message = build_otp_email("guest@example.com", "123456")
    assert message["subject"] == "Verify your Spaces account"
    assert "123456" in message["text"]
    assert "123456" in message["html"]


def test_send_notification_uses_resend_params():
    from app.core import email as email_module

    with (
        patch("app.core.email._send_sync", return_value={"id": "email-123"}) as send_sync,
        patch.object(email_module.settings, "RESEND_API_KEY", "re_test"),
        patch.object(email_module.settings, "EMAILS_FROM", "Spaces <onboarding@resend.dev>"),
    ):
        result = asyncio.run(send_notification("guest@example.com", "Test", "<p>Hello</p>", "Hello"))

    assert result == {"id": "email-123"}
    params = send_sync.call_args.args[0]
    assert params["to"] == ["guest@example.com"]
    assert params["subject"] == "Test"
    assert params["html"] == "<p>Hello</p>"
