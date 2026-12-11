import hashlib
import hmac
import secrets
from typing import Optional

from fastapi import Header, HTTPException, status

from app.core.config import settings


def generate_device_api_key() -> str:
    """Sinh API key ngẫu nhiên an toàn cho node ESP32."""
    return f"soil_{secrets.token_urlsafe(24)}"


def hash_api_key(plain_key: str) -> str:
    """Băm SHA-256 để lưu vào cột api_key_hash (không lưu plaintext trong DB)."""
    return hashlib.sha256(plain_key.encode("utf-8")).hexdigest()


def verify_device_api_key(stored_hash: Optional[str], provided_key: Optional[str]) -> bool:
    """So khớp hằng số thời gian (constant-time) cho header X-Device-Key."""
    if not stored_hash or not provided_key:
        return False
    provided_hash = hash_api_key(provided_key)
    return hmac.compare_digest(stored_hash, provided_hash)


def verify_admin_api_key(expected_key: str, provided_key: Optional[str]) -> bool:
    """So khớp hằng số thời gian (constant-time) cho khóa quản trị ADMIN_API_KEY."""
    if not expected_key or not provided_key:
        return False
    return hmac.compare_digest(expected_key, provided_key)


def require_admin_auth(
    x_admin_key: Optional[str] = Header(None, alias="X-Admin-Key"),
    authorization: Optional[str] = Header(None),
) -> None:
    """FastAPI dependency bảo vệ endpoint quản trị/ghi bằng X-Admin-Key hoặc Bearer token."""
    expected = (settings.ADMIN_API_KEY or "").strip()
    if not expected:
        return None

    provided: Optional[str] = None
    if x_admin_key is not None and x_admin_key.strip():
        provided = x_admin_key.strip()
    elif authorization:
        auth_val = authorization.strip()
        if auth_val.lower().startswith("bearer "):
            token = auth_val[7:].strip()
            if token:
                provided = token

    if not provided:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Thiếu xác thực quản trị (X-Admin-Key hoặc Bearer token)",
        )
    if not verify_admin_api_key(expected, provided):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Khóa quản trị không hợp lệ",
        )
    return None
