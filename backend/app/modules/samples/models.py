from datetime import datetime, timezone
from typing import Optional
from sqlalchemy import DateTime, Float, Index, Integer, String, Text, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class MeasurementSample(Base):
    """
    Bảng Phiếu Mẫu Đo Đa Môi Trường (chạy trực tiếp trên PostgreSQL / SQLite của hệ thống chính):
    - Chủ vườn / khu vực đo (farm_owner, zone_name, point_label)
    - Tọa độ GPS thực địa (latitude, longitude, gps_accuracy_m)
    - Phân loại môi trường đo (sample_type: field_soil | test_soil | test_solution)
    - Tự động gắn nhãn tình trạng sau đo & ghi chú
    """
    __tablename__ = "measurement_samples"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, index=True, autoincrement=True)
    record_uuid: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    device_id: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    farm_owner: Mapped[str] = mapped_column(String(150), nullable=False, index=True)
    zone_name: Mapped[Optional[str]] = mapped_column(String(150), nullable=True, index=True)
    point_label: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    latitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    longitude: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    gps_accuracy_m: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    sample_type: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    environment_detail: Mapped[Optional[str]] = mapped_column(String(180), nullable=True)
    moisture: Mapped[float] = mapped_column(Float, nullable=False)
    temperature: Mapped[float] = mapped_column(Float, nullable=False)
    ec: Mapped[float] = mapped_column(Float, nullable=False)
    ph: Mapped[float] = mapped_column(Float, nullable=False)
    nitrogen: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    phosphorus: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    potassium: Mapped[Optional[float]] = mapped_column(Float, nullable=True)
    auto_condition_tags: Mapped[str] = mapped_column(String(255), nullable=False, default="")
    confirmed_condition_tags: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    condition_summary: Mapped[str] = mapped_column(String(300), nullable=False, default="")
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, server_default=func.now(), index=True
    )

    __table_args__ = (
        Index("idx_sample_type_created", "sample_type", "created_at"),
    )
