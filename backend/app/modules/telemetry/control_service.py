from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import asc
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import verify_device_api_key
from app.modules.farms.boundary_service import auto_rebuild_zone_boundary_if_unlocked
from app.modules.farms.models import Device, Zone
from app.modules.recommendations.service import run_and_persist_ai_evaluation
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from app.modules.telemetry.quality import (
    ENVIRONMENT_DEFAULT_LABELS,
    apply_calibration,
    classify_telemetry_quality,
    resolve_is_field_soil,
)
from app.modules.telemetry.schemas import (
    DeviceControlCommand,
    DeviceControlState,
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

_BUILTIN_DEFAULT_LABELS = set(ENVIRONMENT_DEFAULT_LABELS.values()) | {
    "Đất trồng thực tế",
    "Mẫu thử nghiệm",
    "Môi trường thử nghiệm",
}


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


def _ensure_device(
    db: Session,
    device_id: str,
    x_device_key: Optional[str] = None,
    enforce_key: bool = False,
    lock_for_update: bool = False,
) -> Device:
    q = db.query(Device).filter(Device.device_id == device_id)
    if lock_for_update:
        q = q.with_for_update()
    device = q.first()

    if enforce_key and settings.ENFORCE_DEVICE_KEY:
        if not x_device_key:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Thiếu header X-Device-Key")
        if not device or not device.is_active or not verify_device_api_key(device.api_key_hash, x_device_key):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="X-Device-Key không hợp lệ")
    elif not device:
        new_device = Device(
            device_id=device_id,
            name=device_id,
            calibration_config={},
            is_measuring=False,
            target_sample_count=None,
            collected_in_batch=0,
            control_epoch=1,
            sample_interval_ms=DEFAULT_SAMPLE_INTERVAL_MS,
            is_field_soil=True,
        )
        try:
            with db.begin_nested():
                db.add(new_device)
                db.flush()
            device = new_device
        except IntegrityError:
            # Một request đồng thời vừa tạo cùng device_id -> truy vấn lại với khóa hàng
            retry_q = db.query(Device).filter(Device.device_id == device_id)
            if lock_for_update:
                retry_q = retry_q.with_for_update()
            device = retry_q.first()
            if device is None:
                raise
    return device


def _serialize_control_state(
    device: Device,
    now: datetime,
    pending_wifi_command: Optional[Dict[str, Any]] = None,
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

        device = _ensure_device(
            db,
            device_id,
            x_device_key=x_device_key,
            enforce_key=True,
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

        pending_wifi_command, wifi_mutated = claim_pending_wifi_command_for_device(db, device_id, now)

        if should_write_last_seen or wifi_mutated or db.dirty or db.new:
            db.commit()
            db.refresh(device)

        state = _serialize_control_state(device, now, pending_wifi_command=pending_wifi_command)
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
            pending_wifi_command=None,
        )
    return _serialize_control_state(device, now, pending_wifi_command=None)


def apply_device_control_command(
    db: Session,
    device_id: str,
    cmd: DeviceControlCommand,
) -> DeviceControlState:
    now = datetime.now(timezone.utc)
    device = _ensure_device(db, device_id, lock_for_update=True)

    if cmd.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == cmd.zone_id).first()
        if not zone:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy khu vực (zone)")
        device.zone_id = cmd.zone_id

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
        return _serialize_control_state(device, now)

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

    if cmd.action in ("start_batch", "start_continuous"):
        if cmd.latitude is not None and cmd.longitude is not None:
            device.current_location = {
                "latitude": round(cmd.latitude, 7),
                "longitude": round(cmd.longitude, 7),
                "location_accuracy_m": cmd.location_accuracy_m,
                "location_label": (cmd.location_label or "").strip() or None,
                "location_source": (cmd.location_source or "").strip() or "auto_gps",
                "zone_id": cmd.zone_id if cmd.zone_id is not None else device.zone_id,
                "located_at": now.isoformat(),
                "one_shot": (cmd.action == "start_batch"),
            }
        else:
            device.current_location = None

    db.commit()
    db.refresh(device)
    return _serialize_control_state(device, now)


def _resolve_batch_quality(rows: List[RawTelemetryRecord]) -> str:
    qualities = [r.data_quality for r in rows]
    if all(q == "VALID" for q in qualities):
        return "VALID"
    if "AIR_IDLE" in qualities:
        return "AIR_IDLE"
    return "OUTLIER"


def ingest_raw_sample(
    db: Session,
    payload: RawTelemetryCreate,
    background_tasks: BackgroundTasks,
    x_device_key: Optional[str] = None,
) -> Tuple[int, RawIngestionResponse]:
    """Lưu 1 mẫu thô từ ESP32, tự gom trung vị mỗi 10 mẫu và trả lệnh Piggyback."""
    now = datetime.now(timezone.utc)
    device = _ensure_device(
        db,
        payload.device_id,
        x_device_key=x_device_key,
        enforce_key=True,
        lock_for_update=True,
    )
    device.last_seen_at = now
    current_epoch = int(device.control_epoch or 1)

    # Cổng chặn phía server: nếu đang TẮT, bỏ qua gói tin trễ, 0 dòng ghi vào DB
    if not device.is_measuring:
        paused_batch_size = (
            min(DEFAULT_BATCH_SIZE, device.target_sample_count)
            if device.target_sample_count is not None
            else DEFAULT_BATCH_SIZE
        )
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
                sample_interval_ms=int(device.sample_interval_ms or DEFAULT_SAMPLE_INTERVAL_MS),
                control_epoch=current_epoch,
            ),
        )

    if device.target_sample_count is not None:
        already_consumed = (
            db.query(RawTelemetryRecord)
            .filter(
                RawTelemetryRecord.device_id == payload.device_id,
                RawTelemetryRecord.control_epoch == current_epoch,
                RawTelemetryRecord.median_record_id.is_not(None),
                RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
            )
            .count()
        )
        remaining_target = max(1, int(device.target_sample_count) - already_consumed)
        effective_batch_size = min(DEFAULT_BATCH_SIZE, remaining_target)
    else:
        effective_batch_size = DEFAULT_BATCH_SIZE

    # Chống ghi trùng gói tin khi ESP32 retry cùng (device_id, control_epoch, sample_seq)
    if payload.sample_seq is not None:
        existing = (
            db.query(RawTelemetryRecord)
            .filter(
                RawTelemetryRecord.device_id == payload.device_id,
                RawTelemetryRecord.control_epoch == current_epoch,
                RawTelemetryRecord.sample_seq == payload.sample_seq,
            )
            .first()
        )
        if existing is not None:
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
                    batch_progress=int(device.collected_in_batch or 0),
                    batch_size=effective_batch_size,
                    should_measure=bool(device.is_measuring),
                    sample_interval_ms=int(device.sample_interval_ms or DEFAULT_SAMPLE_INTERVAL_MS),
                    control_epoch=current_epoch,
                ),
            )

    active_session = (
        db.query(MeasurementSession)
        .filter(MeasurementSession.device_id == payload.device_id, MeasurementSession.is_active.is_(True))
        .first()
    )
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

    raw_row = RawTelemetryRecord(
        device_id=payload.device_id,
        session_id=active_session.id if active_session else None,
        control_epoch=current_epoch,
        moisture=raw_dict["moisture"],
        temperature=raw_dict["temperature"],
        ec=raw_dict["ec"],
        ph=raw_dict["ph"],
        nitrogen=raw_dict["nitrogen"],
        phosphorus=raw_dict["phosphorus"],
        potassium=raw_dict["potassium"],
        data_quality=data_quality,
        is_field_soil=effective_is_field_soil,
        sample_seq=payload.sample_seq,
        environment_label=env_label,
        median_record_id=None,
    )
    if payload.timestamp is not None:
        ts = payload.timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        raw_row.created_at = ts

    db.add(raw_row)
    db.flush()

    median_record_id: Optional[int] = None
    raw_start_id: Optional[int] = None
    raw_end_id: Optional[int] = None
    ai_trigger_record_id: Optional[int] = None
    batch_just_completed = False
    auto_boundary_rebuilt = False
    progress_out = int(device.collected_in_batch or 0)

    # Chỉ bỏ qua HARDWARE_ERROR khỏi bộ đếm & phép tính trung vị (nhưng vẫn giữ dòng thô để debug)
    if data_quality != "HARDWARE_ERROR":
        unconsumed = (
            db.query(RawTelemetryRecord)
            .filter(
                RawTelemetryRecord.device_id == payload.device_id,
                RawTelemetryRecord.control_epoch == current_epoch,
                RawTelemetryRecord.median_record_id.is_(None),
                RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
            )
            .order_by(asc(RawTelemetryRecord.id))
            .all()
        )

        remaining_unconsumed = len(unconsumed)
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
            batch_quality = _resolve_batch_quality(batch_rows)
            batch_is_field_soil = all(bool(r.is_field_soil) for r in batch_rows)
            calibrated = apply_calibration(med_raw, device.calibration_config)

            lat = None
            lon = None
            loc_acc = None
            loc_source = None
            loc_label = None
            loc_at = None
            is_pinned_point = False
            rec_zone_id = device.zone_id

            if device.deployment_mode == "FIXED" and device.latitude is not None and device.longitude is not None:
                lat = device.latitude
                lon = device.longitude
                loc_source = "fixed_device"
                loc_label = device.name
                loc_at = now
                is_pinned_point = False
                rec_zone_id = device.zone_id
            elif isinstance(device.current_location, dict):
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
                        rec_zone_id = cur.get("zone_id") if cur.get("zone_id") is not None else device.zone_id
                        if cur.get("one_shot", True):
                            device.current_location = None
                    else:
                        device.current_location = None

            raw_start_id = batch_rows[0].id
            raw_end_id = batch_rows[-1].id

            median_rec = TelemetryRecord(
                device_id=payload.device_id,
                session_id=active_session.id if active_session else None,
                zone_id=rec_zone_id,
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

            if batch_quality == "VALID" and batch_is_field_soil:
                ai_trigger_record_id = median_rec.id

        device.collected_in_batch = remaining_unconsumed
        progress_out = effective_batch_size if batch_just_completed else remaining_unconsumed

        # Tự tắt nếu hoàn thành lô SINGLE_BATCH
        if device.target_sample_count is not None:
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
                device.control_epoch = current_epoch + 1
                device.current_location = None

    db.commit()

    if ai_trigger_record_id is not None:
        background_tasks.add_task(run_and_persist_ai_evaluation, ai_trigger_record_id, payload.device_id, db.get_bind())

    return (
        status.HTTP_201_CREATED,
        RawIngestionResponse(
            status="recorded",
            raw_record_id=raw_row.id,
            data_quality=data_quality,
            is_field_soil=effective_is_field_soil,
            environment_label=env_label,
            median_record_id=median_record_id,
            raw_start_id=raw_start_id,
            raw_end_id=raw_end_id,
            batch_progress=progress_out,
            batch_size=effective_batch_size,
            should_measure=bool(device.is_measuring),
            sample_interval_ms=int(device.sample_interval_ms or DEFAULT_SAMPLE_INTERVAL_MS),
            control_epoch=int(device.control_epoch or 1),
            auto_boundary_rebuilt=auto_boundary_rebuilt,
        ),
    )


def delete_single_raw_record(db: Session, raw_id: int) -> RawDeleteResponse:
    """Xóa 1 dòng dữ liệu đo thô. Giữ nguyên bản ghi Trung vị nếu dòng đã chốt."""
    row = db.query(RawTelemetryRecord).filter(RawTelemetryRecord.id == raw_id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Không tìm thấy bản ghi thô #{raw_id}")

    device = (
        db.query(Device)
        .filter(Device.device_id == row.device_id)
        .with_for_update()
        .first()
    )
    db.delete(row)
    db.flush()

    remaining = 0
    if device is not None:
        remaining = (
            db.query(RawTelemetryRecord)
            .filter(
                RawTelemetryRecord.device_id == device.device_id,
                RawTelemetryRecord.control_epoch == int(device.control_epoch or 1),
                RawTelemetryRecord.median_record_id.is_(None),
                RawTelemetryRecord.data_quality != "HARDWARE_ERROR",
            )
            .count()
        )
        device.collected_in_batch = remaining

    db.commit()
    return RawDeleteResponse(deleted_count=1, remaining_in_batch=remaining, scope="single")


def delete_raw_records_bulk(
    db: Session,
    device_id: Optional[str] = None,
    scope: str = "unconsumed",
) -> RawDeleteResponse:
    """Xóa hàng loạt cột thô: 'unconsumed' (đang gom dở) hoặc 'all' (toàn bộ cột thô). Giữ nguyên Trung vị."""
    if scope not in {"unconsumed", "all"}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="scope phải là 'unconsumed' hoặc 'all'")

    dev_q = db.query(Device)
    if device_id:
        dev_q = dev_q.filter(Device.device_id == device_id)
    locked_devices = dev_q.order_by(asc(Device.id)).with_for_update().all()

    query = db.query(RawTelemetryRecord)
    if device_id:
        query = query.filter(RawTelemetryRecord.device_id == device_id)
    if scope == "unconsumed":
        query = query.filter(RawTelemetryRecord.median_record_id.is_(None))

    deleted_count = query.delete(synchronize_session=False)

    for dev in locked_devices:
        dev.collected_in_batch = 0

    db.commit()
    return RawDeleteResponse(deleted_count=int(deleted_count), remaining_in_batch=0, scope=scope)
