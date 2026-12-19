"""admin_rbac_audit_suspend

Revision ID: 0012_admin_rbac_audit_suspend
Revises: 0011_auth_otp_google_oauth
Create Date: 2026-12-19 01:40:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0012_admin_rbac_audit_suspend"
down_revision: Union[str, Sequence[str], None] = "0011_auth_otp_google_oauth"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Mở rộng ck_users_role lên 4 vai trò và thăng hạng ADMIN cũ thành SUPER_ADMIN
    op.drop_constraint("ck_users_role", "users", type_="check")
    op.create_check_constraint(
        "ck_users_role",
        "users",
        "role IN ('USER', 'TECHNICIAN', 'ADMIN', 'SUPER_ADMIN')",
    )
    op.execute(sa.text("UPDATE users SET role = 'SUPER_ADMIN' WHERE role = 'ADMIN'"))

    # 2. Bổ sung 5 cột quản lý vòng đời tài khoản (tạm khóa có hạn / khóa vĩnh viễn / lý do)
    op.add_column(
        "users",
        sa.Column("account_status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
    )
    op.add_column("users", sa.Column("suspended_until", sa.DateTime(timezone=True), nullable=True))
    op.add_column("users", sa.Column("lock_reason", sa.Text(), nullable=True))
    op.add_column("users", sa.Column("locked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "users",
        sa.Column(
            "locked_by_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
    )
    op.create_check_constraint(
        "ck_users_account_status",
        "users",
        "account_status IN ('ACTIVE', 'SUSPENDED', 'BANNED')",
    )
    op.execute(sa.text("UPDATE users SET account_status = 'SUSPENDED' WHERE is_active = FALSE"))

    # 3. Tạo bảng nhật ký kiểm toán quản trị admin_audit_logs
    op.create_table(
        "admin_audit_logs",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "actor_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("target_type", sa.String(length=20), nullable=False),
        sa.Column("target_id", sa.String(length=100), nullable=False),
        sa.Column(
            "target_user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("action", sa.String(length=50), nullable=False),
        sa.Column("summary", sa.String(length=255), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("metadata_json", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint(
            "target_type IN ('USER', 'DEVICE', 'SYSTEM')",
            name="ck_admin_audit_logs_target_type",
        ),
    )
    op.create_index(
        "idx_admin_audit_created",
        "admin_audit_logs",
        [sa.text("created_at DESC")],
        unique=False,
    )
    op.create_index(
        "idx_admin_audit_target_user_created",
        "admin_audit_logs",
        ["target_user_id", sa.text("created_at DESC")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_admin_audit_target_user_created", table_name="admin_audit_logs")
    op.drop_index("idx_admin_audit_created", table_name="admin_audit_logs")
    op.drop_table("admin_audit_logs")

    op.drop_constraint("ck_users_account_status", "users", type_="check")
    op.drop_column("users", "locked_by_user_id")
    op.drop_column("users", "locked_at")
    op.drop_column("users", "lock_reason")
    op.drop_column("users", "suspended_until")
    op.drop_column("users", "account_status")

    op.drop_constraint("ck_users_role", "users", type_="check")
    op.execute(sa.text("UPDATE users SET role = 'ADMIN' WHERE role = 'SUPER_ADMIN'"))
    op.execute(sa.text("UPDATE users SET role = 'USER' WHERE role = 'TECHNICIAN'"))
    op.create_check_constraint("ck_users_role", "users", "role IN ('USER', 'ADMIN')")
