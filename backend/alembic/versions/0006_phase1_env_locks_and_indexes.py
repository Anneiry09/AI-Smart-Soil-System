"""phase1_env_locks_and_indexes

Revision ID: 0006_phase1_env_locks_indexes
Revises: 0005_environment_labels
Create Date: 2026-12-11 07:30:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0006_phase1_env_locks_indexes"
down_revision: Union[str, Sequence[str], None] = "0005_environment_labels"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("is_field_soil", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "measurement_sessions",
        sa.Column("is_field_soil", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "telemetry_records",
        sa.Column("is_field_soil", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "raw_telemetry_records",
        sa.Column("is_field_soil", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.add_column(
        "raw_telemetry_records",
        sa.Column("sample_seq", sa.Integer(), nullable=True),
    )

    # Backfill existing rows cleanly before dropping legacy column/index
    op.execute(
        sa.text(
            "UPDATE telemetry_records "
            "SET is_field_soil = false, data_quality = 'VALID' "
            "WHERE data_quality = 'TEST_ENV'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE raw_telemetry_records "
            "SET is_field_soil = false, data_quality = 'VALID' "
            "WHERE data_quality = 'TEST_ENV'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE devices "
            "SET is_field_soil = false "
            "WHERE current_environment_type <> 'field_production'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE measurement_sessions "
            "SET is_field_soil = false "
            "WHERE environment_type <> 'field_production'"
        )
    )

    op.drop_index("idx_telemetry_clean_training", table_name="telemetry_records")
    op.drop_column("telemetry_records", "is_clean_for_training")

    # Create 7 new hot indexes
    op.create_index(
        "idx_telemetry_unpinned",
        "telemetry_records",
        ["device_id", "id"],
        unique=False,
        postgresql_where=sa.text("is_pinned_point = false AND latitude IS NULL"),
    )
    op.create_index(
        "idx_telemetry_zone_pinned",
        "telemetry_records",
        ["zone_id", "located_at", "id"],
        unique=False,
        postgresql_where=sa.text("is_pinned_point = true"),
    )
    op.create_index(
        "idx_telemetry_field_ai",
        "telemetry_records",
        ["device_id", "created_at"],
        unique=False,
        postgresql_where=sa.text("is_field_soil = true AND data_quality = 'VALID'"),
    )
    op.create_index(
        "idx_raw_unconsumed_batch",
        "raw_telemetry_records",
        ["device_id", "control_epoch", "id"],
        unique=False,
        postgresql_where=sa.text("median_record_id IS NULL"),
    )
    op.create_index(
        "idx_raw_device_id_desc",
        "raw_telemetry_records",
        ["device_id", "id"],
        unique=False,
    )
    op.create_index(
        "uq_raw_device_epoch_seq",
        "raw_telemetry_records",
        ["device_id", "control_epoch", "sample_seq"],
        unique=True,
        postgresql_where=sa.text("sample_seq IS NOT NULL"),
    )
    op.create_index(
        "idx_ai_eval_telemetry_created",
        "ai_evaluations",
        ["telemetry_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("idx_ai_eval_telemetry_created", table_name="ai_evaluations")
    op.drop_index("uq_raw_device_epoch_seq", table_name="raw_telemetry_records")
    op.drop_index("idx_raw_device_id_desc", table_name="raw_telemetry_records")
    op.drop_index("idx_raw_unconsumed_batch", table_name="raw_telemetry_records")
    op.drop_index("idx_telemetry_field_ai", table_name="telemetry_records")
    op.drop_index("idx_telemetry_zone_pinned", table_name="telemetry_records")
    op.drop_index("idx_telemetry_unpinned", table_name="telemetry_records")

    op.add_column(
        "telemetry_records",
        sa.Column("is_clean_for_training", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    op.execute(
        sa.text(
            "UPDATE telemetry_records "
            "SET is_clean_for_training = false "
            "WHERE is_field_soil = false OR data_quality <> 'VALID'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE telemetry_records "
            "SET data_quality = 'TEST_ENV' "
            "WHERE is_field_soil = false AND data_quality = 'VALID'"
        )
    )
    op.execute(
        sa.text(
            "UPDATE raw_telemetry_records "
            "SET data_quality = 'TEST_ENV' "
            "WHERE is_field_soil = false AND data_quality = 'VALID'"
        )
    )
    op.create_index(
        "idx_telemetry_clean_training",
        "telemetry_records",
        ["is_clean_for_training", "data_quality", "created_at"],
        unique=False,
    )

    op.drop_column("raw_telemetry_records", "sample_seq")
    op.drop_column("raw_telemetry_records", "is_field_soil")
    op.drop_column("telemetry_records", "is_field_soil")
    op.drop_column("measurement_sessions", "is_field_soil")
    op.drop_column("devices", "is_field_soil")
