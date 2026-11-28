import os
import sys

# Add backend directory to path
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
import app.modules.farms.models  # noqa: F401
import app.modules.telemetry.models  # noqa: F401
import app.modules.telemetry.session_models  # noqa: F401
import app.modules.soil_ai.models  # noqa: F401
from main import app

# Cô lập DB test cho test_local.py để không phụ thuộc hoặc ghi rác vào soil_system.db
test_engine = create_engine(
    "sqlite:///:memory:",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)
Base.metadata.create_all(bind=test_engine)
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)


def override_get_db():
    db = TestingSessionLocal()
    try:
        yield db
    finally:
        db.close()


app.dependency_overrides[get_db] = override_get_db
client = TestClient(app)


def test_api():
    print("1. Testing health check...")
    res = client.get("/health")
    assert res.status_code == 200, f"Health check failed: {res.text}"
    print("   -> OK:", res.json())

    print("2. Testing telemetry ingestion (POST /api/v1/telemetry)...")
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

    print("\nALL LOCAL TESTS PASSED SUCCESSFULLY!")


if __name__ == "__main__":
    try:
        test_api()
    finally:
        app.dependency_overrides.clear()
