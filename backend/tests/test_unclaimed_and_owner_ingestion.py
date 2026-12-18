from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.security import generate_device_api_key, hash_api_key
from app.modules.farms.models import Device, DeviceWifiCommand, Farm, Zone
from app.modules.recommendations.service import (
    compute_ai_evaluation_for_device,
    resolve_farm_coords,
)
from app.modules.soil_ai.models import AIEvaluation
from app.modules.soil_ai.weather_service import DEFAULT_LATITUDE, DEFAULT_LONGITUDE
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession


def _register_user(
    client,
    email: str,
    password: str = "NongTrai2026!",
    full_name: str = "Nông Dân Test",
) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
        },
    )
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
    api_key_hash: str | None = None,
    owner_user_id: int | None = None,
    last_seen_at: datetime | None = None,
) -> Device:
    device = Device(
        device_id=device_id,
        name=f"Node {device_id}",
        claim_code=claim_code,
        is_active=is_active,
        api_key_hash=api_key_hash,
        owner_user_id=owner_user_id,
        is_measuring=False,
        control_epoch=1,
        last_seen_at=last_seen_at,
        calibration_config={},
    )
    db_session.add(device)
    db_session.commit()
    db_session.refresh(device)
    return device


def _valid_raw_payload(
    device_id: str = "ESP32_SOIL_01",
    moisture: float = 55.0,
    temperature: float = 27.5,
    ec: float = 650.0,
    ph: float = 6.5,
    control_epoch: int | None = None,
    sample_seq: int | None = 1,
    age_ms: int = 120,
) -> dict:
    payload = {
        "device_id": device_id,
        "moisture": moisture,
        "temperature": temperature,
        "ec": ec,
        "ph": ph,
        "nitrogen": 110.0,
        "phosphorus": 45.0,
        "potassium": 150.0,
        "age_ms": age_ms,
    }
    if control_epoch is not None:
        payload["control_epoch"] = control_epoch
    if sample_seq is not None:
        payload["sample_seq"] = sample_seq
    return payload


def _valid_telemetry_payload(
    device_id: str = "ESP32_SOIL_01",
    moisture: float = 55.0,
    ph: float = 6.5,
) -> dict:
    return {
        "device_id": device_id,
        "moisture": moisture,
        "temperature": 27.5,
        "ec": 650.0,
        "ph": ph,
        "nitrogen": 110.0,
        "phosphorus": 45.0,
        "potassium": 150.0,
    }


class TestNoAutoProvisionAndSmartDeviceKeyGuard:
    def test_unknown_unregistered_device_is_rejected_and_never_auto_created(
        self, client, db_session, monkeypatch
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        initial_count = db_session.query(Device).count()
        assert initial_count == 1

        # 1. ENFORCE_DEVICE_KEY = False -> 404 Not Found on all hardware & control endpoints
        monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", False)

        r_tel = client.post("/api/v1/telemetry/", json=_valid_telemetry_payload("ESP32_ROGUE_99"))
        assert r_tel.status_code == 404

        r_raw = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw_payload("ESP32_ROGUE_99", sample_seq=1),
        )
        assert r_raw.status_code == 404

        r_hb = client.get("/api/v1/farms/devices/ESP32_ROGUE_99/control?heartbeat=true")
        assert r_hb.status_code == 404

        r_wifi_sync = client.post(
            "/api/v1/farms/devices/ESP32_ROGUE_99/wifi/sync",
            json={"connected_ssid": "FarmWiFi", "rssi": -55, "saved_networks": []},
        )
        assert r_wifi_sync.status_code == 404

        r_wifi_ack = client.post(
            "/api/v1/farms/devices/ESP32_ROGUE_99/wifi/commands/1/ack",
            json={"success": True},
        )
        assert r_wifi_ack.status_code == 404

        probe_user = _register_user(client, email="rogue_probe_user@example.com")
        probe_headers = _auth_headers(probe_user["access_token"])

        r_ctrl_cmd = client.post(
            "/api/v1/farms/devices/ESP32_ROGUE_99/control",
            json={"action": "start_batch", "target_sample_count": 10},
            headers=probe_headers,
        )
        assert r_ctrl_cmd.status_code == 404

        r_wifi_enqueue = client.post(
            "/api/v1/farms/devices/ESP32_ROGUE_99/wifi/commands",
            json={"action": "add", "ssid": "TestSSID", "password": "Password123"},
            headers=probe_headers,
        )
        assert r_wifi_enqueue.status_code == 404

        # 2. ENFORCE_DEVICE_KEY = True -> 401 when missing X-Device-Key, 403 when wrong X-Device-Key
        monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)

        for method, url, body in [
            ("POST", "/api/v1/telemetry/", _valid_telemetry_payload("ESP32_ROGUE_99")),
            ("POST", "/api/v1/telemetry/raw", _valid_raw_payload("ESP32_ROGUE_99", sample_seq=1)),
            ("GET", "/api/v1/farms/devices/ESP32_ROGUE_99/control?heartbeat=true", None),
            (
                "POST",
                "/api/v1/farms/devices/ESP32_ROGUE_99/wifi/sync",
                {"connected_ssid": "FarmWiFi", "rssi": -55, "saved_networks": []},
            ),
        ]:
            resp_no_key = client.request(method, url, json=body)
            assert resp_no_key.status_code == 401, (url, resp_no_key.text)

            resp_bad_key = client.request(
                method, url, json=body, headers={"X-Device-Key": "ss_dev_fake_rogue_key"}
            )
            assert resp_bad_key.status_code == 403, (url, resp_bad_key.text)

        db_session.expire_all()
        assert db_session.query(Device).count() == initial_count

    def test_device_with_api_key_hash_enforces_header_even_when_global_flag_false_and_legacy_device_works(
        self, client, db_session, monkeypatch
    ):
        monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", False)
        user_a = _register_user(client, email="hw_key_owner@example.com")
        uid_a = user_a["user"]["id"]

        plain_key = generate_device_api_key()
        _seed_device(
            db_session,
            device_id="ESP32_KEYED_01",
            claim_code="NT-KEY111",
            api_key_hash=hash_api_key(plain_key),
            owner_user_id=uid_a,
        )
        _seed_device(
            db_session,
            device_id="ESP32_SOIL_01",
            claim_code="NT-LEG222",
            api_key_hash=None,
            owner_user_id=uid_a,
        )
        _seed_device(
            db_session,
            device_id="ESP32_INACTIVE_01",
            claim_code="NT-OFF333",
            is_active=False,
            owner_user_id=uid_a,
        )

        # Keyed device without X-Device-Key -> 401 even when ENFORCE_DEVICE_KEY=False
        assert (
            client.post("/api/v1/telemetry/", json=_valid_telemetry_payload("ESP32_KEYED_01")).status_code
            == 401
        )
        assert (
            client.post("/api/v1/telemetry/raw", json=_valid_raw_payload("ESP32_KEYED_01")).status_code
            == 401
        )
        assert (
            client.get("/api/v1/farms/devices/ESP32_KEYED_01/control?heartbeat=true").status_code
            == 401
        )

        # Keyed device with wrong X-Device-Key -> 403
        bad_headers = {"X-Device-Key": "ss_dev_wrong_key_value"}
        assert (
            client.post(
                "/api/v1/telemetry/",
                json=_valid_telemetry_payload("ESP32_KEYED_01"),
                headers=bad_headers,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/telemetry/raw",
                json=_valid_raw_payload("ESP32_KEYED_01"),
                headers=bad_headers,
            ).status_code
            == 403
        )

        # Keyed device with valid X-Device-Key -> 201 / 200
        good_headers = {"X-Device-Key": plain_key}
        ok_tel = client.post(
            "/api/v1/telemetry/",
            json=_valid_telemetry_payload("ESP32_KEYED_01"),
            headers=good_headers,
        )
        assert ok_tel.status_code == 201
        ok_hb = client.get(
            "/api/v1/farms/devices/ESP32_KEYED_01/control?heartbeat=true",
            headers=good_headers,
        )
        assert ok_hb.status_code == 200

        # Legacy device WITHOUT api_key_hash works without header when ENFORCE_DEVICE_KEY=False
        leg_tel = client.post(
            "/api/v1/telemetry/",
            json=_valid_telemetry_payload("ESP32_SOIL_01"),
        )
        assert leg_tel.status_code == 201
        leg_hb = client.get("/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=true")
        assert leg_hb.status_code == 200

        # Inactive device rejected with 403 on both hardware and control endpoints
        assert (
            client.post(
                "/api/v1/telemetry/",
                json=_valid_telemetry_payload("ESP32_INACTIVE_01"),
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/farms/devices/ESP32_INACTIVE_01/control",
                json={"action": "start_batch", "target_sample_count": 10},
                headers=_auth_headers(user_a["access_token"]),
            ).status_code
            == 403
        )


class TestUnclaimedDeviceSafeIgnore:
    def test_unclaimed_device_updates_last_seen_pops_ring_buffer_and_writes_zero_records(
        self, client, db_session
    ):
        now = datetime.now(timezone.utc)
        old_seen = now - timedelta(minutes=10)
        dev = _seed_device(
            db_session,
            device_id="ESP32_SOIL_01",
            claim_code="NT-8492K7",
            owner_user_id=None,
            last_seen_at=old_seen,
        )
        # Even if DB somehow had residual flags or a pending Wi-Fi command while unclaimed:
        dev.is_measuring = True
        dev.control_epoch = 4
        wifi_cmd = DeviceWifiCommand(
            device_id="ESP32_SOIL_01",
            action="add",
            ssid="ResidualSSID",
            password="Password1234",
            status="pending",
            expires_at=now + timedelta(minutes=5),
        )
        db_session.add(wifi_cmd)
        db_session.commit()

        # 1. POST /api/v1/telemetry/ -> 200 OK, unclaimed_ignored, record_id=None, 0 DB rows
        r_tel = client.post(
            "/api/v1/telemetry/",
            json=_valid_telemetry_payload("ESP32_SOIL_01"),
        )
        assert r_tel.status_code == 200, r_tel.text
        b_tel = r_tel.json()
        assert b_tel["status"] == "unclaimed_ignored"
        assert b_tel["record_id"] is None
        assert b_tel["device_id"] == "ESP32_SOIL_01"

        # 2. POST /api/v1/telemetry/raw (sample_seq=3) -> 200 OK, unclaimed_ignored, accepted_seq=3
        r_raw = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw_payload("ESP32_SOIL_01", control_epoch=4, sample_seq=3),
        )
        assert r_raw.status_code == 200, r_raw.text
        b_raw = r_raw.json()
        assert b_raw["status"] == "unclaimed_ignored"
        assert b_raw["raw_record_id"] is None
        assert b_raw["accepted_seq"] == 3
        assert b_raw["should_measure"] is False
        assert b_raw["control_epoch"] == 4
        assert b_raw["batch_status"] == "IGNORED"
        assert b_raw["batch_id"] is None
        assert b_raw["batch_seq"] is None

        # 3. GET /api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=true
        # Rewind last_seen_at past throttle window to verify heartbeat updates last_seen_at
        dev_mid = db_session.query(Device).filter(Device.device_id == "ESP32_SOIL_01").first()
        assert dev_mid is not None and dev_mid.last_seen_at > old_seen
        rewound = datetime.now(timezone.utc) - timedelta(seconds=30)
        dev_mid.last_seen_at = rewound
        db_session.commit()

        r_hb = client.get("/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=true")
        assert r_hb.status_code == 200, r_hb.text
        b_hb = r_hb.json()
        assert b_hb["is_measuring"] is False
        assert b_hb["mode"] == "OFF"
        assert b_hb["pending_wifi_command"] is None
        assert "active_batch_id" not in b_hb
        assert "is_online" not in b_hb

        db_session.expire_all()
        refreshed_dev = db_session.query(Device).filter(Device.device_id == "ESP32_SOIL_01").first()
        assert refreshed_dev is not None
        assert refreshed_dev.last_seen_at > rewound

        # Pending Wi-Fi command must NOT have been claimed to 'in_progress' while unclaimed
        refreshed_wifi = (
            db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == wifi_cmd.id).first()
        )
        assert refreshed_wifi is not None
        assert refreshed_wifi.status == "pending"

        assert db_session.query(RawTelemetryRecord).count() == 0
        assert db_session.query(SoilBatch).count() == 0
        assert db_session.query(TelemetryRecord).count() == 0
        assert db_session.query(AIEvaluation).count() == 0


class TestStaleRingBufferCrossOwnerProtection:
    def test_stale_ring_buffer_packets_from_previous_owner_never_leak_into_new_owner(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="owner_a_ring@example.com")
        user_b = _register_user(client, email="owner_b_ring@example.com")
        uid_a = user_a["user"]["id"]
        uid_b = user_b["user"]["id"]

        # User A claims device and starts batch -> epoch E_A
        c_a = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert c_a.status_code == 200

        start_a = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={"action": "start_batch", "target_sample_count": 10},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert start_a.status_code == 200
        epoch_a = start_a.json()["control_epoch"]
        batch_a_id = start_a.json()["active_batch_id"]
        assert batch_a_id is not None

        # ESP32 sends 3 raw samples under User A
        for seq in (1, 2, 3):
            r = client.post(
                "/api/v1/telemetry/raw",
                json=_valid_raw_payload(
                    "ESP32_SOIL_01", moisture=72.0, ph=6.8, control_epoch=epoch_a, sample_seq=seq
                ),
            )
            assert r.status_code == 201
            assert r.json()["accepted_seq"] == seq

        # User A unbinds and User B immediately claims the device (still paused!)
        ub = client.post(
            "/api/v1/devices/ESP32_SOIL_01/unbind",
            headers=_auth_headers(user_a["access_token"]),
        )
        assert ub.status_code == 200

        c_b = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert c_b.status_code == 200

        # Case 1: While B is still paused (is_measuring=False), ESP32 flushes delayed sample_seq=4 from epoch_a
        stale_1 = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw_payload(
                "ESP32_SOIL_01", moisture=72.0, ph=6.8, control_epoch=epoch_a, sample_seq=4
            ),
        )
        assert stale_1.status_code == 200, stale_1.text
        b_s1 = stale_1.json()
        assert b_s1["status"] == "ignored_batch"
        assert b_s1["accepted_seq"] == 4
        assert b_s1["should_measure"] is False
        assert b_s1["batch_status"] == "IGNORED"
        assert b_s1["batch_id"] is None
        assert b_s1["batch_seq"] is None

        # Also while B is paused, a packet WITHOUT control_epoch (sample_seq=5) arrives -> ignored_paused, 0 rows
        stale_no_epoch = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw_payload(
                "ESP32_SOIL_01", moisture=72.0, ph=6.8, control_epoch=None, sample_seq=5
            ),
        )
        assert stale_no_epoch.status_code == 200, stale_no_epoch.text
        b_sne = stale_no_epoch.json()
        assert b_sne["status"] == "ignored_paused"
        assert b_sne["accepted_seq"] == 5
        assert b_sne["should_measure"] is False
        assert b_sne["batch_id"] is None

        # Case 2: User B starts a brand-new batch (epoch_b, is_measuring=True),
        # and ESP32 still has a delayed packet carrying control_epoch=epoch_a, sample_seq=6
        start_b = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={"action": "start_batch", "target_sample_count": 10},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert start_b.status_code == 200
        epoch_b = start_b.json()["control_epoch"]
        assert epoch_b > epoch_a

        stale_2 = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw_payload(
                "ESP32_SOIL_01", moisture=72.0, ph=6.8, control_epoch=epoch_a, sample_seq=6
            ),
        )
        assert stale_2.status_code == 200, stale_2.text
        b_s2 = stale_2.json()
        assert b_s2["status"] == "ignored_batch"
        assert b_s2["accepted_seq"] == 6
        assert b_s2["should_measure"] is True
        assert b_s2["control_epoch"] == epoch_b
        assert b_s2["batch_status"] == "IGNORED"
        assert b_s2["batch_id"] is None
        assert b_s2["batch_seq"] is None

        db_session.expire_all()
        assert (
            db_session.query(RawTelemetryRecord)
            .filter(RawTelemetryRecord.owner_user_id == uid_b)
            .count()
            == 0
        )
        assert (
            db_session.query(RawTelemetryRecord)
            .filter(RawTelemetryRecord.owner_user_id == uid_a)
            .count()
            == 3
        )


class TestOwnerStampingAndAiMedianIsolation:
    def test_full_owner_stamping_and_ai_five_sample_median_isolation_across_owners(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="farmer_a_ai@example.com")
        user_b = _register_user(client, email="farmer_b_ai@example.com")
        uid_a = user_a["user"]["id"]
        uid_b = user_b["user"]["id"]

        # Create Farm A with distinct coordinates (Lam Dong) & Zone A
        farm_a = Farm(
            owner_user_id=uid_a,
            name="Vườn Cà Phê Đà Lạt A",
            latitude=11.9404,
            longitude=108.4583,
        )
        db_session.add(farm_a)
        db_session.flush()
        zone_a = Zone(farm_id=farm_a.id, name="Lô Đồi A")
        db_session.add(zone_a)
        db_session.commit()

        # User A claims device and completes 3 valid batches (moisture=70.0%, pH=6.8)
        c_a = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert c_a.status_code == 200

        for batch_idx in range(3):
            ctrl = client.post(
                "/api/v1/farms/devices/ESP32_SOIL_01/control",
                json={
                    "action": "start_batch",
                    "target_sample_count": 10,
                    "zone_id": zone_a.id,
                },
                headers=_auth_headers(user_a["access_token"]),
            )
            assert ctrl.status_code == 200
            ep = ctrl.json()["control_epoch"]
            for seq in range(1, 11):
                r = client.post(
                    "/api/v1/telemetry/raw",
                    json=_valid_raw_payload(
                        "ESP32_SOIL_01",
                        moisture=70.0,
                        ph=6.8,
                        control_epoch=ep,
                        sample_seq=seq,
                    ),
                )
                assert r.status_code == 201, r.text
                if seq == 10:
                    assert r.json()["median_record_id"] is not None
                    assert r.json()["batch_status"] == "READY"

        db_session.expire_all()
        raws_a = db_session.query(RawTelemetryRecord).all()
        batches_a = db_session.query(SoilBatch).all()
        tels_a = db_session.query(TelemetryRecord).all()
        evals_a = (
            db_session.query(AIEvaluation)
            .order_by(AIEvaluation.id.asc())
            .all()
        )
        assert len(raws_a) == 30
        assert len(batches_a) == 3
        assert len(tels_a) == 3
        assert len(evals_a) == 3
        assert all(r.owner_user_id == uid_a for r in raws_a)
        assert all(b.owner_user_id == uid_a for b in batches_a)
        assert all(t.owner_user_id == uid_a for t in tels_a)
        assert all(e.owner_user_id == uid_a for e in evals_a)
        assert evals_a[-1].payload_snapshot["sample_count"] == 3
        assert evals_a[-1].payload_snapshot["telemetry"]["moisture"] == 70.0
        assert evals_a[-1].payload_snapshot["telemetry"]["ph"] == 6.8

        # Verify resolve_farm_coords returns User A's farm coordinates for User A
        assert resolve_farm_coords(db_session, "ESP32_SOIL_01", owner_user_id=uid_a) == (
            pytest.approx(11.9404),
            pytest.approx(108.4583),
        )

        # User A unbinds -> User B claims device (User B has NO farm yet)
        ub = client.post(
            "/api/v1/devices/ESP32_SOIL_01/unbind",
            headers=_auth_headers(user_a["access_token"]),
        )
        assert ub.status_code == 200

        c_b = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert c_b.status_code == 200

        # Verify resolve_farm_coords NEVER leaks User A's farm coordinates to User B!
        assert resolve_farm_coords(db_session, "ESP32_SOIL_01", owner_user_id=uid_b) == (
            pytest.approx(DEFAULT_LATITUDE),
            pytest.approx(DEFAULT_LONGITUDE),
        )
        # While User A still resolves User A's own farm coords via historical TelemetryRecord / Farm!
        assert resolve_farm_coords(db_session, "ESP32_SOIL_01", owner_user_id=uid_a) == (
            pytest.approx(11.9404),
            pytest.approx(108.4583),
        )

        # Even if an orphaned active session belonging to User A existed in DB (defensive check),
        # User B's measurement must NOT inherit another user's session:
        ctrl_b = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={"action": "start_batch", "target_sample_count": 10},
            headers=_auth_headers(user_b["access_token"]),
        )
        assert ctrl_b.status_code == 200
        ep_b = ctrl_b.json()["control_epoch"]

        for seq in range(1, 11):
            r_b = client.post(
                "/api/v1/telemetry/raw",
                json=_valid_raw_payload(
                    "ESP32_SOIL_01",
                    moisture=38.0,
                    ph=5.2,
                    control_epoch=ep_b,
                    sample_seq=seq,
                ),
            )
            assert r_b.status_code == 201, r_b.text

        db_session.expire_all()
        raws_b = (
            db_session.query(RawTelemetryRecord)
            .filter(RawTelemetryRecord.owner_user_id == uid_b)
            .all()
        )
        batches_b = (
            db_session.query(SoilBatch)
            .filter(SoilBatch.owner_user_id == uid_b)
            .all()
        )
        tels_b = (
            db_session.query(TelemetryRecord)
            .filter(TelemetryRecord.owner_user_id == uid_b)
            .all()
        )
        evals_b = (
            db_session.query(AIEvaluation)
            .filter(AIEvaluation.owner_user_id == uid_b)
            .all()
        )
        assert len(raws_b) == 10
        assert len(batches_b) == 1
        assert len(tels_b) == 1
        assert len(evals_b) == 1

        snap_b = evals_b[0].payload_snapshot
        assert snap_b["sample_count"] == 1
        assert snap_b["telemetry"]["moisture"] == 38.0
        assert snap_b["telemetry"]["ph"] == 5.2

        # Direct call to compute_ai_evaluation_for_device also isolates User A (3 samples, 70%) vs User B (1 sample, 38%)
        comp_a = compute_ai_evaluation_for_device(db_session, "ESP32_SOIL_01", owner_user_id=uid_a)
        comp_b = compute_ai_evaluation_for_device(db_session, "ESP32_SOIL_01", owner_user_id=uid_b)
        assert comp_a is not None and comp_a["sample_count"] == 3
        assert comp_a["telemetry"]["moisture"] == 70.0
        assert comp_b is not None and comp_b["sample_count"] == 1
        assert comp_b["telemetry"]["moisture"] == 38.0

        # Direct POST /api/v1/telemetry/ under User B also stamps owner_user_id == uid_b and increments B's AI median to 2
        direct_b = client.post(
            "/api/v1/telemetry/",
            json=_valid_telemetry_payload("ESP32_SOIL_01", moisture=40.0, ph=5.4),
        )
        assert direct_b.status_code == 201
        rec_b2_id = direct_b.json()["record_id"]
        db_session.expire_all()
        rec_b2 = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == rec_b2_id).first()
        assert rec_b2 is not None and rec_b2.owner_user_id == uid_b
        eval_b2 = (
            db_session.query(AIEvaluation)
            .filter(AIEvaluation.telemetry_id == rec_b2_id)
            .first()
        )
        assert eval_b2 is not None and eval_b2.owner_user_id == uid_b
        assert eval_b2.payload_snapshot["sample_count"] == 2
        assert eval_b2.payload_snapshot["telemetry"]["moisture"] == 39.0

    def test_continuous_mode_multi_batch_and_ready_duplicate_respect_owner_user_id(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="cont_owner_a@example.com")
        uid_a = user_a["user"]["id"]

        claim_a = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": "NT-8492K7"},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert claim_a.status_code == 200

        # 1. SINGLE_BATCH completes -> device.is_measuring becomes False;
        # immediate retry of sample_seq=10 by ESP32 for SAME owner returns 200 duplicate
        ctrl_sb = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={"action": "start_batch", "target_sample_count": 10},
            headers=_auth_headers(user_a["access_token"]),
        )
        assert ctrl_sb.status_code == 200
        ep_sb = ctrl_sb.json()["control_epoch"]
        for seq in range(1, 11):
            r = client.post(
                "/api/v1/telemetry/raw",
                json=_valid_raw_payload("ESP32_SOIL_01", control_epoch=ep_sb, sample_seq=seq),
            )
            assert r.status_code == 201

        retry_same_owner = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw_payload("ESP32_SOIL_01", control_epoch=ep_sb, sample_seq=10),
        )
        assert retry_same_owner.status_code == 200
        assert retry_same_owner.json()["status"] == "duplicate"
        assert retry_same_owner.json()["accepted_seq"] == 10

        # 2. CONTINUOUS mode across 11 samples (batch_seq=0 READY + batch_seq=1 COLLECTING) stamps owner_user_id
        ctrl_cont = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={
                "action": "start_continuous",
                "latitude": 10.7769,
                "longitude": 106.7009,
                "location_accuracy_m": 6.5,
                "location_source": "mobile_gps",
            },
            headers=_auth_headers(user_a["access_token"]),
        )
        assert ctrl_cont.status_code == 200
        ep_cont = ctrl_cont.json()["control_epoch"]
        for seq in range(1, 12):
            r_c = client.post(
                "/api/v1/telemetry/raw",
                json=_valid_raw_payload("ESP32_SOIL_01", control_epoch=ep_cont, sample_seq=seq),
            )
            assert r_c.status_code == 201

        db_session.expire_all()
        cont_batches = (
            db_session.query(SoilBatch)
            .filter(
                SoilBatch.device_id == "ESP32_SOIL_01",
                SoilBatch.control_epoch == ep_cont,
            )
            .order_by(SoilBatch.batch_seq.asc())
            .all()
        )
        assert len(cont_batches) == 2
        assert [b.batch_seq for b in cont_batches] == [0, 1]
        assert all(b.owner_user_id == uid_a for b in cont_batches)
        assert cont_batches[1].location_status == "CONFIRMED"
        assert cont_batches[1].lat == pytest.approx(10.7769)

