"""Nghiệp vụ bảo vệ dữ liệu cá nhân theo Nghị định 13/2023/NĐ-CP: trích xuất, tự xóa và ẩn danh tài khoản."""

from datetime import datetime, timezone
import secrets
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import asc, desc, func
from sqlalchemy.orm import Session

from app.core.security import verify_password
from app.modules.admin.audit import record_audit_log
from app.modules.auth.models import AuthOtpCode, DeviceOwnershipLog, User
from app.modules.auth.schemas import (
    AccountDeleteResponse,
    OtpChallengeResponse,
    SelfDeleteAccountRequest,
)
from app.modules.auth.service import (
    _build_otp_challenge_response,
    _ensure_channel_enabled,
    create_and_send_otp,
    verify_and_consume_otp,
)
from app.modules.farms.models import Device, DeviceWifiCommand, Farm, Zone
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession

CONFIRM_DELETE_PHRASE = "XOA TAI KHOAN"
DECREE_13_POLICY_NOTICE = (
    "Bản trích xuất dữ liệu cá nhân được cung cấp theo Nghị định 13/2023/NĐ-CP của Chính phủ "
    "về bảo vệ dữ liệu cá nhân. Người dùng có quyền truy cập, tải về hoặc yêu cầu xóa vĩnh viễn "
    "dữ liệu cá nhân của mình khỏi hệ thống AI Smart Soil."
)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def export_personal_data(db: Session, user: User) -> Dict[str, Any]:
    """Trích xuất dữ liệu cá nhân nhẹ (không tải raw telemetry vào RAM) tuân thủ Nghị định 13/2023/NĐ-CP."""
    now = datetime.now(timezone.utc)

    farms = (
        db.query(Farm)
        .filter(Farm.owner_user_id == user.id)
        .order_by(asc(Farm.id))
        .all()
    )
    farm_ids = [f.id for f in farms]
    zones_by_farm: Dict[int, List[Dict[str, Any]]] = {fid: [] for fid in farm_ids}
    zone_count = 0
    if farm_ids:
        zones = (
            db.query(Zone)
            .filter(Zone.farm_id.in_(farm_ids))
            .order_by(asc(Zone.id))
            .all()
        )
        zone_count = len(zones)
        for z in zones:
            zones_by_farm[z.farm_id].append(
                {
                    "id": z.id,
                    "name": z.name,
                    "crop_type": z.crop_type,
                    "soil_type": z.soil_type,
                    "area_m2": z.area_m2,
                }
            )

    farms_payload = [
        {
            "id": f.id,
            "name": f.name,
            "location": f.location,
            "latitude": f.latitude,
            "longitude": f.longitude,
            "area_ha": f.area_ha,
            "created_at": _iso(f.created_at),
            "zones": zones_by_farm.get(f.id, []),
        }
        for f in farms
    ]

    owned_devices = (
        db.query(Device)
        .filter(Device.owner_user_id == user.id)
        .order_by(asc(Device.id))
        .all()
    )
    owned_devices_payload = [
        {
            "device_id": d.device_id,
            "name": d.name,
            "claimed_at": _iso(d.claimed_at),
            "is_active": bool(d.is_active),
        }
        for d in owned_devices
    ]

    ownership_logs = (
        db.query(DeviceOwnershipLog)
        .filter(DeviceOwnershipLog.user_id == user.id)
        .order_by(desc(DeviceOwnershipLog.created_at), desc(DeviceOwnershipLog.id))
        .limit(100)
        .all()
    )
    ownership_history_payload = [
        {
            "id": log.id,
            "device_id": log.device_id,
            "action": log.action,
            "note": log.note,
            "created_at": _iso(log.created_at),
        }
        for log in ownership_logs
    ]

    telemetry_record_count = int(
        db.query(func.count(TelemetryRecord.id))
        .filter(TelemetryRecord.owner_user_id == user.id)
        .scalar()
        or 0
    )
    ai_evaluation_count = int(
        db.query(func.count(AIEvaluation.id))
        .filter(AIEvaluation.owner_user_id == user.id)
        .scalar()
        or 0
    )
    measurement_session_count = int(
        db.query(func.count(MeasurementSession.id))
        .filter(MeasurementSession.owner_user_id == user.id)
        .scalar()
        or 0
    )

    return {
        "exported_at": now.isoformat(),
        "policy_notice": DECREE_13_POLICY_NOTICE,
        "profile": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "phone": user.phone,
            "role": user.role,
            "account_status": user.account_status,
            "email_verified": bool(user.email_verified),
            "phone_verified": bool(user.phone_verified),
            "has_password": bool(user.has_password),
            "has_google": bool(user.google_sub),
            "created_at": _iso(user.created_at),
        },
        "farms": farms_payload,
        "owned_devices": owned_devices_payload,
        "ownership_history": ownership_history_payload,
        "summary_counts": {
            "farm_count": len(farms),
            "zone_count": zone_count,
            "telemetry_record_count": telemetry_record_count,
            "ai_evaluation_count": ai_evaluation_count,
            "measurement_session_count": measurement_session_count,
        },
    }


def request_delete_account_otp(db: Session, user: User) -> OtpChallengeResponse:
    """Gửi mã OTP 6 số qua email để xác nhận xóa tài khoản (dùng lại cooldown 60s & 5 lần/giờ)."""
    if (user.account_status or "").strip().upper() == "DELETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tài khoản này đã bị xóa khỏi hệ thống.",
        )
    _ensure_channel_enabled("email")
    destination = (user.email or "").strip().lower()
    if not destination:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Tài khoản không có địa chỉ email hợp lệ để nhận mã xác nhận.",
        )

    create_and_send_otp(db, user, "DELETE_ACCOUNT", "email", destination)
    return _build_otp_challenge_response(
        channel="email",
        destination=destination,
        message="Mã OTP xác nhận xóa tài khoản (hiệu lực 5 phút) đã được gửi về email của bạn.",
    )


def anonymize_and_delete_user_account(
    db: Session,
    *,
    target_user: User,
    actor_user: User,
    is_self: bool,
    keep_anonymized_soil_data: bool = False,
    reason: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Xóa vĩnh viễn & ẩn danh toàn bộ PII tài khoản trong đúng 1 transaction nguyên tử:
    gỡ thiết bị an toàn, xóa OTP & mật khẩu Wi-Fi, xóa hoặc ẩn danh dữ liệu đo đất,
    xóa vườn/lô, xóa sạch PII thành tombstone DELETED và ghi 1 bản ghi audit không chứa PII.
    """
    locked_target = db.query(User).filter(User.id == target_user.id).with_for_update().first()
    if locked_target is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy tài khoản người dùng.",
        )

    if (locked_target.account_status or "").strip().upper() == "DELETED":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Tài khoản này đã bị xóa trước đó.",
        )

    if locked_target.role == "SUPER_ADMIN":
        active_supers = (
            db.query(User.id)
            .filter(
                User.role == "SUPER_ADMIN",
                User.is_active.is_(True),
                User.account_status == "ACTIVE",
            )
            .order_by(asc(User.id))
            .with_for_update()
            .all()
        )
        remaining = sum(1 for (uid,) in active_supers if uid != locked_target.id)
        if remaining < 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể xóa Siêu quản trị viên hoạt động cuối cùng. Vui lòng bàn giao quyền trước khi xóa.",
            )

    now = datetime.now(timezone.utc)

    # 1. Tự động gỡ toàn bộ thiết bị đang sở hữu (không commit giữa chừng)
    owned_devices = (
        db.query(Device)
        .filter(Device.owner_user_id == locked_target.id)
        .order_by(asc(Device.id))
        .with_for_update()
        .all()
    )
    unbound_count = len(owned_devices)
    owned_device_ids = [d.device_id for d in owned_devices]

    for dev in owned_devices:
        collecting_batches = (
            db.query(SoilBatch)
            .filter(
                SoilBatch.device_id == dev.device_id,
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
                MeasurementSession.device_id == dev.device_id,
                MeasurementSession.is_active.is_(True),
            )
            .order_by(asc(MeasurementSession.id))
            .with_for_update()
            .all()
        )
        for sess in active_sessions:
            sess.is_active = False
            sess.ended_at = now

        pending_wifi = (
            db.query(DeviceWifiCommand)
            .filter(
                DeviceWifiCommand.device_id == dev.device_id,
                DeviceWifiCommand.status.in_(("pending", "in_progress")),
            )
            .order_by(asc(DeviceWifiCommand.id))
            .with_for_update()
            .all()
        )
        for wifi_cmd in pending_wifi:
            wifi_cmd.status = "expired"
            wifi_cmd.password = None
            wifi_cmd.error_code = "device_unbound"
            wifi_cmd.error_message = "Hủy lệnh do tài khoản chủ sở hữu đã bị xóa"

        dev.is_measuring = False
        dev.target_sample_count = None
        dev.collected_in_batch = 0
        dev.control_epoch = int(dev.control_epoch or 1) + 1
        dev.is_field_soil = True
        dev.current_environment_type = "field_production"
        dev.current_environment_label = "Đất trồng thực tế"
        dev.current_location = None
        dev.zone_id = None
        dev.owner_user_id = None
        dev.claimed_at = None

        db.add(
            DeviceOwnershipLog(
                device_id=dev.device_id,
                user_id=locked_target.id,
                action="UNBOUND" if is_self else "FORCE_UNBOUND",
                performed_by_user_id=actor_user.id,
                note="Tự động gỡ máy khi xóa tài khoản",
            )
        )

    # Flush các cập nhật ORM ở bước 1 trong cùng transaction trước khi chạy bulk DELETE/UPDATE
    db.flush()

    # 2. Xóa toàn bộ mã OTP còn lưu của tài khoản
    db.query(AuthOtpCode).filter(AuthOtpCode.user_id == locked_target.id).delete(
        synchronize_session=False
    )

    # 3. Xóa sạch mật khẩu Wi-Fi trong mọi lịch sử lệnh Wi-Fi trên các thiết bị của tài khoản
    if owned_device_ids:
        db.query(DeviceWifiCommand).filter(
            DeviceWifiCommand.device_id.in_(owned_device_ids),
            DeviceWifiCommand.password.is_not(None),
        ).update({DeviceWifiCommand.password: None}, synchronize_session=False)

    # 4. Xử lý dữ liệu đo đất & AI theo lựa chọn keep_anonymized_soil_data (mặc định False = xóa sạch)
    if not keep_anonymized_soil_data:
        db.query(AIEvaluation).filter(AIEvaluation.owner_user_id == locked_target.id).delete(
            synchronize_session=False
        )
        db.query(RawTelemetryRecord).filter(
            RawTelemetryRecord.owner_user_id == locked_target.id
        ).delete(synchronize_session=False)
        db.query(SoilBatch).filter(SoilBatch.owner_user_id == locked_target.id).delete(
            synchronize_session=False
        )
        db.query(TelemetryRecord).filter(
            TelemetryRecord.owner_user_id == locked_target.id
        ).delete(synchronize_session=False)
        db.query(MeasurementSession).filter(
            MeasurementSession.owner_user_id == locked_target.id
        ).delete(synchronize_session=False)
    else:
        db.query(AIEvaluation).filter(AIEvaluation.owner_user_id == locked_target.id).delete(
            synchronize_session=False
        )
        db.query(RawTelemetryRecord).filter(
            RawTelemetryRecord.owner_user_id == locked_target.id
        ).update(
            {
                RawTelemetryRecord.owner_user_id: None,
                RawTelemetryRecord.session_id: None,
                RawTelemetryRecord.batch_id: None,
            },
            synchronize_session=False,
        )
        db.query(TelemetryRecord).filter(
            TelemetryRecord.owner_user_id == locked_target.id
        ).update(
            {
                TelemetryRecord.owner_user_id: None,
                TelemetryRecord.zone_id: None,
                TelemetryRecord.session_id: None,
                TelemetryRecord.latitude: None,
                TelemetryRecord.longitude: None,
                TelemetryRecord.gps_accuracy_m: None,
                TelemetryRecord.location_accuracy_m: None,
                TelemetryRecord.location_label: None,
                TelemetryRecord.point_label: None,
                TelemetryRecord.location_source: None,
                TelemetryRecord.located_at: None,
                TelemetryRecord.is_pinned_point: False,
            },
            synchronize_session=False,
        )
        db.query(SoilBatch).filter(SoilBatch.owner_user_id == locked_target.id).delete(
            synchronize_session=False
        )
        db.query(MeasurementSession).filter(
            MeasurementSession.owner_user_id == locked_target.id
        ).delete(synchronize_session=False)

    # 5. Xóa toàn bộ vườn (CASCADE sang zones và care_actions)
    db.query(Farm).filter(Farm.owner_user_id == locked_target.id).delete(
        synchronize_session=False
    )

    # 6. Xóa sạch toàn bộ PII trên bản ghi tài khoản (chuyển thành tombstone DELETED)
    locked_target.account_status = "DELETED"
    locked_target.is_active = False
    locked_target.deleted_at = now
    locked_target.email = f"deleted_{locked_target.id}_{secrets.token_hex(4)}@deleted.local"
    locked_target.full_name = "Tài khoản đã xóa"
    locked_target.phone = None
    locked_target.password_hash = None
    locked_target.google_sub = None
    locked_target.email_verified = False
    locked_target.phone_verified = False
    locked_target.lock_reason = None
    locked_target.suspended_until = None
    locked_target.locked_at = now
    locked_target.locked_by_user_id = None if is_self else actor_user.id
    locked_target.role = "USER"
    locked_target.token_version = int(locked_target.token_version or 1) + 1
    db.add(locked_target)

    # 7. Ghi đúng 1 bản ghi audit không chứa bất kỳ PII nào
    record_audit_log(
        db,
        actor_user_id=actor_user.id,
        target_type="USER",
        target_id=str(locked_target.id),
        target_user_id=locked_target.id,
        action="USER_SELF_DELETED_ACCOUNT" if is_self else "ADMIN_DELETED_USER",
        summary=f"Đã xóa và ẩn danh tài khoản User #{locked_target.id}",
        reason=(reason or "").strip() or None,
        metadata={
            "keep_anonymized_soil_data": bool(keep_anonymized_soil_data),
            "unbound_devices_count": unbound_count,
        },
    )

    # 8. Commit nguyên tử toàn bộ thao tác
    db.commit()

    return {
        "user_id": locked_target.id,
        "account_status": "DELETED",
        "unbound_devices_count": unbound_count,
        "keep_anonymized_soil_data": bool(keep_anonymized_soil_data),
        "deleted_at": now,
        "message": "Tài khoản và dữ liệu cá nhân đã được xóa vĩnh viễn.",
    }


def self_delete_account(
    db: Session,
    *,
    user: User,
    payload: SelfDeleteAccountRequest,
) -> AccountDeleteResponse:
    """Người dùng tự yêu cầu xóa tài khoản sau khi nhập cụm xác nhận và xác thực lại danh tính."""
    if (payload.confirmation_text or "").strip().upper() != CONFIRM_DELETE_PHRASE:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Vui lòng nhập chính xác cụm từ '{CONFIRM_DELETE_PHRASE}' để xác nhận xóa tài khoản.",
        )

    if user.has_password:
        if not payload.password or not verify_password(payload.password, user.password_hash or ""):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Mật khẩu xác nhận không chính xác.",
            )
    else:
        otp_code = (payload.otp_code or "").strip()
        if len(otp_code) != 6 or not otp_code.isdigit():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Tài khoản đăng nhập Google yêu cầu mã OTP 6 chữ số gửi về email để xác nhận xóa tài khoản.",
            )
        verify_and_consume_otp(
            db,
            user,
            "DELETE_ACCOUNT",
            "email",
            user.email.strip().lower(),
            otp_code,
        )

    result = anonymize_and_delete_user_account(
        db,
        target_user=user,
        actor_user=user,
        is_self=True,
        keep_anonymized_soil_data=bool(payload.keep_anonymized_soil_data),
        reason="Người dùng tự yêu cầu xóa tài khoản",
    )
    return AccountDeleteResponse(**result)
