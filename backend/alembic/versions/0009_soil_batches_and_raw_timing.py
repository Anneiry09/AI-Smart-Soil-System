"""soil_batches_and_raw_timing

Revision ID: 0009_soil_batches_and_raw_timing
Revises: 0008_sample_interval_5000ms
Create Date: 2026-12-13 19:25:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0009_soil_batches_and_raw_timing"
down_revision: Union[str, Sequence[str], None] = "0008_sample_interval_5000ms"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

BACKFILL_RAW_TIMING_SQL = """
UPDATE raw_telemetry_records
SET measured_at = COALESCE(measured_at, created_at),
    received_at = COALESCE(received_at, created_at)
"""

BACKFILL_SOIL_BATCHES_SQL = """
INSERT INTO soil_batches (
    device_id,
    control_epoch,
    batch_seq,
    mode,
    zone_id,
    session_id,
    telemetry_record_id,
    sample_status,
    location_status,
    lat,
    lon,
    accuracy_m,
    coord_source,
    started_at,
    completed_at,
    created_at,
    updated_at
)
SELECT
    t.device_id,
    -t.id AS control_epoch,
    0 AS batch_seq,
    'SINGLE_BATCH' AS mode,
    t.zone_id,
    t.session_id,
    t.id AS telemetry_record_id,
    'READY' AS sample_status,
    CASE
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND t.location_source IN ('manual_pin', 'pin_point', 'fixed_device')
            THEN 'CONFIRMED'
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND (t.location_source IS NULL OR LOWER(t.location_source) NOT LIKE '%ip%')
             AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) IS NOT NULL
             AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) <= 25.0
            THEN 'CONFIRMED'
        ELSE 'UNLOCATED'
    END AS location_status,
    CASE
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND (
                 t.location_source IN ('manual_pin', 'pin_point', 'fixed_device')
                 OR (
                     (t.location_source IS NULL OR LOWER(t.location_source) NOT LIKE '%ip%')
                     AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) IS NOT NULL
                     AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) <= 25.0
                 )
             )
            THEN t.latitude
        ELSE NULL
    END AS lat,
    CASE
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND (
                 t.location_source IN ('manual_pin', 'pin_point', 'fixed_device')
                 OR (
                     (t.location_source IS NULL OR LOWER(t.location_source) NOT LIKE '%ip%')
                     AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) IS NOT NULL
                     AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) <= 25.0
                 )
             )
            THEN t.longitude
        ELSE NULL
    END AS lon,
    CASE
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND (
                 t.location_source IN ('manual_pin', 'pin_point', 'fixed_device')
                 OR (
                     (t.location_source IS NULL OR LOWER(t.location_source) NOT LIKE '%ip%')
                     AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) IS NOT NULL
                     AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) <= 25.0
                 )
             )
            THEN COALESCE(t.gps_accuracy_m, t.location_accuracy_m)
        ELSE NULL
    END AS accuracy_m,
    CASE
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND t.location_source IN ('manual_pin', 'pin_point', 'fixed_device')
            THEN 'manual_pin'
        WHEN t.latitude IS NOT NULL AND t.longitude IS NOT NULL
             AND (t.location_source IS NULL OR LOWER(t.location_source) NOT LIKE '%ip%')
             AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) IS NOT NULL
             AND COALESCE(t.gps_accuracy_m, t.location_accuracy_m) <= 25.0
            THEN CASE WHEN t.location_source = 'web_gps' THEN 'gps_web' ELSE 'gps_filtered' END
        ELSE NULL
    END AS coord_source,
    t.created_at AS started_at,
    t.created_at AS completed_at,
    t.created_at AS created_at,
    t.created_at AS updated_at
FROM telemetry_records t
INNER JOIN devices d ON d.device_id = t.device_id
LEFT JOIN soil_batches sb ON sb.telemetry_record_id = t.id
WHERE sb.id IS NULL
"""

BACKFILL_RAW_BATCH_ID_SQL = """
UPDATE raw_telemetry_records r
SET batch_id = sb.id
FROM soil_batches sb
WHERE r.median_record_id = sb.telemetry_record_id
  AND r.batch_id IS NULL
"""


def run_backfill(executor) -> None:
    """Chạy 3 bước backfill idempotent cho raw_telemetry_records và soil_batches."""
    executor.execute(sa.text(BACKFILL_RAW_TIMING_SQL))
    executor.execute(sa.text(BACKFILL_SOIL_BATCHES_SQL))
    executor.execute(sa.text(BACKFILL_RAW_BATCH_ID_SQL))


def upgrade() -> None:
    op.create_table(
        "soil_batches",
        sa.Column("id", sa.BigInteger(), primary_key=True, autoincrement=True),
        sa.Column(
            "device_id",
            sa.String(length=50),
            sa.ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("control_epoch", sa.Integer(), nullable=False),
        sa.Column("batch_seq", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("mode", sa.String(length=20), nullable=False, server_default="SINGLE_BATCH"),
        sa.Column(
            "zone_id",
            sa.Integer(),
            sa.ForeignKey("zones.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "session_id",
            sa.Integer(),
            sa.ForeignKey("measurement_sessions.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "telemetry_record_id",
            sa.BigInteger(),
            sa.ForeignKey("telemetry_records.id", ondelete="SET NULL"),
            nullable=True,
            unique=True,
        ),
        sa.Column("sample_status", sa.String(length=20), nullable=False, server_default="COLLECTING"),
        sa.Column("location_status", sa.String(length=20), nullable=False, server_default="UNLOCATED"),
        sa.Column("lat", sa.Float(), nullable=True),
        sa.Column("lon", sa.Float(), nullable=True),
        sa.Column("accuracy_m", sa.Float(), nullable=True),
        sa.Column("coord_source", sa.String(length=20), nullable=True),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("device_id", "control_epoch", "batch_seq", name="uq_soil_batch_device_epoch_seq"),
    )
    op.create_index("ix_soil_batches_device_id", "soil_batches", ["device_id"], unique=False)
    op.create_index("ix_soil_batches_zone_id", "soil_batches", ["zone_id"], unique=False)
    op.create_index("ix_soil_batches_session_id", "soil_batches", ["session_id"], unique=False)
    op.create_index(
        "idx_soil_batch_zone_status",
        "soil_batches",
        ["zone_id", "sample_status", "location_status"],
        unique=False,
    )
    op.create_index(
        "idx_soil_batch_device_ready_loc",
        "soil_batches",
        ["device_id", "location_status"],
        unique=False,
        postgresql_where=sa.text("sample_status = 'READY'"),
    )
    op.create_index(
        "idx_soil_batch_device_epoch_collecting",
        "soil_batches",
        ["device_id", "control_epoch", "batch_seq"],
        unique=False,
        postgresql_where=sa.text("sample_status = 'COLLECTING'"),
    )

    op.add_column("raw_telemetry_records", sa.Column("batch_id", sa.BigInteger(), nullable=True))
    op.add_column(
        "raw_telemetry_records",
        sa.Column("batch_seq", sa.Integer(), nullable=False, server_default="0"),
    )
    op.add_column(
        "raw_telemetry_records",
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "raw_telemetry_records",
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_foreign_key(
        "fk_raw_telemetry_batch_id",
        "raw_telemetry_records",
        "soil_batches",
        ["batch_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_raw_batch_id", "raw_telemetry_records", ["batch_id"], unique=False)

    op.execute(sa.text(BACKFILL_RAW_TIMING_SQL))
    op.alter_column(
        "raw_telemetry_records",
        "received_at",
        existing_type=sa.DateTime(timezone=True),
        nullable=False,
        server_default=sa.func.now(),
    )
    op.execute(sa.text(BACKFILL_SOIL_BATCHES_SQL))
    op.execute(sa.text(BACKFILL_RAW_BATCH_ID_SQL))


def downgrade() -> None:
    op.drop_index("idx_raw_batch_id", table_name="raw_telemetry_records")
    op.drop_constraint("fk_raw_telemetry_batch_id", "raw_telemetry_records", type_="foreignkey")
    op.drop_column("raw_telemetry_records", "received_at")
    op.drop_column("raw_telemetry_records", "measured_at")
    op.drop_column("raw_telemetry_records", "batch_seq")
    op.drop_column("raw_telemetry_records", "batch_id")

    op.drop_index("idx_soil_batch_device_epoch_collecting", table_name="soil_batches")
    op.drop_index("idx_soil_batch_device_ready_loc", table_name="soil_batches")
    op.drop_index("idx_soil_batch_zone_status", table_name="soil_batches")
    op.drop_index("ix_soil_batches_session_id", table_name="soil_batches")
    op.drop_index("ix_soil_batches_zone_id", table_name="soil_batches")
    op.drop_index("ix_soil_batches_device_id", table_name="soil_batches")
    op.drop_table("soil_batches")
