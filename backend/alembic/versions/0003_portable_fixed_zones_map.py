"""portable_fixed_zones_map

Revision ID: 0003_portable_fixed_zones
Revises: 0002_add_geo_median
Create Date: 2026-12-04 09:50:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy import Text
from sqlalchemy.dialects import postgresql

revision: str = "0003_portable_fixed_zones"
down_revision: Union[str, Sequence[str], None] = "0002_add_geo_median"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 1. zones: boundary_geojson (JSONB) & area_m2
    op.add_column(
        "zones",
        sa.Column(
            "boundary_geojson",
            sa.JSON().with_variant(postgresql.JSONB(astext_type=Text()), "postgresql"),
            nullable=True,
        ),
    )
    op.add_column("zones", sa.Column("area_m2", sa.Float(), nullable=True))

    # 2. devices: deployment_mode ('PORTABLE' | 'FIXED'), latitude, longitude, location_updated_at
    op.add_column(
        "devices",
        sa.Column("deployment_mode", sa.String(length=20), nullable=False, server_default="PORTABLE"),
    )
    op.add_column("devices", sa.Column("latitude", sa.Float(), nullable=True))
    op.add_column("devices", sa.Column("longitude", sa.Float(), nullable=True))
    op.add_column("devices", sa.Column("location_updated_at", sa.DateTime(timezone=True), nullable=True))

    # 3. telemetry_records: zone_id, gps_accuracy_m, is_pinned_point, point_label
    op.add_column("telemetry_records", sa.Column("zone_id", sa.Integer(), nullable=True))
    op.create_index("ix_telemetry_records_zone_id", "telemetry_records", ["zone_id"], unique=False)
    op.create_foreign_key(
        "fk_telemetry_records_zone_id",
        "telemetry_records",
        "zones",
        ["zone_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.add_column("telemetry_records", sa.Column("gps_accuracy_m", sa.Float(), nullable=True))
    op.add_column(
        "telemetry_records",
        sa.Column("is_pinned_point", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    op.add_column("telemetry_records", sa.Column("point_label", sa.String(length=60), nullable=True))


def downgrade() -> None:
    op.drop_column("telemetry_records", "point_label")
    op.drop_column("telemetry_records", "is_pinned_point")
    op.drop_column("telemetry_records", "gps_accuracy_m")
    op.drop_constraint("fk_telemetry_records_zone_id", "telemetry_records", type_="foreignkey")
    op.drop_index("ix_telemetry_records_zone_id", table_name="telemetry_records")
    op.drop_column("telemetry_records", "zone_id")

    op.drop_column("devices", "location_updated_at")
    op.drop_column("devices", "longitude")
    op.drop_column("devices", "latitude")
    op.drop_column("devices", "deployment_mode")

    op.drop_column("zones", "area_m2")
    op.drop_column("zones", "boundary_geojson")
