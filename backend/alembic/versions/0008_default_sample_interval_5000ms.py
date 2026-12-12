"""default_sample_interval_5000ms

Revision ID: 0008_sample_interval_5000ms
Revises: 0007_phase2_wifi_boundary
Create Date: 2026-12-12 02:10:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0008_sample_interval_5000ms"
down_revision: Union[str, Sequence[str], None] = "0007_phase2_wifi_boundary"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column(
        "devices",
        "sample_interval_ms",
        existing_type=sa.Integer(),
        existing_nullable=False,
        server_default="5000",
    )
    op.execute(sa.text("UPDATE devices SET sample_interval_ms = 5000 WHERE sample_interval_ms = 1000"))


def downgrade() -> None:
    op.alter_column(
        "devices",
        "sample_interval_ms",
        existing_type=sa.Integer(),
        existing_nullable=False,
        server_default="1000",
    )
    op.execute(sa.text("UPDATE devices SET sample_interval_ms = 1000 WHERE sample_interval_ms = 5000"))
