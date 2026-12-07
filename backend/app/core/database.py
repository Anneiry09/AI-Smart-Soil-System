import os
from typing import Any, Dict
from sqlalchemy import JSON, create_engine, event
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.core.config import settings

# Kiểu JSON tự động dùng JSONB trên PostgreSQL và JSON chuẩn trên SQLite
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

# Kích hoạt WAL (Write-Ahead Logging) & FK cho SQLite
if settings.DATABASE_URL.startswith("sqlite"):
    @event.listens_for(engine, "connect")
    def set_sqlite_pragma(dbapi_connection, connection_record):
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL;")
        cursor.execute("PRAGMA synchronous=NORMAL;")
        cursor.close()

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
