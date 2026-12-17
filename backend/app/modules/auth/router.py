from typing import Optional

from fastapi import APIRouter, Body, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    AuthTokenResponse,
    LogoutRequest,
    RefreshTokenRequest,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
)
from app.modules.auth.service import (
    authenticate_user,
    logout_user,
    refresh_user_tokens,
    register_user,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


@router.post("/register", status_code=status.HTTP_201_CREATED, response_model=AuthTokenResponse)
def register_endpoint(payload: UserRegisterRequest, db: Session = Depends(get_db)):
    """Đăng ký tài khoản nông hộ mới."""
    return register_user(db, payload)


@router.post("/login", status_code=status.HTTP_200_OK, response_model=AuthTokenResponse)
def login_endpoint(payload: UserLoginRequest, db: Session = Depends(get_db)):
    """Đăng nhập bằng email và mật khẩu để nhận Access/Refresh JWT."""
    return authenticate_user(db, payload)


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
