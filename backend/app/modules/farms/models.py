from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Integer, String, Text, false, func, true
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base, JSONVariant


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Farm(Base):
    __tablename__ = "farms"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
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
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())


class Device(Base):
    __tablename__ = "devices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(50), unique=True, nullable=False, index=True)
    zone_id: Mapped[Optional[int]] = mapped_column(Integer, ForeignKey("zones.id", ondelete="SET NULL"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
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
    sample_interval_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=1000, server_default="1000")
    current_environment_type: Mapped[str] = mapped_column(
        String(40), nullable=False, default="field_production", server_default="field_production"
    )
    current_environment_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    is_field_soil: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_seen_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, server_default=func.now())
