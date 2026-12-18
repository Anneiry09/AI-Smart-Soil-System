from fastapi import APIRouter, Depends, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.devices.schemas import (
    DeviceClaimRequest,
    DeviceUnbindResponse,
    MyDevicesSummaryResponse,
    OwnedDeviceResponse,
)
from app.modules.devices.service import (
    claim_device_for_user,
    list_user_devices_summary,
    serialize_owned_device,
    unbind_device,
)

router = APIRouter(prefix="/devices", tags=["Device Ownership & Pairing"])


@router.get("/my", status_code=status.HTTP_200_OK, response_model=MyDevicesSummaryResponse)
def get_my_devices_endpoint(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Lấy danh sách thiết bị đang thuộc quyền sở hữu của người dùng và trạng thái dữ liệu lịch sử."""
    return list_user_devices_summary(db, current_user)


@router.post("/claim", status_code=status.HTTP_200_OK, response_model=OwnedDeviceResponse)
def claim_device_endpoint(
    payload: DeviceClaimRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Ghép nối thiết bị đơn chủ qua mã claim_code hoặc chuỗi QR URI."""
    device = claim_device_for_user(
        db=db,
        user=current_user,
        claim_code=payload.claim_code,
        device_id=payload.device_id,
    )
    return serialize_owned_device(device)


@router.post(
    "/{device_id}/unbind",
    status_code=status.HTTP_200_OK,
    response_model=DeviceUnbindResponse,
)
def unbind_device_endpoint(
    device_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Hủy kết nối thiết bị hiện tại khỏi tài khoản (bảo toàn 100% lịch sử đo cũ của chủ sở hữu)."""
    device = unbind_device(db=db, device_id=device_id, actor=current_user, force_by_admin=False)
    return DeviceUnbindResponse(
        status="unbound",
        device_id=device.device_id,
        message="Đã hủy kết nối thiết bị thành công. Dữ liệu lịch sử của bạn vẫn được giữ nguyên.",
    )
