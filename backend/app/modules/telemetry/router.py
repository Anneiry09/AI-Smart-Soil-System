import csv
import io
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.security import verify_device_api_key
from app.modules.farms.models import Device
from app.modules.recommendations.service import run_and_persist_ai_evaluation
from app.modules.telemetry.control_service import (
    delete_raw_records_bulk,
    delete_single_raw_record,
    ingest_raw_sample,
)
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from app.modules.telemetry.quality import (
    ENVIRONMENT_DEFAULT_LABELS,
    apply_calibration,
    classify_telemetry_quality,
)
from app.modules.telemetry.schemas import (
    IngestionSuccessResponse,
    PinPointRequest,
    RawDeleteResponse,
    RawIngestionResponse,
    RawTelemetryCreate,
    RawTelemetryResponse,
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
    env_type = active_session.environment_type if active_session else (device.current_environment_type or "field_production")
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

    # Giải quyết tọa độ GPS & chế độ triển khai (FIXED vs PORTABLE)
    lat = payload.latitude
    lon = payload.longitude
    loc_acc = payload.location_accuracy_m
    loc_label = payload.location_label
    loc_source = payload.location_source
    loc_at = payload.located_at
    rec_zone_id = device.zone_id

    if lat is None and lon is None:
        if device.deployment_mode == "FIXED" and device.latitude is not None and device.longitude is not None:
            lat = device.latitude
            lon = device.longitude
            loc_source = "fixed_device"
            loc_label = device.name
            loc_at = now
        elif device.current_location:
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
            if cur.get("one_shot", True):
                device.current_location = None
    elif lat is not None and lon is not None and loc_at is None:
        loc_at = now

    if loc_at is not None and loc_at.tzinfo is None:
        loc_at = loc_at.replace(tzinfo=timezone.utc)

    new_record = TelemetryRecord(
        device_id=payload.device_id,
        session_id=active_session.id if active_session else None,
        zone_id=rec_zone_id,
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
        gps_accuracy_m=loc_acc,
        location_accuracy_m=loc_acc,
        is_pinned_point=False,
        point_label=loc_label[:60] if loc_label else None,
        location_label=loc_label,
        location_source=loc_source,
        located_at=loc_at,
        sample_count=payload.sample_count,
        environment_label=env_label,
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


@router.get(
    "/unpinned-medians",
    response_model=List[TelemetryResponse],
    summary="Danh sách các bản ghi Trung vị chưa chốt tọa độ (không lỗi phần cứng) sẵn sàng gắn ghim",
)
def list_unpinned_median_records(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    limit: int = Query(20, ge=1, le=100, description="Số bản ghi tối đa"),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).filter(
        TelemetryRecord.is_pinned_point.is_(False),
        TelemetryRecord.latitude.is_(None),
        TelemetryRecord.data_quality != "HARDWARE_ERROR",
    )
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)
    return query.order_by(desc(TelemetryRecord.id)).limit(limit).all()


@router.post(
    "/pin-point",
    response_model=TelemetryResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Chốt 1 điểm đo thực địa (PORTABLE): gắn tọa độ trực tiếp 1-1 vào bản ghi Trung vị chưa chốt",
)
def pin_measurement_point(
    payload: PinPointRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)

    device = db.query(Device).filter(Device.device_id == payload.device_id).first()
    if not device:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Thiết bị '{payload.device_id}' chưa gửi dữ liệu đo nào.",
        )

    if payload.telemetry_record_id is not None:
        target = (
            db.query(TelemetryRecord)
            .filter(TelemetryRecord.id == payload.telemetry_record_id)
            .first()
        )
        if not target:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail=f"Không tìm thấy bản ghi trung vị #{payload.telemetry_record_id}.",
            )
        if target.device_id != payload.device_id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Bản ghi #{target.id} không thuộc thiết bị '{payload.device_id}'.",
            )
        if target.data_quality == "HARDWARE_ERROR":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Không thể chốt điểm cho bản ghi lỗi phần cứng cảm biến (HARDWARE_ERROR).",
            )
        if target.is_pinned_point or (target.latitude is not None and target.longitude is not None):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Bản ghi trung vị #{target.id} đã được chốt điểm trước đó — hãy đo lô 10 mẫu mới hoặc gỡ điểm cũ trước.",
            )
    else:
        target = (
            db.query(TelemetryRecord)
            .filter(
                TelemetryRecord.device_id == payload.device_id,
                TelemetryRecord.is_pinned_point.is_(False),
                TelemetryRecord.latitude.is_(None),
                TelemetryRecord.data_quality != "HARDWARE_ERROR",
            )
            .order_by(desc(TelemetryRecord.id))
            .first()
        )
        if not target:
            has_any_pinned = (
                db.query(TelemetryRecord.id)
                .filter(
                    TelemetryRecord.device_id == payload.device_id,
                    TelemetryRecord.is_pinned_point.is_(True),
                )
                .first()
                is not None
            )
            msg = (
                f"Các lô đo gần nhất của '{payload.device_id}' đều đã được chốt điểm — hãy bấm 'Đo 1 lô (10 mẫu)' để lấy dữ liệu mới cho điểm tiếp theo."
                if has_any_pinned
                else f"Thiết bị '{payload.device_id}' chưa có bản ghi trung vị hợp lệ nào để chốt điểm."
            )
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    label = (payload.point_label or "").strip() or f"Điểm #{target.id}"
    target_zone_id = payload.zone_id if payload.zone_id is not None else (target.zone_id if target.zone_id is not None else device.zone_id)

    # Cập nhật nguyên tử (atomic) bảo đảm mỗi bản ghi trung vị chỉ được chốt đúng 1 lần duy nhất
    updated_rows = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.id == target.id,
            TelemetryRecord.is_pinned_point.is_(False),
            TelemetryRecord.latitude.is_(None),
        )
        .update(
            {
                TelemetryRecord.zone_id: target_zone_id,
                TelemetryRecord.latitude: round(payload.latitude, 7),
                TelemetryRecord.longitude: round(payload.longitude, 7),
                TelemetryRecord.gps_accuracy_m: payload.gps_accuracy_m,
                TelemetryRecord.location_accuracy_m: payload.gps_accuracy_m,
                TelemetryRecord.is_pinned_point: True,
                TelemetryRecord.point_label: label[:60],
                TelemetryRecord.location_label: label[:100],
                TelemetryRecord.location_source: "pin_point",
                TelemetryRecord.located_at: now,
            },
            synchronize_session=False,
        )
    )
    if updated_rows == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Bản ghi trung vị #{target.id} vừa được chốt điểm ở một yêu cầu khác.",
        )

    db.commit()
    refreshed = db.query(TelemetryRecord).filter(TelemetryRecord.id == target.id).first()
    return TelemetryResponse.model_validate(refreshed)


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
        "id", "device_id", "session_id", "environment_label", "raw_start_id", "raw_end_id",
        "moisture", "temperature", "ec", "ph", "nitrogen", "phosphorus", "potassium",
        "data_quality", "is_clean_for_training",
        "latitude", "longitude", "location_accuracy_m", "location_label", "location_source", "located_at", "sample_count",
        "created_at",
    ])

    for r in records:
        writer.writerow([
            r.id, r.device_id, r.session_id, r.environment_label, r.raw_start_id, r.raw_end_id,
            r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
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


def _format_excel_sheet(ws, headers, rows):
    from openpyxl.styles import Alignment, Font, PatternFill

    header_fill = PatternFill(start_color="E8F5EE", end_color="E8F5EE", fill_type="solid")
    header_font = Font(bold=True, color="13221C")
    ws.append(headers)
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")
    ws.freeze_panes = "A2"

    for row in rows:
        ws.append(row)

    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            val_len = len(str(cell.value or ""))
            if val_len > max_len:
                max_len = val_len
        ws.column_dimensions[col_letter].width = min(max(max_len + 3, 12), 42)


def _iso_str(dt: Optional[datetime]) -> str:
    return dt.isoformat() if dt is not None else ""


@router.get(
    "/export-xlsx",
    summary="Xuất file Excel (.xlsx) gồm 2 Sheet: Dữ liệu Trung vị & Dữ liệu Đo thô",
)
def export_telemetry_xlsx(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    clean_only: bool = Query(False, description="Chỉ lọc các bản ghi sạch ở sheet Trung vị"),
    db: Session = Depends(get_db),
):
    from openpyxl import Workbook

    med_q = db.query(TelemetryRecord).order_by(TelemetryRecord.id.asc())
    raw_q = db.query(RawTelemetryRecord).order_by(RawTelemetryRecord.id.asc())
    if device_id:
        med_q = med_q.filter(TelemetryRecord.device_id == device_id)
        raw_q = raw_q.filter(RawTelemetryRecord.device_id == device_id)
    if clean_only:
        med_q = med_q.filter(TelemetryRecord.is_clean_for_training.is_(True))

    wb = Workbook()
    ws_med = wb.active
    ws_med.title = "Du_lieu_trung_vi"
    med_headers = [
        "ID TV", "Thiết bị", "Môi trường đo", "Từ ID thô", "Đến ID thô", "Số mẫu",
        "Độ ẩm (%)", "Nhiệt độ (°C)", "EC (µS/cm)", "pH", "N (mg/kg)", "P (mg/kg)", "K (mg/kg)",
        "Chất lượng", "Sạch train AI", "Vĩ độ", "Kinh độ", "Nhãn vị trí", "Thời gian đo (UTC)",
    ]
    med_rows = [
        [
            r.id, r.device_id, r.environment_label or "", r.raw_start_id, r.raw_end_id, r.sample_count,
            r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
            r.data_quality, r.is_clean_for_training, r.latitude, r.longitude,
            r.point_label or r.location_label or "", _iso_str(r.created_at),
        ]
        for r in med_q.all()
    ]
    _format_excel_sheet(ws_med, med_headers, med_rows)

    ws_raw = wb.create_sheet(title="Du_lieu_tho")
    raw_headers = [
        "ID thô", "Thiết bị", "Môi trường đo", "Lượt đo (Epoch)",
        "Độ ẩm (%)", "Nhiệt độ (°C)", "EC (µS/cm)", "pH", "N (mg/kg)", "P (mg/kg)", "K (mg/kg)",
        "Chất lượng", "Thuộc ID Trung vị", "Thời gian đo (UTC)",
    ]
    raw_rows = [
        [
            r.id, r.device_id, r.environment_label or "", r.control_epoch,
            r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
            r.data_quality, r.median_record_id, _iso_str(r.created_at),
        ]
        for r in raw_q.all()
    ]
    _format_excel_sheet(ws_raw, raw_headers, raw_rows)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"soil_telemetry_{device_id or 'all'}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.post(
    "/raw",
    response_model=RawIngestionResponse,
    summary="Nhận 1 mẫu đo thô từ ESP32, tự tính trung vị mỗi 10 mẫu và trả lệnh Piggyback",
)
def ingest_raw_telemetry(
    payload: RawTelemetryCreate,
    response: Response,
    background_tasks: BackgroundTasks,
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    code, result = ingest_raw_sample(
        db=db,
        payload=payload,
        background_tasks=background_tasks,
        x_device_key=x_device_key,
    )
    response.status_code = code
    return result


@router.get(
    "/raw/history",
    response_model=List[RawTelemetryResponse],
    summary="Lấy lịch sử dữ liệu đo thô chưa tính trung vị",
)
def get_raw_telemetry_history(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    limit: int = Query(50, ge=1, le=1000, description="Số bản ghi thô tối đa"),
    db: Session = Depends(get_db),
):
    query = db.query(RawTelemetryRecord)
    if device_id:
        query = query.filter(RawTelemetryRecord.device_id == device_id)
    return query.order_by(desc(RawTelemetryRecord.id)).limit(limit).all()


@router.get(
    "/raw/export-csv",
    summary="Xuất toàn bộ dữ liệu đo thô (chưa tính trung vị) ra CSV",
)
def export_raw_telemetry_csv(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    db: Session = Depends(get_db),
):
    query = db.query(RawTelemetryRecord).order_by(RawTelemetryRecord.id.asc())
    if device_id:
        query = query.filter(RawTelemetryRecord.device_id == device_id)

    rows = query.all()
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "id", "device_id", "session_id", "environment_label", "control_epoch",
        "moisture", "temperature", "ec", "ph", "nitrogen", "phosphorus", "potassium",
        "data_quality", "median_record_id", "created_at",
    ])
    for r in rows:
        writer.writerow([
            r.id, r.device_id, r.session_id, r.environment_label, r.control_epoch,
            r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
            r.data_quality, r.median_record_id, r.created_at,
        ])

    output.seek(0)
    filename = f"soil_raw_telemetry_{device_id or 'all'}.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get(
    "/raw/export-xlsx",
    summary="Xuất riêng dữ liệu đo thô (chưa tính trung vị) ra file Excel (.xlsx)",
)
def export_raw_telemetry_xlsx(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    db: Session = Depends(get_db),
):
    from openpyxl import Workbook

    raw_q = db.query(RawTelemetryRecord).order_by(RawTelemetryRecord.id.asc())
    if device_id:
        raw_q = raw_q.filter(RawTelemetryRecord.device_id == device_id)

    wb = Workbook()
    ws = wb.active
    ws.title = "Du_lieu_tho"
    headers = [
        "ID thô", "Thiết bị", "Môi trường đo", "Lượt đo (Epoch)",
        "Độ ẩm (%)", "Nhiệt độ (°C)", "EC (µS/cm)", "pH", "N (mg/kg)", "P (mg/kg)", "K (mg/kg)",
        "Chất lượng", "Thuộc ID Trung vị", "Thời gian đo (UTC)",
    ]
    rows = [
        [
            r.id, r.device_id, r.environment_label or "", r.control_epoch,
            r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
            r.data_quality, r.median_record_id, _iso_str(r.created_at),
        ]
        for r in raw_q.all()
    ]
    _format_excel_sheet(ws, headers, rows)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    filename = f"soil_raw_telemetry_{device_id or 'all'}.xlsx"
    return StreamingResponse(
        buf,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.delete(
    "/raw/{raw_id}",
    response_model=RawDeleteResponse,
    summary="Xóa 1 dòng dữ liệu đo thô (giữ nguyên bản ghi Trung vị đã chốt)",
)
def delete_single_raw_telemetry(
    raw_id: int,
    db: Session = Depends(get_db),
):
    return delete_single_raw_record(db=db, raw_id=raw_id)


@router.delete(
    "/raw",
    response_model=RawDeleteResponse,
    summary="Xóa dữ liệu cột thô theo phạm vi: 'unconsumed' (đang gom dở) hoặc 'all' (toàn bộ cột thô)",
)
def delete_raw_telemetry_bulk(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    scope: str = Query("unconsumed", description="'unconsumed' hoặc 'all'"),
    db: Session = Depends(get_db),
):
    return delete_raw_records_bulk(db=db, device_id=device_id, scope=scope)
