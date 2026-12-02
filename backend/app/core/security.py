import hashlib
import hmac
import secrets
from typing import Optional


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
