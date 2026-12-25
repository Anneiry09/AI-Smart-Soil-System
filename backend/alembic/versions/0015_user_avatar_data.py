"""user_avatar_data

Revision ID: 0015_user_avatar_data
Revises: 0014_offline_ble_sync
Create Date: 2026-12-25 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0015_user_avatar_data"
down_revision: Union[str, Sequence[str], None] = "0014_offline_ble_sync"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("users", sa.Column("avatar_data", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "avatar_data")
