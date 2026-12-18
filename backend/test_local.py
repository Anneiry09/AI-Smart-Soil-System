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


os.environ.setdefault("JWT_SECRET_KEY", "local-test-smart-soil-jwt-secret-key-32b!")
_load_backend_env_defaults()
TEST_DB_URL = _resolve_safe_test_db_url()
# Gán DATABASE_URL = TEST_DATABASE_URL TRƯỚC khi import app để lifespan không chạm vào DB thật
os.environ["DATABASE_URL"] = TEST_DB_URL
os.environ["ENFORCE_DEVICE_KEY"] = "false"
if not os.environ.get("JWT_SECRET_KEY", "").strip():
    os.environ["JWT_SECRET_KEY"] = "local-test-smart-soil-jwt-secret-key-32b!"
os.environ["ADMIN_SEED_EMAIL"] = ""
os.environ["ADMIN_SEED_PASSWORD"] = ""

from fastapi.testclient import TestClient  # noqa: E402
from app.core.config import settings  # noqa: E402
from app.core.database import Base, engine as app_engine, get_db  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from app.modules.auth import notifier  # noqa: E402
from app.modules.auth.models import User  # noqa: E402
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

    orig_dispatch = notifier.dispatch_otp
    orig_smtp_user, orig_smtp_pass = settings.SMTP_USERNAME, settings.SMTP_PASSWORD
    try:
        with TestingSessionLocal() as seed_db:
            seed_db.add(
                User(
                    email="admin.local@smartsoil.vn",
                    password_hash=hash_password("AdminLocal#2026"),
                    full_name="Local Admin",
                    role="ADMIN",
                    is_active=True,
                    email_verified=True,
                )
            )
            seed_db.commit()

        captured_otps: list[dict[str, str]] = []
        notifier.dispatch_otp = lambda ch, dest, code, purpose: captured_otps.append(
            {"channel": ch, "destination": dest, "code": code, "purpose": purpose}
        )
        settings.SMTP_USERNAME = "local-test@example.com"
        settings.SMTP_PASSWORD = "local-test-password"

        with TestClient(app) as client:
            print("1. Testing health check...")
            res = client.get("/health")
            assert res.status_code == 200, f"Health check failed: {res.text}"
            print("   -> OK:", res.json())

            print("2. Testing user registration, login & admin device provisioning...")
            admin_login = client.post(
                "/api/v1/auth/login",
                json={"email": "admin.local@smartsoil.vn", "password": "AdminLocal#2026"},
            )
            assert admin_login.status_code == 200, f"Admin login failed: {admin_login.text}"
            admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

            prov = client.post(
                "/api/v1/admin/devices",
                json={
                    "device_id": "ESP32_SOIL_TEST",
                    "name": "ESP32 Local Test Probe",
                    "firmware_version": "1.0.0",
                    "issue_api_key": True,
                },
                headers=admin_headers,
            )
            assert prov.status_code == 201, f"Device provisioning failed: {prov.text}"
            prov_data = prov.json()
            device_hw_key = prov_data["plain_api_key"]

            reg = client.post(
                "/api/v1/auth/register",
                json={
                    "email": "farmer.local@smartsoil.vn",
                    "password": "FarmerLocal#2026",
                    "full_name": "Nông dân Local",
                },
            )
            assert reg.status_code == 201, f"User register failed: {reg.text}"

            verify = client.post(
                "/api/v1/auth/verify-otp",
                json={
                    "identifier": "farmer.local@smartsoil.vn",
                    "code": captured_otps[-1]["code"],
                    "channel": "email",
                },
            )
            assert verify.status_code == 200, f"User OTP verify failed: {verify.text}"

            user_login = client.post(
                "/api/v1/auth/login",
                json={"email": "farmer.local@smartsoil.vn", "password": "FarmerLocal#2026"},
            )
            assert user_login.status_code == 200, f"User login failed: {user_login.text}"
            user_headers = {"Authorization": f"Bearer {user_login.json()['access_token']}"}

            claim = client.post(
                "/api/v1/devices/claim",
                json={"claim_code": prov_data["qr_uri"]},
                headers=user_headers,
            )
            assert claim.status_code == 200, f"Device claim failed: {claim.text}"
            print("   -> OK: Provisioned & claimed ESP32_SOIL_TEST via QR URI.")

            print("3. Testing telemetry ingestion (POST /api/v1/telemetry/)...")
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
            res = client.post(
                "/api/v1/telemetry/",
                json=payload,
                headers={"X-Device-Key": device_hw_key},
            )
            assert res.status_code == 201, f"Ingestion failed: {res.text}"
            print("   -> OK:", res.json())

            print("4. Testing get latest (GET /api/v1/telemetry/latest)...")
            res = client.get(
                "/api/v1/telemetry/latest?device_id=ESP32_SOIL_TEST",
                headers=user_headers,
            )
            assert res.status_code == 200, f"Get latest failed: {res.text}"
            data = res.json()
            assert data["device_id"] == "ESP32_SOIL_TEST"
            assert data["ph"] == 6.5
            print("   -> OK:", data)

            print("5. Testing export CSV (GET /api/v1/telemetry/export-csv)...")
            res = client.get("/api/v1/telemetry/export-csv", headers=user_headers)
            assert res.status_code == 200, f"Export CSV failed: {res.text}"
            assert "moisture,temperature,ec,ph" in res.text
            print("   -> OK: CSV header & data generated correctly.")

            print("\nALL LOCAL POSTGRESQL TESTS PASSED SUCCESSFULLY!")
    finally:
        notifier.dispatch_otp = orig_dispatch
        settings.SMTP_USERNAME = orig_smtp_user
        settings.SMTP_PASSWORD = orig_smtp_pass
        app.dependency_overrides.clear()
        app_engine.dispose()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()


if __name__ == "__main__":
    test_api()
