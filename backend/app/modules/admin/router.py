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
    AdminForceUnbindRequest,
    AdminOverviewResponse,
    AdminOwnershipLogItemResponse,
    AdminTestModeRequest,
    AdminTestModeResponse,
    AdminUserItemResponse,
    AdminUserStatusUpdate,
)
from app.modules.admin.service import (
    configure_device_test_mode,
    export_admin_telemetry_csv,
    export_admin_telemetry_xlsx,
    force_unbind_device_by_admin,
    get_admin_overview,
    list_admin_devices,
    list_admin_users,
    list_device_ownership_logs,
    provision_device,
    reset_device_hardware_key,
    update_admin_user_status,
    update_device_calibration,
)
from app.modules.auth.dependencies import require_admin
from app.modules.auth.models import User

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
    summary="Danh sách tài khoản người dùng và số thiết bị đang sở hữu",
)
def admin_read_users(
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    return list_admin_users(db=db)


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
