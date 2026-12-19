from datetime import datetime
import re
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, field_validator

from app.core.security import normalize_vn_phone
from app.modules.telemetry.schemas import DeviceControlState

_EMAIL_REGEX = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


def _validate_email_value(v: str) -> str:
    cleaned = v.strip().lower()
    if not cleaned or len(cleaned) > 255 or not _EMAIL_REGEX.match(cleaned):
        raise ValueError("Định dạng email không hợp lệ.")
    local_part = cleaned.split("@", 1)[0]
    if local_part.startswith(".") or local_part.endswith(".") or ".." in local_part:
        raise ValueError("Định dạng email không hợp lệ.")
    return cleaned


def _normalize_optional_phone(v: Optional[str]) -> Optional[str]:
    if v is None:
        return None
    cleaned = v.strip()
    if not cleaned:
        return None
    return normalize_vn_phone(cleaned)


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
    locked_users: int = 0
    unverified_users: int = 0
    staff_users: int = 0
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
    email_verified: bool = False
    phone_verified: bool = False
    account_status: str = "ACTIVE"
    suspended_until: Optional[datetime] = None
    lock_reason: Optional[str] = None
    locked_at: Optional[datetime] = None
    deleted_at: Optional[datetime] = None
    has_google: bool = False
    has_password: bool = True


class AdminActivityItemResponse(BaseModel):
    id: str
    source: str
    category: str
    action: str
    summary: str
    reason: Optional[str] = None
    actor_user_id: Optional[int] = None
    actor_email: Optional[str] = None
    actor_name: Optional[str] = None
    target_type: str
    target_id: str
    target_user_id: Optional[int] = None
    metadata: Optional[Dict[str, Any]] = None
    created_at: datetime


class AdminUserDeviceBrief(BaseModel):
    device_id: str
    name: str
    is_online: bool
    is_measuring: bool
    claimed_at: Optional[datetime] = None
    last_seen_at: Optional[datetime] = None


class AdminUserDetailResponse(AdminUserItemResponse):
    owned_devices: List[AdminUserDeviceBrief]
    farm_count: int
    telemetry_count: int
    recent_activities: List[AdminActivityItemResponse]


class AdminUserCreateRequest(BaseModel):
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=30)
    auto_verify_email: bool = True

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        return _validate_email_value(v)

    @field_validator("password")
    @classmethod
    def _validate_password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Mật khẩu không được vượt quá 72 byte UTF-8.")
        return v

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Họ và tên không được để trống.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def _normalize_phone(cls, v: Optional[str]) -> Optional[str]:
        return _normalize_optional_phone(v)


class AdminUserUpdateRequest(BaseModel):
    full_name: Optional[str] = Field(default=None, max_length=120)
    email: Optional[str] = Field(default=None, max_length=255)
    phone: Optional[str] = Field(default=None, max_length=30)

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Họ và tên không được để trống.")
        return cleaned

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return None
        return _validate_email_value(v)

    @field_validator("phone")
    @classmethod
    def _normalize_phone(cls, v: Optional[str]) -> Optional[str]:
        return _normalize_optional_phone(v)


class AdminUserVerifyRequest(BaseModel):
    email_verified: Optional[bool] = None
    phone_verified: Optional[bool] = None
    reason: Optional[str] = Field(default=None, max_length=500)


class AdminUserSendResetRequest(BaseModel):
    channel: Literal["email", "sms"] = "email"
    reason: Optional[str] = Field(default=None, max_length=500)


class AdminUserSuspendRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)
    duration_hours: Optional[int] = Field(default=None, ge=1, le=8760)
    suspended_until: Optional[datetime] = None

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class AdminUserBanRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class AdminUserDeleteRequest(BaseModel):
    reason: str = Field(..., min_length=3, max_length=500)
    keep_anonymized_soil_data: bool = False

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class AdminUserUnlockRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class AdminForceLogoutRequest(BaseModel):
    reason: Optional[str] = Field(default=None, max_length=500)


class AdminForceLogoutResponse(BaseModel):
    user_id: int
    email: str
    token_version: int
    message: str


class AdminUserStatusUpdate(BaseModel):
    is_active: bool


class AdminDeviceDetailResponse(AdminDeviceItemResponse):
    ownership_logs: List[AdminOwnershipLogItemResponse]
    recent_activities: List[AdminActivityItemResponse]


class AdminStaffCreateRequest(BaseModel):
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=120)
    phone: Optional[str] = Field(default=None, max_length=30)
    role: Literal["SUPER_ADMIN", "ADMIN", "TECHNICIAN"]

    @field_validator("email", mode="before")
    @classmethod
    def _strip_email(cls, v: object) -> object:
        return v.strip().lower() if isinstance(v, str) else v

    @field_validator("email")
    @classmethod
    def _validate_email(cls, v: str) -> str:
        return _validate_email_value(v)

    @field_validator("password")
    @classmethod
    def _validate_password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Mật khẩu không được vượt quá 72 byte UTF-8.")
        return v

    @field_validator("full_name")
    @classmethod
    def _validate_full_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("Họ và tên không được để trống.")
        return cleaned

    @field_validator("phone")
    @classmethod
    def _normalize_phone(cls, v: Optional[str]) -> Optional[str]:
        return _normalize_optional_phone(v)


class AdminRoleUpdateRequest(BaseModel):
    role: Literal["USER", "TECHNICIAN", "ADMIN", "SUPER_ADMIN"]
    reason: str = Field(..., min_length=3, max_length=500)

    @field_validator("reason", mode="before")
    @classmethod
    def _strip_reason(cls, v: object) -> object:
        return v.strip() if isinstance(v, str) else v


class AdminRoleMatrixItem(BaseModel):
    role: str
    label: str
    description: str
    permissions: Dict[str, bool]
