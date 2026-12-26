"""crop_seasons_and_stages

Revision ID: 0016_crop_seasons_and_stages
Revises: 0015_user_avatar_data
Create Date: 2026-12-26 00:55:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = "0016_crop_seasons_and_stages"
down_revision: Union[str, Sequence[str], None] = "0015_user_avatar_data"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "crop_seasons",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("zone_id", sa.Integer(), nullable=False),
        sa.Column("owner_user_id", sa.Integer(), nullable=False),
        sa.Column("crop_id", sa.String(length=60), nullable=False),
        sa.Column("season_name", sa.String(length=120), nullable=False),
        sa.Column("variety", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="ACTIVE"),
        sa.Column("current_stage", sa.String(length=30), nullable=False, server_default="seedling"),
        sa.Column("planted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("expected_harvest_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("stage_started_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "stage_history",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'[]'::jsonb"),
        ),
        sa.Column("yield_kg", sa.Float(), nullable=True),
        sa.Column("yield_unit", sa.String(length=20), nullable=False, server_default="kg"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.ForeignKeyConstraint(["zone_id"], ["zones.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["owner_user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.CheckConstraint(
            "status IN ('ACTIVE', 'COMPLETED', 'CANCELLED')",
            name="ck_crop_seasons_status",
        ),
        sa.CheckConstraint(
            "current_stage IN ('fallow_prep', 'seedling', 'vegetative', 'flowering', 'fruiting', 'pre_harvest', 'post_harvest')",
            name="ck_crop_seasons_stage",
        ),
    )
    op.create_index(
        "uq_one_active_season_per_zone",
        "crop_seasons",
        ["zone_id"],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    op.create_index(
        "idx_crop_seasons_zone_status_created",
        "crop_seasons",
        ["zone_id", "status", sa.text("created_at DESC")],
    )
    op.create_index(
        "idx_crop_seasons_owner_status",
        "crop_seasons",
        ["owner_user_id", "status"],
    )

    op.add_column("telemetry_records", sa.Column("season_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_telemetry_records_season_id",
        "telemetry_records",
        "crop_seasons",
        ["season_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_telemetry_season_created",
        "telemetry_records",
        ["season_id", sa.text("created_at DESC")],
    )

    op.add_column("soil_batches", sa.Column("season_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_soil_batches_season_id",
        "soil_batches",
        "crop_seasons",
        ["season_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_soil_batch_season", "soil_batches", ["season_id"])

    op.add_column("ai_evaluations", sa.Column("season_id", sa.BigInteger(), nullable=True))
    op.add_column("ai_evaluations", sa.Column("growth_stage", sa.String(length=30), nullable=True))
    op.create_foreign_key(
        "fk_ai_evaluations_season_id",
        "ai_evaluations",
        "crop_seasons",
        ["season_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index(
        "idx_ai_eval_season_created",
        "ai_evaluations",
        ["season_id", sa.text("created_at DESC")],
    )

    op.add_column("care_actions", sa.Column("season_id", sa.BigInteger(), nullable=True))
    op.create_foreign_key(
        "fk_care_actions_season_id",
        "care_actions",
        "crop_seasons",
        ["season_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_index("idx_care_action_season", "care_actions", ["season_id"])


def downgrade() -> None:
    op.drop_index("idx_care_action_season", table_name="care_actions")
    op.drop_constraint("fk_care_actions_season_id", "care_actions", type_="foreignkey")
    op.drop_column("care_actions", "season_id")

    op.drop_index("idx_ai_eval_season_created", table_name="ai_evaluations")
    op.drop_constraint("fk_ai_evaluations_season_id", "ai_evaluations", type_="foreignkey")
    op.drop_column("ai_evaluations", "growth_stage")
    op.drop_column("ai_evaluations", "season_id")

    op.drop_index("idx_soil_batch_season", table_name="soil_batches")
    op.drop_constraint("fk_soil_batches_season_id", "soil_batches", type_="foreignkey")
    op.drop_column("soil_batches", "season_id")

    op.drop_index("idx_telemetry_season_created", table_name="telemetry_records")
    op.drop_constraint("fk_telemetry_records_season_id", "telemetry_records", type_="foreignkey")
    op.drop_column("telemetry_records", "season_id")

    op.drop_index("idx_crop_seasons_owner_status", table_name="crop_seasons")
    op.drop_index("idx_crop_seasons_zone_status_created", table_name="crop_seasons")
    op.drop_index("uq_one_active_season_per_zone", table_name="crop_seasons")
    op.drop_table("crop_seasons")
