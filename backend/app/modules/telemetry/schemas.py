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


class TelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float]
    phosphorus: Optional[float]
    potassium: Optional[float]
    created_at: datetime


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
