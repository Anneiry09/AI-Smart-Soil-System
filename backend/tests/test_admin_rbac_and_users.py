"""TDD tests cho Task 1: Migration 0012 (4-role RBAC, account lifecycle, admin_audit_logs) và admin/audit.py."""

import importlib.util
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError

from app.modules.auth.models import AdminAuditLog, DeviceOwnershipLog, User
from app.modules.farms.models import Device
from app.modules.telemetry.session_models import MeasurementSession

MIGRATION_0012_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0012_admin_rbac_audit_suspend.py"
)

ACTIVITY_ITEM_KEYS = {
    "id",
    "source",
    "category",
    "action",
    "summary",
    "reason",
    "actor_user_id",
    "actor_email",
    "actor_name",
    "target_type",
    "target_id",
    "target_user_id",
    "metadata",
    "created_at",
}


def _load_migration_0012():
    assert MIGRATION_0012_PATH.exists(), f"Thiếu file migration: {MIGRATION_0012_PATH}"
    spec = importlib.util.spec_from_file_location("migration_0012", MIGRATION_0012_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_migration_0012_metadata_and_constraints(db_session, test_engine):
    mod = _load_migration_0012()
    assert mod.revision == "0012_admin_rbac_audit_suspend"
    assert len(mod.revision) <= 32
    assert mod.down_revision == "0011_auth_otp_google_oauth"

    insp = inspect(test_engine)

    # 1. Kiểm tra 5 cột lifecycle và check constraints trên bảng users
    user_cols = {c["name"]: c for c in insp.get_columns("users")}
    assert {
        "account_status",
        "suspended_until",
        "lock_reason",
        "locked_at",
        "locked_by_user_id",
    }.issubset(user_cols.keys())
    assert user_cols["account_status"]["nullable"] is False
    assert user_cols["suspended_until"]["nullable"] is True
    assert user_cols["lock_reason"]["nullable"] is True
    assert user_cols["locked_at"]["nullable"] is True
    assert user_cols["locked_by_user_id"]["nullable"] is True

    user_checks = {ck["name"] for ck in insp.get_check_constraints("users")}
    assert "ck_users_role" in user_checks
    assert "ck_users_account_status" in user_checks

    # Vai trò hợp lệ: USER, TECHNICIAN, ADMIN, SUPER_ADMIN
    created_users = {}
    for role in ("USER", "TECHNICIAN", "ADMIN", "SUPER_ADMIN"):
        u = User(
            email=f"{role.lower()}@smartsoil.vn",
            password_hash="hash",
            full_name=f"Role {role}",
            role=role,
        )
        db_session.add(u)
        db_session.commit()
        db_session.refresh(u)
        assert u.role == role
        assert u.account_status == "ACTIVE"
        created_users[role] = u

    # Vai trò không hợp lệ bị chặn
    db_session.add(
        User(email="badrole@smartsoil.vn", password_hash="hash", full_name="Bad Role", role="MODERATOR")
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # account_status hợp lệ: ACTIVE, SUSPENDED, BANNED
    now = datetime.now(timezone.utc)
    super_admin = created_users["SUPER_ADMIN"]
    for st in ("ACTIVE", "SUSPENDED", "BANNED"):
        u = User(
            email=f"status-{st.lower()}@smartsoil.vn",
            password_hash="hash",
            full_name=f"Status {st}",
            account_status=st,
            suspended_until=now + timedelta(days=1) if st == "SUSPENDED" else None,
            lock_reason="Kiểm thử khóa" if st != "ACTIVE" else None,
            locked_at=now if st != "ACTIVE" else None,
            locked_by_user_id=super_admin.id if st != "ACTIVE" else None,
        )
        db_session.add(u)
        db_session.commit()
        db_session.refresh(u)
        assert u.account_status == st

    # account_status không hợp lệ bị chặn
    db_session.add(
        User(
            email="badstatus@smartsoil.vn",
            password_hash="hash",
            full_name="Bad Status",
            account_status="DELETED",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # FK locked_by_user_id ON DELETE SET NULL
    suspended_id = (
        db_session.query(User.id).filter(User.email == "status-suspended@smartsoil.vn").scalar()
    )
    db_session.delete(db_session.get(User, super_admin.id))
    db_session.commit()
    db_session.expire_all()
    assert db_session.get(User, suspended_id).locked_by_user_id is None

    # 2. Kiểm tra bảng admin_audit_logs, constraints và indexes
    assert "admin_audit_logs" in set(insp.get_table_names())
    audit_cols = {c["name"]: c for c in insp.get_columns("admin_audit_logs")}
    assert {
        "id",
        "actor_user_id",
        "target_type",
        "target_id",
        "target_user_id",
        "action",
        "summary",
        "reason",
        "metadata_json",
        "created_at",
    }.issubset(audit_cols.keys())
    assert audit_cols["actor_user_id"]["nullable"] is True
    assert audit_cols["target_type"]["nullable"] is False
    assert audit_cols["target_id"]["nullable"] is False
    assert audit_cols["target_user_id"]["nullable"] is True
    assert audit_cols["action"]["nullable"] is False
    assert audit_cols["summary"]["nullable"] is False
    assert audit_cols["reason"]["nullable"] is True
    assert audit_cols["metadata_json"]["nullable"] is True

    audit_checks = {ck["name"] for ck in insp.get_check_constraints("admin_audit_logs")}
    assert "ck_admin_audit_logs_target_type" in audit_checks

    audit_indexes = {idx["name"]: idx for idx in insp.get_indexes("admin_audit_logs")}
    assert "idx_admin_audit_created" in audit_indexes
    assert audit_indexes["idx_admin_audit_created"]["column_names"] == ["created_at"]
    assert audit_indexes["idx_admin_audit_created"].get("column_sorting", {}).get("created_at") == ("desc",)

    assert "idx_admin_audit_target_user_created" in audit_indexes
    assert audit_indexes["idx_admin_audit_target_user_created"]["column_names"] == [
        "target_user_id",
        "created_at",
    ]
    assert audit_indexes["idx_admin_audit_target_user_created"].get("column_sorting", {}).get(
        "created_at"
    ) == ("desc",)

    # target_type sai bị chặn bởi check constraint
    db_session.add(
        AdminAuditLog(
            actor_user_id=None,
            target_type="FARM",
            target_id="1",
            action="TEST",
            summary="Sai target_type",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_migration_0012_upgrade_backfill_and_downgrade(test_engine, db_session):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mod = _load_migration_0012()
    orig_op = mod.op
    try:
        # Downgrade từ head về 0011
        with test_engine.begin() as conn:
            mod.op = Operations(MigrationContext.configure(conn))
            mod.downgrade()

        insp_down = inspect(test_engine)
        assert "admin_audit_logs" not in set(insp_down.get_table_names())
        down_cols = {c["name"] for c in insp_down.get_columns("users")}
        assert "account_status" not in down_cols
        assert "suspended_until" not in down_cols
        assert "lock_reason" not in down_cols
        assert "locked_at" not in down_cols
        assert "locked_by_user_id" not in down_cols

        # Chèn dữ liệu tiền-0012: 1 ADMIN active, 1 USER active, 1 USER inactive
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (email, password_hash, full_name, role, is_active, token_version) "
                    "VALUES "
                    "('legacy-admin@smartsoil.vn', 'h1', 'Legacy Admin', 'ADMIN', TRUE, 1), "
                    "('legacy-active@smartsoil.vn', 'h2', 'Legacy Active', 'USER', TRUE, 1), "
                    "('legacy-locked@smartsoil.vn', 'h3', 'Legacy Locked', 'USER', FALSE, 2)"
                )
            )
            mod.op = Operations(MigrationContext.configure(conn))
            mod.upgrade()

        with test_engine.connect() as conn:
            rows = {
                r["email"]: dict(r)
                for r in conn.execute(
                    text("SELECT email, role, is_active, account_status FROM users")
                ).mappings()
            }
        assert rows["legacy-admin@smartsoil.vn"]["role"] == "SUPER_ADMIN"
        assert rows["legacy-admin@smartsoil.vn"]["account_status"] == "ACTIVE"
        assert rows["legacy-active@smartsoil.vn"]["role"] == "USER"
        assert rows["legacy-active@smartsoil.vn"]["account_status"] == "ACTIVE"
        assert rows["legacy-locked@smartsoil.vn"]["role"] == "USER"
        assert rows["legacy-locked@smartsoil.vn"]["account_status"] == "SUSPENDED"

        # Thêm TECHNICIAN rồi downgrade -> phải ánh xạ SUPER_ADMIN->ADMIN và TECHNICIAN->USER sạch sẽ
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (email, password_hash, full_name, role, is_active, token_version) "
                    "VALUES ('tech@smartsoil.vn', 'h4', 'Tech Staff', 'TECHNICIAN', TRUE, 1)"
                )
            )
            mod.op = Operations(MigrationContext.configure(conn))
            mod.downgrade()

        with test_engine.connect() as conn:
            down_roles = {
                r["email"]: r["role"]
                for r in conn.execute(text("SELECT email, role FROM users")).mappings()
            }
        assert down_roles["legacy-admin@smartsoil.vn"] == "ADMIN"
        assert down_roles["tech@smartsoil.vn"] == "USER"

        # Upgrade lại về 0012 để giữ schema DB test ở head cho các test tiếp theo
        with test_engine.begin() as conn:
            mod.op = Operations(MigrationContext.configure(conn))
            mod.upgrade()

        insp_up = inspect(test_engine)
        assert "admin_audit_logs" in set(insp_up.get_table_names())
        assert "account_status" in {c["name"] for c in insp_up.get_columns("users")}
    finally:
        mod.op = orig_op
        with test_engine.begin() as conn:
            conn.execute(text("TRUNCATE TABLE admin_audit_logs, users RESTART IDENTITY CASCADE"))


def test_record_and_query_admin_audit_logs(db_session):
    from app.modules.admin.audit import (
        list_recent_activity,
        list_user_activity_history,
        record_audit_log,
    )

    farmer = User(
        email="farmer-audit@smartsoil.vn",
        password_hash="h1",
        full_name="Nông dân Audit",
        role="USER",
    )
    admin = User(
        email="admin-audit@smartsoil.vn",
        password_hash="h2",
        full_name="Siêu quản trị Audit",
        role="SUPER_ADMIN",
    )
    dev = Device(device_id="ESP32_AUDIT_01", name="Máy Audit 01")
    db_session.add_all([farmer, admin, dev])
    db_session.commit()
    db_session.refresh(farmer)
    db_session.refresh(admin)

    # 1. record_audit_log chỉ flush, KHÔNG commit -> rollback phải hủy dòng chưa commit
    uncommitted = record_audit_log(
        db_session,
        actor_user_id=admin.id,
        target_type="SYSTEM",
        target_id="rollback-check",
        action="TEMP_ACTION",
        summary="Bản ghi chưa commit",
    )
    assert uncommitted.id is not None
    db_session.rollback()
    assert db_session.query(AdminAuditLog).count() == 0

    # 2. Tạo chuỗi sự kiện với mốc thời gian tăng dần để kiểm tra thứ tự newest-first & bộ lọc category
    base_ts = datetime(2026, 12, 19, 10, 0, 0, tzinfo=timezone.utc)

    log_register = record_audit_log(
        db_session,
        actor_user_id=farmer.id,
        target_type="USER",
        target_id=str(farmer.id),
        target_user_id=farmer.id,
        action="USER_REGISTERED",
        summary="Người dùng đăng ký tài khoản mới",
    )
    log_register.created_at = base_ts + timedelta(minutes=1)

    own_log = DeviceOwnershipLog(
        device_id=dev.device_id,
        user_id=farmer.id,
        action="CLAIMED",
        performed_by_user_id=farmer.id,
        note="Nông dân quét QR nhận máy",
        created_at=base_ts + timedelta(minutes=2),
    )
    db_session.add(own_log)

    log_provision = record_audit_log(
        db_session,
        actor_user_id=admin.id,
        target_type="DEVICE",
        target_id=dev.device_id,
        action="DEVICE_PROVISIONED",
        summary=f"Cấp phát thiết bị {dev.device_id}",
        metadata={"device_id": dev.device_id},
    )
    log_provision.created_at = base_ts + timedelta(minutes=3)

    log_suspend = record_audit_log(
        db_session,
        actor_user_id=admin.id,
        target_type="USER",
        target_id=str(farmer.id),
        target_user_id=farmer.id,
        action="ADMIN_SUSPENDED_USER",
        summary="Tạm khóa tài khoản nông dân 24 giờ",
        reason="Spam yêu cầu đo liên tục",
        metadata={"duration_hours": 24},
    )
    log_suspend.created_at = base_ts + timedelta(minutes=4)

    log_system = record_audit_log(
        db_session,
        actor_user_id=admin.id,
        target_type="SYSTEM",
        target_id="rbac-policy",
        action="SYSTEM_CONFIG_UPDATED",
        summary="Cập nhật cấu hình kiểm toán hệ thống",
    )
    log_system.created_at = base_ts + timedelta(minutes=5)

    sess = MeasurementSession(
        device_id=dev.device_id,
        owner_user_id=farmer.id,
        session_name="Đo vườn sầu riêng sáng",
        environment_type="field_production",
        is_field_soil=True,
        is_active=False,
        started_at=base_ts + timedelta(minutes=6),
        ended_at=base_ts + timedelta(minutes=20),
        notes="Đất hơi khô",
    )
    db_session.add(sess)
    db_session.commit()

    # Kiểm tra list_recent_activity category="all"
    all_items = list_recent_activity(db_session, category="all", limit=30)
    assert len(all_items) == 5
    for item in all_items:
        assert set(item.keys()) == ACTIVITY_ITEM_KEYS
    assert [i["action"] for i in all_items] == [
        "SYSTEM_CONFIG_UPDATED",
        "ADMIN_SUSPENDED_USER",
        "DEVICE_PROVISIONED",
        "CLAIMED",
        "USER_REGISTERED",
    ]
    assert all_items[1]["reason"] == "Spam yêu cầu đo liên tục"
    assert all_items[1]["actor_email"] == admin.email
    assert all_items[1]["actor_name"] == admin.full_name
    assert all_items[1]["metadata"] == {"duration_hours": 24}

    # Kiểm tra limit truncation
    top2 = list_recent_activity(db_session, category="all", limit=2)
    assert [i["action"] for i in top2] == ["SYSTEM_CONFIG_UPDATED", "ADMIN_SUSPENDED_USER"]

    # Kiểm tra category="users"
    user_items = list_recent_activity(db_session, category="users", limit=30)
    assert [i["action"] for i in user_items] == ["ADMIN_SUSPENDED_USER", "USER_REGISTERED"]

    # Kiểm tra category="devices" (gộp AdminAuditLog target_type=DEVICE + DeviceOwnershipLog)
    device_items = list_recent_activity(db_session, category="devices", limit=30)
    assert [i["action"] for i in device_items] == ["DEVICE_PROVISIONED", "CLAIMED"]
    assert {i["source"] for i in device_items} == {"audit", "ownership"}

    # Kiểm tra category="admin" (chỉ gồm hành động quản trị, loại trừ tự đăng ký & claim của nông dân)
    admin_items = list_recent_activity(db_session, category="admin", limit=30)
    assert [i["action"] for i in admin_items] == [
        "SYSTEM_CONFIG_UPDATED",
        "ADMIN_SUSPENDED_USER",
        "DEVICE_PROVISIONED",
    ]

    # Kiểm tra list_user_activity_history cho farmer: gộp session + audit (target/actor) + ownership
    farmer_history = list_user_activity_history(db_session, user_id=farmer.id, limit=40)
    assert [i["source"] for i in farmer_history] == ["session", "audit", "ownership", "audit"]
    assert [i["action"] for i in farmer_history] == [
        "MEASUREMENT_SESSION",
        "ADMIN_SUSPENDED_USER",
        "CLAIMED",
        "USER_REGISTERED",
    ]
    for item in farmer_history:
        assert set(item.keys()) == ACTIVITY_ITEM_KEYS

    # Kiểm tra list_user_activity_history cho admin (actor_user_id == admin.id)
    admin_history = list_user_activity_history(db_session, user_id=admin.id, limit=2)
    assert len(admin_history) == 2
    assert [i["action"] for i in admin_history] == ["SYSTEM_CONFIG_UPDATED", "ADMIN_SUSPENDED_USER"]


# ===========================================================================
# Task 2 Tests: 4-Role RBAC, Auto-Unlock Expired Suspensions, Reset Deep-Link
#               & Auth Lifecycle Audit Logs
# ===========================================================================


def test_expired_suspension_auto_unlocks_on_login_while_old_token_stays_invalid(
    client, db_session
):
    from app.core.security import hash_password

    user = User(
        email="expired-suspend@smartsoil.vn",
        password_hash=hash_password("ValidPass#2026"),
        full_name="Nông dân Hết Hạn Khóa",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        token_version=1,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    # Đăng nhập lần đầu để lấy cặp token trước khi bị tạm khóa
    first_login = client.post(
        "/api/v1/auth/login",
        json={"email": "expired-suspend@smartsoil.vn", "password": "ValidPass#2026"},
    )
    assert first_login.status_code == 200, first_login.text
    old_tokens = first_login.json()
    old_headers = {"Authorization": f"Bearer {old_tokens['access_token']}"}

    # Mô phỏng bị tạm khóa đã hết hạn (suspended_until = now - 10s) và đã bump token_version
    now = datetime.now(timezone.utc)
    user.account_status = "SUSPENDED"
    user.is_active = False
    user.suspended_until = now - timedelta(seconds=10)
    user.lock_reason = "Tạm khóa kiểm thử tự động mở"
    user.locked_at = now - timedelta(hours=2)
    user.token_version = int(user.token_version) + 1
    db_session.commit()

    # Token cũ bị thu hồi phải luôn trả 401 và KHÔNG tự mở khóa bản ghi DB
    old_me = client.get("/api/v1/auth/me", headers=old_headers)
    assert old_me.status_code == 401
    old_refresh = client.post(
        "/api/v1/auth/refresh",
        json={"refresh_token": old_tokens["refresh_token"]},
    )
    assert old_refresh.status_code == 401

    db_session.expire_all()
    still_suspended = db_session.get(User, user.id)
    assert still_suspended.account_status == "SUSPENDED"
    assert still_suspended.is_active is False

    # Đăng nhập mới sau khi hết hạn tạm khóa -> tự khôi phục ACTIVE & trả 200
    fresh_login = client.post(
        "/api/v1/auth/login",
        json={"email": "expired-suspend@smartsoil.vn", "password": "ValidPass#2026"},
    )
    assert fresh_login.status_code == 200, fresh_login.text
    fresh_data = fresh_login.json()
    assert fresh_data["user"]["account_status"] == "ACTIVE"
    assert fresh_data["user"]["is_active"] is True

    db_session.expire_all()
    restored = db_session.get(User, user.id)
    assert restored.account_status == "ACTIVE"
    assert restored.is_active is True
    assert restored.suspended_until is None
    assert restored.lock_reason is None
    assert restored.locked_at is None
    assert restored.locked_by_user_id is None

    # Token mới hợp lệ, nhưng token trước khi khóa vẫn bị từ chối 401
    new_me = client.get(
        "/api/v1/auth/me",
        headers={"Authorization": f"Bearer {fresh_data['access_token']}"},
    )
    assert new_me.status_code == 200
    assert new_me.json()["account_status"] == "ACTIVE"
    assert client.get("/api/v1/auth/me", headers=old_headers).status_code == 401


def test_active_suspension_and_permanent_ban_block_login_refresh_and_me_with_clear_reason(
    client, db_session, monkeypatch
):
    from app.core.config import settings
    from app.core.security import hash_password
    from app.modules.auth import google_oauth

    email = "locked-lifecycle@smartsoil.vn"
    user = User(
        email=email,
        password_hash=hash_password("ValidPass#2026"),
        full_name="Nông dân Bị Khóa",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        google_sub="google-sub-locked-01",
        token_version=1,
    )
    db_session.add(user)
    db_session.commit()
    db_session.refresh(user)

    tokens = client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": "ValidPass#2026"},
    ).json()
    auth_headers = {"Authorization": f"Bearer {tokens['access_token']}"}

    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", ["test-google-client-id"])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda _token: {
            "sub": "google-sub-locked-01",
            "email": email,
            "email_verified": True,
            "name": "Nông dân Bị Khóa",
        },
    )

    # 1. Active SUSPENDED (chưa hết hạn) -> 403 kèm thông báo "tạm khóa" + lý do trên /login, /refresh, /me, /google
    suspend_reason = "Gửi dữ liệu sai lệch liên tục"
    user.account_status = "SUSPENDED"
    user.is_active = False
    user.suspended_until = datetime.now(timezone.utc) + timedelta(hours=24)
    user.lock_reason = suspend_reason
    db_session.commit()

    suspend_checks = [
        client.post("/api/v1/auth/login", json={"email": email, "password": "ValidPass#2026"}),
        client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}),
        client.get("/api/v1/auth/me", headers=auth_headers),
        client.post("/api/v1/auth/google", json={"id_token": "fake-google-id-token-123456"}),
    ]
    for resp in suspend_checks:
        assert resp.status_code == 403, resp.text
        detail = resp.json()["detail"]
        assert "tạm khóa" in detail.lower()
        assert suspend_reason in detail

    # 2. Permanent BANNED -> 403 kèm thông báo "khóa vĩnh viễn" + lý do trên /login, /refresh, /me, /google
    ban_reason = "Vi phạm nghiêm trọng chính sách sử dụng"
    user.account_status = "BANNED"
    user.is_active = False
    user.suspended_until = None
    user.lock_reason = ban_reason
    db_session.commit()

    ban_checks = [
        client.post("/api/v1/auth/login", json={"email": email, "password": "ValidPass#2026"}),
        client.post("/api/v1/auth/refresh", json={"refresh_token": tokens["refresh_token"]}),
        client.get("/api/v1/auth/me", headers=auth_headers),
        client.post("/api/v1/auth/google", json={"id_token": "fake-google-id-token-123456"}),
    ]
    for resp in ban_checks:
        assert resp.status_code == 403, resp.text
        detail = resp.json()["detail"]
        assert "khóa vĩnh viễn" in detail.lower()
        assert ban_reason in detail


def test_rbac_dependencies_enforce_staff_admin_and_super_admin_tiers(client, db_session):
    from fastapi import APIRouter, Depends

    from app.modules.auth.dependencies import (
        ADMIN_ROLES,
        STAFF_ROLES,
        require_admin,
        require_staff,
        require_super_admin,
    )
    from main import app
    from tests.conftest import create_auth_user

    assert STAFF_ROLES == ("SUPER_ADMIN", "ADMIN", "TECHNICIAN")
    assert ADMIN_ROLES == ("SUPER_ADMIN", "ADMIN")

    probe_router = APIRouter()

    @probe_router.get("/api/v1/_test_rbac_staff")
    def _probe_staff(u: User = Depends(require_staff)):
        return {"role": u.role}

    @probe_router.get("/api/v1/_test_rbac_admin")
    def _probe_admin(u: User = Depends(require_admin)):
        return {"role": u.role}

    @probe_router.get("/api/v1/_test_rbac_super")
    def _probe_super(u: User = Depends(require_super_admin)):
        return {"role": u.role}

    probe_paths = {
        "/api/v1/_test_rbac_staff",
        "/api/v1/_test_rbac_admin",
        "/api/v1/_test_rbac_super",
    }
    app.include_router(probe_router)
    try:
        role_headers = {}
        for role in ("USER", "TECHNICIAN", "ADMIN", "SUPER_ADMIN"):
            _, headers = create_auth_user(
                db_session,
                email=f"rbac-{role.lower()}@smartsoil.vn",
                role=role,
                full_name=f"User {role}",
            )
            role_headers[role] = headers

        expected = {
            "USER": (403, 403, 403),
            "TECHNICIAN": (200, 403, 403),
            "ADMIN": (200, 200, 403),
            "SUPER_ADMIN": (200, 200, 200),
        }
        for role, (exp_staff, exp_admin, exp_super) in expected.items():
            hdrs = role_headers[role]
            assert client.get("/api/v1/_test_rbac_staff", headers=hdrs).status_code == exp_staff
            assert client.get("/api/v1/_test_rbac_admin", headers=hdrs).status_code == exp_admin
            assert client.get("/api/v1/_test_rbac_super", headers=hdrs).status_code == exp_super
    finally:
        app.router.routes[:] = [
            route for route in app.router.routes if getattr(route, "path", "") not in probe_paths
        ]


def test_reset_password_email_includes_web_deep_link(monkeypatch):
    import html
    import smtplib
    from unittest.mock import MagicMock

    from app.core.config import settings
    from app.modules.auth.notifier import send_email_otp

    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.gmail.com")
    monkeypatch.setattr(settings, "SMTP_PORT", 465)
    monkeypatch.setattr(settings, "SMTP_USERNAME", "noreply@example.com")
    monkeypatch.setattr(settings, "SMTP_PASSWORD", "dummy-secret")
    monkeypatch.setattr(settings, "SMTP_FROM_NAME", "IOT_AI_SOIL")
    monkeypatch.setattr(settings, "PUBLIC_WEB_URL", "https://smartsoil.duckdns.org/")

    mock_server = MagicMock()
    mock_ssl_cls = MagicMock()
    mock_ssl_cls.return_value.__enter__.return_value = mock_server
    monkeypatch.setattr(smtplib, "SMTP_SSL", mock_ssl_cls)

    send_email_otp("user@example.com", "654321", "RESET_PASSWORD")

    sent_msg = mock_server.send_message.call_args.args[0]
    plain_content = sent_msg.get_body(preferencelist=("plain",)).get_content()
    html_content = sent_msg.get_body(preferencelist=("html",)).get_content()

    expected_link = "https://smartsoil.duckdns.org/?auth=reset&identifier=user%40example.com"
    assert expected_link in plain_content
    assert "/?auth=reset&identifier=user%40example.com" in plain_content
    assert expected_link in html.unescape(html_content)
    assert "/?auth=reset&identifier=user%40example.com" in html.unescape(html_content)

    # REGISTER email không đính kèm deep-link đặt lại mật khẩu
    mock_server.reset_mock()
    send_email_otp("user@example.com", "123456", "REGISTER")
    reg_msg = mock_server.send_message.call_args.args[0]
    assert "/?auth=reset" not in reg_msg.get_body(preferencelist=("plain",)).get_content()
    assert "/?auth=reset" not in html.unescape(
        reg_msg.get_body(preferencelist=("html",)).get_content()
    )


def test_auth_lifecycle_events_written_to_admin_audit_logs(client, db_session, monkeypatch):
    from app.core.config import settings
    from app.modules.admin.audit import USER_SELF_AUTH_ACTIONS
    from app.modules.auth import google_oauth

    email = "audit-auth-flow@smartsoil.vn"

    # 1. Register -> USER_REGISTERED
    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": "InitPassword#2026",
            "full_name": "Nông dân Audit Auth",
        },
    )
    assert reg_resp.status_code == 201, reg_resp.text
    reg_code = client.captured_otps[-1]["code"]

    db_session.expire_all()
    user = db_session.query(User).filter(User.email == email).first()
    assert user is not None

    # 2. Verify OTP -> USER_VERIFIED_OTP
    verify_resp = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": email, "code": reg_code, "channel": "email"},
    )
    assert verify_resp.status_code == 200, verify_resp.text

    # 3. Google Sign-In -> USER_GOOGLE_LOGIN
    monkeypatch.setattr(settings, "GOOGLE_CLIENT_IDS", ["test-google-client-id"])
    monkeypatch.setattr(
        google_oauth,
        "verify_google_id_token",
        lambda _token: {
            "sub": "google-sub-audit-flow-01",
            "email": email,
            "email_verified": True,
            "name": "Nông dân Audit Auth",
        },
    )
    google_resp = client.post(
        "/api/v1/auth/google",
        json={"id_token": "fake-google-id-token-audit-123"},
    )
    assert google_resp.status_code == 200, google_resp.text

    # 4. Forgot + Reset password -> USER_PASSWORD_RESET
    forgot_resp = client.post(
        "/api/v1/auth/forgot-password",
        json={"identifier": email, "channel": "email"},
    )
    assert forgot_resp.status_code == 200, forgot_resp.text
    reset_code = client.captured_otps[-1]["code"]

    reset_resp = client.post(
        "/api/v1/auth/reset-password",
        json={
            "identifier": email,
            "channel": "email",
            "code": reset_code,
            "new_password": "NewPassword#2026",
        },
    )
    assert reset_resp.status_code == 200, reset_resp.text

    db_session.expire_all()
    logs = (
        db_session.query(AdminAuditLog)
        .filter(AdminAuditLog.target_user_id == user.id)
        .order_by(AdminAuditLog.id.asc())
        .all()
    )
    actions = [log.action for log in logs]
    assert set(actions) == set(USER_SELF_AUTH_ACTIONS)
    assert actions == [
        "USER_REGISTERED",
        "USER_VERIFIED_OTP",
        "USER_GOOGLE_LOGIN",
        "USER_PASSWORD_RESET",
    ]
    for log in logs:
        assert log.target_type == "USER"
        assert log.target_id == str(user.id)
        assert log.target_user_id == user.id
        assert log.actor_user_id == user.id
