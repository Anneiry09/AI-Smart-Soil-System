"""
Pytest shared fixtures: chạy toàn bộ test suite trên PostgreSQL test riêng (TEST_DATABASE_URL),
bắt buộc tên DB kết thúc bằng '_test' và ghi đè DATABASE_URL trước khi import app để không bao giờ
chạm vào database production/dev chính.
"""

from datetime import datetime, timezone
import os
import sys
from typing import Dict, Optional, Tuple
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import Session, sessionmaker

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
os.environ["ENFORCE_DEVICE_KEY"] = "false"
if not os.environ.get("JWT_SECRET_KEY", "").strip():
    os.environ["JWT_SECRET_KEY"] = "pytest-smart-soil-jwt-secret-key-32bytes!"
os.environ["ADMIN_SEED_EMAIL"] = ""
os.environ["ADMIN_SEED_PASSWORD"] = ""
os.environ["GEMINI_AI_ENABLED"] = "false"

from app.core.config import settings  # noqa: E402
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
def captured_otps(monkeypatch):
    """Chặn mọi lời gọi gửi OTP thật khi chạy test HTTP/API và bật sẵn cờ email/sms OTP."""
    sent: list[dict[str, str]] = []

    def _fake_dispatch(channel: str, destination: str, code: str, purpose: str) -> None:
        sent.append(
            {
                "channel": channel,
                "destination": destination,
                "code": code,
                "purpose": purpose,
            }
        )

    monkeypatch.setattr("app.modules.auth.notifier.dispatch_otp", _fake_dispatch)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "test@example.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "test-app-password")
    monkeypatch.setattr(settings, "FIREBASE_PROJECT_ID", "smartsoil-test-project")
    monkeypatch.setattr(settings, "FIREBASE_WEB_API_KEY", "test-firebase-web-api-key")
    monkeypatch.setattr(settings, "FIREBASE_WEB_AUTH_DOMAIN", "smartsoil-test-project.firebaseapp.com")
    monkeypatch.setattr(settings, "FIREBASE_WEB_APP_ID", "1:1234567890:web:abcdef123456")
    monkeypatch.setattr(settings, "FIREBASE_MESSAGING_SENDER_ID", "1234567890")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_ANDROID_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_API_KEY", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_APP_ID", "")
    monkeypatch.setattr(settings, "FIREBASE_IOS_BUNDLE_ID", "")
    yield sent


@pytest.fixture()
def client(test_engine, db_session, captured_otps):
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
        c.captured_otps = captured_otps
        yield c
    app.dependency_overrides.clear()


from app.core.security import (  # noqa: E402
    create_access_token,
    generate_claim_code,
    generate_device_api_key,
    hash_api_key,
    hash_password,
)
from app.modules.auth.models import User  # noqa: E402
from app.modules.farms.models import Device  # noqa: E402

_CACHED_TEST_PASSWORD_HASH: Optional[str] = None


def _fast_test_password_hash() -> str:
    global _CACHED_TEST_PASSWORD_HASH
    if _CACHED_TEST_PASSWORD_HASH is None:
        _CACHED_TEST_PASSWORD_HASH = hash_password("TestPass#2026")
    return _CACHED_TEST_PASSWORD_HASH


def create_auth_user(
    db_session: Session,
    email: str = "farmer@smartsoil.vn",
    role: str = "USER",
    full_name: str = "Test Farmer",
    is_active: bool = True,
    email_verified: bool = True,
) -> Tuple[User, Dict[str, str]]:
    """Tạo nhanh User kèm header Authorization Bearer JWT hợp lệ cho kiểm thử."""
    user = User(
        email=email.strip().lower(),
        password_hash=_fast_test_password_hash(),
        full_name=full_name,
        role=role,
        is_active=is_active,
        email_verified=email_verified,
        token_version=1,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)
    token = create_access_token(user.id, user.role, user.token_version)
    return user, {"Authorization": f"Bearer {token}"}


def seed_devices_for_user(
    db_session: Session,
    owner: Optional[User],
    *device_ids: str,
    issue_api_key: bool = False,
) -> Dict[str, Tuple[Device, Optional[str]]]:
    """Đăng ký sẵn (và gán quyền sở hữu nếu có owner) cho danh sách thiết bị ESP32 trong test."""
    now = datetime.now(timezone.utc)
    out: Dict[str, Tuple[Device, Optional[str]]] = {}
    for did in device_ids:
        existing = db_session.query(Device).filter(Device.device_id == did).first()
        if existing is not None:
            out[did] = (existing, None)
            continue

        plain_key: Optional[str] = None
        key_hash: Optional[str] = None
        if issue_api_key:
            plain_key = generate_device_api_key()
            key_hash = hash_api_key(plain_key)

        claim_code = generate_claim_code()
        while db_session.query(Device.id).filter(Device.claim_code == claim_code).first() is not None:
            claim_code = generate_claim_code()

        dev = Device(
            device_id=did,
            name=f"Node {did}",
            claim_code=claim_code,
            api_key_hash=key_hash,
            owner_user_id=owner.id if owner is not None else None,
            claimed_at=now if owner is not None else None,
            is_measuring=False,
            is_field_soil=True,
            current_environment_type="field_production",
            current_environment_label="Đất trồng thực tế",
            is_active=True,
        )
        db_session.add(dev)
        db_session.flush()
        out[did] = (dev, plain_key)

    db_session.commit()
    for did, (dev, key) in list(out.items()):
        db_session.refresh(dev)
        out[did] = (dev, key)
    return out
