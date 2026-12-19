import os
from typing import List, Optional

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Tự động nạp backend/.env nếu tồn tại (ưu tiên biến môi trường hệ thống nếu đã set)
_ENV_FILE = os.path.join(BASE_DIR, ".env")
if os.path.exists(_ENV_FILE):
    with open(_ENV_FILE, "r", encoding="utf-8") as _f:
        for _line in _f:
            _line = _line.strip()
            if not _line or _line.startswith("#") or "=" not in _line:
                continue
            _k, _v = _line.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"').strip("'"))


def validate_postgres_url(database_url: Optional[str]) -> str:
    """Kiểm tra bắt buộc DATABASE_URL tồn tại và là chuỗi kết nối PostgreSQL."""
    cleaned = (database_url or "").strip()
    if not cleaned:
        raise ValueError(
            "Thiếu biến môi trường DATABASE_URL. Hệ thống yêu cầu PostgreSQL "
            "(ví dụ: postgresql+psycopg://<user>:<password>@127.0.0.1:5432/smart_soil)."
        )
    if not cleaned.startswith(("postgresql+psycopg://", "postgresql://")):
        raise ValueError(
            "DATABASE_URL không hợp lệ: hệ thống chỉ hỗ trợ PostgreSQL "
            "(bắt đầu bằng 'postgresql+psycopg://' hoặc 'postgresql://')."
        )
    return cleaned


def _parse_cors_origins(raw: str) -> List[str]:
    return [item.strip() for item in raw.split(",") if item.strip()]


class Settings:
    PROJECT_NAME: str = "AI Smart Soil System"
    DATABASE_URL: str = validate_postgres_url(os.getenv("DATABASE_URL"))
    API_V1_STR: str = "/api/v1"
    ENFORCE_DEVICE_KEY: bool = os.getenv("ENFORCE_DEVICE_KEY", "false").strip().lower() in ("1", "true", "yes")
    AUTO_CREATE_TABLES: bool = os.getenv("AUTO_CREATE_TABLES", "false").strip().lower() in ("1", "true", "yes")
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "5"))
    JWT_SECRET_KEY: str = (
        os.getenv("JWT_SECRET_KEY", "").strip()
        or "dev-smartsoil-jwt-secret-change-in-production-32b"
    )
    JWT_ALGORITHM: str = os.getenv("JWT_ALGORITHM", "HS256").strip() or "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = int(os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "30"))
    REFRESH_TOKEN_EXPIRE_DAYS: int = int(os.getenv("REFRESH_TOKEN_EXPIRE_DAYS", "14"))
    ADMIN_SEED_EMAIL: str = os.getenv("ADMIN_SEED_EMAIL", "").strip()
    ADMIN_SEED_PASSWORD: str = os.getenv("ADMIN_SEED_PASSWORD", "").strip()
    ADMIN_SEED_FULL_NAME: str = (
        os.getenv("ADMIN_SEED_FULL_NAME", "Quản trị viên Hệ thống").strip()
        or "Quản trị viên Hệ thống"
    )
    CORS_ALLOW_ORIGINS: List[str] = _parse_cors_origins(
        os.getenv(
            "CORS_ALLOW_ORIGINS",
            "http://localhost:8000,http://127.0.0.1:8000,http://smartsoil.duckdns.org,https://smartsoil.duckdns.org",
        )
    )
    PUBLIC_WEB_URL: str = (
        os.getenv("PUBLIC_WEB_URL", "https://smartsoil.duckdns.org").strip().rstrip("/")
        or "https://smartsoil.duckdns.org"
    )

    SMTP_HOST: str = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or "smtp.gmail.com"
    SMTP_PORT: int = int(os.getenv("SMTP_PORT", "").strip() or "465")
    SMTP_USERNAME: str = os.getenv("SMTP_USERNAME", "").strip()
    SMTP_PASSWORD: str = os.getenv("SMTP_PASSWORD", "").strip()
    SMTP_FROM_NAME: str = os.getenv("SMTP_FROM_NAME", "IOT_AI_SOIL").strip() or "IOT_AI_SOIL"

    SPEEDSMS_ACCESS_TOKEN: str = os.getenv("SPEEDSMS_ACCESS_TOKEN", "").strip()
    SPEEDSMS_SMS_TYPE: int = int(os.getenv("SPEEDSMS_SMS_TYPE", "").strip() or "2")
    SPEEDSMS_SENDER: str = os.getenv("SPEEDSMS_SENDER", "").strip()

    GOOGLE_CLIENT_IDS: List[str] = _parse_cors_origins(os.getenv("GOOGLE_CLIENT_IDS", ""))
    GOOGLE_WEB_CLIENT_ID: str = (
        os.getenv("GOOGLE_WEB_CLIENT_ID", "").strip()
        or (GOOGLE_CLIENT_IDS[0] if GOOGLE_CLIENT_IDS else "")
    )

    OTP_EXPIRE_SECONDS: int = int(os.getenv("OTP_EXPIRE_SECONDS", "").strip() or "300")
    OTP_RESEND_COOLDOWN_SECONDS: int = int(os.getenv("OTP_RESEND_COOLDOWN_SECONDS", "").strip() or "60")
    OTP_MAX_ATTEMPTS: int = int(os.getenv("OTP_MAX_ATTEMPTS", "").strip() or "5")
    OTP_MAX_SENDS_PER_HOUR: int = int(os.getenv("OTP_MAX_SENDS_PER_HOUR", "").strip() or "5")

    @property
    def email_otp_enabled(self) -> bool:
        return bool(self.SMTP_USERNAME and self.SMTP_PASSWORD)

    @property
    def sms_otp_enabled(self) -> bool:
        return bool(self.SPEEDSMS_ACCESS_TOKEN)

    @property
    def google_oauth_enabled(self) -> bool:
        return bool(self.GOOGLE_CLIENT_IDS)


settings = Settings()
