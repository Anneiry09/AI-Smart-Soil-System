"""auth_and_device_binding

Revision ID: 0010_auth_and_device_binding
Revises: 0009_soil_batches_and_raw_timing
Create Date: 2026-12-17 11:20:00

"""
import os
import secrets
from typing import Optional, Sequence, Union

from alembic import op
import bcrypt
import sqlalchemy as sa

revision: str = "0010_auth_and_device_binding"
down_revision: Union[str, Sequence[str], None] = "0009_soil_batches_and_raw_timing"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CLAIM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
HISTORICAL_TABLES = (
    "farms",
    "telemetry_records",
    "raw_telemetry_records",
    "soil_batches",
    "measurement_sessions",
    "ai_evaluations",
)


def _generate_unique_claim_code(existing_codes: set[str]) -> str:
    while True:
        candidate = "NT-" + "".join(secrets.choice(_CLAIM_CODE_ALPHABET) for _ in range(6))
        if candidate not in existing_codes:
            existing_codes.add(candidate)
            return candidate


def run_auth_backfill(
    conn,
    admin_email: Optional[str] = None,
    admin_password: Optional[str] = None,
    admin_full_name: str = "Quản trị viên Hệ thống",
) -> Optional[int]:
    """
    Backfill idempotent cho migration 0010:
    1. Seed hoặc lấy tài khoản ADMIN (hash mật khẩu bằng bcrypt, tuyệt đối không hardcode mật khẩu).
    2. Kiểm tra cả 6 bảng lịch sử; nếu bất kỳ bảng nào có dòng chưa có owner_user_id mà thiếu ADMIN -> raise RuntimeError.
    3. Gán owner_user_id = admin_id cho mọi dòng lịch sử chưa có chủ trên cả 6 bảng.
    4. Sinh claim_code duy nhất (NT-XXXXXX) cho mọi thiết bị chưa có mã, giữ devices.owner_user_id = NULL và is_measuring = FALSE.
    """
    clean_email = (admin_email or "").strip().lower()
    has_password = bool(admin_password and admin_password.strip())
    clean_full_name = (admin_full_name or "").strip() or "Quản trị viên Hệ thống"

    admin_id: Optional[int] = None
    if clean_email and has_password:
        existing_row = conn.execute(
            sa.text("SELECT id, role, is_active FROM users WHERE LOWER(email) = :email LIMIT 1"),
            {"email": clean_email},
        ).fetchone()
        if existing_row is not None:
            admin_id = int(existing_row[0])
            if existing_row[1] != "ADMIN" or not existing_row[2]:
                conn.execute(
                    sa.text(
                        "UPDATE users SET role = 'ADMIN', is_active = TRUE, updated_at = NOW() WHERE id = :id"
                    ),
                    {"id": admin_id},
                )
        else:
            pw_hash = bcrypt.hashpw(admin_password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")
            inserted_id = conn.execute(
                sa.text(
                    "INSERT INTO users (email, password_hash, full_name, role, is_active, token_version) "
                    "VALUES (:email, :password_hash, :full_name, 'ADMIN', TRUE, 1) RETURNING id"
                ),
                {
                    "email": clean_email,
                    "password_hash": pw_hash,
                    "full_name": clean_full_name,
                },
            ).scalar_one()
            admin_id = int(inserted_id)
    else:
        existing_admin = conn.execute(
            sa.text("SELECT id FROM users WHERE role = 'ADMIN' AND is_active = TRUE ORDER BY id ASC LIMIT 1")
        ).fetchone()
        if existing_admin is not None:
            admin_id = int(existing_admin[0])

    tables_with_unowned_rows = []
    for tbl in HISTORICAL_TABLES:
        cnt = conn.execute(sa.text(f"SELECT COUNT(*) FROM {tbl} WHERE owner_user_id IS NULL")).scalar() or 0
        if int(cnt) > 0:
            tables_with_unowned_rows.append(tbl)

    if tables_with_unowned_rows and admin_id is None:
        raise RuntimeError(
            f"Phát hiện dữ liệu lịch sử chưa có chủ sở hữu trong bảng ({', '.join(tables_with_unowned_rows)}) "
            "nhưng chưa có tài khoản ADMIN và thiếu biến môi trường ADMIN_SEED_EMAIL / ADMIN_SEED_PASSWORD. "
            "Vui lòng thiết lập ADMIN_SEED_EMAIL và ADMIN_SEED_PASSWORD trong backend/.env trước khi chạy migration 0010."
        )

    if admin_id is not None:
        for tbl in HISTORICAL_TABLES:
            conn.execute(
                sa.text(f"UPDATE {tbl} SET owner_user_id = :admin_id WHERE owner_user_id IS NULL"),
                {"admin_id": admin_id},
            )

    existing_codes = {
        str(row[0])
        for row in conn.execute(
            sa.text("SELECT claim_code FROM devices WHERE claim_code IS NOT NULL AND TRIM(claim_code) <> ''")
        ).fetchall()
    }
    devices_missing_code = conn.execute(
        sa.text("SELECT id FROM devices WHERE claim_code IS NULL OR TRIM(claim_code) = '' ORDER BY id ASC")
    ).fetchall()
    for (dev_pk,) in devices_missing_code:
        new_code = _generate_unique_claim_code(existing_codes)
        conn.execute(
            sa.text("UPDATE devices SET claim_code = :code WHERE id = :id"),
            {"code": new_code, "id": int(dev_pk)},
        )

    conn.execute(
        sa.text(
            "UPDATE devices "
            "SET is_measuring = FALSE, target_sample_count = NULL, collected_in_batch = 0 "
            "WHERE owner_user_id IS NULL "
            "  AND (is_measuring = TRUE OR target_sample_count IS NOT NULL OR collected_in_batch <> 0)"
        )
    )

    return admin_id


def upgrade() -> None:
    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("full_name", sa.String(length=120), nullable=False),
        sa.Column("phone", sa.String(length=30), nullable=True),
        sa.Column("role", sa.String(length=20), nullable=False, server_default="USER"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("role IN ('USER', 'ADMIN')", name="ck_users_role"),
    )
    op.create_index("ix_users_email", "users", ["email"], unique=True)

    op.create_table(
        "device_ownership_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "device_id",
            sa.String(length=50),
            sa.ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column(
            "performed_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "action IN ('CLAIMED', 'UNBOUND', 'FORCE_UNBOUND')",
            name="ck_ownership_logs_action",
        ),
    )
    op.create_index("ix_device_ownership_logs_user_id", "device_ownership_logs", ["user_id"], unique=False)
    op.create_index(
        "idx_ownership_logs_device_created",
        "device_ownership_logs",
        ["device_id", sa.text("created_at DESC")],
        unique=False,
    )

    # Bước 1: Thêm các cột mới ở trạng thái NULLABLE
    op.add_column("farms", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.add_column("devices", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.add_column("devices", sa.Column("claim_code", sa.String(length=32), nullable=True))
    op.add_column("devices", sa.Column("claimed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("telemetry_records", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.add_column("raw_telemetry_records", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.add_column("soil_batches", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.add_column("measurement_sessions", sa.Column("owner_user_id", sa.Integer(), nullable=True))
    op.add_column("ai_evaluations", sa.Column("owner_user_id", sa.Integer(), nullable=True))

    # Bước 2: Backfill dữ liệu lịch sử & sinh claim_code cho thiết bị hiện có
    run_auth_backfill(
        op.get_bind(),
        admin_email=os.getenv("ADMIN_SEED_EMAIL"),
        admin_password=os.getenv("ADMIN_SEED_PASSWORD"),
        admin_full_name=os.getenv("ADMIN_SEED_FULL_NAME", "Quản trị viên Hệ thống"),
    )

    # Bước 3: SET NOT NULL, tạo Foreign Keys và Composite/Partial Indexes
    op.alter_column("devices", "claim_code", existing_type=sa.String(length=32), nullable=False)
    op.alter_column("farms", "owner_user_id", existing_type=sa.Integer(), nullable=False)

    op.create_foreign_key(
        "fk_farms_owner_user_id", "farms", "users", ["owner_user_id"], ["id"], ondelete="CASCADE"
    )
    op.create_foreign_key(
        "fk_devices_owner_user_id", "devices", "users", ["owner_user_id"], ["id"], ondelete="SET NULL"
    )
    op.create_foreign_key(
        "fk_telemetry_records_owner_user_id",
        "telemetry_records",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_raw_telemetry_records_owner_user_id",
        "raw_telemetry_records",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_soil_batches_owner_user_id",
        "soil_batches",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_measurement_sessions_owner_user_id",
        "measurement_sessions",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        "fk_ai_evaluations_owner_user_id",
        "ai_evaluations",
        "users",
        ["owner_user_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.create_index("ix_farms_owner_user_id", "farms", ["owner_user_id"], unique=False)
    op.create_index("ix_devices_owner_user_id", "devices", ["owner_user_id"], unique=False)
    op.create_index("uq_devices_claim_code", "devices", ["claim_code"], unique=True)
    op.create_index(
        "idx_telemetry_owner_created",
        "telemetry_records",
        ["owner_user_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_telemetry_owner_field_ai",
        "telemetry_records",
        ["owner_user_id", "device_id", sa.text("created_at DESC")],
        unique=False,
        postgresql_where=sa.text("is_field_soil = true AND data_quality = 'VALID'"),
    )
    op.create_index(
        "idx_raw_owner_created",
        "raw_telemetry_records",
        ["owner_user_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_soil_batch_owner_created",
        "soil_batches",
        ["owner_user_id", sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_sessions_owner_started",
        "measurement_sessions",
        ["owner_user_id", sa.text("started_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_ai_eval_owner_created",
        "ai_evaluations",
        ["owner_user_id", sa.text("created_at DESC")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_ai_eval_owner_created", table_name="ai_evaluations")
    op.drop_index("idx_sessions_owner_started", table_name="measurement_sessions")
    op.drop_index("idx_soil_batch_owner_created", table_name="soil_batches")
    op.drop_index("idx_raw_owner_created", table_name="raw_telemetry_records")
    op.drop_index("idx_telemetry_owner_field_ai", table_name="telemetry_records")
    op.drop_index("idx_telemetry_owner_created", table_name="telemetry_records")
    op.drop_index("uq_devices_claim_code", table_name="devices")
    op.drop_index("ix_devices_owner_user_id", table_name="devices")
    op.drop_index("ix_farms_owner_user_id", table_name="farms")

    op.drop_constraint("fk_ai_evaluations_owner_user_id", "ai_evaluations", type_="foreignkey")
    op.drop_constraint("fk_measurement_sessions_owner_user_id", "measurement_sessions", type_="foreignkey")
    op.drop_constraint("fk_soil_batches_owner_user_id", "soil_batches", type_="foreignkey")
    op.drop_constraint("fk_raw_telemetry_records_owner_user_id", "raw_telemetry_records", type_="foreignkey")
    op.drop_constraint("fk_telemetry_records_owner_user_id", "telemetry_records", type_="foreignkey")
    op.drop_constraint("fk_devices_owner_user_id", "devices", type_="foreignkey")
    op.drop_constraint("fk_farms_owner_user_id", "farms", type_="foreignkey")

    op.drop_column("ai_evaluations", "owner_user_id")
    op.drop_column("measurement_sessions", "owner_user_id")
    op.drop_column("soil_batches", "owner_user_id")
    op.drop_column("raw_telemetry_records", "owner_user_id")
    op.drop_column("telemetry_records", "owner_user_id")
    op.drop_column("devices", "claimed_at")
    op.drop_column("devices", "claim_code")
    op.drop_column("devices", "owner_user_id")
    op.drop_column("farms", "owner_user_id")

    op.drop_index("idx_ownership_logs_device_created", table_name="device_ownership_logs")
    op.drop_index("ix_device_ownership_logs_user_id", table_name="device_ownership_logs")
    op.drop_table("device_ownership_logs")

    op.drop_index("ix_users_email", table_name="users")
    op.drop_table("users")
