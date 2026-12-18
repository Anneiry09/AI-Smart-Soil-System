from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import threading

from fastapi import HTTPException
import pytest
from sqlalchemy.orm import sessionmaker

from app.modules.auth.models import DeviceOwnershipLog, User
from app.modules.farms.models import Device, DeviceWifiCommand, Farm, Zone
from app.modules.telemetry.models import SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession

CONFLICT_DETAIL = (
    "Thiết bị đang được liên kết với tài khoản khác. Chủ sở hữu hiện tại cần hủy kết nối trước."
)


def _register_user(
    client,
    email: str,
    password: str = "NongTrai2026!",
    full_name: str = "Nông Dân Test",
    phone: str | None = None,
) -> dict:
    payload = {
        "email": email,
        "password": password,
        "full_name": full_name,
    }
    if phone is not None:
        payload["phone"] = phone
    resp = client.post("/api/v1/auth/register", json=payload)
    assert resp.status_code == 201, resp.text
    otp_code = client.captured_otps[-1]["code"]
    verify_resp = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": email.strip().lower(), "code": otp_code, "channel": "email"},
    )
    assert verify_resp.status_code == 200, verify_resp.text
    return verify_resp.json()


def _auth_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


def _seed_device(
    db_session,
    device_id: str = "ESP32_SOIL_01",
    claim_code: str = "NT-8492K7",
    is_active: bool = True,
    last_seen_at: datetime | None = None,
) -> Device:
    device = Device(
        device_id=device_id,
        name=f"Node {device_id}",
        claim_code=claim_code,
        is_active=is_active,
        is_measuring=False,
        control_epoch=1,
        last_seen_at=last_seen_at,
    )
    db_session.add(device)
    db_session.commit()
    db_session.refresh(device)
    return device


class TestDeviceEndpointsAuthAndValidation:
    def test_unauthenticated_access_returns_401(self, client):
        assert client.get("/api/v1/devices/my").status_code == 401
        assert (
            client.post("/api/v1/devices/claim", json={"claim_code": "NT-8492K7"}).status_code
            == 401
        )
        assert client.post("/api/v1/devices/ESP32_SOIL_01/unbind").status_code == 401

    def test_wrong_claim_code_returns_uniform_403_whether_unclaimed_or_claimed(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="user_a@example.com", full_name="Chủ Vườn A")
        user_b = _register_user(client, email="user_b@example.com", full_name="Chủ Vườn B")

        # 1. Unclaimed device with wrong claim_code (both code-only and with explicit device_id) -> 403
        r1 = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-WRONGC"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert r1.status_code == 403

        r2 = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "NT-WRONGC"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert r2.status_code == 403

        # Non-existent device_id with wrong code also returns uniform 403 (anti-enumeration)
        r_unknown = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_GHOST_99", "claim_code": "NT-WRONGC"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert r_unknown.status_code == 403
        assert r_unknown.json()["detail"] == r2.json()["detail"]

        # Non-ASCII / malformed claim code does not crash hmac.compare_digest and returns 403
        r_unicode = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "MÃ-ĐẤT-SAI"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert r_unicode.status_code == 403

        # 2. Claimed by User A; User B probing with wrong claim_code MUST still get 403 (NOT 409!)
        claim_ok = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "NT-8492K7"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert claim_ok.status_code == 200

        probe_b = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "NT-WRONGC"},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert probe_b.status_code == 403
        assert probe_b.json()["detail"] == r2.json()["detail"]

    def test_inactive_device_cannot_be_claimed(self, client, db_session):
        _seed_device(
            db_session,
            device_id="ESP32_DISABLED_01",
            claim_code="NT-7788K9",
            is_active=False,
        )
        user_a = _register_user(client, email="inactive_claim@example.com")

        resp = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_DISABLED_01", "claim_code": "NT-7788K9"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert resp.status_code == 403
        assert "vô hiệu hóa" in resp.json()["detail"].lower()


class TestClaimFormatsIdempotencyAndConflictPrivacy:
    def test_claim_via_code_only_explicit_device_and_qr_uri_plus_idempotent_reclaim(
        self, client, db_session
    ):
        now = datetime.now(timezone.utc)
        _seed_device(
            db_session,
            device_id="ESP32_SOIL_01",
            claim_code="NT-8492K7",
            last_seen_at=now - timedelta(seconds=3),
        )
        _seed_device(
            db_session,
            device_id="ESP32_SOIL_02",
            claim_code="NT-3344M5",
            last_seen_at=now - timedelta(seconds=60),
        )
        _seed_device(
            db_session,
            device_id="ESP32_SOIL_03",
            claim_code="NT-5566P7",
            last_seen_at=None,
        )

        user_a = _register_user(client, email="multi_claim@example.com")
        headers = _auth_headers(user_a["access_token"])

        # 1. Claim via lowercase spaced claim_code only ("nt 8492k7")
        c1 = client.post("/api/v1/devices/claim", json={"claim_code": "nt 8492k7"}, headers=headers)
        assert c1.status_code == 200, c1.text
        b1 = c1.json()
        assert b1["device_id"] == "ESP32_SOIL_01"
        assert b1["is_online"] is True
        assert b1["claimed_at"] is not None
        for forbidden_key in ("claim_code", "api_key_hash", "plain_api_key", "password", "wifi_status"):
            assert forbidden_key not in b1

        # Idempotent re-claim by same owner -> 200 OK and still only 1 CLAIMED log
        c1_repeat = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "8492k7"},
            headers=headers,
        )
        assert c1_repeat.status_code == 200
        logs_01 = (
            db_session.query(DeviceOwnershipLog)
            .filter(
                DeviceOwnershipLog.device_id == "ESP32_SOIL_01",
                DeviceOwnershipLog.action == "CLAIMED",
            )
            .all()
        )
        assert len(logs_01) == 1
        assert logs_01[0].user_id == user_a["user"]["id"]
        assert logs_01[0].performed_by_user_id == user_a["user"]["id"]

        # 2. Claim via explicit device_id + claim_code
        c2 = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_02", "claim_code": "NT-3344M5"},
            headers=headers,
        )
        assert c2.status_code == 200
        assert c2.json()["device_id"] == "ESP32_SOIL_02"
        assert c2.json()["is_online"] is False

        # 3. Claim via full pasted QR URI
        qr_uri = "smartsoil://claim?device_id=ESP32_SOIL_03&claim_code=NT-5566P7"
        c3 = client.post("/api/v1/devices/claim", json={"claim_code": qr_uri}, headers=headers)
        assert c3.status_code == 200
        assert c3.json()["device_id"] == "ESP32_SOIL_03"

        # Mismatched explicit device_id vs QR URI device_id -> 400
        mismatch = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": qr_uri},
            headers=headers,
        )
        assert mismatch.status_code == 400

        # Empty / missing claim_code inside QR URI -> 400
        bad_qr = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "smartsoil://claim?device_id=ESP32_SOIL_03"},
            headers=headers,
        )
        assert bad_qr.status_code == 400

    def test_claim_conflict_returns_409_with_exact_vietnamese_message_and_zero_pii_leak(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(
            client,
            email="secret.owner.a@example.com",
            full_name="Trần Bí Mật A",
            phone="0988777666",
        )
        user_b = _register_user(
            client,
            email="borrower.b@example.com",
            full_name="Lê Người Mượn B",
            phone="0911222333",
        )

        ok = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert ok.status_code == 200

        conflict = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "NT-8492K7"},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert conflict.status_code == 409
        assert conflict.json()["detail"] == CONFLICT_DETAIL

        raw_text = conflict.text
        assert "secret.owner.a@example.com" not in raw_text
        assert "Trần Bí Mật A" not in raw_text
        assert "0988777666" not in raw_text
        assert str(user_a["user"]["id"]) not in raw_text or conflict.json() == {
            "detail": CONFLICT_DETAIL
        }
        assert conflict.json() == {"detail": CONFLICT_DETAIL}


class TestMultiThreadClaimRaceCondition:
    def test_four_concurrent_users_claiming_same_device_on_postgresql(
        self, client, test_engine, db_session
    ):
        """
        Kiểm thử đua tranh đa luồng thật trên PostgreSQL (smart_soil_test):
        4 tài khoản khác nhau cùng vượt Barrier(4) và gọi claim đồng thời.
        Đúng 1 tài khoản nhận 200 OK, 3 tài khoản nhận 409 Conflict, và chỉ có đúng 1 log CLAIMED.
        """
        _seed_device(db_session, device_id="ESP32_RACE_HTTP", claim_code="NT-RACE99")
        users = [
            _register_user(
                client,
                email=f"racer_http_{idx}@example.com",
                full_name=f"Racer HTTP {idx}",
            )
            for idx in range(4)
        ]
        db_session.commit()

        barrier = threading.Barrier(4)

        def _http_claim_worker(u: dict) -> tuple[int, dict]:
            barrier.wait(timeout=10)
            resp = client.post(
                "/api/v1/devices/claim",
                json={"device_id": "ESP32_RACE_HTTP", "claim_code": "NT-RACE99"},
                headers=_auth_headers(u["access_token"]),
            )
            return resp.status_code, resp.json()

        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(pool.map(_http_claim_worker, users))

        statuses = sorted(code for code, _ in results)
        assert statuses == [200, 409, 409, 409], results
        for code, body in results:
            if code == 409:
                assert body == {"detail": CONFLICT_DETAIL}

        db_session.expire_all()
        logs = (
            db_session.query(DeviceOwnershipLog)
            .filter(
                DeviceOwnershipLog.device_id == "ESP32_RACE_HTTP",
                DeviceOwnershipLog.action == "CLAIMED",
            )
            .all()
        )
        assert len(logs) == 1
        claimed_dev = (
            db_session.query(Device).filter(Device.device_id == "ESP32_RACE_HTTP").first()
        )
        assert claimed_dev is not None
        assert claimed_dev.owner_user_id == logs[0].user_id

        # Second round: direct service-level race across 4 independent SQLAlchemy sessions
        from app.modules.devices.service import claim_device_for_user

        _seed_device(db_session, device_id="ESP32_RACE_SVC", claim_code="NT-SVC888")
        user_ids = [u["user"]["id"] for u in users]
        SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)
        svc_barrier = threading.Barrier(4)

        def _service_claim_worker(uid: int) -> int:
            local_db = SessionFactory()
            try:
                actor = local_db.query(User).filter(User.id == uid).first()
                assert actor is not None
                svc_barrier.wait(timeout=10)
                try:
                    claim_device_for_user(
                        local_db,
                        user=actor,
                        claim_code="NT-SVC888",
                        device_id="ESP32_RACE_SVC",
                    )
                    return 200
                except HTTPException as exc:
                    assert exc.detail == CONFLICT_DETAIL
                    return exc.status_code
            finally:
                local_db.close()

        with ThreadPoolExecutor(max_workers=4) as pool:
            svc_statuses = sorted(pool.map(_service_claim_worker, user_ids))

        assert svc_statuses == [200, 409, 409, 409]
        db_session.expire_all()
        svc_logs = (
            db_session.query(DeviceOwnershipLog)
            .filter(
                DeviceOwnershipLog.device_id == "ESP32_RACE_SVC",
                DeviceOwnershipLog.action == "CLAIMED",
            )
            .all()
        )
        assert len(svc_logs) == 1


class TestSafeUnbindAndMyDevicesUxStates:
    def test_non_owner_cannot_unbind_and_active_owner_unbind_cleans_all_runtime_state(
        self, client, db_session
    ):
        now = datetime.now(timezone.utc)
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="owner_unbind@example.com")
        user_b = _register_user(client, email="other_unbind@example.com")
        uid_a = user_a["user"]["id"]

        # User A claims device
        claim_resp = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert claim_resp.status_code == 200

        # Unknown device -> 404
        not_found = client.post(
            "/api/v1/devices/NO_SUCH_DEVICE/unbind",
            headers=_auth_headers(user_a["access_token"]),
        )
        assert not_found.status_code == 404

        # Set up active farm/zone, active measurement state, SoilBatch COLLECTING,
        # active MeasurementSession, and pending DeviceWifiCommand with secret password
        farm = Farm(owner_user_id=uid_a, name="Vườn Sầu Riêng A")
        db_session.add(farm)
        db_session.flush()
        zone = Zone(farm_id=farm.id, name="Lô A1")
        db_session.add(zone)
        db_session.flush()

        dev = db_session.query(Device).filter(Device.device_id == "ESP32_SOIL_01").first()
        assert dev is not None
        initial_epoch = int(dev.control_epoch or 1)
        dev.zone_id = zone.id
        dev.is_measuring = True
        dev.target_sample_count = 10
        dev.collected_in_batch = 4
        dev.current_location = {"latitude": 10.77, "longitude": 106.69}
        dev.is_field_soil = False
        dev.current_environment_type = "tap_water"
        dev.current_environment_label = "Nước máy"

        session_obj = MeasurementSession(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            session_name="Phiên đang chạy",
            environment_type="tap_water",
            is_field_soil=False,
            is_active=True,
        )
        db_session.add(session_obj)
        db_session.flush()

        batch_obj = SoilBatch(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            control_epoch=initial_epoch,
            batch_seq=0,
            mode="SINGLE_BATCH",
            zone_id=zone.id,
            session_id=session_obj.id,
            sample_status="COLLECTING",
            location_status="PENDING_GPS",
        )
        wifi_cmd = DeviceWifiCommand(
            device_id="ESP32_SOIL_01",
            action="switch",
            ssid="NhaVuon_WiFi",
            password="SecretWifi123",
            confirm_disconnect=True,
            status="pending",
            expires_at=now + timedelta(minutes=10),
        )
        db_session.add_all([batch_obj, wifi_cmd])
        db_session.commit()

        # Non-owner User B attempting unbind -> 403 Forbidden
        forbidden_unbind = client.post(
            "/api/v1/devices/ESP32_SOIL_01/unbind",
            headers=_auth_headers(user_b["access_token"]),
        )
        assert forbidden_unbind.status_code == 403

        # Owner User A unbinds -> 200 OK
        unbind_resp = client.post(
            "/api/v1/devices/ESP32_SOIL_01/unbind",
            headers=_auth_headers(user_a["access_token"]),
        )
        assert unbind_resp.status_code == 200, unbind_resp.text
        ub_body = unbind_resp.json()
        assert ub_body["status"] == "unbound"
        assert ub_body["device_id"] == "ESP32_SOIL_01"
        assert isinstance(ub_body["message"], str) and len(ub_body["message"]) > 0

        db_session.expire_all()
        refreshed_dev = db_session.query(Device).filter(Device.device_id == "ESP32_SOIL_01").first()
        assert refreshed_dev is not None
        assert refreshed_dev.owner_user_id is None
        assert refreshed_dev.zone_id is None
        assert refreshed_dev.claimed_at is None
        assert refreshed_dev.is_measuring is False
        assert refreshed_dev.target_sample_count is None
        assert refreshed_dev.collected_in_batch == 0
        assert refreshed_dev.current_location is None
        assert refreshed_dev.control_epoch == initial_epoch + 1
        assert refreshed_dev.is_field_soil is True
        assert refreshed_dev.current_environment_type == "field_production"
        assert refreshed_dev.current_environment_label == "Đất trồng thực tế"

        refreshed_batch = db_session.query(SoilBatch).filter(SoilBatch.id == batch_obj.id).first()
        assert refreshed_batch is not None
        assert refreshed_batch.sample_status == "ABORTED"

        refreshed_sess = (
            db_session.query(MeasurementSession)
            .filter(MeasurementSession.id == session_obj.id)
            .first()
        )
        assert refreshed_sess is not None
        assert refreshed_sess.is_active is False
        assert refreshed_sess.ended_at is not None

        refreshed_wifi = (
            db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == wifi_cmd.id).first()
        )
        assert refreshed_wifi is not None
        assert refreshed_wifi.status == "expired"
        assert refreshed_wifi.password is None
        assert refreshed_wifi.error_code == "device_unbound"

        unbind_logs = (
            db_session.query(DeviceOwnershipLog)
            .filter(
                DeviceOwnershipLog.device_id == "ESP32_SOIL_01",
                DeviceOwnershipLog.action == "UNBOUND",
            )
            .all()
        )
        assert len(unbind_logs) == 1
        assert unbind_logs[0].user_id == uid_a
        assert unbind_logs[0].performed_by_user_id == uid_a

        # User B can immediately claim the unbound device -> 200 OK
        reclaim_b = client.post(
            "/api/v1/devices/claim",
            json={"device_id": "ESP32_SOIL_01", "claim_code": "NT-8492K7"},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert reclaim_b.status_code == 200
        assert reclaim_b.json()["device_id"] == "ESP32_SOIL_01"

    def test_get_my_devices_reflects_all_three_ux_states(self, client, db_session):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="ux_states@example.com")
        uid_a = user_a["user"]["id"]
        headers = _auth_headers(user_a["access_token"])

        # UX State 1: Brand-new user, never owned & no history
        s1 = client.get("/api/v1/devices/my", headers=headers)
        assert s1.status_code == 200
        assert s1.json() == {
            "devices": [],
            "has_historical_data": False,
            "historical_farm_count": 0,
            "historical_record_count": 0,
        }

        # Note: non-field test records (is_field_soil=False) do NOT count toward USER historical_record_count
        db_session.add(
            TelemetryRecord(
                device_id="ESP32_SOIL_01",
                owner_user_id=uid_a,
                moisture=50.0,
                temperature=28.0,
                ec=300.0,
                ph=6.5,
                is_field_soil=False,
            )
        )
        db_session.commit()
        s1_after_test_rec = client.get("/api/v1/devices/my", headers=headers).json()
        assert s1_after_test_rec["historical_record_count"] == 0
        assert s1_after_test_rec["has_historical_data"] is False

        # UX State 2: Currently owning a claimed device + measured field records & farm
        claim_r = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=headers,
        )
        assert claim_r.status_code == 200

        db_session.add(Farm(owner_user_id=uid_a, name="Nông Trại Cà Phê"))
        db_session.add(
            TelemetryRecord(
                device_id="ESP32_SOIL_01",
                owner_user_id=uid_a,
                moisture=42.5,
                temperature=27.2,
                ec=450.0,
                ph=6.4,
                is_field_soil=True,
            )
        )
        db_session.commit()

        s2 = client.get("/api/v1/devices/my", headers=headers)
        assert s2.status_code == 200
        b2 = s2.json()
        assert len(b2["devices"]) == 1
        assert b2["devices"][0]["device_id"] == "ESP32_SOIL_01"
        assert "claim_code" not in b2["devices"][0]
        assert "api_key_hash" not in b2["devices"][0]
        assert b2["has_historical_data"] is True
        assert b2["historical_farm_count"] == 1
        assert b2["historical_record_count"] == 1

        # UX State 3: Unbound device after measuring -> devices=[], has_historical_data=True
        ub = client.post("/api/v1/devices/ESP32_SOIL_01/unbind", headers=headers)
        assert ub.status_code == 200

        s3 = client.get("/api/v1/devices/my", headers=headers)
        assert s3.status_code == 200
        assert s3.json() == {
            "devices": [],
            "has_historical_data": True,
            "historical_farm_count": 1,
            "historical_record_count": 1,
        }
