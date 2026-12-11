from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy import BigInteger, Boolean, DateTime, Float, ForeignKey, Index, Integer, String, false, func, text, true
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base, JSONVariant


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TelemetryRecord(Base):
    __tablename__ = "telemetry_records"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(50),
        ForeignKey("devices.device_id", onupdate="CASCADE"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("measurement_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    zone_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("zones.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    # Các cột raw không đặt CHECK constraint dải vật lý cứng để vẫn lưu được mẫu lỗi phần cứng
    moisture: Mapped[float] = mapped_column(Float, nullable=False)        # Độ ẩm đất (%)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)     # Nhiệt độ (°C)
    ec: Mapped[float] = mapped_column(Float, nullable=False)              # Độ dẫn điện (uS/cm)
    ph: Mapped[float] = mapped_column(Float, nullable=False)              # Độ pH
    nitrogen: Mapped[Optional[float]] = mapped_column(Float, nullable=True)     # N (mg/kg)
    phosphorus: Mapped[Optional[float]] = mapped_column(Float, nullable=True)   # P (mg/kg)
    potassium: Mapped[Optional[float]] = mapped_column(Float, nullable=True)    # K (mg/kg)

    calibrated_data: Mapped[Optional[Dict[str, Any]]] = mapped_column(JSONVariant, nullable=True)
    data_quality: Mapped[str] = mapped_column(String(20), nullable=False, default="VALID", server_default="VALID")
    is_field_soil: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())

    # Thông tin vị trí GPS & thời gian định vị tại điểm đo + số mẫu trung vị
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    location_accuracy_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    is_pinned_point: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=false())
    point_label: Mapped[Optional[str]] = mapped_column(String(60), nullable=True)
    location_label: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    location_source: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    located_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    sample_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    raw_start_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    raw_end_id: Mapped[Optional[int]] = mapped_column(BigInteger, nullable=True)
    environment_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("idx_device_created_at", "device_id", "created_at"),
        Index("idx_telemetry_created_brin", "created_at", postgresql_using="brin"),
        Index("idx_telemetry_device_located", "device_id", "located_at"),
        Index(
            "idx_telemetry_unpinned",
            "device_id",
            "id",
            postgresql_where=text("is_pinned_point = false AND latitude IS NULL"),
        ),
        Index(
            "idx_telemetry_zone_pinned",
            "zone_id",
            "located_at",
            "id",
            postgresql_where=text("is_pinned_point = true"),
        ),
        Index(
            "idx_telemetry_field_ai",
            "device_id",
            "created_at",
            postgresql_where=text("is_field_soil = true AND data_quality = 'VALID'"),
        ),
    )


class RawTelemetryRecord(Base):
    __tablename__ = "raw_telemetry_records"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, index=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(
        String(50),
        ForeignKey("devices.device_id", onupdate="CASCADE"),
        nullable=False,
        index=True,
    )
    session_id: Mapped[Optional[int]] = mapped_column(
        Integer,
        ForeignKey("measurement_sessions.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    control_epoch: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    moisture: Mapped[float] = mapped_column(Float, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    ec: Mapped[float] = mapped_column(Float, nullable=False)
    ph: Mapped[float] = mapped_column(Float, nullable=False)
    nitrogen: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    phosphorus: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    potassium: Mapped[Optional[float]] = mapped_column(Float, nullable=True)

    data_quality: Mapped[str] = mapped_column(String(20), nullable=False, default="VALID", server_default="VALID")
    is_field_soil: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=true())
    sample_seq: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    environment_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    median_record_id: Mapped[Optional[int]] = mapped_column(
        BigInteger,
        ForeignKey("telemetry_records.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("idx_raw_device_epoch_median", "device_id", "control_epoch", "median_record_id"),
        Index(
            "idx_raw_unconsumed_batch",
            "device_id",
            "control_epoch",
            "id",
            postgresql_where=text("median_record_id IS NULL"),
        ),
        Index("idx_raw_device_id_desc", "device_id", "id"),
        Index(
            "uq_raw_device_epoch_seq",
            "device_id",
            "control_epoch",
            "sample_seq",
            unique=True,
            postgresql_where=text("sample_seq IS NOT NULL"),
        ),
    )
