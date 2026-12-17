from datetime import datetime
from typing import Any, Dict, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.modules.telemetry.schemas import DeviceControlState


class AdminDeviceCreateRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=100)
    firmware_version: Optional[str] = Field(default=None, max_length=30)
    issue_api_key: bool = True

    @field_validator("device_id", "name")
    @classmethod
    def _strip_required_strings(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("Trường này không được để trống.")
        return cleaned


class AdminDeviceResetKeyRequest(BaseModel):
    regenerate_claim_code: bool = False


class AdminDeviceItemResponse(BaseModel):
    id: int
    device_id: str
    name: str
    firmware_version: Optional[str] = None
    claim_code: str
    qr_uri: str
    has_api_key: bool
    calibration_config: Dict[str, Any]
    deployment_mode: str = "PORTABLE"
    is_measuring: bool
    is_field_soil: bool
    current_environment_type: str = "field_production"
    current_environment_label: Optional[str] = None
    is_active: bool
    is_online: bool
    last_seen_at: Optional[datetime] = None
    owner_user_id: Optional[int] = None
    owner_email: Optional[str] = None
    owner_full_name: Optional[str] = None
    claimed_at: Optional[datetime] = None
    created_at: datetime


class AdminDeviceProvisionResponse(AdminDeviceItemResponse):
    plain_api_key: Optional[str] = None


class AdminCalibrationUpdate(BaseModel):
    ph_offset: Optional[float] = None
    ph_scale: Optional[float] = Field(default=None, gt=0.0)
    ec_scale: Optional[float] = Field(default=None, gt=0.0)
    temp_offset: Optional[float] = None
    moisture_offset: Optional[float] = None


class AdminTestModeRequest(BaseModel):
    enabled: bool
    action: Optional[Literal["start_batch", "start_continuous", "stop", "set_environment"]] = None
    target_sample_count: int = Field(default=10, ge=1, le=100)
    environment_type: str = Field(default="other_test", max_length=40)
    environment_label: Optional[str] = Field(default="Hiệu chuẩn Admin", max_length=120)
    session_name: Optional[str] = Field(default=None, max_length=120)
    release_device: bool = False


class AdminTestModeResponse(BaseModel):
    device_id: str
    enabled: bool
    owner_user_id: Optional[int] = None
    session_id: Optional[int] = None
    is_measuring: bool
    is_field_soil: bool
    control_epoch: int
    current_environment_type: str
    current_environment_label: Optional[str] = None
    control_state: DeviceControlState


class AdminForceUnbindRequest(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


class AdminOwnershipLogItemResponse(BaseModel):
    id: int
    device_id: str
    user_id: Optional[int] = None
    user_email: Optional[str] = None
    action: str
    performed_by_user_id: Optional[int] = None
    performed_by_email: Optional[str] = None
    note: Optional[str] = None
    created_at: datetime


class AdminOverviewResponse(BaseModel):
    total_users: int
    active_users: int
    total_devices: int
    online_devices: int
    claimed_devices: int
    unclaimed_devices: int


class AdminUserItemResponse(BaseModel):
    id: int
    email: str
    full_name: str
    phone: Optional[str] = None
    role: str
    is_active: bool
    owned_device_count: int
    created_at: datetime


class AdminUserStatusUpdate(BaseModel):
    is_active: bool
