"""Xác thực Google OAuth 2.0 ID Token phía máy chủ bằng google-auth."""

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token

from app.core.config import settings

_VALID_GOOGLE_ISSUERS = ("accounts.google.com", "https://accounts.google.com")


def verify_google_id_token(raw_token: str) -> dict:
    """Xác minh chữ ký và các claim iss, aud, sub, email của Google ID Token."""
    if not settings.GOOGLE_CLIENT_IDS:
        raise RuntimeError("Google Sign-In chưa được cấu hình.")

    id_info = id_token.verify_oauth2_token(raw_token, GoogleAuthRequest(), audience=None)
    if not isinstance(id_info, dict):
        raise ValueError("Token Google không hợp lệ.")

    if id_info.get("iss") not in _VALID_GOOGLE_ISSUERS:
        raise ValueError("Issuer không hợp lệ.")

    if id_info.get("aud") not in settings.GOOGLE_CLIENT_IDS:
        raise ValueError("Client ID không được phép.")

    sub = id_info.get("sub")
    email = id_info.get("email")
    if not isinstance(sub, str) or not sub.strip() or not isinstance(email, str) or not email.strip():
        raise ValueError("Token Google thiếu thông tin định danh.")

    return id_info
