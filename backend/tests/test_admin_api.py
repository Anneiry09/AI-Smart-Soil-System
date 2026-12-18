import csv
import io
from datetime import datetime, timedelta, timezone

from openpyxl import load_workbook

from app.core.security import hash_password
from app.modules.auth.models import User
from app.modules.farms.models import Device, DeviceWifiCommand
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.quality import apply_calibration


def _create_user_and_login(
    client,
    db_session,
    email: str,
    password: str = "ValidPass#2026",
    full_name: str = "Test User",
    role: str = "USER",
):
    user = User(
        email=email.lower(),
        password_hash=hash_password(password),
        full_name=full_name,
        role=role,
        is_active=True,
        email_verified=True,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    res = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password},
    )
    assert res.status_code == 200, res.text
    tokens = res.json()
    headers = {"Authorization": f"Bearer {tokens['access_token']}"}
    return user, tokens, headers


class TestAdminRbacGuard:
    def test_regular_user_is_blocked_403_across_all_admin_endpoints(self, client, db_session):
        _, _, user_headers = _create_user_and_login(
            client, db_session, "farmer@example.com", role="USER"
        )

        checks = [
            ("POST", "/api/v1/admin/devices", {"device_id": "ESP32_X", "name": "Node X"}),
            ("POST", "/api/v1/admin/devices/ESP32_X/reset-key", {}),
            ("PATCH", "/api/v1/admin/devices/ESP32_X/calibration", {"ph_scale": 1.02}),
            ("POST", "/api/v1/admin/devices/ESP32_X/test-mode", {"enabled": True}),
            ("GET", "/api/v1/admin/export-csv", None),
            ("GET", "/api/v1/admin/export-xlsx", None),
            ("POST", "/api/v1/admin/devices/ESP32_X/force-unbind", {}),
            ("GET", "/api/v1/admin/devices/ESP32_X/ownership-logs", None),
            ("GET", "/api/v1/admin/overview", None),
            ("GET", "/api/v1/admin/users", None),
            ("PATCH", "/api/v1/admin/users/1/status", {"is_active": False}),
            ("GET", "/api/v1/admin/devices", None),
        ]

        for method, path, body in checks:
            unauth = client.request(method, path, json=body)
            assert unauth.status_code == 401, f"Expected 401 for unauthenticated {method} {path}, got {unauth.status_code}"

            resp = client.request(method, path, json=body, headers=user_headers)
            assert resp.status_code == 403, f"Expected 403 for USER on {method} {path}, got {resp.status_code}: {resp.text}"


class TestAdminDeviceProvisioningAndKeys:
    def test_provision_device_one_time_key_qr_and_reset_key(self, client, db_session):
        _, _, admin_headers = _create_user_and_login(
            client, db_session, "admin@smartsoil.vn", full_name="Admin Root", role="ADMIN"
        )

        create_res = client.post(
            "/api/v1/admin/devices",
            json={
                "device_id": "ESP32_SOIL_02",
                "name": "Trạm Đo Thử Nghiệm 02",
                "firmware_version": "1.4.0",
                "issue_api_key": True,
            },
            headers=admin_headers,
        )
        assert create_res.status_code == 201, create_res.text
        created = create_res.json()

        assert created["device_id"] == "ESP32_SOIL_02"
        assert created["claim_code"].startswith("NT-")
        assert len(created["claim_code"]) == 9
        assert created["qr_uri"].startswith("smartsoil://claim?")
        assert "device_id=ESP32_SOIL_02" in created["qr_uri"]
        assert f"claim_code={created['claim_code']}" in created["qr_uri"]
        assert created["has_api_key"] is True
        assert created["plain_api_key"] and created["plain_api_key"].startswith("soil_")
        assert created["owner_user_id"] is None
        assert created["is_measuring"] is False
        assert "api_key_hash" not in created

        first_key = created["plain_api_key"]
        first_claim = created["claim_code"]

        # Duplicate device_id -> 409 Conflict
        dup_res = client.post(
            "/api/v1/admin/devices",
            json={"device_id": "ESP32_SOIL_02", "name": "Trùng ID"},
            headers=admin_headers,
        )
        assert dup_res.status_code == 409

        # GET /api/v1/admin/devices must NEVER leak plain_api_key or api_key_hash
        list_res = client.get("/api/v1/admin/devices", headers=admin_headers)
        assert list_res.status_code == 200
        devices = list_res.json()
        assert len(devices) == 1
        d_item = devices[0]
        assert d_item["device_id"] == "ESP32_SOIL_02"
        assert d_item["has_api_key"] is True
        assert d_item["claim_code"] == first_claim
        assert "plain_api_key" not in d_item
        assert "api_key_hash" not in d_item
        assert first_key not in list_res.text

        # Hardware authentication checks first_key
        hw_bad = client.get(
            "/api/v1/farms/devices/ESP32_SOIL_02/control?heartbeat=true",
            headers={"X-Device-Key": "soil_wrong_key"},
        )
        assert hw_bad.status_code == 403
        hw_ok = client.get(
            "/api/v1/farms/devices/ESP32_SOIL_02/control?heartbeat=true",
            headers={"X-Device-Key": first_key},
        )
        assert hw_ok.status_code == 200

        # Reset key without regenerating claim_code
        reset1 = client.post(
            "/api/v1/admin/devices/ESP32_SOIL_02/reset-key",
            headers=admin_headers,
        )
        assert reset1.status_code == 200, reset1.text
        r1_data = reset1.json()
        second_key = r1_data["plain_api_key"]
        assert second_key and second_key != first_key
        assert r1_data["claim_code"] == first_claim

        # Old key must now be rejected, new key accepted
        assert (
            client.get(
                "/api/v1/farms/devices/ESP32_SOIL_02/control?heartbeat=true",
                headers={"X-Device-Key": first_key},
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/farms/devices/ESP32_SOIL_02/control?heartbeat=true",
                headers={"X-Device-Key": second_key},
            ).status_code
            == 200
        )

        # Reset key WITH regenerate_claim_code=True
        reset2 = client.post(
            "/api/v1/admin/devices/ESP32_SOIL_02/reset-key",
            json={"regenerate_claim_code": True},
            headers=admin_headers,
        )
        assert reset2.status_code == 200, reset2.text
        r2_data = reset2.json()
        assert r2_data["plain_api_key"] and r2_data["plain_api_key"] != second_key
        assert r2_data["claim_code"] != first_claim
        assert f"claim_code={r2_data['claim_code']}" in r2_data["qr_uri"]


class TestAdminCalibrationTestModeAndExports:
    def test_ph_scale_formula_unit(self):
        raw = {
            "moisture": 40.0,
            "temperature": 28.0,
            "ec": 1000.0,
            "ph": 6.0,
            "nitrogen": 50.0,
            "phosphorus": 25.0,
            "potassium": 90.0,
        }
        cfg = {
            "moisture_offset": 1.5,
            "temp_offset": -0.5,
            "ph_scale": 1.05,
            "ph_offset": -0.2,
            "ec_scale": 0.95,
        }
        cal = apply_calibration(raw, cfg)
        assert cal["moisture"] == 41.5
        assert cal["temperature"] == 27.5
        assert cal["ec"] == 950.0
        # 6.0 * 1.05 - 0.2 = 6.1
        assert cal["ph"] == 6.1
        assert cal["applied_config"]["ph_scale"] == 1.05

    def test_test_mode_conflict_when_owned_by_user_and_unclaimed_calibration_flow(
        self, client, db_session
    ):
        admin, _, admin_headers = _create_user_and_login(
            client, db_session, "admin@smartsoil.vn", full_name="Admin Lab", role="ADMIN"
        )
        user_a, _, user_a_headers = _create_user_and_login(
            client, db_session, "usera@smartsoil.vn", full_name="Nông dân A", role="USER"
        )

        # Provision 2 devices: DEV_OWNED (claimed by User A) and DEV_LAB (UNCLAIMED)
        prov_owned = client.post(
            "/api/v1/admin/devices",
            json={"device_id": "DEV_OWNED", "name": "Máy Nông Dân A", "issue_api_key": False},
            headers=admin_headers,
        ).json()
        prov_lab = client.post(
            "/api/v1/admin/devices",
            json={"device_id": "DEV_LAB", "name": "Máy Phòng Lab", "issue_api_key": True},
            headers=admin_headers,
        ).json()
        lab_hw_key = prov_lab["plain_api_key"]

        # User A claims DEV_OWNED and records 1 field telemetry record
        claim_res = client.post(
            "/api/v1/devices/claim",
            json={"claim_code": prov_owned["claim_code"]},
            headers=user_a_headers,
        )
        assert claim_res.status_code == 200

        field_ing = client.post(
            "/api/v1/telemetry/",
            json={
                "device_id": "DEV_OWNED",
                "moisture": 52.0,
                "temperature": 27.0,
                "ec": 720.0,
                "ph": 6.5,
                "nitrogen": 85.0,
                "phosphorus": 32.0,
                "potassium": 120.0,
            },
        )
        assert field_ing.status_code == 201

        # Admin trying to enable test-mode or start session on DEV_OWNED -> 409 Conflict!
        conflict_tm = client.post(
            "/api/v1/admin/devices/DEV_OWNED/test-mode",
            json={"enabled": True, "action": "start_batch"},
            headers=admin_headers,
        )
        assert conflict_tm.status_code == 409
        assert (
            conflict_tm.json()["detail"]
            == "Thiết bị đang thuộc quyền sử dụng của người dùng khác. Không thể bật chế độ hiệu chuẩn."
        )

        conflict_sess = client.post(
            "/api/v1/sessions/start",
            json={
                "device_id": "DEV_OWNED",
                "session_name": "Thử can thiệp máy User A",
                "environment_type": "water_tap",
                "is_field_soil": False,
            },
            headers=admin_headers,
        )
        assert conflict_sess.status_code == 409

        # Admin updates 5 calibration coefficients on UNCLAIMED DEV_LAB
        cal_res = client.patch(
            "/api/v1/admin/devices/DEV_LAB/calibration",
            json={
                "ph_scale": 1.05,
                "ph_offset": -0.2,
                "ec_scale": 0.95,
                "temp_offset": -0.5,
                "moisture_offset": 1.5,
            },
            headers=admin_headers,
        )
        assert cal_res.status_code == 200, cal_res.text
        cal_item = cal_res.json()
        assert cal_item["calibration_config"]["ph_scale"] == 1.05
        assert cal_item["calibration_config"]["ph_offset"] == -0.2
        assert "plain_api_key" not in cal_item
        assert "api_key_hash" not in cal_item

        # Admin enables test-mode on UNCLAIMED DEV_LAB -> auto-claims to Admin + opens session + starts batch
        tm_on = client.post(
            "/api/v1/admin/devices/DEV_LAB/test-mode",
            json={
                "enabled": True,
                "action": "start_batch",
                "target_sample_count": 2,
                "environment_type": "water_acid",
                "environment_label": "Dung dịch đệm pH 6.0",
                "session_name": "Phiên hiệu chuẩn dung dịch chuẩn",
            },
            headers=admin_headers,
        )
        assert tm_on.status_code == 200, tm_on.text

        dev_lab_db = db_session.query(Device).filter(Device.device_id == "DEV_LAB").first()
        db_session.refresh(dev_lab_db)
        assert dev_lab_db.owner_user_id == admin.id
        assert dev_lab_db.is_measuring is True
        assert dev_lab_db.is_field_soil is False
        epoch = dev_lab_db.control_epoch

        # ESP32 sends 2 raw samples to complete the 2-sample calibration batch
        for seq in (1, 2):
            raw_res = client.post(
                "/api/v1/telemetry/raw",
                json={
                    "device_id": "DEV_LAB",
                    "moisture": 40.0,
                    "temperature": 28.0,
                    "ec": 1000.0,
                    "ph": 6.0,
                    "nitrogen": 10.0,
                    "phosphorus": 5.0,
                    "potassium": 15.0,
                    "control_epoch": epoch,
                    "sample_seq": seq,
                    "age_ms": 100,
                },
                headers={"X-Device-Key": lab_hw_key},
            )
            assert raw_res.status_code in (200, 201), raw_res.text

        med_rec = (
            db_session.query(TelemetryRecord)
            .filter(TelemetryRecord.device_id == "DEV_LAB")
            .order_by(TelemetryRecord.id.desc())
            .first()
        )
        assert med_rec is not None
        assert med_rec.owner_user_id == admin.id
        assert med_rec.is_field_soil is False
        assert med_rec.calibrated_data["ph"] == 6.1
        assert med_rec.calibrated_data["ec"] == 950.0
        assert med_rec.calibrated_data["temperature"] == 27.5
        assert med_rec.calibrated_data["moisture"] == 41.5

        # Admin export CSV: field_only=True vs test_only=True
        csv_field = client.get(
            "/api/v1/admin/export-csv?field_only=true", headers=admin_headers
        )
        assert csv_field.status_code == 200
        rows_field = list(csv.DictReader(io.StringIO(csv_field.text)))
        assert len(rows_field) == 1
        assert rows_field[0]["device_id"] == "DEV_OWNED"

        csv_test = client.get(
            "/api/v1/admin/export-csv?test_only=true", headers=admin_headers
        )
        assert csv_test.status_code == 200
        rows_test = list(csv.DictReader(io.StringIO(csv_test.text)))
        assert len(rows_test) == 1
        assert rows_test[0]["device_id"] == "DEV_LAB"

        # Admin export XLSX across fleet
        xlsx_res = client.get("/api/v1/admin/export-xlsx", headers=admin_headers)
        assert xlsx_res.status_code == 200
        wb = load_workbook(io.BytesIO(xlsx_res.content))
        assert "Du_lieu_trung_vi" in wb.sheetnames
        assert "Du_lieu_tho" in wb.sheetnames
        med_sheet_rows = list(wb["Du_lieu_trung_vi"].iter_rows(values_only=True))
        assert len(med_sheet_rows) == 3  # 1 header + 2 records (DEV_OWNED + DEV_LAB)

        # Disable test-mode with release_device=True -> unbinds DEV_LAB back to UNCLAIMED
        tm_off = client.post(
            "/api/v1/admin/devices/DEV_LAB/test-mode",
            json={"enabled": False, "release_device": True},
            headers=admin_headers,
        )
        assert tm_off.status_code == 200, tm_off.text

        db_session.expire_all()
        dev_lab_after = db_session.query(Device).filter(Device.device_id == "DEV_LAB").first()
        assert dev_lab_after.owner_user_id is None
        assert dev_lab_after.is_measuring is False
        assert dev_lab_after.is_field_soil is True

        # Also verify /api/v1/sessions/start on UNCLAIMED DEV_LAB auto-claims for Admin
        sess_start = client.post(
            "/api/v1/sessions/start",
            json={
                "device_id": "DEV_LAB",
                "session_name": "Phiên đo nước cất",
                "environment_type": "water_distilled",
                "is_field_soil": False,
            },
            headers=admin_headers,
        )
        assert sess_start.status_code == 201, sess_start.text
        db_session.expire_all()
        assert (
            db_session.query(Device).filter(Device.device_id == "DEV_LAB").first().owner_user_id
            == admin.id
        )


class TestAdminForceUnbindAndAuditLogs:
    def test_force_unbind_stops_active_measurement_wipes_wifi_password_and_logs_audit(
        self, client, db_session
    ):
        admin, _, admin_headers = _create_user_and_login(
            client, db_session, "admin@smartsoil.vn", full_name="Admin Root", role="ADMIN"
        )
        user_a, _, user_a_headers = _create_user_and_login(
            client, db_session, "farmer.lostphone@smartsoil.vn", full_name="Nông dân Mất Máy", role="USER"
        )

        prov = client.post(
            "/api/v1/admin/devices",
            json={"device_id": "ESP32_FIELD_99", "name": "Máy Hiện Trường 99"},
            headers=admin_headers,
        ).json()

        # User A claims device, starts batch measurement, and queues a Wi-Fi command with password
        assert (
            client.post(
                "/api/v1/devices/claim",
                json={"claim_code": prov["claim_code"]},
                headers=user_a_headers,
            ).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/farms/devices/ESP32_FIELD_99/control",
                json={"action": "start_batch", "target_sample_count": 10},
                headers=user_a_headers,
            ).status_code
            == 200
        )
        wifi_cmd_res = client.post(
            "/api/v1/farms/devices/ESP32_FIELD_99/wifi/commands",
            json={"action": "add", "ssid": "VuonSauRieng_WiFi", "password": "SuperSecretWifiPassword"},
            headers=user_a_headers,
        )
        assert wifi_cmd_res.status_code == 201

        # Admin executes force-unbind
        force_res = client.post(
            "/api/v1/admin/devices/ESP32_FIELD_99/force-unbind",
            json={"note": "Người dùng báo mất điện thoại nhờ hỗ trợ gỡ liên kết"},
            headers=admin_headers,
        )
        assert force_res.status_code == 200, force_res.text

        db_session.expire_all()
        dev = db_session.query(Device).filter(Device.device_id == "ESP32_FIELD_99").first()
        assert dev.owner_user_id is None
        assert dev.is_measuring is False

        batches = db_session.query(SoilBatch).filter(SoilBatch.device_id == "ESP32_FIELD_99").all()
        assert len(batches) == 1
        assert batches[0].sample_status == "ABORTED"

        wifi_cmd = (
            db_session.query(DeviceWifiCommand)
            .filter(DeviceWifiCommand.device_id == "ESP32_FIELD_99")
            .first()
        )
        assert wifi_cmd.status == "expired"
        assert wifi_cmd.password is None

        # Verify ownership audit logs endpoint
        logs_res = client.get(
            "/api/v1/admin/devices/ESP32_FIELD_99/ownership-logs",
            headers=admin_headers,
        )
        assert logs_res.status_code == 200, logs_res.text
        logs = logs_res.json()
        assert len(logs) >= 2
        actions = [item["action"] for item in logs]
        assert "CLAIMED" in actions
        assert "FORCE_UNBOUND" in actions

        force_log = next(item for item in logs if item["action"] == "FORCE_UNBOUND")
        assert force_log["user_id"] == user_a.id
        assert force_log["user_email"] == "farmer.lostphone@smartsoil.vn"
        assert force_log["performed_by_user_id"] == admin.id
        assert force_log["performed_by_email"] == "admin@smartsoil.vn"
        assert "mất điện thoại" in force_log["note"]


class TestAdminOverviewUserLockAndTokenRevocation:
    def test_overview_user_lock_bumps_token_version_and_prevents_self_lock(
        self, client, db_session
    ):
        admin, _, admin_headers = _create_user_and_login(
            client, db_session, "admin@smartsoil.vn", full_name="Admin Root", role="ADMIN"
        )
        user_a, user_a_tokens, user_a_headers = _create_user_and_login(
            client, db_session, "usera@smartsoil.vn", full_name="Nông dân A", role="USER"
        )
        initial_ver = int(user_a.token_version)

        # Create 2 devices: 1 online & claimed by User A, 1 offline & unclaimed
        p1 = client.post(
            "/api/v1/admin/devices",
            json={"device_id": "DEV_ONLINE_CLAIMED", "name": "Node Online"},
            headers=admin_headers,
        ).json()
        client.post(
            "/api/v1/admin/devices",
            json={"device_id": "DEV_OFFLINE_UNCLAIMED", "name": "Node Offline"},
            headers=admin_headers,
        )
        client.post(
            "/api/v1/devices/claim",
            json={"claim_code": p1["claim_code"]},
            headers=user_a_headers,
        )
        # Heartbeat on DEV_ONLINE_CLAIMED to mark it online
        client.get(
            "/api/v1/farms/devices/DEV_ONLINE_CLAIMED/control?heartbeat=true",
            headers={"X-Device-Key": p1["plain_api_key"]},
        )
        # Set DEV_OFFLINE_UNCLAIMED last_seen_at in the past
        offline_dev = (
            db_session.query(Device).filter(Device.device_id == "DEV_OFFLINE_UNCLAIMED").first()
        )
        offline_dev.last_seen_at = datetime.now(timezone.utc) - timedelta(minutes=10)
        db_session.commit()

        # Check overview metrics
        ov_res = client.get("/api/v1/admin/overview", headers=admin_headers)
        assert ov_res.status_code == 200, ov_res.text
        ov = ov_res.json()
        assert ov["total_users"] == 2
        assert ov["active_users"] == 2
        assert ov["total_devices"] == 2
        assert ov["online_devices"] == 1
        assert ov["claimed_devices"] == 1
        assert ov["unclaimed_devices"] == 1

        # Check users list (never exposes password_hash or token_version)
        users_res = client.get("/api/v1/admin/users", headers=admin_headers)
        assert users_res.status_code == 200
        users_list = users_res.json()
        assert len(users_list) == 2
        ua_item = next(u for u in users_list if u["id"] == user_a.id)
        assert ua_item["owned_device_count"] == 1
        assert "password_hash" not in ua_item
        assert "token_version" not in ua_item

        # Check devices list enriches owner_email & owner_full_name
        devs_res = client.get("/api/v1/admin/devices", headers=admin_headers)
        assert devs_res.status_code == 200
        d_claimed = next(d for d in devs_res.json() if d["device_id"] == "DEV_ONLINE_CLAIMED")
        assert d_claimed["is_online"] is True
        assert d_claimed["owner_user_id"] == user_a.id
        assert d_claimed["owner_email"] == "usera@smartsoil.vn"
        assert d_claimed["owner_full_name"] == "Nông dân A"

        # Admin cannot lock their own active account -> 400
        self_lock = client.patch(
            f"/api/v1/admin/users/{admin.id}/status",
            json={"is_active": False},
            headers=admin_headers,
        )
        assert self_lock.status_code == 400
        assert (
            self_lock.json()["detail"]
            == "Không thể tự khóa tài khoản Quản trị viên đang đăng nhập."
        )

        # Admin locks User A -> is_active=False AND token_version += 1
        lock_res = client.patch(
            f"/api/v1/admin/users/{user_a.id}/status",
            json={"is_active": False},
            headers=admin_headers,
        )
        assert lock_res.status_code == 200, lock_res.text
        assert lock_res.json()["is_active"] is False

        db_session.expire_all()
        ua_db = db_session.query(User).filter(User.id == user_a.id).first()
        assert ua_db.is_active is False
        assert int(ua_db.token_version) == initial_ver + 1

        # User A's active Access Token and Refresh Token are immediately rejected
        me_locked = client.get("/api/v1/auth/me", headers=user_a_headers)
        assert me_locked.status_code in (401, 403)

        refresh_locked = client.post(
            "/api/v1/auth/refresh",
            json={"refresh_token": user_a_tokens["refresh_token"]},
        )
        assert refresh_locked.status_code in (401, 403)

        # Even after Admin re-activates User A, User A's OLD tokens remain invalid due to token_version bump!
        unlock_res = client.patch(
            f"/api/v1/admin/users/{user_a.id}/status",
            json={"is_active": True},
            headers=admin_headers,
        )
        assert unlock_res.status_code == 200
        assert client.get("/api/v1/auth/me", headers=user_a_headers).status_code == 401
        assert (
            client.post(
                "/api/v1/auth/refresh",
                json={"refresh_token": user_a_tokens["refresh_token"]},
            ).status_code
            == 401
        )
