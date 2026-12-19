"""offline_ble_sync

Revision ID: 0014_offline_ble_sync
Revises: 0013_account_deletion_privacy
Create Date: 2026-12-20 00:00:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0014_offline_ble_sync"
down_revision: Union[str, Sequence[str], None] = "0013_account_deletion_privacy"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("soil_batches", sa.Column("client_batch_uuid", sa.String(length=36), nullable=True))
    op.create_index(
        "uq_soil_batches_client_batch_uuid",
        "soil_batches",
        ["client_batch_uuid"],
        unique=True,
    )
    op.add_column(
        "soil_batches",
        sa.Column("ingestion_source", sa.String(length=20), nullable=False, server_default="ONLINE_WIFI"),
    )
    op.create_check_constraint(
        "ck_soil_batches_ingestion_source",
        "soil_batches",
        "ingestion_source IN ('ONLINE_WIFI', 'OFFLINE_BLE')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_soil_batches_ingestion_source", "soil_batches", type_="check")
    op.drop_column("soil_batches", "ingestion_source")
    op.drop_index("uq_soil_batches_client_batch_uuid", table_name="soil_batches")
    op.drop_column("soil_batches", "client_batch_uuid")
