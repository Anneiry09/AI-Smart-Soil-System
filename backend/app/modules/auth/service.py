from typing import Optional

from fastapi import HTTPException, status
from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import (
    create_access_token,
    create_refresh_token,
    decode_jwt_token,
    hash_password,
    verify_password,
)
from app.modules.auth.models import User
from app.modules.auth.schemas import (
    AuthTokenResponse,
    UserLoginRequest,
    UserProfileResponse,
    UserRegisterRequest,
)


def _build_auth_token_response(user: User) -> AuthTokenResponse:
    access_token = create_access_token(
        user_id=user.id,
        role=user.role,
        token_version=int(user.token_version),
    )
    refresh_token = create_refresh_token(
        user_id=user.id,
        token_version=int(user.token_version),
    )
    return AuthTokenResponse(
        access_token=access_token,
        refresh_token=refresh_token,
        token_type="bearer",
        expires_in=settings.ACCESS_TOKEN_EXPIRE_MINUTES * 60,
        user=UserProfileResponse.model_validate(user),
    )


def register_user(db: Session, payload: UserRegisterRequest) -> AuthTokenResponse:
    """Đăng ký tài khoản USER mới và cấp ngay cặp JWT Access/Refresh Token."""
    normalized_email = payload.email.strip().lower()
    existing = db.query(User).filter(func.lower(User.email) == normalized_email).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email này đã được đăng ký sử dụng.",
        )

    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        phone=payload.phone,
        role="USER",
        is_active=True,
        token_version=1,
    )
    db.add(user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email này đã được đăng ký sử dụng.",
        )

    db.refresh(user)
    return _build_auth_token_response(user)


def authenticate_user(db: Session, payload: UserLoginRequest) -> AuthTokenResponse:
    """Xác thực email & mật khẩu, kiểm tra trạng thái hoạt động và cấp cặp JWT."""
    normalized_email = (payload.email or "").strip().lower()
    user = db.query(User).filter(func.lower(User.email) == normalized_email).first()
    if user is None or not verify_password(payload.password or "", user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email hoặc mật khẩu không chính xác.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản đã bị khóa hoặc vô hiệu hóa.",
        )

    return _build_auth_token_response(user)


def refresh_user_tokens(db: Session, refresh_token: str) -> AuthTokenResponse:
    """Xoay mới cặp Access/Refresh Token mà không phá vỡ phiên song song trên thiết bị khác."""
    payload = decode_jwt_token(refresh_token, expected_type="refresh")
    user_id = int(payload["sub"])

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tài khoản không tồn tại hoặc phiên đăng nhập không hợp lệ.",
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản đã bị khóa hoặc vô hiệu hóa.",
        )

    if int(user.token_version) != int(payload["ver"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập đã hết hiệu lực. Vui lòng đăng nhập lại.",
        )

    return _build_auth_token_response(user)


def logout_user(db: Session, user: User, revoke_all: bool = False) -> dict:
    """Đăng xuất phiên hiện tại hoặc thu hồi toàn bộ phiên trên mọi thiết bị qua token_version."""
    if revoke_all:
        user.token_version = int(user.token_version) + 1
        db.add(user)
        db.commit()
        db.refresh(user)
    return {"status": "logged_out", "revoked_all": bool(revoke_all)}


def seed_default_admin(db: Session) -> Optional[User]:
    """Khởi tạo idempotent tài khoản ADMIN mặc định từ biến môi trường (không ghi đè mật khẩu cũ)."""
    email = (settings.ADMIN_SEED_EMAIL or "").strip().lower()
    password = (settings.ADMIN_SEED_PASSWORD or "").strip()
    full_name = (settings.ADMIN_SEED_FULL_NAME or "").strip() or "Quản trị viên Hệ thống"

    if not email or not password:
        return None

    existing = db.query(User).filter(func.lower(User.email) == email).first()
    if existing is not None:
        changed = False
        if existing.role != "ADMIN":
            existing.role = "ADMIN"
            changed = True
        if not existing.is_active:
            existing.is_active = True
            changed = True
        if changed:
            db.add(existing)
            db.commit()
            db.refresh(existing)
        return existing

    admin_user = User(
        email=email,
        password_hash=hash_password(password),
        full_name=full_name,
        role="ADMIN",
        is_active=True,
        email_verified=True,
        token_version=1,
    )
    db.add(admin_user)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return db.query(User).filter(func.lower(User.email) == email).first()

    db.refresh(admin_user)
    return admin_user
