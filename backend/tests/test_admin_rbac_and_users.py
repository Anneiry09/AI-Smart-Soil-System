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
