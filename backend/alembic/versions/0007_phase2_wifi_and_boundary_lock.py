"""phase2_wifi_and_boundary_lock

Revision ID: 0007_phase2_wifi_boundary
Revises: 0006_phase1_env_locks_indexes
Create Date: 2026-12-11 09:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0007_phase2_wifi_boundary"
down_revision: Union[str, Sequence[str], None] = "0006_phase1_env_locks_indexes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "zones",
        sa.Column("boundary_source", sa.String(length=20), nullable=False, server_default="auto"),
    )
    op.add_column(
        "zones",
        sa.Column("boundary_locked", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column(
        "devices",
        sa.Column("wifi_status", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )

    op.create_table(
        "device_wifi_commands",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "device_id",
            sa.String(length=50),
            sa.ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("ssid", sa.String(length=64), nullable=False),
        sa.Column("password", sa.String(length=128), nullable=True),
        sa.Column("confirm_disconnect", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("error_message", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("acked_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_device_wifi_commands_device_id",
        "device_wifi_commands",
        ["device_id"],
        unique=False,
    )
    op.create_index(
        "uq_one_active_wifi_switch_per_device",
        "device_wifi_commands",
        ["device_id"],
        unique=True,
        postgresql_where=sa.text("action = 'switch' AND status IN ('pending', 'in_progress')"),
    )
    op.create_index(
        "idx_wifi_cmd_device_status",
        "device_wifi_commands",
        ["device_id", "status", "expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_wifi_cmd_device_status", table_name="device_wifi_commands")
    op.drop_index("uq_one_active_wifi_switch_per_device", table_name="device_wifi_commands")
    op.drop_index("ix_device_wifi_commands_device_id", table_name="device_wifi_commands")
    op.drop_table("device_wifi_commands")

    op.drop_column("devices", "wifi_status")
    op.drop_column("zones", "boundary_locked")
    op.drop_column("zones", "boundary_source")
