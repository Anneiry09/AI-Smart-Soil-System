"""
Pytest shared fixtures: chạy toàn bộ test suite trên PostgreSQL test riêng (TEST_DATABASE_URL),
bắt buộc tên DB kết thúc bằng '_test' và ghi đè DATABASE_URL trước khi import app để không bao giờ
chạm vào database production/dev chính.
"""

import os
import sys
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)


def _load_backend_env_defaults() -> None:
    """Nạp backend/.env (chỉ setdefault, ưu tiên biến môi trường hệ thống nếu đã set)."""
    env_file = os.path.join(BACKEND_DIR, ".env")
    if not os.path.exists(env_file):
        return
    with open(env_file, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


def resolve_test_database_url(raw_url: str | None = None) -> str:
    """Chốt an toàn: bắt buộc có TEST_DATABASE_URL trỏ tới PostgreSQL và tên DB kết thúc bằng '_test'."""
    url_str = (os.getenv("TEST_DATABASE_URL") if raw_url is None else raw_url) or ""
    url_str = url_str.strip()
    if not url_str:
        raise RuntimeError(
            "Từ chối chạy test: thiếu biến môi trường TEST_DATABASE_URL "
            "(cần chuỗi kết nối PostgreSQL tới DB kết thúc bằng '_test', ví dụ smart_soil_test)."
        )
    if not url_str.startswith(("postgresql+psycopg://", "postgresql://")):
        raise RuntimeError(
            "Từ chối chạy test: TEST_DATABASE_URL phải là chuỗi kết nối PostgreSQL "
            "(bắt đầu bằng 'postgresql+psycopg://' hoặc 'postgresql://')."
        )
    parsed = make_url(url_str)
    db_name = (parsed.database or "").strip()
    if not db_name or not db_name.endswith("_test"):
        raise RuntimeError(
            f"Từ chối chạy test: tên database '{db_name}' phải kết thúc bằng '_test' để bảo vệ DB thật."
        )
    return url_str


os.environ.setdefault("JWT_SECRET_KEY", "pytest-smart-soil-jwt-secret-key-32bytes!")
_load_backend_env_defaults()
TEST_DB_URL = resolve_test_database_url()
# Gán DATABASE_URL = TEST_DATABASE_URL TRƯỚC khi import app/config/database để lifespan không chạm DB thật
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["ADMIN_API_KEY"] = ""
os.environ["ENFORCE_DEVICE_KEY"] = "false"
if not os.environ.get("JWT_SECRET_KEY", "").strip():
    os.environ["JWT_SECRET_KEY"] = "pytest-smart-soil-jwt-secret-key-32bytes!"
os.environ["ADMIN_SEED_EMAIL"] = ""
os.environ["ADMIN_SEED_PASSWORD"] = ""

from app.core.database import Base, engine as app_engine, get_db  # noqa: E402
import app.modules.auth.models  # noqa: E402, F401
import app.modules.farms.models  # noqa: E402, F401
import app.modules.telemetry.models  # noqa: E402, F401
import app.modules.telemetry.session_models  # noqa: E402, F401
import app.modules.soil_ai.models  # noqa: E402, F401
from main import app  # noqa: E402


def _truncate_all_tables(eng) -> None:
    resolve_test_database_url(str(eng.url))
    existing = set(inspect(eng).get_table_names())
    table_names = [t.name for t in reversed(Base.metadata.sorted_tables) if t.name in existing]
    if not table_names:
        return
    joined = ", ".join(table_names)
    with eng.begin() as conn:
        conn.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))


@pytest.fixture(scope="session")
def test_engine():
    """Khởi tạo schema sạch trên PostgreSQL test DB và dọn sạch sau khi kết thúc phiên test."""
    safe_url = resolve_test_database_url()
    eng = create_engine(safe_url, pool_pre_ping=True, pool_size=5, max_overflow=5)
    Base.metadata.drop_all(bind=eng)
    Base.metadata.create_all(bind=eng)
    try:
        yield eng
    finally:
        app_engine.dispose()
        Base.metadata.drop_all(bind=eng)
        eng.dispose()


@pytest.fixture()
def db_session(test_engine):
    """Phiên làm việc PostgreSQL sạch cho từng test function."""
    _truncate_all_tables(test_engine)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
    session = TestingSessionLocal()
    try:
        yield session
    finally:
        session.rollback()
        session.close()
        _truncate_all_tables(test_engine)


@pytest.fixture()
def client(test_engine, db_session):
    """TestClient với get_db trỏ hoàn toàn tới PostgreSQL test DB (mỗi request 1 session riêng)."""
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def _override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_get_db
    with TestClient(app) as c:
        yield c
    app.dependency_overrides.clear()
