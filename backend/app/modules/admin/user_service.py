"""Nghiệp vụ quản lý vòng đời tài khoản người dùng dành cho Quản trị viên (ADMIN / SUPER_ADMIN)."""

from datetime import date, datetime, time, timedelta, timezone
from typing import Dict, List, Optional, Union

from fastapi import HTTPException, status
from sqlalchemy import and_, case, exists, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.security import hash_password, normalize_vn_phone
from app.modules.admin.audit import list_user_activity_history, record_audit_log
from app.modules.admin.schemas import (
    AdminActivityItemResponse,
    AdminForceLogoutRequest,
    AdminForceLogoutResponse,
    AdminRoleMatrixItem,
    AdminRoleUpdateRequest,
    AdminStaffCreateRequest,
    AdminUserBanRequest,
    AdminUserCreateRequest,
    AdminUserDeleteRequest,
    AdminUserDetailResponse,
    AdminUserDeviceBrief,
    AdminUserItemResponse,
    AdminUserSendResetRequest,
    AdminUserStatusUpdate,
    AdminUserSuspendRequest,
    AdminUserUnlockRequest,
    AdminUserUpdateRequest,
    AdminUserVerifyRequest,
)
from app.modules.auth.models import User
from app.modules.auth.privacy_service import anonymize_and_delete_user_account
from app.modules.auth.schemas import AccountDeleteResponse, OtpChallengeResponse
from app.modules.auth.service import (
    _build_otp_challenge_response,
    _ensure_channel_enabled,
    _resolve_channel_destination,
    create_and_send_otp,
)
from app.modules.devices.service import is_device_online
from app.modules.farms.models import Device, Farm
from app.modules.telemetry.models import TelemetryRecord

ADMIN_SELF_LOCK_DETAIL = "Không thể tự khóa tài khoản Quản trị viên đang đăng nhập."
ADMIN_PROTECTED_TARGET_DETAIL = (
    "Chỉ Siêu quản trị viên (SUPER_ADMIN) mới có quyền thao tác lên tài khoản quản trị."
)
LAST_SUPER_ADMIN_LOCK_DETAIL = (
    "Không thể khóa Siêu quản trị viên hoạt động cuối cùng của hệ thống."
)
SELF_ROLE_CHANGE_DETAIL = "Không thể tự thay đổi vai trò của tài khoản đang đăng nhập."
LAST_SUPER_ADMIN_DEMOTE_DETAIL = (
    "Không thể hạ quyền Siêu quản trị viên hoạt động cuối cùng của hệ thống."
)

_ROLE_RANK = {
    "USER": 0,
    "TECHNICIAN": 1,
    "ADMIN": 2,
    "SUPER_ADMIN": 3,
}


def _assert_can_manage_target_user(
    db: Session,
    actor: User,
    target: User,
    *,
    locking: bool = False,
) -> None:
    """Chốt phân quyền tập trung khi thao tác trên tài khoản người dùng mục tiêu."""
    if (target.account_status or "").strip().upper() == "DELETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tài khoản này đã bị xóa vĩnh viễn và không thể thao tác.",
        )

    if locking and target.id == actor.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=ADMIN_SELF_LOCK_DETAIL,
        )

    if actor.role == "ADMIN" and target.role in ("ADMIN", "SUPER_ADMIN"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=ADMIN_PROTECTED_TARGET_DETAIL,
        )

    if locking and target.role == "SUPER_ADMIN":
        active_supers = (
            db.query(User.id)
            .filter(
                User.role == "SUPER_ADMIN",
                User.is_active.is_(True),
                User.account_status == "ACTIVE",
            )
            .with_for_update()
            .all()
        )
        remaining = sum(1 for (uid,) in active_supers if uid != target.id)
        if remaining < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=LAST_SUPER_ADMIN_LOCK_DETAIL,
            )


def _owned_device_count(db: Session, user_id: int) -> int:
    return int(
        db.query(func.count(Device.id))
        .filter(Device.owner_user_id == user_id)
        .scalar()
        or 0
    )


def _serialize_admin_user_item(
    user: User,
    owned_device_count: int = 0,
) -> AdminUserItemResponse:
    return AdminUserItemResponse(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        phone=user.phone,
        role=user.role,
        is_active=bool(user.is_active),
        owned_device_count=int(owned_device_count),
        created_at=user.created_at,
        email_verified=bool(user.email_verified),
        phone_verified=bool(user.phone_verified),
        account_status=(user.account_status or "ACTIVE"),
        suspended_until=user.suspended_until,
        lock_reason=user.lock_reason,
        locked_at=user.locked_at,
        deleted_at=user.deleted_at,
        has_google=bool(user.google_sub),
        has_password=bool(user.password_hash),
    )


def _parse_date_bound(
    value: Optional[Union[datetime, date, str]],
    *,
    end_of_day: bool = False,
) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
    if isinstance(value, date):
        t = time(23, 59, 59, 999999) if end_of_day else time(0, 0, 0, 0)
        return datetime.combine(value, t, tzinfo=timezone.utc)

    raw = str(value).strip()
    if not raw:
        return None
    try:
        if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
            parsed_date = date.fromisoformat(raw)
            t = time(23, 59, 59, 999999) if end_of_day else time(0, 0, 0, 0)
            return datetime.combine(parsed_date, t, tzinfo=timezone.utc)
        iso_str = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        parsed_dt = datetime.fromisoformat(iso_str)
        return parsed_dt if parsed_dt.tzinfo is not None else parsed_dt.replace(tzinfo=timezone.utc)
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Định dạng thời gian không hợp lệ: '{raw}'.",
        )


def list_admin_users_filtered(
    db: Session,
    *,
    q: Optional[str] = None,
    account_status: Optional[str] = None,
    verified: Optional[bool] = None,
    has_device: Optional[bool] = None,
    registered_from: Optional[Union[datetime, date, str]] = None,
    registered_to: Optional[Union[datetime, date, str]] = None,
    role: Optional[str] = None,
    limit: int = 200,
) -> List[AdminUserItemResponse]:
    """Liệt kê tài khoản người dùng hỗ trợ tìm kiếm đa điều kiện (tối đa 200 bản ghi)."""
    safe_limit = max(1, min(int(limit), 200))
    query = db.query(User)

    keyword = (q or "").strip()
    if keyword:
        pattern = f"%{keyword}%"
        search_clauses = [
            User.full_name.ilike(pattern),
            User.email.ilike(pattern),
            User.phone.ilike(pattern),
        ]
        try:
            norm_phone = normalize_vn_phone(keyword)
            search_clauses.append(User.phone == norm_phone)
        except ValueError:
            compact_digits = "".join(ch for ch in keyword if ch.isdigit())
            if compact_digits.startswith("0") and len(compact_digits) >= 4:
                search_clauses.append(User.phone.ilike(f"%84{compact_digits[1:]}%"))
        query = query.filter(or_(*search_clauses))

    status_filter = (account_status or "").strip().upper()
    if status_filter == "DELETED":
        query = query.filter(User.account_status == "DELETED")
    else:
        query = query.filter(User.account_status != "DELETED")
        if status_filter and status_filter != "ALL":
            if status_filter == "UNVERIFIED":
                query = query.filter(
                    and_(User.email_verified.is_(False), User.phone_verified.is_(False))
                )
            elif status_filter == "ACTIVE":
                query = query.filter(
                    and_(User.account_status == "ACTIVE", User.is_active.is_(True))
                )
            elif status_filter in ("SUSPENDED", "BANNED"):
                query = query.filter(User.account_status == status_filter)
            else:
                return []

    if verified is True:
        query = query.filter(
            or_(User.email_verified.is_(True), User.phone_verified.is_(True))
        )
    elif verified is False:
        query = query.filter(
            and_(User.email_verified.is_(False), User.phone_verified.is_(False))
        )

    if has_device is True:
        query = query.filter(exists().where(Device.owner_user_id == User.id))
    elif has_device is False:
        query = query.filter(~exists().where(Device.owner_user_id == User.id))

    role_filter = (role or "").strip().upper()
    if role_filter and role_filter != "ALL":
        query = query.filter(User.role == role_filter)

    from_dt = _parse_date_bound(registered_from, end_of_day=False)
    to_dt = _parse_date_bound(registered_to, end_of_day=True)
    if from_dt is not None:
        query = query.filter(User.created_at >= from_dt)
    if to_dt is not None:
        query = query.filter(User.created_at <= to_dt)

    users = query.order_by(User.id.asc()).limit(safe_limit).all()
    if not users:
        return []

    user_ids = [u.id for u in users]
    counts_rows = (
        db.query(Device.owner_user_id, func.count(Device.id))
        .filter(Device.owner_user_id.in_(user_ids))
        .group_by(Device.owner_user_id)
        .all()
    )
    device_counts: Dict[int, int] = {
        int(uid): int(cnt) for uid, cnt in counts_rows if uid is not None
    }

    return [
        _serialize_admin_user_item(u, owned_device_count=device_counts.get(u.id, 0))
        for u in users
    ]


def get_admin_user_detail(
    db: Session,
    *,
    user_id: int,
) -> AdminUserDetailResponse:
    """Lấy hồ sơ chi tiết tài khoản kèm danh sách thiết bị, số vườn, số mẫu đo và lịch sử hoạt động."""
    user = db.query(User).filter(User.id == user_id).first()
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    now = datetime.now(timezone.utc)
    devices = (
        db.query(Device)
        .filter(Device.owner_user_id == user.id)
        .order_by(Device.id.asc())
        .all()
    )
    owned_devices = [
        AdminUserDeviceBrief(
            device_id=d.device_id,
            name=d.name,
            is_online=is_device_online(d.last_seen_at, now=now),
            is_measuring=bool(d.is_measuring),
            claimed_at=d.claimed_at,
            last_seen_at=d.last_seen_at,
        )
        for d in devices
    ]

    farm_count = int(
        db.query(func.count(Farm.id))
        .filter(Farm.owner_user_id == user.id)
        .scalar()
        or 0
    )
    telemetry_count = int(
        db.query(func.count(TelemetryRecord.id))
        .filter(TelemetryRecord.owner_user_id == user.id)
        .scalar()
        or 0
    )
    raw_activities = list_user_activity_history(db, user_id=user.id, limit=40)
    recent_activities = [AdminActivityItemResponse(**item) for item in raw_activities]

    base_item = _serialize_admin_user_item(user, owned_device_count=len(owned_devices))
    return AdminUserDetailResponse(
        **base_item.model_dump(),
        owned_devices=owned_devices,
        farm_count=farm_count,
        telemetry_count=telemetry_count,
        recent_activities=recent_activities,
    )


def create_admin_user(
    db: Session,
    *,
    payload: AdminUserCreateRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Tạo tài khoản USER mới bởi Quản trị viên (luôn gán role='USER', chuẩn hóa email/SĐT)."""
    normalized_email = payload.email.strip().lower()
    existing_email = (
        db.query(User.id).filter(func.lower(User.email) == normalized_email).first()
    )
    if existing_email is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email này đã được đăng ký sử dụng.",
        )

    normalized_phone = payload.phone
    if normalized_phone is not None:
        existing_phone = (
            db.query(User.id).filter(User.phone == normalized_phone).first()
        )
        if existing_phone is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Số điện thoại này đã được đăng ký sử dụng.",
            )

    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        phone=normalized_phone,
        role="USER",
        is_active=True,
        account_status="ACTIVE",
        email_verified=bool(payload.auto_verify_email),
        phone_verified=False,
        preferred_otp_channel="email",
        token_version=1,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email hoặc số điện thoại này đã được đăng ký sử dụng.",
        )

    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="ADMIN_CREATED_USER",
        summary=f"Tạo tài khoản người dùng mới {user.email}",
        metadata={
            "auto_verify_email": bool(payload.auto_verify_email),
            "phone": user.phone,
        },
    )
    db.commit()
    db.refresh(user)
    return _serialize_admin_user_item(user, owned_device_count=0)


def update_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserUpdateRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Chỉnh sửa họ tên, email, số điện thoại người dùng (hỗ trợ xóa SĐT về NULL khi truyền chuỗi rỗng)."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=False)

    fields = payload.model_fields_set
    changes: Dict[str, Dict[str, Optional[str]]] = {}

    if "full_name" in fields:
        if payload.full_name is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Họ và tên không được để trống.",
            )
        if payload.full_name != target.full_name:
            changes["full_name"] = {"from": target.full_name, "to": payload.full_name}
            target.full_name = payload.full_name

    if "email" in fields:
        if payload.email is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Email không được để trống.",
            )
        dup_email = (
            db.query(User.id)
            .filter(func.lower(User.email) == payload.email, User.id != target.id)
            .first()
        )
        if dup_email is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Email này đã được sử dụng bởi tài khoản khác.",
            )
        if payload.email != target.email:
            changes["email"] = {"from": target.email, "to": payload.email}
            target.email = payload.email

    if "phone" in fields:
        new_phone = payload.phone
        if new_phone is not None:
            dup_phone = (
                db.query(User.id)
                .filter(User.phone == new_phone, User.id != target.id)
                .first()
            )
            if dup_phone is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Số điện thoại này đã được sử dụng bởi tài khoản khác.",
                )
        if new_phone != target.phone:
            changes["phone"] = {"from": target.phone, "to": new_phone}
            target.phone = new_phone
            if new_phone is None:
                target.phone_verified = False

    db.add(target)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email hoặc số điện thoại này đã được sử dụng bởi tài khoản khác.",
        )

    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_UPDATED_USER",
        summary=f"Cập nhật thông tin tài khoản {target.email}",
        metadata={"changes": changes},
    )
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


def verify_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserVerifyRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Xác thực hoặc gỡ xác thực thủ công Email / SĐT của người dùng."""
    if payload.email_verified is None and payload.phone_verified is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Vui lòng chọn ít nhất một trường email_verified hoặc phone_verified để cập nhật.",
        )

    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=False)

    if payload.phone_verified is True and not target.phone:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Không thể xác thực số điện thoại vì tài khoản chưa có số điện thoại.",
        )

    if payload.email_verified is not None:
        target.email_verified = bool(payload.email_verified)
    if payload.phone_verified is not None:
        target.phone_verified = bool(payload.phone_verified)

    db.add(target)
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_VERIFIED_USER",
        summary=f"Cập nhật trạng thái xác thực tài khoản {target.email}",
        reason=payload.reason,
        metadata={
            "email_verified": bool(target.email_verified),
            "phone_verified": bool(target.phone_verified),
        },
    )
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


def send_admin_reset_password(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserSendResetRequest,
    current_admin: User,
) -> OtpChallengeResponse:
    """Kích hoạt gửi mã OTP đặt lại mật khẩu 5 phút cho người dùng qua Email hoặc SMS."""
    target = db.query(User).filter(User.id == user_id).first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=False)
    _ensure_channel_enabled(payload.channel)

    destination = _resolve_channel_destination(target, payload.channel)
    if not destination:
        detail = (
            "Tài khoản chưa có số điện thoại để gửi mã đặt lại mật khẩu qua SMS."
            if payload.channel == "sms"
            else "Tài khoản chưa có địa chỉ email hợp lệ."
        )
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=detail,
        )

    # Giữ nguyên cơ chế chống spam 60s (429 + Retry-After) & chỉ ghi audit sau khi gửi thành công
    create_and_send_otp(db, target, "RESET_PASSWORD", payload.channel, destination)

    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_SENT_PASSWORD_RESET",
        summary=f"Gửi mã OTP đặt lại mật khẩu cho {target.email} qua {payload.channel.upper()}",
        reason=payload.reason,
        metadata={"channel": payload.channel},
    )
    db.commit()

    return _build_otp_challenge_response(
        channel=payload.channel,
        destination=destination,
        message=(
            f"Đã gửi mã OTP đặt lại mật khẩu (hiệu lực 5 phút) qua "
            f"{payload.channel.upper()} cho {target.email}."
        ),
    )


def suspend_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserSuspendRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Tạm khóa tài khoản có lý do bắt buộc, tùy chọn thời hạn, và thu hồi toàn bộ JWT hiện tại."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=True)

    now = datetime.now(timezone.utc)
    suspended_until: Optional[datetime] = None
    if payload.suspended_until is not None:
        candidate = payload.suspended_until
        if candidate.tzinfo is None:
            candidate = candidate.replace(tzinfo=timezone.utc)
        if candidate <= now:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Thời điểm hết hạn tạm khóa phải lớn hơn thời điểm hiện tại.",
            )
        suspended_until = candidate
    elif payload.duration_hours is not None:
        suspended_until = now + timedelta(hours=int(payload.duration_hours))

    cleaned_reason = payload.reason.strip()
    target.account_status = "SUSPENDED"
    target.is_active = False
    target.suspended_until = suspended_until
    target.lock_reason = cleaned_reason
    target.locked_at = now
    target.locked_by_user_id = current_admin.id
    target.token_version = int(target.token_version or 1) + 1

    db.add(target)
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_SUSPENDED_USER",
        summary=f"Tạm khóa tài khoản {target.email}",
        reason=cleaned_reason,
        metadata={
            "duration_hours": payload.duration_hours,
            "suspended_until": suspended_until.isoformat() if suspended_until else None,
        },
    )
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


def ban_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserBanRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Khóa vĩnh viễn tài khoản kèm lý do bắt buộc và thu hồi toàn bộ JWT hiện tại."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=True)

    now = datetime.now(timezone.utc)
    cleaned_reason = payload.reason.strip()
    target.account_status = "BANNED"
    target.is_active = False
    target.suspended_until = None
    target.lock_reason = cleaned_reason
    target.locked_at = now
    target.locked_by_user_id = current_admin.id
    target.token_version = int(target.token_version or 1) + 1

    db.add(target)
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_BANNED_USER",
        summary=f"Khóa vĩnh viễn tài khoản {target.email}",
        reason=cleaned_reason,
    )
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


def unlock_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserUnlockRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Mở khóa tài khoản về trạng thái ACTIVE và xóa toàn bộ metadata khóa."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=False)

    prev_status = target.account_status
    target.account_status = "ACTIVE"
    target.is_active = True
    target.suspended_until = None
    target.lock_reason = None
    target.locked_at = None
    target.locked_by_user_id = None

    db.add(target)
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_UNLOCKED_USER",
        summary=f"Mở khóa tài khoản {target.email}",
        reason=payload.reason,
        metadata={"previous_status": prev_status},
    )
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


def force_logout_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminForceLogoutRequest,
    current_admin: User,
) -> AdminForceLogoutResponse:
    """Đăng xuất cưỡng chế mọi phiên của người dùng bằng cách tăng token_version mà không khóa tài khoản."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    _assert_can_manage_target_user(db, current_admin, target, locking=False)

    target.token_version = int(target.token_version or 1) + 1
    db.add(target)
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_FORCE_LOGOUT_USER",
        summary=f"Đăng xuất cưỡng chế toàn bộ phiên của {target.email}",
        reason=payload.reason,
        metadata={"token_version": int(target.token_version)},
    )
    db.commit()
    db.refresh(target)

    return AdminForceLogoutResponse(
        user_id=target.id,
        email=target.email,
        token_version=int(target.token_version),
        message=f"Đã thu hồi toàn bộ phiên đăng nhập của tài khoản {target.email}.",
    )


def delete_admin_user(
    db: Session,
    *,
    user_id: int,
    payload: AdminUserDeleteRequest,
    current_admin: User,
) -> AccountDeleteResponse:
    """Xóa vĩnh viễn và ẩn danh tài khoản người dùng (chỉ dành cho SUPER_ADMIN)."""
    if user_id == current_admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Không thể tự xóa tài khoản Siêu quản trị viên qua mục quản trị.",
        )

    target = db.query(User).filter(User.id == user_id).first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    result = anonymize_and_delete_user_account(
        db,
        target_user=target,
        actor_user=current_admin,
        is_self=False,
        keep_anonymized_soil_data=bool(payload.keep_anonymized_soil_data),
        reason=payload.reason,
    )
    return AccountDeleteResponse(**result)


def update_admin_user_status(
    db: Session,
    user_id: int,
    payload: AdminUserStatusUpdate,
    current_admin: User,
) -> AdminUserItemResponse:
    """Endpoint tương thích ngược PATCH /users/{user_id}/status, đồng bộ account_status và audit log."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    locking = not bool(payload.is_active)
    _assert_can_manage_target_user(db, current_admin, target, locking=locking)

    now = datetime.now(timezone.utc)
    if locking:
        target.is_active = False
        target.account_status = "SUSPENDED"
        target.locked_at = now
        target.locked_by_user_id = current_admin.id
        target.token_version = int(target.token_version or 1) + 1
        record_audit_log(
            db,
            actor_user_id=current_admin.id,
            target_type="USER",
            target_id=str(target.id),
            target_user_id=target.id,
            action="ADMIN_SUSPENDED_USER",
            summary=f"Khóa tài khoản {target.email}",
            metadata={"via": "legacy_status_patch"},
        )
    else:
        prev_status = target.account_status
        target.is_active = True
        target.account_status = "ACTIVE"
        target.suspended_until = None
        target.lock_reason = None
        target.locked_at = None
        target.locked_by_user_id = None
        record_audit_log(
            db,
            actor_user_id=current_admin.id,
            target_type="USER",
            target_id=str(target.id),
            target_user_id=target.id,
            action="ADMIN_UNLOCKED_USER",
            summary=f"Mở khóa tài khoản {target.email}",
            metadata={"via": "legacy_status_patch", "previous_status": prev_status},
        )

    db.add(target)
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


# ---------------------------------------------------------------------------
# Admins & Roles Management (SUPER_ADMIN only) + Canonical Role Matrix
# ---------------------------------------------------------------------------
def list_admin_staff(db: Session) -> List[AdminUserItemResponse]:
    """Liệt kê toàn bộ tài khoản nhân sự quản trị theo thứ tự SUPER_ADMIN -> ADMIN -> TECHNICIAN."""
    role_order = case(
        (User.role == "SUPER_ADMIN", 0),
        (User.role == "ADMIN", 1),
        (User.role == "TECHNICIAN", 2),
        else_=3,
    )
    users = (
        db.query(User)
        .filter(
            User.account_status != "DELETED",
            User.role.in_(("SUPER_ADMIN", "ADMIN", "TECHNICIAN")),
        )
        .order_by(role_order.asc(), User.id.asc())
        .all()
    )
    if not users:
        return []

    user_ids = [u.id for u in users]
    counts_rows = (
        db.query(Device.owner_user_id, func.count(Device.id))
        .filter(Device.owner_user_id.in_(user_ids))
        .group_by(Device.owner_user_id)
        .all()
    )
    device_counts: Dict[int, int] = {
        int(uid): int(cnt) for uid, cnt in counts_rows if uid is not None
    }
    return [
        _serialize_admin_user_item(u, owned_device_count=device_counts.get(u.id, 0))
        for u in users
    ]


def create_admin_staff(
    db: Session,
    *,
    payload: AdminStaffCreateRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Tạo tài khoản nhân sự quản trị mới (SUPER_ADMIN / ADMIN / TECHNICIAN) đã xác thực sẵn."""
    normalized_email = payload.email.strip().lower()
    existing_email = (
        db.query(User.id).filter(func.lower(User.email) == normalized_email).first()
    )
    if existing_email is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email này đã được đăng ký sử dụng.",
        )

    normalized_phone = payload.phone
    if normalized_phone is not None:
        existing_phone = (
            db.query(User.id).filter(User.phone == normalized_phone).first()
        )
        if existing_phone is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Số điện thoại này đã được đăng ký sử dụng.",
            )

    user = User(
        email=normalized_email,
        password_hash=hash_password(payload.password),
        full_name=payload.full_name.strip(),
        phone=normalized_phone,
        role=payload.role,
        is_active=True,
        account_status="ACTIVE",
        email_verified=True,
        phone_verified=False,
        preferred_otp_channel="email",
        token_version=1,
    )
    db.add(user)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Email hoặc số điện thoại này đã được đăng ký sử dụng.",
        )

    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(user.id),
        target_user_id=user.id,
        action="ADMIN_CREATED_STAFF",
        summary=f"Tạo tài khoản nhân sự {user.email} ({user.role})",
        metadata={"role": user.role, "phone": user.phone},
    )
    db.commit()
    db.refresh(user)
    return _serialize_admin_user_item(user, owned_device_count=0)


def update_user_role(
    db: Session,
    *,
    user_id: int,
    payload: AdminRoleUpdateRequest,
    current_admin: User,
) -> AdminUserItemResponse:
    """Thăng hoặc hạ quyền tài khoản giữa 4 vai trò; chặn tự đổi vai trò và bảo vệ SUPER_ADMIN cuối cùng."""
    target = db.query(User).filter(User.id == user_id).with_for_update().first()
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    if (target.account_status or "").strip().upper() == "DELETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tài khoản này đã bị xóa vĩnh viễn và không thể thao tác.",
        )

    if target.id == current_admin.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=SELF_ROLE_CHANGE_DETAIL,
        )

    old_role = target.role
    new_role = payload.role

    if old_role == "SUPER_ADMIN" and new_role != "SUPER_ADMIN":
        active_supers = (
            db.query(User.id)
            .filter(
                User.role == "SUPER_ADMIN",
                User.is_active.is_(True),
                User.account_status == "ACTIVE",
            )
            .with_for_update()
            .all()
        )
        remaining = sum(1 for (uid,) in active_supers if uid != target.id)
        if remaining < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=LAST_SUPER_ADMIN_DEMOTE_DETAIL,
            )

    target.role = new_role
    if _ROLE_RANK.get(new_role, 0) < _ROLE_RANK.get(old_role, 0):
        target.token_version = int(target.token_version or 1) + 1

    cleaned_reason = payload.reason.strip()
    db.add(target)
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="USER",
        target_id=str(target.id),
        target_user_id=target.id,
        action="ADMIN_CHANGED_ROLE",
        summary=f"Thay đổi vai trò của {target.email}: {old_role} -> {new_role}",
        reason=cleaned_reason,
        metadata={"old_role": old_role, "new_role": new_role},
    )
    db.commit()
    db.refresh(target)
    return _serialize_admin_user_item(target, owned_device_count=_owned_device_count(db, target.id))


def get_roles_matrix() -> List[AdminRoleMatrixItem]:
    """Trả về ma trận phân quyền chuẩn hóa 4 vai trò để hiển thị trong Tab Quản trị & Phân quyền."""
    return [
        AdminRoleMatrixItem(
            role="SUPER_ADMIN",
            label="Siêu quản trị viên",
            description=(
                "Toàn quyền vận hành hệ thống: tổng quan, thiết bị, hiệu chuẩn, "
                "xuất dữ liệu AI, quản lý người dùng và phân quyền đội ngũ quản trị."
            ),
            permissions={
                "overview": True,
                "devices": True,
                "calibration": True,
                "ai_export": True,
                "users": True,
                "admins_roles": True,
            },
        ),
        AdminRoleMatrixItem(
            role="ADMIN",
            label="Quản trị viên",
            description=(
                "Quản lý tổng quan, đội thiết bị, hiệu chuẩn, xuất dữ liệu AI và "
                "tài khoản người dùng thường (không thao tác lên quản trị viên khác)."
            ),
            permissions={
                "overview": True,
                "devices": True,
                "calibration": True,
                "ai_export": True,
                "users": True,
                "admins_roles": False,
            },
        ),
        AdminRoleMatrixItem(
            role="TECHNICIAN",
            label="Kỹ thuật viên",
            description=(
                "Vận hành kỹ thuật: xem tổng quan, cấp phát & theo dõi thiết bị, "
                "hiệu chuẩn cảm biến, chế độ thử nghiệm và xuất dữ liệu AI."
            ),
            permissions={
                "overview": True,
                "devices": True,
                "calibration": True,
                "ai_export": True,
                "users": False,
                "admins_roles": False,
            },
        ),
        AdminRoleMatrixItem(
            role="USER",
            label="Người dùng",
            description=(
                "Nông dân / chủ vườn: sử dụng ứng dụng đo đất, quản lý nông trại "
                "và thiết bị cá nhân, không truy cập cổng quản trị."
            ),
            permissions={
                "overview": False,
                "devices": False,
                "calibration": False,
                "ai_export": False,
                "users": False,
                "admins_roles": False,
            },
        ),
    ]
