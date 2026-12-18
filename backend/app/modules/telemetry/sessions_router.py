from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import require_admin
from app.modules.auth.models import DeviceOwnershipLog, User
from app.modules.farms.models import Device
from app.modules.telemetry.quality import resolve_is_field_soil
from app.modules.telemetry.schemas import SessionResponse, SessionStartRequest
from app.modules.telemetry.session_models import MeasurementSession

router = APIRouter(prefix="/sessions", tags=["Measurement Sessions"])


@router.post(
    "/start",
    response_model=SessionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bắt đầu phiên đo thử nghiệm / gán nhãn dữ liệu mới (chỉ dành cho ADMIN)",
)
def start_measurement_session(
    payload: SessionStartRequest,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)

    device = (
        db.query(Device)
        .filter(Device.device_id == payload.device_id)
        .with_for_update()
        .first()
    )
    if not device:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Thiết bị '{payload.device_id}' chưa được đăng ký trong hệ thống.",
        )
    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Thiết bị đang bị vô hiệu hóa.",
        )
    if device.owner_user_id is not None and device.owner_user_id != current_admin.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Thiết bị đang thuộc quyền sử dụng của người dùng khác. Không thể mở phiên thử nghiệm.",
        )
    if device.owner_user_id is None:
        device.owner_user_id = current_admin.id
        device.claimed_at = now
        db.add(
            DeviceOwnershipLog(
                device_id=device.device_id,
                user_id=current_admin.id,
                action="CLAIMED",
                performed_by_user_id=current_admin.id,
                note="Admin session calibration",
            )
        )
        db.flush()

    # Tự động đóng phiên đang mở trước đó của thiết bị (đảm bảo tối đa 1 phiên active)
    active_sessions = (
        db.query(MeasurementSession)
        .filter(MeasurementSession.device_id == payload.device_id, MeasurementSession.is_active.is_(True))
        .all()
    )
    for old in active_sessions:
        old.is_active = False
        old.ended_at = now
    db.flush()

    new_session = MeasurementSession(
        device_id=payload.device_id,
        owner_user_id=current_admin.id,
        session_name=payload.session_name,
        environment_type=payload.environment_type,
        is_field_soil=resolve_is_field_soil(payload.is_field_soil, payload.environment_type),
        expected_health_label=payload.expected_health_label,
        is_active=True,
        started_at=now,
        notes=payload.notes,
    )
    db.add(new_session)
    db.commit()
    db.refresh(new_session)
    return new_session


@router.post(
    "/{session_id}/stop",
    response_model=SessionResponse,
    summary="Kết thúc một phiên đo đang mở (chỉ dành cho ADMIN)",
)
def stop_measurement_session(
    session_id: int,
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    session_obj = db.query(MeasurementSession).filter(MeasurementSession.id == session_id).first()
    if not session_obj:
        raise HTTPException(status_code=404, detail="Không tìm thấy phiên đo")
    if session_obj.is_active:
        session_obj.is_active = False
        session_obj.ended_at = datetime.now(timezone.utc)
        db.commit()
        db.refresh(session_obj)
    return session_obj


@router.get(
    "/",
    response_model=List[SessionResponse],
    summary="Liệt kê danh sách các phiên đo (chỉ dành cho ADMIN)",
)
def list_measurement_sessions(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    current_admin: User = Depends(require_admin),
    db: Session = Depends(get_db),
):
    query = db.query(MeasurementSession)
    if device_id:
        query = query.filter(MeasurementSession.device_id == device_id)
    return query.order_by(desc(MeasurementSession.started_at)).limit(100).all()
