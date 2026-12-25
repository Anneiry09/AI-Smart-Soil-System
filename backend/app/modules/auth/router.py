from typing import Optional

from fastapi import APIRouter, Body, Depends, status
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.auth.privacy_service import (
    export_personal_data,
    request_delete_account_otp,
    self_delete_account,
)
from app.modules.auth.schemas import (
    AccountDeleteResponse,
    AuthConfigResponse,
    AuthTokenResponse,
    ChangePasswordRequest,
    ForgotPasswordRequest,
    GoogleLoginRequest,
    LogoutRequest,
    OtpChallengeResponse,
    ProfileUpdateRequest,
    RefreshTokenRequest,
    ResendOtpRequest,
    ResetPasswordFirebaseRequest,
    ResetPasswordRequest,
    SelfDeleteAccountRequest,
    UpdatePreferencesRequest,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
    VerifyOtpRequest,
    VerifyPhoneFirebaseRequest,
)
from app.modules.auth.service import (
    authenticate_user,
    authenticate_with_google,
    change_user_password,
    confirm_password_reset,
    get_auth_config,
    logout_user,
    refresh_user_tokens,
    register_user,
    request_password_reset,
    resend_otp,
    reset_password_with_firebase_phone,
    update_user_preferences,
    update_user_profile,
    verify_registration_otp,
    verify_registration_phone_firebase,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.get("/config", status_code=status.HTTP_200_OK, response_model=AuthConfigResponse)
def get_auth_config_endpoint():
    """Lấy cấu hình khả năng xác thực công khai (Email/SMS OTP, Google OAuth)."""
    return get_auth_config()


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=OtpChallengeResponse)
def register_endpoint(payload: UserRegisterRequest, db: Session = Depends(get_db)):
    """Đăng ký tài khoản nông hộ mới và gửi mã OTP xác thực qua Email hoặc SMS."""
    return register_user(db, payload)


@router.post("/verify-otp", status_code=status.HTTP_200_OK, response_model=AuthTokenResponse)
def verify_otp_endpoint(payload: VerifyOtpRequest, db: Session = Depends(get_db)):
    """Xác thực mã OTP 6 số qua Email sau đăng ký để kích hoạt tài khoản và nhận JWT."""
    return verify_registration_otp(db, payload)


@router.post(
    "/verify-phone-firebase",
    status_code=status.HTTP_200_OK,
    response_model=AuthTokenResponse,
)
def verify_phone_firebase_endpoint(
    payload: VerifyPhoneFirebaseRequest,
    db: Session = Depends(get_db),
):
    """Xác thực Firebase Phone ID Token sau đăng ký để kích hoạt SĐT và nhận JWT."""
    return verify_registration_phone_firebase(db, payload)


@router.post("/resend-otp", status_code=status.HTTP_200_OK, response_model=OtpChallengeResponse)
def resend_otp_endpoint(payload: ResendOtpRequest, db: Session = Depends(get_db)):
    """Gửi lại mã OTP Email xác thực đăng ký hoặc khôi phục mật khẩu (có giới hạn tần suất)."""
    return resend_otp(db, payload)


@router.post("/forgot-password", status_code=status.HTTP_200_OK)
def forgot_password_endpoint(payload: ForgotPasswordRequest, db: Session = Depends(get_db)):
    """Yêu cầu gửi mã OTP 6 số qua Email có hiệu lực 5 phút để đặt lại mật khẩu."""
    return request_password_reset(db, payload)


@router.post("/reset-password", status_code=status.HTTP_200_OK)
def reset_password_endpoint(payload: ResetPasswordRequest, db: Session = Depends(get_db)):
    """Xác thực OTP Email khôi phục mật khẩu, đổi mật khẩu mới và thu hồi mọi phiên JWT cũ."""
    return confirm_password_reset(db, payload)


@router.post("/reset-password-firebase", status_code=status.HTTP_200_OK)
def reset_password_firebase_endpoint(
    payload: ResetPasswordFirebaseRequest,
    db: Session = Depends(get_db),
):
    """Đặt lại mật khẩu bằng Firebase Phone ID Token và thu hồi mọi phiên JWT cũ."""
    return reset_password_with_firebase_phone(db, payload)


@router.post("/login", status_code=status.HTTP_200_OK, response_model=AuthTokenResponse)
def login_endpoint(payload: UserLoginRequest, db: Session = Depends(get_db)):
    """Đăng nhập bằng email và mật khẩu để nhận Access/Refresh JWT."""
    return authenticate_user(db, payload)


@router.post("/google", status_code=status.HTTP_200_OK, response_model=AuthTokenResponse)
def google_login_endpoint(payload: GoogleLoginRequest, db: Session = Depends(get_db)):
    """Đăng nhập hoặc tự động liên kết tài khoản bằng Google ID Token."""
    return authenticate_with_google(db, payload)


@router.post("/refresh", status_code=status.HTTP_200_OK, response_model=AuthTokenResponse)
def refresh_endpoint(payload: RefreshTokenRequest, db: Session = Depends(get_db)):
    """Làm mới cặp Access/Refresh JWT từ Refresh Token còn hiệu lực."""
    return refresh_user_tokens(db, payload.refresh_token)


@router.post("/logout", status_code=status.HTTP_200_OK)
def logout_endpoint(
    payload: Optional[LogoutRequest] = Body(default=None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Đăng xuất tài khoản (hỗ trợ revoke_all=True để thu hồi phiên trên mọi thiết bị)."""
    revoke_all = bool(payload.revoke_all) if payload is not None else False
    return logout_user(db, current_user, revoke_all=revoke_all)


@router.get("/me", status_code=status.HTTP_200_OK, response_model=UserProfileResponse)
def get_me_endpoint(current_user: User = Depends(get_current_user)):
    """Lấy hồ sơ tài khoản đang đăng nhập."""
    return UserProfileResponse.model_validate(current_user)


@router.patch("/me", status_code=status.HTTP_200_OK, response_model=UserProfileResponse)
def update_me_endpoint(
    payload: ProfileUpdateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cập nhật họ tên và ảnh đại diện (ảnh JPEG/PNG/WebP <= 200 KB hoặc preset màu)."""
    return update_user_profile(db, current_user, payload)


@router.post("/me/change-password", status_code=status.HTTP_200_OK)
def change_password_endpoint(
    payload: ChangePasswordRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Đổi mật khẩu (hoặc đặt mật khẩu lần đầu cho tài khoản Google) và cấp lại JWT mới."""
    return change_user_password(db, current_user, payload)


@router.get("/me/export-data", status_code=status.HTTP_200_OK)
def export_my_personal_data_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Tải bản sao dữ liệu cá nhân dạng JSON theo Nghị định 13/2023/NĐ-CP."""
    data = export_personal_data(db, current_user)
    return JSONResponse(
        content=data,
        headers={"Content-Disposition": 'attachment; filename="smartsoil-personal-data.json"'},
    )


@router.post("/me/delete-otp", status_code=status.HTTP_200_OK, response_model=OtpChallengeResponse)
def request_delete_account_otp_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Gửi mã OTP 6 chữ số qua email để xác nhận xóa tài khoản (dành cho tài khoản Google-only)."""
    return request_delete_account_otp(db, current_user)


@router.post("/me/delete", status_code=status.HTTP_200_OK, response_model=AccountDeleteResponse)
def self_delete_account_endpoint(
    payload: SelfDeleteAccountRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Người dùng tự xóa vĩnh viễn tài khoản và dữ liệu cá nhân (Nghị định 13/2023/NĐ-CP)."""
    return self_delete_account(db, user=current_user, payload=payload)


@router.patch("/preferences", status_code=status.HTTP_200_OK, response_model=UserProfileResponse)
def update_preferences_endpoint(
    payload: UpdatePreferencesRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Cập nhật kênh nhận OTP ưa thích (email hoặc sms)."""
    return update_user_preferences(db, current_user, payload)
