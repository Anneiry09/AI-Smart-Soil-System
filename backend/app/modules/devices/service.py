from datetime import datetime, timezone
import hmac
from typing import Optional, Tuple
from urllib.parse import parse_qs, urlparse

from fastapi import HTTPException, status
from sqlalchemy import asc, update
from sqlalchemy.orm import Session

from app.core.security import normalize_claim_code
from app.modules.auth.models import DeviceOwnershipLog, User
from app.modules.devices.schemas import MyDevicesSummaryResponse, OwnedDeviceResponse
from app.modules.farms.models import Device, DeviceWifiCommand, Farm
from app.modules.telemetry.control_service import ONLINE_THRESHOLD_SECONDS
from app.modules.telemetry.models import SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession

CLAIM_CONFLICT_DETAIL = (
    "Thiết bị đang được liên kết với tài khoản khác. Chủ sở hữu hiện tại cần hủy kết nối trước."
)


def is_device_online(last_seen_at: Optional[datetime], now: Optional[datetime] = None) -> bool:
    if last_seen_at is None:
        return False
    ref_now = now if now is not None else datetime.now(timezone.utc)
    last_seen = (
        last_seen_at
        if last_seen_at.tzinfo is not None
        else last_seen_at.replace(tzinfo=timezone.utc)
    )
    return abs((ref_now - last_seen).total_seconds()) < ONLINE_THRESHOLD_SECONDS


def serialize_owned_device(device: Device, now: Optional[datetime] = None) -> OwnedDeviceResponse:
    return OwnedDeviceResponse(
        id=device.id,
        device_id=device.device_id,
        name=device.name,
        zone_id=device.zone_id,
        firmware_version=device.firmware_version,
        deployment_mode=device.deployment_mode or "PORTABLE",
        latitude=device.latitude,
        longitude=device.longitude,
        is_measuring=bool(device.is_measuring),
        is_active=bool(device.is_active),
        is_online=is_device_online(device.last_seen_at, now=now),
        last_seen_at=device.last_seen_at,
        claimed_at=device.claimed_at,
        calibration_config=dict(device.calibration_config or {}),
    )


def extract_claim_credentials(
    raw_claim_code: str,
    explicit_device_id: Optional[str] = None,
) -> Tuple[Optional[str], str]:
    """
    Trích xuất (device_id, normalized_claim_code) từ mã nhập tay ('NT-XXXXXX' / 'XXXXXX')
    hoặc chuỗi QR URI đầy đủ ('smartsoil://claim?device_id=...&claim_code=...').
    """
    raw = (raw_claim_code or "").strip()
    cleaned_explicit_id = (explicit_device_id or "").strip() or None

    if raw.lower().startswith("smartsoil://"):
        parsed = urlparse(raw)
        action_target = (parsed.netloc or parsed.path.strip("/")).strip().lower()
        if action_target and action_target != "claim":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mã ghép nối không hợp lệ.",
            )
        qs = parse_qs(parsed.query)
        qr_code = (qs.get("claim_code", [""])[0] or "").strip()
        qr_device_id = (qs.get("device_id", [""])[0] or "").strip() or None

        if cleaned_explicit_id and qr_device_id and cleaned_explicit_id != qr_device_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Mã thiết bị (device_id) không khớp với mã QR.",
            )
        resolved_device_id = qr_device_id or cleaned_explicit_id
        normalized_code = normalize_claim_code(qr_code)
    else:
        resolved_device_id = cleaned_explicit_id
        normalized_code = normalize_claim_code(raw)

    if not normalized_code:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Mã ghép nối không hợp lệ.",
        )

    return resolved_device_id, normalized_code


def claim_device_for_user(
    db: Session,
    user: User,
    claim_code: str,
    device_id: Optional[str] = None,
) -> Device:
    """Ghép nối thiết bị đơn chủ nguyên tử (atomic conditional UPDATE) chống Race Condition."""
    resolved_device_id, normalized_code = extract_claim_credentials(claim_code, device_id)

    if resolved_device_id:
        device = db.query(Device).filter(Device.device_id == resolved_device_id).first()
    else:
        device = db.query(Device).filter(Device.claim_code == normalized_code).first()

    code_bytes = normalized_code.encode("utf-8")
    if device is None:
        hmac.compare_digest(b"NT-000000", code_bytes)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Mã ghép nối (claim_code) không hợp lệ.",
        )

    if not hmac.compare_digest((device.claim_code or "").encode("utf-8"), code_bytes):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Mã ghép nối (claim_code) không hợp lệ.",
        )

    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Thiết bị đang bị vô hiệu hóa.",
        )

    now = datetime.now(timezone.utc)
    target_device_id = device.device_id

    stmt = (
        update(Device)
        .where(
            Device.device_id == target_device_id,
            Device.claim_code == normalized_code,
            Device.owner_user_id.is_(None),
            Device.is_active.is_(True),
        )
        .values(
            owner_user_id=user.id,
            claimed_at=now,
            zone_id=None,
            is_measuring=False,
            target_sample_count=None,
            collected_in_batch=0,
            current_location=None,
            is_field_soil=True,
            current_environment_type="field_production",
            current_environment_label="Đất trồng thực tế",
        )
        .execution_options(synchronize_session=False)
    )
    result = db.execute(stmt)

    if result.rowcount == 1:
        db.add(
            DeviceOwnershipLog(
                device_id=target_device_id,
                user_id=user.id,
                action="CLAIMED",
                performed_by_user_id=user.id,
                note="User claimed device",
            )
        )
        db.commit()
        db.refresh(device)
        return device

    db.rollback()
    fresh = db.query(Device).filter(Device.device_id == target_device_id).first()
    if fresh is None or not fresh.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Thiết bị đang bị vô hiệu hóa.",
        )
    if not hmac.compare_digest((fresh.claim_code or "").encode("utf-8"), code_bytes):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Mã ghép nối (claim_code) không hợp lệ.",
        )
    if fresh.owner_user_id == user.id:
        return fresh

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=CLAIM_CONFLICT_DETAIL,
    )


def unbind_device(
    db: Session,
    device_id: str,
    actor: User,
    force_by_admin: bool = False,
    note: Optional[str] = None,
) -> Device:
    """
    Hủy kết nối thiết bị an toàn: khóa theo thứ tự cố định (Device -> SoilBatch),
    dừng đo, tăng control_epoch, đóng phiên, xóa mật khẩu lệnh Wi-Fi chờ và ghi log sở hữu.
    """
    now = datetime.now(timezone.utc)
    device = db.query(Device).filter(Device.device_id == device_id).with_for_update().first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy thiết bị.",
        )

    if not force_by_admin and device.owner_user_id != actor.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền hủy kết nối thiết bị này.",
        )

    prev_owner_id = device.owner_user_id

    device.is_measuring = False
    device.target_sample_count = None
    device.collected_in_batch = 0
    device.current_location = None
    device.control_epoch = int(device.control_epoch or 1) + 1
    device.is_field_soil = True
    device.current_environment_type = "field_production"
    device.current_environment_label = "Đất trồng thực tế"

    collecting_batches = (
        db.query(SoilBatch)
        .filter(
            SoilBatch.device_id == device.device_id,
            SoilBatch.sample_status == "COLLECTING",
        )
        .order_by(asc(SoilBatch.id))
        .with_for_update()
        .all()
    )
    for batch in collecting_batches:
        batch.sample_status = "ABORTED"
        batch.updated_at = now

    active_sessions = (
        db.query(MeasurementSession)
        .filter(
            MeasurementSession.device_id == device.device_id,
            MeasurementSession.is_active.is_(True),
        )
        .order_by(asc(MeasurementSession.id))
        .with_for_update()
        .all()
    )
    for sess in active_sessions:
        sess.is_active = False
        sess.ended_at = now

    pending_wifi_commands = (
        db.query(DeviceWifiCommand)
        .filter(
            DeviceWifiCommand.device_id == device.device_id,
            DeviceWifiCommand.status.in_(("pending", "in_progress")),
        )
        .order_by(asc(DeviceWifiCommand.id))
        .with_for_update()
        .all()
    )
    for wifi_cmd in pending_wifi_commands:
        wifi_cmd.status = "expired"
        wifi_cmd.password = None
        wifi_cmd.error_code = "device_unbound"
        wifi_cmd.error_message = "Hủy lệnh do thiết bị đã ngắt kết nối tài khoản"

    device.owner_user_id = None
    device.zone_id = None
    device.claimed_at = None

    db.add(
        DeviceOwnershipLog(
            device_id=device.device_id,
            user_id=prev_owner_id,
            action="FORCE_UNBOUND" if force_by_admin else "UNBOUND",
            performed_by_user_id=actor.id,
            note=note,
        )
    )

    db.commit()
    db.refresh(device)
    return device


def list_user_devices_summary(db: Session, user: User) -> MyDevicesSummaryResponse:
    """Lấy danh sách thiết bị đang sở hữu kèm cờ lịch sử phục vụ 3 trạng thái UX."""
    now = datetime.now(timezone.utc)
    owned_devices = (
        db.query(Device)
        .filter(Device.owner_user_id == user.id)
        .order_by(Device.claimed_at.desc(), Device.id.asc())
        .all()
    )

    historical_farm_count = int(db.query(Farm).filter(Farm.owner_user_id == user.id).count())
    rec_q = db.query(TelemetryRecord).filter(TelemetryRecord.owner_user_id == user.id)
    if user.role != "ADMIN":
        rec_q = rec_q.filter(TelemetryRecord.is_field_soil.is_(True))
    historical_record_count = int(rec_q.count())

    return MyDevicesSummaryResponse(
        devices=[serialize_owned_device(d, now=now) for d in owned_devices],
        has_historical_data=(historical_farm_count > 0) or (historical_record_count > 0),
        historical_farm_count=historical_farm_count,
        historical_record_count=historical_record_count,
    )
