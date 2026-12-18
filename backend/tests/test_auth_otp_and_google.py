"""Unit tests for OTP/phone security helpers, auth config flags, and SMTP/SpeedSMS notifiers."""

from email.message import EmailMessage
import hashlib
import hmac
import smtplib
from unittest.mock import MagicMock

import httpx
import pytest

from app.core.config import Settings, settings
from app.core.security import (
    generate_otp_code,
    hash_otp_code,
    mask_email,
    mask_phone,
    normalize_vn_phone,
    verify_otp_code,
)
from app.modules.auth.notifier import (
    dispatch_otp,
    send_email_otp,
    send_sms_otp,
)


# ---------------------------------------------------------------------------
# normalize_vn_phone
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("0901234567", "84901234567"),
        ("+84 901-234-567", "84901234567"),
        ("84901234567", "84901234567"),
        ("038.123.4567", "84381234567"),
        ("(+84) 567 890 123", "84567890123"),
        ("(84) 701-234-567", "84701234567"),
        ("  0812 345 678  ", "84812345678"),
    ],
)
def test_normalize_vn_phone_valid(raw: str, expected: str) -> None:
    assert normalize_vn_phone(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "12345",
        "0123456789",
        "0201234567",
        "090123456",
        "09012345678",
        "090abc4567",
        "+1 555-123-4567",
        "840901234567",
    ],
)
def test_normalize_vn_phone_invalid(raw: str) -> None:
    with pytest.raises(ValueError, match="Số điện thoại Việt Nam không hợp lệ."):
        normalize_vn_phone(raw)


# ---------------------------------------------------------------------------
# mask_email & mask_phone
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "email,expected",
    [
        ("anneiry@gmail.com", "an***@gmail.com"),
        ("abc@example.vn", "ab***@example.vn"),
        ("ab@gmail.com", "a***@gmail.com"),
        ("a@gmail.com", "a***@gmail.com"),
        ("not-an-email", "***"),
        ("@gmail.com", "***"),
    ],
)
def test_mask_email(email: str, expected: str) -> None:
    assert mask_email(email) == expected


@pytest.mark.parametrize(
    "phone,expected",
    [
        ("84901234567", "8490***567"),
        ("0901234567", "0901***567"),
        ("123456", "12***56"),
        ("1234", "***"),
        ("", "***"),
    ],
)
def test_mask_phone(phone: str, expected: str) -> None:
    assert mask_phone(phone) == expected


# ---------------------------------------------------------------------------
# generate_otp_code, hash_otp_code, verify_otp_code
# ---------------------------------------------------------------------------


def test_generate_otp_code_format_and_zero_padding(monkeypatch: pytest.MonkeyPatch) -> None:
    code = generate_otp_code()
    assert len(code) == 6
    assert code.isdigit()

    monkeypatch.setattr("app.core.security.secrets.randbelow", lambda _: 42)
    assert generate_otp_code() == "000042"


def test_hash_and_verify_otp_code_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "JWT_SECRET_KEY", "unit-test-otp-hmac-secret-key-32b")
    digest = hash_otp_code("REGISTER", "farmer@example.com", "123456")

    expected = hmac.new(
        b"unit-test-otp-hmac-secret-key-32b",
        b"REGISTER:farmer@example.com:123456",
        hashlib.sha256,
    ).hexdigest()
    assert digest == expected
    assert len(digest) == 64

    assert verify_otp_code("REGISTER", "farmer@example.com", "123456", digest) is True
    assert verify_otp_code("REGISTER", "farmer@example.com", "654321", digest) is False
    assert verify_otp_code("RESET_PASSWORD", "farmer@example.com", "123456", digest) is False
    assert verify_otp_code("REGISTER", "other@example.com", "123456", digest) is False
    assert verify_otp_code("REGISTER", "farmer@example.com", "", digest) is False
    assert verify_otp_code("REGISTER", "farmer@example.com", "123456", "") is False


# ---------------------------------------------------------------------------
# Settings dynamic capability properties & OTP defaults
# ---------------------------------------------------------------------------


def test_settings_otp_and_oauth_properties(monkeypatch: pytest.MonkeyPatch) -> None:
    assert isinstance(Settings.email_otp_enabled, property)
    assert isinstance(Settings.sms_otp_enabled, property)
    assert isinstance(Settings.google_oauth_enabled, property)

    monkeypatch.setattr(settings, "SMTP_USERNAME", "")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "")
    assert settings.email_otp_enabled is False

    monkeypatch.setattr(settings, "SMTP_USERNAME", "sender@gmail.com")
    assert settings.email_otp_enabled is False

    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy-app-pass")
    assert settings.email_otp_enabled is True

    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "")
    assert settings.sms_otp_enabled is False
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "dummy-token")
    assert settings.sms_otp_enabled is True

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [])
    assert settings.google_oauth_enabled is False
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", ["client-1.apps.googleusercontent.com"])
    assert settings.google_oauth_enabled is True

    assert settings.OTP_EXPIRE_SECONDS == 300
    assert settings.OTP_RESEND_COOLDOWN_SECONDS == 60
    assert settings.OTP_MAX_ATTEMPTS == 5
    assert settings.OTP_MAX_SENDS_PER_HOUR == 5


# ---------------------------------------------------------------------------
# send_email_otp
# ---------------------------------------------------------------------------


def test_send_email_otp_ssl_port_465(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "noreply@example.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy-secret")
    monkeypatch.setattr(settings, "SMTP_FROM_NAME", "IOT_AI_SOIL")

    mock_server = MagicMock()
    mock_ssl_cls = MagicMock()
    mock_ssl_cls.return_value.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP_SSL", mock_ssl_cls)

    send_email_otp("user@example.com", "048291", "REGISTER")

    mock_ssl_cls.assert_called_once_with("smtp.gmail.com", 465, timeout=10)
    mock_server.login.assert_called_once_with("noreply@example.com", "dummy-secret")
    mock_server.send_message.assert_called_once()

    sent_msg = mock_server.send_message.call_args.args[0]
    assert isinstance(sent_msg, EmailMessage)
    assert sent_msg["To"] == "user@example.com"
    assert "IOT_AI_SOIL" in sent_msg["From"]
    assert "IOT_AI_SOIL" in sent_msg["Subject"]
    plain_part = sent_msg.get_body(preferencelist=("plain",))
    html_part = sent_msg.get_body(preferencelist=("html",))
    assert plain_part is not None
    assert "048291" in plain_part.get_content()
    assert "5 phút" in plain_part.get_content()
    assert html_part is not None
    assert "048291" in html_part.get_content()


def test_send_email_otp_starttls_port_587(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 587)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "noreply@example.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy-secret")
    monkeypatch.setattr(settings, "SMTP_FROM_NAME", "IOT_AI_SOIL")

    mock_server = MagicMock()
    mock_smtp_cls = MagicMock()
    mock_smtp_cls.return_value.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP", mock_smtp_cls)

    send_email_otp("user@example.com", "991122", "RESET_PASSWORD")

    mock_smtp_cls.assert_called_once_with("smtp.gmail.com", 587, timeout=10)
    mock_server.starttls.assert_called_once_with()
    mock_server.login.assert_called_once_with("noreply@example.com", "dummy-secret")
    mock_server.send_message.assert_called_once()

    sent_msg = mock_server.send_message.call_args.args[0]
    assert "khôi phục mật khẩu" in sent_msg["Subject"].lower()


def test_send_email_otp_unconfigured_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SMTP_USERNAME", "")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "")

    with pytest.raises(RuntimeError):
        send_email_otp("user@example.com", "123456", "REGISTER")


def test_send_email_otp_smtp_failure_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "noreply@example.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy-secret")

    mock_ssl_cls = MagicMock(side_effect=smtplib.SMTPConnectError(421, b"down"))
    monkeypatch.setattr(smtplib, "SMTP_SSL", mock_ssl_cls)

    with pytest.raises(RuntimeError):
        send_email_otp("user@example.com", "123456", "REGISTER")


# ---------------------------------------------------------------------------
# send_sms_otp
# ---------------------------------------------------------------------------


def test_send_sms_otp_register_without_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "speed-token-xyz")
    monkeypatch.setattr(settings, "SPEEDSMS_SMS_TYPE", 2)
    monkeypatch.setattr(settings, "SPEEDSMS_SENDER", "")

    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {"status": "success", "code": "00", "data": {"tranId": 123}}
    mock_post = MagicMock(return_value=mock_resp)
    monkeypatch.setattr(httpx, "post", mock_post)

    send_sms_otp("84901234567", "123456", "REGISTER")

    mock_post.assert_called_once_with(
        "https://api.speedsms.vn/index.php/sms/send",
        auth=("speed-token-xyz", "x"),
        json={
            "to": ["84901234567"],
            "content": "Ma xac thuc IOT_AI_SOIL cua ban la 123456. Hieu luc 5 phut.",
            "sms_type": 2,
        },
        timeout=10.0,
    )
    sent_content = mock_post.call_args.kwargs["json"]["content"]
    assert sent_content.isascii()


def test_send_sms_otp_reset_password_with_sender(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "speed-token-xyz")
    monkeypatch.setattr(settings, "SPEEDSMS_SMS_TYPE", 3)
    monkeypatch.setattr(settings, "SPEEDSMS_SENDER", "NONGTHINH")

    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {"status": "success"}
    mock_post = MagicMock(return_value=mock_resp)
    monkeypatch.setattr(httpx, "post", mock_post)

    send_sms_otp("84901234567", "654321", "RESET_PASSWORD")

    payload = mock_post.call_args.kwargs["json"]
    assert payload == {
        "to": ["84901234567"],
        "content": "Ma khoi phuc mat khau IOT_AI_SOIL: 654321. Hieu luc 5 phut.",
        "sms_type": 3,
        "sender": "NONGTHINH",
    }
    assert payload["content"].isascii()


def test_send_sms_otp_unconfigured_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "")

    with pytest.raises(RuntimeError):
        send_sms_otp("84901234567", "123456", "REGISTER")


def test_send_sms_otp_http_error_status_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "speed-token-xyz")
    mock_resp = MagicMock(status_code=502)
    monkeypatch.setattr(httpx, "post", MagicMock(return_value=mock_resp))

    with pytest.raises(RuntimeError, match="502"):
        send_sms_otp("84901234567", "123456", "REGISTER")


def test_send_sms_otp_json_error_status_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "speed-token-xyz")
    mock_resp = MagicMock(status_code=200)
    mock_resp.json.return_value = {"status": "error", "code": "007", "message": "ip locked"}
    monkeypatch.setattr(httpx, "post", MagicMock(return_value=mock_resp))

    with pytest.raises(RuntimeError, match="ip locked"):
        send_sms_otp("84901234567", "123456", "REGISTER")


def test_send_sms_otp_network_exception_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "speed-token-xyz")
    monkeypatch.setattr(httpx, "post", MagicMock(side_effect=httpx.ConnectTimeout("timeout")))

    with pytest.raises(RuntimeError):
        send_sms_otp("84901234567", "123456", "REGISTER")


# ---------------------------------------------------------------------------
# dispatch_otp
# ---------------------------------------------------------------------------


def test_dispatch_otp_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    email_calls = []
    sms_calls = []
    monkeypatch.setattr(
        "app.modules.auth.notifier.send_email_otp",
        lambda dest, code, purpose: email_calls.append((dest, code, purpose)),
    )
    monkeypatch.setattr(
        "app.modules.auth.notifier.send_sms_otp",
        lambda dest, code, purpose: sms_calls.append((dest, code, purpose)),
    )

    dispatch_otp("email", "a@example.com", "111222", "REGISTER")
    dispatch_otp("sms", "84901234567", "333444", "RESET_PASSWORD")

    assert email_calls == [("a@example.com", "111222", "REGISTER")]
    assert sms_calls == [("84901234567", "333444", "RESET_PASSWORD")]

    with pytest.raises(ValueError):
        dispatch_otp("zalo", "84901234567", "111222", "REGISTER")
