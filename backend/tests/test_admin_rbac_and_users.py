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


# ===========================================================================
# Task 3 Tests: Admin User Management & Lifecycle API
# ===========================================================================


def test_admin_users_multi_condition_search_and_filters(client, db_session):
    from tests.conftest import create_auth_user, seed_devices_for_user

    _, super_headers = create_auth_user(
        db_session,
        email="root@smartsoil.vn",
        role="SUPER_ADMIN",
        full_name="Siêu quản trị",
    )

    base_dt = datetime(2026, 12, 10, 8, 0, 0, tzinfo=timezone.utc)

    u_active_dev = User(
        email="an.nguyen@smartsoil.vn",
        password_hash="h1",
        full_name="Nguyễn Văn An",
        phone="84901234567",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        phone_verified=False,
        created_at=base_dt,
    )
    u_suspended = User(
        email="binh.tran@smartsoil.vn",
        password_hash="h2",
        full_name="Trần Thị Bình",
        phone="84912345678",
        role="USER",
        is_active=False,
        account_status="SUSPENDED",
        suspended_until=datetime.now(timezone.utc) + timedelta(hours=12),
        lock_reason="Tạm khóa kiểm tra",
        email_verified=True,
        created_at=base_dt + timedelta(days=2),
    )
    u_banned = User(
        email="cuong.le@smartsoil.vn",
        password_hash="h3",
        full_name="Lê Minh Cường",
        phone=None,
        role="USER",
        is_active=False,
        account_status="BANNED",
        lock_reason="Vi phạm quy định",
        email_verified=True,
        created_at=base_dt + timedelta(days=4),
    )
    u_unverified = User(
        email="dung.pham@smartsoil.vn",
        password_hash=None,
        full_name="Phạm Quốc Dũng",
        phone="84987654321",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=False,
        phone_verified=False,
        google_sub="google-sub-dung-01",
        created_at=base_dt + timedelta(days=6),
    )
    db_session.add_all([u_active_dev, u_suspended, u_banned, u_unverified])
    db_session.commit()
    for u in (u_active_dev, u_suspended, u_banned, u_unverified):
        db_session.refresh(u)

    seed_devices_for_user(db_session, u_active_dev, "ESP32_FLT_01")

    # 1. Tìm kiếm theo tên, email, SĐT (bao gồm cả dạng 0901... hoặc 84901...)
    res_q_name = client.get("/api/v1/admin/users?q=Nguyễn Văn An", headers=super_headers)
    assert res_q_name.status_code == 200, res_q_name.text
    assert [u["email"] for u in res_q_name.json()] == ["an.nguyen@smartsoil.vn"]

    res_q_phone = client.get("/api/v1/admin/users?q=0987654321", headers=super_headers)
    assert res_q_phone.status_code == 200
    assert [u["email"] for u in res_q_phone.json()] == ["dung.pham@smartsoil.vn"]
    dung_item = res_q_phone.json()[0]
    assert dung_item["has_google"] is True
    assert dung_item["has_password"] is False
    assert dung_item["email_verified"] is False
    assert dung_item["phone_verified"] is False

    res_q_email = client.get("/api/v1/admin/users?q=binh.tran", headers=super_headers)
    assert res_q_email.status_code == 200
    assert [u["email"] for u in res_q_email.json()] == ["binh.tran@smartsoil.vn"]

    # 2. Lọc theo account_status: ACTIVE / SUSPENDED / BANNED / UNVERIFIED
    res_susp = client.get("/api/v1/admin/users?account_status=SUSPENDED", headers=super_headers)
    assert res_susp.status_code == 200
    assert [u["email"] for u in res_susp.json()] == ["binh.tran@smartsoil.vn"]

    res_ban = client.get("/api/v1/admin/users?account_status=BANNED", headers=super_headers)
    assert res_ban.status_code == 200
    assert [u["email"] for u in res_ban.json()] == ["cuong.le@smartsoil.vn"]

    res_unv = client.get("/api/v1/admin/users?account_status=UNVERIFIED", headers=super_headers)
    assert res_unv.status_code == 200
    assert [u["email"] for u in res_unv.json()] == ["dung.pham@smartsoil.vn"]

    res_act = client.get("/api/v1/admin/users?account_status=ACTIVE&role=USER", headers=super_headers)
    assert res_act.status_code == 200
    assert {u["email"] for u in res_act.json()} == {
        "an.nguyen@smartsoil.vn",
        "dung.pham@smartsoil.vn",
    }

    # 3. Lọc theo verified=true / false và has_device=true / false
    res_v_false = client.get("/api/v1/admin/users?verified=false", headers=super_headers)
    assert res_v_false.status_code == 200
    assert [u["email"] for u in res_v_false.json()] == ["dung.pham@smartsoil.vn"]

    res_has_dev = client.get("/api/v1/admin/users?has_device=true", headers=super_headers)
    assert res_has_dev.status_code == 200
    assert [u["email"] for u in res_has_dev.json()] == ["an.nguyen@smartsoil.vn"]
    assert res_has_dev.json()[0]["owned_device_count"] == 1

    res_no_dev = client.get("/api/v1/admin/users?has_device=false&role=USER", headers=super_headers)
    assert res_no_dev.status_code == 200
    assert {u["email"] for u in res_no_dev.json()} == {
        "binh.tran@smartsoil.vn",
        "cuong.le@smartsoil.vn",
        "dung.pham@smartsoil.vn",
    }

    # 4. Lọc theo khoảng ngày đăng ký registered_from .. registered_to
    res_range = client.get(
        "/api/v1/admin/users?role=USER&registered_from=2026-12-11&registered_to=2026-12-15",
        headers=super_headers,
    )
    assert res_range.status_code == 200, res_range.text
    assert {u["email"] for u in res_range.json()} == {
        "binh.tran@smartsoil.vn",
        "cuong.le@smartsoil.vn",
    }


def test_admin_user_detail_returns_profile_devices_counts_and_activity_history(client, db_session):
    from app.modules.admin.audit import record_audit_log
    from app.modules.farms.models import Farm
    from app.modules.telemetry.models import TelemetryRecord
    from tests.conftest import create_auth_user, seed_devices_for_user

    admin, admin_headers = create_auth_user(
        db_session,
        email="admin-detail@smartsoil.vn",
        role="SUPER_ADMIN",
        full_name="Admin Detail",
    )
    farmer, _ = create_auth_user(
        db_session,
        email="farmer-detail@smartsoil.vn",
        role="USER",
        full_name="Nông dân Chi tiết",
    )
    devices_map = seed_devices_for_user(db_session, farmer, "ESP32_DET_01")
    dev, _ = devices_map["ESP32_DET_01"]
    dev.last_seen_at = datetime.now(timezone.utc)
    db_session.add(dev)

    farm = Farm(owner_user_id=farmer.id, name="Vườn Sầu Riêng A")
    db_session.add(farm)
    db_session.flush()

    rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=farmer.id,
        moisture=50.0,
        temperature=27.5,
        ec=600.0,
        ph=6.4,
        nitrogen=80.0,
        phosphorus=35.0,
        potassium=110.0,
        data_quality="VALID",
        is_field_soil=True,
    )
    db_session.add(rec)
    db_session.add(
        DeviceOwnershipLog(
            device_id=dev.device_id,
            user_id=farmer.id,
            action="CLAIMED",
            performed_by_user_id=farmer.id,
            note="Quét QR gắn thiết bị",
        )
    )
    record_audit_log(
        db_session,
        actor_user_id=admin.id,
        target_type="USER",
        target_id=str(farmer.id),
        target_user_id=farmer.id,
        action="ADMIN_VERIFIED_USER",
        summary="Admin xác thực thủ công",
    )
    db_session.commit()

    resp = client.get(f"/api/v1/admin/users/{farmer.id}", headers=admin_headers)
    assert resp.status_code == 200, resp.text
    detail = resp.json()

    assert detail["id"] == farmer.id
    assert detail["email"] == "farmer-detail@smartsoil.vn"
    assert detail["full_name"] == "Nông dân Chi tiết"
    assert detail["account_status"] == "ACTIVE"
    assert detail["owned_device_count"] == 1
    assert detail["farm_count"] == 1
    assert detail["telemetry_count"] == 1
    assert len(detail["owned_devices"]) == 1
    assert detail["owned_devices"][0]["device_id"] == "ESP32_DET_01"
    assert detail["owned_devices"][0]["is_online"] is True
    assert len(detail["recent_activities"]) >= 2
    actions = {a["action"] for a in detail["recent_activities"]}
    assert {"ADMIN_VERIFIED_USER", "CLAIMED"}.issubset(actions)

    # User không tồn tại -> 404
    assert client.get("/api/v1/admin/users/999999", headers=admin_headers).status_code == 404


def test_admin_create_and_edit_user_normalizes_phone_clears_empty_and_returns_409_on_conflicts(
    client, db_session
):
    from tests.conftest import create_auth_user

    _, admin_headers = create_auth_user(
        db_session,
        email="admin-crud@smartsoil.vn",
        role="ADMIN",
        full_name="Admin CRUD",
    )

    # 1. Tạo user mới với SĐT chưa chuẩn hóa (+84 901-234-567), cố chèn role='SUPER_ADMIN' vẫn phải là USER
    create_resp = client.post(
        "/api/v1/admin/users",
        json={
            "email": "Farmer.New@SmartSoil.VN",
            "password": "StrongPassword#2026",
            "full_name": "  Nguyễn Văn Mới  ",
            "phone": "+84 901-234-567",
            "auto_verify_email": True,
            "role": "SUPER_ADMIN",
        },
        headers=admin_headers,
    )
    assert create_resp.status_code == 201, create_resp.text
    u1 = create_resp.json()
    assert u1["email"] == "farmer.new@smartsoil.vn"
    assert u1["full_name"] == "Nguyễn Văn Mới"
    assert u1["phone"] == "84901234567"
    assert u1["role"] == "USER"
    assert u1["email_verified"] is True
    assert u1["account_status"] == "ACTIVE"

    # Tạo user thứ 2 không có SĐT (phone="") -> phải lưu NULL, không trùng unique index
    create_u2 = client.post(
        "/api/v1/admin/users",
        json={
            "email": "farmer2@smartsoil.vn",
            "password": "StrongPassword#2026",
            "full_name": "Nông dân Hai",
            "phone": "",
            "auto_verify_email": False,
        },
        headers=admin_headers,
    )
    assert create_u2.status_code == 201, create_u2.text
    u2 = create_u2.json()
    assert u2["phone"] is None
    assert u2["email_verified"] is False

    # Trùng email (không phân biệt hoa/thường) -> 409 Conflict (không bao giờ 500)
    dup_email = client.post(
        "/api/v1/admin/users",
        json={
            "email": "FARMER.NEW@smartsoil.vn",
            "password": "StrongPassword#2026",
            "full_name": "Trùng Email",
        },
        headers=admin_headers,
    )
    assert dup_email.status_code == 409

    # Trùng SĐT (nhập dạng 0901234567 chuẩn hóa ra 84901234567) -> 409 Conflict
    dup_phone = client.post(
        "/api/v1/admin/users",
        json={
            "email": "farmer3@smartsoil.vn",
            "password": "StrongPassword#2026",
            "full_name": "Trùng SĐT",
            "phone": "0901 234 567",
        },
        headers=admin_headers,
    )
    assert dup_phone.status_code == 409

    # 2. Chỉnh sửa user 1: đổi tên (bỏ qua phone -> giữ nguyên phone cũ)
    patch_name = client.patch(
        f"/api/v1/admin/users/{u1['id']}",
        json={"full_name": "Nguyễn Văn Mới Đã Sửa"},
        headers=admin_headers,
    )
    assert patch_name.status_code == 200, patch_name.text
    assert patch_name.json()["full_name"] == "Nguyễn Văn Mới Đã Sửa"
    assert patch_name.json()["phone"] == "84901234567"

    # Chỉnh sửa user 1: xóa SĐT bằng chuỗi rỗng "" -> lưu NULL (không lỗi uq_users_phone_not_null dù u2 cũng NULL)
    clear_phone = client.patch(
        f"/api/v1/admin/users/{u1['id']}",
        json={"phone": ""},
        headers=admin_headers,
    )
    assert clear_phone.status_code == 200, clear_phone.text
    assert clear_phone.json()["phone"] is None

    db_session.expire_all()
    assert db_session.get(User, u1["id"]).phone is None

    # Chỉnh sửa user 2 với SĐT mới chưa chuẩn hóa -> lưu 84909998877
    edit_phone = client.patch(
        f"/api/v1/admin/users/{u2['id']}",
        json={"phone": "0909-998-877"},
        headers=admin_headers,
    )
    assert edit_phone.status_code == 200, edit_phone.text
    assert edit_phone.json()["phone"] == "84909998877"

    # Chỉnh sửa user 1 sang email hoặc SĐT của user 2 -> 409 Conflict
    conflict_email = client.patch(
        f"/api/v1/admin/users/{u1['id']}",
        json={"email": "FARMER2@smartsoil.vn"},
        headers=admin_headers,
    )
    assert conflict_email.status_code == 409

    conflict_phone = client.patch(
        f"/api/v1/admin/users/{u1['id']}",
        json={"phone": "+84 909 998 877"},
        headers=admin_headers,
    )
    assert conflict_phone.status_code == 409

    # Kiểm tra audit logs đã ghi ADMIN_CREATED_USER và ADMIN_UPDATED_USER
    db_session.expire_all()
    actions = [
        log.action
        for log in db_session.query(AdminAuditLog)
        .filter(AdminAuditLog.target_user_id == u1["id"])
        .order_by(AdminAuditLog.id.asc())
        .all()
    ]
    assert "ADMIN_CREATED_USER" in actions
    assert "ADMIN_UPDATED_USER" in actions


def test_admin_manual_verify_and_send_reset_password_otp_respects_channel_and_cooldown(
    client, db_session, monkeypatch
):
    from app.core.config import settings
    from tests.conftest import create_auth_user

    _, admin_headers = create_auth_user(
        db_session,
        email="admin-verify@smartsoil.vn",
        role="ADMIN",
        full_name="Admin Verify",
    )

    # Tạo user chưa xác thực và chưa có SĐT
    target = User(
        email="verify-target@smartsoil.vn",
        password_hash="h1",
        full_name="Người dùng Cần Xác Thực",
        phone=None,
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=False,
        phone_verified=False,
    )
    db_session.add(target)
    db_session.commit()
    db_session.refresh(target)

    # 1. Manual verify: rỗng cả 2 trường -> 422
    empty_verify = client.post(
        f"/api/v1/admin/users/{target.id}/verify",
        json={"reason": "Không có gì thay đổi"},
        headers=admin_headers,
    )
    assert empty_verify.status_code == 422

    # Xác thực SĐT khi user chưa có SĐT -> 422
    bad_phone_verify = client.post(
        f"/api/v1/admin/users/{target.id}/verify",
        json={"phone_verified": True},
        headers=admin_headers,
    )
    assert bad_phone_verify.status_code == 422

    # Xác thực email thành công -> 200 + ghi ADMIN_VERIFIED_USER
    ok_email_verify = client.post(
        f"/api/v1/admin/users/{target.id}/verify",
        json={"email_verified": True, "reason": "Đã xác minh qua tổng đài"},
        headers=admin_headers,
    )
    assert ok_email_verify.status_code == 200, ok_email_verify.text
    assert ok_email_verify.json()["email_verified"] is True

    # 2. Gửi đặt lại mật khẩu qua SMS khi user không có SĐT -> 422
    sms_no_phone = client.post(
        f"/api/v1/admin/users/{target.id}/send-reset-password",
        json={"channel": "sms"},
        headers=admin_headers,
    )
    assert sms_no_phone.status_code == 422

    # 3. Khi SMTP chưa cấu hình -> 503 và không ghi audit log giả
    orig_smtp_user = settings.SMTP_USERNAME
    monkeypatch.setattr(settings, "SMTP_USERNAME", "")
    smtp_off = client.post(
        f"/api/v1/admin/users/{target.id}/send-reset-password",
        json={"channel": "email"},
        headers=admin_headers,
    )
    assert smtp_off.status_code == 503
    monkeypatch.setattr(settings, "SMTP_USERNAME", orig_smtp_user)

    db_session.expire_all()
    assert (
        db_session.query(AdminAuditLog)
        .filter(
            AdminAuditLog.target_user_id == target.id,
            AdminAuditLog.action == "ADMIN_SENT_PASSWORD_RESET",
        )
        .count()
        == 0
    )

    # 4. Gửi đặt lại mật khẩu qua Email -> 200, có OTP trong captured_otps và ghi 1 dòng audit
    sent_count_before = len(client.captured_otps)
    ok_reset = client.post(
        f"/api/v1/admin/users/{target.id}/send-reset-password",
        json={"channel": "email", "reason": "Hỗ trợ khách hàng quên mật khẩu"},
        headers=admin_headers,
    )
    assert ok_reset.status_code == 200, ok_reset.text
    reset_body = ok_reset.json()
    assert reset_body["channel"] == "email"
    assert reset_body["requires_verification"] is True
    assert len(client.captured_otps) == sent_count_before + 1
    assert client.captured_otps[-1]["purpose"] == "RESET_PASSWORD"
    assert client.captured_otps[-1]["destination"] == "verify-target@smartsoil.vn"

    db_session.expire_all()
    assert (
        db_session.query(AdminAuditLog)
        .filter(
            AdminAuditLog.target_user_id == target.id,
            AdminAuditLog.action == "ADMIN_SENT_PASSWORD_RESET",
        )
        .count()
        == 1
    )

    # 5. Gửi lặp lại trong vòng 60s -> 429 kèm Retry-After và KHÔNG ghi thêm dòng audit
    dup_reset = client.post(
        f"/api/v1/admin/users/{target.id}/send-reset-password",
        json={"channel": "email"},
        headers=admin_headers,
    )
    assert dup_reset.status_code == 429
    assert "retry-after" in {k.lower() for k in dup_reset.headers.keys()}

    db_session.expire_all()
    assert (
        db_session.query(AdminAuditLog)
        .filter(
            AdminAuditLog.target_user_id == target.id,
            AdminAuditLog.action == "ADMIN_SENT_PASSWORD_RESET",
        )
        .count()
        == 1
    )


def test_admin_suspend_ban_unlock_and_force_logout_lifecycle(client, db_session):
    from app.core.security import hash_password
    from tests.conftest import create_auth_user

    _, admin_headers = create_auth_user(
        db_session,
        email="admin-life@smartsoil.vn",
        role="ADMIN",
        full_name="Admin Lifecycle",
    )

    farmer_email = "farmer-life@smartsoil.vn"
    farmer_pw = "FarmerPass#2026"
    farmer = User(
        email=farmer_email,
        password_hash=hash_password(farmer_pw),
        full_name="Nông dân Vòng Đời",
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        token_version=1,
    )
    db_session.add(farmer)
    db_session.commit()
    db_session.refresh(farmer)

    login1 = client.post(
        "/api/v1/auth/login", json={"email": farmer_email, "password": farmer_pw}
    )
    assert login1.status_code == 200
    headers1 = {"Authorization": f"Bearer {login1.json()['access_token']}"}

    # 1. Suspend với duration_hours=24 và lý do bắt buộc
    susp_resp = client.post(
        f"/api/v1/admin/users/{farmer.id}/suspend",
        json={"duration_hours": 24, "reason": "Nghi ngờ chia sẻ tài khoản bất thường"},
        headers=admin_headers,
    )
    assert susp_resp.status_code == 200, susp_resp.text
    susp_data = susp_resp.json()
    assert susp_data["account_status"] == "SUSPENDED"
    assert susp_data["is_active"] is False
    assert susp_data["suspended_until"] is not None
    assert susp_data["lock_reason"] == "Nghi ngờ chia sẻ tài khoản bất thường"

    # JWT cũ bị thu hồi tức thì (401), đăng nhập mới bị chặn (403 kèm lý do)
    assert client.get("/api/v1/auth/me", headers=headers1).status_code == 401
    blocked_login = client.post(
        "/api/v1/auth/login", json={"email": farmer_email, "password": farmer_pw}
    )
    assert blocked_login.status_code == 403
    assert "Nghi ngờ chia sẻ tài khoản bất thường" in blocked_login.json()["detail"]

    # 2. Unlock -> hoạt động trở lại, đăng nhập mới thành công
    unlock_resp = client.post(
        f"/api/v1/admin/users/{farmer.id}/unlock",
        json={"reason": "Đã xác minh chủ tài khoản"},
        headers=admin_headers,
    )
    assert unlock_resp.status_code == 200, unlock_resp.text
    assert unlock_resp.json()["account_status"] == "ACTIVE"
    assert unlock_resp.json()["is_active"] is True
    assert unlock_resp.json()["suspended_until"] is None
    assert unlock_resp.json()["lock_reason"] is None

    login2 = client.post(
        "/api/v1/auth/login", json={"email": farmer_email, "password": farmer_pw}
    )
    assert login2.status_code == 200, login2.text
    headers2 = {"Authorization": f"Bearer {login2.json()['access_token']}"}

    # 3. Force logout -> thu hồi JWT cũ (401) nhưng tài khoản vẫn ACTIVE và đăng nhập lại được ngay
    fl_resp = client.post(
        f"/api/v1/admin/users/{farmer.id}/force-logout",
        json={"reason": "Thu hồi phiên khi mất thiết bị"},
        headers=admin_headers,
    )
    assert fl_resp.status_code == 200, fl_resp.text
    fl_data = fl_resp.json()
    assert fl_data["user_id"] == farmer.id
    assert fl_data["email"] == farmer_email
    assert fl_data["token_version"] == 3

    assert client.get("/api/v1/auth/me", headers=headers2).status_code == 401
    login3 = client.post(
        "/api/v1/auth/login", json={"email": farmer_email, "password": farmer_pw}
    )
    assert login3.status_code == 200, login3.text
    assert login3.json()["user"]["account_status"] == "ACTIVE"

    # 4. Ban vĩnh viễn -> account_status == 'BANNED', suspended_until is None
    ban_resp = client.post(
        f"/api/v1/admin/users/{farmer.id}/ban",
        json={"reason": "Lạm dụng hệ thống nghiêm trọng"},
        headers=admin_headers,
    )
    assert ban_resp.status_code == 200, ban_resp.text
    ban_data = ban_resp.json()
    assert ban_data["account_status"] == "BANNED"
    assert ban_data["is_active"] is False
    assert ban_data["suspended_until"] is None
    assert ban_data["lock_reason"] == "Lạm dụng hệ thống nghiêm trọng"

    banned_login = client.post(
        "/api/v1/auth/login", json={"email": farmer_email, "password": farmer_pw}
    )
    assert banned_login.status_code == 403
    assert "khóa vĩnh viễn" in banned_login.json()["detail"].lower()

    # Audit log đầy đủ 4 hành động lifecycle
    db_session.expire_all()
    actions = [
        log.action
        for log in db_session.query(AdminAuditLog)
        .filter(AdminAuditLog.target_user_id == farmer.id)
        .order_by(AdminAuditLog.id.asc())
        .all()
    ]
    assert actions == [
        "ADMIN_SUSPENDED_USER",
        "ADMIN_UNLOCKED_USER",
        "ADMIN_FORCE_LOGOUT_USER",
        "ADMIN_BANNED_USER",
    ]


def test_role_boundaries_block_technician_and_prevent_admin_mutating_admin_or_self(
    client, db_session
):
    from tests.conftest import create_auth_user

    super_admin, super_headers = create_auth_user(
        db_session,
        email="super-boundary@smartsoil.vn",
        role="SUPER_ADMIN",
        full_name="Super Boundary",
    )
    admin1, admin1_headers = create_auth_user(
        db_session,
        email="admin1-boundary@smartsoil.vn",
        role="ADMIN",
        full_name="Admin 1",
    )
    admin2, _ = create_auth_user(
        db_session,
        email="admin2-boundary@smartsoil.vn",
        role="ADMIN",
        full_name="Admin 2",
    )
    _, tech_headers = create_auth_user(
        db_session,
        email="tech-boundary@smartsoil.vn",
        role="TECHNICIAN",
        full_name="Technician",
    )
    farmer, _ = create_auth_user(
        db_session,
        email="farmer-boundary@smartsoil.vn",
        role="USER",
        full_name="Farmer",
    )

    # 1. TECHNICIAN bị chặn 403 trên tất cả endpoint /api/v1/admin/users*
    tech_checks = [
        ("GET", "/api/v1/admin/users", None),
        ("GET", f"/api/v1/admin/users/{farmer.id}", None),
        (
            "POST",
            "/api/v1/admin/users",
            {
                "email": "tech-try@smartsoil.vn",
                "password": "StrongPassword#2026",
                "full_name": "Try",
            },
        ),
        ("PATCH", f"/api/v1/admin/users/{farmer.id}", {"full_name": "Hack"}),
        ("POST", f"/api/v1/admin/users/{farmer.id}/verify", {"email_verified": True}),
        ("POST", f"/api/v1/admin/users/{farmer.id}/send-reset-password", {"channel": "email"}),
        ("POST", f"/api/v1/admin/users/{farmer.id}/suspend", {"reason": "Không có quyền"}),
        ("POST", f"/api/v1/admin/users/{farmer.id}/ban", {"reason": "Không có quyền"}),
        ("POST", f"/api/v1/admin/users/{farmer.id}/unlock", {}),
        ("POST", f"/api/v1/admin/users/{farmer.id}/force-logout", {}),
        ("PATCH", f"/api/v1/admin/users/{farmer.id}/status", {"is_active": False}),
    ]
    for method, path, body in tech_checks:
        r = client.request(method, path, json=body, headers=tech_headers)
        assert r.status_code == 403, f"Expected 403 for TECHNICIAN on {method} {path}, got {r.status_code}"

    # 2. ADMIN bị chặn 403 khi thao tác lên ADMIN khác hoặc SUPER_ADMIN
    for target in (admin2, super_admin):
        assert (
            client.patch(
                f"/api/v1/admin/users/{target.id}",
                json={"full_name": "Đổi tên trái phép"},
                headers=admin1_headers,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/admin/users/{target.id}/suspend",
                json={"reason": "Cố khóa quản trị viên"},
                headers=admin1_headers,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/admin/users/{target.id}/ban",
                json={"reason": "Cố ban quản trị viên"},
                headers=admin1_headers,
            ).status_code
            == 403
        )
        assert (
            client.post(
                f"/api/v1/admin/users/{target.id}/force-logout",
                json={"reason": "Cố đăng xuất quản trị viên"},
                headers=admin1_headers,
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/admin/users/{target.id}/status",
                json={"is_active": False},
                headers=admin1_headers,
            ).status_code
            == 403
        )

    # 3. SUPER_ADMIN tự khóa / tự ban chính mình -> 400
    self_susp = client.post(
        f"/api/v1/admin/users/{super_admin.id}/suspend",
        json={"reason": "Tự khóa chính mình"},
        headers=super_headers,
    )
    assert self_susp.status_code == 400
    assert "tự khóa" in self_susp.json()["detail"].lower()

    self_ban = client.post(
        f"/api/v1/admin/users/{super_admin.id}/ban",
        json={"reason": "Tự ban chính mình"},
        headers=super_headers,
    )
    assert self_ban.status_code == 400
    assert "tự khóa" in self_ban.json()["detail"].lower()

    # 4. SUPER_ADMIN có quyền khóa ADMIN thường thành công (200)
    super_susp_admin = client.post(
        f"/api/v1/admin/users/{admin2.id}/suspend",
        json={"reason": "Tạm khóa Admin 2 để kiểm toán"},
        headers=super_headers,
    )
    assert super_susp_admin.status_code == 200, super_susp_admin.text
    assert super_susp_admin.json()["account_status"] == "SUSPENDED"

