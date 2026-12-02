import csv
import io
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import verify_device_api_key
from app.modules.farms.models import Device
from app.modules.recommendations.service import run_and_persist_ai_evaluation
from app.modules.telemetry.models import TelemetryRecord
from app.modules.telemetry.quality import apply_calibration, classify_telemetry_quality
from app.modules.telemetry.schemas import (
    IngestionSuccessResponse,
    TelemetryCreate,
    TelemetryResponse,
)
from app.modules.telemetry.session_models import MeasurementSession

router = APIRouter(prefix="/telemetry", tags=["Telemetry Ingestion"])


@router.post(
    "/",
    response_model=IngestionSuccessResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tiếp nhận dữ liệu đo đạc thời gian thực từ ESP32",
)
def ingest_telemetry(
    payload: TelemetryCreate,
    background_tasks: BackgroundTasks,
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    """Endpoint nhận dữ liệu JSON 7-in-1 từ ESP32, gắn cờ chất lượng, áp dụng hiệu chuẩn và ghi DB."""
    now = datetime.now(timezone.utc)

    # Auto-provision device nếu chưa có (chỉ khi không bật ENFORCE_DEVICE_KEY)
    device = db.query(Device).filter(Device.device_id == payload.device_id).first()
    if settings.ENFORCE_DEVICE_KEY:
        if not x_device_key:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Thiếu header X-Device-Key")
        if not device or not device.is_active or not verify_device_api_key(device.api_key_hash, x_device_key):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="X-Device-Key không hợp lệ")
    elif not device:
        device = Device(device_id=payload.device_id, name=payload.device_id, calibration_config={})
        db.add(device)
        db.flush()

    device.last_seen_at = now

    active_session = (
        db.query(MeasurementSession)
        .filter(MeasurementSession.device_id == payload.device_id, MeasurementSession.is_active.is_(True))
        .first()
    )
    env_type = active_session.environment_type if active_session else None

    raw_dict = {
        "moisture": round(payload.moisture, 2),
        "temperature": round(payload.temperature, 2),
        "ec": round(payload.ec, 2),
        "ph": round(payload.ph, 2),
        "nitrogen": round(payload.nitrogen, 2) if payload.nitrogen is not None else None,
        "phosphorus": round(payload.phosphorus, 2) if payload.phosphorus is not None else None,
        "potassium": round(payload.potassium, 2) if payload.potassium is not None else None,
    }

    data_quality, is_clean = classify_telemetry_quality(
        moisture=raw_dict["moisture"],
        temperature=raw_dict["temperature"],
        ec=raw_dict["ec"],
        ph=raw_dict["ph"],
        n=raw_dict["nitrogen"],
        p=raw_dict["phosphorus"],
        k=raw_dict["potassium"],
        environment_type=env_type,
    )

    calibrated = apply_calibration(raw_dict, device.calibration_config)

    # Giải quyết tọa độ GPS & thời gian định vị (ưu tiên payload, fallback sang device.current_location đã check-in)
    lat = payload.latitude
    lon = payload.longitude
    loc_acc = payload.location_accuracy_m
    loc_label = payload.location_label
    loc_source = payload.location_source
    loc_at = payload.located_at

    if lat is None and lon is None and device.current_location:
        cur = device.current_location
        lat = cur.get("latitude")
        lon = cur.get("longitude")
        loc_acc = cur.get("location_accuracy_m")
        loc_label = cur.get("location_label")
        loc_source = cur.get("location_source")
        raw_loc_at = cur.get("located_at")
        if raw_loc_at:
            try:
                loc_at = datetime.fromisoformat(str(raw_loc_at).replace("Z", "+00:00"))
            except Exception:
                loc_at = now
        # Nếu check-in là one_shot (mặc định), chỉ gắn cho đúng 1 bản ghi này rồi tự xóa
        if cur.get("one_shot", True):
            device.current_location = None
    elif lat is not None and lon is not None and loc_at is None:
        loc_at = now

    if loc_at is not None and loc_at.tzinfo is None:
        loc_at = loc_at.replace(tzinfo=timezone.utc)

    new_record = TelemetryRecord(
        device_id=payload.device_id,
        session_id=active_session.id if active_session else None,
        moisture=raw_dict["moisture"],
        temperature=raw_dict["temperature"],
        ec=raw_dict["ec"],
        ph=raw_dict["ph"],
        nitrogen=raw_dict["nitrogen"],
        phosphorus=raw_dict["phosphorus"],
        potassium=raw_dict["potassium"],
        calibrated_data=calibrated,
        data_quality=data_quality,
        is_clean_for_training=is_clean,
        latitude=lat,
        longitude=lon,
        location_accuracy_m=loc_acc,
        location_label=loc_label,
        location_source=loc_source,
        located_at=loc_at,
        sample_count=payload.sample_count,
    )
    if payload.timestamp is not None:
        ts = payload.timestamp
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
        new_record.created_at = ts

    db.add(new_record)
    db.commit()
    db.refresh(new_record)

    if new_record.data_quality == "VALID":
        background_tasks.add_task(run_and_persist_ai_evaluation, new_record.id, new_record.device_id, db.get_bind())

    return IngestionSuccessResponse(
        status="success",
        message="Telemetry recorded",
        record_id=new_record.id,
        device_id=new_record.device_id,
        data_quality=new_record.data_quality,
    )


@router.get("/latest", summary="Lấy bản ghi đo đạc mới nhất")
def get_latest_telemetry(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị (vd: ESP32_SOIL_01)"),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord)
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)

    latest = query.order_by(desc(TelemetryRecord.created_at)).first()
    if not latest:
        return JSONResponse(
            status_code=200,
            content={"status": "NO_DATA", "data": None, "message": "Chưa có dữ liệu từ thiết bị"},
        )

    return TelemetryResponse.model_validate(latest)


@router.get(
    "/history",
    response_model=List[TelemetryResponse],
    summary="Lấy lịch sử dữ liệu đo đạc gần đây",
)
def get_telemetry_history(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    limit: int = Query(50, ge=1, le=1000, description="Số lượng bản ghi tối đa"),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord)
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)

    return query.order_by(desc(TelemetryRecord.created_at)).limit(limit).all()


@router.get(
    "/export-csv",
    summary="Xuất dữ liệu đo đạc ra file CSV (hỗ trợ lọc sạch cho AI hoặc theo phiên đo)",
)
def export_telemetry_csv(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị nếu cần"),
    clean_only: bool = Query(False, description="Chỉ xuất các bản ghi sạch đạt chuẩn train AI"),
    session_id: Optional[int] = Query(None, description="Lọc theo ID phiên đo thử nghiệm"),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).order_by(TelemetryRecord.created_at.asc())
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)
    if clean_only:
        query = query.filter(TelemetryRecord.is_clean_for_training.is_(True))
    if session_id is not None:
        query = query.filter(TelemetryRecord.session_id == session_id)

    records = query.all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "id", "device_id", "session_id", "moisture", "temperature",
        "ec", "ph", "nitrogen", "phosphorus", "potassium",
        "data_quality", "is_clean_for_training",
        "latitude", "longitude", "location_accuracy_m", "location_label", "location_source", "located_at", "sample_count",
        "created_at",
    ])

    for r in records:
        writer.writerow([
            r.id, r.device_id, r.session_id, r.moisture, r.temperature,
            r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
            r.data_quality, r.is_clean_for_training,
            r.latitude, r.longitude, r.location_accuracy_m, r.location_label, r.location_source, r.located_at, r.sample_count,
            r.created_at,
        ])

    output.seek(0)
    filename = f"soil_telemetry_dataset_{device_id or 'all'}.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )
