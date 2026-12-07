import os
from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Tự động nạp file backend/.env nếu tồn tại (file .env nằm trong .gitignore để bảo mật)
load_dotenv(os.path.join(BASE_DIR, ".env"))

DEFAULT_DB_PATH = os.path.join(BASE_DIR, "soil_system.db").replace("\\", "/")
DEFAULT_OFFLINE_BUFFER_PATH = os.path.join(BASE_DIR, "offline_buffer.db")


class Settings:
    PROJECT_NAME: str = "AI Smart Soil System"
    API_V1_STR: str = "/api/v1"
    ENFORCE_DEVICE_KEY: bool = os.getenv("ENFORCE_DEVICE_KEY", "false").strip().lower() in ("1", "true", "yes")
    DB_POOL_SIZE: int = int(os.getenv("DB_POOL_SIZE", "5"))

    # =========================================================================
    # CSDL CHÍNH MẶC ĐỊNH (PostgreSQL trên VPS hoặc SQLite cục bộ)
    # =========================================================================
    DATABASE_URL: str = (os.getenv("DATABASE_URL") or f"sqlite:///{DEFAULT_DB_PATH}").strip()

    # =========================================================================
    # TÙY CHỌN: KIẾN TRÚC LƯU TRỮ KÉP DUAL-PRIMARY (MySQL + SQL Server) + OFFLINE SQLITE
    # Chỉ kích hoạt ghi song song khi ENABLE_DUAL_DB=true để không ảnh hưởng VPS PostgreSQL
    # =========================================================================
    ENABLE_DUAL_DB: bool = os.getenv("ENABLE_DUAL_DB", "false").strip().lower() in ("1", "true", "yes")
    MYSQL_DB_URL: str = os.getenv("MYSQL_DB_URL", "").strip()
    MSSQL_DB_URL: str = os.getenv("MSSQL_DB_URL", "").strip()
    LEGACY_PRIMARY_URL: str = (os.getenv("PRIMARY_DB_URL") or "").strip()

    OFFLINE_SQLITE_URL: str = os.getenv("OFFLINE_SQLITE_URL", f"sqlite:///{DEFAULT_DB_PATH}").strip()
    OFFLINE_BUFFER_DB_PATH: str = os.getenv("OFFLINE_BUFFER_DB_PATH", DEFAULT_OFFLINE_BUFFER_PATH).strip()

    REMOTE_SYNC_URL: str = os.getenv(
        "REMOTE_SYNC_URL",
        "https://smartsoil.duckdns.org/api/v1/telemetry/sync-batch",
    ).strip()

    @property
    def EFFECTIVE_MYSQL_URL(self) -> str:
        if self.MYSQL_DB_URL:
            return self.MYSQL_DB_URL
        if self.LEGACY_PRIMARY_URL.lower().startswith("mysql"):
            return self.LEGACY_PRIMARY_URL
        return ""

    @property
    def EFFECTIVE_MSSQL_URL(self) -> str:
        if self.MSSQL_DB_URL:
            return self.MSSQL_DB_URL
        if self.LEGACY_PRIMARY_URL.lower().startswith("mssql"):
            return self.LEGACY_PRIMARY_URL
        return ""

    @property
    def PRIMARY_ENGINE_TYPE(self) -> str:
        if self.ENABLE_DUAL_DB:
            targets = []
            if self.EFFECTIVE_MYSQL_URL:
                targets.append("MySQL")
            if self.EFFECTIVE_MSSQL_URL:
                targets.append("SQL Server")
            if targets:
                prefix = "PostgreSQL + " if self.DATABASE_URL.lower().startswith("postgres") else ""
                return prefix + " + ".join(targets)
        if self.DATABASE_URL.lower().startswith("postgres"):
            return "PostgreSQL"
        return "SQLite (Local Storage)"


settings = Settings()
