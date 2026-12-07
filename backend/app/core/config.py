import os

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_DB_PATH = os.path.join(BASE_DIR, "soil_system.db").replace("\\", "/")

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


class Settings:
    PROJECT_NAME: str = "AI Smart Soil System"
    DATABASE_URL: str = os.getenv("DATABASE_URL", f"sqlite:///{DEFAULT_DB_PATH}")
    API_V1_STR: str = "/api/v1"
    ENFORCE_DEVICE_KEY: bool = os.getenv("ENFORCE_DEVICE_KEY", "false").strip().lower() in ("1", "true", "yes")
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "5"))


settings = Settings()
