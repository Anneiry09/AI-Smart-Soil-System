from datetime import datetime
from typing import List, Literal, Optional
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
    environment_label: Optional[str] = Field(None, max_length=120, description="Tên môi trường đo")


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
    raw_start_id: Optional[int] = None
    raw_end_id: Optional[int] = None
    environment_label: Optional[str] = None
    data_quality: Optional[str] = None
    created_at: datetime


class PinPointRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    telemetry_record_id: Optional[int] = Field(
        None,
        description="ID bản ghi Trung vị cụ thể muốn gắn tọa độ (bỏ trống sẽ lấy bản mới nhất chưa chốt)",
    )
    zone_id: Optional[int] = None
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    gps_accuracy_m: Optional[float] = Field(None, ge=0.0)
    point_label: Optional[str] = Field(None, max_length=60)
    window_seconds: Optional[int] = Field(default=None, ge=5, le=86400)


class IngestionSuccessResponse(BaseModel):
    status: str = "success"
    message: str = "Data recorded successfully"
    record_id: int
    device_id: str
    data_quality: Optional[str] = None


class TelemetryBatchCreate(BaseModel):
    records: List[TelemetryCreate] = Field(..., min_length=1, max_length=500)


class BatchSyncResponse(BaseModel):
    status: str = "success"
    inserted_count: int
    skipped_outliers: int = 0


class CalibrationSampleCreate(BaseModel):
    device_id: str = Field(..., examples=["ESP32_SOIL_01"], min_length=1, max_length=50)
    environment_type: str = Field(
        ...,
        examples=["mineral_water"],
        description="Môi trường test: mineral_water, naoh_alkaline, solvent_acid, distilled_water, standard_soil",
    )
    measured_ph: float = Field(..., ge=0.0, le=14.0)
    reference_ph: float = Field(..., ge=0.0, le=14.0)
    measured_ec: float = Field(..., ge=0.0, le=20000.0)
    reference_ec: float = Field(..., ge=0.0, le=20000.0)
    measured_moisture: Optional[float] = Field(None, ge=0.0, le=100.0)
    note: Optional[str] = Field(None, max_length=255)


class CalibrationSampleResponse(BaseModel):
    id: int
    device_id: str
    environment_type: str
    measured_ph: float
    reference_ph: float
    ph_offset: float
    measured_ec: float
    reference_ec: float
    ec_ratio: float
    measured_moisture: Optional[float]
    note: Optional[str]
    created_at: datetime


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


class RawTelemetryCreate(BaseModel):
    device_id: str = Field(..., examples=["ESP32_SOIL_01"], min_length=1, max_length=50)
    moisture: float = Field(..., description="Độ ẩm đất (%)")
    temperature: float = Field(..., description="Nhiệt độ đất (°C)")
    ec: float = Field(..., description="Độ dẫn điện EC (us/cm)")
    ph: float = Field(..., description="Độ pH")
    nitrogen: Optional[float] = Field(None, description="Hàm lượng Nitơ (mg/kg)")
    phosphorus: Optional[float] = Field(None, description="Hàm lượng Photpho (mg/kg)")
    potassium: Optional[float] = Field(None, description="Hàm lượng Kali (mg/kg)")
    environment_label: Optional[str] = Field(None, max_length=120, description="Tên môi trường đo")
    timestamp: Optional[datetime] = None


class RawTelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    session_id: Optional[int] = None
    control_epoch: int = 1
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float] = None
    phosphorus: Optional[float] = None
    potassium: Optional[float] = None
    data_quality: str
    environment_label: Optional[str] = None
    median_record_id: Optional[int] = None
    created_at: datetime


class RawIngestionResponse(BaseModel):
    status: Literal["recorded", "ignored_paused"]
    raw_record_id: Optional[int] = None
    data_quality: Optional[str] = None
    environment_label: Optional[str] = None
    median_record_id: Optional[int] = None
    raw_start_id: Optional[int] = None
    raw_end_id: Optional[int] = None
    batch_progress: int = 0
    batch_size: int = 10
    should_measure: bool
    sample_interval_ms: int = 1000
    control_epoch: int = 1


class DeviceControlCommand(BaseModel):
    action: Literal["start_continuous", "start_batch", "stop", "set_environment"]
    target_sample_count: Optional[int] = Field(default=10, ge=1, le=100)
    sample_interval_ms: Optional[int] = Field(default=None, ge=300, le=30000)
    environment_type: Optional[str] = Field(default=None, max_length=40)
    environment_label: Optional[str] = Field(default=None, max_length=120)


class DeviceControlState(BaseModel):
    device_id: str
    is_measuring: bool
    mode: Literal["OFF", "CONTINUOUS", "SINGLE_BATCH"]
    target_sample_count: Optional[int] = None
    collected_in_batch: int = 0
    batch_size: int = 10
    sample_interval_ms: int = 1000
    poll_interval_ms: int = 2000
    control_epoch: int = 1
    current_environment_type: str = "field_production"
    current_environment_label: Optional[str] = None
    last_seen_at: Optional[datetime] = None
    is_online: bool = False


class RawDeleteResponse(BaseModel):
    deleted_count: int
    remaining_in_batch: int
    scope: str
