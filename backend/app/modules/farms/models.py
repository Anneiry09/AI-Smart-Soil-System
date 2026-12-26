from datetime import datetime, timezone
import secrets
from typing import Any, Dict, List, Optional
from sqlalchemy import BigInteger, Boolean, CheckConstraint, DateTime, Float, ForeignKey, Index, Integer, String, Text, desc, false, func, text, true
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base, JSONVariant

_CLAIM_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _generate_default_claim_code() -> str:
    return "NT-" + "".join(secrets.choice(_CLAIM_CODE_ALPHABET) for _ in range(6))


class Farm(Base):
    __tablename__ = "farms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    owner_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    location: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    area_ha: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )


class Zone(Base):
    __tablename__ = "zones"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    farm_id: Mapped[int] = mapped_column(Integer, ForeignKey("farms.id", ondelete="CASCADE"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    crop_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    soil_type: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    boundary_geojson: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    area_m2: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    boundary_source: Mapped[str] = mapped_column(String(20), nullable=False, default="auto", server_default="auto")
    boundary_locked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())


class CropSeason(Base):
    __tablename__ = "crop_seasons"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    zone_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("zones.id", ondelete="CASCADE"), nullable=False
    )
    owner_user_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="CASCADE"), nullable=False
    )
    crop_id: Mapped[str] = mapped_column(String(60), nullable=False)
    season_name: Mapped[str] = mapped_column(String(120), nullable=False)
    variety: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="ACTIVE", server_default="ACTIVE")
    current_stage: Mapped[str] = mapped_column(
        String(30), nullable=False, default="seedling", server_default="seedling"
    )
    planted_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    expected_harvest_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    stage_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    ended_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    stage_history: Mapped[List[Dict[str, Any]]] = mapped_column(
        JSONVariant, nullable=False, default=list, server_default=text("'[]'::jsonb")
    )
    yield_kg: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    yield_unit: Mapped[str] = mapped_column(String(20), nullable=False, default="kg", server_default="kg")
    notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow, server_default=func.now()
    )

    __table_args__ = (
        CheckConstraint("status IN ('ACTIVE', 'COMPLETED', 'CANCELLED')", name="ck_crop_seasons_status"),
        CheckConstraint(
            "current_stage IN ('fallow_prep', 'seedling', 'vegetative', 'flowering', 'fruiting', 'pre_harvest', 'post_harvest')",
            name="ck_crop_seasons_stage",
        ),
        Index(
            "uq_one_active_season_per_zone",
            "zone_id",
            unique=True,
            postgresql_where=text("status = 'ACTIVE'"),
        ),
        Index("idx_crop_seasons_zone_status_created", "zone_id", "status", desc("created_at")),
        Index("idx_crop_seasons_owner_status", "owner_user_id", "status"),
    )


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    owner_user_id: Mapped[Optional[int]] = mapped_column(
        Integer, ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    zone_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("zones.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    claim_code: Mapped[str] = mapped_column(
        String(32), nullable=False, default=_generate_default_claim_code
    )
    claimed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    api_key_hash: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    firmware_version: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    calibration_config: Mapped[Dict[str, Any]] = mapped_column(JSONVariant, nullable=False, default=dict)
    current_location: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    deployment_mode: Mapped[str] = mapped_column(String(20), nullable=False, default="PORTABLE", server_default="PORTABLE")
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    location_updated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    is_measuring: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    target_sample_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    collected_in_batch: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    control_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    sample_interval_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=5000, server_default="5000")
    current_environment_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="field_production", server_default="field_production"
    )
    current_environment_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    is_field_soil: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    wifi_status: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())

    __table_args__ = (
        Index("uq_devices_claim_code", "claim_code", unique=True),
    )


class DeviceWifiCommand(Base):
    __tablename__ = "device_wifi_commands"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(50),
        ForeignKey("devices.device_id", onupdate="CASCADE", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    action: Mapped[str] = mapped_column(String(20), nullable=False)
    ssid: Mapped[str] = mapped_column(String(64), nullable=False)
    password: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    confirm_disconnect: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending", server_default="pending")
    error_code: Mapped[Optional[str]] = mapped_column(String(40), nullable=True)
    error_message: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    acked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index(
            "uq_one_active_wifi_switch_per_device",
            "device_id",
            unique=True,
            postgresql_where=text("action = 'switch' AND status IN ('pending', 'in_progress')"),
        ),
        Index("idx_wifi_cmd_device_status", "device_id", "status", "expires_at"),
    )
