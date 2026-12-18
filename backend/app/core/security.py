from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import re
import secrets
from typing import Any, Dict, Literal, Optional
from urllib.parse import quote

import bcrypt
from fastapi import HTTPException, status
import jwt

from app.core.config import settings

CLAIM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
VN_PHONE_RE = re.compile(r"^(?:0|\+?84)([35789]\d{8})$")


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


def hash_password(plain_password: str) -> str:
    """Băm mật khẩu người dùng bằng bcrypt."""
    return bcrypt.hashpw(plain_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, password_hash: str) -> bool:
    """Kiểm tra mật khẩu người dùng với bcrypt (an toàn trước hash lỗi hoặc chuỗi quá 72 byte)."""
    if not password_hash:
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_access_token(
    user_id: int,
    role: str,
    token_version: int,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Tạo JWT Access Token ngắn hạn kèm role và token_version."""
    now = datetime.now(timezone.utc)
    delta = (
        expires_delta
        if expires_delta is not None
        else timedelta(minutes=settings.ACCESS_TOKEN_EXPIRE_MINUTES)
    )
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "role": role,
        "ver": int(token_version),
        "type": "access",
        "iat": now,
        "exp": now + delta,
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def create_refresh_token(
    user_id: int,
    token_version: int,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Tạo JWT Refresh Token dài hạn kèm token_version."""
    now = datetime.now(timezone.utc)
    delta = (
        expires_delta
        if expires_delta is not None
        else timedelta(days=settings.REFRESH_TOKEN_EXPIRE_DAYS)
    )
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "ver": int(token_version),
        "type": "refresh",
        "iat": now,
        "exp": now + delta,
        "jti": secrets.token_hex(8),
    }
    return jwt.encode(payload, settings.JWT_SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def decode_jwt_token(
    token: str,
    expected_type: Literal["access", "refresh"] = "access",
) -> Dict[str, Any]:
    """Giải mã và xác thực chữ ký, hạn dùng và loại JWT token."""
    if not token or not token.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Thiếu token xác thực.",
        )
    try:
        payload = jwt.decode(
            token.strip(),
            settings.JWT_SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM],
        )
    except jwt.ExpiredSignatureError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập đã hết hạn.",
        )
    except jwt.PyJWTError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token xác thực không hợp lệ.",
        )

    if not isinstance(payload, dict):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Cấu trúc token không hợp lệ.",
        )

    if payload.get("type") != expected_type:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Loại token không hợp lệ cho thao tác này.",
        )

    raw_sub = payload.get("sub")
    raw_ver = payload.get("ver")
    if raw_sub is None or raw_ver is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token thiếu thông tin định danh phiên.",
        )
    try:
        int(raw_sub)
        int(raw_ver)
    except (TypeError, ValueError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Định danh phiên trong token không hợp lệ.",
        )

    return payload


def generate_claim_code() -> str:
    """Sinh mã ghép nối thiết bị định dạng NT-XXXXXX (bỏ ký tự dễ nhầm 0/O/1/I)."""
    suffix = "".join(secrets.choice(CLAIM_CODE_ALPHABET) for _ in range(6))
    return f"NT-{suffix}"


def normalize_claim_code(raw: str) -> str:
    """Chuẩn hóa mã claim_code người dùng nhập tay hoặc quét QR về dạng NT-XXXXXX."""
    compact = re.sub(r"\s+", "", (raw or "")).upper()
    if not compact:
        return ""
    if len(compact) == 6 and compact.isalnum():
        return f"NT-{compact}"
    if len(compact) == 8 and compact.startswith("NT") and compact[2:].isalnum():
        return f"NT-{compact[2:]}"
    return compact


def build_claim_qr_uri(device_id: str, claim_code: str) -> str:
    """Tạo chuỗi URI QR tiêu chuẩn dán trên hộp thiết bị Smart Soil."""
    encoded_id = quote(device_id, safe="")
    encoded_code = quote(claim_code, safe="")
    return f"smartsoil://claim?device_id={encoded_id}&claim_code={encoded_code}"


def normalize_vn_phone(raw: str) -> str:
    """Chuẩn hóa số di động Việt Nam về dạng 11 chữ số 84xxxxxxxxx."""
    compact = re.sub(r"[\s\-\.\(\)]+", "", (raw or "").strip())
    match = VN_PHONE_RE.match(compact)
    if not match:
        raise ValueError("Số điện thoại Việt Nam không hợp lệ.")
    return f"84{match.group(1)}"


def mask_email(email: str) -> str:
    """Che một phần địa chỉ email để hiển thị an toàn (ví dụ: an***@gmail.com)."""
    cleaned = (email or "").strip()
    if "@" not in cleaned:
        return "***"
    local, domain = cleaned.split("@", 1)
    if not local or not domain:
        return "***"
    if len(local) <= 2:
        masked_local = f"{local[0]}***"
    else:
        masked_local = f"{local[:2]}***"
    return f"{masked_local}@{domain}"


def mask_phone(phone: str) -> str:
    """Che một phần số điện thoại để hiển thị an toàn (ví dụ: 8490***567)."""
    cleaned = (phone or "").strip()
    if len(cleaned) <= 4:
        return "***"
    if len(cleaned) <= 7:
        return f"{cleaned[:2]}***{cleaned[-2:]}"
    return f"{cleaned[:4]}***{cleaned[-3:]}"


def generate_otp_code() -> str:
    """Sinh mã OTP số 6 chữ số có đệm số 0 ở đầu bằng CSPRNG."""
    return f"{secrets.randbelow(1_000_000):06d}"


def hash_otp_code(purpose: str, destination: str, code: str) -> str:
    """Băm HMAC-SHA256 mã OTP gắn chặt với mục đích và đích nhận."""
    message = f"{purpose}:{destination}:{code}".encode("utf-8")
    return hmac.new(
        settings.JWT_SECRET_KEY.encode("utf-8"),
        message,
        hashlib.sha256,
    ).hexdigest()


def verify_otp_code(purpose: str, destination: str, code: str, expected_hash: str) -> bool:
    """So khớp mã OTP theo hằng số thời gian (constant-time)."""
    if not code or not expected_hash:
        return False
    computed = hash_otp_code(purpose, destination, code)
    return hmac.compare_digest(computed, expected_hash)
