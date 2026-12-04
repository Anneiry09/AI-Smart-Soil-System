from datetime import datetime, timezone
from typing import List, Optional, Tuple

import numpy as np
from fastapi import BackgroundTasks, HTTPException, status
from sqlalchemy import asc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import verify_device_api_key
from app.modules.farms.models import Device
from app.modules.recommendations.service import run_and_persist_ai_evaluation
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from app.modules.telemetry.quality import (
    ENVIRONMENT_DEFAULT_LABELS,
    apply_calibration,
    classify_telemetry_quality,
)
from app.modules.telemetry.schemas import (
    DeviceControlCommand,
    DeviceControlState,
    RawDeleteResponse,
    RawIngestionResponse,
    RawTelemetryCreate,
)
from app.modules.telemetry.session_models import MeasurementSession

DEFAULT_BATCH_SIZE = 10
DEFAULT_POLL_INTERVAL_MS = 2000
ONLINE_THRESHOLD_SECONDS = 15.0


def _ensure_device(
    db: Session,
    device_id: str,
    x_device_key: Optional[str] = None,
    enforce_key: bool = False,
) -> Device:
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if enforce_key and settings.ENFORCE_DEVICE_KEY:
        if not x_device_key:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Thiếu header X-Device-Key")
        if not device or not device.is_active or not verify_device_api_key(device.api_key_hash, x_device_key):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="X-Device-Key không hợp lệ")
    elif not device:
        device = Device(
            device_id=device_id,
            name=device_id,
            calibration_config={},
            is_measuring=False,
            target_sample_count=None,
            collected_in_batch=0,
            control_epoch=1,
            sample_interval_ms=1000,
        )
        db.add(device)
        db.flush()
    return device


def _serialize_control_state(device: Device, now: datetime) -> DeviceControlState:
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
    return DeviceControlState(
        device_id=device.device_id,
        is_measuring=bool(device.is_measuring),
        mode=mode,
        target_sample_count=device.target_sample_count,
        collected_in_batch=int(device.collected_in_batch or 0),
        batch_size=batch_size,
        sample_interval_ms=int(device.sample_interval_ms or 1000),
        poll_interval_ms=DEFAULT_POLL_INTERVAL_MS,
        control_epoch=int(device.control_epoch or 1),
        current_environment_type=device.current_environment_type or "field_production",
        current_environment_label=(
            device.current_environment_label
            or ENVIRONMENT_DEFAULT_LABELS.get(device.current_environment_type or "field_production", "Đất trồng thực tế")
        ),
        last_seen_at=device.last_seen_at,
        is_online=is_online,
    )


def get_device_control_state(
    db: Session,
    device_id: str,
    touch_last_seen: bool = True,
) -> DeviceControlState:
    now = datetime.now(timezone.utc)
    device = _ensure_device(db, device_id)
    if touch_last_seen:
        device.last_seen_at = now
    db.commit()
    db.refresh(device)
    return _serialize_control_state(device, now)


def apply_device_control_command(
    db: Session,
    device_id: str,
    cmd: DeviceControlCommand,
) -> DeviceControlState:
    now = datetime.now(timezone.utc)
    device = _ensure_device(db, device_id)

    if cmd.sample_interval_ms is not None:
        device.sample_interval_ms = cmd.sample_interval_ms

    if cmd.environment_type is not None:
        device.current_environment_type = cmd.environment_type
    if cmd.environment_label is not None:
        cleaned = cmd.environment_label.strip()
        device.current_environment_label = cleaned or ENVIRONMENT_DEFAULT_LABELS.get(
            device.current_environment_type or "field_production", "Đất trồng thực tế"
        )
    elif cmd.environment_type is not None and not device.current_environment_label:
        device.current_environment_label = ENVIRONMENT_DEFAULT_LABELS.get(
            cmd.environment_type, cmd.environment_type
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

    db.commit()
    db.refresh(device)
    return _serialize_control_state(device, now)


def _resolve_batch_quality(rows: List[RawTelemetryRecord]) -> Tuple[str, bool]:
    qualities = [r.data_quality for r in rows]
    if all(q == "VALID" for q in qualities):
        return "VALID", True
    if "TEST_ENV" in qualities:
        return "TEST_ENV", False
    if "AIR_IDLE" in qualities:
        return "AIR_IDLE", False
    return "OUTLIER", False


def ingest_raw_sample(
    db: Session,
    payload: RawTelemetryCreate,
    background_tasks: BackgroundTasks,
    x_device_key: Optional[str] = None,
) -> Tuple[int, RawIngestionResponse]:
    """Lưu 1 mẫu thô từ ESP32, tự gom trung vị mỗi 10 mẫu và trả lệnh Piggyback."""
    now = datetime.now(timezone.utc)
    device = _ensure_device(db, payload.device_id, x_device_key=x_device_key, enforce_key=True)
    device.last_seen_at = now

    batch_size = (
        min(DEFAULT_BATCH_SIZE, device.target_sample_count)
        if device.target_sample_count is not None
        else DEFAULT_BATCH_SIZE
    )

    # Cổng chặn phía server: nếu đang TẮT, bỏ qua gói tin trễ, 0 dòng ghi vào DB
    if not device.is_measuring:
        db.commit()
        return (
            status.HTTP_200_OK,
            RawIngestionResponse(
                status="ignored_paused",
                raw_record_id=None,
                data_quality=None,
                median_record_id=None,
                raw_start_id=None,
                raw_end_id=None,
                batch_progress=0,
                batch_size=batch_size,
                should_measure=False,
                sample_interval_ms=int(device.sample_interval_ms or 1000),
                control_epoch=int(device.control_epoch or 1),
            ),
        )

    active_session = (
        db.query(MeasurementSession)
        .filter(MeasurementSession.device_id == payload.device_id, MeasurementSession.is_active.is_(True))
        .first()
    )
    env_type = (
        active_session.environment_type
        if active_session
        else (device.current_environment_type or "field_production")
    )
    env_label = (
        (payload.environment_label or "").strip()
        or (device.current_environment_label or "").strip()
        or (active_session.session_name if active_session else "")
        or ENVIRONMENT_DEFAULT_LABELS.get(env_type, "Đất trồng thực tế")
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
    data_quality, _ = classify_telemetry_quality(
        moisture=raw_dict["moisture"],
        temperature=raw_dict["temperature"],
        ec=raw_dict["ec"],
        ph=raw_dict["ph"],
        n=raw_dict["nitrogen"],
        p=raw_dict["phosphorus"],
        k=raw_dict["potassium"],
        environment_type=env_type,
    )

    current_epoch = int(device.control_epoch or 1)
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

    # Chỉ bỏ qua HARDWARE_ERROR khỏi bộ đếm & phép tính trung vị (nhưng vẫn giữ dòng thô để debug)
    if data_quality != "HARDWARE_ERROR":
        device.collected_in_batch = int(device.collected_in_batch or 0) + 1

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

        if len(unconsumed) >= batch_size:
            batch_rows = unconsumed[:batch_size]
            med_raw = {
                "moisture": round(float(np.median([r.moisture for r in batch_rows])), 2),
                "temperature": round(float(np.median([r.temperature for r in batch_rows])), 2),
                "ec": round(float(np.median([r.ec for r in batch_rows])), 2),
                "ph": round(float(np.median([r.ph for r in batch_rows])), 2),
                "nitrogen": round(float(np.median([r.nitrogen or 0.0 for r in batch_rows])), 2),
                "phosphorus": round(float(np.median([r.phosphorus or 0.0 for r in batch_rows])), 2),
                "potassium": round(float(np.median([r.potassium or 0.0 for r in batch_rows])), 2),
            }
            batch_quality, batch_clean = _resolve_batch_quality(batch_rows)
            calibrated = apply_calibration(med_raw, device.calibration_config)

            lat = None
            lon = None
            loc_source = None
            loc_label = None
            loc_at = None
            if device.deployment_mode == "FIXED" and device.latitude is not None and device.longitude is not None:
                lat = device.latitude
                lon = device.longitude
                loc_source = "fixed_device"
                loc_label = device.name
                loc_at = now

            raw_start_id = batch_rows[0].id
            raw_end_id = batch_rows[-1].id

            median_rec = TelemetryRecord(
                device_id=payload.device_id,
                session_id=active_session.id if active_session else None,
                zone_id=device.zone_id,
                moisture=med_raw["moisture"],
                temperature=med_raw["temperature"],
                ec=med_raw["ec"],
                ph=med_raw["ph"],
                nitrogen=med_raw["nitrogen"],
                phosphorus=med_raw["phosphorus"],
                potassium=med_raw["potassium"],
                calibrated_data=calibrated,
                data_quality=batch_quality,
                is_clean_for_training=batch_clean,
                latitude=lat,
                longitude=lon,
                location_source=loc_source,
                location_label=loc_label,
                point_label=loc_label[:60] if loc_label else None,
                located_at=loc_at,
                sample_count=len(batch_rows),
                raw_start_id=raw_start_id,
                raw_end_id=raw_end_id,
                environment_label=env_label,
            )
            db.add(median_rec)
            db.flush()

            for row in batch_rows:
                row.median_record_id = median_rec.id

            median_record_id = median_rec.id
            if batch_quality == "VALID":
                ai_trigger_record_id = median_rec.id

        # Tự tắt nếu hoàn thành lô SINGLE_BATCH
        if device.target_sample_count is not None and device.collected_in_batch >= device.target_sample_count:
            device.is_measuring = False
            device.target_sample_count = None
            device.collected_in_batch = 0
            device.control_epoch = current_epoch + 1

    progress_out = int(device.collected_in_batch or 0) % batch_size if device.is_measuring else (batch_size if median_record_id else 0)
    if device.is_measuring and device.collected_in_batch > 0 and progress_out == 0:
        progress_out = batch_size

    db.commit()

    if ai_trigger_record_id is not None:
        background_tasks.add_task(run_and_persist_ai_evaluation, ai_trigger_record_id, payload.device_id, db.get_bind())

    return (
        status.HTTP_201_CREATED,
        RawIngestionResponse(
            status="recorded",
            raw_record_id=raw_row.id,
            data_quality=data_quality,
            environment_label=env_label,
            median_record_id=median_record_id,
            raw_start_id=raw_start_id,
            raw_end_id=raw_end_id,
            batch_progress=progress_out,
            batch_size=batch_size,
            should_measure=bool(device.is_measuring),
            sample_interval_ms=int(device.sample_interval_ms or 1000),
            control_epoch=int(device.control_epoch or 1),
        ),
    )


def delete_single_raw_record(db: Session, raw_id: int) -> RawDeleteResponse:
    """Xóa 1 dòng dữ liệu đo thô. Giữ nguyên bản ghi Trung vị nếu dòng đã chốt."""
    row = db.query(RawTelemetryRecord).filter(RawTelemetryRecord.id == raw_id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Không tìm thấy bản ghi thô #{raw_id}")

    device = db.query(Device).filter(Device.device_id == row.device_id).first()
    remaining = int(device.collected_in_batch or 0) if device else 0

    if (
        device is not None
        and row.median_record_id is None
        and row.data_quality != "HARDWARE_ERROR"
        and int(row.control_epoch or 0) == int(device.control_epoch or 0)
    ):
        remaining = max(0, remaining - 1)
        device.collected_in_batch = remaining

    db.delete(row)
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

    query = db.query(RawTelemetryRecord)
    if device_id:
        query = query.filter(RawTelemetryRecord.device_id == device_id)
    if scope == "unconsumed":
        query = query.filter(RawTelemetryRecord.median_record_id.is_(None))

    deleted_count = query.delete(synchronize_session=False)

    dev_q = db.query(Device)
    if device_id:
        dev_q = dev_q.filter(Device.device_id == device_id)
    for dev in dev_q.all():
        dev.collected_in_batch = 0

    db.commit()
    return RawDeleteResponse(deleted_count=int(deleted_count), remaining_in_batch=0, scope=scope)
