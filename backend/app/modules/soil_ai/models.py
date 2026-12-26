from datetime import datetime, timezone
from typing import Any, Dict, List, Optional
from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, desc, func
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base, JSONVariant


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class AIEvaluation(Base):
    __tablename__ = "ai_evaluations"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    telemetry_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("telemetry_records.id", ondelete="SET NULL"), nullable=True, index=True
    )
    device_id: Mapped[str] = mapped_column(
        String(50), ForeignKey("devices.device_id", onupdate="CASCADE"), nullable=False, index=True
    )
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    season_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("crop_seasons.id", ondelete="SET NULL"), nullable=True
    )
    growth_stage: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    model_a_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    model_b_version: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    health_code: Mapped[str] = mapped_column(String(20), nullable=False)
    health_score: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    soil_profile_code: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    risk_level: Mapped[Optional[str]] = mapped_column(String(20), nullable=True)
    is_anomaly: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    weather_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    shap_explanation: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSONVariant, nullable=True)
    recommended_crops: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSONVariant, nullable=True)
    action_plan: Mapped[Optional[List[Dict[str, Any]]]] = mapped_column(JSONVariant, nullable=True)
    payload_snapshot: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("idx_ai_eval_device_created", "device_id", "created_at"),
        Index("idx_ai_eval_telemetry_created", "telemetry_id", "created_at"),
        Index("idx_ai_eval_owner_created", "owner_user_id", desc("created_at")),
        Index("idx_ai_eval_season_created", "season_id", desc("created_at")),
    )


class CareAction(Base):
    __tablename__ = "care_actions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    zone_id: Mapped[int] = mapped_column(Integer, ForeignKey("zones.id", ondelete="CASCADE"), nullable=False, index=True)
    season_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("crop_seasons.id", ondelete="SET NULL"), nullable=True
    )
    evaluation_id: Mapped[Optional[int]] = mapped_column(
        BigInteger, ForeignKey("ai_evaluations.id", ondelete="SET NULL"), nullable=True
    )
    action_type: Mapped[str] = mapped_column(String(40), nullable=False)
    dosage_note: Mapped[str] = mapped_column(Text, nullable=False)
    performed_by: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    performed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now()
    )

    __table_args__ = (
        Index("idx_care_action_season", "season_id"),
    )
