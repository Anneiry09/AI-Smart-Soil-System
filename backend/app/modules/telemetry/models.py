from datetime import datetime, timezone
from typing import Any, Dict, Optional
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Unicode,
    UnicodeText,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column
from app.core.database import Base, JSONVariant

BigIntPK = BigInteger().with_variant(Integer, "sqlite")


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TelemetryRecord(Base):
    """Bảng dữ liệu quan trắc thời gian thực 7-in-1 từ ESP32 (tương thích PostgreSQL, MySQL, SQL Server & SQLite)."""
    __tablename__ = "telemetry_records"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, index=True, autoincrement=True)
    record_uuid: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, unique=True, index=True)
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
    is_clean_for_training: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default="1")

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
    raw_start_id: Mapped[Optional[int]] = mapped_column(BigIntPK, nullable=True)
    raw_end_id: Mapped[Optional[int]] = mapped_column(BigIntPK, nullable=True)
    environment_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("idx_device_created_at", "device_id", "created_at"),
        Index("idx_telemetry_clean_training", "is_clean_for_training", "data_quality", "created_at"),
        Index("idx_telemetry_created_brin", "created_at", postgresql_using="brin"),
        Index("idx_telemetry_device_located", "device_id", "located_at"),
    )


class RawTelemetryRecord(Base):
    __tablename__ = "raw_telemetry_records"

    id: Mapped[int] = mapped_column(BigIntPK, primary_key=True, index=True, autoincrement=True)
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
    environment_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    median_record_id: Mapped[Optional[int]] = mapped_column(
        BigIntPK,
        ForeignKey("telemetry_records.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("idx_raw_device_epoch_median", "device_id", "control_epoch", "median_record_id"),
    )


class MeasurementSample(Base):
    """
    Bảng Phiếu Mẫu Đo Đa Môi Trường có ghi chú rõ ràng:
    - Vườn của ai / địa điểm (farm_owner)
    - Phân loại môi trường đo (sample_type: field_soil | test_soil | test_solution)
    - Chi tiết môi trường (environment_detail: Nước khoáng, NaOH loãng, Lô sầu riêng A2...)
    - 7 chỉ số cảm biến tại thời điểm chốt mẫu
    - Tự động gắn nhãn tình trạng sau đo (Đất chua, Đất mặn, Đất kiềm, Đất khô, Đất tốt...)
    """
    __tablename__ = "measurement_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    record_uuid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    device_id: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    farm_owner: Mapped[str] = mapped_column(Unicode(150), nullable=False, index=True)
    zone_name: Mapped[Optional[str]] = mapped_column(Unicode(150), nullable=True, index=True)
    point_label: Mapped[Optional[str]] = mapped_column(Unicode(120), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sample_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    environment_detail: Mapped[Optional[str]] = mapped_column(Unicode(180), nullable=True)
    moisture: Mapped[float] = mapped_column(Float, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    ec: Mapped[float] = mapped_column(Float, nullable=False)
    ph: Mapped[float] = mapped_column(Float, nullable=False)
    nitrogen: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    phosphorus: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    potassium: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    auto_condition_tags: Mapped[str] = mapped_column(Unicode(255), nullable=False, default="")
    confirmed_condition_tags: Mapped[Optional[str]] = mapped_column(Unicode(255), nullable=True)
    condition_summary: Mapped[str] = mapped_column(Unicode(300), nullable=False, default="")
    note: Mapped[Optional[str]] = mapped_column(UnicodeText, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)

    __table_args__ = (
        Index("idx_sample_type_created", "sample_type", "created_at"),
    )


class SyncAuditLog(Base):
    """Nhật ký kiểm toán mỗi đợt đồng bộ dữ liệu từ SQLite phụ (Offline) lên MySQL & SQL Server."""
    __tablename__ = "sync_audit_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    sync_batch_id: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    target_db: Mapped[str] = mapped_column(String(20), nullable=False, index=True)
    records_synced: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    records_skipped: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    error_message: Mapped[Optional[str]] = mapped_column(Unicode(500), nullable=True)
    synced_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class CalibrationSample(Base):
    """Lưu mẫu đo đối chứng trên từng môi trường chuẩn để hiệu chuẩn cảm biến."""
    __tablename__ = "calibration_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    device_id: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    environment_type: Mapped[str] = mapped_column(Unicode(40), nullable=False, index=True)
    measured_ph: Mapped[float] = mapped_column(Float, nullable=False)
    reference_ph: Mapped[float] = mapped_column(Float, nullable=False)
    measured_ec: Mapped[float] = mapped_column(Float, nullable=False)
    reference_ec: Mapped[float] = mapped_column(Float, nullable=False)
    measured_moisture: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(Unicode(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
