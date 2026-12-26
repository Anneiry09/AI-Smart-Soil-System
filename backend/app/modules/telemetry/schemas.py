from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Literal, Optional
import uuid
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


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
    is_field_soil: Optional[bool] = Field(None, description="Đất thực địa chạy AI (True) hay mẫu thử nghiệm (False)")


class TelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    zone_id: Optional[int] = None
    season_id: Optional[int] = None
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
    is_field_soil: bool = True
    calibrated_data: Optional[Dict[str, Any]] = None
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
    environment_label: Optional[str] = Field(None, max_length=120)
    is_field_soil: Optional[bool] = Field(None, description="Cập nhật cờ đất thực địa (AI)")
    window_seconds: Optional[int] = Field(default=None, ge=5, le=86400)


class IngestionSuccessResponse(BaseModel):
    status: str = "success"
    message: str = "Data recorded successfully"
    record_id: Optional[int] = None
    device_id: str
    data_quality: Optional[str] = None
    is_field_soil: Optional[bool] = None


class SessionStartRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    session_name: str = Field(..., min_length=1, max_length=120)
    environment_type: str = Field(default="field_production", max_length=40)
    is_field_soil: Optional[bool] = Field(None, description="Đất thực địa chạy AI (True) hay mẫu thử nghiệm (False)")
    expected_health_label: Optional[str] = Field(None, max_length=20)
    notes: Optional[str] = None


class SessionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    session_name: str
    environment_type: str
    is_field_soil: bool = True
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
    is_field_soil: Optional[bool] = Field(None, description="Đất thực địa chạy AI (True) hay mẫu thử nghiệm (False)")
    control_epoch: Optional[int] = Field(None, ge=1, description="Epoch điều khiển đóng dấu lúc đọc cảm biến")
    sample_seq: Optional[int] = Field(None, ge=0, description="Số thứ tự mẫu trong epoch để chống gửi trùng")
    age_ms: int = Field(default=0, ge=0, description="Độ trễ từ lúc đọc Modbus tới lúc gửi lên server (ms)")
    timestamp: Optional[datetime] = None


class RawTelemetryResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    session_id: Optional[int] = None
    batch_id: Optional[int] = None
    control_epoch: int = 1
    batch_seq: int = 0
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float] = None
    phosphorus: Optional[float] = None
    potassium: Optional[float] = None
    data_quality: str
    is_field_soil: bool = True
    sample_seq: Optional[int] = None
    environment_label: Optional[str] = None
    median_record_id: Optional[int] = None
    measured_at: Optional[datetime] = None
    received_at: Optional[datetime] = None
    created_at: datetime


class RawIngestionResponse(BaseModel):
    status: Literal[
        "recorded",
        "ignored_paused",
        "duplicate",
        "expired_ignored",
        "ignored_batch",
        "unclaimed_ignored",
    ]
    raw_record_id: Optional[int] = None
    data_quality: Optional[str] = None
    is_field_soil: Optional[bool] = None
    environment_label: Optional[str] = None
    median_record_id: Optional[int] = None
    raw_start_id: Optional[int] = None
    raw_end_id: Optional[int] = None
    batch_progress: int = 0
    batch_size: int = 10
    should_measure: bool
    sample_interval_ms: int = 5000
    control_epoch: int = 1
    auto_boundary_rebuilt: bool = False
    accepted_seq: Optional[int] = None
    raw_count: int = 0
    batch_status: Literal["COLLECTING", "READY", "ABORTED", "IGNORED", "EXPIRED_IGNORED"] = "COLLECTING"
    batch_id: Optional[int] = None
    batch_seq: Optional[int] = None


class DeviceControlCommand(BaseModel):
    action: Literal["start_continuous", "start_batch", "stop", "set_environment"]
    target_sample_count: Optional[int] = Field(default=10, ge=1, le=100)
    sample_interval_ms: Optional[int] = Field(default=None, ge=300, le=30000)
    environment_type: Optional[str] = Field(default=None, max_length=40)
    environment_label: Optional[str] = Field(default=None, max_length=120)
    is_field_soil: Optional[bool] = Field(default=None, description="Đất thực địa chạy AI (True) hay mẫu thử nghiệm (False)")
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)
    location_accuracy_m: Optional[float] = Field(None, ge=0.0)
    location_source: Optional[str] = Field(None, max_length=30)
    location_label: Optional[str] = Field(None, max_length=100)
    zone_id: Optional[int] = None
    client_has_gps: bool = False
    session_id: Optional[int] = None

    @model_validator(mode="after")
    def _validate_coordinates_pair(self) -> "DeviceControlCommand":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Phải cung cấp đồng thời cả latitude và longitude.")
        return self


class PendingWifiCommandPayload(BaseModel):
    id: int
    action: Literal["add", "switch", "forget"]
    ssid: str
    password: Optional[str] = None
    confirm_disconnect: bool = False
    expires_at: datetime


class Esp32HardwareControlResponse(BaseModel):
    device_id: str
    is_measuring: bool
    mode: Literal["OFF", "CONTINUOUS", "SINGLE_BATCH"]
    target_sample_count: Optional[int] = None
    sample_interval_ms: int = 5000
    poll_interval_ms: int = 2000
    control_epoch: int = 1
    pending_wifi_command: Optional[PendingWifiCommandPayload] = None


class DeviceControlState(BaseModel):
    device_id: str
    is_measuring: bool
    mode: Literal["OFF", "CONTINUOUS", "SINGLE_BATCH"]
    target_sample_count: Optional[int] = None
    collected_in_batch: int = 0
    batch_size: int = 10
    sample_interval_ms: int = 5000
    poll_interval_ms: int = 2000
    control_epoch: int = 1
    current_environment_type: str = "field_production"
    current_environment_label: Optional[str] = None
    is_field_soil: bool = True
    last_seen_at: Optional[datetime] = None
    is_online: bool = False
    active_batch_id: Optional[int] = None
    pending_wifi_command: Optional[PendingWifiCommandPayload] = None


class BatchLocationDraftRequest(BaseModel):
    lat: float = Field(..., ge=-90.0, le=90.0)
    lon: float = Field(..., ge=-180.0, le=180.0)
    accuracy_m: float = Field(..., ge=0.0)
    coord_source: Literal["gps_filtered", "gps_web"]
    zone_id: Optional[int] = None


class BatchLocationPatchRequest(BaseModel):
    location_status: Optional[Literal["CONFIRMED", "UNLOCATED"]] = "CONFIRMED"
    lat: Optional[float] = Field(None, ge=-90.0, le=90.0)
    lon: Optional[float] = Field(None, ge=-180.0, le=180.0)
    accuracy_m: Optional[float] = Field(None, ge=0.0)
    coord_source: Optional[Literal["gps_filtered", "gps_web", "manual_pin"]] = None
    zone_id: Optional[int] = None
    point_label: Optional[str] = Field(None, max_length=60)

    @model_validator(mode="after")
    def _validate_location_patch(self) -> "BatchLocationPatchRequest":
        effective_status = self.location_status or "CONFIRMED"
        self.location_status = effective_status
        if effective_status == "UNLOCATED":
            return self
        if self.lat is None or self.lon is None or self.coord_source is None:
            raise ValueError("Khi xác nhận vị trí (CONFIRMED), bắt buộc cung cấp đầy đủ lat, lon và coord_source.")
        if self.coord_source != "manual_pin":
            if self.accuracy_m is None or self.accuracy_m > 25.0:
                raise ValueError(
                    "Tọa độ GPS tự động yêu cầu accuracy_m <= 25.0m; với độ chính xác kém hơn hãy chọn manual_pin."
                )
        return self


class BatchTelemetrySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float] = None
    phosphorus: Optional[float] = None
    potassium: Optional[float] = None
    environment_label: Optional[str] = None
    data_quality: Optional[str] = None
    is_field_soil: bool = True
    point_label: Optional[str] = None


class SoilBatchResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    control_epoch: int
    batch_seq: int
    client_batch_uuid: Optional[str] = None
    ingestion_source: str = "ONLINE_WIFI"
    mode: str
    zone_id: Optional[int] = None
    season_id: Optional[int] = None
    session_id: Optional[int] = None
    telemetry_record_id: Optional[int] = None
    sample_status: str
    location_status: str
    lat: Optional[float] = None
    lon: Optional[float] = None
    accuracy_m: Optional[float] = None
    coord_source: Optional[str] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime
    metrics: Optional[BatchTelemetrySummary] = None


class RawDeleteResponse(BaseModel):
    deleted_count: int
    remaining_in_batch: int
    scope: str


class OfflineRawSampleItem(BaseModel):
    moisture: float = Field(..., description="Độ ẩm đất (%)")
    temperature: float = Field(..., description="Nhiệt độ đất (°C)")
    ec: float = Field(..., description="Độ dẫn điện EC (us/cm)")
    ph: float = Field(..., description="Độ pH")
    nitrogen: Optional[float] = Field(None, description="Hàm lượng Nitơ (mg/kg)")
    phosphorus: Optional[float] = Field(None, description="Hàm lượng Photpho (mg/kg)")
    potassium: Optional[float] = Field(None, description="Hàm lượng Kali (mg/kg)")
    captured_at: Optional[datetime] = None


class OfflineBatchSyncItem(BaseModel):
    client_batch_uuid: str
    device_id: str = Field(..., min_length=1, max_length=50)
    farm_id: Optional[int] = None
    zone_id: Optional[int] = None
    measured_at: datetime
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)
    accuracy_m: Optional[float] = Field(None, ge=0.0)
    coord_source: Optional[Literal["gps_filtered", "manual_pin"]] = None
    point_label: Optional[str] = Field(None, max_length=60)
    environment_label: Optional[str] = Field(None, max_length=120)
    raw_samples: List[OfflineRawSampleItem] = Field(..., min_length=1, max_length=50)

    @field_validator("client_batch_uuid")
    @classmethod
    def _validate_client_batch_uuid(cls, value: str) -> str:
        try:
            return str(uuid.UUID(value.strip())).lower()
        except (ValueError, AttributeError) as exc:
            raise ValueError("client_batch_uuid phải là chuỗi UUID hợp lệ.") from exc

    @field_validator("measured_at")
    @classmethod
    def _validate_measured_at(cls, value: datetime) -> datetime:
        normalized = (
            value.replace(tzinfo=timezone.utc)
            if value.tzinfo is None
            else value.astimezone(timezone.utc)
        )
        max_allowed = datetime.now(timezone.utc) + timedelta(minutes=10)
        if normalized > max_allowed:
            raise ValueError("measured_at không được vượt quá thời gian hiện tại hơn 10 phút.")
        return normalized

    @model_validator(mode="after")
    def _validate_coordinates_pair(self) -> "OfflineBatchSyncItem":
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Phải cung cấp đồng thời cả latitude và longitude.")
        return self


class OfflineSyncRequest(BaseModel):
    batches: List[OfflineBatchSyncItem] = Field(..., min_length=1, max_length=20)


class OfflineSyncItemResult(BaseModel):
    client_batch_uuid: str
    status: Literal[
        "SYNCED",
        "DUPLICATE_IGNORED",
        "REJECTED_OWNERSHIP",
        "REJECTED_ZONE",
        "FAILED",
    ]
    batch_id: Optional[int] = None
    telemetry_record_id: Optional[int] = None
    data_quality: Optional[str] = None
    location_status: Optional[str] = None
    ai_health_score: Optional[float] = None
    ai_health_code: Optional[str] = None
    ai_overall_title: Optional[str] = None
    message: Optional[str] = None


class OfflineSyncResponse(BaseModel):
    total: int
    synced: int
    duplicates: int
    rejected: int
    failed: int
    results: List[OfflineSyncItemResult]
