"""TDD tests cho Nghị định 13/2023/NĐ-CP: Xuất dữ liệu cá nhân, tự xóa tài khoản, SUPER_ADMIN xóa tài khoản và Migration 0013."""

from datetime import datetime, timedelta, timezone
import importlib.util
from pathlib import Path
import smtplib

import httpx
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.core.config import settings
from app.core.security import create_access_token
from app.modules.auth.dependencies import ensure_user_active_or_auto_unlock
from app.modules.auth.models import AdminAuditLog, AuthOtpCode, DeviceOwnershipLog, User
from app.modules.auth import notifier
from app.modules.farms.models import Device, DeviceWifiCommand, Farm, Zone
from app.modules.soil_ai.models import AIEvaluation, CareAction
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession
from tests.conftest import create_auth_user, seed_devices_for_user

MIGRATION_0013_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0013_account_deletion_privacy.py"
)


def _load_migration_0013():
    assert MIGRATION_0013_PATH.exists(), f"Thiếu file migration: {MIGRATION_0013_PATH}"
    spec = importlib.util.spec_from_file_location("migration_0013", MIGRATION_0013_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_0013_metadata_and_round_trip(test_engine, db_session):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mod = _load_migration_0013()
    assert mod.revision == "0013_account_deletion_privacy"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "0012_admin_rbac_audit_suspend"

    insp = inspect(test_engine)
    user_cols = {c["name"]: c for c in insp.get_columns("users")}
    assert "deleted_at" in user_cols
    assert user_cols["deleted_at"]["nullable"] is True

    now = datetime.now(timezone.utc)
    deleted_user = User(
        email="deleted_mig_test@deleted.local",
        password_hash=None,
        full_name="Tài khoản đã xóa",
        role="USER",
        is_active=False,
        account_status="DELETED",
        deleted_at=now,
    )
    db_session.add(deleted_user)
    db_session.commit()
    db_session.refresh(deleted_user)
    assert deleted_user.account_status == "DELETED"
    assert deleted_user.deleted_at is not None

    otp_row = AuthOtpCode(
        user_id=deleted_user.id,
        purpose="DELETE_ACCOUNT",
        channel="email",
        destination=deleted_user.email,
        code_hash="f" * 64,
        expires_at=now + timedelta(minutes=5),
    )
    db_session.add(otp_row)
    db_session.commit()

    # Giá trị không hợp lệ vẫn bị chặn
    db_session.add(
        User(
            email="invalid_st@smartsoil.vn",
            password_hash="h",
            full_name="Bad Status",
            account_status="ARCHIVED",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.add(
        AuthOtpCode(
            user_id=deleted_user.id,
            purpose="INVALID_PURPOSE",
            channel="email",
            destination="x@y.com",
            code_hash="e" * 64,
            expires_at=now + timedelta(minutes=5),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    orig_op = mod.op
    try:
        # Downgrade từ 0013 -> 0012
        with test_engine.begin() as conn:
            mod.op = Operations(MigrationContext.configure(conn))
            mod.downgrade()

        insp_down = inspect(test_engine)
        down_user_cols = {c["name"] for c in insp_down.get_columns("users")}
        assert "deleted_at" not in down_user_cols

        with test_engine.connect() as conn:
            st = conn.execute(
                text("SELECT account_status FROM users WHERE email = 'deleted_mig_test@deleted.local'")
            ).scalar_one()
            del_otp_cnt = conn.execute(
                text("SELECT COUNT(*) FROM auth_otp_codes WHERE purpose = 'DELETE_ACCOUNT'")
            ).scalar_one()
        assert st == "BANNED"
        assert del_otp_cnt == 0

        # Khi đã downgrade, chèn DELETED hoặc DELETE_ACCOUNT phải bị chặn
        with pytest.raises(IntegrityError):
            with test_engine.begin() as conn:
                conn.execute(
                    text(
                        "INSERT INTO users (email, full_name, role, is_active, account_status, token_version) "
                        "VALUES ('blocked@smartsoil.vn', 'Blocked', 'USER', FALSE, 'DELETED', 1)"
                    )
                )

        # Upgrade trở lại 0013
        with test_engine.begin() as conn:
            mod.op = Operations(MigrationContext.configure(conn))
            mod.upgrade()

        insp_up = inspect(test_engine)
        up_user_cols = {c["name"] for c in insp_up.get_columns("users")}
        assert "deleted_at" in up_user_cols

        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (email, full_name, role, is_active, account_status, deleted_at, token_version) "
                    "VALUES ('reupgraded@deleted.local', 'Đã xóa', 'USER', FALSE, 'DELETED', NOW(), 1)"
                )
            )
    finally:
        mod.op = orig_op
        with test_engine.begin() as conn:
            conn.execute(text("TRUNCATE TABLE auth_otp_codes, users RESTART IDENTITY CASCADE"))


def test_export_personal_data_isolation_and_headers(client, db_session):
    now = datetime.now(timezone.utc)
    user_a, headers_a = create_auth_user(
        db_session,
        email="export.a@smartsoil.vn",
        full_name="Nông dân A",
    )
    user_a.phone = "+84901112222"
    user_a.phone_verified = True
    db_session.commit()

    user_b, _ = create_auth_user(
        db_session,
        email="export.b@smartsoil.vn",
        full_name="Nông dân B",
    )

    farm_a = Farm(owner_user_id=user_a.id, name="Vườn Sầu Riêng A", location="Đắk Lắk", area_ha=2.5)
    farm_b = Farm(owner_user_id=user_b.id, name="Vườn Cà Phê B", location="Lâm Đồng", area_ha=3.0)
    db_session.add_all([farm_a, farm_b])
    db_session.flush()

    zone_a1 = Zone(farm_id=farm_a.id, name="Lô A1", crop_type="Sầu riêng", soil_type="Đất đỏ bazan", area_m2=5000.0)
    zone_a2 = Zone(farm_id=farm_a.id, name="Lô A2", crop_type="Hồ tiêu", soil_type="Đất đỏ bazan", area_m2=3000.0)
    zone_b1 = Zone(farm_id=farm_b.id, name="Lô B1", crop_type="Cà phê", soil_type="Đất xám", area_m2=4000.0)
    db_session.add_all([zone_a1, zone_a2, zone_b1])
    db_session.flush()

    devs_a = seed_devices_for_user(db_session, user_a, "ESP32-EXP-A1")
    devs_b = seed_devices_for_user(db_session, user_b, "ESP32-EXP-B1")
    dev_a = devs_a["ESP32-EXP-A1"][0]
    dev_b = devs_b["ESP32-EXP-B1"][0]

    db_session.add_all(
        [
            DeviceOwnershipLog(
                device_id=dev_a.device_id,
                user_id=user_a.id,
                action="CLAIMED",
                performed_by_user_id=user_a.id,
                note="User A claimed",
            ),
            DeviceOwnershipLog(
                device_id=dev_b.device_id,
                user_id=user_b.id,
                action="CLAIMED",
                performed_by_user_id=user_b.id,
                note="User B claimed",
            ),
        ]
    )

    sess_a = MeasurementSession(
        device_id=dev_a.device_id,
        owner_user_id=user_a.id,
        session_name="Phiên đo A",
        environment_type="field_production",
        is_active=False,
        started_at=now,
    )
    db_session.add(sess_a)
    db_session.flush()

    rec_a1 = TelemetryRecord(
        device_id=dev_a.device_id,
        owner_user_id=user_a.id,
        zone_id=zone_a1.id,
        session_id=sess_a.id,
        moisture=55.0,
        temperature=27.0,
        ec=500.0,
        ph=6.3,
        nitrogen=40.0,
        phosphorus=30.0,
        potassium=150.0,
    )
    rec_a2 = TelemetryRecord(
        device_id=dev_a.device_id,
        owner_user_id=user_a.id,
        zone_id=zone_a2.id,
        moisture=52.0,
        temperature=26.5,
        ec=480.0,
        ph=6.2,
    )
    rec_b1 = TelemetryRecord(
        device_id=dev_b.device_id,
        owner_user_id=user_b.id,
        zone_id=zone_b1.id,
        moisture=60.0,
        temperature=25.0,
        ec=600.0,
        ph=6.5,
    )
    db_session.add_all([rec_a1, rec_a2, rec_b1])
    db_session.flush()

    db_session.add(
        AIEvaluation(
            telemetry_id=rec_a1.id,
            device_id=dev_a.device_id,
            owner_user_id=user_a.id,
            health_code="GOOD",
            health_score=85.0,
        )
    )
    db_session.commit()

    resp = client.get("/api/v1/auth/me/export-data", headers=headers_a)
    assert resp.status_code == 200
    assert 'attachment; filename="smartsoil-personal-data.json"' in resp.headers.get("content-disposition", "")

    body = resp.json()
    assert "exported_at" in body
    assert "13/2023" in body["policy_notice"]

    profile = body["profile"]
    assert profile["id"] == user_a.id
    assert profile["email"] == "export.a@smartsoil.vn"
    assert profile["full_name"] == "Nông dân A"
    assert profile["phone"] == "+84901112222"
    assert profile["has_password"] is True
    assert profile["has_google"] is False
    assert profile["email_verified"] is True
    assert profile["phone_verified"] is True

    assert len(body["farms"]) == 1
    assert body["farms"][0]["name"] == "Vườn Sầu Riêng A"
    assert len(body["farms"][0]["zones"]) == 2
    assert {z["name"] for z in body["farms"][0]["zones"]} == {"Lô A1", "Lô A2"}

    assert len(body["owned_devices"]) == 1
    assert body["owned_devices"][0]["device_id"] == "ESP32-EXP-A1"

    assert len(body["ownership_history"]) == 1
    assert body["ownership_history"][0]["device_id"] == "ESP32-EXP-A1"

    assert body["summary_counts"] == {
        "farm_count": 1,
        "zone_count": 2,
        "telemetry_record_count": 2,
        "ai_evaluation_count": 1,
        "measurement_session_count": 1,
    }

    # Không rò rỉ bất kỳ dữ liệu nào của User B
    raw_text = resp.text
    assert "export.b@smartsoil.vn" not in raw_text
    assert "Vườn Cà Phê B" not in raw_text
    assert "ESP32-EXP-B1" not in raw_text


def test_password_user_self_delete_full_purge_and_reregister(client, db_session):
    now = datetime.now(timezone.utc)
    user, headers = create_auth_user(
        db_session,
        email="farmer.delete@smartsoil.vn",
        full_name="Nguyễn Văn Xóa",
    )
    user.phone = "+84912345678"
    db_session.commit()

    other_user, _ = create_auth_user(
        db_session,
        email="other.keep@smartsoil.vn",
        full_name="Người dùng Giữ lại",
    )

    farm = Farm(owner_user_id=user.id, name="Vườn Sắp Xóa")
    other_farm = Farm(owner_user_id=other_user.id, name="Vườn Còn Nguyên")
    db_session.add_all([farm, other_farm])
    db_session.flush()

    zone = Zone(farm_id=farm.id, name="Lô Sắp Xóa", crop_type="Cam")
    db_session.add(zone)
    db_session.flush()

    devs = seed_devices_for_user(db_session, user, "ESP32-DEL-01")
    dev = devs["ESP32-DEL-01"][0]
    dev.zone_id = zone.id
    dev.is_measuring = True
    dev.target_sample_count = 10
    dev.collected_in_batch = 4
    dev.control_epoch = 3
    dev.is_field_soil = False
    dev.current_environment_type = "calibration"
    dev.current_environment_label = "Test"
    dev.current_location = {"lat": 10.77, "lon": 106.7}

    batch = SoilBatch(
        device_id=dev.device_id,
        owner_user_id=user.id,
        control_epoch=3,
        batch_seq=1,
        zone_id=zone.id,
        sample_status="COLLECTING",
    )
    sess = MeasurementSession(
        device_id=dev.device_id,
        owner_user_id=user.id,
        session_name="Phiên đang đo",
        is_active=True,
        started_at=now,
    )
    wifi_pending = DeviceWifiCommand(
        device_id=dev.device_id,
        action="switch",
        ssid="MyFarmWiFi",
        password="SuperSecretWifiPassword123",
        status="pending",
        expires_at=now + timedelta(minutes=10),
    )
    wifi_acked = DeviceWifiCommand(
        device_id=dev.device_id,
        action="switch",
        ssid="OldFarmWiFi",
        password="OldSecretPassword",
        status="acked",
        expires_at=now - timedelta(hours=1),
    )
    db_session.add_all([batch, sess, wifi_pending, wifi_acked])
    db_session.flush()

    rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        zone_id=zone.id,
        session_id=sess.id,
        moisture=50.0,
        temperature=28.0,
        ec=400.0,
        ph=6.5,
        latitude=10.77,
        longitude=106.7,
    )
    raw_rec = RawTelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        session_id=sess.id,
        batch_id=batch.id,
        moisture=50.0,
        temperature=28.0,
        ec=400.0,
        ph=6.5,
    )
    other_devs = seed_devices_for_user(db_session, other_user, "ESP32-KEEP-01")
    other_rec = TelemetryRecord(
        device_id=other_devs["ESP32-KEEP-01"][0].device_id,
        owner_user_id=other_user.id,
        moisture=60.0,
        temperature=25.0,
        ec=550.0,
        ph=6.8,
    )
    db_session.add_all([rec, raw_rec, other_rec])
    db_session.flush()

    ai_eval = AIEvaluation(
        telemetry_id=rec.id,
        device_id=dev.device_id,
        owner_user_id=user.id,
        health_code="GOOD",
    )
    db_session.add(ai_eval)
    db_session.flush()

    care = CareAction(
        zone_id=zone.id,
        evaluation_id=ai_eval.id,
        action_type="FERTILIZE",
        dosage_note="Bón 2kg NPK",
    )
    otp = AuthOtpCode(
        user_id=user.id,
        purpose="RESET_PASSWORD",
        channel="email",
        destination=user.email,
        code_hash="a" * 64,
        expires_at=now + timedelta(minutes=5),
    )
    db_session.add_all([care, otp])
    db_session.commit()

    user_id = user.id
    other_user_id = other_user.id
    zone_id = zone.id
    care_id = care.id
    wifi_pending_id = wifi_pending.id
    wifi_acked_id = wifi_acked.id

    # 1. Sai chuỗi xác nhận -> 422
    bad_confirm = client.post(
        "/api/v1/auth/me/delete",
        headers=headers,
        json={"confirmation_text": "DELETE", "password": "TestPass#2026"},
    )
    assert bad_confirm.status_code == 422

    # 2. Sai mật khẩu xác nhận -> 400 (không trả 401 để client không tự đăng xuất phiên JWT)
    bad_pw = client.post(
        "/api/v1/auth/me/delete",
        headers=headers,
        json={"confirmation_text": "XOA TAI KHOAN", "password": "WrongPassword1!"},
    )
    assert bad_pw.status_code == 400
    assert "không chính xác" in bad_pw.json()["detail"].lower()
    still_logged_in = client.get("/api/v1/auth/me", headers=headers)
    assert still_logged_in.status_code == 200

    # 3. Xóa thành công với keep_anonymized_soil_data=False
    ok_resp = client.post(
        "/api/v1/auth/me/delete",
        headers=headers,
        json={
            "confirmation_text": "  xoa tai khoan  ",
            "password": "TestPass#2026",
            "keep_anonymized_soil_data": False,
        },
    )
    assert ok_resp.status_code == 200
    payload = ok_resp.json()
    assert payload["user_id"] == user.id
    assert payload["account_status"] == "DELETED"
    assert payload["unbound_devices_count"] == 1
    assert payload["keep_anonymized_soil_data"] is False
    assert payload["deleted_at"] is not None

    db_session.expire_all()

    # Thiết bị được gỡ sạch & đưa về trạng thái an toàn
    dev_after = db_session.query(Device).filter_by(device_id="ESP32-DEL-01").one()
    assert dev_after.owner_user_id is None
    assert dev_after.zone_id is None
    assert dev_after.claimed_at is None
    assert dev_after.is_measuring is False
    assert dev_after.target_sample_count is None
    assert dev_after.collected_in_batch == 0
    assert dev_after.control_epoch == 4
    assert dev_after.is_field_soil is True
    assert dev_after.current_environment_type == "field_production"
    assert dev_after.current_environment_label == "Đất trồng thực tế"
    assert dev_after.current_location is None

    # Wi-Fi password đã bị xóa sạch, lệnh pending chuyển expired
    wifi_after_pending = db_session.get(DeviceWifiCommand, wifi_pending_id)
    assert wifi_after_pending.status == "expired"
    assert wifi_after_pending.password is None
    assert wifi_after_pending.error_code == "device_unbound"
    wifi_after_acked = db_session.get(DeviceWifiCommand, wifi_acked_id)
    assert wifi_after_acked.password is None

    # DeviceOwnershipLog ghi nhận UNBOUND
    own_log = (
        db_session.query(DeviceOwnershipLog)
        .filter_by(device_id="ESP32-DEL-01", action="UNBOUND")
        .one()
    )
    assert own_log.user_id == user_id
    assert own_log.performed_by_user_id == user_id
    assert own_log.note == "Tự động gỡ máy khi xóa tài khoản"

    # Toàn bộ dữ liệu nông trại, đo đất, AI, OTP của user bị xóa sạch
    assert db_session.query(Farm).filter_by(owner_user_id=user_id).count() == 0
    assert db_session.query(Zone).filter_by(id=zone_id).count() == 0
    assert db_session.query(CareAction).filter_by(id=care_id).count() == 0
    assert db_session.query(TelemetryRecord).filter_by(owner_user_id=user_id).count() == 0
    assert db_session.query(RawTelemetryRecord).filter_by(owner_user_id=user_id).count() == 0
    assert db_session.query(SoilBatch).filter_by(owner_user_id=user_id).count() == 0
    assert db_session.query(AIEvaluation).filter_by(owner_user_id=user_id).count() == 0
    assert db_session.query(MeasurementSession).filter_by(owner_user_id=user_id).count() == 0
    assert db_session.query(AuthOtpCode).filter_by(user_id=user_id).count() == 0

    # Dữ liệu của người dùng khác hoàn toàn không bị ảnh hưởng
    assert db_session.query(Farm).filter_by(owner_user_id=other_user_id).count() == 1
    assert db_session.query(TelemetryRecord).filter_by(owner_user_id=other_user_id).count() == 1

    # Tombstone PII bị xóa sạch
    tombstone = db_session.get(User, user_id)
    assert tombstone.account_status == "DELETED"
    assert tombstone.is_active is False
    assert tombstone.deleted_at is not None
    assert tombstone.email.startswith(f"deleted_{user_id}_")
    assert tombstone.email.endswith("@deleted.local")
    assert tombstone.full_name == "Tài khoản đã xóa"
    assert tombstone.phone is None
    assert tombstone.password_hash is None
    assert tombstone.google_sub is None
    assert tombstone.email_verified is False
    assert tombstone.phone_verified is False
    assert tombstone.role == "USER"

    # Audit log không chứa PII
    audit = (
        db_session.query(AdminAuditLog)
        .filter_by(action="USER_SELF_DELETED_ACCOUNT", target_user_id=user_id)
        .one()
    )
    assert "farmer.delete@smartsoil.vn" not in audit.summary
    assert "Nguyễn Văn Xóa" not in audit.summary
    assert "+84912345678" not in audit.summary
    assert audit.metadata_json == {"keep_anonymized_soil_data": False, "unbound_devices_count": 1}

    # JWT cũ trả về 401
    me_after = client.get("/api/v1/auth/me", headers=headers)
    assert me_after.status_code == 401

    # Email và SĐT cũ có thể đăng ký mới ngay lập tức
    rereg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "farmer.delete@smartsoil.vn",
            "password": "NewPassword#2026",
            "full_name": "Tài khoản Mới",
            "phone": "0912345678",
            "verification_channel": "email",
        },
    )
    assert rereg.status_code == 201


def test_google_only_user_self_delete_via_otp_keep_anonymized_soil(client, db_session, captured_otps):
    now = datetime.now(timezone.utc)
    g_user = User(
        email="google.farmer@smartsoil.vn",
        password_hash=None,
        full_name="Google Farmer",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        google_sub="google-sub-del-001",
        token_version=1,
    )
    db_session.add(g_user)
    db_session.commit()
    db_session.refresh(g_user)
    token = create_access_token(g_user.id, g_user.role, g_user.token_version)
    headers = {"Authorization": f"Bearer {token}"}

    farm = Farm(owner_user_id=g_user.id, name="Vườn Google")
    db_session.add(farm)
    db_session.flush()
    zone = Zone(farm_id=farm.id, name="Lô Google", crop_type="Lúa")
    db_session.add(zone)
    db_session.flush()

    devs = seed_devices_for_user(db_session, g_user, "ESP32-GOOG-01")
    dev = devs["ESP32-GOOG-01"][0]

    sess = MeasurementSession(
        device_id=dev.device_id,
        owner_user_id=g_user.id,
        session_name="Phiên Google",
        is_active=True,
        started_at=now,
    )
    batch = SoilBatch(
        device_id=dev.device_id,
        owner_user_id=g_user.id,
        control_epoch=1,
        batch_seq=1,
        zone_id=zone.id,
        sample_status="READY",
    )
    db_session.add_all([sess, batch])
    db_session.flush()

    rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=g_user.id,
        zone_id=zone.id,
        session_id=sess.id,
        moisture=62.5,
        temperature=26.4,
        ec=430.0,
        ph=6.4,
        nitrogen=55.0,
        phosphorus=35.0,
        potassium=180.0,
        latitude=10.8231,
        longitude=106.6297,
        gps_accuracy_m=5.0,
        location_accuracy_m=4.5,
        location_label="Ruộng nhà ông A",
        point_label="Điểm 1",
        location_source="phone_gps",
        located_at=now,
        is_pinned_point=True,
    )
    raw_rec = RawTelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=g_user.id,
        session_id=sess.id,
        batch_id=batch.id,
        moisture=62.5,
        temperature=26.4,
        ec=430.0,
        ph=6.4,
        nitrogen=55.0,
        phosphorus=35.0,
        potassium=180.0,
    )
    db_session.add_all([rec, raw_rec])
    db_session.flush()

    db_session.add(
        AIEvaluation(
            telemetry_id=rec.id,
            device_id=dev.device_id,
            owner_user_id=g_user.id,
            health_code="GOOD",
        )
    )
    db_session.commit()

    g_user_id = g_user.id
    zone_id = zone.id
    rec_id = rec.id
    raw_rec_id = raw_rec.id

    # Thiếu OTP -> 422
    no_otp = client.post(
        "/api/v1/auth/me/delete",
        headers=headers,
        json={"confirmation_text": "XOA TAI KHOAN", "keep_anonymized_soil_data": True},
    )
    assert no_otp.status_code == 422

    # Yêu cầu gửi OTP xóa tài khoản
    otp_req = client.post("/api/v1/auth/me/delete-otp", headers=headers)
    assert otp_req.status_code == 200
    assert len(captured_otps) == 1
    assert captured_otps[0]["purpose"] == "DELETE_ACCOUNT"
    assert captured_otps[0]["channel"] == "email"
    assert captured_otps[0]["destination"] == "google.farmer@smartsoil.vn"
    otp_code = captured_otps[0]["code"]

    # Sai OTP -> 400
    wrong_otp = client.post(
        "/api/v1/auth/me/delete",
        headers=headers,
        json={
            "confirmation_text": "XOA TAI KHOAN",
            "otp_code": "000000" if otp_code != "000000" else "999999",
            "keep_anonymized_soil_data": True,
        },
    )
    assert wrong_otp.status_code == 400

    # Đúng OTP + keep_anonymized_soil_data=True -> 200
    del_ok = client.post(
        "/api/v1/auth/me/delete",
        headers=headers,
        json={
            "confirmation_text": "XOA TAI KHOAN",
            "otp_code": otp_code,
            "keep_anonymized_soil_data": True,
        },
    )
    assert del_ok.status_code == 200
    assert del_ok.json()["keep_anonymized_soil_data"] is True

    db_session.expire_all()
    assert db_session.query(Farm).filter_by(owner_user_id=g_user_id).count() == 0
    assert db_session.query(Zone).filter_by(id=zone_id).count() == 0
    assert db_session.query(AIEvaluation).filter_by(owner_user_id=g_user_id).count() == 0
    assert db_session.query(SoilBatch).filter_by(owner_user_id=g_user_id).count() == 0
    assert db_session.query(MeasurementSession).filter_by(owner_user_id=g_user_id).count() == 0
    assert db_session.query(AuthOtpCode).filter_by(user_id=g_user_id).count() == 0

    # Telemetry được ẩn danh sạch nhưng giữ nguyên 7 chỉ số đất
    anon_rec = db_session.get(TelemetryRecord, rec_id)
    assert anon_rec is not None
    assert anon_rec.owner_user_id is None
    assert anon_rec.zone_id is None
    assert anon_rec.session_id is None
    assert anon_rec.latitude is None
    assert anon_rec.longitude is None
    assert anon_rec.gps_accuracy_m is None
    assert anon_rec.location_accuracy_m is None
    assert anon_rec.location_label is None
    assert anon_rec.point_label is None
    assert anon_rec.location_source is None
    assert anon_rec.located_at is None
    assert anon_rec.is_pinned_point is False
    assert (
        anon_rec.moisture,
        anon_rec.temperature,
        anon_rec.ec,
        anon_rec.ph,
        anon_rec.nitrogen,
        anon_rec.phosphorus,
        anon_rec.potassium,
    ) == (62.5, 26.4, 430.0, 6.4, 55.0, 35.0, 180.0)

    anon_raw = db_session.get(RawTelemetryRecord, raw_rec_id)
    assert anon_raw is not None
    assert anon_raw.owner_user_id is None
    assert anon_raw.session_id is None
    assert anon_raw.batch_id is None

    tombstone = db_session.get(User, g_user_id)
    assert tombstone.account_status == "DELETED"
    assert tombstone.google_sub is None


def test_last_active_super_admin_blocked_from_deletion(client, db_session):
    sa1, headers_sa1 = create_auth_user(
        db_session,
        email="super1@smartsoil.vn",
        role="SUPER_ADMIN",
        full_name="Super Admin 1",
    )

    # Tự xóa khi là SUPER_ADMIN cuối cùng -> 400
    self_del = client.post(
        "/api/v1/auth/me/delete",
        headers=headers_sa1,
        json={"confirmation_text": "XOA TAI KHOAN", "password": "TestPass#2026"},
    )
    assert self_del.status_code == 400
    assert "Siêu quản trị viên" in self_del.json()["detail"]

    # Admin endpoint tự xóa chính mình -> 400
    admin_self_del = client.post(
        f"/api/v1/admin/users/{sa1.id}/delete",
        headers=headers_sa1,
        json={"reason": "Thử tự xóa chính mình"},
    )
    assert admin_self_del.status_code == 400

    # Tạo SUPER_ADMIN thứ 2 -> SA1 có thể xóa SA2, sau đó SA1 lại bị chặn tự xóa
    sa2, _ = create_auth_user(
        db_session,
        email="super2@smartsoil.vn",
        role="SUPER_ADMIN",
        full_name="Super Admin 2",
    )
    del_sa2 = client.post(
        f"/api/v1/admin/users/{sa2.id}/delete",
        headers=headers_sa1,
        json={"reason": "Bàn giao xong và thu hồi tài khoản SA2"},
    )
    assert del_sa2.status_code == 200

    # SA1 giờ lại là SUPER_ADMIN duy nhất -> vẫn bị chặn tự xóa
    self_del_again = client.post(
        "/api/v1/auth/me/delete",
        headers=headers_sa1,
        json={"confirmation_text": "XOA TAI KHOAN", "password": "TestPass#2026"},
    )
    assert self_del_again.status_code == 400


def test_super_admin_delete_user_rbac_visibility_and_overview_kpis(client, db_session):
    super_admin, headers_sa = create_auth_user(
        db_session,
        email="sa.rbac@smartsoil.vn",
        role="SUPER_ADMIN",
        full_name="Super Admin",
    )
    admin_user, headers_admin = create_auth_user(
        db_session,
        email="admin.rbac@smartsoil.vn",
        role="ADMIN",
        full_name="Admin User",
    )
    tech_user, headers_tech = create_auth_user(
        db_session,
        email="tech.rbac@smartsoil.vn",
        role="TECHNICIAN",
        full_name="Tech User",
    )
    target, _ = create_auth_user(
        db_session,
        email="victim.pii@smartsoil.vn",
        role="USER",
        full_name="Trần Văn Bí Mật",
    )
    target.phone = "+84988777666"
    db_session.commit()

    seed_devices_for_user(db_session, target, "ESP32-SA-DEL-01")
    db_session.add(Farm(owner_user_id=target.id, name="Vườn Bí Mật"))
    db_session.commit()

    # ADMIN và TECHNICIAN bị chặn 403
    assert (
        client.post(
            f"/api/v1/admin/users/{target.id}/delete",
            headers=headers_admin,
            json={"reason": "Admin không được xóa tài khoản"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/admin/users/{target.id}/delete",
            headers=headers_tech,
            json={"reason": "Tech không được xóa tài khoản"},
        ).status_code
        == 403
    )

    overview_before = client.get("/api/v1/admin/overview", headers=headers_sa).json()
    assert overview_before["total_users"] == 4
    assert overview_before["active_users"] == 4
    assert overview_before["staff_users"] == 3

    # SUPER_ADMIN xóa thành công
    resp = client.post(
        f"/api/v1/admin/users/{target.id}/delete",
        headers=headers_sa,
        json={"reason": "Xóa dữ liệu theo yêu cầu Nghị định 13/2023", "keep_anonymized_soil_data": False},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["user_id"] == target.id
    assert data["account_status"] == "DELETED"
    assert data["unbound_devices_count"] == 1

    db_session.expire_all()

    # Ownership log là FORCE_UNBOUND
    own_log = (
        db_session.query(DeviceOwnershipLog)
        .filter_by(device_id="ESP32-SA-DEL-01", action="FORCE_UNBOUND")
        .one()
    )
    assert own_log.performed_by_user_id == super_admin.id

    # Audit log không chứa PII của target
    audit = (
        db_session.query(AdminAuditLog)
        .filter_by(action="ADMIN_DELETED_USER", target_user_id=target.id)
        .one()
    )
    assert audit.actor_user_id == super_admin.id
    assert "victim.pii@smartsoil.vn" not in audit.summary
    assert "Trần Văn Bí Mật" not in audit.summary
    assert "+84988777666" not in audit.summary

    # Danh sách mặc định ẩn tài khoản DELETED
    default_list = client.get("/api/v1/admin/users", headers=headers_sa)
    assert default_list.status_code == 200
    assert target.id not in {u["id"] for u in default_list.json()}

    # Bộ lọc UNVERIFIED cũng không chứa tombstone DELETED
    unverified_list = client.get("/api/v1/admin/users?account_status=UNVERIFIED", headers=headers_sa)
    assert unverified_list.status_code == 200
    assert target.id not in {u["id"] for u in unverified_list.json()}

    # Bộ lọc DELETED trả về đúng tombstone
    deleted_list = client.get("/api/v1/admin/users?account_status=DELETED", headers=headers_sa)
    assert deleted_list.status_code == 200
    deleted_items = deleted_list.json()
    assert len(deleted_items) == 1
    assert deleted_items[0]["id"] == target.id
    assert deleted_items[0]["account_status"] == "DELETED"
    assert deleted_items[0]["full_name"] == "Tài khoản đã xóa"

    # KPI tổng quan loại trừ tài khoản DELETED
    overview_after = client.get("/api/v1/admin/overview", headers=headers_sa).json()
    assert overview_after["total_users"] == 3
    assert overview_after["active_users"] == 3
    assert overview_after["locked_users"] == 0
    assert overview_after["unverified_users"] == 0
    assert overview_after["staff_users"] == 3

    # Xóa lặp lại hoặc mở khóa tài khoản đã xóa -> 400
    assert (
        client.post(
            f"/api/v1/admin/users/{target.id}/delete",
            headers=headers_sa,
            json={"reason": "Xóa lần hai"},
        ).status_code
        == 400
    )
    assert (
        client.post(
            f"/api/v1/admin/users/{target.id}/unlock",
            headers=headers_sa,
            json={"reason": "Thử mở khóa tombstone"},
        ).status_code
        == 400
    )


def test_notifier_delete_account_and_deleted_status_guard(db_session, monkeypatch):
    sent_messages = []

    class _FakeSMTPSSL:
        def __init__(self, host, port, timeout=10):
            self.host = host
            self.port = port

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def login(self, user, pw):
            return None

        def send_message(self, msg):
            sent_messages.append(msg)

    monkeypatch.setattr(settings, "SMTP_USERNAME", "noreply@smartsoil.vn")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "app-pw")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(smtplib, "SMTP_SSL", _FakeSMTPSSL)

    notifier.send_email_otp("user@smartsoil.vn", "654321", "DELETE_ACCOUNT")
    assert len(sent_messages) == 1
    msg = sent_messages[0]
    assert msg["Subject"] == f"[{settings.SMTP_FROM_NAME}] Mã xác nhận xóa tài khoản: 654321"
    body_text = msg.get_body(preferencelist=("plain",)).get_content()
    assert "vĩnh viễn" in body_text.lower()

    sms_payloads = []

    class _FakeResp:
        status_code = 200

        def json(self):
            return {"status": "success"}

    def _fake_post(url, auth=None, json=None, timeout=10.0):
        sms_payloads.append(json)
        return _FakeResp()

    monkeypatch.setattr(settings, "SPEEDSMS_ACCESS_TOKEN", "speed-token")
    monkeypatch.setattr(httpx, "post", _fake_post)

    notifier.send_sms_otp("+84912345678", "654321", "DELETE_ACCOUNT")
    assert len(sms_payloads) == 1
    assert sms_payloads[0]["content"] == "Ma xac nhan xoa tai khoan IOT_AI_SOIL: 654321. Hieu luc 5 phut."

    deleted_user = User(
        email="deleted_guard@deleted.local",
        full_name="Tài khoản đã xóa",
        is_active=False,
        account_status="DELETED",
    )
    from fastapi import HTTPException

    with pytest.raises(HTTPException) as exc_info:
        ensure_user_active_or_auto_unlock(db_session, deleted_user)
    assert exc_info.value.status_code == 403
    assert exc_info.value.detail == "Tài khoản này đã bị xóa khỏi hệ thống."
