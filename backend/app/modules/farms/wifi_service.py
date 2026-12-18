from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional, Tuple

from fastapi import HTTPException, status
from sqlalchemy import asc, desc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.modules.farms.models import Device, DeviceWifiCommand
from app.modules.farms.schemas import (
    WifiCommandAckRequest,
    WifiCommandCreate,
    WifiCommandResponse,
    WifiSyncRequest,
)
from app.modules.telemetry.control_service import (
    get_registered_device,
    verify_hardware_device,
)

ACTIVE_WIFI_STATUSES = ("pending", "in_progress")
TERMINAL_WIFI_STATUSES = ("succeeded", "failed", "expired")
DUPLICATE_SWITCH_DETAIL = "Thiết bị đang có lệnh đổi Wi-Fi chờ xử lý — vui lòng chờ hoàn tất hoặc hết hạn."
SOLE_NETWORK_FORGET_DETAIL = (
    "Đây là mạng Wi-Fi duy nhất đang kết nối. Xóa sẽ đưa ESP32 về Captive Portal "
    "— gửi confirm_disconnect=true để xác nhận."
)


def _sanitize_wifi_status(payload: WifiSyncRequest, now: datetime) -> Dict[str, Any]:
    return {
        "connected_ssid": payload.connected_ssid,
        "rssi": payload.rssi,
        "ap_ssid": payload.ap_ssid,
        "saved_networks": [
            {
                "ssid": item.ssid,
                "rssi": item.rssi,
                "is_connected": bool(item.is_connected),
            }
            for item in payload.saved_networks
        ],
        "updated_at": now.isoformat(),
    }


def expire_stale_wifi_commands(
    db: Session,
    device_id: Optional[str] = None,
    now: Optional[datetime] = None,
) -> int:
    """Đánh dấu hết hạn và xóa sạch password của các lệnh Wi-Fi đã quá TTL."""
    current_time = now or datetime.now(timezone.utc)
    q = db.query(DeviceWifiCommand).filter(
        DeviceWifiCommand.status.in_(ACTIVE_WIFI_STATUSES),
        DeviceWifiCommand.expires_at <= current_time,
    )
    if device_id is not None:
        q = q.filter(DeviceWifiCommand.device_id == device_id)

    updated = q.update(
        {
            DeviceWifiCommand.status: "expired",
            DeviceWifiCommand.password: None,
            DeviceWifiCommand.error_code: "timeout",
            DeviceWifiCommand.error_message: "Lệnh hết hạn trước khi thiết bị phản hồi",
        },
        synchronize_session=False,
    )
    return int(updated)


def enqueue_wifi_command(
    db: Session,
    device_id: str,
    payload: WifiCommandCreate,
) -> DeviceWifiCommand:
    """Đưa lệnh Wi-Fi (add / switch / forget) vào hàng đợi cho ESP32."""
    now = datetime.now(timezone.utc)
    device = get_registered_device(db, device_id, lock_for_update=True)
    expire_stale_wifi_commands(db, device_id=device_id, now=now)
    db.flush()

    ssid = payload.ssid.strip()
    ssid_bytes = ssid.encode("utf-8")
    if not ssid or len(ssid_bytes) > 32:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="SSID không hợp lệ (cần từ 1 đến 32 byte UTF-8).",
        )

    if payload.action == "forget":
        clean_password: Optional[str] = None
    else:
        raw_pw = "" if payload.password is None else payload.password
        if raw_pw != "" and not (8 <= len(raw_pw) <= 63):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Mật khẩu Wi-Fi phải để trống (mạng mở) hoặc dài từ 8 đến 63 ký tự.",
            )
        clean_password = raw_pw

    if not (300 <= payload.ttl_seconds <= 600):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="ttl_seconds phải nằm trong khoảng 300 đến 600 giây.",
        )

    if payload.action == "switch":
        active_switch = (
            db.query(DeviceWifiCommand.id)
            .filter(
                DeviceWifiCommand.device_id == device_id,
                DeviceWifiCommand.action == "switch",
                DeviceWifiCommand.status.in_(ACTIVE_WIFI_STATUSES),
            )
            .first()
        )
        if active_switch is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE_SWITCH_DETAIL)

    if payload.action == "forget" and isinstance(device.wifi_status, dict):
        connected_ssid = device.wifi_status.get("connected_ssid")
        saved_networks = device.wifi_status.get("saved_networks") or []
        if connected_ssid and connected_ssid == ssid and len(saved_networks) <= 1 and not payload.confirm_disconnect:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=SOLE_NETWORK_FORGET_DETAIL)

    cmd = DeviceWifiCommand(
        device_id=device_id,
        action=payload.action,
        ssid=ssid,
        password=clean_password,
        confirm_disconnect=bool(payload.confirm_disconnect) if payload.action == "forget" else False,
        status="pending",
        expires_at=now + timedelta(seconds=payload.ttl_seconds),
    )
    db.add(cmd)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=DUPLICATE_SWITCH_DETAIL)
    db.refresh(cmd)
    return cmd


def sync_device_wifi_status(
    db: Session,
    device_id: str,
    payload: WifiSyncRequest,
    x_device_key: Optional[str],
) -> Dict[str, Any]:
    """ESP32 đồng bộ trạng thái Wi-Fi hiện tại và danh sách SSID đã lưu (không bao giờ lưu mật khẩu)."""
    now = datetime.now(timezone.utc)
    device = verify_hardware_device(
        db,
        device_id,
        x_device_key=x_device_key,
        lock_for_update=True,
    )
    sanitized = _sanitize_wifi_status(payload, now)
    device.wifi_status = sanitized
    device.last_seen_at = now
    db.commit()
    return sanitized


def ack_wifi_command(
    db: Session,
    device_id: str,
    command_id: int,
    payload: WifiCommandAckRequest,
    x_device_key: Optional[str],
) -> DeviceWifiCommand:
    """ESP32 báo kết quả thực thi lệnh Wi-Fi và xóa sạch mật khẩu ngay lập tức."""
    now = datetime.now(timezone.utc)
    device = verify_hardware_device(
        db,
        device_id,
        x_device_key=x_device_key,
        lock_for_update=True,
    )
    expire_stale_wifi_commands(db, device_id=device_id, now=now)
    db.flush()

    cmd = (
        db.query(DeviceWifiCommand)
        .filter(
            DeviceWifiCommand.id == command_id,
            DeviceWifiCommand.device_id == device_id,
        )
        .with_for_update()
        .first()
    )
    if cmd is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy lệnh Wi-Fi")

    if cmd.status in TERMINAL_WIFI_STATUSES:
        cmd.password = None
    else:
        cmd.status = "succeeded" if payload.success else "failed"
        cmd.error_code = None if payload.success else (payload.error_code or "unknown")
        cmd.error_message = payload.error_message
        cmd.acked_at = now
        cmd.password = None

    if payload.wifi_status is not None:
        device.wifi_status = _sanitize_wifi_status(payload.wifi_status, now)
    device.last_seen_at = now

    db.commit()
    db.refresh(cmd)
    return cmd


def claim_pending_wifi_command_for_device(
    db: Session,
    device_id: str,
    now: datetime,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Lấy lệnh Wi-Fi đang chờ cũ nhất để gửi kèm nhịp heartbeat của ESP32 (caller chịu trách nhiệm commit)."""
    expired_count = expire_stale_wifi_commands(db, device_id=device_id, now=now)
    cmd = (
        db.query(DeviceWifiCommand)
        .filter(
            DeviceWifiCommand.device_id == device_id,
            DeviceWifiCommand.status.in_(ACTIVE_WIFI_STATUSES),
            DeviceWifiCommand.expires_at > now,
        )
        .order_by(asc(DeviceWifiCommand.id))
        .with_for_update()
        .first()
    )

    did_mutate = expired_count > 0
    if cmd is None:
        return None, did_mutate

    if cmd.status == "pending":
        cmd.status = "in_progress"
        did_mutate = True

    result = {
        "id": cmd.id,
        "action": cmd.action,
        "ssid": cmd.ssid,
        "password": cmd.password,
        "confirm_disconnect": bool(cmd.confirm_disconnect),
        "expires_at": cmd.expires_at,
    }
    return result, did_mutate


def get_device_wifi_overview(db: Session, device_id: str) -> Dict[str, Any]:
    """Đọc trạng thái Wi-Fi và lịch sử 10 lệnh gần nhất cho dashboard (không bao giờ trả password)."""
    now = datetime.now(timezone.utc)
    expired_count = expire_stale_wifi_commands(db, device_id=device_id, now=now)
    if expired_count > 0:
        db.commit()

    device = db.query(Device).filter(Device.device_id == device_id).first()
    wifi_status = device.wifi_status if device else None

    active_cmd = (
        db.query(DeviceWifiCommand)
        .filter(
            DeviceWifiCommand.device_id == device_id,
            DeviceWifiCommand.status.in_(ACTIVE_WIFI_STATUSES),
        )
        .order_by(asc(DeviceWifiCommand.id))
        .first()
    )
    recent_cmds = (
        db.query(DeviceWifiCommand)
        .filter(DeviceWifiCommand.device_id == device_id)
        .order_by(desc(DeviceWifiCommand.id))
        .limit(10)
        .all()
    )

    return {
        "device_id": device_id,
        "wifi_status": wifi_status,
        "active_command": WifiCommandResponse.model_validate(active_cmd) if active_cmd else None,
        "recent_commands": [WifiCommandResponse.model_validate(c) for c in recent_cmds],
    }
