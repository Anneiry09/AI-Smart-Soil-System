"""add_geo_and_median_meta

Revision ID: 0002_add_geo_median
Revises: 09d8e1148f33
Create Date: 2026-12-02 23:03:30

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "0002_add_geo_median"
down_revision: Union[str, Sequence[str], None] = "09d8e1148f33"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column(
            "current_location",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql"),
            nullable=True,
        ),
    )
    op.add_column("telemetry_records", sa.Column("latitude", sa.Float(), nullable=True))
    op.add_column("telemetry_records", sa.Column("longitude", sa.Float(), nullable=True))
    op.add_column("telemetry_records", sa.Column("location_accuracy_m", sa.Float(), nullable=True))
    op.add_column("telemetry_records", sa.Column("location_label", sa.String(length=100), nullable=True))
    op.add_column("telemetry_records", sa.Column("location_source", sa.String(length=30), nullable=True))
    op.add_column("telemetry_records", sa.Column("located_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column(
        "telemetry_records",
        sa.Column("sample_count", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_index("idx_telemetry_device_located", "telemetry_records", ["device_id", "located_at"], unique=False)


def downgrade() -> None:
    op.drop_index("idx_telemetry_device_located", table_name="telemetry_records")
    op.drop_column("telemetry_records", "sample_count")
    op.drop_column("telemetry_records", "located_at")
    op.drop_column("telemetry_records", "location_source")
    op.drop_column("telemetry_records", "location_label")
    op.drop_column("telemetry_records", "location_accuracy_m")
    op.drop_column("telemetry_records", "longitude")
    op.drop_column("telemetry_records", "latitude")
    op.drop_column("devices", "current_location")
