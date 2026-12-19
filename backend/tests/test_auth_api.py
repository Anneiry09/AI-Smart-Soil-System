from datetime import timedelta

from fastapi import APIRouter, Depends
import pytest

from app.core.config import settings
from app.core import security
from app.modules.auth.models import User


def _register_sample_user(
    client,
    email: str = "Farmer.An@Example.com",
    password: str = "NongTrai2026!",
    full_name: str = "Nguyễn Văn An",
    phone: str | None = "0901234567",
):
    payload = {
        "email": email,
        "password": password,
        "full_name": full_name,
    }
    if phone is not None:
        payload["phone"] = phone
    reg_resp = client.post("/api/v1/auth/register", json=payload)
    if reg_resp.status_code != 201:
        return reg_resp
    otp_code = client.captured_otps[-1]["code"]
    verify_resp = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": email.strip().lower(), "code": otp_code, "channel": "email"},
    )
    assert verify_resp.status_code == 200, verify_resp.text
    return verify_resp


class TestSecurityHelpers:
    def test_password_hashing_and_verification(self):
        hashed = security.hash_password("MySecretSoil#2026")
        assert hashed != "MySecretSoil#2026"
        assert hashed.startswith(("$2b$", "$2a$"))
        assert security.verify_password("MySecretSoil#2026", hashed) is True
        assert security.verify_password("WrongPassword123", hashed) is False
        # Graceful False on malformed hash or >72-byte password
        assert security.verify_password("MySecretSoil#2026", "not-a-valid-bcrypt-hash") is False
        assert security.verify_password("x" * 90, hashed) is False

    def test_claim_code_and_qr_uri_helpers(self):
        allowed = set("ABCDEFGHJKLMNPQRSTUVWXYZ23456789")
        for _ in range(25):
            code = security.generate_claim_code()
            assert code.startswith("NT-")
            assert len(code) == 9
            assert set(code[3:]).issubset(allowed)
            for ambiguous in ("0", "O", "1", "I"):
                assert ambiguous not in code[3:]

        assert security.normalize_claim_code("  nt-8492k7 ") == "NT-8492K7"
        assert security.normalize_claim_code("8492k7") == "NT-8492K7"
        assert security.normalize_claim_code("nt8492k7") == "NT-8492K7"
        assert security.normalize_claim_code("NT 8492 K7") == "NT-8492K7"

        uri = security.build_claim_qr_uri("ESP32_SOIL_01", "NT-8492K7")
        assert uri == "smartsoil://claim?device_id=ESP32_SOIL_01&claim_code=NT-8492K7"
        encoded_uri = security.build_claim_qr_uri("ESP32 SOIL/01", "NT-8492K7")
        assert encoded_uri == "smartsoil://claim?device_id=ESP32%20SOIL%2F01&claim_code=NT-8492K7"


class TestAuthRegisterAndLogin:
    def test_register_success_normalizes_email_and_hides_sensitive_fields(self, client, db_session):
        resp = _register_sample_user(client, email="  Farmer.An@Example.COM  ")
        assert resp.status_code == 200, resp.text
        data = resp.json()

        assert data["token_type"] == "bearer"
        assert isinstance(data["access_token"], str) and len(data["access_token"]) > 20
        assert isinstance(data["refresh_token"], str) and len(data["refresh_token"]) > 20
        assert data["expires_in"] == settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60

        user_payload = data["user"]
        assert user_payload["email"] == "farmer.an@example.com"
        assert user_payload["full_name"] == "Nguyễn Văn An"
        assert user_payload["phone"] == "84901234567"
        assert user_payload["role"] == "USER"
        assert user_payload["is_active"] is True
        assert user_payload["email_verified"] is True
        assert user_payload["phone_verified"] is False
        assert user_payload["preferred_otp_channel"] == "email"
        assert user_payload["has_password"] is True
        assert "password_hash" not in user_payload
        assert "password" not in user_payload
        assert "token_version" not in user_payload

        db_user = db_session.query(User).filter(User.email == "farmer.an@example.com").first()
        assert db_user is not None
        assert db_user.password_hash != "NongTrai2026!"
        assert security.verify_password("NongTrai2026!", db_user.password_hash) is True

    def test_register_duplicate_email_returns_409(self, client):
        first = _register_sample_user(client, email="dup@example.com")
        assert first.status_code == 200

        second = _register_sample_user(client, email="DUP@Example.COM")
        assert second.status_code == 409

    def test_register_validation_rejects_short_password_and_bad_email(self, client):
        short_pw = _register_sample_user(client, email="valid@example.com", password="short")
        assert short_pw.status_code == 422

        bad_email = _register_sample_user(client, email="not-an-email", password="ValidPassword123")
        assert bad_email.status_code == 422

    def test_login_success_and_wrong_credentials_uniform_401(self, client):
        _register_sample_user(client, email="loginuser@example.com", password="CorrectPassword99")

        ok_resp = client.post(
            "/api/v1/auth/login",
            json={"email": "LOGINUSER@example.com", "password": "CorrectPassword99"},
        )
        assert ok_resp.status_code == 200
        body = ok_resp.json()
        assert "access_token" in body
        assert "refresh_token" in body
        assert body["user"]["email"] == "loginuser@example.com"

        wrong_pw = client.post(
            "/api/v1/auth/login",
            json={"email": "loginuser@example.com", "password": "WrongPassword00"},
        )
        assert wrong_pw.status_code == 401
        assert wrong_pw.json()["detail"] == "Email hoặc mật khẩu không chính xác."

        unknown_email = client.post(
            "/api/v1/auth/login",
            json={"email": "ghost@example.com", "password": "CorrectPassword99"},
        )
        assert unknown_email.status_code == 401
        assert unknown_email.json()["detail"] == "Email hoặc mật khẩu không chính xác."


class TestMeTokenTypesAndInactiveUser:
    def test_me_endpoint_and_token_type_confusion(self, client):
        reg = _register_sample_user(client, email="me_user@example.com")
        tokens = reg.json()
        access_token = tokens["access_token"]
        refresh_token = tokens["refresh_token"]

        # Valid access token -> 200
        me_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me_resp.status_code == 200
        me_body = me_resp.json()
        assert me_body["email"] == "me_user@example.com"
        assert "password_hash" not in me_body
        assert "token_version" not in me_body

        # Missing or malformed header -> 401
        assert client.get("/api/v1/auth/me").status_code == 401
        assert client.get("/api/v1/auth/me", headers={"Authorization": f"Basic {access_token}"}).status_code == 401

        # Refresh token used on /me -> 401
        confused_me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {refresh_token}"})
        assert confused_me.status_code == 401

        # Access token used on /refresh -> 401
        confused_refresh = client.post("/api/v1/auth/refresh", json={"refresh_token": access_token})
        assert confused_refresh.status_code == 401

    def test_expired_token_rejected_with_401(self, client):
        reg = _register_sample_user(client, email="exp_user@example.com").json()
        uid = reg["user"]["id"]
        expired_access = security.create_access_token(
            user_id=uid,
            role="USER",
            token_version=1,
            expires_delta=timedelta(seconds=-10),
        )
        resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {expired_access}"})
        assert resp.status_code == 401

    def test_inactive_user_blocked_with_403_across_login_me_and_refresh(self, client, db_session):
        reg = _register_sample_user(
            client,
            email="locked@example.com",
            password="LockedPassword123!",
        ).json()
        access_token = reg["access_token"]
        refresh_token = reg["refresh_token"]

        user = db_session.query(User).filter(User.email == "locked@example.com").first()
        assert user is not None
        user.is_active = False
        db_session.commit()

        # 1. /login -> 403
        login_resp = client.post(
            "/api/v1/auth/login",
            json={"email": "locked@example.com", "password": "LockedPassword123!"},
        )
        assert login_resp.status_code == 403

        # 2. /me (get_current_user) -> 403
        me_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access_token}"})
        assert me_resp.status_code == 403

        # 3. /refresh -> 403
        refresh_resp = client.post("/api/v1/auth/refresh", json={"refresh_token": refresh_token})
        assert refresh_resp.status_code == 403


class TestRefreshConcurrencyAndLogoutRevokeAll:
    def test_concurrent_web_and_mobile_refresh_and_revoke_all(self, client):
        _register_sample_user(client, email="multi@example.com", password="MultiDevicePassword1!")

        web_login = client.post(
            "/api/v1/auth/login",
            json={"email": "multi@example.com", "password": "MultiDevicePassword1!"},
        ).json()
        mobile_login = client.post(
            "/api/v1/auth/login",
            json={"email": "multi@example.com", "password": "MultiDevicePassword1!"},
        ).json()

        # Web refreshes tokens -> Mobile session MUST remain valid
        web_refreshed = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": web_login["refresh_token"]},
        )
        assert web_refreshed.status_code == 200
        web_new = web_refreshed.json()

        mobile_me = client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {mobile_login['access_token']}"},
        )
        assert mobile_me.status_code == 200

        mobile_refreshed = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": mobile_login["refresh_token"]},
        )
        assert mobile_refreshed.status_code == 200
        mobile_new = mobile_refreshed.json()

        # Single-device logout (both empty/no body and {}) does NOT revoke other device
        logout_no_body = client.post(
            "/api/v1/auth/logout",
            headers={"Authorization": f"Bearer {web_new['access_token']}"},
        )
        assert logout_no_body.status_code == 200
        assert logout_no_body.json() == {"status": "logged_out", "revoked_all": False}

        logout_empty_json = client.post(
            "/api/v1/auth/logout",
            json={},
            headers={"Authorization": f"Bearer {web_new['access_token']}"},
        )
        assert logout_empty_json.status_code == 200
        assert logout_empty_json.json() == {"status": "logged_out", "revoked_all": False}

        assert (
            client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {mobile_new['access_token']}"},
            ).status_code
            == 200
        )

        # Logout with revoke_all=True increments token_version and invalidates ALL old tokens
        logout_all = client.post(
            "/api/v1/auth/logout",
            json={"revoke_all": True},
            headers={"Authorization": f"Bearer {web_new['access_token']}"},
        )
        assert logout_all.status_code == 200
        assert logout_all.json() == {"status": "logged_out", "revoked_all": True}

        for old_access in (web_login["access_token"], web_new["access_token"], mobile_new["access_token"]):
            r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {old_access}"})
            assert r.status_code == 401

        for old_refresh in (web_login["refresh_token"], web_new["refresh_token"], mobile_new["refresh_token"]):
            r = client.post("/api/v1/auth/refresh", json={"refresh_token": old_refresh})
            assert r.status_code == 401

        # Fresh login after revoke_all issues token_version=2 and works cleanly
        relogin = client.post(
            "/api/v1/auth/login",
            json={"email": "multi@example.com", "password": "MultiDevicePassword1!"},
        )
        assert relogin.status_code == 200
        assert (
            client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {relogin.json()['access_token']}"},
            ).status_code
            == 200
        )


class TestRoleDependenciesAndAdminSeeder:
    def test_require_admin_dependency_blocks_user_and_allows_admin(self, client, db_session):
        from app.modules.auth.dependencies import require_admin
        from main import app

        probe_router = APIRouter()

        @probe_router.get("/api/v1/_test_admin_probe")
        def _admin_probe(admin_user: User = Depends(require_admin)):
            return {"admin_id": admin_user.id, "role": admin_user.role}

        app.include_router(probe_router)
        try:
            user_tokens = _register_sample_user(client, email="normal_user@example.com").json()
            forbidden = client.get(
                "/api/v1/_test_admin_probe",
                headers={"Authorization": f"Bearer {user_tokens['access_token']}"},
            )
            assert forbidden.status_code == 403

            admin_tokens = _register_sample_user(client, email="super_admin@example.com", phone="0901234568").json()
            admin_row = db_session.query(User).filter(User.email == "super_admin@example.com").first()
            admin_row.role = "ADMIN"
            db_session.commit()

            # Re-login to obtain access token with role=ADMIN
            admin_login = client.post(
                "/api/v1/_test_admin_probe" if False else "/api/v1/auth/login",
                json={"email": "super_admin@example.com", "password": "NongTrai2026!"},
            ).json()
            allowed = client.get(
                "/api/v1/_test_admin_probe",
                headers={"Authorization": f"Bearer {admin_login['access_token']}"},
            )
            assert allowed.status_code == 200
            assert allowed.json()["role"] == "ADMIN"
        finally:
            app.router.routes[:] = [
                route for route in app.router.routes if getattr(route, "path", "") != "/api/v1/_test_admin_probe"
            ]

    def test_seed_default_admin_is_idempotent_and_preserves_existing_password(self, db_session, monkeypatch):
        from app.modules.auth.service import seed_default_admin

        # 1. Empty env config -> no-op
        monkeypatch.setattr(settings, "ADMIN_SEED_EMAIL", "")
        monkeypatch.setattr(settings, "ADMIN_SEED_PASSWORD", "")
        assert seed_default_admin(db_session) is None
        assert db_session.query(User).count() == 0

        # 2. First run with valid seed env -> creates ADMIN
        monkeypatch.setattr(settings, "ADMIN_SEED_EMAIL", "Admin.Root@SmartSoil.vn")
        monkeypatch.setattr(settings, "ADMIN_SEED_PASSWORD", "InitialAdminSecret#2026")
        monkeypatch.setattr(settings, "ADMIN_SEED_FULL_NAME", "Quản trị viên Hệ thống")

        seeded_1 = seed_default_admin(db_session)
        assert seeded_1 is not None
        assert seeded_1.email == "admin.root@smartsoil.vn"
        assert seeded_1.role == "SUPER_ADMIN"
        assert seeded_1.account_status == "ACTIVE"
        assert seeded_1.is_active is True
        assert security.verify_password("InitialAdminSecret#2026", seeded_1.password_hash) is True
        assert db_session.query(User).count() == 1

        # Simulate admin changing their password later; re-running seed must NOT overwrite it
        custom_hash = security.hash_password("UpdatedAdminPassword#999")
        seeded_1.password_hash = custom_hash
        db_session.commit()

        seeded_2 = seed_default_admin(db_session)
        assert seeded_2 is not None
        assert seeded_2.id == seeded_1.id
        assert db_session.query(User).count() == 1
        assert seeded_2.password_hash == custom_hash
        assert security.verify_password("UpdatedAdminPassword#999", seeded_2.password_hash) is True

        # Demote/deactivate and verify seed_default_admin restores ADMIN & active without resetting password
        seeded_2.role = "USER"
        seeded_2.is_active = False
        db_session.commit()

        seeded_3 = seed_default_admin(db_session)
        assert seeded_3 is not None
        assert seeded_3.role == "SUPER_ADMIN"
        assert seeded_3.account_status == "ACTIVE"
        assert seeded_3.is_active is True
        assert seeded_3.password_hash == custom_hash

