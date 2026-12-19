from datetime import datetime, timezone
from typing import Optional

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import decode_jwt_token
from app.modules.auth.models import User
from app.modules.farms.models import Device, Farm, Zone

STAFF_ROLES = ("SUPER_ADMIN", "ADMIN", "TECHNICIAN")
ADMIN_ROLES = ("SUPER_ADMIN", "ADMIN")


def ensure_user_active_or_auto_unlock(
    db: Session,
    user: User,
    *,
    now: Optional[datetime] = None,
) -> None:
    """Kiểm tra trạng thái tài khoản; tự động khôi phục ACTIVE nếu SUSPENDED đã quá hạn."""
    ref_now = now if now is not None else datetime.now(timezone.utc)
    if ref_now.tzinfo is None:
        ref_now = ref_now.replace(tzinfo=timezone.utc)

    account_status = (getattr(user, "account_status", None) or "ACTIVE").strip().upper()
    if account_status == "SUSPENDED" and user.suspended_until is not None:
        suspended_until = user.suspended_until
        if suspended_until.tzinfo is None:
            suspended_until = suspended_until.replace(tzinfo=timezone.utc)
        if suspended_until <= ref_now:
            user.account_status = "ACTIVE"
            user.is_active = True
            user.suspended_until = None
            user.lock_reason = None
            user.locked_at = None
            user.locked_by_user_id = None
            db.add(user)
            db.commit()
            db.refresh(user)
            return

    reason = (user.lock_reason or "").strip()
    if account_status == "DELETED":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản này đã bị xóa khỏi hệ thống.",
        )

    if account_status == "BANNED":
        detail = "Tài khoản đã bị khóa vĩnh viễn."
        if reason:
            detail = f"{detail} Lý do: {reason}"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )

    if account_status == "SUSPENDED":
        detail = "Tài khoản đang bị tạm khóa"
        if user.suspended_until is not None:
            suspended_until = user.suspended_until
            if suspended_until.tzinfo is None:
                suspended_until = suspended_until.replace(tzinfo=timezone.utc)
            detail = (
                f"{detail} đến "
                f"{suspended_until.astimezone(timezone.utc).strftime('%d/%m/%Y %H:%M UTC')}"
            )
        detail = f"{detail}."
        if reason:
            detail = f"{detail} Lý do: {reason}"
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=detail,
        )

    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Tài khoản đã bị khóa hoặc vô hiệu hóa.",
        )


def extract_bearer_token(authorization: Optional[str] = Header(None)) -> str:
    """Trích xuất chuỗi JWT từ header Authorization: Bearer <token>."""
    if not authorization:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Thiếu thông tin xác thực (Authorization Bearer token).",
            headers={"WWW-Authenticate": "Bearer"},
        )
    parts = authorization.strip().split(None, 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Định dạng Authorization không hợp lệ (yêu cầu 'Bearer <token>').",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return parts[1].strip()


def get_current_user(
    token: str = Depends(extract_bearer_token),
    db: Session = Depends(get_db),
) -> User:
    """Giải mã Access Token, kiểm tra token_version trước rồi mới kiểm tra trạng thái tài khoản."""
    payload = decode_jwt_token(token, expected_type="access")
    user_id = int(payload["sub"])

    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Tài khoản không tồn tại hoặc phiên đăng nhập không hợp lệ.",
        )

    if int(user.token_version) != int(payload["ver"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Phiên đăng nhập đã hết hiệu lực. Vui lòng đăng nhập lại.",
        )

    ensure_user_active_or_auto_unlock(db, user)

    return user


def require_staff(current_user: User = Depends(get_current_user)) -> User:
    """Chốt chặn phân quyền cho nhóm nhân sự vận hành (SUPER_ADMIN, ADMIN, TECHNICIAN)."""
    if current_user.role not in STAFF_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Yêu cầu quyền nhân sự vận hành (TECHNICIAN, ADMIN hoặc SUPER_ADMIN).",
        )
    return current_user


def require_admin(current_user: User = Depends(get_current_user)) -> User:
    """Chốt chặn phân quyền cho nhóm Quản trị viên (SUPER_ADMIN, ADMIN)."""
    if current_user.role not in ADMIN_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Yêu cầu quyền Quản trị viên (ADMIN hoặc SUPER_ADMIN).",
        )
    return current_user


def require_super_admin(current_user: User = Depends(get_current_user)) -> User:
    """Chốt chặn phân quyền tối cao chỉ cho phép Siêu quản trị viên (SUPER_ADMIN)."""
    if current_user.role != "SUPER_ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Yêu cầu quyền Siêu quản trị viên (SUPER_ADMIN).",
        )
    return current_user


def assert_farm_owner(db: Session, farm_id: int, user: User) -> Farm:
    """Kiểm tra tồn tại vườn (404) và quyền sở hữu của user hiện tại (403)."""
    farm = db.query(Farm).filter(Farm.id == farm_id).first()
    if farm is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy vườn.",
        )
    if farm.owner_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền truy cập vườn này.",
        )
    return farm


def assert_zone_owner(db: Session, zone_id: int, user: User) -> Zone:
    """Kiểm tra tồn tại khu vực/lô trồng (404) và quyền sở hữu qua Farm (403)."""
    row = (
        db.query(Zone, Farm)
        .join(Farm, Zone.farm_id == Farm.id)
        .filter(Zone.id == zone_id)
        .first()
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy khu vực (zone).",
        )
    zone, farm = row
    if farm.owner_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền truy cập khu vực (zone) này.",
        )
    return zone


def assert_active_device_owner(db: Session, device_id: str, user: User) -> Device:
    """Kiểm tra thiết bị đã đăng ký (404), đang hoạt động (403) và thuộc quyền sở hữu của user (403)."""
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Thiết bị '{device_id}' chưa được đăng ký trong hệ thống.",
        )
    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Thiết bị đang bị vô hiệu hóa.",
        )
    if device.owner_user_id != user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không phải chủ sở hữu hiện tại của thiết bị này.",
        )
    return device
