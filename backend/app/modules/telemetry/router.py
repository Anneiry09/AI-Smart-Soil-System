import csv
import io
from datetime import datetime, timezone
from typing import List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, Header, HTTPException, Query, Response, status
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import (
    assert_active_device_owner,
    assert_zone_owner,
    get_current_user,
)
from app.modules.auth.models import User
from app.modules.farms.boundary_service import auto_rebuild_zone_boundary_if_unlocked
from app.modules.farms.seasons_service import resolve_season_id_for_timestamp
from app.modules.recommendations.service import run_and_persist_ai_evaluation
from app.modules.telemetry.control_service import (
    delete_raw_records_bulk,
    delete_single_raw_record,
    ingest_raw_sample,
    verify_hardware_device,
)
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from app.modules.telemetry.offline_sync_service import sync_offline_batches
from app.modules.telemetry.quality import (
    apply_calibration,
    classify_telemetry_quality,
)
from app.modules.telemetry.schemas import (
    IngestionSuccessResponse,
    OfflineSyncRequest,
    OfflineSyncResponse,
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
    response: Response,
    background_tasks: BackgroundTasks,
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    """Endpoint nhận dữ liệu JSON 7-in-1 từ ESP32, gắn cờ chất lượng, áp dụng hiệu chuẩn và ghi DB."""
    now = datetime.now(timezone.utc)

    device = verify_hardware_device(db, payload.device_id, x_device_key=x_device_key)
    device.last_seen_at = now

    if device.owner_user_id is None:
        db.commit()
        response.status_code = status.HTTP_200_OK
        return IngestionSuccessResponse(
            status="unclaimed_ignored",
            message="Device is unclaimed; telemetry not recorded",
            record_id=None,
            device_id=device.device_id,
            data_quality=None,
            is_field_soil=None,
        )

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

    ts_for_season = payload.timestamp if payload.timestamp is not None else now
    resolved_season_id = resolve_season_id_for_timestamp(
        db, rec_zone_id, ts_for_season, owner_user_id=device.owner_user_id
    )

    new_record = TelemetryRecord(
        device_id=payload.device_id,
        owner_user_id=device.owner_user_id,
        session_id=active_session.id if active_session else None,
        zone_id=rec_zone_id,
        season_id=resolved_season_id,
        moisture=raw_dict["moisture"],
        temperature=raw_dict["temperature"],
        ec=raw_dict["ec"],
        ph=raw_dict["ph"],
        nitrogen=raw_dict["nitrogen"],
        phosphorus=raw_dict["phosphorus"],
        potassium=raw_dict["potassium"],
        calibrated_data=calibrated,
        data_quality=data_quality,
        is_field_soil=effective_is_field_soil,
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

    if new_record.data_quality == "VALID" and new_record.is_field_soil:
        background_tasks.add_task(
            run_and_persist_ai_evaluation,
            new_record.id,
            new_record.device_id,
            db.get_bind(),
            new_record.owner_user_id,
        )

    return IngestionSuccessResponse(
        status="success",
        message="Telemetry recorded",
        record_id=new_record.id,
        device_id=new_record.device_id,
        data_quality=new_record.data_quality,
        is_field_soil=new_record.is_field_soil,
    )


@router.get(
    "/unpinned-medians",
    response_model=List[TelemetryResponse],
    summary="Danh sách các bản ghi Trung vị chưa chốt tọa độ (không lỗi phần cứng) sẵn sàng gắn ghim",
)
def list_unpinned_median_records(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    limit: int = Query(20, ge=1, le=100, description="Số bản ghi tối đa"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).filter(
        TelemetryRecord.owner_user_id == current_user.id,
        TelemetryRecord.is_pinned_point.is_(False),
        TelemetryRecord.latitude.is_(None),
        TelemetryRecord.data_quality != "HARDWARE_ERROR",
    )
    if current_user.role != "ADMIN":
        query = query.filter(TelemetryRecord.is_field_soil.is_(True))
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    enforce_field_only = current_user.role != "ADMIN"

    device = assert_active_device_owner(db, payload.device_id, current_user)
    if payload.zone_id is not None:
        assert_zone_owner(db, payload.zone_id, current_user)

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
        if target.owner_user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bạn không có quyền chốt điểm cho bản ghi đo của tài khoản khác.",
            )
        if enforce_field_only and not target.is_field_soil:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tài khoản người dùng chỉ được chốt điểm cho dữ liệu đất thực địa.",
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
        target_q = db.query(TelemetryRecord).filter(
            TelemetryRecord.device_id == payload.device_id,
            TelemetryRecord.owner_user_id == current_user.id,
            TelemetryRecord.is_pinned_point.is_(False),
            TelemetryRecord.latitude.is_(None),
            TelemetryRecord.data_quality != "HARDWARE_ERROR",
        )
        if enforce_field_only:
            target_q = target_q.filter(TelemetryRecord.is_field_soil.is_(True))
        target = target_q.order_by(desc(TelemetryRecord.id)).first()
        if not target:
            pinned_q = db.query(TelemetryRecord.id).filter(
                TelemetryRecord.device_id == payload.device_id,
                TelemetryRecord.owner_user_id == current_user.id,
                TelemetryRecord.is_pinned_point.is_(True),
            )
            if enforce_field_only:
                pinned_q = pinned_q.filter(TelemetryRecord.is_field_soil.is_(True))
            has_any_pinned = pinned_q.first() is not None
            msg = (
                f"Các lô đo gần nhất của '{payload.device_id}' đều đã được chốt điểm — hãy bấm 'Đo 1 lô (10 mẫu)' để lấy dữ liệu mới cho điểm tiếp theo."
                if has_any_pinned
                else f"Thiết bị '{payload.device_id}' chưa có bản ghi trung vị hợp lệ nào để chốt điểm."
            )
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=msg)

    label = (payload.point_label or "").strip() or f"Điểm #{target.id}"
    target_zone_id = (
        payload.zone_id
        if payload.zone_id is not None
        else (target.zone_id if target.zone_id is not None else device.zone_id)
    )
    if target_zone_id is not None and payload.zone_id is None:
        assert_zone_owner(db, target_zone_id, current_user)

    update_values = {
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
    }
    if target.season_id is None and target_zone_id is not None:
        resolved_pin_season_id = resolve_season_id_for_timestamp(
            db, target_zone_id, target.created_at or now, owner_user_id=current_user.id
        )
        if resolved_pin_season_id is not None:
            update_values[TelemetryRecord.season_id] = resolved_pin_season_id
    if payload.environment_label is not None:
        cleaned_env_label = payload.environment_label.strip()
        if cleaned_env_label:
            update_values[TelemetryRecord.environment_label] = cleaned_env_label[:120]

    if enforce_field_only:
        update_values[TelemetryRecord.is_field_soil] = True
        effective_is_field_soil = True
    elif payload.is_field_soil is not None:
        update_values[TelemetryRecord.is_field_soil] = bool(payload.is_field_soil)
        effective_is_field_soil = bool(payload.is_field_soil)
    else:
        effective_is_field_soil = bool(target.is_field_soil)

    updated_rows = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.id == target.id,
            TelemetryRecord.owner_user_id == current_user.id,
            TelemetryRecord.is_pinned_point.is_(False),
            TelemetryRecord.latitude.is_(None),
        )
        .update(update_values, synchronize_session=False)
    )
    if updated_rows == 0:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Bản ghi trung vị #{target.id} vừa được chốt điểm ở một yêu cầu khác.",
        )

    db.expire(target)
    if effective_is_field_soil and target_zone_id is not None:
        auto_rebuild_zone_boundary_if_unlocked(db, target_zone_id)

    db.commit()
    refreshed = db.query(TelemetryRecord).filter(TelemetryRecord.id == target.id).first()
    return TelemetryResponse.model_validate(refreshed)


@router.get("/latest", summary="Lấy bản ghi đo đạc mới nhất")
def get_latest_telemetry(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị (vd: ESP32_SOIL_01)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).filter(TelemetryRecord.owner_user_id == current_user.id)
    if current_user.role != "ADMIN":
        query = query.filter(TelemetryRecord.is_field_soil.is_(True))
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)

    latest = query.order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id)).first()
    if not latest:
        return JSONResponse(
            status_code=200,
            content={"status": "NO_DATA", "data": None, "message": "Chưa có dữ liệu từ thiết bị"},
        )

    return TelemetryResponse.model_validate(latest)


@router.get(
    "/history",
    response_model=List[TelemetryResponse],
    summary="Lấy lịch sử dữ liệu đo đạc gần đây (hỗ trợ phân trang offset/limit)",
)
def get_telemetry_history(
    response: Response,
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    zone_id: Optional[int] = Query(None, description="Lọc theo lô/khu vực"),
    season_id: Optional[int] = Query(None, description="Lọc theo vụ mùa"),
    limit: int = Query(50, ge=1, le=1000, description="Số lượng bản ghi tối đa"),
    offset: int = Query(0, ge=0, description="Vị trí bắt đầu (phân trang)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).filter(TelemetryRecord.owner_user_id == current_user.id)
    if current_user.role != "ADMIN":
        query = query.filter(TelemetryRecord.is_field_soil.is_(True))
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)
    if zone_id is not None:
        query = query.filter(TelemetryRecord.zone_id == zone_id)
    if season_id is not None:
        query = query.filter(TelemetryRecord.season_id == season_id)

    total = query.count()
    response.headers["X-Total-Count"] = str(total)
    return (
        query.order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id))
        .offset(offset)
        .limit(limit)
        .all()
    )


def _normalize_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _stream_csv_query(bind, build_query, header: List[str], row_mapper, chunk_size: int = 100):
    with Session(bind) as stream_db:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(header)
        count = 0
        for rec in build_query(stream_db).yield_per(500):
            writer.writerow(row_mapper(rec))
            count += 1
            if count >= chunk_size:
                yield buf.getvalue()
                buf.seek(0)
                buf.truncate(0)
                count = 0
        tail = buf.getvalue()
        if tail:
            yield tail


def _write_excel_sheet_streaming(ws, headers: List[str], rows_iter, col_widths: List[int]) -> None:
    from openpyxl.cell import WriteOnlyCell
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    ws.freeze_panes = "A2"
    for idx, width in enumerate(col_widths, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width

    header_fill = PatternFill(start_color="E8F5EE", end_color="E8F5EE", fill_type="solid")
    header_font = Font(bold=True, color="13221C")
    header_align = Alignment(horizontal="center", vertical="center")

    header_cells = []
    for title in headers:
        cell = WriteOnlyCell(ws, value=title)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = header_align
        header_cells.append(cell)
    ws.append(header_cells)

    for row in rows_iter:
        ws.append(row)


def _iso_str(dt: Optional[datetime]) -> str:
    return dt.isoformat() if dt is not None else ""


MEDIAN_XLSX_HEADERS = [
    "ID TV", "Thiết bị", "Môi trường đo", "Từ ID thô", "Đến ID thô", "Số mẫu",
    "Độ ẩm (%)", "Nhiệt độ (°C)", "EC (µS/cm)", "pH", "N (mg/kg)", "P (mg/kg)", "K (mg/kg)",
    "Chất lượng", "Đất thực địa (AI)", "Vĩ độ", "Kinh độ", "Nhãn vị trí", "Thời gian đo (UTC)",
]
MEDIAN_XLSX_WIDTHS = [10, 18, 26, 12, 12, 10, 12, 14, 14, 10, 12, 12, 12, 16, 18, 14, 14, 22, 26]

RAW_XLSX_HEADERS = [
    "ID thô", "Thiết bị", "Môi trường đo", "Lượt đo (Epoch)",
    "Độ ẩm (%)", "Nhiệt độ (°C)", "EC (µS/cm)", "pH", "N (mg/kg)", "P (mg/kg)", "K (mg/kg)",
    "Chất lượng", "Thuộc ID Trung vị", "Thời gian đo (UTC)",
]
RAW_XLSX_WIDTHS = [10, 18, 26, 16, 12, 14, 14, 10, 12, 12, 12, 16, 18, 26]


@router.get(
    "/export-csv",
    summary="Xuất dữ liệu đo đạc ra file CSV (hỗ trợ lọc sạch cho AI hoặc theo phiên đo)",
)
def export_telemetry_csv(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị nếu cần"),
    field_only: bool = Query(False, description="Chỉ xuất các bản ghi đất thực địa hợp lệ"),
    clean_only: bool = Query(False, description="Alias tương thích ngược của field_only"),
    session_id: Optional[int] = Query(None, description="Lọc theo ID phiên đo thử nghiệm"),
    start_at: Optional[datetime] = Query(None, description="Lọc từ thời điểm UTC (ISO-8601)"),
    end_at: Optional[datetime] = Query(None, description="Lọc đến thời điểm UTC (ISO-8601)"),
    limit: int = Query(10000, ge=1, le=50000, description="Số bản ghi tối đa xuất ra"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    start_utc = _normalize_utc(start_at)
    end_utc = _normalize_utc(end_at)
    only_valid_field = field_only or clean_only
    owner_id = current_user.id
    enforce_field_only = current_user.role != "ADMIN"

    def _build_query(stream_db: Session):
        query = (
            stream_db.query(TelemetryRecord)
            .filter(TelemetryRecord.owner_user_id == owner_id)
            .order_by(TelemetryRecord.created_at.asc())
        )
        if enforce_field_only:
            query = query.filter(TelemetryRecord.is_field_soil.is_(True))
        if device_id:
            query = query.filter(TelemetryRecord.device_id == device_id)
        if only_valid_field:
            query = query.filter(TelemetryRecord.is_field_soil.is_(True), TelemetryRecord.data_quality == "VALID")
        if session_id is not None:
            query = query.filter(TelemetryRecord.session_id == session_id)
        if start_utc is not None:
            query = query.filter(TelemetryRecord.created_at >= start_utc)
        if end_utc is not None:
            query = query.filter(TelemetryRecord.created_at <= end_utc)
        return query.limit(limit)

    header = [
        "id", "device_id", "session_id", "environment_label", "raw_start_id", "raw_end_id",
        "moisture", "temperature", "ec", "ph", "nitrogen", "phosphorus", "potassium",
        "data_quality", "is_field_soil",
        "latitude", "longitude", "location_accuracy_m", "location_label", "location_source", "located_at", "sample_count",
        "created_at",
    ]
    row_mapper = lambda r: [
        r.id, r.device_id, r.session_id, r.environment_label, r.raw_start_id, r.raw_end_id,
        r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
        r.data_quality, r.is_field_soil,
        r.latitude, r.longitude, r.location_accuracy_m, r.location_label, r.location_source, r.located_at, r.sample_count,
        r.created_at,
    ]

    filename = f"soil_telemetry_dataset_{device_id or 'all'}.csv"
    return StreamingResponse(
        _stream_csv_query(db.get_bind(), _build_query, header, row_mapper),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get(
    "/export-xlsx",
    summary="Xuất file Excel (.xlsx) gồm 2 Sheet: Dữ liệu Trung vị & Dữ liệu Đo thô",
)
def export_telemetry_xlsx(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    field_only: bool = Query(False, description="Chỉ lọc các bản ghi đất thực địa hợp lệ ở sheet Trung vị"),
    clean_only: bool = Query(False, description="Alias tương thích ngược của field_only"),
    start_at: Optional[datetime] = Query(None, description="Lọc từ thời điểm UTC (ISO-8601)"),
    end_at: Optional[datetime] = Query(None, description="Lọc đến thời điểm UTC (ISO-8601)"),
    limit: int = Query(10000, ge=1, le=50000, description="Số bản ghi trung vị tối đa"),
    raw_limit: int = Query(50000, ge=1, le=200000, description="Số bản ghi thô tối đa"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from openpyxl import Workbook

    med_q = (
        db.query(TelemetryRecord)
        .filter(TelemetryRecord.owner_user_id == current_user.id)
        .order_by(TelemetryRecord.id.asc())
    )
    raw_q = (
        db.query(RawTelemetryRecord)
        .filter(RawTelemetryRecord.owner_user_id == current_user.id)
        .order_by(RawTelemetryRecord.id.asc())
    )
    if current_user.role != "ADMIN":
        med_q = med_q.filter(TelemetryRecord.is_field_soil.is_(True))
        raw_q = raw_q.filter(RawTelemetryRecord.is_field_soil.is_(True))
    if device_id:
        med_q = med_q.filter(TelemetryRecord.device_id == device_id)
        raw_q = raw_q.filter(RawTelemetryRecord.device_id == device_id)
    if field_only or clean_only:
        med_q = med_q.filter(TelemetryRecord.is_field_soil.is_(True), TelemetryRecord.data_quality == "VALID")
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
                r.id, r.device_id, r.environment_label or "", r.raw_start_id, r.raw_end_id, r.sample_count,
                r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
                r.data_quality, r.is_field_soil, r.latitude, r.longitude,
                r.point_label or r.location_label or "", _iso_str(r.created_at),
            ]
            for r in med_q.limit(limit).yield_per(500)
        )
        _write_excel_sheet_streaming(ws_med, MEDIAN_XLSX_HEADERS, med_rows, MEDIAN_XLSX_WIDTHS)

        ws_raw = wb.create_sheet(title="Du_lieu_tho")
        raw_rows = (
            [
                r.id, r.device_id, r.environment_label or "", r.control_epoch,
                r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
                r.data_quality, r.median_record_id, _iso_str(r.created_at),
            ]
            for r in raw_q.limit(raw_limit).yield_per(500)
        )
        _write_excel_sheet_streaming(ws_raw, RAW_XLSX_HEADERS, raw_rows, RAW_XLSX_WIDTHS)

        wb.save(buf)
    finally:
        wb.close()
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
    summary="Lấy lịch sử dữ liệu đo thô chưa tính trung vị (hỗ trợ phân trang offset/limit)",
)
def get_raw_telemetry_history(
    response: Response,
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    limit: int = Query(50, ge=1, le=1000, description="Số bản ghi thô tối đa"),
    offset: int = Query(0, ge=0, description="Vị trí bắt đầu (phân trang)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(RawTelemetryRecord).filter(RawTelemetryRecord.owner_user_id == current_user.id)
    if current_user.role != "ADMIN":
        query = query.filter(RawTelemetryRecord.is_field_soil.is_(True))
    if device_id:
        query = query.filter(RawTelemetryRecord.device_id == device_id)
    total = query.count()
    response.headers["X-Total-Count"] = str(total)
    return query.order_by(desc(RawTelemetryRecord.id)).offset(offset).limit(limit).all()


@router.get(
    "/raw/export-csv",
    summary="Xuất dữ liệu đo thô (chưa tính trung vị) ra CSV",
)
def export_raw_telemetry_csv(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    start_at: Optional[datetime] = Query(None, description="Lọc từ thời điểm UTC (ISO-8601)"),
    end_at: Optional[datetime] = Query(None, description="Lọc đến thời điểm UTC (ISO-8601)"),
    limit: int = Query(50000, ge=1, le=200000, description="Số bản ghi thô tối đa"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    start_utc = _normalize_utc(start_at)
    end_utc = _normalize_utc(end_at)
    owner_id = current_user.id
    enforce_field_only = current_user.role != "ADMIN"

    def _build_query(stream_db: Session):
        query = (
            stream_db.query(RawTelemetryRecord)
            .filter(RawTelemetryRecord.owner_user_id == owner_id)
            .order_by(RawTelemetryRecord.id.asc())
        )
        if enforce_field_only:
            query = query.filter(RawTelemetryRecord.is_field_soil.is_(True))
        if device_id:
            query = query.filter(RawTelemetryRecord.device_id == device_id)
        if start_utc is not None:
            query = query.filter(RawTelemetryRecord.created_at >= start_utc)
        if end_utc is not None:
            query = query.filter(RawTelemetryRecord.created_at <= end_utc)
        return query.limit(limit)

    header = [
        "id", "device_id", "session_id", "environment_label", "control_epoch",
        "moisture", "temperature", "ec", "ph", "nitrogen", "phosphorus", "potassium",
        "data_quality", "median_record_id", "created_at",
    ]
    row_mapper = lambda r: [
        r.id, r.device_id, r.session_id, r.environment_label, r.control_epoch,
        r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
        r.data_quality, r.median_record_id, r.created_at,
    ]

    filename = f"soil_raw_telemetry_{device_id or 'all'}.csv"
    return StreamingResponse(
        _stream_csv_query(db.get_bind(), _build_query, header, row_mapper),
        media_type="text/csv",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get(
    "/raw/export-xlsx",
    summary="Xuất riêng dữ liệu đo thô (chưa tính trung vị) ra file Excel (.xlsx)",
)
def export_raw_telemetry_xlsx(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    start_at: Optional[datetime] = Query(None, description="Lọc từ thời điểm UTC (ISO-8601)"),
    end_at: Optional[datetime] = Query(None, description="Lọc đến thời điểm UTC (ISO-8601)"),
    limit: int = Query(50000, ge=1, le=200000, description="Số bản ghi thô tối đa"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    from openpyxl import Workbook

    raw_q = (
        db.query(RawTelemetryRecord)
        .filter(RawTelemetryRecord.owner_user_id == current_user.id)
        .order_by(RawTelemetryRecord.id.asc())
    )
    if current_user.role != "ADMIN":
        raw_q = raw_q.filter(RawTelemetryRecord.is_field_soil.is_(True))
    if device_id:
        raw_q = raw_q.filter(RawTelemetryRecord.device_id == device_id)
    start_utc = _normalize_utc(start_at)
    end_utc = _normalize_utc(end_at)
    if start_utc is not None:
        raw_q = raw_q.filter(RawTelemetryRecord.created_at >= start_utc)
    if end_utc is not None:
        raw_q = raw_q.filter(RawTelemetryRecord.created_at <= end_utc)

    wb = Workbook(write_only=True)
    buf = io.BytesIO()
    try:
        ws = wb.create_sheet(title="Du_lieu_tho")
        rows = (
            [
                r.id, r.device_id, r.environment_label or "", r.control_epoch,
                r.moisture, r.temperature, r.ec, r.ph, r.nitrogen, r.phosphorus, r.potassium,
                r.data_quality, r.median_record_id, _iso_str(r.created_at),
            ]
            for r in raw_q.limit(limit).yield_per(500)
        )
        _write_excel_sheet_streaming(ws, RAW_XLSX_HEADERS, rows, RAW_XLSX_WIDTHS)

        wb.save(buf)
    finally:
        wb.close()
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
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return delete_single_raw_record(db=db, raw_id=raw_id, owner_user_id=current_user.id)


@router.delete(
    "/raw",
    response_model=RawDeleteResponse,
    summary="Xóa dữ liệu cột thô theo phạm vi: 'unconsumed' (đang gom dở) hoặc 'all' (toàn bộ cột thô)",
)
def delete_raw_telemetry_bulk(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    scope: str = Query("unconsumed", description="'unconsumed' hoặc 'all'"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return delete_raw_records_bulk(
        db=db,
        device_id=device_id,
        scope=scope,
        owner_user_id=current_user.id,
    )


@router.post(
    "/offline-sync",
    response_model=OfflineSyncResponse,
    status_code=status.HTTP_200_OK,
    summary="Đồng bộ idempotent các lô đo BLE offline từ Mobile App (tối đa 20 lô/request)",
)
def sync_offline_telemetry(
    payload: OfflineSyncRequest,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return sync_offline_batches(
        db=db,
        payload=payload,
        current_user=current_user,
        background_tasks=background_tasks,
    )
