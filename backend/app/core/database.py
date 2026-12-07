import os
from typing import Any, Dict
from sqlalchemy import JSON, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from app.core.config import settings

# Kiểu JSON tự động dùng JSONB trên PostgreSQL và JSON chuẩn trên SQLite/MySQL/SQL Server
JSONVariant = JSON().with_variant(JSONB(), "postgresql")


def build_engine_kwargs(database_url: str) -> Dict[str, Any]:
    """Xây dựng tham số SQLAlchemy engine phù hợp với SQLite (WAL) hoặc PostgreSQL (bounded pool)."""
    if database_url.startswith("sqlite"):
        return {
            "connect_args": {"check_same_thread": False},
            "echo": False,
        }
    return {
        "pool_pre_ping": True,
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": 5,
        "pool_recycle": 1800,
        "echo": False,
    }


# Đảm bảo thư mục cha chứa file SQLite tồn tại (nếu dùng đường dẫn file SQLite)
if settings.DATABASE_URL.startswith("sqlite"):
    try:
        url_obj = make_url(settings.DATABASE_URL)
        if url_obj.database and url_obj.database != ":memory:":
            db_dir = os.path.dirname(os.path.abspath(url_obj.database))
            if db_dir:
                os.makedirs(db_dir, exist_ok=True)
    except Exception:
        pass

engine = create_engine(settings.DATABASE_URL, **build_engine_kwargs(settings.DATABASE_URL))

# Kích hoạt WAL (Write-Ahead Logging) cho SQLite
if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

# Thông tin tương thích cho module Dual-DB (active_primary_key = None vì engine chính do DATABASE_URL quản lý)
active_primary_key = None
active_storage_backend = (
    "PostgreSQL (Primary)"
    if settings.DATABASE_URL.lower().startswith("postgres")
    else "SQLite (Local Storage)"
)
is_using_sqlite_fallback = settings.DATABASE_URL.startswith("sqlite")


class Base(DeclarativeBase):
    pass


def init_all_databases():
    """Khởi tạo bảng trên engine chính (PostgreSQL/SQLite) và trên MySQL + SQL Server nếu bật ENABLE_DUAL_DB."""
    from app.core.storage_manager import ensure_sqlite_migrations, storage_manager

    Base.metadata.create_all(bind=engine)
    ensure_sqlite_migrations(engine)
    if settings.ENABLE_DUAL_DB:
        storage_manager.init_primary_schemas(Base.metadata)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_storage_info():
    from app.core.storage_manager import storage_manager

    status = storage_manager.get_status()
    return {
        "active_primary_backend": active_storage_backend,
        "dual_db_enabled": settings.ENABLE_DUAL_DB,
        "is_sqlite_fallback": is_using_sqlite_fallback,
        "configured_primary_engine": settings.PRIMARY_ENGINE_TYPE,
        "offline_secondary_storage": "SQLite WAL (offline_buffer.db)",
        "dual_storage_details": status,
    }
