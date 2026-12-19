"""Xác thực Firebase Phone Authentication ID Token phía máy chủ bằng google-auth."""

import time
from typing import Optional

from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2 import id_token

from app.core.config import settings
from app.core.security import normalize_vn_phone

_CLOCK_SKEW_SECONDS = 30


def verify_firebase_phone_token(
    raw_token: str,
    *,
    max_auth_age_seconds: Optional[int] = None,
) -> dict:
    """Xác minh chữ ký và các claim iss, aud, sub, sign_in_provider='phone', phone_number, auth_time."""
    project_id = (settings.FIREBASE_PROJECT_ID or "").strip()
    if not project_id:
        raise RuntimeError("Firebase Phone Auth chưa được cấu hình.")

    claims = id_token.verify_firebase_token(
        raw_token,
        GoogleAuthRequest(),
        audience=project_id,
        clock_skew_in_seconds=_CLOCK_SKEW_SECONDS,
    )
    if not isinstance(claims, dict):
        raise ValueError("Token Firebase không hợp lệ.")

    expected_iss = f"https://securetoken.google.com/{project_id}"
    if claims.get("iss") != expected_iss:
        raise ValueError("Issuer Firebase không hợp lệ.")

    if claims.get("aud") != project_id:
        raise ValueError("Project ID Firebase không khớp.")

    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub.strip():
        raise ValueError("Token Firebase thiếu thông tin định danh.")

    firebase_claim = claims.get("firebase")
    if not isinstance(firebase_claim, dict) or firebase_claim.get("sign_in_provider") != "phone":
        raise ValueError("Token Firebase không phải phiên xác thực bằng số điện thoại.")

    phone_raw = claims.get("phone_number")
    if not isinstance(phone_raw, str) or not phone_raw.strip():
        raise ValueError("Số điện thoại Việt Nam trong token Firebase không hợp lệ.")
    try:
        normalized_phone = normalize_vn_phone(phone_raw)
    except ValueError as exc:
        raise ValueError("Số điện thoại Việt Nam trong token Firebase không hợp lệ.") from exc

    auth_time = claims.get("auth_time")
    if not isinstance(auth_time, (int, float)) or isinstance(auth_time, bool):
        raise ValueError("Token Firebase thiếu thời điểm xác thực.")

    max_age = (
        int(max_auth_age_seconds)
        if max_auth_age_seconds is not None
        else max(300, int(settings.OTP_EXPIRE_SECONDS))
    )
    now_ts = time.time()
    if now_ts - float(auth_time) > max_age + _CLOCK_SKEW_SECONDS:
        raise ValueError("Phiên xác thực SMS đã hết hạn. Vui lòng nhận mã OTP mới.")
    if float(auth_time) > now_ts + _CLOCK_SKEW_SECONDS:
        raise ValueError("Thời điểm xác thực Firebase không hợp lệ.")

    return {
        "sub": sub.strip(),
        "phone": normalized_phone,
        "phone_e164": f"+{normalized_phone}",
        "auth_time": int(auth_time),
    }
