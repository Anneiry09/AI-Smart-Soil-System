import os
import sys

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from sqlalchemy import create_engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import sessionmaker


def _load_backend_env_defaults() -> None:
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


def _resolve_safe_test_db_url() -> str:
    url_str = (os.getenv("TEST_DATABASE_URL") or "").strip()
    if not url_str:
        raise RuntimeError(
            "Từ chối chạy test_local.py: thiếu biến môi trường TEST_DATABASE_URL "
            "(cần PostgreSQL DB kết thúc bằng '_test', ví dụ smart_soil_test)."
        )
    if not url_str.startswith(("postgresql+psycopg://", "postgresql://")):
        raise RuntimeError("Từ chối chạy test_local.py: TEST_DATABASE_URL phải là chuỗi kết nối PostgreSQL.")
    db_name = (make_url(url_str).database or "").strip()
    if not db_name or not db_name.endswith("_test"):
        raise RuntimeError(
            f"Từ chối chạy test_local.py: tên database '{db_name}' phải kết thúc bằng '_test'."
        )
    return url_str


_load_backend_env_defaults()
TEST_DB_URL = _resolve_safe_test_db_url()
# Gán DATABASE_URL = TEST_DATABASE_URL TRƯỚC khi import app để lifespan không chạm vào DB thật
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["ADMIN_API_KEY"] = ""
os.environ["ENFORCE_DEVICE_KEY"] = "false"

from fastapi.testclient import TestClient  # noqa: E402
from app.core.database import Base, engine as app_engine, get_db  # noqa: E402
import app.modules.farms.models  # noqa: E402, F401
import app.modules.telemetry.models  # noqa: E402, F401
import app.modules.telemetry.session_models  # noqa: E402, F401
import app.modules.soil_ai.models  # noqa: E402, F401
from main import app  # noqa: E402


def test_api():
    safe_url = _resolve_safe_test_db_url()
    test_engine = create_engine(safe_url, pool_pre_ping=True, pool_size=5, max_overflow=5)
    TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    def override_get_db():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    Base.metadata.drop_all(bind=test_engine)
    Base.metadata.create_all(bind=test_engine)
    app.dependency_overrides[get_db] = override_get_db

    try:
        with TestClient(app) as client:
            print("1. Testing health check...")
            res = client.get("/health")
            assert res.status_code == 200, f"Health check failed: {res.text}"
            print("   -> OK:", res.json())

            print("2. Testing telemetry ingestion (POST /api/v1/telemetry/)...")
            payload = {
                "device_id": "ESP32_SOIL_TEST",
                "moisture": 35.5,
                "temperature": 28.2,
                "ec": 650.0,
                "ph": 6.5,
                "nitrogen": 45.0,
                "phosphorus": 25.0,
                "potassium": 80.0,
            }
            res = client.post("/api/v1/telemetry/", json=payload)
            assert res.status_code == 201, f"Ingestion failed: {res.text}"
            print("   -> OK:", res.json())

            print("3. Testing get latest (GET /api/v1/telemetry/latest)...")
            res = client.get("/api/v1/telemetry/latest?device_id=ESP32_SOIL_TEST")
            assert res.status_code == 200, f"Get latest failed: {res.text}"
            data = res.json()
            assert data["device_id"] == "ESP32_SOIL_TEST"
            assert data["ph"] == 6.5
            print("   -> OK:", data)

            print("4. Testing export CSV (GET /api/v1/telemetry/export-csv)...")
            res = client.get("/api/v1/telemetry/export-csv")
            assert res.status_code == 200, f"Export CSV failed: {res.text}"
            assert "moisture,temperature,ec,ph" in res.text
            print("   -> OK: CSV header & data generated correctly.")

            print("\nALL LOCAL POSTGRESQL TESTS PASSED SUCCESSFULLY!")
    finally:
        app.dependency_overrides.clear()
        app_engine.dispose()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()


if __name__ == "__main__":
    test_api()
