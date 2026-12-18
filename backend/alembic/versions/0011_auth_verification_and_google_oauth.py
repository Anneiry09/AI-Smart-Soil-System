"""auth_verification_and_google_oauth

Revision ID: 0011_auth_verification_and_google_oauth
Revises: 0010_auth_and_device_binding
Create Date: 2026-12-18 09:35:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0011_auth_verification_and_google_oauth"
down_revision: Union[str, Sequence[str], None] = "0010_auth_and_device_binding"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=True)
    op.add_column("users", sa.Column("email_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("phone_verified", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("users", sa.Column("google_sub", sa.String(length=128), nullable=True))
    op.add_column(
        "users",
        sa.Column("preferred_otp_channel", sa.String(length=10), nullable=False, server_default="email"),
    )
    op.create_check_constraint(
        "ck_users_preferred_otp_channel",
        "users",
        "preferred_otp_channel IN ('email', 'sms')",
    )
    op.create_index("ix_users_google_sub", "users", ["google_sub"], unique=True)
    op.create_index(
        "uq_users_phone_not_null",
        "users",
        ["phone"],
        unique=True,
        postgresql_where=sa.text("phone IS NOT NULL"),
    )

    # Đánh dấu các tài khoản đã tồn tại trước migration là đã xác thực email để tránh bị khóa đăng nhập
    op.execute(sa.text("UPDATE users SET email_verified = TRUE"))

    op.create_table(
        "auth_otp_codes",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "user_id",
            sa.Integer(),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("purpose", sa.String(length=20), nullable=False),
        sa.Column("channel", sa.String(length=10), nullable=False),
        sa.Column("destination", sa.String(length=255), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("max_attempts", sa.Integer(), nullable=False, server_default="5"),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("purpose IN ('REGISTER', 'RESET_PASSWORD')", name="ck_auth_otp_codes_purpose"),
        sa.CheckConstraint("channel IN ('email', 'sms')", name="ck_auth_otp_codes_channel"),
    )
    op.create_index("ix_auth_otp_codes_user_id", "auth_otp_codes", ["user_id"], unique=False)
    op.create_index(
        "idx_auth_otp_dest_purpose_created",
        "auth_otp_codes",
        ["destination", "purpose", sa.text("created_at DESC")],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_auth_otp_dest_purpose_created", table_name="auth_otp_codes")
    op.drop_index("ix_auth_otp_codes_user_id", table_name="auth_otp_codes")
    op.drop_table("auth_otp_codes")

    op.drop_index("uq_users_phone_not_null", table_name="users")
    op.drop_index("ix_users_google_sub", table_name="users")
    op.drop_constraint("ck_users_preferred_otp_channel", "users", type_="check")
    op.drop_column("users", "preferred_otp_channel")
    op.drop_column("users", "google_sub")
    op.drop_column("users", "phone_verified")
    op.drop_column("users", "email_verified")
    op.alter_column("users", "password_hash", existing_type=sa.String(length=255), nullable=False)
