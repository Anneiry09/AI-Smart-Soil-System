from datetime import datetime
import re
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.core.security import normalize_vn_phone

_EMAIL_REGEX = re.compile(
    r"^[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$"
)


class UserRegisterRequest(BaseModel):
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=8, max_length=128)
    full_name: str = Field(..., min_length=1, max_length=120)
    phone: Optional[str] = Field(None, max_length=30)
    verification_channel: Literal["email", "sms"] = "email"

    @field_validator("email", mode="before")
    @classmethod
    def _normalize_email(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip().lower()
        return v

    @field_validator("email")
    @classmethod
    def _validate_email_format(cls, v: str) -> str:
        if not v or len(v) > 255 or not _EMAIL_REGEX.match(v):
            raise ValueError("Định dạng email không hợp lệ.")
        local_part = v.split("@", 1)[0]
        if local_part.startswith(".") or local_part.endswith(".") or ".." in local_part:
            raise ValueError("Định dạng email không hợp lệ.")
        return v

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
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            return None
        return normalize_vn_phone(cleaned)


class UserLoginRequest(BaseModel):
    email: str
    password: str


class GoogleLoginRequest(BaseModel):
    id_token: str = Field(..., min_length=10)


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(..., min_length=1)


class LogoutRequest(BaseModel):
    revoke_all: bool = False


class UserProfileResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    email: str
    full_name: str
    phone: Optional[str] = None
    role: str
    is_active: bool
    account_status: str = "ACTIVE"
    email_verified: bool
    phone_verified: bool
    preferred_otp_channel: str
    has_password: bool
    created_at: datetime


class AuthTokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
    user: UserProfileResponse


class FirebaseWebConfigResponse(BaseModel):
    api_key: str
    auth_domain: str
    project_id: str
    app_id: str
    messaging_sender_id: Optional[str] = None


class FirebaseMobileConfigResponse(BaseModel):
    project_id: str
    messaging_sender_id: Optional[str] = None
    android_api_key: Optional[str] = None
    android_app_id: Optional[str] = None
    ios_api_key: Optional[str] = None
    ios_app_id: Optional[str] = None
    ios_bundle_id: Optional[str] = None


class AuthConfigResponse(BaseModel):
    email_enabled: bool
    sms_enabled: bool
    sms_provider: str = "firebase"
    google_enabled: bool
    google_web_client_id: Optional[str] = None
    otp_expire_seconds: int
    firebase_web_config: Optional[FirebaseWebConfigResponse] = None
    firebase_mobile_config: Optional[FirebaseMobileConfigResponse] = None


class OtpChallengeResponse(BaseModel):
    requires_verification: bool = True
    channel: Literal["email", "sms"]
    provider: str = "email_smtp"
    phone_e164: Optional[str] = None
    masked_destination: str
    expires_in_seconds: int
    resend_after_seconds: int
    message: str


class VerifyPhoneFirebaseRequest(BaseModel):
    identifier: Optional[str] = Field(default=None, max_length=255)
    firebase_id_token: str = Field(..., min_length=20, max_length=8192)

    @field_validator("identifier", mode="before")
    @classmethod
    def _strip_optional_identifier(cls, v: object) -> object:
        if isinstance(v, str):
            cleaned = v.strip()
            return cleaned or None
        return v

    @field_validator("firebase_id_token", mode="before")
    @classmethod
    def _strip_firebase_token(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class ResetPasswordFirebaseRequest(BaseModel):
    firebase_id_token: str = Field(..., min_length=20, max_length=8192)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("firebase_id_token", mode="before")
    @classmethod
    def _strip_firebase_token(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("new_password")
    @classmethod
    def _validate_password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Mật khẩu không được vượt quá 72 byte UTF-8.")
        return v


class VerifyOtpRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)
    code: str = Field(..., min_length=6, max_length=6)
    channel: Literal["email", "sms"]

    @field_validator("identifier", "code", mode="before")
    @classmethod
    def _strip_text(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class ResendOtpRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)
    purpose: Literal["REGISTER", "RESET_PASSWORD"]
    channel: Literal["email", "sms"]

    @field_validator("identifier", mode="before")
    @classmethod
    def _strip_identifier(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class UpdatePreferencesRequest(BaseModel):
    preferred_otp_channel: Literal["email", "sms"]


class ForgotPasswordRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)
    channel: Literal["email", "sms"] = "email"

    @field_validator("identifier", mode="before")
    @classmethod
    def _strip_identifier(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class ResetPasswordRequest(BaseModel):
    identifier: str = Field(..., min_length=1, max_length=255)
    channel: Literal["email", "sms"]
    code: str = Field(..., min_length=6, max_length=6)
    new_password: str = Field(..., min_length=8, max_length=128)

    @field_validator("identifier", "code", mode="before")
    @classmethod
    def _strip_text(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("new_password")
    @classmethod
    def _validate_password_bytes(cls, v: str) -> str:
        if len(v.encode("utf-8")) > 72:
            raise ValueError("Mật khẩu không được vượt quá 72 byte UTF-8.")
        return v


class SelfDeleteAccountRequest(BaseModel):
    confirmation_text: str = Field(..., min_length=1, max_length=50)
    password: Optional[str] = Field(default=None, max_length=128)
    otp_code: Optional[str] = Field(default=None, max_length=12)
    keep_anonymized_soil_data: bool = False

    @field_validator("confirmation_text", "otp_code", mode="before")
    @classmethod
    def _strip_optional_text(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v


class AccountDeleteResponse(BaseModel):
    user_id: int
    account_status: str = "DELETED"
    unbound_devices_count: int
    keep_anonymized_soil_data: bool
    deleted_at: datetime
    message: str
