from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import asc, desc, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import verify_device_api_key
from app.modules.farms.boundary_service import auto_rebuild_zone_boundary_if_unlocked
from app.modules.farms.models import Device, Zone
from app.modules.farms.seasons_service import resolve_season_id_for_timestamp
from app.modules.recommendations.service import run_and_persist_ai_evaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.quality import (
    ENVIRONMENT_DEFAULT_LABELS,
    apply_calibration,
    classify_telemetry_quality,
    resolve_is_field_soil,
)
from app.modules.telemetry.schemas import (
    DeviceControlCommand,
    DeviceControlState,
    Esp32HardwareControlResponse,
    PendingWifiCommandPayload,
    RawDeleteResponse,
    RawIngestionResponse,
    RawTelemetryCreate,
)
from app.modules.telemetry.session_models import MeasurementSession

DEFAULT_BATCH_SIZE = 10
DEFAULT_SAMPLE_INTERVAL_MS = 5000
DEFAULT_POLL_INTERVAL_MS = 2000
ONLINE_THRESHOLD_SECONDS = 15.0
LAST_SEEN_WRITE_THROTTLE_SECONDS = 5.0
LOCATION_STALE_SECONDS = 300.0
MAX_RAW_AGE_MS = 600_000
MAX_AUTO_GPS_ACCURACY_M = 25.0

_BUILTIN_DEFAULT_LABELS = set(ENVIRONMENT_DEFAULT_LABELS.values()) | {
    "Đất trồng thực tế",
    "Mẫu thử nghiệm",
    "Môi trường thử nghiệm",
}


def _normalize_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _normalize_coord_source(source: Optional[str]) -> str:
    src = (source or "").strip().lower()
    if src in {"manual_pin", "pin_point", "fixed_device"}:
        return "manual_pin"
    if src in {"web_gps", "gps_web"}:
        return "gps_web"
    return "gps_filtered"


def _get_active_batch_id(db: Session, device: Device) -> Optional[int]:
    if not device.is_measuring or device.owner_user_id is None:
        return None
    row = (
        db.query(SoilBatch.id)
        .filter(
            SoilBatch.device_id == device.device_id,
            SoilBatch.owner_user_id == device.owner_user_id,
            SoilBatch.control_epoch == int(device.control_epoch or 1),
            SoilBatch.sample_status == "COLLECTING",
        )
        .order_by(asc(SoilBatch.batch_seq))
        .first()
    )
    return int(row[0]) if row else None


def _count_valid_in_batch(db: Session, batch_id: int, unconsumed_only: bool = True) -> int:
    q = db.query(RawTelemetryRecord).filter(
        RawTelemetryRecord.batch_id == batch_id,
        RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
    )
    if unconsumed_only:
        q = q.filter(RawTelemetryRecord.median_record_id.is_(None))
    return int(q.count())


def _default_env_label(is_field_soil: bool, env_type: Optional[str]) -> str:
    if not is_field_soil and (not env_type or env_type == "field_production"):
        return "Mẫu thử nghiệm"
    if env_type and env_type in ENVIRONMENT_DEFAULT_LABELS:
        return ENVIRONMENT_DEFAULT_LABELS[env_type]
    return "Đất trồng thực tế" if is_field_soil else "Mẫu thử nghiệm"


def _median_optional(values: List[Optional[float]]) -> Optional[float]:
    non_null = [v for v in values if v is not None]
    if not non_null:
        return None
    return round(float(np.median(non_null)), 2)


def verify_hardware_device(
    db: Session,
    device_id: str,
    x_device_key: Optional[str] = None,
    lock_for_update: bool = False,
) -> Device:
    q = db.query(Device).filter(Device.device_id == device_id)
    if lock_for_update:
        q = q.with_for_update()
    device = q.first()

    if device is None:
        if settings.ENFORCE_DEVICE_KEY and not x_device_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Thiếu header X-Device-Key",
            )
        if settings.ENFORCE_DEVICE_KEY:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="X-Device-Key không hợp lệ",
            )
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Thiết bị '{device_id}' chưa được đăng ký trong hệ thống.",
        )

    if not device.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Thiết bị đang bị vô hiệu hóa.",
        )

    if bool(device.api_key_hash) or settings.ENFORCE_DEVICE_KEY:
        if not x_device_key:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Thiếu header X-Device-Key",
            )
        if not verify_device_api_key(device.api_key_hash, x_device_key):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="X-Device-Key không hợp lệ",
            )

    return device


def get_registered_device(
    db: Session,
    device_id: str,
    lock_for_update: bool = False,
) -> Device:
    q = db.query(Device).filter(Device.device_id == device_id)
    if lock_for_update:
        q = q.with_for_update()
    device = q.first()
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
    return device


def _serialize_control_state(
    device: Device,
    now: datetime,
    pending_wifi_command: Optional[Dict[str, Any]] = None,
    active_batch_id: Optional[int] = None,
) -> DeviceControlState:
    if not device.is_measuring:
        mode = "OFF"
    elif device.target_sample_count is not None:
        mode = "SINGLE_BATCH"
    else:
        mode = "CONTINUOUS"

    is_online = False
    if device.last_seen_at is not None:
        last_seen = device.last_seen_at
        if last_seen.tzinfo is None:
            last_seen = last_seen.replace(tzinfo=timezone.utc)
        is_online = abs((now - last_seen).total_seconds()) < ONLINE_THRESHOLD_SECONDS

    batch_size = (
        min(DEFAULT_BATCH_SIZE, device.target_sample_count)
        if device.target_sample_count is not None
        else DEFAULT_BATCH_SIZE
    )
    is_field = bool(device.is_field_soil)
    env_type = device.current_environment_type or "field_production"
    return DeviceControlState(
        device_id=device.device_id,
        is_measuring=bool(device.is_measuring),
        mode=mode,
        target_sample_count=device.target_sample_count,
        collected_in_batch=int(device.collected_in_batch or 0),
        batch_size=batch_size,
        sample_interval_ms=int(device.sample_interval_ms or DEFAULT_SAMPLE_INTERVAL_MS),
        poll_interval_ms=DEFAULT_POLL_INTERVAL_MS,
        control_epoch=int(device.control_epoch or 1),
        current_environment_type=env_type,
        current_environment_label=(
            device.current_environment_label or _default_env_label(is_field, env_type)
        ),
        is_field_soil=is_field,
        last_seen_at=device.last_seen_at,
        is_online=is_online,
        active_batch_id=active_batch_id,
        pending_wifi_command=(
            PendingWifiCommandPayload(**pending_wifi_command) if pending_wifi_command else None
        ),
    )


def get_device_control_state(
    db: Session,
    device_id: str,
    touch_last_seen: bool = True,
    x_device_key: Optional[str] = None,
) -> DeviceControlState:
    now = datetime.now(timezone.utc)
    if touch_last_seen:
        from app.modules.farms.wifi_service import claim_pending_wifi_command_for_device

        device = verify_hardware_device(
            db,
            device_id,
            x_device_key=x_device_key,
        )
        should_write_last_seen = False
        if device.last_seen_at is None:
            should_write_last_seen = True
        else:
            last_seen_utc = device.last_seen_at
            if last_seen_utc.tzinfo is None:
                last_seen_utc = last_seen_utc.replace(tzinfo=timezone.utc)
            if (now - last_seen_utc).total_seconds() >= LAST_SEEN_WRITE_THROTTLE_SECONDS:
                should_write_last_seen = True

        if should_write_last_seen:
            device.last_seen_at = now
            db.flush()

        if device.owner_user_id is None:
            if should_write_last_seen or db.dirty or db.new:
                db.commit()
                db.refresh(device)

            state = _serialize_control_state(
                device,
                now,
                pending_wifi_command=None,
                active_batch_id=None,
            )
            state.is_measuring = False
            state.mode = "OFF"
            state.active_batch_id = None
            state.pending_wifi_command = None
            state.is_online = True
            return state

        pending_wifi_command, wifi_mutated = claim_pending_wifi_command_for_device(db, device_id, now)

        if should_write_last_seen or wifi_mutated or db.dirty or db.new:
            db.commit()
            db.refresh(device)

        state = _serialize_control_state(
            device,
            now,
            pending_wifi_command=pending_wifi_command,
            active_batch_id=_get_active_batch_id(db, device),
        )
        state.is_online = True
        return state

    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        return DeviceControlState(
            device_id=device_id,
            is_measuring=False,
            mode="OFF",
            target_sample_count=None,
            collected_in_batch=0,
            batch_size=DEFAULT_BATCH_SIZE,
            sample_interval_ms=DEFAULT_SAMPLE_INTERVAL_MS,
            poll_interval_ms=DEFAULT_POLL_INTERVAL_MS,
            control_epoch=1,
            current_environment_type="field_production",
            current_environment_label=_default_env_label(True, "field_production"),
            is_field_soil=True,
            last_seen_at=None,
            is_online=False,
            active_batch_id=None,
            pending_wifi_command=None,
        )
    state = _serialize_control_state(
        device,
        now,
        pending_wifi_command=None,
        active_batch_id=_get_active_batch_id(db, device),
    )
    if device.owner_user_id is None:
        state.is_measuring = False
        state.mode = "OFF"
        state.active_batch_id = None
        state.pending_wifi_command = None
    return state


def get_hardware_control_state(
    db: Session,
    device_id: str,
    x_device_key: Optional[str] = None,
) -> Esp32HardwareControlResponse:
    """Trả về payload điều khiển tối thiểu cho mạch ESP32 (heartbeat=true), không lộ ngữ cảnh người dùng."""
    state = get_device_control_state(
        db=db,
        device_id=device_id,
        touch_last_seen=True,
        x_device_key=x_device_key,
    )
    return Esp32HardwareControlResponse(
        device_id=state.device_id,
        is_measuring=state.is_measuring,
        mode=state.mode,
        target_sample_count=state.target_sample_count if state.is_measuring else None,
        sample_interval_ms=state.sample_interval_ms,
        poll_interval_ms=state.poll_interval_ms,
        control_epoch=state.control_epoch,
        pending_wifi_command=state.pending_wifi_command,
    )


def apply_device_control_command(
    db: Session,
    device_id: str,
    cmd: DeviceControlCommand,
    enforce_field_only: bool = False,
) -> DeviceControlState:
    now = datetime.now(timezone.utc)
    if enforce_field_only:
        cmd.is_field_soil = True
        cmd.environment_type = "field_production"
        cmd.session_id = None

    # Thứ tự khóa cố định: Device (FOR UPDATE) trước, SoilBatch (FOR UPDATE) sau
    device = get_registered_device(db, device_id, lock_for_update=True)

    if cmd.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == cmd.zone_id).first()
        if not zone:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy khu vực (zone)")
        device.zone_id = cmd.zone_id

    if cmd.session_id is not None:
        sess = db.query(MeasurementSession).filter(MeasurementSession.id == cmd.session_id).first()
        if not sess or sess.owner_user_id not in (None, device.owner_user_id):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy phiên đo (session)")

    if cmd.sample_interval_ms is not None:
        device.sample_interval_ms = cmd.sample_interval_ms

    env_changed = False
    if cmd.environment_type is not None:
        device.current_environment_type = cmd.environment_type
        env_changed = True

    if cmd.is_field_soil is not None or cmd.environment_type is not None:
        resolved_field = resolve_is_field_soil(cmd.is_field_soil, cmd.environment_type)
        device.is_field_soil = resolved_field
        if cmd.environment_type is None and cmd.is_field_soil is not None:
            device.current_environment_type = "field_production" if resolved_field else "other_test"
        env_changed = True

    if cmd.environment_label is not None:
        cleaned = cmd.environment_label.strip()
        device.current_environment_label = cleaned or _default_env_label(
            bool(device.is_field_soil), device.current_environment_type
        )
    elif env_changed:
        cur_label = (device.current_environment_label or "").strip()
        if not cur_label or cur_label in _BUILTIN_DEFAULT_LABELS:
            device.current_environment_label = _default_env_label(
                bool(device.is_field_soil), device.current_environment_type
            )

    if cmd.action == "set_environment":
        db.commit()
        db.refresh(device)
        return _serialize_control_state(
            device,
            now,
            active_batch_id=_get_active_batch_id(db, device),
        )

    # Hủy mọi lô đang COLLECTING của epoch cũ trước khi mở epoch mới hoặc dừng đo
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
    for old_batch in old_collecting:
        old_batch.sample_status = "ABORTED"
        old_batch.updated_at = now

    # Mọi lệnh chuyển trạng thái đều tăng control_epoch để tách sạch lô cũ/mới
    device.control_epoch = int(device.control_epoch or 1) + 1
    device.collected_in_batch = 0

    if cmd.action == "start_continuous":
        device.is_measuring = True
        device.target_sample_count = None
    elif cmd.action == "start_batch":
        device.is_measuring = True
        device.target_sample_count = cmd.target_sample_count or DEFAULT_BATCH_SIZE
    else:  # stop
        device.is_measuring = False
        device.target_sample_count = None
        device.current_location = None

    active_batch_id: Optional[int] = None
    if cmd.action in ("start_batch", "start_continuous"):
        resolved_session_id = cmd.session_id
        if resolved_session_id is None and not enforce_field_only:
            active_session = (
                db.query(MeasurementSession)
                .filter(
                    MeasurementSession.device_id == device_id,
                    MeasurementSession.is_active.is_(True),
                )
                .first()
            )
            if active_session is not None and active_session.owner_user_id in (
                None,
                device.owner_user_id,
            ):
                resolved_session_id = active_session.id

        batch_zone_id = cmd.zone_id if cmd.zone_id is not None else device.zone_id
        batch_lat: Optional[float] = None
        batch_lon: Optional[float] = None
        batch_acc: Optional[float] = None
        batch_coord_source: Optional[str] = None

        if cmd.client_has_gps:
            device.current_location = None
            loc_status = "PENDING_GPS"
        elif cmd.latitude is not None and cmd.longitude is not None:
            raw_src = (cmd.location_source or "").strip().lower()
            is_ip = "ip" in raw_src
            is_manual = raw_src in {"manual_pin", "pin_point", "fixed_device"}
            acc_rejected = (
                cmd.location_accuracy_m is not None
                and cmd.location_accuracy_m > MAX_AUTO_GPS_ACCURACY_M
            )
            if is_ip or (not is_manual and acc_rejected):
                device.current_location = None
                loc_status = "UNLOCATED"
            else:
                # Tương thích ngược caller cũ truyền tọa độ hợp lệ trong POST /control
                device.current_location = {
                    "latitude": round(cmd.latitude, 7),
                    "longitude": round(cmd.longitude, 7),
                    "location_accuracy_m": cmd.location_accuracy_m,
                    "location_label": (cmd.location_label or "").strip() or None,
                    "location_source": (cmd.location_source or "").strip() or "auto_gps",
                    "zone_id": batch_zone_id,
                    "located_at": now.isoformat(),
                    "one_shot": (cmd.action == "start_batch"),
                }
                loc_status = "CONFIRMED"
                batch_lat = round(cmd.latitude, 7)
                batch_lon = round(cmd.longitude, 7)
                batch_acc = cmd.location_accuracy_m
                batch_coord_source = _normalize_coord_source(cmd.location_source)
        else:
            device.current_location = None
            loc_status = "UNLOCATED"

        resolved_batch_season_id = resolve_season_id_for_timestamp(
            db, batch_zone_id, now, owner_user_id=device.owner_user_id
        )
        new_batch = SoilBatch(
            device_id=device_id,
            owner_user_id=device.owner_user_id,
            control_epoch=device.control_epoch,
            batch_seq=0,
            mode="SINGLE_BATCH" if cmd.action == "start_batch" else "CONTINUOUS",
            zone_id=batch_zone_id,
            season_id=resolved_batch_season_id,
            session_id=resolved_session_id,
            sample_status="COLLECTING",
            location_status=loc_status,
            lat=batch_lat,
            lon=batch_lon,
            accuracy_m=batch_acc,
            coord_source=batch_coord_source,
        )
        db.add(new_batch)
        db.flush()
        active_batch_id = new_batch.id

    db.commit()
    db.refresh(device)
    return _serialize_control_state(device, now, active_batch_id=active_batch_id)


def _resolve_batch_quality(
    med_raw: Dict[str, Optional[float]],
    environment_type: Optional[str] = None,
) -> str:
    return classify_telemetry_quality(
        moisture=float(med_raw["moisture"] or 0.0),
        temperature=float(med_raw["temperature"] or 0.0),
        ec=float(med_raw["ec"] or 0.0),
        ph=float(med_raw["ph"] or 0.0),
        n=med_raw.get("nitrogen"),
        p=med_raw.get("phosphorus"),
        k=med_raw.get("potassium"),
        environment_type=environment_type,
    )


def _build_duplicate_response(
    db: Session,
    device: Device,
    existing: RawTelemetryRecord,
    fallback_batch: Optional[SoilBatch],
    raw_input_seq: Optional[int],
    effective_batch_size: int,
    target_epoch: int,
    current_epoch: int,
) -> Tuple[int, RawIngestionResponse]:
    existing_batch = (
        db.query(SoilBatch).filter(SoilBatch.id == existing.batch_id).first()
        if existing.batch_id is not None
        else fallback_batch
    )
    if existing_batch is not None:
        is_ready = existing_batch.sample_status == "READY"
        valid_count = _count_valid_in_batch(db, existing_batch.id, unconsumed_only=not is_ready)
        b_status = existing_batch.sample_status
        b_id = existing_batch.id
        b_seq = existing_batch.batch_seq
    else:
        valid_count = int(device.collected_in_batch or 0)
        b_status = "COLLECTING"
        b_id = None
        b_seq = None

    progress = valid_count if target_epoch == current_epoch else 0
    db.commit()
    return (
        status.HTTP_200_OK,
        RawIngestionResponse(
            status="duplicate",
            raw_record_id=existing.id,
            data_quality=existing.data_quality,
            is_field_soil=bool(existing.is_field_soil),
            environment_label=existing.environment_label,
            median_record_id=existing.median_record_id,
            raw_start_id=None,
            raw_end_id=None,
            batch_progress=progress,
            batch_size=effective_batch_size,
            should_measure=bool(device.is_measuring),
            sample_interval_ms=int(device.sample_interval_ms or DEFAULT_SAMPLE_INTERVAL_MS),
            control_epoch=current_epoch,
            accepted_seq=raw_input_seq,
            raw_count=valid_count,
            batch_status=b_status,
            batch_id=b_id,
            batch_seq=b_seq,
        ),
    )


def ingest_raw_sample(
    db: Session,
    payload: RawTelemetryCreate,
    background_tasks: BackgroundTasks,
    x_device_key: Optional[str] = None,
) -> Tuple[int, RawIngestionResponse]:
    """Lưu 1 mẫu thô từ ESP32 theo vòng đời SoilBatch, idempotent và trả lệnh Piggyback."""
    now = datetime.now(timezone.utc)
    # Thứ tự khóa cố định: Device (FOR UPDATE) trước, SoilBatch (FOR UPDATE) sau
    device = verify_hardware_device(
        db,
        payload.device_id,
        x_device_key=x_device_key,
        lock_for_update=True,
    )
    device.last_seen_at = now
    current_epoch = int(device.control_epoch or 1)
    sample_interval_ms = int(device.sample_interval_ms or DEFAULT_SAMPLE_INTERVAL_MS)
    raw_input_seq = payload.sample_seq

    if device.owner_user_id is None:
        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="unclaimed_ignored",
                raw_record_id=None,
                data_quality=None,
                is_field_soil=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=DEFAULT_BATCH_SIZE,
                should_measure=False,
                sample_interval_ms=sample_interval_ms,
                control_epoch=current_epoch,
                accepted_seq=raw_input_seq,
                raw_count=0,
                batch_status="IGNORED",
                batch_id=None,
                batch_seq=None,
            ),
        )

    # Chặn gói tin quá hạn > 10 phút từ ring buffer cũ -> trả 200 để ESP32 pop, 0 dòng ghi DB
    if payload.age_ms > MAX_RAW_AGE_MS:
        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="expired_ignored",
                raw_record_id=None,
                data_quality=None,
                is_field_soil=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=DEFAULT_BATCH_SIZE,
                should_measure=bool(device.is_measuring),
                sample_interval_ms=sample_interval_ms,
                control_epoch=current_epoch,
                accepted_seq=raw_input_seq,
                raw_count=0,
                batch_status="EXPIRED_IGNORED",
                batch_id=None,
                batch_seq=None,
            ),
        )

    # Tương thích ngược firmware cũ gửi sample_seq 0-based (không truyền field age_ms)
    is_legacy_seq = "age_ms" not in payload.model_fields_set
    effective_seq: Optional[int] = None
    if raw_input_seq is not None:
        if is_legacy_seq:
            effective_seq = raw_input_seq + 1
        else:
            if raw_input_seq < 1:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail="sample_seq phải >= 1",
                )
            effective_seq = raw_input_seq

    target_epoch = payload.control_epoch if payload.control_epoch is not None else current_epoch
    measured_at = (
        _normalize_utc(payload.timestamp)
        if payload.timestamp is not None
        else (now - timedelta(milliseconds=payload.age_ms))
    )

    # Case A: Lệch control_epoch -> KHÔNG bao giờ ghi mẫu mới (bảo vệ tuyệt đối khi chuyển chủ A -> B)
    if target_epoch != current_epoch:
        batch_old = (
            db.query(SoilBatch)
            .filter(
                SoilBatch.device_id == payload.device_id,
                SoilBatch.control_epoch == target_epoch,
            )
            .order_by(desc(SoilBatch.batch_seq))
            .first()
        )
        if (
            batch_old is not None
            and batch_old.owner_user_id == device.owner_user_id
            and batch_old.sample_status in {"READY", "ABORTED"}
        ):
            b_status = batch_old.sample_status
            b_id = batch_old.id
            b_seq = batch_old.batch_seq
        else:
            b_status = "IGNORED"
            b_id = None
            b_seq = None

        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="ignored_batch",
                raw_record_id=None,
                data_quality=None,
                is_field_soil=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=DEFAULT_BATCH_SIZE,
                should_measure=bool(device.is_measuring),
                sample_interval_ms=sample_interval_ms,
                control_epoch=current_epoch,
                accepted_seq=raw_input_seq,
                raw_count=0,
                batch_status=b_status,
                batch_id=b_id,
                batch_seq=b_seq,
            ),
        )

    # Case B: Thiết bị đang dừng đo (not device.is_measuring) -> KHÔNG bao giờ ghi mẫu mới
    if not device.is_measuring:
        latest_batch = (
            db.query(SoilBatch)
            .filter(
                SoilBatch.device_id == payload.device_id,
                SoilBatch.control_epoch == current_epoch,
            )
            .order_by(desc(SoilBatch.batch_seq))
            .with_for_update()
            .first()
        )
        same_owner_batch = (
            latest_batch is not None
            and latest_batch.owner_user_id == device.owner_user_id
        )
        # Chỉ phản hồi idempotent duplicate nếu gói retry thuộc đúng chủ hiện tại và lô vừa chốt READY
        if (
            effective_seq is not None
            and same_owner_batch
            and latest_batch.sample_status == "READY"
        ):
            existing = (
                db.query(RawTelemetryRecord)
                .filter(
                    RawTelemetryRecord.device_id == payload.device_id,
                    RawTelemetryRecord.control_epoch == current_epoch,
                    RawTelemetryRecord.sample_seq == effective_seq,
                )
                .first()
            )
            if existing is not None and existing.owner_user_id == device.owner_user_id:
                return _build_duplicate_response(
                    db=db,
                    device=device,
                    existing=existing,
                    fallback_batch=latest_batch,
                    raw_input_seq=raw_input_seq,
                    effective_batch_size=DEFAULT_BATCH_SIZE,
                    target_epoch=target_epoch,
                    current_epoch=current_epoch,
                )

        paused_batch_size = (
            min(DEFAULT_BATCH_SIZE, device.target_sample_count)
            if device.target_sample_count is not None
            else DEFAULT_BATCH_SIZE
        )
        if same_owner_batch and latest_batch.sample_status in {"READY", "ABORTED"}:
            b_status = latest_batch.sample_status
            b_id = latest_batch.id
            b_seq = latest_batch.batch_seq
        else:
            b_status = "IGNORED"
            b_id = None
            b_seq = None

        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="ignored_paused",
                raw_record_id=None,
                data_quality=None,
                is_field_soil=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=paused_batch_size,
                should_measure=False,
                sample_interval_ms=sample_interval_ms,
                control_epoch=current_epoch,
                accepted_seq=raw_input_seq,
                raw_count=0,
                batch_status=b_status,
                batch_id=b_id,
                batch_seq=b_seq,
            ),
        )

    # Thiết bị đang đo ở đúng current_epoch và đã có owner_user_id
    batch: Optional[SoilBatch] = None
    if device.target_sample_count is not None:
        if int(device.target_sample_count) <= DEFAULT_BATCH_SIZE:
            # SINGLE_BATCH chuẩn (<= 10 mẫu): ÉP CỨNG batch_seq = 0 (không chia theo sample_seq)
            batch = (
                db.query(SoilBatch)
                .filter(
                    SoilBatch.device_id == payload.device_id,
                    SoilBatch.control_epoch == target_epoch,
                    SoilBatch.batch_seq == 0,
                )
                .with_for_update()
                .first()
            )
            if batch is None:
                batch = SoilBatch(
                    device_id=payload.device_id,
                    owner_user_id=device.owner_user_id,
                    control_epoch=target_epoch,
                    batch_seq=0,
                    mode="SINGLE_BATCH",
                    zone_id=device.zone_id,
                    sample_status="COLLECTING",
                    location_status="UNLOCATED",
                )
                db.add(batch)
                db.flush()
        else:
            # Tương thích ngược SINGLE_BATCH đặt target_sample_count > 10 (vd 15 mẫu -> lô 0: 10, lô 1: 5)
            batch = (
                db.query(SoilBatch)
                .filter(
                    SoilBatch.device_id == payload.device_id,
                    SoilBatch.control_epoch == target_epoch,
                    SoilBatch.sample_status == "COLLECTING",
                )
                .order_by(asc(SoilBatch.batch_seq))
                .with_for_update()
                .first()
            )
            if batch is None:
                if effective_seq is not None:
                    existing = (
                        db.query(RawTelemetryRecord)
                        .filter(
                            RawTelemetryRecord.device_id == payload.device_id,
                            RawTelemetryRecord.control_epoch == target_epoch,
                            RawTelemetryRecord.sample_seq == effective_seq,
                        )
                        .first()
                    )
                    if existing is not None and existing.owner_user_id == device.owner_user_id:
                        return _build_duplicate_response(
                            db=db,
                            device=device,
                            existing=existing,
                            fallback_batch=None,
                            raw_input_seq=raw_input_seq,
                            effective_batch_size=DEFAULT_BATCH_SIZE,
                            target_epoch=target_epoch,
                            current_epoch=current_epoch,
                        )

                latest = (
                    db.query(SoilBatch)
                    .filter(
                        SoilBatch.device_id == payload.device_id,
                        SoilBatch.control_epoch == target_epoch,
                    )
                    .order_by(desc(SoilBatch.batch_seq))
                    .with_for_update()
                    .first()
                )
                next_seq = (latest.batch_seq + 1) if latest is not None else 0
                inherited_sess = (
                    latest.session_id
                    if (latest is not None and latest.owner_user_id == device.owner_user_id)
                    else None
                )
                batch = SoilBatch(
                    device_id=payload.device_id,
                    owner_user_id=device.owner_user_id,
                    control_epoch=target_epoch,
                    batch_seq=next_seq,
                    mode="SINGLE_BATCH",
                    zone_id=device.zone_id,
                    session_id=inherited_sess,
                    sample_status="COLLECTING",
                    location_status="UNLOCATED",
                )
                db.add(batch)
                db.flush()
    else:
        # CONTINUOUS: gán vào lô COLLECTING hiện hành; chỉ mở batch_seq + 1 sau khi đủ 10 mẫu hợp lệ
        batch = (
            db.query(SoilBatch)
            .filter(
                SoilBatch.device_id == payload.device_id,
                SoilBatch.control_epoch == target_epoch,
                SoilBatch.sample_status == "COLLECTING",
            )
            .order_by(asc(SoilBatch.batch_seq))
            .with_for_update()
            .first()
        )
        if batch is None:
            # Chống tạo SoilBatch(batch_seq + 1) rỗng khi ESP32 retry gói trùng sample_seq vừa chốt lô trước
            if effective_seq is not None:
                existing = (
                    db.query(RawTelemetryRecord)
                    .filter(
                        RawTelemetryRecord.device_id == payload.device_id,
                        RawTelemetryRecord.control_epoch == target_epoch,
                        RawTelemetryRecord.sample_seq == effective_seq,
                    )
                    .first()
                )
                if existing is not None and existing.owner_user_id == device.owner_user_id:
                    return _build_duplicate_response(
                        db=db,
                        device=device,
                        existing=existing,
                        fallback_batch=None,
                        raw_input_seq=raw_input_seq,
                        effective_batch_size=DEFAULT_BATCH_SIZE,
                        target_epoch=target_epoch,
                        current_epoch=current_epoch,
                    )

            latest = (
                db.query(SoilBatch)
                .filter(
                    SoilBatch.device_id == payload.device_id,
                    SoilBatch.control_epoch == target_epoch,
                )
                .order_by(desc(SoilBatch.batch_seq))
                .with_for_update()
                .first()
            )
            next_seq = (latest.batch_seq + 1) if latest is not None else 0

            inherited_loc_status = "UNLOCATED"
            inherited_lat: Optional[float] = None
            inherited_lon: Optional[float] = None
            inherited_acc: Optional[float] = None
            inherited_src: Optional[str] = None
            inherited_zone = device.zone_id
            inherited_session: Optional[int] = None

            if next_seq > 0:
                batch0 = (
                    db.query(SoilBatch)
                    .filter(
                        SoilBatch.device_id == payload.device_id,
                        SoilBatch.owner_user_id == device.owner_user_id,
                        SoilBatch.control_epoch == target_epoch,
                        SoilBatch.batch_seq == 0,
                    )
                    .first()
                )
                if batch0 is not None:
                    if batch0.zone_id is not None:
                        inherited_zone = batch0.zone_id
                    inherited_session = batch0.session_id
                    if (
                        batch0.location_status == "CONFIRMED"
                        and batch0.lat is not None
                        and batch0.lon is not None
                    ):
                        inherited_loc_status = "CONFIRMED"
                        inherited_lat = batch0.lat
                        inherited_lon = batch0.lon
                        inherited_acc = batch0.accuracy_m
                        inherited_src = batch0.coord_source

            inherited_season_id = resolve_season_id_for_timestamp(
                db, inherited_zone, now, owner_user_id=device.owner_user_id
            )
            batch = SoilBatch(
                device_id=payload.device_id,
                owner_user_id=device.owner_user_id,
                control_epoch=target_epoch,
                batch_seq=next_seq,
                mode="CONTINUOUS",
                zone_id=inherited_zone,
                season_id=inherited_season_id,
                session_id=inherited_session,
                sample_status="COLLECTING",
                location_status=inherited_loc_status,
                lat=inherited_lat,
                lon=inherited_lon,
                accuracy_m=inherited_acc,
                coord_source=inherited_src,
            )
            db.add(batch)
            db.flush()

    if batch.owner_user_id is None:
        batch.owner_user_id = device.owner_user_id
    elif batch.owner_user_id != device.owner_user_id:
        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="ignored_batch",
                raw_record_id=None,
                data_quality=None,
                is_field_soil=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=DEFAULT_BATCH_SIZE,
                should_measure=bool(device.is_measuring),
                sample_interval_ms=sample_interval_ms,
                control_epoch=current_epoch,
                accepted_seq=raw_input_seq,
                raw_count=0,
                batch_status="IGNORED",
                batch_id=None,
                batch_seq=None,
            ),
        )

    if batch.sample_status != "COLLECTING":
        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="ignored_batch",
                raw_record_id=None,
                data_quality=None,
                is_field_soil=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=DEFAULT_BATCH_SIZE,
                should_measure=bool(device.is_measuring),
                sample_interval_ms=sample_interval_ms,
                control_epoch=current_epoch,
                accepted_seq=raw_input_seq,
                raw_count=0,
                batch_status=batch.sample_status,
                batch_id=batch.id,
                batch_seq=batch.batch_seq,
            ),
        )

    if (
        batch.mode == "SINGLE_BATCH"
        and target_epoch == current_epoch
        and device.target_sample_count is not None
    ):
        already_consumed = (
            db.query(RawTelemetryRecord)
            .filter(
                RawTelemetryRecord.device_id == payload.device_id,
                RawTelemetryRecord.control_epoch == target_epoch,
                RawTelemetryRecord.median_record_id.is_not(None),
                RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
            )
            .count()
        )
        remaining_target = max(1, int(device.target_sample_count) - already_consumed)
        effective_batch_size = min(DEFAULT_BATCH_SIZE, remaining_target)
    else:
        effective_batch_size = DEFAULT_BATCH_SIZE

    active_session = (
        db.query(MeasurementSession)
        .filter(MeasurementSession.device_id == payload.device_id, MeasurementSession.is_active.is_(True))
        .first()
    )
    if active_session is not None and active_session.owner_user_id not in (
        None,
        device.owner_user_id,
    ):
        active_session = None
    if payload.is_field_soil is not None:
        effective_is_field_soil = bool(payload.is_field_soil)
    elif active_session is not None:
        effective_is_field_soil = bool(active_session.is_field_soil)
    else:
        effective_is_field_soil = bool(device.is_field_soil)

    env_type = (
        active_session.environment_type
        if active_session
        else (device.current_environment_type or "field_production")
    )
    env_label = (
        (payload.environment_label or "").strip()
        or (active_session.session_name.strip() if active_session and active_session.session_name else "")
        or (device.current_environment_label or "").strip()
        or ("Đất trồng thực tế" if effective_is_field_soil else "Mẫu thử nghiệm")
    )

    raw_dict = {
        "moisture": round(payload.moisture, 2),
        "temperature": round(payload.temperature, 2),
        "ec": round(payload.ec, 2),
        "ph": round(payload.ph, 2),
        "nitrogen": round(payload.nitrogen, 2) if payload.nitrogen is not None else None,
        "phosphorus": round(payload.phosphorus, 2) if payload.phosphorus is not None else None,
        "potassium": round(payload.potassium, 2) if payload.potassium is not None else None,
    }
    data_quality = classify_telemetry_quality(
        moisture=raw_dict["moisture"],
        temperature=raw_dict["temperature"],
        ec=raw_dict["ec"],
        ph=raw_dict["ph"],
        n=raw_dict["nitrogen"],
        p=raw_dict["phosphorus"],
        k=raw_dict["potassium"],
        environment_type=env_type,
    )

    resolved_session_id = (
        batch.session_id
        if batch.session_id is not None
        else (active_session.id if active_session is not None else None)
    )
    created_at_val = measured_at if payload.timestamp is not None else now

    insert_values = {
        "device_id": payload.device_id,
        "owner_user_id": device.owner_user_id,
        "session_id": resolved_session_id,
        "batch_id": batch.id,
        "control_epoch": target_epoch,
        "batch_seq": batch.batch_seq,
        "moisture": raw_dict["moisture"],
        "temperature": raw_dict["temperature"],
        "ec": raw_dict["ec"],
        "ph": raw_dict["ph"],
        "nitrogen": raw_dict["nitrogen"],
        "phosphorus": raw_dict["phosphorus"],
        "potassium": raw_dict["potassium"],
        "data_quality": data_quality,
        "is_field_soil": effective_is_field_soil,
        "sample_seq": effective_seq,
        "environment_label": env_label,
        "median_record_id": None,
        "measured_at": measured_at,
        "received_at": now,
        "created_at": created_at_val,
    }

    # Chống ghi trùng gói tin idempotent bằng ON CONFLICT DO NOTHING
    if effective_seq is not None:
        stmt = (
            pg_insert(RawTelemetryRecord)
            .values(**insert_values)
            .on_conflict_do_nothing(
                index_elements=["device_id", "control_epoch", "sample_seq"],
                index_where=text("sample_seq IS NOT NULL"),
            )
            .returning(RawTelemetryRecord.id)
        )
        raw_row_id = db.execute(stmt).scalar_one_or_none()
        if raw_row_id is None:
            existing = (
                db.query(RawTelemetryRecord)
                .filter(
                    RawTelemetryRecord.device_id == payload.device_id,
                    RawTelemetryRecord.control_epoch == target_epoch,
                    RawTelemetryRecord.sample_seq == effective_seq,
                )
                .first()
            )
            if existing is not None:
                return _build_duplicate_response(
                    db=db,
                    device=device,
                    existing=existing,
                    fallback_batch=batch,
                    raw_input_seq=raw_input_seq,
                    effective_batch_size=effective_batch_size,
                    target_epoch=target_epoch,
                    current_epoch=current_epoch,
                )
    else:
        raw_row = RawTelemetryRecord(**insert_values)
        db.add(raw_row)
        db.flush()
        raw_row_id = raw_row.id

    median_record_id: Optional[int] = None
    raw_start_id: Optional[int] = None
    raw_end_id: Optional[int] = None
    ai_trigger_record_id: Optional[int] = None
    batch_just_completed = False
    auto_boundary_rebuilt = False

    unconsumed = (
        db.query(RawTelemetryRecord)
        .filter(
            RawTelemetryRecord.batch_id == batch.id,
            RawTelemetryRecord.median_record_id.is_(None),
            RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
        )
        .order_by(asc(RawTelemetryRecord.measured_at), asc(RawTelemetryRecord.id))
        .all()
    )
    remaining_unconsumed = len(unconsumed)
    raw_count_out = remaining_unconsumed
    progress_out = remaining_unconsumed

    # Chỉ bỏ qua HARDWARE_ERROR khỏi bộ đếm & phép tính trung vị (nhưng vẫn giữ dòng thô để debug)
    if data_quality != "HARDWARE_ERROR":
        if len(unconsumed) >= effective_batch_size:
            batch_rows = unconsumed[:effective_batch_size]
            med_raw = {
                "moisture": round(float(np.median([r.moisture for r in batch_rows])), 2),
                "temperature": round(float(np.median([r.temperature for r in batch_rows])), 2),
                "ec": round(float(np.median([r.ec for r in batch_rows])), 2),
                "ph": round(float(np.median([r.ph for r in batch_rows])), 2),
                "nitrogen": _median_optional([r.nitrogen for r in batch_rows]),
                "phosphorus": _median_optional([r.phosphorus for r in batch_rows]),
                "potassium": _median_optional([r.potassium for r in batch_rows]),
            }
            batch_quality = _resolve_batch_quality(med_raw, environment_type=env_type)
            batch_is_field_soil = all(bool(r.is_field_soil) for r in batch_rows)
            calibrated = apply_calibration(med_raw, device.calibration_config)

            row_times = [_normalize_utc(r.measured_at or r.created_at) for r in batch_rows]
            started_at = min(row_times)
            completed_at = max(row_times)

            lat: Optional[float] = None
            lon: Optional[float] = None
            loc_acc: Optional[float] = None
            loc_source: Optional[str] = None
            loc_label: Optional[str] = None
            loc_at: Optional[datetime] = None
            is_pinned_point = False
            rec_zone_id = batch.zone_id if batch.zone_id is not None else device.zone_id

            if device.deployment_mode == "FIXED" and device.latitude is not None and device.longitude is not None:
                lat = device.latitude
                lon = device.longitude
                loc_source = "fixed_device"
                loc_label = device.name
                loc_at = now
                is_pinned_point = False
                rec_zone_id = device.zone_id
            elif (
                isinstance(device.current_location, dict)
                and batch.location_status not in {"PENDING_GPS", "DRAFT"}
                and (batch.batch_seq == 0 or batch.location_status == "CONFIRMED")
            ):
                cur = device.current_location
                if cur.get("latitude") is not None and cur.get("longitude") is not None:
                    parsed_loc_at: Optional[datetime] = None
                    raw_loc_at = cur.get("located_at")
                    if raw_loc_at:
                        try:
                            parsed_loc_at = datetime.fromisoformat(str(raw_loc_at).replace("Z", "+00:00"))
                            if parsed_loc_at.tzinfo is None:
                                parsed_loc_at = parsed_loc_at.replace(tzinfo=timezone.utc)
                        except (TypeError, ValueError):
                            parsed_loc_at = None

                    is_fresh = False
                    if parsed_loc_at is not None:
                        age_sec = (now - parsed_loc_at).total_seconds()
                        is_fresh = -30.0 <= age_sec <= LOCATION_STALE_SECONDS

                    if is_fresh:
                        lat = round(float(cur["latitude"]), 7)
                        lon = round(float(cur["longitude"]), 7)
                        loc_acc = cur.get("location_accuracy_m")
                        loc_source = cur.get("location_source") or "auto_gps"
                        loc_label = cur.get("location_label") or env_label
                        loc_at = parsed_loc_at
                        is_pinned_point = True
                        rec_zone_id = cur.get("zone_id") if cur.get("zone_id") is not None else rec_zone_id
                        # Đồng bộ tọa độ đã chốt trên SoilBatch khi dùng luồng legacy checkin/control
                        batch.lat = lat
                        batch.lon = lon
                        batch.accuracy_m = loc_acc
                        batch.coord_source = _normalize_coord_source(loc_source)
                        batch.location_status = "CONFIRMED"
                        if cur.get("one_shot", True):
                            device.current_location = None
                    else:
                        device.current_location = None
                        batch.lat = None
                        batch.lon = None
                        batch.accuracy_m = None
                        batch.coord_source = None
                        batch.location_status = "UNLOCATED"
            elif batch.location_status == "CONFIRMED" and batch.lat is not None and batch.lon is not None:
                lat = round(float(batch.lat), 7)
                lon = round(float(batch.lon), 7)
                loc_acc = batch.accuracy_m
                loc_source = batch.coord_source or "gps_filtered"
                loc_label = env_label
                loc_at = now
                is_pinned_point = True

            raw_start_id = min(r.id for r in batch_rows)
            raw_end_id = max(r.id for r in batch_rows)

            resolved_rec_season_id = (
                batch.season_id
                if batch.season_id is not None
                else resolve_season_id_for_timestamp(
                    db, rec_zone_id, completed_at, owner_user_id=device.owner_user_id
                )
            )
            if batch.season_id is None and resolved_rec_season_id is not None:
                batch.season_id = resolved_rec_season_id

            median_rec = TelemetryRecord(
                device_id=payload.device_id,
                owner_user_id=device.owner_user_id,
                session_id=resolved_session_id,
                zone_id=rec_zone_id,
                season_id=resolved_rec_season_id,
                moisture=med_raw["moisture"],
                temperature=med_raw["temperature"],
                ec=med_raw["ec"],
                ph=med_raw["ph"],
                nitrogen=med_raw["nitrogen"],
                phosphorus=med_raw["phosphorus"],
                potassium=med_raw["potassium"],
                calibrated_data=calibrated,
                data_quality=batch_quality,
                is_field_soil=batch_is_field_soil,
                latitude=lat,
                longitude=lon,
                gps_accuracy_m=loc_acc,
                location_accuracy_m=loc_acc,
                is_pinned_point=is_pinned_point,
                location_source=loc_source,
                location_label=loc_label[:100] if loc_label else None,
                point_label=loc_label[:60] if loc_label else None,
                located_at=loc_at,
                sample_count=len(batch_rows),
                raw_start_id=raw_start_id,
                raw_end_id=raw_end_id,
                environment_label=env_label,
            )
            db.add(median_rec)
            db.flush()

            batch.telemetry_record_id = median_rec.id
            batch.started_at = started_at
            batch.completed_at = completed_at
            batch.sample_status = "READY"
            batch.updated_at = now

            if (
                median_rec.latitude is not None
                and median_rec.longitude is not None
                and median_rec.zone_id is not None
                and batch_is_field_soil
                and batch_quality != "HARDWARE_ERROR"
            ):
                auto_boundary_rebuilt = auto_rebuild_zone_boundary_if_unlocked(db, median_rec.zone_id)

            for row in batch_rows:
                row.median_record_id = median_rec.id

            median_record_id = median_rec.id
            batch_just_completed = True
            remaining_unconsumed = len(unconsumed) - len(batch_rows)
            raw_count_out = len(batch_rows)

            # Chạy AI nền kể cả khi batch chưa có tọa độ (UNLOCATED / PENDING_GPS / DRAFT)
            if batch_quality == "VALID" and batch_is_field_soil:
                ai_trigger_record_id = median_rec.id

        if target_epoch == current_epoch:
            device.collected_in_batch = remaining_unconsumed
        progress_out = effective_batch_size if batch_just_completed else remaining_unconsumed

        # Chỉ hạ device.is_measuring khi SINGLE_BATCH hoàn thành đúng current_epoch
        if (
            batch.mode == "SINGLE_BATCH"
            and target_epoch == current_epoch
            and device.target_sample_count is not None
        ):
            total_valid_in_epoch = (
                db.query(RawTelemetryRecord)
                .filter(
                    RawTelemetryRecord.device_id == payload.device_id,
                    RawTelemetryRecord.control_epoch == current_epoch,
                    RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
                )
                .count()
            )
            if total_valid_in_epoch >= device.target_sample_count:
                device.is_measuring = False
                device.target_sample_count = None
                device.collected_in_batch = 0
                device.current_location = None

    db.commit()

    if ai_trigger_record_id is not None:
        background_tasks.add_task(
            run_and_persist_ai_evaluation,
            ai_trigger_record_id,
            payload.device_id,
            db.get_bind(),
            device.owner_user_id,
        )

    return (
        status.HTTP_201_CREATED,
        RawIngestionResponse(
            status="recorded",
            raw_record_id=raw_row_id,
            data_quality=data_quality,
            is_field_soil=effective_is_field_soil,
            environment_label=env_label,
            median_record_id=median_record_id,
            raw_start_id=raw_start_id,
            raw_end_id=raw_end_id,
            batch_progress=progress_out,
            batch_size=effective_batch_size,
            should_measure=bool(device.is_measuring),
            sample_interval_ms=sample_interval_ms,
            control_epoch=int(device.control_epoch or 1),
            auto_boundary_rebuilt=auto_boundary_rebuilt,
            accepted_seq=raw_input_seq,
            raw_count=raw_count_out,
            batch_status=batch.sample_status,
            batch_id=batch.id,
            batch_seq=batch.batch_seq,
        ),
    )


def delete_single_raw_record(
    db: Session,
    raw_id: int,
    owner_user_id: Optional[int] = None,
) -> RawDeleteResponse:
    """Xóa 1 dòng dữ liệu đo thô của đúng chủ sở hữu. Giữ nguyên bản ghi Trung vị nếu dòng đã chốt."""
    row = db.query(RawTelemetryRecord).filter(RawTelemetryRecord.id == raw_id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Không tìm thấy bản ghi thô #{raw_id}")
    if owner_user_id is not None and row.owner_user_id != owner_user_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền xóa bản ghi dữ liệu thô này.",
        )

    device = (
        db.query(Device)
        .filter(Device.device_id == row.device_id)
        .with_for_update()
        .first()
    )
    db.delete(row)
    db.flush()

    remaining = 0
    if device is not None and (owner_user_id is None or device.owner_user_id == owner_user_id):
        rem_q = db.query(RawTelemetryRecord).filter(
            RawTelemetryRecord.device_id == device.device_id,
            RawTelemetryRecord.control_epoch == int(device.control_epoch or 1),
            RawTelemetryRecord.median_record_id.is_(None),
            RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
        )
        if owner_user_id is not None:
            rem_q = rem_q.filter(RawTelemetryRecord.owner_user_id == owner_user_id)
        remaining = rem_q.count()
        device.collected_in_batch = remaining

    db.commit()
    return RawDeleteResponse(deleted_count=1, remaining_in_batch=remaining, scope="single")


def delete_raw_records_bulk(
    db: Session,
    device_id: Optional[str] = None,
    scope: str = "unconsumed",
    owner_user_id: Optional[int] = None,
) -> RawDeleteResponse:
    """Xóa hàng loạt cột thô theo chủ sở hữu: 'unconsumed' (đang gom dở) hoặc 'all' (toàn bộ cột thô)."""
    if scope not in {"unconsumed", "all"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="scope phải là 'unconsumed' hoặc 'all'")

    dev_q = db.query(Device)
    if owner_user_id is not None:
        dev_q = dev_q.filter(Device.owner_user_id == owner_user_id)
    if device_id:
        dev_q = dev_q.filter(Device.device_id == device_id)
    locked_devices = dev_q.order_by(asc(Device.id)).with_for_update().all()

    query = db.query(RawTelemetryRecord)
    if owner_user_id is not None:
        query = query.filter(RawTelemetryRecord.owner_user_id == owner_user_id)
    if device_id:
        query = query.filter(RawTelemetryRecord.device_id == device_id)
    if scope == "unconsumed":
        query = query.filter(RawTelemetryRecord.median_record_id.is_(None))

    deleted_count = query.delete(synchronize_session=False)

    for dev in locked_devices:
        dev.collected_in_batch = 0

    db.commit()
    return RawDeleteResponse(deleted_count=int(deleted_count), remaining_in_batch=0, scope=scope)
