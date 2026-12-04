"""add_environment_label_columns

Revision ID: 0005_environment_labels
Revises: 0004_raw_telemetry_control
Create Date: 2026-12-04 17:45:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0005_environment_labels"
down_revision: Union[str, Sequence[str], None] = "0004_raw_telemetry_control"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "devices",
        sa.Column("current_environment_type", sa.String(length=40), nullable=False, server_default="field_production"),
    )
    op.add_column(
        "devices",
        sa.Column("current_environment_label", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "telemetry_records",
        sa.Column("environment_label", sa.String(length=120), nullable=True),
    )
    op.add_column(
        "raw_telemetry_records",
        sa.Column("environment_label", sa.String(length=120), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("raw_telemetry_records", "environment_label")
    op.drop_column("telemetry_records", "environment_label")
    op.drop_column("devices", "current_environment_label")
    op.drop_column("devices", "current_environment_type")
