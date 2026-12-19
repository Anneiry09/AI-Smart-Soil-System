import io
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from fastapi import HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import asc, desc, func, or_
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from app.core.security import (
    build_claim_qr_uri,
    generate_claim_code,
    generate_device_api_key,
    hash_api_key,
)
from app.modules.admin.audit import record_audit_log
from app.modules.admin.schemas import (
    AdminActivityItemResponse,
    AdminCalibrationUpdate,
    AdminDeviceCreateRequest,
    AdminDeviceDetailResponse,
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
from app.modules.auth.models import AdminAuditLog, DeviceOwnershipLog, User
from app.modules.devices.service import is_device_online, unbind_device
from app.modules.farms.models import Device
from app.modules.telemetry.control_service import (
    apply_device_control_command,
    get_device_control_state,
)
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.router import (
    MEDIAN_XLSX_HEADERS,
    MEDIAN_XLSX_WIDTHS,
    RAW_XLSX_HEADERS,
    RAW_XLSX_WIDTHS,
    _iso_str,
    _normalize_utc,
    _stream_csv_query,
    _write_excel_sheet_streaming,
)
from app.modules.telemetry.schemas import DeviceControlCommand
from app.modules.telemetry.session_models import MeasurementSession

ADMIN_TEST_MODE_CONFLICT_DETAIL = (
    "Thiết bị đang thuộc quyền sử dụng của người dùng khác. Không thể bật chế độ hiệu chuẩn."
)
ADMIN_SELF_LOCK_DETAIL = "Không thể tự khóa tài khoản Quản trị viên đang đăng nhập."


def _generate_unique_claim_code(db: Session) -> str:
    for _ in range(30):
        candidate = generate_claim_code()
        exists = db.query(Device.id).filter(Device.claim_code == candidate).first()
        if exists is None:
            return candidate
    raise HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail="Không thể sinh mã claim_code duy nhất. Vui lòng thử lại.",
    )


def _serialize_admin_device_item(
    device: Device,
    owner: Optional[User] = None,
    now: Optional[datetime] = None,
) -> AdminDeviceItemResponse:
    ref_now = now if now is not None else datetime.now(timezone.utc)
    return AdminDeviceItemResponse(
        id=device.id,
        device_id=device.device_id,
        name=device.name,
        firmware_version=device.firmware_version,
        claim_code=device.claim_code,
        qr_uri=build_claim_qr_uri(device.device_id, device.claim_code),
        has_api_key=bool(device.api_key_hash),
        calibration_config=dict(device.calibration_config or {}),
        deployment_mode=device.deployment_mode or "PORTABLE",
        is_measuring=bool(device.is_measuring),
        is_field_soil=bool(device.is_field_soil),
        current_environment_type=device.current_environment_type or "field_production",
        current_environment_label=device.current_environment_label,
        is_active=bool(device.is_active),
        is_online=is_device_online(device.last_seen_at, now=ref_now),
        last_seen_at=device.last_seen_at,
        owner_user_id=device.owner_user_id,
        owner_email=owner.email if owner is not None else None,
        owner_full_name=owner.full_name if owner is not None else None,
        claimed_at=device.claimed_at,
        created_at=device.created_at,
    )


def _get_owner_for_device(db: Session, device: Device) -> Optional[User]:
    if device.owner_user_id is None:
        return None
    return db.query(User).filter(User.id == device.owner_user_id).first()


def provision_device(
    db: Session,
    payload: AdminDeviceCreateRequest,
    current_admin: Optional[User] = None,
) -> AdminDeviceProvisionResponse:
    existing = db.query(Device.id).filter(Device.device_id == payload.device_id).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Thiết bị '{payload.device_id}' đã tồn tại trong hệ thống.",
        )

    claim_code = _generate_unique_claim_code(db)
    plain_api_key: Optional[str] = None
    api_key_hash: Optional[str] = None
    if payload.issue_api_key:
        plain_api_key = generate_device_api_key()
        api_key_hash = hash_api_key(plain_api_key)

    device = Device(
        device_id=payload.device_id,
        name=payload.name,
        firmware_version=payload.firmware_version.strip() if payload.firmware_version else None,
        claim_code=claim_code,
        api_key_hash=api_key_hash,
        owner_user_id=None,
        claimed_at=None,
        zone_id=None,
        calibration_config={},
        is_measuring=False,
        is_field_soil=True,
        current_environment_type="field_production",
        current_environment_label="Đất trồng thực tế",
        is_active=True,
    )
    db.add(device)
    try:
        db.flush()
        record_audit_log(
            db,
            actor_user_id=current_admin.id if current_admin is not None else None,
            target_type="DEVICE",
            target_id=device.device_id,
            action="ADMIN_PROVISIONED_DEVICE",
            summary=f"Cấp phát thiết bị mới {device.device_id} ({device.name})",
            metadata={
                "device_id": device.device_id,
                "name": device.name,
                "issue_api_key": bool(payload.issue_api_key),
            },
        )
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Thiết bị '{payload.device_id}' đã tồn tại trong hệ thống.",
        )
    db.refresh(device)

    base_item = _serialize_admin_device_item(device, owner=None)
    return AdminDeviceProvisionResponse(
        **base_item.model_dump(),
        plain_api_key=plain_api_key,
    )


def reset_device_hardware_key(
    db: Session,
    device_id: str,
    payload: AdminDeviceResetKeyRequest,
    current_admin: Optional[User] = None,
) -> AdminDeviceProvisionResponse:
    device = db.query(Device).filter(Device.device_id == device_id).with_for_update().first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy thiết bị '{device_id}'.",
        )

    plain_api_key = generate_device_api_key()
    device.api_key_hash = hash_api_key(plain_api_key)

    if payload.regenerate_claim_code:
        for _ in range(30):
            new_code = _generate_unique_claim_code(db)
            if new_code != device.claim_code:
                device.claim_code = new_code
                break

    record_audit_log(
        db,
        actor_user_id=current_admin.id if current_admin is not None else None,
        target_type="DEVICE",
        target_id=device.device_id,
        action="ADMIN_RESET_DEVICE_KEY",
        summary=f"Cấp lại khóa phần cứng cho thiết bị {device.device_id}",
        metadata={
            "device_id": device.device_id,
            "regenerate_claim_code": bool(payload.regenerate_claim_code),
        },
    )
    db.commit()
    db.refresh(device)
    owner = _get_owner_for_device(db, device)
    base_item = _serialize_admin_device_item(device, owner=owner)
    return AdminDeviceProvisionResponse(
        **base_item.model_dump(),
        plain_api_key=plain_api_key,
    )


def update_device_calibration(
    db: Session,
    device_id: str,
    payload: AdminCalibrationUpdate,
    current_admin: Optional[User] = None,
) -> AdminDeviceItemResponse:
    device = db.query(Device).filter(Device.device_id == device_id).with_for_update().first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy thiết bị '{device_id}'.",
        )

    merged_cfg = dict(device.calibration_config or {})
    updates = payload.model_dump(exclude_none=True)
    for key, val in updates.items():
        merged_cfg[key] = float(val)
    device.calibration_config = merged_cfg

    record_audit_log(
        db,
        actor_user_id=current_admin.id if current_admin is not None else None,
        target_type="DEVICE",
        target_id=device.device_id,
        action="ADMIN_UPDATED_CALIBRATION",
        summary=f"Cập nhật hệ số hiệu chuẩn cho thiết bị {device.device_id}",
        metadata={"device_id": device.device_id, "updated_fields": updates},
    )
    db.commit()
    db.refresh(device)
    owner = _get_owner_for_device(db, device)
    return _serialize_admin_device_item(device, owner=owner)


def configure_device_test_mode(
    db: Session,
    device_id: str,
    payload: AdminTestModeRequest,
    current_admin: User,
) -> AdminTestModeResponse:
    now = datetime.now(timezone.utc)
    device = db.query(Device).filter(Device.device_id == device_id).with_for_update().first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy thiết bị '{device_id}'.",
        )
    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Thiết bị đang bị vô hiệu hóa.",
        )
    if device.owner_user_id is not None and device.owner_user_id != current_admin.id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=ADMIN_TEST_MODE_CONFLICT_DETAIL,
        )

    active_session_id: Optional[int] = None

    if payload.enabled:
        if device.owner_user_id is None:
            device.owner_user_id = current_admin.id
            device.claimed_at = now
            db.add(
                DeviceOwnershipLog(
                    device_id=device.device_id,
                    user_id=current_admin.id,
                    action="CLAIMED",
                    performed_by_user_id=current_admin.id,
                    note="Admin test-mode calibration",
                )
            )
            db.flush()

        if payload.session_name and payload.session_name.strip():
            prev_sessions = (
                db.query(MeasurementSession)
                .filter(
                    MeasurementSession.device_id == device_id,
                    MeasurementSession.is_active.is_(True),
                )
                .order_by(asc(MeasurementSession.id))
                .with_for_update()
                .all()
            )
            for old_sess in prev_sessions:
                old_sess.is_active = False
                old_sess.ended_at = now
            db.flush()

            new_sess = MeasurementSession(
                device_id=device_id,
                owner_user_id=current_admin.id,
                session_name=payload.session_name.strip(),
                environment_type=payload.environment_type,
                is_field_soil=False,
                is_active=True,
                started_at=now,
            )
            db.add(new_sess)
            db.flush()
            active_session_id = new_sess.id
        else:
            existing_sess = (
                db.query(MeasurementSession)
                .filter(
                    MeasurementSession.device_id == device_id,
                    MeasurementSession.is_active.is_(True),
                    MeasurementSession.owner_user_id == current_admin.id,
                )
                .first()
            )
            if existing_sess is not None:
                active_session_id = existing_sess.id

        control_state = apply_device_control_command(
            db=db,
            device_id=device_id,
            cmd=DeviceControlCommand(
                action=payload.action or "set_environment",
                target_sample_count=payload.target_sample_count,
                environment_type=payload.environment_type,
                environment_label=payload.environment_label,
                is_field_soil=False,
                session_id=active_session_id,
            ),
            enforce_field_only=False,
        )
    else:
        open_sessions = (
            db.query(MeasurementSession)
            .filter(
                MeasurementSession.device_id == device_id,
                MeasurementSession.is_active.is_(True),
            )
            .order_by(asc(MeasurementSession.id))
            .with_for_update()
            .all()
        )
        for sess in open_sessions:
            sess.is_active = False
            sess.ended_at = now
        db.flush()

        if payload.release_device:
            if device.owner_user_id is not None:
                unbind_device(
                    db=db,
                    device_id=device_id,
                    actor=current_admin,
                    force_by_admin=False,
                    note="Admin ended test-mode calibration",
                )
            else:
                old_collecting = (
                    db.query(SoilBatch)
                    .filter(
                        SoilBatch.device_id == device_id,
                        SoilBatch.sample_status == "COLLECTING",
                    )
                    .order_by(asc(SoilBatch.id))
                    .with_for_update()
                    .all()
                )
                for batch in old_collecting:
                    batch.sample_status = "ABORTED"
                    batch.updated_at = now
                device.is_measuring = False
                device.target_sample_count = None
                device.collected_in_batch = 0
                device.is_field_soil = True
                device.current_environment_type = "field_production"
                device.current_environment_label = "Đất trồng thực tế"
                db.commit()
            control_state = get_device_control_state(
                db=db,
                device_id=device_id,
                touch_last_seen=False,
            )
        else:
            control_state = apply_device_control_command(
                db=db,
                device_id=device_id,
                cmd=DeviceControlCommand(
                    action="stop",
                    is_field_soil=True,
                    environment_type="field_production",
                    environment_label="Đất trồng thực tế",
                ),
                enforce_field_only=False,
            )

    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="DEVICE",
        target_id=device_id,
        action="ADMIN_TOGGLED_TEST_MODE",
        summary=(
            f"Bật chế độ hiệu chuẩn thử nghiệm cho {device_id}"
            if payload.enabled
            else f"Tắt chế độ hiệu chuẩn thử nghiệm cho {device_id}"
        ),
        metadata={
            "device_id": device_id,
            "enabled": bool(payload.enabled),
            "action": payload.action,
            "environment_type": payload.environment_type,
            "release_device": bool(payload.release_device),
        },
    )
    db.commit()

    fresh_device = db.query(Device).filter(Device.device_id == device_id).first()
    return AdminTestModeResponse(
        device_id=fresh_device.device_id,
        enabled=payload.enabled,
        owner_user_id=fresh_device.owner_user_id,
        session_id=active_session_id,
        is_measuring=bool(fresh_device.is_measuring),
        is_field_soil=bool(fresh_device.is_field_soil),
        control_epoch=int(fresh_device.control_epoch or 1),
        current_environment_type=fresh_device.current_environment_type or "field_production",
        current_environment_label=fresh_device.current_environment_label,
        control_state=control_state,
    )


def force_unbind_device_by_admin(
    db: Session,
    device_id: str,
    payload: AdminForceUnbindRequest,
    current_admin: User,
) -> AdminDeviceItemResponse:
    note = (payload.note or "").strip() or "Admin force unbind"
    prev_row = (
        db.query(Device.owner_user_id)
        .filter(Device.device_id == device_id)
        .first()
    )
    prev_owner_id = int(prev_row[0]) if prev_row and prev_row[0] is not None else None

    device = unbind_device(
        db=db,
        device_id=device_id,
        actor=current_admin,
        force_by_admin=True,
        note=note,
    )
    record_audit_log(
        db,
        actor_user_id=current_admin.id,
        target_type="DEVICE",
        target_id=device.device_id,
        target_user_id=prev_owner_id,
        action="ADMIN_FORCE_UNBOUND_DEVICE",
        summary=f"Cưỡng chế gỡ chủ sở hữu khỏi thiết bị {device.device_id}",
        reason=note,
        metadata={
            "device_id": device.device_id,
            "previous_owner_user_id": prev_owner_id,
        },
    )
    db.commit()
    db.refresh(device)
    return _serialize_admin_device_item(device, owner=None)


def list_device_ownership_logs(
    db: Session,
    device_id: str,
    limit: int = 100,
) -> List[AdminOwnershipLogItemResponse]:
    exists = db.query(Device.id).filter(Device.device_id == device_id).first()
    if exists is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy thiết bị '{device_id}'.",
        )

    TargetUser = aliased(User)
    ActorUser = aliased(User)
    rows = (
        db.query(
            DeviceOwnershipLog,
            TargetUser.email.label("user_email"),
            ActorUser.email.label("performed_by_email"),
        )
        .outerjoin(TargetUser, DeviceOwnershipLog.user_id == TargetUser.id)
        .outerjoin(ActorUser, DeviceOwnershipLog.performed_by_user_id == ActorUser.id)
        .filter(DeviceOwnershipLog.device_id == device_id)
        .order_by(desc(DeviceOwnershipLog.created_at), desc(DeviceOwnershipLog.id))
        .limit(limit)
        .all()
    )

    return [
        AdminOwnershipLogItemResponse(
            id=log.id,
            device_id=log.device_id,
            user_id=log.user_id,
            user_email=user_email,
            action=log.action,
            performed_by_user_id=log.performed_by_user_id,
            performed_by_email=performed_by_email,
            note=log.note,
            created_at=log.created_at,
        )
        for log, user_email, performed_by_email in rows
    ]


def _list_device_audit_activities(
    db: Session,
    device_id: str,
    limit: int = 30,
) -> List[AdminActivityItemResponse]:
    ActorUser = aliased(User)
    rows = (
        db.query(
            AdminAuditLog,
            ActorUser.email.label("actor_email"),
            ActorUser.full_name.label("actor_name"),
        )
        .outerjoin(ActorUser, AdminAuditLog.actor_user_id == ActorUser.id)
        .filter(
            AdminAuditLog.target_type == "DEVICE",
            AdminAuditLog.target_id == device_id,
        )
        .order_by(desc(AdminAuditLog.created_at), desc(AdminAuditLog.id))
        .limit(limit)
        .all()
    )
    return [
        AdminActivityItemResponse(
            id=f"audit:{log.id}",
            source="audit",
            category="devices",
            action=log.action,
            summary=log.summary,
            reason=log.reason,
            actor_user_id=log.actor_user_id,
            actor_email=actor_email,
            actor_name=actor_name,
            target_type=log.target_type,
            target_id=log.target_id,
            target_user_id=log.target_user_id,
            metadata=dict(log.metadata_json) if log.metadata_json is not None else {},
            created_at=log.created_at,
        )
        for log, actor_email, actor_name in rows
    ]


def get_admin_device_detail(
    db: Session,
    device_id: str,
) -> AdminDeviceDetailResponse:
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy thiết bị '{device_id}'.",
        )

    owner = _get_owner_for_device(db, device)
    base_item = _serialize_admin_device_item(device, owner=owner)
    ownership_logs = list_device_ownership_logs(db, device_id, limit=50)
    recent_activities = _list_device_audit_activities(db, device_id=device_id, limit=30)
    return AdminDeviceDetailResponse(
        **base_item.model_dump(),
        ownership_logs=ownership_logs,
        recent_activities=recent_activities,
    )


def get_admin_overview(db: Session) -> AdminOverviewResponse:
    now = datetime.now(timezone.utc)
    non_deleted = User.account_status != "DELETED"
    total_users = int(db.query(func.count(User.id)).filter(non_deleted).scalar() or 0)
    active_users = int(
        db.query(func.count(User.id))
        .filter(non_deleted, User.is_active.is_(True))
        .scalar()
        or 0
    )
    locked_users = int(
        db.query(func.count(User.id))
        .filter(
            non_deleted,
            or_(
                User.is_active.is_(False),
                User.account_status.in_(("SUSPENDED", "BANNED")),
            ),
        )
        .scalar()
        or 0
    )
    unverified_users = int(
        db.query(func.count(User.id))
        .filter(
            non_deleted,
            User.email_verified.is_(False),
            User.phone_verified.is_(False),
        )
        .scalar()
        or 0
    )
    staff_users = int(
        db.query(func.count(User.id))
        .filter(non_deleted, User.role.in_(("SUPER_ADMIN", "ADMIN", "TECHNICIAN")))
        .scalar()
        or 0
    )

    devices: List[Tuple[Optional[int], Optional[datetime]]] = (
        db.query(Device.owner_user_id, Device.last_seen_at).all()
    )
    total_devices = len(devices)
    online_devices = sum(1 for _, last_seen in devices if is_device_online(last_seen, now=now))
    claimed_devices = sum(1 for owner_id, _ in devices if owner_id is not None)
    unclaimed_devices = total_devices - claimed_devices

    return AdminOverviewResponse(
        total_users=total_users,
        active_users=active_users,
        locked_users=locked_users,
        unverified_users=unverified_users,
        staff_users=staff_users,
        total_devices=total_devices,
        online_devices=online_devices,
        claimed_devices=claimed_devices,
        unclaimed_devices=unclaimed_devices,
    )


from app.modules.admin.user_service import (
    list_admin_users_filtered,
    update_admin_user_status as _update_admin_user_status,
)


def list_admin_users(db: Session) -> List[AdminUserItemResponse]:
    return list_admin_users_filtered(db=db)


def update_admin_user_status(
    db: Session,
    user_id: int,
    payload: AdminUserStatusUpdate,
    current_admin: User,
) -> AdminUserItemResponse:
    return _update_admin_user_status(
        db=db,
        user_id=user_id,
        payload=payload,
        current_admin=current_admin,
    )


def list_admin_devices(db: Session) -> List[AdminDeviceItemResponse]:
    now = datetime.now(timezone.utc)
    rows = (
        db.query(Device, User)
        .outerjoin(User, Device.owner_user_id == User.id)
        .order_by(Device.id.asc())
        .all()
    )
    return [
        _serialize_admin_device_item(device, owner=owner, now=now)
        for device, owner in rows
    ]


def export_admin_telemetry_csv(
    db: Session,
    device_id: Optional[str] = None,
    owner_user_id: Optional[int] = None,
    session_id: Optional[int] = None,
    field_only: bool = False,
    test_only: bool = False,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    limit: int = 10000,
) -> StreamingResponse:
    if field_only and test_only:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Không thể bật đồng thời cả field_only và test_only.",
        )

    start_utc = _normalize_utc(start_at)
    end_utc = _normalize_utc(end_at)

    def _build_query(stream_db: Session):
        query = stream_db.query(TelemetryRecord).order_by(TelemetryRecord.created_at.asc())
        if device_id:
            query = query.filter(TelemetryRecord.device_id == device_id)
        if owner_user_id is not None:
            query = query.filter(TelemetryRecord.owner_user_id == owner_user_id)
        if session_id is not None:
            query = query.filter(TelemetryRecord.session_id == session_id)
        if field_only:
            query = query.filter(
                TelemetryRecord.is_field_soil.is_(True),
                TelemetryRecord.data_quality == "VALID",
            )
        elif test_only:
            query = query.filter(TelemetryRecord.is_field_soil.is_(False))
        if start_utc is not None:
            query = query.filter(TelemetryRecord.created_at >= start_utc)
        if end_utc is not None:
            query = query.filter(TelemetryRecord.created_at <= end_utc)
        return query.limit(limit)

    header = [
        "id",
        "device_id",
        "owner_user_id",
        "session_id",
        "environment_label",
        "raw_start_id",
        "raw_end_id",
        "moisture",
        "temperature",
        "ec",
        "ph",
        "nitrogen",
        "phosphorus",
        "potassium",
        "calibrated_moisture",
        "calibrated_temperature",
        "calibrated_ec",
        "calibrated_ph",
        "data_quality",
        "is_field_soil",
        "latitude",
        "longitude",
        "location_accuracy_m",
        "location_label",
        "location_source",
        "located_at",
        "sample_count",
        "created_at",
    ]

    def _row_mapper(r: TelemetryRecord):
        cal = r.calibrated_data or {}
        return [
            r.id,
            r.device_id,
            r.owner_user_id,
            r.session_id,
            r.environment_label,
            r.raw_start_id,
            r.raw_end_id,
            r.moisture,
            r.temperature,
            r.ec,
            r.ph,
            r.nitrogen,
            r.phosphorus,
            r.potassium,
            cal.get("moisture"),
            cal.get("temperature"),
            cal.get("ec"),
            cal.get("ph"),
            r.data_quality,
            r.is_field_soil,
            r.latitude,
            r.longitude,
            r.location_accuracy_m,
            r.location_label,
            r.location_source,
            r.located_at,
            r.sample_count,
            r.created_at,
        ]

    scope_tag = "field" if field_only else ("test" if test_only else "all")
    filename = f"admin_soil_dataset_{device_id or 'fleet'}_{scope_tag}.csv"
    return StreamingResponse(
        _stream_csv_query(db.get_bind(), _build_query, header, _row_mapper),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


def export_admin_telemetry_xlsx(
    db: Session,
    device_id: Optional[str] = None,
    owner_user_id: Optional[int] = None,
    session_id: Optional[int] = None,
    field_only: bool = False,
    test_only: bool = False,
    start_at: Optional[datetime] = None,
    end_at: Optional[datetime] = None,
    limit: int = 10000,
    raw_limit: int = 50000,
) -> StreamingResponse:
    if field_only and test_only:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Không thể bật đồng thời cả field_only và test_only.",
        )

    from openpyxl import Workbook

    med_q = db.query(TelemetryRecord).order_by(TelemetryRecord.id.asc())
    raw_q = db.query(RawTelemetryRecord).order_by(RawTelemetryRecord.id.asc())

    if device_id:
        med_q = med_q.filter(TelemetryRecord.device_id == device_id)
        raw_q = raw_q.filter(RawTelemetryRecord.device_id == device_id)
    if owner_user_id is not None:
        med_q = med_q.filter(TelemetryRecord.owner_user_id == owner_user_id)
        raw_q = raw_q.filter(RawTelemetryRecord.owner_user_id == owner_user_id)
    if session_id is not None:
        med_q = med_q.filter(TelemetryRecord.session_id == session_id)
        raw_q = raw_q.filter(RawTelemetryRecord.session_id == session_id)
    if field_only:
        med_q = med_q.filter(
            TelemetryRecord.is_field_soil.is_(True),
            TelemetryRecord.data_quality == "VALID",
        )
        raw_q = raw_q.filter(RawTelemetryRecord.is_field_soil.is_(True))
    elif test_only:
        med_q = med_q.filter(TelemetryRecord.is_field_soil.is_(False))
        raw_q = raw_q.filter(RawTelemetryRecord.is_field_soil.is_(False))

    start_utc = _normalize_utc(start_at)
    end_utc = _normalize_utc(end_at)
    if start_utc is not None:
        med_q = med_q.filter(TelemetryRecord.created_at >= start_utc)
        raw_q = raw_q.filter(RawTelemetryRecord.created_at >= start_utc)
    if end_utc is not None:
        med_q = med_q.filter(TelemetryRecord.created_at <= end_utc)
        raw_q = raw_q.filter(RawTelemetryRecord.created_at <= end_utc)

    wb = Workbook(write_only=True)
    buf = io.BytesIO()
    try:
        ws_med = wb.create_sheet(title="Du_lieu_trung_vi")
        med_rows = (
            [
                r.id,
                r.device_id,
                r.environment_label or "",
                r.raw_start_id,
                r.raw_end_id,
                r.sample_count,
                r.moisture,
                r.temperature,
                r.ec,
                r.ph,
                r.nitrogen,
                r.phosphorus,
                r.potassium,
                r.data_quality,
                r.is_field_soil,
                r.latitude,
                r.longitude,
                r.point_label or r.location_label or "",
                _iso_str(r.created_at),
            ]
            for r in med_q.limit(limit).yield_per(500)
        )
        _write_excel_sheet_streaming(ws_med, MEDIAN_XLSX_HEADERS, med_rows, MEDIAN_XLSX_WIDTHS)

        ws_raw = wb.create_sheet(title="Du_lieu_tho")
        raw_rows = (
            [
                r.id,
                r.device_id,
                r.environment_label or "",
                r.control_epoch,
                r.moisture,
                r.temperature,
                r.ec,
                r.ph,
                r.nitrogen,
                r.phosphorus,
                r.potassium,
                r.data_quality,
                r.median_record_id,
                _iso_str(r.created_at),
            ]
            for r in raw_q.limit(raw_limit).yield_per(500)
        )
        _write_excel_sheet_streaming(ws_raw, RAW_XLSX_HEADERS, raw_rows, RAW_XLSX_WIDTHS)

        wb.save(buf)
    finally:
        wb.close()

    buf.seek(0)
    scope_tag = "field" if field_only else ("test" if test_only else "all")
    filename = f"admin_soil_dataset_{device_id or 'fleet'}_{scope_tag}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
