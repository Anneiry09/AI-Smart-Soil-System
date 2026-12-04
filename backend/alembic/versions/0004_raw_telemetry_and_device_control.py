"""raw_telemetry_and_device_control

Revision ID: 0004_raw_telemetry_control
Revises: 0003_portable_fixed_zones
Create Date: 2026-12-04 16:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0004_raw_telemetry_control"
down_revision: Union[str, Sequence[str], None] = "0003_portable_fixed_zones"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _bigint_pk():
    return sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    # 1. devices: ESP32 HTTP Polling control columns
    op.add_column(
        "devices",
        sa.Column("is_measuring", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("devices", sa.Column("target_sample_count", sa.Integer(), nullable=True))
    op.add_column(
        "devices",
        sa.Column("collected_in_batch", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "devices",
        sa.Column("control_epoch", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column(
        "devices",
        sa.Column("sample_interval_ms", sa.Integer(), nullable=False, server_default="1000"),
    )

    # 2. telemetry_records: trace range of raw IDs used to compute median
    op.add_column("telemetry_records", sa.Column("raw_start_id", _bigint_pk(), nullable=True))
    op.add_column("telemetry_records", sa.Column("raw_end_id", _bigint_pk(), nullable=True))

    # 3. raw_telemetry_records table
    op.create_table(
        "raw_telemetry_records",
        sa.Column("id", _bigint_pk(), primary_key=True, autoincrement=True),
        sa.Column(
            "device_id",
            sa.String(length=50),
            sa.ForeignKey("devices.device_id", onupdate="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("measurement_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("control_epoch", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("moisture", sa.Float(), nullable=False),
        sa.Column("temperature", sa.Float(), nullable=False),
        sa.Column("ec", sa.Float(), nullable=False),
        sa.Column("ph", sa.Float(), nullable=False),
        sa.Column("nitrogen", sa.Float(), nullable=True),
        sa.Column("phosphorus", sa.Float(), nullable=True),
        sa.Column("potassium", sa.Float(), nullable=True),
        sa.Column("data_quality", sa.String(length=20), nullable=False, server_default="VALID"),
        sa.Column(
            "median_record_id",
            _bigint_pk(),
            sa.ForeignKey("telemetry_records.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_raw_telemetry_records_id", "raw_telemetry_records", ["id"], unique=False)
    op.create_index("ix_raw_telemetry_records_device_id", "raw_telemetry_records", ["device_id"], unique=False)
    op.create_index("ix_raw_telemetry_records_session_id", "raw_telemetry_records", ["session_id"], unique=False)
    op.create_index(
        "ix_raw_telemetry_records_median_record_id",
        "raw_telemetry_records",
        ["median_record_id"],
        unique=False,
    )
    op.create_index("ix_raw_telemetry_records_created_at", "raw_telemetry_records", ["created_at"], unique=False)
    op.create_index(
        "idx_raw_device_epoch_median",
        "raw_telemetry_records",
        ["device_id", "control_epoch", "median_record_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_raw_device_epoch_median", table_name="raw_telemetry_records")
    op.drop_index("ix_raw_telemetry_records_created_at", table_name="raw_telemetry_records")
    op.drop_index("ix_raw_telemetry_records_median_record_id", table_name="raw_telemetry_records")
    op.drop_index("ix_raw_telemetry_records_session_id", table_name="raw_telemetry_records")
    op.drop_index("ix_raw_telemetry_records_device_id", table_name="raw_telemetry_records")
    op.drop_index("ix_raw_telemetry_records_id", table_name="raw_telemetry_records")
    op.drop_table("raw_telemetry_records")

    op.drop_column("telemetry_records", "raw_end_id")
    op.drop_column("telemetry_records", "raw_start_id")

    op.drop_column("devices", "sample_interval_ms")
    op.drop_column("devices", "control_epoch")
    op.drop_column("devices", "collected_in_batch")
    op.drop_column("devices", "target_sample_count")
    op.drop_column("devices", "is_measuring")
