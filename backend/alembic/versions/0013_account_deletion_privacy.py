"""account_deletion_privacy

Revision ID: 0013_account_deletion_privacy
Revises: 0012_admin_rbac_audit_suspend
Create Date: 2026-12-19 03:15:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0013_account_deletion_privacy"
down_revision: Union[str, Sequence[str], None] = "0012_admin_rbac_audit_suspend"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. Mở rộng ck_users_account_status thêm trạng thái DELETED và bổ sung cột deleted_at
    op.drop_constraint("ck_users_account_status", "users", type_="check")
    op.create_check_constraint(
        "ck_users_account_status",
        "users",
        "account_status IN ('ACTIVE', 'SUSPENDED', 'BANNED', 'DELETED')",
    )
    op.add_column("users", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))

    # 2. Mở rộng ck_auth_otp_codes_purpose thêm mục đích DELETE_ACCOUNT
    op.drop_constraint("ck_auth_otp_codes_purpose", "auth_otp_codes", type_="check")
    op.create_check_constraint(
        "ck_auth_otp_codes_purpose",
        "auth_otp_codes",
        "purpose IN ('REGISTER', 'RESET_PASSWORD', 'DELETE_ACCOUNT')",
    )


def downgrade() -> None:
    # 1. Thu hồi mục đích DELETE_ACCOUNT trên auth_otp_codes
    op.execute(sa.text("DELETE FROM auth_otp_codes WHERE purpose = 'DELETE_ACCOUNT'"))
    op.drop_constraint("ck_auth_otp_codes_purpose", "auth_otp_codes", type_="check")
    op.create_check_constraint(
        "ck_auth_otp_codes_purpose",
        "auth_otp_codes",
        "purpose IN ('REGISTER', 'RESET_PASSWORD')",
    )

    # 2. Gỡ cột deleted_at và ánh xạ DELETED -> BANNED trước khi khôi phục ck_users_account_status
    op.drop_column("users", "deleted_at")
    op.execute(sa.text("UPDATE users SET account_status = 'BANNED' WHERE account_status = 'DELETED'"))
    op.drop_constraint("ck_users_account_status", "users", type_="check")
    op.create_check_constraint(
        "ck_users_account_status",
        "users",
        "account_status IN ('ACTIVE', 'SUSPENDED', 'BANNED')",
    )
