"""Unit & API tests for OTP/phone security helpers, Firebase Phone Auth, SMTP notifier, and Google OAuth."""

from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
import hashlib
import hmac
import smtplib
import time
from unittest.mock import MagicMock

import pytest

from app.core.config import Settings, settings
from app.core.security import (
    generate_otp_code,
    hash_otp_code,
    hash_password,
    mask_email,
    mask_phone,
    normalize_vn_phone,
    verify_otp_code,
)
from app.modules.auth import firebase_auth, google_oauth
from app.modules.auth.firebase_auth import verify_firebase_phone_token
from app.modules.auth.google_oauth import verify_google_id_token
from app.modules.auth.models import AdminAuditLog, AuthOtpCode, User
from app.modules.auth.notifier import (
    dispatch_otp,
    send_email_otp,
)
from app.modules.farms.models import Device
from tests.conftest import seed_devices_for_user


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

    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_WEB_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_WEB_AUTH_DOMAIN", "")
    monkeypatch.setattr(settings, "FIREBASE_WEB_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_MESSAGING_SENDER_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_BUNDLE_ID", "")
    assert settings.sms_otp_enabled is False
    assert settings.firebase_web_config is None
    assert settings.firebase_mobile_config is None

    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "smartsoil-prod")
    assert settings.sms_otp_enabled is True
    assert settings.firebase_web_config is None
    assert settings.firebase_mobile_config is None

    monkeypatch.setattr(settings, "FIREBASE_WEB_API_KEY", "web-key-123")
    monkeypatch.setattr(settings, "FIREBASE_WEB_AUTH_DOMAIN", "smartsoil-prod.firebaseapp.com")
    monkeypatch.setattr(settings, "FIREBASE_WEB_APP_ID", "1:999:web:abc")
    monkeypatch.setattr(settings, "FIREBASE_MESSAGING_SENDER_ID", "999")
    assert settings.firebase_web_config == {
        "api_key": "web-key-123",
        "auth_domain": "smartsoil-prod.firebaseapp.com",
        "project_id": "smartsoil-prod",
        "app_id": "1:999:web:abc",
        "messaging_sender_id": "999",
    }

    monkeypatch.setattr(settings, "FIREBASE_ANDROID_API_KEY", "android-key")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_APP_ID", "1:999:android:def")
    assert settings.firebase_mobile_config == {
        "project_id": "smartsoil-prod",
        "messaging_sender_id": "999",
        "android_api_key": "android-key",
        "android_app_id": "1:999:android:def",
        "ios_api_key": None,
        "ios_app_id": None,
        "ios_bundle_id": None,
    }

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
# verify_firebase_phone_token
# ---------------------------------------------------------------------------

_TEST_FIREBASE_PROJECT_ID = "smartsoil-test-project"
_FAKE_FIREBASE_TOKEN = "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9.fake-firebase-phone-token"


def _make_firebase_phone_claims(**overrides) -> dict:
    claims = {
        "iss": f"https://securetoken.google.com/{_TEST_FIREBASE_PROJECT_ID}",
        "aud": _TEST_FIREBASE_PROJECT_ID,
        "sub": "firebase-uid-phone-001",
        "auth_time": int(time.time()),
        "phone_number": "+84901234567",
        "firebase": {"sign_in_provider": "phone"},
    }
    claims.update(overrides)
    return claims


def test_verify_firebase_phone_token_valid(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", _TEST_FIREBASE_PROJECT_ID)
    monkeypatch.setattr(settings, "OTP_EXPIRE_SECONDS", 300)

    captured_calls = []
    expected_claims = _make_firebase_phone_claims(phone_number="+84 901-234-567")

    def _fake_verify(token, request, audience=None, clock_skew_in_seconds=0):
        captured_calls.append((token, request, audience, clock_skew_in_seconds))
        return expected_claims

    monkeypatch.setattr("google.oauth2.id_token.verify_firebase_token", _fake_verify)

    result = verify_firebase_phone_token(_FAKE_FIREBASE_TOKEN)
    assert result == {
        "sub": "firebase-uid-phone-001",
        "phone": "84901234567",
        "phone_e164": "+84901234567",
        "auth_time": expected_claims["auth_time"],
    }
    assert len(captured_calls) == 1
    assert captured_calls[0][0] == _FAKE_FIREBASE_TOKEN
    assert captured_calls[0][2] == _TEST_FIREBASE_PROJECT_ID
    assert captured_calls[0][3] == 30


def test_verify_firebase_phone_token_unconfigured_raises(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "")
    with pytest.raises(RuntimeError, match="Firebase Phone Auth chưa được cấu hình."):
        verify_firebase_phone_token(_FAKE_FIREBASE_TOKEN)


def test_verify_firebase_phone_token_rejects_invalid_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", _TEST_FIREBASE_PROJECT_ID)
    monkeypatch.setattr(settings, "OTP_EXPIRE_SECONDS", 300)

    stale_auth_time = int(time.time()) - 400
    invalid_cases = [
        ("not-a-dict", "Token Firebase không hợp lệ."),
        (_make_firebase_phone_claims(iss="https://securetoken.google.com/other-project"), "Issuer Firebase không hợp lệ."),
        (_make_firebase_phone_claims(aud="other-project"), "Project ID Firebase không khớp."),
        (_make_firebase_phone_claims(sub="   "), "Token Firebase thiếu thông tin định danh."),
        (_make_firebase_phone_claims(firebase={"sign_in_provider": "password"}), "không phải phiên xác thực bằng số điện thoại"),
        (_make_firebase_phone_claims(firebase={"sign_in_provider": "google.com"}), "không phải phiên xác thực bằng số điện thoại"),
        (_make_firebase_phone_claims(firebase=None), "không phải phiên xác thực bằng số điện thoại"),
        (_make_firebase_phone_claims(phone_number="+14155552671"), "Số điện thoại Việt Nam trong token Firebase không hợp lệ."),
        (_make_firebase_phone_claims(phone_number=""), "Số điện thoại Việt Nam trong token Firebase không hợp lệ."),
        (_make_firebase_phone_claims(auth_time=stale_auth_time), "Phiên xác thực SMS đã hết hạn. Vui lòng nhận mã OTP mới."),
        (_make_firebase_phone_claims(auth_time=None), "Token Firebase thiếu thời điểm xác thực."),
        (_make_firebase_phone_claims(auth_time=True), "Token Firebase thiếu thời điểm xác thực."),
    ]
    for claims, expected_msg in invalid_cases:
        monkeypatch.setattr(
            "google.oauth2.id_token.verify_firebase_token",
            lambda token, request, audience=None, clock_skew_in_seconds=0, _ret=claims: _ret,
        )
        with pytest.raises(ValueError, match=expected_msg):
            verify_firebase_phone_token(_FAKE_FIREBASE_TOKEN)


# ---------------------------------------------------------------------------
# dispatch_otp
# ---------------------------------------------------------------------------


def test_dispatch_otp_routing(monkeypatch: pytest.MonkeyPatch) -> None:
    email_calls = []
    monkeypatch.setattr(
        "app.modules.auth.notifier.send_email_otp",
        lambda dest, code, purpose: email_calls.append((dest, code, purpose)),
    )

    dispatch_otp("email", "a@example.com", "111222", "REGISTER")
    assert email_calls == [("a@example.com", "111222", "REGISTER")]

    with pytest.raises(ValueError, match="Firebase Phone Auth"):
        dispatch_otp("sms", "84901234567", "333444", "RESET_PASSWORD")

    with pytest.raises(ValueError):
        dispatch_otp("zalo", "84901234567", "111222", "REGISTER")


# ---------------------------------------------------------------------------
# Part 2: Registration OTP Gate, Verify/Resend, Login Guard, Config & Prefs
# ---------------------------------------------------------------------------


def test_auth_config_endpoint_reflects_settings(client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SMTP_USERNAME", "sender@example.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pass")
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_WEB_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_WEB_AUTH_DOMAIN", "")
    monkeypatch.setattr(settings, "FIREBASE_WEB_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_MESSAGING_SENDER_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_BUNDLE_ID", "")
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", ["web-id.apps.googleusercontent.com"])
    monkeypatch.setattr(settings, "GOOGLE_WEB_CLIENT_ID", "web-id.apps.googleusercontent.com")
    monkeypatch.setattr(settings, "OTP_EXPIRE_SECONDS", 300)

    resp = client.get("/api/v1/auth/config")
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "email_enabled": True,
        "sms_enabled": False,
        "sms_provider": "firebase",
        "google_enabled": True,
        "google_web_client_id": "web-id.apps.googleusercontent.com",
        "otp_expire_seconds": 300,
        "firebase_web_config": None,
        "firebase_mobile_config": None,
    }

    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "smartsoil-prod")
    monkeypatch.setattr(settings, "FIREBASE_WEB_API_KEY", "web-api-key")
    monkeypatch.setattr(settings, "FIREBASE_WEB_AUTH_DOMAIN", "smartsoil-prod.firebaseapp.com")
    monkeypatch.setattr(settings, "FIREBASE_WEB_APP_ID", "1:123:web:abc")
    monkeypatch.setattr(settings, "FIREBASE_MESSAGING_SENDER_ID", "123")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_API_KEY", "android-api-key")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_APP_ID", "1:123:android:def")
    monkeypatch.setattr(settings, "FIREBASE_IOS_API_KEY", "ios-api-key")
    monkeypatch.setattr(settings, "FIREBASE_IOS_APP_ID", "1:123:ios:ghi")
    monkeypatch.setattr(settings, "FIREBASE_IOS_BUNDLE_ID", "vn.smartsoil.app")

    resp2 = client.get("/api/v1/auth/config")
    assert resp2.status_code == 200, resp2.text
    assert resp2.json() == {
        "email_enabled": True,
        "sms_enabled": True,
        "sms_provider": "firebase",
        "google_enabled": True,
        "google_web_client_id": "web-id.apps.googleusercontent.com",
        "otp_expire_seconds": 300,
        "firebase_web_config": {
            "api_key": "web-api-key",
            "auth_domain": "smartsoil-prod.firebaseapp.com",
            "project_id": "smartsoil-prod",
            "app_id": "1:123:web:abc",
            "messaging_sender_id": "123",
        },
        "firebase_mobile_config": {
            "project_id": "smartsoil-prod",
            "messaging_sender_id": "123",
            "android_api_key": "android-api-key",
            "android_app_id": "1:123:android:def",
            "ios_api_key": "ios-api-key",
            "ios_app_id": "1:123:ios:ghi",
            "ios_bundle_id": "vn.smartsoil.app",
        },
    }


def test_register_email_and_verify_otp_flow(client, db_session, captured_otps) -> None:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "  Anneiry@Example.COM ",
            "password": "StrongPassword#1",
            "full_name": "Nguyễn An",
            "verification_channel": "email",
        },
    )
    assert reg.status_code == 201, reg.text
    body = reg.json()
    assert body["requires_verification"] is True
    assert body["channel"] == "email"
    assert body["masked_destination"] == "an***@example.com"
    assert body["expires_in_seconds"] == 300
    assert body["resend_after_seconds"] == 60
    assert "access_token" not in body

    assert len(captured_otps) == 1
    sent = captured_otps[0]
    assert sent["channel"] == "email"
    assert sent["destination"] == "anneiry@example.com"
    assert sent["purpose"] == "REGISTER"
    assert len(sent["code"]) == 6 and sent["code"].isdigit()

    # Plaintext OTP must NEVER be stored in PostgreSQL
    otp_row = db_session.query(AuthOtpCode).filter(AuthOtpCode.destination == "anneiry@example.com").one()
    assert otp_row.code_hash != sent["code"]
    assert len(otp_row.code_hash) == 64

    verify = client.post(
        "/api/v1/auth/verify-otp",
        json={
            "identifier": "ANNEIRY@example.com",
            "code": sent["code"],
            "channel": "email",
        },
    )
    assert verify.status_code == 200, verify.text
    tokens = verify.json()
    assert tokens["token_type"] == "bearer"
    assert len(tokens["access_token"]) > 20
    assert tokens["user"]["email"] == "anneiry@example.com"
    assert tokens["user"]["email_verified"] is True
    assert tokens["user"]["phone_verified"] is False
    assert tokens["user"]["preferred_otp_channel"] == "email"
    assert tokens["user"]["has_password"] is True


def test_register_sms_and_verify_phone_firebase_flow(
    client, db_session, captured_otps, monkeypatch: pytest.MonkeyPatch
) -> None:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "sms.farmer@example.com",
            "password": "StrongPassword#1",
            "full_name": "Nông Dân SMS",
            "phone": "0901 234 567",
            "verification_channel": "sms",
        },
    )
    assert reg.status_code == 201, reg.text
    body = reg.json()
    assert body["requires_verification"] is True
    assert body["channel"] == "sms"
    assert body["provider"] == "firebase"
    assert body["phone_e164"] == "+84901234567"
    assert body["masked_destination"] == "8490***567"
    assert len(captured_otps) == 0

    # Login before verification -> 403 with channel & E.164 phone headers
    unverified_login = client.post(
        "/api/v1/auth/login",
        json={"email": "sms.farmer@example.com", "password": "StrongPassword#1"},
    )
    assert unverified_login.status_code == 403
    assert unverified_login.headers.get("X-Auth-Verification-Channel") == "sms"
    assert unverified_login.headers.get("X-Auth-Verification-Phone") == "+84901234567"

    # Invalid Firebase token -> 401
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        MagicMock(side_effect=ValueError("Token invalid")),
    )
    bad_tok = client.post(
        "/api/v1/auth/verify-phone-firebase",
        json={
            "identifier": "sms.farmer@example.com",
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
        },
    )
    assert bad_tok.status_code == 401

    # Phone mismatch between verified Firebase phone and registered account -> 400
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        lambda raw: {
            "sub": "fb-uid-other",
            "phone": "84909998888",
            "phone_e164": "+84909998888",
            "auth_time": int(time.time()),
        },
    )
    mismatch = client.post(
        "/api/v1/auth/verify-phone-firebase",
        json={
            "identifier": "sms.farmer@example.com",
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
        },
    )
    assert mismatch.status_code == 400
    assert mismatch.json()["detail"] == "Số điện thoại xác thực không khớp với tài khoản đã đăng ký."

    # Unknown phone without identifier -> 404
    unknown = client.post(
        "/api/v1/auth/verify-phone-firebase",
        json={"firebase_id_token": _FAKE_FIREBASE_TOKEN},
    )
    assert unknown.status_code == 404

    # Valid Firebase phone token (without identifier) -> activates phone_verified & issues JWT
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        lambda raw: {
            "sub": "fb-uid-001",
            "phone": "84901234567",
            "phone_e164": "+84901234567",
            "auth_time": int(time.time()),
        },
    )
    verify = client.post(
        "/api/v1/auth/verify-phone-firebase",
        json={"firebase_id_token": _FAKE_FIREBASE_TOKEN},
    )
    assert verify.status_code == 200, verify.text
    tokens = verify.json()
    assert tokens["token_type"] == "bearer"
    assert len(tokens["access_token"]) > 20
    user = tokens["user"]
    assert user["phone"] == "84901234567"
    assert user["phone_verified"] is True
    assert user["email_verified"] is False
    assert user["preferred_otp_channel"] == "sms"
    assert user["has_password"] is True

    # Audit log recorded with provider='firebase'
    db_session.expire_all()
    verify_log = (
        db_session.query(AdminAuditLog)
        .filter(
            AdminAuditLog.target_user_id == user["id"],
            AdminAuditLog.action == "USER_VERIFIED_OTP",
        )
        .one()
    )
    assert verify_log.metadata_json == {"channel": "sms", "provider": "firebase"}

    # Unconfigured Firebase -> 503
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        MagicMock(side_effect=RuntimeError("Firebase Phone Auth chưa được cấu hình.")),
    )
    unconf = client.post(
        "/api/v1/auth/verify-phone-firebase",
        json={"firebase_id_token": _FAKE_FIREBASE_TOKEN},
    )
    assert unconf.status_code == 503


def test_register_sms_without_phone_and_invalid_phone_returns_422(client) -> None:
    no_phone = client.post(
        "/api/v1/auth/register",
        json={
            "email": "nophone@example.com",
            "password": "StrongPassword#1",
            "full_name": "No Phone",
            "verification_channel": "sms",
        },
    )
    assert no_phone.status_code == 422

    bad_phone = client.post(
        "/api/v1/auth/register",
        json={
            "email": "badphone@example.com",
            "password": "StrongPassword#1",
            "full_name": "Bad Phone",
            "phone": "0123456789",
            "verification_channel": "email",
        },
    )
    assert bad_phone.status_code == 422


def test_register_disabled_channel_returns_503(client, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "SMTP_USERNAME", "")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "")
    resp_email = client.post(
        "/api/v1/auth/register",
        json={
            "email": "disabled.email@example.com",
            "password": "StrongPassword#1",
            "full_name": "Test",
            "verification_channel": "email",
        },
    )
    assert resp_email.status_code == 503

    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "")
    resp_sms = client.post(
        "/api/v1/auth/register",
        json={
            "email": "disabled.sms@example.com",
            "password": "StrongPassword#1",
            "full_name": "Test",
            "phone": "0901234567",
            "verification_channel": "sms",
        },
    )
    assert resp_sms.status_code == 503


def test_abandoned_unverified_reregistration_reuses_pending_user(client, db_session, captured_otps) -> None:
    first = client.post(
        "/api/v1/auth/register",
        json={
            "email": "pending@example.com",
            "password": "OldPassword#1",
            "full_name": "Old Name",
            "verification_channel": "email",
        },
    )
    assert first.status_code == 201
    first_code = captured_otps[-1]["code"]
    pending_user = db_session.query(User).filter(User.email == "pending@example.com").one()
    original_id = pending_user.id

    # Within 60s cooldown -> 429 with Retry-After, no new OTP
    too_soon = client.post(
        "/api/v1/auth/register",
        json={
            "email": "pending@example.com",
            "password": "NewPassword#2",
            "full_name": "New Name",
            "verification_channel": "email",
        },
    )
    assert too_soon.status_code == 429
    assert int(too_soon.headers["Retry-After"]) >= 1
    assert len(captured_otps) == 1

    # Advance past 60s cooldown
    otp_row = db_session.query(AuthOtpCode).filter(AuthOtpCode.user_id == original_id).one()
    otp_row.created_at = datetime.now(timezone.utc) - timedelta(seconds=65)
    db_session.commit()

    second = client.post(
        "/api/v1/auth/register",
        json={
            "email": "pending@example.com",
            "password": "NewPassword#2",
            "full_name": "Updated Name",
            "phone": "0912345678",
            "verification_channel": "email",
        },
    )
    assert second.status_code == 201, second.text
    assert len(captured_otps) == 2
    second_code = captured_otps[-1]["code"]

    db_session.expire_all()
    assert db_session.query(User).filter(User.email == "pending@example.com").count() == 1
    reused_user = db_session.query(User).filter(User.email == "pending@example.com").one()
    assert reused_user.id == original_id
    assert reused_user.full_name == "Updated Name"
    assert reused_user.phone == "84912345678"

    # Old OTP invalidated
    old_verify = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "pending@example.com", "code": first_code, "channel": "email"},
    )
    assert old_verify.status_code == 400

    # New OTP works
    new_verify = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "pending@example.com", "code": second_code, "channel": "email"},
    )
    assert new_verify.status_code == 200


def test_verified_duplicate_email_and_duplicate_phone_return_409(client, captured_otps) -> None:
    r1 = client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner1@example.com",
            "password": "Password#123",
            "full_name": "Owner 1",
            "phone": "0905551111",
        },
    )
    assert r1.status_code == 201
    v1 = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "owner1@example.com", "code": captured_otps[-1]["code"], "channel": "email"},
    )
    assert v1.status_code == 200

    # Duplicate verified email -> 409
    dup_email = client.post(
        "/api/v1/auth/register",
        json={
            "email": "OWNER1@example.com",
            "password": "Password#123",
            "full_name": "Clone",
        },
    )
    assert dup_email.status_code == 409

    # Duplicate verified phone -> 409
    dup_phone = client.post(
        "/api/v1/auth/register",
        json={
            "email": "owner2@example.com",
            "password": "Password#123",
            "full_name": "Owner 2",
            "phone": "+84 905-551-111",
        },
    )
    assert dup_phone.status_code == 409


def test_resend_cooldown_and_hourly_cap(client, db_session, captured_otps) -> None:
    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": "ratelimit@example.com",
            "password": "Password#123",
            "full_name": "Rate Limit",
        },
    )
    assert r.status_code == 201
    assert len(captured_otps) == 1

    # Immediate resend -> 429 with Retry-After
    early = client.post(
        "/api/v1/auth/resend-otp",
        json={"identifier": "ratelimit@example.com", "purpose": "REGISTER", "channel": "email"},
    )
    assert early.status_code == 429
    assert "Retry-After" in early.headers
    assert int(early.headers["Retry-After"]) >= 1
    assert len(captured_otps) == 1

    # Send 4 more times (total 5/hour), backdating each previous OTP by 65s
    for i in range(4):
        rows = db_session.query(AuthOtpCode).filter(AuthOtpCode.destination == "ratelimit@example.com").all()
        for row in rows:
            row.created_at = row.created_at - timedelta(seconds=65)
        db_session.commit()

        res = client.post(
            "/api/v1/auth/resend-otp",
            json={"identifier": "ratelimit@example.com", "purpose": "REGISTER", "channel": "email"},
        )
        assert res.status_code == 200, f"Send #{i + 2} failed: {res.text}"

    assert len(captured_otps) == 5

    # Backdate latest past 60s cooldown, but all 5 remain within 3600s -> 6th blocked 429
    rows = db_session.query(AuthOtpCode).filter(AuthOtpCode.destination == "ratelimit@example.com").all()
    for row in rows:
        row.created_at = row.created_at - timedelta(seconds=65)
    db_session.commit()

    sixth = client.post(
        "/api/v1/auth/resend-otp",
        json={"identifier": "ratelimit@example.com", "purpose": "REGISTER", "channel": "email"},
    )
    assert sixth.status_code == 429
    assert len(captured_otps) == 5


def test_five_wrong_otp_attempts_invalidates_code(client, db_session, captured_otps) -> None:
    r = client.post(
        "/api/v1/auth/register",
        json={
            "email": "brute@example.com",
            "password": "Password#123",
            "full_name": "Brute Test",
        },
    )
    assert r.status_code == 201
    real_code = captured_otps[-1]["code"]
    wrong_code = "000000" if real_code != "000000" else "999999"

    for _ in range(5):
        bad = client.post(
            "/api/v1/auth/verify-otp",
            json={"identifier": "brute@example.com", "code": wrong_code, "channel": "email"},
        )
        assert bad.status_code == 400

    # Code must now be consumed and even the real code fails
    db_session.expire_all()
    otp_row = db_session.query(AuthOtpCode).filter(AuthOtpCode.destination == "brute@example.com").one()
    assert otp_row.attempts == 5
    assert otp_row.consumed_at is not None

    late_real = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "brute@example.com", "code": real_code, "channel": "email"},
    )
    assert late_real.status_code == 400


def test_expired_and_replayed_otp_rejected(client, db_session, captured_otps) -> None:
    # 1. Expired OTP
    r1 = client.post(
        "/api/v1/auth/register",
        json={"email": "expired@example.com", "password": "Password#123", "full_name": "Exp"},
    )
    assert r1.status_code == 201
    exp_code = captured_otps[-1]["code"]
    otp_row = db_session.query(AuthOtpCode).filter(AuthOtpCode.destination == "expired@example.com").one()
    otp_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    exp_resp = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "expired@example.com", "code": exp_code, "channel": "email"},
    )
    assert exp_resp.status_code == 400

    # 2. Replay consumed OTP
    r2 = client.post(
        "/api/v1/auth/register",
        json={"email": "replay@example.com", "password": "Password#123", "full_name": "Replay"},
    )
    assert r2.status_code == 201
    rep_code = captured_otps[-1]["code"]
    first_ok = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "replay@example.com", "code": rep_code, "channel": "email"},
    )
    assert first_ok.status_code == 200

    second_replay = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "replay@example.com", "code": rep_code, "channel": "email"},
    )
    assert second_replay.status_code == 400


def test_unverified_login_403_and_google_only_login_401(client, db_session, captured_otps) -> None:
    r = client.post(
        "/api/v1/auth/register",
        json={"email": "unverified@example.com", "password": "Password#123", "full_name": "Unverified"},
    )
    assert r.status_code == 201

    blocked = client.post(
        "/api/v1/auth/login",
        json={"email": "unverified@example.com", "password": "Password#123"},
    )
    assert blocked.status_code == 403
    assert blocked.json()["detail"] == "Tài khoản chưa được xác thực. Vui lòng nhập mã OTP gửi qua Email hoặc SMS."

    # Google-only user (password_hash is None) -> uniform 401 without crashing bcrypt
    google_user = User(
        email="googleonly@example.com",
        password_hash=None,
        full_name="Google User",
        email_verified=True,
        google_sub="google-sub-999",
        is_active=True,
    )
    db_session.add(google_user)
    db_session.commit()

    google_pw = client.post(
        "/api/v1/auth/login",
        json={"email": "googleonly@example.com", "password": "AnyPassword#123"},
    )
    assert google_pw.status_code == 401
    assert google_pw.json()["detail"] == "Email hoặc mật khẩu không chính xác."


def test_update_preferences_requires_auth_and_updates_channel(client, captured_otps) -> None:
    unauth = client.patch("/api/v1/auth/preferences", json={"preferred_otp_channel": "sms"})
    assert unauth.status_code == 401

    r = client.post(
        "/api/v1/auth/register",
        json={"email": "prefs@example.com", "password": "Password#123", "full_name": "Prefs User"},
    )
    assert r.status_code == 201
    tokens = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": "prefs@example.com", "code": captured_otps[-1]["code"], "channel": "email"},
    ).json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    upd = client.patch("/api/v1/auth/preferences", json={"preferred_otp_channel": "sms"}, headers=headers)
    assert upd.status_code == 200, upd.text
    profile = upd.json()
    assert profile["preferred_otp_channel"] == "sms"
    assert profile["email_verified"] is True
    assert profile["phone_verified"] is False
    assert profile["has_password"] is True

    me = client.get("/api/v1/auth/me", headers=headers)
    assert me.status_code == 200
    assert me.json()["preferred_otp_channel"] == "sms"


def test_notifier_failure_returns_502_and_marks_otp_consumed(client, db_session, monkeypatch) -> None:
    def _boom(channel: str, destination: str, code: str, purpose: str) -> None:
        raise RuntimeError("SMTP failed with SUPER_SECRET_TOKEN")

    monkeypatch.setattr("app.modules.auth.notifier.dispatch_otp", _boom)

    resp = client.post(
        "/api/v1/auth/register",
        json={"email": "boom@example.com", "password": "Password#123", "full_name": "Boom"},
    )
    assert resp.status_code == 502
    assert "SUPER_SECRET_TOKEN" not in resp.text

    otp_row = db_session.query(AuthOtpCode).filter(AuthOtpCode.destination == "boom@example.com").one()
    assert otp_row.consumed_at is not None


# ---------------------------------------------------------------------------
# Part 3: Forgot Password & Reset Password (5-Minute OTP)
# ---------------------------------------------------------------------------

_UNIFORM_FORGOT_MSG = (
    "Nếu thông tin khớp với tài khoản đang hoạt động, mã OTP 6 số có hiệu lực 5 phút đã được gửi."
)
_RESET_SUCCESS_MSG = "Đặt lại mật khẩu thành công. Vui lòng đăng nhập lại."


def _register_verified_user(
    client,
    captured_otps,
    email: str,
    password: str = "OldPassword#123",
    phone: str | None = None,
) -> dict:
    payload = {
        "email": email,
        "password": password,
        "full_name": "Reset Tester",
        "verification_channel": "email",
    }
    if phone is not None:
        payload["phone"] = phone
    reg = client.post("/api/v1/auth/register", json=payload)
    assert reg.status_code == 201, reg.text
    code = captured_otps[-1]["code"]
    verify = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": email, "code": code, "channel": "email"},
    )
    assert verify.status_code == 200, verify.text
    return verify.json()


def test_forgot_and_reset_password_via_email_revokes_existing_tokens(
    client, db_session, captured_otps
) -> None:
    tokens = _register_verified_user(client, captured_otps, "reset.email@example.com")
    old_access = tokens["access_token"]
    old_refresh = tokens["refresh_token"]
    user_id = tokens["user"]["id"]

    user_before = db_session.query(User).filter(User.id == user_id).one()
    old_version = int(user_before.token_version)
    captured_otps.clear()

    # Default channel is email; leading/trailing spaces & uppercase accepted
    forgot = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": "  RESET.Email@Example.COM "},
    )
    assert forgot.status_code == 200, forgot.text
    assert forgot.json() == {
        "message": _UNIFORM_FORGOT_MSG,
        "expires_in_seconds": 300,
        "resend_after_seconds": 60,
    }

    assert len(captured_otps) == 1
    sent = captured_otps[0]
    assert sent["channel"] == "email"
    assert sent["destination"] == "reset.email@example.com"
    assert sent["purpose"] == "RESET_PASSWORD"

    # Plaintext OTP never stored
    otp_row = (
        db_session.query(AuthOtpCode)
        .filter(
            AuthOtpCode.user_id == user_id,
            AuthOtpCode.purpose == "RESET_PASSWORD",
        )
        .one()
    )
    assert otp_row.code_hash != sent["code"]
    assert len(otp_row.code_hash) == 64

    reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "reset.email@example.com",
            "channel": "email",
            "code": f" {sent['code']} ",
            "new_password": "NewPassword#456",
        },
    )
    assert reset.status_code == 200, reset.text
    assert reset.json() == {"message": _RESET_SUCCESS_MSG}

    db_session.expire_all()
    user_after = db_session.query(User).filter(User.id == user_id).one()
    assert int(user_after.token_version) == old_version + 1
    assert user_after.email_verified is True

    # Old access & refresh tokens immediately rejected with 401
    me_old = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"})
    assert me_old.status_code == 401

    refresh_old = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
    assert refresh_old.status_code == 401

    # Old password fails; new password logs in cleanly
    login_old = client.post(
        "/api/v1/auth/login",
        json={"email": "reset.email@example.com", "password": "OldPassword#123"},
    )
    assert login_old.status_code == 401

    login_new = client.post(
        "/api/v1/auth/login",
        json={"email": "reset.email@example.com", "password": "NewPassword#456"},
    )
    assert login_new.status_code == 200, login_new.text


def test_reset_password_firebase_phone_updates_pw_revokes_tokens_and_guards_status(
    client, db_session, captured_otps, monkeypatch: pytest.MonkeyPatch
) -> None:
    tokens = _register_verified_user(
        client,
        captured_otps,
        "reset.sms@example.com",
        phone="0909 111 222",
    )
    assert tokens["user"]["phone_verified"] is False
    user_id = tokens["user"]["id"]
    old_access = tokens["access_token"]
    old_refresh = tokens["refresh_token"]
    old_version = int(db_session.query(User).filter(User.id == user_id).one().token_version)
    captured_otps.clear()

    # Unknown phone -> 404
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        lambda raw: {
            "sub": "fb-uid-ghost",
            "phone": "84908887777",
            "phone_e164": "+84908887777",
            "auth_time": int(time.time()),
        },
    )
    unknown_resp = client.post(
        "/api/v1/auth/reset-password-firebase",
        json={
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
            "new_password": "SmsNewPassword#7",
        },
    )
    assert unknown_resp.status_code == 404

    # Invalid token -> 401
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        MagicMock(side_effect=ValueError("Expired token")),
    )
    invalid_resp = client.post(
        "/api/v1/auth/reset-password-firebase",
        json={
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
            "new_password": "SmsNewPassword#7",
        },
    )
    assert invalid_resp.status_code == 401

    # Valid Firebase token -> updates password, marks phone_verified, bumps token_version, logs audit
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        lambda raw: {
            "sub": "fb-uid-reset",
            "phone": "84909111222",
            "phone_e164": "+84909111222",
            "auth_time": int(time.time()),
        },
    )
    reset = client.post(
        "/api/v1/auth/reset-password-firebase",
        json={
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
            "new_password": "SmsNewPassword#7",
        },
    )
    assert reset.status_code == 200, reset.text
    assert reset.json() == {
        "message": "Đặt lại mật khẩu thành công. Vui lòng đăng nhập bằng mật khẩu mới."
    }

    db_session.expire_all()
    user_after = db_session.query(User).filter(User.id == user_id).one()
    assert user_after.phone_verified is True
    assert int(user_after.token_version) == old_version + 1

    # Audit log recorded
    reset_log = (
        db_session.query(AdminAuditLog)
        .filter(
            AdminAuditLog.target_user_id == user_id,
            AdminAuditLog.action == "USER_PASSWORD_RESET",
        )
        .one()
    )
    assert reset_log.metadata_json == {"channel": "sms", "provider": "firebase"}

    # Old JWTs revoked immediately -> 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"}).status_code == 401
    assert client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh}).status_code == 401

    # Old password rejected, new password works
    assert (
        client.post(
            "/api/v1/auth/login",
            json={"email": "reset.sms@example.com", "password": "OldPassword#123"},
        ).status_code
        == 401
    )
    login_new = client.post(
        "/api/v1/auth/login",
        json={"email": "reset.sms@example.com", "password": "SmsNewPassword#7"},
    )
    assert login_new.status_code == 200, login_new.text

    # Locked/banned user -> 403
    user_after.account_status = "BANNED"
    user_after.is_active = False
    user_after.lock_reason = "Vi phạm quy định"
    db_session.commit()
    banned_resp = client.post(
        "/api/v1/auth/reset-password-firebase",
        json={
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
            "new_password": "AnotherPassword#9",
        },
    )
    assert banned_resp.status_code == 403

    # Unconfigured Firebase -> 503
    monkeypatch.setattr(
        firebase_auth,
        "verify_firebase_phone_token",
        MagicMock(side_effect=RuntimeError("Firebase Phone Auth chưa được cấu hình.")),
    )
    unconf_resp = client.post(
        "/api/v1/auth/reset-password-firebase",
        json={
            "firebase_id_token": _FAKE_FIREBASE_TOKEN,
            "new_password": "AnotherPassword#9",
        },
    )
    assert unconf_resp.status_code == 503


def test_legacy_otp_endpoints_reject_sms_channel_with_400(client, captured_otps) -> None:
    expected_msg = (
        "Xác thực SMS sử dụng Firebase Phone Auth. "
        "Vui lòng dùng endpoint /verify-phone-firebase hoặc /reset-password-firebase."
    )
    checks = [
        (
            "/api/v1/auth/verify-otp",
            {"identifier": "0901234567", "code": "123456", "channel": "sms"},
        ),
        (
            "/api/v1/auth/resend-otp",
            {"identifier": "0901234567", "purpose": "REGISTER", "channel": "sms"},
        ),
        (
            "/api/v1/auth/forgot-password",
            {"identifier": "0901234567", "channel": "sms"},
        ),
        (
            "/api/v1/auth/reset-password",
            {
                "identifier": "0901234567",
                "channel": "sms",
                "code": "123456",
                "new_password": "NewPassword#1",
            },
        ),
    ]
    for path, payload in checks:
        resp = client.post(path, json=payload)
        assert resp.status_code == 400, f"Expected 400 for {path}, got {resp.status_code}: {resp.text}"
        assert resp.json()["detail"] == expected_msg
    assert len(captured_otps) == 0


def test_forgot_password_anti_enumeration_uniform_200_without_dispatch(
    client, db_session, captured_otps
) -> None:
    # Active user without phone
    _register_verified_user(client, captured_otps, "nophone.reset@example.com", phone=None)

    # Inactive user
    inactive = User(
        email="inactive.reset@example.com",
        password_hash=hash_password("Password#123"),
        full_name="Inactive User",
        phone="84908887766",
        email_verified=True,
        is_active=False,
    )
    db_session.add(inactive)
    db_session.commit()
    captured_otps.clear()

    expected_body = {
        "message": _UNIFORM_FORGOT_MSG,
        "expires_in_seconds": 300,
        "resend_after_seconds": 60,
    }

    cases = [
        {"identifier": "does.not.exist@example.com", "channel": "email"},
        {"identifier": "not-a-valid-phone", "channel": "email"},
        {"identifier": "inactive.reset@example.com", "channel": "email"},
    ]
    for payload in cases:
        resp = client.post("/api/v1/auth/forgot-password", json=payload)
        assert resp.status_code == 200, f"Failed for {payload}: {resp.text}"
        assert resp.json() == expected_body, f"Mismatch for {payload}: {resp.json()}"

    assert len(captured_otps) == 0


def test_forgot_password_disabled_channel_returns_503(
    client, captured_otps, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "SMTP_USERNAME", "")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "")
    resp_email = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": "anyone@example.com", "channel": "email"},
    )
    assert resp_email.status_code == 503
    assert len(captured_otps) == 0


def test_register_otp_cannot_be_used_to_reset_password(client, captured_otps) -> None:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "wrongpurpose@example.com",
            "password": "Password#123",
            "full_name": "Wrong Purpose",
        },
    )
    assert reg.status_code == 201
    reg_code = captured_otps[-1]["code"]

    reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "wrongpurpose@example.com",
            "channel": "email",
            "code": reg_code,
            "new_password": "HackedPassword#1",
        },
    )
    assert reset.status_code == 400


def test_reset_password_rejects_wrong_expired_replayed_unknown_inactive_and_long_pw(
    client, db_session, captured_otps
) -> None:
    # Unknown & inactive users
    inactive = User(
        email="inactive.confirm@example.com",
        password_hash=hash_password("Password#123"),
        full_name="Inactive Confirm",
        email_verified=True,
        is_active=False,
    )
    db_session.add(inactive)
    db_session.commit()

    unknown_resp = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "nobody@example.com",
            "channel": "email",
            "code": "123456",
            "new_password": "NewPassword#1",
        },
    )
    assert unknown_resp.status_code == 400

    inactive_resp = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "inactive.confirm@example.com",
            "channel": "email",
            "code": "123456",
            "new_password": "NewPassword#1",
        },
    )
    assert inactive_resp.status_code == 400

    # Password > 72 UTF-8 bytes -> 422
    long_pw = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "nobody@example.com",
            "channel": "email",
            "code": "123456",
            "new_password": "ă" * 40,
        },
    )
    assert long_pw.status_code == 422

    # Wrong & expired OTP
    _register_verified_user(client, captured_otps, "reset.exp@example.com")
    captured_otps.clear()
    assert (
        client.post(
            "/api/v1/auth/forgot-password",
            json={"identifier": "reset.exp@example.com", "channel": "email"},
        ).status_code
        == 200
    )
    exp_code = captured_otps[-1]["code"]
    wrong_code = "000000" if exp_code != "000000" else "999999"

    wrong_resp = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "reset.exp@example.com",
            "channel": "email",
            "code": wrong_code,
            "new_password": "NewPassword#1",
        },
    )
    assert wrong_resp.status_code == 400

    otp_row = (
        db_session.query(AuthOtpCode)
        .filter(
            AuthOtpCode.destination == "reset.exp@example.com",
            AuthOtpCode.purpose == "RESET_PASSWORD",
        )
        .one()
    )
    otp_row.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db_session.commit()

    exp_resp = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "reset.exp@example.com",
            "channel": "email",
            "code": exp_code,
            "new_password": "NewPassword#1",
        },
    )
    assert exp_resp.status_code == 400

    # Replayed OTP rejected
    _register_verified_user(client, captured_otps, "reset.replay@example.com")
    captured_otps.clear()
    assert (
        client.post(
            "/api/v1/auth/forgot-password",
            json={"identifier": "reset.replay@example.com", "channel": "email"},
        ).status_code
        == 200
    )
    replay_code = captured_otps[-1]["code"]
    first_reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "reset.replay@example.com",
            "channel": "email",
            "code": replay_code,
            "new_password": "FirstNewPassword#1",
        },
    )
    assert first_reset.status_code == 200

    second_reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "reset.replay@example.com",
            "channel": "email",
            "code": replay_code,
            "new_password": "SecondNewPassword#2",
        },
    )
    assert second_reset.status_code == 400


def test_google_only_user_can_set_password_via_forgot_password(
    client, db_session, captured_otps
) -> None:
    google_user = User(
        email="google.setpw@example.com",
        password_hash=None,
        full_name="Google SetPw",
        google_sub="google-sub-setpw",
        email_verified=True,
        is_active=True,
    )
    db_session.add(google_user)
    db_session.commit()

    before_login = client.post(
        "/api/v1/auth/login",
        json={"email": "google.setpw@example.com", "password": "BrandNewPassword#9"},
    )
    assert before_login.status_code == 401

    forgot = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": "google.setpw@example.com", "channel": "email"},
    )
    assert forgot.status_code == 200
    assert len(captured_otps) == 1
    code = captured_otps[-1]["code"]

    reset = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": "google.setpw@example.com",
            "channel": "email",
            "code": code,
            "new_password": "BrandNewPassword#9",
        },
    )
    assert reset.status_code == 200, reset.text

    after_login = client.post(
        "/api/v1/auth/login",
        json={"email": "google.setpw@example.com", "password": "BrandNewPassword#9"},
    )
    assert after_login.status_code == 200, after_login.text
    assert after_login.json()["user"]["has_password"] is True


def test_forgot_password_respects_resend_cooldown(client, db_session, captured_otps) -> None:
    _register_verified_user(client, captured_otps, "reset.cooldown@example.com")
    captured_otps.clear()

    first = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": "reset.cooldown@example.com", "channel": "email"},
    )
    assert first.status_code == 200
    assert len(captured_otps) == 1

    # Immediate retry within 60s -> 429 with Retry-After (matches resend_otp convention)
    too_soon = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": "reset.cooldown@example.com", "channel": "email"},
    )
    assert too_soon.status_code == 429
    assert int(too_soon.headers["Retry-After"]) >= 1
    assert len(captured_otps) == 1

    # Backdate past cooldown -> succeeds
    otp_row = (
        db_session.query(AuthOtpCode)
        .filter(
            AuthOtpCode.destination == "reset.cooldown@example.com",
            AuthOtpCode.purpose == "RESET_PASSWORD",
        )
        .one()
    )
    otp_row.created_at = datetime.now(timezone.utc) - timedelta(seconds=65)
    db_session.commit()

    second = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": "reset.cooldown@example.com", "channel": "email"},
    )
    assert second.status_code == 200
    assert len(captured_otps) == 2


# ---------------------------------------------------------------------------
# Part 4: Google Sign-In (verify_google_id_token & POST /api/v1/auth/google)
# ---------------------------------------------------------------------------

_TEST_GOOGLE_CLIENT_ID = "web-client-123.apps.googleusercontent.com"
_FAKE_GOOGLE_TOKEN = "fake-google-id-token-payload-1234567890"


def _make_google_claims(**overrides) -> dict:
    claims = {
        "iss": "https://accounts.google.com",
        "aud": _TEST_GOOGLE_CLIENT_ID,
        "sub": "google-sub-10001",
        "email": "google.farmer@example.com",
        "email_verified": True,
        "name": "Nông Dân Google",
    }
    claims.update(overrides)
    return claims


def test_verify_google_id_token_valid_and_unverified_passthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID, "android-id"])

    calls: list[tuple] = []

    for issuer in ("accounts.google.com", "https://accounts.google.com"):
        expected = _make_google_claims(iss=issuer, aud="android-id", email_verified=False)

        def _fake_verify(token, request, audience=None, _ret=expected):
            calls.append((token, request, audience))
            return _ret

        monkeypatch.setattr("google.oauth2.id_token.verify_oauth2_token", _fake_verify)
        result = verify_google_id_token(_FAKE_GOOGLE_TOKEN)
        assert result == expected

    assert len(calls) == 2
    for token, request, audience in calls:
        assert token == _FAKE_GOOGLE_TOKEN
        assert request is not None
        assert audience is None


def test_verify_google_id_token_rejects_unconfigured_and_invalid_claims(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [])
    with pytest.raises(RuntimeError, match="Google Sign-In chưa được cấu hình."):
        verify_google_id_token(_FAKE_GOOGLE_TOKEN)

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])

    invalid_cases = [
        (_make_google_claims(iss="https://evil.example.com"), "Issuer không hợp lệ."),
        (_make_google_claims(aud="other-client.apps.googleusercontent.com"), "Client ID không được phép."),
        (_make_google_claims(sub="   "), "Token Google thiếu thông tin định danh."),
        (_make_google_claims(sub=None), "Token Google thiếu thông tin định danh."),
        (_make_google_claims(email=""), "Token Google thiếu thông tin định danh."),
        (_make_google_claims(email=123), "Token Google thiếu thông tin định danh."),
    ]
    for claims, expected_msg in invalid_cases:
        monkeypatch.setattr(
            "google.oauth2.id_token.verify_oauth2_token",
            lambda token, request, audience=None, _ret=claims: _ret,
        )
        with pytest.raises(ValueError, match=expected_msg):
            verify_google_id_token(_FAKE_GOOGLE_TOKEN)


def test_google_login_creates_new_user_and_blocks_password_login(
    client, db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(
            sub="sub-new-001",
            email="  New.Google@Example.COM ",
            name="",
        ),
    )

    resp = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["token_type"] == "bearer"
    assert len(body["access_token"]) > 20
    assert len(body["refresh_token"]) > 20

    profile = body["user"]
    assert profile["email"] == "new.google@example.com"
    assert profile["full_name"] == "new.google"
    assert profile["role"] == "USER"
    assert profile["is_active"] is True
    assert profile["email_verified"] is True
    assert profile["phone_verified"] is False
    assert profile["has_password"] is False
    assert profile["preferred_otp_channel"] == "email"

    db_user = db_session.query(User).filter(User.email == "new.google@example.com").one()
    assert db_user.password_hash is None
    assert db_user.google_sub == "sub-new-001"
    assert db_user.email_verified is True

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200
    assert me.json()["has_password"] is False

    # Attempting password login on Google-only user -> uniform 401 without crashing bcrypt
    pw_login = client.post(
        "/api/v1/auth/login",
        json={"email": "new.google@example.com", "password": "SomePassword#123"},
    )
    assert pw_login.status_code == 401
    assert pw_login.json()["detail"] == "Email hoặc mật khẩu không chính xác."


def test_google_login_auto_links_existing_email_user_preserving_device(
    client, db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    existing = User(
        email="farmer.link@example.com",
        password_hash=hash_password("ExistingPass#1"),
        full_name="Farmer Link",
        role="USER",
        is_active=True,
        email_verified=False,
        phone_verified=False,
        google_sub=None,
    )
    db_session.add(existing)
    db_session.commit()
    db_session.refresh(existing)
    original_id = existing.id

    seed_devices_for_user(db_session, existing, "ESP32_LINK_01")

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(
            sub="sub-linked-777",
            email="FARMER.LINK@Example.com",
            name="Google Name Ignored On Link",
        ),
    )

    resp = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert resp.status_code == 200, resp.text
    profile = resp.json()["user"]
    assert profile["id"] == original_id
    assert profile["email_verified"] is True
    assert profile["has_password"] is True

    db_session.expire_all()
    assert db_session.query(User).filter(User.email == "farmer.link@example.com").count() == 1
    linked = db_session.query(User).filter(User.id == original_id).one()
    assert linked.google_sub == "sub-linked-777"
    assert linked.email_verified is True
    assert linked.password_hash is not None

    device = db_session.query(Device).filter(Device.device_id == "ESP32_LINK_01").one()
    assert device.owner_user_id == original_id


def test_google_login_repeat_via_google_sub_and_conflict_on_other_sub(
    client, db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(sub="sub-repeat-55", email="repeat@example.com"),
    )

    first = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert first.status_code == 200, first.text
    first_id = first.json()["user"]["id"]

    # Repeat login with same google_sub matches existing user (even if Google email changed)
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(sub="sub-repeat-55", email="renamed@example.com"),
    )
    second = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert second.status_code == 200, second.text
    assert second.json()["user"]["id"] == first_id
    assert db_session.query(User).count() == 1

    # Different google_sub claiming the same already-linked email -> 409
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(sub="sub-different-99", email="repeat@example.com"),
    )
    conflict = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert conflict.status_code == 409
    assert conflict.json()["detail"] == "Email này đã được liên kết với một tài khoản Google khác."


@pytest.mark.parametrize("verified_val", [False, "true", None, 0])
def test_google_login_rejects_unverified_google_email_400(
    client, monkeypatch: pytest.MonkeyPatch, verified_val
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(email_verified=verified_val),
    )

    resp = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert resp.status_code == 400
    assert resp.json()["detail"] == "Email Google chưa được xác thực."


def test_google_login_rejects_wrong_aud_iss_and_invalid_token_401(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])

    # Wrong/unlisted aud -> 401
    monkeypatch.setattr(
        "google.oauth2.id_token.verify_oauth2_token",
        lambda token, request, audience=None: _make_google_claims(aud="unlisted-client-id"),
    )
    bad_aud = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert bad_aud.status_code == 401
    assert bad_aud.json()["detail"] == "Token Google không hợp lệ hoặc đã hết hạn."

    # Wrong iss -> 401
    monkeypatch.setattr(
        "google.oauth2.id_token.verify_oauth2_token",
        lambda token, request, audience=None: _make_google_claims(iss="https://not-google.example.com"),
    )
    bad_iss = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert bad_iss.status_code == 401
    assert bad_iss.json()["detail"] == "Token Google không hợp lệ hoặc đã hết hạn."

    # Expired/invalid token raising ValueError -> 401
    def _raise_expired(token, request, audience=None):
        raise ValueError("Token expired")

    monkeypatch.setattr("google.oauth2.id_token.verify_oauth2_token", _raise_expired)
    expired = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert expired.status_code == 401
    assert expired.json()["detail"] == "Token Google không hợp lệ hoặc đã hết hạn."


def test_google_login_rejects_locked_user_403(
    client, db_session, monkeypatch: pytest.MonkeyPatch
) -> None:
    locked = User(
        email="locked.google@example.com",
        password_hash=None,
        full_name="Locked User",
        google_sub="sub-locked-403",
        email_verified=True,
        is_active=False,
    )
    db_session.add(locked)
    db_session.commit()

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda raw: _make_google_claims(sub="sub-locked-403", email="locked.google@example.com"),
    )

    resp = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert resp.status_code == 403
    assert resp.json()["detail"] == "Tài khoản đã bị khóa hoặc vô hiệu hóa."


def test_google_login_unconfigured_503_and_empty_token_422(
    client, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [])
    unconfigured = client.post("/api/v1/auth/google", json={"id_token": _FAKE_GOOGLE_TOKEN})
    assert unconfigured.status_code == 503
    assert unconfigured.json()["detail"] == "Đăng nhập bằng Google chưa được cấu hình."

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", [_TEST_GOOGLE_CLIENT_ID])
    empty_resp = client.post("/api/v1/auth/google", json={"id_token": ""})
    assert empty_resp.status_code == 422

    short_resp = client.post("/api/v1/auth/google", json={"id_token": "short"})
    assert short_resp.status_code == 422


def test_unverified_sms_login_returns_channel_and_phone_headers_and_allows_email_fallback(
    client, captured_otps
) -> None:
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "cross.channel@example.com",
            "password": "StrongPassword#1",
            "full_name": "Nông Dân Cross",
            "phone": "0909 111 222",
            "verification_channel": "sms",
        },
    )
    assert reg.status_code == 201, reg.text
    assert reg.json()["provider"] == "firebase"
    assert reg.json()["phone_e164"] == "+84909111222"
    assert len(captured_otps) == 0

    login = client.post(
        "/api/v1/auth/login",
        json={"email": "cross.channel@example.com", "password": "StrongPassword#1"},
    )
    assert login.status_code == 403
    assert login.headers.get("X-Auth-Verification-Channel") == "sms"
    assert login.headers.get("X-Auth-Verification-Phone") == "+84909111222"

    # Switching SMS -> email fallback sends email OTP once, then enforces 60s cooldown
    resend_first = client.post(
        "/api/v1/auth/resend-otp",
        json={
            "identifier": "cross.channel@example.com",
            "purpose": "REGISTER",
            "channel": "email",
        },
    )
    assert resend_first.status_code == 200, resend_first.text
    assert len(captured_otps) == 1

    resend_second = client.post(
        "/api/v1/auth/resend-otp",
        json={
            "identifier": "cross.channel@example.com",
            "purpose": "REGISTER",
            "channel": "email",
        },
    )
    assert resend_second.status_code == 429, resend_second.text
    assert int(resend_second.headers.get("Retry-After", "0")) >= 1
    assert len(captured_otps) == 1
