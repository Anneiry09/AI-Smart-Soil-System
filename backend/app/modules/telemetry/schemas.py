from datetime import datetime
from typing import Optional
from pydantic import BaseModel, ConfigDict, Field


class TelemetryCreate(BaseModel):
    device_id: str = Field(..., examples=["ESP32_SOIL_01"], min_length=1, max_length=50)
    # Không chặn cứng dải vật lý ở Pydantic/DB để mẫu lỗi phần cứng vẫn được lưu và gắn cờ HARDWARE_ERROR
    moisture: float = Field(..., description="Độ ẩm đất (%)")
    temperature: float = Field(..., description="Nhiệt độ đất (°C)")
    ec: float = Field(..., description="Độ dẫn điện EC (us/cm)")
    ph: float = Field(..., description="Độ pH")
    nitrogen: Optional[float] = Field(None, description="Hàm lượng Nitơ (mg/kg)")
    phosphorus: Optional[float] = Field(None, description="Hàm lượng Photpho (mg/kg)")
    potassium: Optional[float] = Field(None, description="Hàm lượng Kali (mg/kg)")
    timestamp: Optional[datetime] = None
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0, description="Vĩ độ GPS")
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0, description="Kinh độ GPS")
    location_accuracy_m: Optional[float] = Field(None, ge=0.0, description="Sai số GPS (mét)")
    location_label: Optional[str] = Field(None, max_length=100, description="Nhãn vị trí (vd: Góc Tây Bắc)")
    location_source: Optional[str] = Field(None, max_length=30, description="Nguồn tọa độ (web_gps, mobile_gps, esp32_gps, manual_pin)")
    located_at: Optional[datetime] = Field(None, description="Thời điểm chốt tọa độ tại điểm đo")
    sample_count: int = Field(default=1, ge=1, le=100, description="Số mẫu dùng để tính trung vị")


class TelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    zone_id: Optional[int] = None
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float]
    phosphorus: Optional[float]
    potassium: Optional[float]
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    gps_accuracy_m: Optional[float] = None
    location_accuracy_m: Optional[float] = None
    is_pinned_point: bool = False
    point_label: Optional[str] = None
    location_label: Optional[str] = None
    location_source: Optional[str] = None
    located_at: Optional[datetime] = None
    sample_count: int = 1
    data_quality: Optional[str] = None
    created_at: datetime


class PinPointRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    zone_id: Optional[int] = None
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    gps_accuracy_m: Optional[float] = Field(None, ge=0.0)
    point_label: Optional[str] = Field(None, max_length=60)
    window_seconds: int = Field(default=30, ge=5, le=120)


class IngestionSuccessResponse(BaseModel):
    status: str = "success"
    message: str = "Data recorded successfully"
    record_id: int
    device_id: str
    data_quality: Optional[str] = None


class SessionStartRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    session_name: str = Field(..., min_length=1, max_length=120)
    environment_type: str = Field(default="field_production", max_length=40)
    expected_health_label: Optional[str] = Field(None, max_length=20)
    notes: Optional[str] = None


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    session_name: str
    environment_type: str
    expected_health_label: Optional[str]
    is_active: bool
    started_at: datetime
    ended_at: Optional[datetime]
    notes: Optional[str]
