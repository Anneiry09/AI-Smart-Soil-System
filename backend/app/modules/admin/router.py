from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Body, Depends, Query, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.admin.schemas import (
    AdminCalibrationUpdate,
    AdminDeviceCreateRequest,
    AdminDeviceItemResponse,
    AdminDeviceProvisionResponse,
    AdminDeviceResetKeyRequest,
    AdminForceLogoutRequest,
    AdminForceLogoutResponse,
    AdminForceUnbindRequest,
    AdminOverviewResponse,
    AdminOwnershipLogItemResponse,
    AdminTestModeRequest,
    AdminTestModeResponse,
    AdminUserBanRequest,
    AdminUserCreateRequest,
    AdminUserDetailResponse,
    AdminUserItemResponse,
    AdminUserSendResetRequest,
    AdminUserStatusUpdate,
    AdminUserSuspendRequest,
    AdminUserUnlockRequest,
    AdminUserUpdateRequest,
    AdminUserVerifyRequest,
)
from app.modules.admin.service import (
    configure_device_test_mode,
    export_admin_telemetry_csv,
    export_admin_telemetry_xlsx,
    force_unbind_device_by_admin,
    get_admin_overview,
    list_admin_devices,
    list_device_ownership_logs,
    provision_device,
    reset_device_hardware_key,
    update_device_calibration,
)
from app.modules.admin.user_service import (
    ban_admin_user,
    create_admin_user,
    force_logout_admin_user,
    get_admin_user_detail,
    list_admin_users_filtered,
    send_admin_reset_password,
    suspend_admin_user,
    unlock_admin_user,
    update_admin_user,
    update_admin_user_status,
    verify_admin_user,
)
from app.modules.auth.dependencies import require_admin
from app.modules.auth.models import User
from app.modules.auth.schemas import OtpChallengeResponse

router = APIRouter(prefix="/admin", tags=["Admin Management"])


# ---------------------------------------------------------------------------
# Pillar 1: Device Provisioning, QR & 1-Time Hardware Key
# ---------------------------------------------------------------------------
@router.post(
    "/devices",
    response_model=AdminDeviceProvisionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Cấp phát thiết bị ESP32 mới kèm mã QR dán hộp và X-Device-Key 1 lần",
)
def admin_provision_device(
    payload: AdminDeviceCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return provision_device(db=db, payload=payload)


@router.post(
    "/devices/{device_id}/reset-key",
    response_model=AdminDeviceProvisionResponse,
    summary="Cấp lại X-Device-Key mới (hiển thị 1 lần) và tùy chọn đổi mã QR claim_code",
)
def admin_reset_device_key(
    device_id: str,
    payload: Optional[AdminDeviceResetKeyRequest] = Body(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = payload or AdminDeviceResetKeyRequest()
    return reset_device_hardware_key(db=db, device_id=device_id, payload=req)


# ---------------------------------------------------------------------------
# Pillar 2: Calibration (5 coefficients incl. ph_scale), Test-Mode & AI Export
# ---------------------------------------------------------------------------
@router.patch(
    "/devices/{device_id}/calibration",
    response_model=AdminDeviceItemResponse,
    summary="Cập nhật 5 hệ số hiệu chuẩn cảm biến (ph_offset, ph_scale, ec_scale, temp_offset, moisture_offset)",
)
def admin_update_calibration(
    device_id: str,
    payload: AdminCalibrationUpdate,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return update_device_calibration(db=db, device_id=device_id, payload=payload)


@router.post(
    "/devices/{device_id}/test-mode",
    response_model=AdminTestModeResponse,
    summary="Bật/tắt chế độ hiệu chuẩn thử nghiệm cho Admin (chặn 409 nếu máy đang thuộc người dùng khác)",
)
def admin_toggle_device_test_mode(
    device_id: str,
    payload: AdminTestModeRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return configure_device_test_mode(
        db=db,
        device_id=device_id,
        payload=payload,
        current_admin=current_admin,
    )


@router.get(
    "/export-csv",
    summary="Xuất dữ liệu toàn hệ thống ra CSV phục vụ huấn luyện AI hoặc kiểm tra hiệu chuẩn",
)
def admin_export_csv(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    owner_user_id: Optional[int] = Query(None, description="Lọc theo ID người đo"),
    session_id: Optional[int] = Query(None, description="Lọc theo ID phiên đo thử nghiệm"),
    field_only: bool = Query(False, description="Chỉ xuất dữ liệu đất thực địa hợp lệ (is_field_soil=True, VALID)"),
    test_only: bool = Query(False, description="Chỉ xuất dữ liệu thử nghiệm/hiệu chuẩn (is_field_soil=False)"),
    start_at: Optional[datetime] = Query(None, description="Từ thời điểm UTC (ISO-8601)"),
    end_at: Optional[datetime] = Query(None, description="Đến thời điểm UTC (ISO-8601)"),
    limit: int = Query(10000, ge=1, le=50000, description="Số bản ghi tối đa"),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return export_admin_telemetry_csv(
        db=db,
        device_id=device_id,
        owner_user_id=owner_user_id,
        session_id=session_id,
        field_only=field_only,
        test_only=test_only,
        start_at=start_at,
        end_at=end_at,
        limit=limit,
    )


@router.get(
    "/export-xlsx",
    summary="Xuất dữ liệu toàn hệ thống ra Excel (.xlsx) 2 Sheet (Trung vị & Đo thô)",
)
def admin_export_xlsx(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    owner_user_id: Optional[int] = Query(None, description="Lọc theo ID người đo"),
    session_id: Optional[int] = Query(None, description="Lọc theo ID phiên đo thử nghiệm"),
    field_only: bool = Query(False, description="Chỉ xuất dữ liệu đất thực địa hợp lệ"),
    test_only: bool = Query(False, description="Chỉ xuất dữ liệu thử nghiệm/hiệu chuẩn (is_field_soil=False)"),
    start_at: Optional[datetime] = Query(None, description="Từ thời điểm UTC (ISO-8601)"),
    end_at: Optional[datetime] = Query(None, description="Đến thời điểm UTC (ISO-8601)"),
    limit: int = Query(10000, ge=1, le=50000, description="Số bản ghi trung vị tối đa"),
    raw_limit: int = Query(50000, ge=1, le=200000, description="Số bản ghi thô tối đa"),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return export_admin_telemetry_xlsx(
        db=db,
        device_id=device_id,
        owner_user_id=owner_user_id,
        session_id=session_id,
        field_only=field_only,
        test_only=test_only,
        start_at=start_at,
        end_at=end_at,
        limit=limit,
        raw_limit=raw_limit,
    )


# ---------------------------------------------------------------------------
# Pillar 3: Force Unbind & Ownership Audit Logs
# ---------------------------------------------------------------------------
@router.post(
    "/devices/{device_id}/force-unbind",
    response_model=AdminDeviceItemResponse,
    summary="Cưỡng chế gỡ quyền sở hữu thiết bị (dừng đo, xóa lệnh Wi-Fi chờ, ghi log FORCE_UNBOUND)",
)
def admin_force_unbind_device(
    device_id: str,
    payload: Optional[AdminForceUnbindRequest] = Body(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = payload or AdminForceUnbindRequest()
    return force_unbind_device_by_admin(
        db=db,
        device_id=device_id,
        payload=req,
        current_admin=current_admin,
    )


@router.get(
    "/devices/{device_id}/ownership-logs",
    response_model=List[AdminOwnershipLogItemResponse],
    summary="Xem nhật ký chuyển nhượng và sở hữu của một thiết bị",
)
def admin_get_device_ownership_logs(
    device_id: str,
    limit: int = Query(100, ge=1, le=500),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return list_device_ownership_logs(db=db, device_id=device_id, limit=limit)


# ---------------------------------------------------------------------------
# Pillar 4: System Overview, User Management & Fleet Status
# ---------------------------------------------------------------------------
@router.get(
    "/overview",
    response_model=AdminOverviewResponse,
    summary="Thống kê tổng quan số lượng tài khoản và trạng thái đội thiết bị",
)
def admin_read_overview(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return get_admin_overview(db=db)


@router.get(
    "/users",
    response_model=List[AdminUserItemResponse],
    summary="Danh sách tài khoản người dùng hỗ trợ tìm kiếm và lọc đa điều kiện",
)
def admin_read_users(
    q: Optional[str] = Query(None, description="Tìm kiếm theo họ tên, email hoặc số điện thoại"),
    account_status: Optional[str] = Query(
        None, description="Trạng thái tài khoản: ACTIVE, SUSPENDED, BANNED, UNVERIFIED"
    ),
    verified: Optional[bool] = Query(None, description="Lọc theo trạng thái đã xác thực Email/SĐT"),
    has_device: Optional[bool] = Query(None, description="Lọc tài khoản có sở hữu thiết bị"),
    registered_from: Optional[str] = Query(
        None, description="Từ ngày/thời điểm đăng ký (YYYY-MM-DD hoặc ISO-8601)"
    ),
    registered_to: Optional[str] = Query(
        None, description="Đến ngày/thời điểm đăng ký (YYYY-MM-DD hoặc ISO-8601)"
    ),
    role: Optional[str] = Query(None, description="Lọc theo vai trò: USER, TECHNICIAN, ADMIN, SUPER_ADMIN"),
    limit: int = Query(200, ge=1, le=200, description="Số bản ghi tối đa"),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return list_admin_users_filtered(
        db=db,
        q=q,
        account_status=account_status,
        verified=verified,
        has_device=has_device,
        registered_from=registered_from,
        registered_to=registered_to,
        role=role,
        limit=limit,
    )


@router.post(
    "/users",
    response_model=AdminUserItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo tài khoản người dùng (role='USER') mới bởi Quản trị viên",
)
def admin_create_user(
    payload: AdminUserCreateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return create_admin_user(db=db, payload=payload, current_admin=current_admin)


@router.get(
    "/users/{user_id}",
    response_model=AdminUserDetailResponse,
    summary="Xem chi tiết tài khoản kèm thiết bị đang sở hữu, số vườn, số mẫu đo và lịch sử hoạt động",
)
def admin_read_user_detail(
    user_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return get_admin_user_detail(db=db, user_id=user_id)


@router.patch(
    "/users/{user_id}",
    response_model=AdminUserItemResponse,
    summary="Chỉnh sửa thông tin cơ bản (họ tên, email, số điện thoại) của tài khoản",
)
def admin_patch_user(
    user_id: int,
    payload: AdminUserUpdateRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return update_admin_user(
        db=db,
        user_id=user_id,
        payload=payload,
        current_admin=current_admin,
    )


@router.post(
    "/users/{user_id}/verify",
    response_model=AdminUserItemResponse,
    summary="Xác thực hoặc gỡ xác thực thủ công Email / SĐT của tài khoản",
)
def admin_verify_user(
    user_id: int,
    payload: AdminUserVerifyRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return verify_admin_user(
        db=db,
        user_id=user_id,
        payload=payload,
        current_admin=current_admin,
    )


@router.post(
    "/users/{user_id}/send-reset-password",
    response_model=OtpChallengeResponse,
    summary="Gửi mã OTP đặt lại mật khẩu 5 phút cho người dùng qua Email hoặc SMS",
)
def admin_send_user_reset_password(
    user_id: int,
    payload: Optional[AdminUserSendResetRequest] = Body(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = payload or AdminUserSendResetRequest()
    return send_admin_reset_password(
        db=db,
        user_id=user_id,
        payload=req,
        current_admin=current_admin,
    )


@router.post(
    "/users/{user_id}/suspend",
    response_model=AdminUserItemResponse,
    summary="Tạm khóa tài khoản có lý do bắt buộc, tùy chọn thời hạn, và thu hồi JWT tức thì",
)
def admin_suspend_user(
    user_id: int,
    payload: AdminUserSuspendRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return suspend_admin_user(
        db=db,
        user_id=user_id,
        payload=payload,
        current_admin=current_admin,
    )


@router.post(
    "/users/{user_id}/ban",
    response_model=AdminUserItemResponse,
    summary="Khóa vĩnh viễn tài khoản kèm lý do bắt buộc và thu hồi JWT tức thì",
)
def admin_ban_user(
    user_id: int,
    payload: AdminUserBanRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return ban_admin_user(
        db=db,
        user_id=user_id,
        payload=payload,
        current_admin=current_admin,
    )


@router.post(
    "/users/{user_id}/unlock",
    response_model=AdminUserItemResponse,
    summary="Mở khóa tài khoản về trạng thái ACTIVE và xóa lý do khóa",
)
def admin_unlock_user(
    user_id: int,
    payload: Optional[AdminUserUnlockRequest] = Body(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = payload or AdminUserUnlockRequest()
    return unlock_admin_user(
        db=db,
        user_id=user_id,
        payload=req,
        current_admin=current_admin,
    )


@router.post(
    "/users/{user_id}/force-logout",
    response_model=AdminForceLogoutResponse,
    summary="Đăng xuất cưỡng chế toàn bộ phiên của tài khoản mà không khóa tài khoản",
)
def admin_force_logout_user(
    user_id: int,
    payload: Optional[AdminForceLogoutRequest] = Body(default=None),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    req = payload or AdminForceLogoutRequest()
    return force_logout_admin_user(
        db=db,
        user_id=user_id,
        payload=req,
        current_admin=current_admin,
    )


@router.patch(
    "/users/{user_id}/status",
    response_model=AdminUserItemResponse,
    summary="Khóa hoặc mở khóa tài khoản (khi khóa tự tăng token_version để thu hồi JWT tức thì)",
)
def admin_patch_user_status(
    user_id: int,
    payload: AdminUserStatusUpdate,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return update_admin_user_status(
        db=db,
        user_id=user_id,
        payload=payload,
        current_admin=current_admin,
    )


@router.get(
    "/devices",
    response_model=List[AdminDeviceItemResponse],
    summary="Danh sách toàn bộ thiết bị trong hệ thống kèm trạng thái Online/Offline và chủ sở hữu",
)
def admin_read_devices(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return list_admin_devices(db=db)
