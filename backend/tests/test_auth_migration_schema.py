"""TDD tests cho schema Auth, Device Ownership Logs, extended owner_user_id/claim_code, migration 0010 và reset_database."""

import importlib.util
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import bcrypt
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.modules.auth.models import DeviceOwnershipLog, User
from app.modules.farms.models import Device, DeviceWifiCommand, Farm, Zone, _generate_default_claim_code
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession

CLAIM_CODE_PATTERN = re.compile(r"^NT-[ABCDEFGHJKLMNPQRSTUVWXYZ23456789]{6}$")

MIGRATION_0010_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0010_auth_and_device_binding.py"
)
MIGRATION_0011_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0011_auth_otp_google_oauth.py"
)


def _load_migration(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _load_migration_0010():
    return _load_migration("migration_0010", MIGRATION_0010_PATH)


def _make_user(
    db_session,
    email: str = "farmer@example.com",
    role: str = "USER",
    full_name: str = "Nông dân A",
    phone: str | None = "0901234567",
) -> User:
    pw_hash = bcrypt.hashpw(b"SecretPass123!", bcrypt.gensalt()).decode("utf-8")
    user = User(
        email=email,
        password_hash=pw_hash,
        full_name=full_name,
        phone=phone,
        role=role,
    )
    db_session.add(user)
    db_session.flush()
    return user


def test_users_table_columns_defaults_and_constraints(db_session, test_engine):
    insp = inspect(test_engine)
    assert "users" in set(insp.get_table_names())

    cols = {c["name"]: c for c in insp.get_columns("users")}
    assert {
        "id",
        "email",
        "password_hash",
        "full_name",
        "phone",
        "role",
        "is_active",
        "token_version",
        "created_at",
        "updated_at",
    }.issubset(cols.keys())
    assert cols["email"]["nullable"] is False
    assert cols["password_hash"]["nullable"] is True
    assert cols["full_name"]["nullable"] is False
    assert cols["phone"]["nullable"] is True
    assert cols["role"]["nullable"] is False
    assert cols["is_active"]["nullable"] is False
    assert cols["token_version"]["nullable"] is False

    check_names = {ck["name"] for ck in insp.get_check_constraints("users")}
    assert "ck_users_role" in check_names

    u1 = _make_user(db_session, email="user1@smartsoil.vn")
    db_session.commit()
    db_session.refresh(u1)

    assert u1.id is not None
    assert u1.role == "USER"
    assert u1.is_active is True
    assert u1.token_version == 1
    assert u1.created_at is not None
    assert u1.updated_at is not None

    # UNIQUE(email)
    db_session.add(
        User(
            email="user1@smartsoil.vn",
            password_hash="hash2",
            full_name="Trùng Email",
            role="USER",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # ck_users_role nhận 4 vai trò: USER | TECHNICIAN | ADMIN | SUPER_ADMIN
    for idx, valid_role in enumerate(("TECHNICIAN", "ADMIN", "SUPER_ADMIN"), start=1):
        u_role = _make_user(
            db_session,
            email=f"role-{idx}@smartsoil.vn",
            role=valid_role,
            phone=f"090123456{idx}",
        )
        db_session.commit()
        db_session.refresh(u_role)
        assert u_role.role == valid_role

    # ck_users_role từ chối vai trò không hợp lệ (vd: SUPERADMIN, MODERATOR)
    for bad_role in ("SUPERADMIN", "MODERATOR"):
        db_session.add(
            User(
                email=f"invalid-{bad_role.lower()}@smartsoil.vn",
                password_hash="hash3",
                full_name="Sai Role",
                role=bad_role,
            )
        )
        with pytest.raises(IntegrityError):
            db_session.commit()
        db_session.rollback()


def test_device_ownership_logs_constraints_fks_and_index(db_session, test_engine):
    insp = inspect(test_engine)
    assert "device_ownership_logs" in set(insp.get_table_names())

    cols = {c["name"]: c for c in insp.get_columns("device_ownership_logs")}
    assert {
        "id",
        "device_id",
        "user_id",
        "action",
        "performed_by_user_id",
        "note",
        "created_at",
    }.issubset(cols.keys())

    check_names = {ck["name"] for ck in insp.get_check_constraints("device_ownership_logs")}
    assert "ck_ownership_logs_action" in check_names

    idx_map = {idx["name"]: idx for idx in insp.get_indexes("device_ownership_logs")}
    assert "idx_ownership_logs_device_created" in idx_map
    assert idx_map["idx_ownership_logs_device_created"]["column_names"] == ["device_id", "created_at"]
    assert idx_map["idx_ownership_logs_device_created"].get("column_sorting", {}).get("created_at") == ("desc",)

    owner = _make_user(db_session, email="owner@smartsoil.vn", phone="0901234567")
    admin = _make_user(db_session, email="admin@smartsoil.vn", role="ADMIN", phone="0901234568")
    dev = Device(device_id="ESP32_LOG_01", name="Máy Log 01")
    db_session.add(dev)
    db_session.commit()

    log = DeviceOwnershipLog(
        device_id=dev.device_id,
        user_id=owner.id,
        action="FORCE_UNBOUND",
        performed_by_user_id=admin.id,
        note="Khách hàng mất SĐT",
    )
    db_session.add(log)
    db_session.commit()
    db_session.refresh(log)
    log_id = log.id
    owner_id = owner.id
    admin_id = admin.id
    assert log_id is not None

    # Sai action phải bị chặn bởi ck_ownership_logs_action
    db_session.add(
        DeviceOwnershipLog(
            device_id=dev.device_id,
            user_id=owner_id,
            action="HACKED",
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # ON UPDATE CASCADE trên devices.device_id
    db_session.execute(
        text("UPDATE devices SET device_id = 'ESP32_LOG_01_RENAMED' WHERE device_id = 'ESP32_LOG_01'")
    )
    db_session.commit()
    db_session.expire_all()
    refreshed_log = db_session.get(DeviceOwnershipLog, log_id)
    assert refreshed_log is not None
    assert refreshed_log.device_id == "ESP32_LOG_01_RENAMED"

    # ON DELETE SET NULL khi xóa user
    db_session.delete(db_session.get(User, owner_id))
    db_session.commit()
    db_session.expire_all()
    refreshed_log = db_session.get(DeviceOwnershipLog, log_id)
    assert refreshed_log.user_id is None
    assert refreshed_log.performed_by_user_id == admin_id

    # ON DELETE CASCADE khi xóa device
    db_session.execute(text("DELETE FROM devices WHERE device_id = 'ESP32_LOG_01_RENAMED'"))
    db_session.commit()
    db_session.expunge_all()
    assert db_session.query(DeviceOwnershipLog).filter_by(id=log_id).count() == 0


def test_extended_owner_columns_claim_code_generator_and_composite_indexes(db_session, test_engine):
    # Kiểm tra generator _generate_default_claim_code sinh đúng định dạng NT-XXXXXX không ký tự dễ nhầm
    generated_codes = {_generate_default_claim_code() for _ in range(30)}
    assert len(generated_codes) > 1
    for code in generated_codes:
        assert CLAIM_CODE_PATTERN.match(code), f"Mã claim_code không hợp lệ: {code}"

    # Device() trong Python tự động có claim_code hợp lệ và duy nhất
    d1 = Device(device_id="ESP32_AUTO_1", name="Auto 1")
    d2 = Device(device_id="ESP32_AUTO_2", name="Auto 2")
    db_session.add_all([d1, d2])
    db_session.commit()
    assert CLAIM_CODE_PATTERN.match(d1.claim_code)
    assert CLAIM_CODE_PATTERN.match(d2.claim_code)
    assert d1.claim_code != d2.claim_code
    assert d1.owner_user_id is None
    assert d1.claimed_at is None

    # Trùng claim_code phải ném IntegrityError
    db_session.add(Device(device_id="ESP32_DUP_CODE", name="Dup", claim_code=d1.claim_code))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Farm bắt buộc có owner_user_id và ON DELETE CASCADE theo user
    user = _make_user(db_session, email="farm-owner@smartsoil.vn")
    farm = Farm(name="Vườn Sầu Riêng", owner_user_id=user.id)
    db_session.add(farm)
    db_session.commit()
    farm_id = farm.id

    db_session.delete(user)
    db_session.commit()
    assert db_session.get(Farm, farm_id) is None

    # Kiểm tra toàn bộ cột mới và composite/partial indexes trên 7 bảng mở rộng
    insp = inspect(test_engine)

    farm_cols = {c["name"]: c for c in insp.get_columns("farms")}
    assert farm_cols["owner_user_id"]["nullable"] is False
    farm_indexes = {idx["name"] for idx in insp.get_indexes("farms")}
    assert "ix_farms_owner_user_id" in farm_indexes

    dev_cols = {c["name"]: c for c in insp.get_columns("devices")}
    assert dev_cols["owner_user_id"]["nullable"] is True
    assert dev_cols["claim_code"]["nullable"] is False
    assert dev_cols["claimed_at"]["nullable"] is True
    dev_indexes = {idx["name"]: idx for idx in insp.get_indexes("devices")}
    assert "ix_devices_owner_user_id" in dev_indexes
    assert any(
        idx["unique"] and idx["column_names"] == ["claim_code"]
        for idx in dev_indexes.values()
    )

    expected_desc_indexes = [
        ("telemetry_records", "idx_telemetry_owner_created", ["owner_user_id", "created_at"], "created_at"),
        (
            "telemetry_records",
            "idx_telemetry_owner_field_ai",
            ["owner_user_id", "device_id", "created_at"],
            "created_at",
        ),
        ("raw_telemetry_records", "idx_raw_owner_created", ["owner_user_id", "created_at"], "created_at"),
        ("soil_batches", "idx_soil_batch_owner_created", ["owner_user_id", "created_at"], "created_at"),
        ("measurement_sessions", "idx_sessions_owner_started", ["owner_user_id", "started_at"], "started_at"),
        ("ai_evaluations", "idx_ai_eval_owner_created", ["owner_user_id", "created_at"], "created_at"),
    ]
    for table_name, idx_name, col_names, desc_col in expected_desc_indexes:
        tbl_cols = {c["name"]: c for c in insp.get_columns(table_name)}
        assert "owner_user_id" in tbl_cols
        assert tbl_cols["owner_user_id"]["nullable"] is True

        tbl_indexes = {idx["name"]: idx for idx in insp.get_indexes(table_name)}
        assert idx_name in tbl_indexes, f"Thiếu index {idx_name} trên bảng {table_name}"
        assert tbl_indexes[idx_name]["column_names"] == col_names
        assert tbl_indexes[idx_name].get("column_sorting", {}).get(desc_col) == ("desc",)

    # Kiểm tra mệnh đề WHERE của partial index idx_telemetry_owner_field_ai từ pg_indexes
    with test_engine.connect() as conn:
        indexdef = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'idx_telemetry_owner_field_ai'")
        ).scalar_one()
    assert "is_field_soil = true" in indexdef.lower()
    assert "data_quality" in indexdef.lower() and "valid" in indexdef.lower()


def test_migration_0010_three_step_sequence_and_metadata():
    mod = _load_migration_0010()
    assert mod.revision == "0010_auth_and_device_binding"
    assert mod.down_revision == "0009_soil_batches_and_raw_timing"
    assert callable(getattr(mod, "run_auth_backfill", None))

    # Kiểm chứng thứ tự nghiêm ngặt 3 bước trong upgrade():
    # Bước 1: add_column nullable=True -> Bước 2: run_auth_backfill -> Bước 3: alter_column nullable=False
    events = []

    class FakeOp:
        def create_table(self, name, *args, **kwargs):
            events.append(("create_table", name))

        def create_index(self, name, table_name, *args, **kwargs):
            events.append(("create_index", table_name, name))

        def create_foreign_key(self, name, source_table, *args, **kwargs):
            events.append(("create_fk", source_table, name))

        def add_column(self, table_name, column):
            events.append(("add_column", table_name, column.name, column.nullable))

        def alter_column(self, table_name, column_name, **kwargs):
            events.append(("alter_column", table_name, column_name, kwargs.get("nullable")))

        def get_bind(self):
            return "FAKE_CONN"

    orig_op = mod.op
    orig_backfill = mod.run_auth_backfill
    try:
        mod.op = FakeOp()
        mod.run_auth_backfill = lambda conn, **kw: events.append(("backfill", conn))
        mod.upgrade()
    finally:
        mod.op = orig_op
        mod.run_auth_backfill = orig_backfill

    idx_add_claim = events.index(("add_column", "devices", "claim_code", True))
    idx_add_farm_owner = events.index(("add_column", "farms", "owner_user_id", True))
    idx_backfill = events.index(("backfill", "FAKE_CONN"))
    idx_alter_claim = events.index(("alter_column", "devices", "claim_code", False))
    idx_alter_farm_owner = events.index(("alter_column", "farms", "owner_user_id", False))

    assert idx_add_claim < idx_backfill < idx_alter_claim
    assert idx_add_farm_owner < idx_backfill < idx_alter_farm_owner


@pytest.mark.parametrize(
    "populated_table",
    [
        "farms",
        "telemetry_records",
        "raw_telemetry_records",
        "soil_batches",
        "measurement_sessions",
        "ai_evaluations",
    ],
)
def test_migration_0010_backfill_fails_fast_when_any_of_6_tables_has_rows_and_no_admin(
    test_engine, db_session, populated_table
):
    """(a) Bất kỳ bảng nào trong 6 bảng có dữ liệu lịch sử (kể cả khi farms rỗng) mà thiếu ADMIN -> RuntimeError."""
    mod = _load_migration_0010()

    with test_engine.begin() as conn:
        conn.execute(text("ALTER TABLE farms ALTER COLUMN owner_user_id DROP NOT NULL"))
        conn.execute(text("ALTER TABLE devices ALTER COLUMN claim_code DROP NOT NULL"))

    try:
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO devices (device_id, name, calibration_config, is_active) "
                    "VALUES ('ESP32_SOIL_01', 'Node 01', '{}'::jsonb, TRUE)"
                )
            )
            if populated_table == "farms":
                conn.execute(text("INSERT INTO farms (name) VALUES ('Vườn Cũ')"))
            elif populated_table == "telemetry_records":
                conn.execute(
                    text(
                        "INSERT INTO telemetry_records (device_id, moisture, temperature, ec, ph) "
                        "VALUES ('ESP32_SOIL_01', 45.0, 27.0, 350.0, 6.5)"
                    )
                )
            elif populated_table == "raw_telemetry_records":
                conn.execute(
                    text(
                        "INSERT INTO raw_telemetry_records (device_id, moisture, temperature, ec, ph) "
                        "VALUES ('ESP32_SOIL_01', 45.0, 27.0, 350.0, 6.5)"
                    )
                )
            elif populated_table == "soil_batches":
                conn.execute(
                    text(
                        "INSERT INTO soil_batches (device_id, control_epoch, batch_seq) "
                        "VALUES ('ESP32_SOIL_01', 1, 0)"
                    )
                )
            elif populated_table == "measurement_sessions":
                conn.execute(
                    text(
                        "INSERT INTO measurement_sessions (device_id, session_name, environment_type, is_active) "
                        "VALUES ('ESP32_SOIL_01', 'Phiên cũ', 'field_production', FALSE)"
                    )
                )
            elif populated_table == "ai_evaluations":
                conn.execute(
                    text(
                        "INSERT INTO ai_evaluations (device_id, health_code, is_anomaly) "
                        "VALUES ('ESP32_SOIL_01', 'GOOD', FALSE)"
                    )
                )

            with pytest.raises(RuntimeError) as exc_info:
                mod.run_auth_backfill(conn, admin_email=None, admin_password=None)

            msg = str(exc_info.value)
            assert "ADMIN_SEED_EMAIL" in msg and "ADMIN_SEED_PASSWORD" in msg
    finally:
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE raw_telemetry_records, soil_batches, device_wifi_commands, "
                    "device_ownership_logs, care_actions, ai_evaluations, telemetry_records, "
                    "measurement_sessions, devices, zones, farms, users RESTART IDENTITY CASCADE"
                )
            )
            conn.execute(text("ALTER TABLE farms ALTER COLUMN owner_user_id SET NOT NULL"))
            conn.execute(text("ALTER TABLE devices ALTER COLUMN claim_code SET NOT NULL"))


def test_migration_0010_backfill_seeds_admin_assigns_all_6_tables_and_is_idempotent(
    test_engine, db_session
):
    """(b) & (c) Backfill gán owner_user_id cho cả 6 bảng, sinh claim_code cho ESP32_SOIL_01, giữ UNCLAIMED và idempotent."""
    mod = _load_migration_0010()

    with test_engine.begin() as conn:
        conn.execute(text("ALTER TABLE farms ALTER COLUMN owner_user_id DROP NOT NULL"))
        conn.execute(text("ALTER TABLE devices ALTER COLUMN claim_code DROP NOT NULL"))

    try:
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO devices (device_id, name, calibration_config, is_active, is_measuring, claim_code) "
                    "VALUES "
                    "('ESP32_SOIL_01', 'Trạm ESP32 01', '{}'::jsonb, TRUE, TRUE, NULL), "
                    "('ESP32_EMPTY_CODE', 'Trạm 02', '{}'::jsonb, TRUE, FALSE, '')"
                )
            )
            conn.execute(text("INSERT INTO farms (name, owner_user_id) VALUES ('Vườn Lịch Sử', NULL)"))
            conn.execute(
                text(
                    "INSERT INTO measurement_sessions (device_id, session_name, environment_type, is_active, owner_user_id) "
                    "VALUES ('ESP32_SOIL_01', 'Phiên Lịch Sử', 'field_production', FALSE, NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO telemetry_records (device_id, moisture, temperature, ec, ph, owner_user_id) "
                    "VALUES ('ESP32_SOIL_01', 50.0, 28.0, 400.0, 6.6, NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO soil_batches (device_id, control_epoch, batch_seq, owner_user_id) "
                    "VALUES ('ESP32_SOIL_01', 1, 0, NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO raw_telemetry_records (device_id, moisture, temperature, ec, ph, owner_user_id) "
                    "VALUES ('ESP32_SOIL_01', 50.0, 28.0, 400.0, 6.6, NULL)"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO ai_evaluations (device_id, health_code, is_anomaly, owner_user_id) "
                    "VALUES ('ESP32_SOIL_01', 'OPTIMAL', FALSE, NULL)"
                )
            )

            admin_id = mod.run_auth_backfill(
                conn,
                admin_email="  Admin@SmartSoil.VN ",
                admin_password="AdminStrongPassword#2026",
                admin_full_name="Quản trị viên Hệ thống",
            )
            assert isinstance(admin_id, int)

            # Kiểm tra tài khoản ADMIN được hash bằng bcrypt (không lưu plain password)
            admin_row = conn.execute(
                text("SELECT email, password_hash, role, is_active, token_version FROM users WHERE id = :id"),
                {"id": admin_id},
            ).mappings().one()
            assert admin_row["email"] == "admin@smartsoil.vn"
            assert admin_row["role"] == "ADMIN"
            assert admin_row["is_active"] is True
            assert admin_row["token_version"] == 1
            assert admin_row["password_hash"] != "AdminStrongPassword#2026"
            assert bcrypt.checkpw(b"AdminStrongPassword#2026", admin_row["password_hash"].encode("utf-8"))

            # Toàn bộ 6 bảng lịch sử được gán owner_user_id = admin_id
            for tbl in (
                "farms",
                "telemetry_records",
                "raw_telemetry_records",
                "soil_batches",
                "measurement_sessions",
                "ai_evaluations",
            ):
                null_cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl} WHERE owner_user_id IS NULL")).scalar_one()
                owned_cnt = conn.execute(
                    text(f"SELECT COUNT(*) FROM {tbl} WHERE owner_user_id = :uid"), {"uid": admin_id}
                ).scalar_one()
                assert null_cnt == 0, f"Bảng {tbl} vẫn còn dòng owner_user_id IS NULL"
                assert owned_cnt == 1, f"Bảng {tbl} chưa gán owner_user_id = admin_id"

            # ESP32_SOIL_01 và ESP32_EMPTY_CODE có claim_code hợp lệ, owner_user_id = NULL, is_measuring = FALSE
            dev_rows = {
                r["device_id"]: r
                for r in conn.execute(
                    text("SELECT device_id, owner_user_id, claim_code, is_measuring FROM devices")
                ).mappings()
            }
            code_1 = dev_rows["ESP32_SOIL_01"]["claim_code"]
            code_2 = dev_rows["ESP32_EMPTY_CODE"]["claim_code"]
            assert CLAIM_CODE_PATTERN.match(code_1)
            assert CLAIM_CODE_PATTERN.match(code_2)
            assert code_1 != code_2
            assert dev_rows["ESP32_SOIL_01"]["owner_user_id"] is None
            assert dev_rows["ESP32_SOIL_01"]["is_measuring"] is False
            assert dev_rows["ESP32_EMPTY_CODE"]["owner_user_id"] is None
            assert dev_rows["ESP32_EMPTY_CODE"]["is_measuring"] is False

            # Bước 3: SET NOT NULL thành công không lỗi
            conn.execute(text("ALTER TABLE farms ALTER COLUMN owner_user_id SET NOT NULL"))
            conn.execute(text("ALTER TABLE devices ALTER COLUMN claim_code SET NOT NULL"))

            # (c) Chạy lại run_auth_backfill lần 2 phải idempotent 100%
            pw_hash_before = admin_row["password_hash"]
            admin_id_2 = mod.run_auth_backfill(
                conn,
                admin_email="admin@smartsoil.vn",
                admin_password="DifferentPasswordShouldNotOverwrite",
            )
            assert admin_id_2 == admin_id
            assert conn.execute(text("SELECT COUNT(*) FROM users")).scalar_one() == 1
            pw_hash_after = conn.execute(
                text("SELECT password_hash FROM users WHERE id = :id"), {"id": admin_id}
            ).scalar_one()
            assert pw_hash_after == pw_hash_before
            code_1_after = conn.execute(
                text("SELECT claim_code FROM devices WHERE device_id = 'ESP32_SOIL_01'")
            ).scalar_one()
            assert code_1_after == code_1
    finally:
        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "TRUNCATE TABLE raw_telemetry_records, soil_batches, device_wifi_commands, "
                    "device_ownership_logs, care_actions, ai_evaluations, telemetry_records, "
                    "measurement_sessions, devices, zones, farms, users RESTART IDENTITY CASCADE"
                )
            )
            conn.execute(text("ALTER TABLE farms ALTER COLUMN owner_user_id SET NOT NULL"))
            conn.execute(text("ALTER TABLE devices ALTER COLUMN claim_code SET NOT NULL"))


def test_reset_database_covers_new_tables_and_keep_users_flag(test_engine, db_session):
    from scripts.reset_database import reset_all_data

    Session = sessionmaker(bind=test_engine)
    now = datetime.now(timezone.utc)

    with Session() as db:
        u = _make_user(db, email="keepme@smartsoil.vn")
        farm = Farm(name="Vườn Reset", owner_user_id=u.id)
        db.add(farm)
        db.flush()
        zone = Zone(farm_id=farm.id, name="Khu A")
        db.add(zone)
        dev = Device(device_id="ESP32_RST_AUTH", name="Reset Auth Node", owner_user_id=u.id)
        db.add(dev)
        db.flush()

        db.add(
            SoilBatch(
                device_id=dev.device_id,
                owner_user_id=u.id,
                control_epoch=1,
                batch_seq=0,
            )
        )
        db.add(
            DeviceWifiCommand(
                device_id=dev.device_id,
                action="switch",
                ssid="VuonWiFi",
                password="secret",
                expires_at=now + timedelta(minutes=5),
            )
        )
        db.add(
            DeviceOwnershipLog(
                device_id=dev.device_id,
                user_id=u.id,
                action="CLAIMED",
                performed_by_user_id=u.id,
            )
        )
        db.commit()

    # Mặc định keep_users=True giữ lại bảng users ngay cả khi keep_devices=False
    summary_keep_users = reset_all_data(test_engine, keep_devices=False)
    assert summary_keep_users["soil_batches"] == 1
    assert summary_keep_users["device_wifi_commands"] == 1
    assert summary_keep_users["device_ownership_logs"] == 1
    assert summary_keep_users["devices"] == 1
    assert summary_keep_users["farms"] == 1
    assert "users" not in summary_keep_users

    with Session() as db:
        assert db.query(User).count() == 1
        assert db.query(SoilBatch).count() == 0
        assert db.query(DeviceWifiCommand).count() == 0
        assert db.query(DeviceOwnershipLog).count() == 0
        assert db.query(Device).count() == 0
        assert db.query(Farm).count() == 0

    # Khi keep_devices=False và keep_users=False -> xóa sạch cả users và reset sequence về 1
    summary_drop_users = reset_all_data(test_engine, keep_devices=False, keep_users=False)
    assert summary_drop_users["users"] == 1

    with Session() as db:
        assert db.query(User).count() == 0
        u_new = _make_user(db, email="fresh@smartsoil.vn")
        db.commit()
        assert u_new.id == 1

    reset_all_data(test_engine, keep_devices=False, keep_users=False)


def test_users_verification_google_oauth_and_partial_phone_index(db_session, test_engine):
    insp = inspect(test_engine)
    cols = {c["name"]: c for c in insp.get_columns("users")}
    assert {
        "email_verified",
        "phone_verified",
        "google_sub",
        "preferred_otp_channel",
    }.issubset(cols.keys())
    assert cols["password_hash"]["nullable"] is True
    assert cols["email_verified"]["nullable"] is False
    assert cols["phone_verified"]["nullable"] is False
    assert cols["google_sub"]["nullable"] is True
    assert cols["preferred_otp_channel"]["nullable"] is False

    check_names = {ck["name"] for ck in insp.get_check_constraints("users")}
    assert "ck_users_preferred_otp_channel" in check_names

    idx_map = {idx["name"]: idx for idx in insp.get_indexes("users")}
    assert "ix_users_google_sub" in idx_map
    assert idx_map["ix_users_google_sub"]["unique"] is True
    assert idx_map["ix_users_google_sub"]["column_names"] == ["google_sub"]

    assert "uq_users_phone_not_null" in idx_map
    assert idx_map["uq_users_phone_not_null"]["unique"] is True
    assert idx_map["uq_users_phone_not_null"]["column_names"] == ["phone"]
    with test_engine.connect() as conn:
        indexdef = conn.execute(
            text("SELECT indexdef FROM pg_indexes WHERE indexname = 'uq_users_phone_not_null'")
        ).scalar_one()
    assert "phone is not null" in indexdef.lower()

    # Google-only user (password_hash=None) và nhiều user phone=None đều hợp lệ
    g1 = User(email="g1@smartsoil.vn", password_hash=None, full_name="Google 1", google_sub="sub-111", phone=None)
    g2 = User(email="g2@smartsoil.vn", password_hash=None, full_name="Google 2", google_sub="sub-222", phone=None)
    db_session.add_all([g1, g2])
    db_session.commit()
    db_session.refresh(g1)
    assert g1.email_verified is False
    assert g1.phone_verified is False
    assert g1.preferred_otp_channel == "email"

    # Trùng google_sub bị chặn
    db_session.add(User(email="g3@smartsoil.vn", password_hash=None, full_name="Dup Sub", google_sub="sub-111"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Trùng phone khác NULL bị chặn
    db_session.add(User(email="p1@smartsoil.vn", password_hash="h", full_name="P1", phone="84901234567"))
    db_session.commit()
    db_session.add(User(email="p2@smartsoil.vn", password_hash="h", full_name="P2", phone="84901234567"))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # preferred_otp_channel chỉ nhận 'email' | 'sms'
    db_session.add(
        User(email="badchan@smartsoil.vn", password_hash="h", full_name="Bad", preferred_otp_channel="zalo")
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_auth_otp_codes_table_constraints_fk_and_index(db_session, test_engine):
    from app.modules.auth.models import AuthOtpCode

    insp = inspect(test_engine)
    assert "auth_otp_codes" in set(insp.get_table_names())

    cols = {c["name"]: c for c in insp.get_columns("auth_otp_codes")}
    assert {
        "id",
        "user_id",
        "purpose",
        "channel",
        "destination",
        "code_hash",
        "attempts",
        "max_attempts",
        "expires_at",
        "consumed_at",
        "created_at",
    }.issubset(cols.keys())
    assert cols["user_id"]["nullable"] is False
    assert cols["destination"]["nullable"] is False
    assert cols["code_hash"]["nullable"] is False
    assert cols["consumed_at"]["nullable"] is True

    check_names = {ck["name"] for ck in insp.get_check_constraints("auth_otp_codes")}
    assert "ck_auth_otp_codes_purpose" in check_names
    assert "ck_auth_otp_codes_channel" in check_names

    idx_map = {idx["name"]: idx for idx in insp.get_indexes("auth_otp_codes")}
    assert "idx_auth_otp_dest_purpose_created" in idx_map
    assert idx_map["idx_auth_otp_dest_purpose_created"]["column_names"] == ["destination", "purpose", "created_at"]
    assert idx_map["idx_auth_otp_dest_purpose_created"].get("column_sorting", {}).get("created_at") == ("desc",)

    user = _make_user(db_session, email="otp@smartsoil.vn", phone=None)
    now = datetime.now(timezone.utc)
    otp = AuthOtpCode(
        user_id=user.id,
        purpose="REGISTER",
        channel="email",
        destination="otp@smartsoil.vn",
        code_hash="a" * 64,
        expires_at=now + timedelta(minutes=5),
    )
    db_session.add(otp)
    db_session.commit()
    db_session.refresh(otp)
    assert otp.id is not None
    assert otp.attempts == 0
    assert otp.max_attempts == 5
    assert otp.consumed_at is None
    assert otp.created_at is not None

    # Sai purpose bị chặn
    db_session.add(
        AuthOtpCode(
            user_id=user.id,
            purpose="LOGIN",
            channel="email",
            destination="otp@smartsoil.vn",
            code_hash="b" * 64,
            expires_at=now + timedelta(minutes=5),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Sai channel bị chặn
    db_session.add(
        AuthOtpCode(
            user_id=user.id,
            purpose="RESET_PASSWORD",
            channel="push",
            destination="otp@smartsoil.vn",
            code_hash="c" * 64,
            expires_at=now + timedelta(minutes=5),
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # ON DELETE CASCADE khi xóa user
    otp_id = otp.id
    db_session.delete(db_session.get(User, user.id))
    db_session.commit()
    db_session.expunge_all()
    assert db_session.query(AuthOtpCode).filter_by(id=otp_id).count() == 0


def test_migration_0011_upgrade_backfill_and_downgrade(test_engine, db_session):
    from alembic.operations import Operations
    from alembic.runtime.migration import MigrationContext

    mod = _load_migration("migration_0011", MIGRATION_0011_PATH)
    assert mod.revision == "0011_auth_otp_google_oauth"
    assert mod.down_revision == "0010_auth_and_device_binding"

    orig_op = mod.op
    try:
        # Downgrade từ head về 0010, chèn user cũ, rồi upgrade() lại để kiểm tra backfill email_verified=TRUE
        with test_engine.begin() as conn:
            mod.op = Operations(MigrationContext.configure(conn))
            mod.downgrade()

        insp_down = inspect(test_engine)
        assert "auth_otp_codes" not in set(insp_down.get_table_names())
        down_cols = {c["name"]: c for c in insp_down.get_columns("users")}
        assert down_cols["password_hash"]["nullable"] is False
        assert "email_verified" not in down_cols
        assert "google_sub" not in down_cols

        with test_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (email, password_hash, full_name, role, is_active, token_version) "
                    "VALUES ('legacy@smartsoil.vn', 'hash', 'Legacy User', 'USER', TRUE, 1)"
                )
            )
            mod.op = Operations(MigrationContext.configure(conn))
            mod.upgrade()

        with test_engine.connect() as conn:
            verified = conn.execute(
                text("SELECT email_verified FROM users WHERE email = 'legacy@smartsoil.vn'")
            ).scalar_one()
        assert verified is True

        insp_up = inspect(test_engine)
        assert "auth_otp_codes" in set(insp_up.get_table_names())
        up_cols = {c["name"]: c for c in insp_up.get_columns("users")}
        assert up_cols["password_hash"]["nullable"] is True
        assert {"email_verified", "phone_verified", "google_sub", "preferred_otp_channel"}.issubset(up_cols.keys())
    finally:
        mod.op = orig_op
        with test_engine.begin() as conn:
            conn.execute(text("TRUNCATE TABLE users RESTART IDENTITY CASCADE"))


def test_seed_default_admin_sets_email_verified_true(db_session, monkeypatch):
    from app.core.config import settings
    from app.modules.auth.service import seed_default_admin

    monkeypatch.setattr(settings, "ADMIN_SEED_EMAIL", "admin-verified@smartsoil.vn")
    monkeypatch.setattr(settings, "ADMIN_SEED_PASSWORD", "AdminPass#2026")
    monkeypatch.setattr(settings, "ADMIN_SEED_FULL_NAME", "Admin Verified")

    admin = seed_default_admin(db_session)
    assert admin is not None
    assert admin.email_verified is True


def test_all_alembic_revisions_fit_varchar_32():
    from alembic.script import ScriptDirectory

    script_dir = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    revisions = list(script_dir.walk_revisions())
    assert revisions, "Không tìm thấy Alembic migration nào"
    for rev in revisions:
        assert len(rev.revision) <= 32, (
            f"Revision {rev.revision!r} dài {len(rev.revision)} ký tự (> VARCHAR(32) của alembic_version.version_num)"
        )
