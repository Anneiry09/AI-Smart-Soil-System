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
    ADMIN_API_KEY: str = os.getenv("ADMIN_API_KEY", "").strip()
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


settings = Settings()
