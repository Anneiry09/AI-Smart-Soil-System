from typing import Any, Dict
from sqlalchemy import create_engine
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.core.config import settings, validate_postgres_url

# Kiểu JSONB chuẩn cho PostgreSQL
JSONVariant = JSONB()


def build_engine_kwargs(database_url: str) -> Dict[str, Any]:
    """Xây dựng tham số SQLAlchemy engine cho PostgreSQL (bounded connection pool)."""
    validate_postgres_url(database_url)
    return {
        "pool_pre_ping": True,
        "pool_size": settings.DB_POOL_SIZE,
        "max_overflow": 5,
        "pool_recycle": 1800,
        "echo": False,
    }


engine = create_engine(settings.DATABASE_URL, **build_engine_kwargs(settings.DATABASE_URL))

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)


class Base(DeclarativeBase):
    pass


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
