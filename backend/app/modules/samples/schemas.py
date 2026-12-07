from datetime import datetime
from typing import List, Literal, Optional
from pydantic import BaseModel, Field

SampleTypeLiteral = Literal["field_soil", "test_soil", "test_solution"]


class MeasurementSampleCreate(BaseModel):
    device_id: str = Field(default="ESP32_SOIL_01", min_length=1, max_length=50)
    farm_owner: str = Field(..., min_length=1, max_length=150, examples=["Vườn chú Ba - Lô A2"])
    zone_name: Optional[str] = Field(
        default=None,
        max_length=150,
        description="Tên khu vực / lô đất để gom nhóm nhiều điểm đo vẽ thành bản đồ khu vực",
        examples=["Lô A2 - Vườn Sầu Riêng Đồng Nai"],
    )
    point_label: Optional[str] = Field(
        default=None,
        max_length=120,
        description="Tên vị trí cắm cảm biến trong khu vực",
        examples=["Điểm #1 - Góc Đông Bắc"],
    )
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    gps_accuracy_m: Optional[float] = Field(default=None, ge=0.0, le=5000.0)
    sample_type: SampleTypeLiteral = Field(
        default="field_soil",
        description="Loại mẫu đo: field_soil (Đất vườn thật), test_soil (Đất test), test_solution (Dung dịch test)",
    )
    environment_detail: Optional[str] = Field(
        default=None,
        max_length=180,
        examples=["Nước khoáng Lavie", "Dung dịch NaOH loãng", "Đất trồng sầu riêng Monthong"],
    )
    moisture: Optional[float] = Field(default=None, ge=0.0, le=100.0)
    temperature: Optional[float] = Field(default=None, ge=-40.0, le=80.0)
    ec: Optional[float] = Field(default=None, ge=0.0, le=20000.0)
    ph: Optional[float] = Field(default=None, ge=0.0, le=14.0)
    nitrogen: Optional[float] = Field(default=None, ge=0.0)
    phosphorus: Optional[float] = Field(default=None, ge=0.0)
    potassium: Optional[float] = Field(default=None, ge=0.0)
    confirmed_condition_tags: Optional[List[str]] = Field(default=None)
    note: Optional[str] = Field(default=None, max_length=1000)


class MeasurementSampleUpdate(BaseModel):
    farm_owner: Optional[str] = Field(default=None, min_length=1, max_length=150)
    zone_name: Optional[str] = Field(default=None, max_length=150)
    point_label: Optional[str] = Field(default=None, max_length=120)
    latitude: Optional[float] = Field(default=None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(default=None, ge=-180.0, le=180.0)
    gps_accuracy_m: Optional[float] = Field(default=None, ge=0.0, le=5000.0)
    sample_type: Optional[SampleTypeLiteral] = None
    environment_detail: Optional[str] = Field(default=None, max_length=180)
    confirmed_condition_tags: Optional[List[str]] = None
    note: Optional[str] = Field(default=None, max_length=1000)


class MeasurementSampleResponse(BaseModel):
    id: int
    record_uuid: str
    device_id: str
    farm_owner: str
    zone_name: Optional[str] = None
    point_label: Optional[str] = None
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    gps_accuracy_m: Optional[float] = None
    sample_type: str
    sample_type_label: str
    environment_detail: Optional[str]
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float]
    phosphorus: Optional[float]
    potassium: Optional[float]
    auto_condition_tags: List[str]
    confirmed_condition_tags: List[str]
    condition_summary: str
    note: Optional[str]
    created_at: datetime
    storage_sync_result: Optional[dict] = None
