from datetime import datetime, timezone
from typing import Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import desc, or_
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
from app.modules.telemetry.models import SoilBatch, TelemetryRecord
from app.modules.telemetry.schemas import (
    BatchLocationDraftRequest,
    BatchLocationPatchRequest,
    BatchTelemetrySummary,
    SoilBatchResponse,
)

MAX_AUTO_GPS_ACCURACY_M = 25.0

router = APIRouter(prefix="/batches", tags=["Soil Batches"])


def _serialize_batches_with_metrics(
    db: Session,
    batches: List[SoilBatch],
    current_user: User,
) -> List[SoilBatchResponse]:
    rec_ids = [b.telemetry_record_id for b in batches if b.telemetry_record_id is not None]
    recs_by_id: Dict[int, TelemetryRecord] = {}
    if rec_ids:
        rec_q = db.query(TelemetryRecord).filter(
            TelemetryRecord.id.in_(rec_ids),
            TelemetryRecord.owner_user_id == current_user.id,
        )
        if current_user.role != "ADMIN":
            rec_q = rec_q.filter(TelemetryRecord.is_field_soil.is_(True))
        recs_by_id = {r.id: r for r in rec_q.all()}

    results: List[SoilBatchResponse] = []
    for batch in batches:
        resp = SoilBatchResponse.model_validate(batch)
        rec = recs_by_id.get(batch.telemetry_record_id) if batch.telemetry_record_id is not None else None
        if rec is not None:
            resp.metrics = BatchTelemetrySummary.model_validate(rec)
        results.append(resp)
    return results


@router.get(
    "",
    response_model=List[SoilBatchResponse],
    summary="Danh sách lô đo đất (SoilBatch) kèm tóm tắt chỉ số trung vị",
)
def list_soil_batches(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    zone_id: Optional[int] = Query(None, description="Lọc theo ID khu vực"),
    sample_status: Optional[str] = Query(None, description="COLLECTING | READY | ABORTED"),
    location_status: Optional[str] = Query(None, description="PENDING_GPS | DRAFT | CONFIRMED | UNLOCATED"),
    control_epoch: Optional[int] = Query(None, description="Lọc theo epoch điều khiển"),
    limit: int = Query(50, ge=1, le=200, description="Số bản ghi tối đa"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(SoilBatch).filter(SoilBatch.owner_user_id == current_user.id)
    if current_user.role != "ADMIN":
        query = query.outerjoin(
            TelemetryRecord, SoilBatch.telemetry_record_id == TelemetryRecord.id
        ).filter(
            or_(
                SoilBatch.telemetry_record_id.is_(None),
                TelemetryRecord.is_field_soil.is_(True),
            )
        )
    if device_id:
        query = query.filter(SoilBatch.device_id == device_id)
    if zone_id is not None:
        query = query.filter(SoilBatch.zone_id == zone_id)
    if sample_status:
        query = query.filter(SoilBatch.sample_status == sample_status)
    if location_status:
        query = query.filter(SoilBatch.location_status == location_status)
    if control_epoch is not None:
        query = query.filter(SoilBatch.control_epoch == control_epoch)

    batches = query.order_by(desc(SoilBatch.id)).limit(limit).all()
    return _serialize_batches_with_metrics(db, batches, current_user)


@router.get(
    "/unlocated",
    response_model=List[SoilBatchResponse],
    summary="Danh sách lô đo đã READY nhưng chưa xác nhận vị trí (UNLOCATED, PENDING_GPS, DRAFT)",
)
def list_unlocated_soil_batches(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    zone_id: Optional[int] = Query(None, description="Lọc theo ID khu vực"),
    limit: int = Query(50, ge=1, le=200, description="Số bản ghi tối đa"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(SoilBatch).filter(
        SoilBatch.owner_user_id == current_user.id,
        SoilBatch.sample_status == "READY",
        SoilBatch.location_status.in_(["UNLOCATED", "PENDING_GPS", "DRAFT"]),
    )
    if current_user.role != "ADMIN":
        query = query.outerjoin(
            TelemetryRecord, SoilBatch.telemetry_record_id == TelemetryRecord.id
        ).filter(
            or_(
                SoilBatch.telemetry_record_id.is_(None),
                TelemetryRecord.is_field_soil.is_(True),
            )
        )
    if device_id:
        query = query.filter(SoilBatch.device_id == device_id)
    if zone_id is not None:
        query = query.filter(SoilBatch.zone_id == zone_id)

    batches = query.order_by(desc(SoilBatch.id)).limit(limit).all()
    return _serialize_batches_with_metrics(db, batches, current_user)


@router.put(
    "/{device_id}/{control_epoch}/location-draft",
    response_model=SoilBatchResponse,
    summary="Lưu tọa độ nháp GPS đã lọc cụm cho lô đo (batch_seq=0, không ghi đè CONFIRMED)",
)
def put_batch_location_draft(
    device_id: str,
    control_epoch: int,
    payload: BatchLocationDraftRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_active_device_owner(db, device_id, current_user)
    if payload.zone_id is not None:
        assert_zone_owner(db, payload.zone_id, current_user)

    if payload.accuracy_m > MAX_AUTO_GPS_ACCURACY_M:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Sai số GPS vượt ngưỡng 25.0m, từ chối lưu tọa độ nháp tự động.",
        )

    batch = (
        db.query(SoilBatch)
        .filter(
            SoilBatch.device_id == device_id,
            SoilBatch.owner_user_id == current_user.id,
            SoilBatch.control_epoch == control_epoch,
            SoilBatch.batch_seq == 0,
        )
        .with_for_update()
        .first()
    )
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy lô đo cho device={device_id}, control_epoch={control_epoch}, batch_seq=0.",
        )

    # Không bao giờ ghi đè lô đã CONFIRMED; nhả khóa hàng ngay trước khi trả về
    if batch.location_status == "CONFIRMED":
        response = _serialize_batches_with_metrics(db, [batch], current_user)[0]
        db.rollback()
        return response

    batch.lat = round(payload.lat, 7)
    batch.lon = round(payload.lon, 7)
    batch.accuracy_m = payload.accuracy_m
    batch.coord_source = payload.coord_source
    batch.location_status = "DRAFT"
    if payload.zone_id is not None:
        batch.zone_id = payload.zone_id
    batch.updated_at = datetime.now(timezone.utc)

    db.commit()
    db.refresh(batch)
    return _serialize_batches_with_metrics(db, [batch], current_user)[0]


@router.patch(
    "/{batch_id}/location",
    response_model=SoilBatchResponse,
    summary="Xác nhận vị trí (CONFIRMED), chỉnh tay (manual_pin) hoặc đặt lại UNLOCATED cho lô đo",
)
def patch_batch_location(
    batch_id: int,
    payload: BatchLocationPatchRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    batch = (
        db.query(SoilBatch)
        .filter(SoilBatch.id == batch_id)
        .with_for_update()
        .first()
    )
    if not batch:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy lô đo #{batch_id}.",
        )
    if batch.owner_user_id != current_user.id:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền chỉnh sửa vị trí của lô đo này.",
        )

    if payload.zone_id is not None:
        assert_zone_owner(db, payload.zone_id, current_user)

    now = datetime.now(timezone.utc)
    if payload.location_status == "UNLOCATED":
        batch.lat = None
        batch.lon = None
        batch.accuracy_m = None
        batch.coord_source = None
        batch.location_status = "UNLOCATED"
        batch.updated_at = now

        if batch.telemetry_record_id is not None:
            rec = (
                db.query(TelemetryRecord)
                .filter(
                    TelemetryRecord.id == batch.telemetry_record_id,
                    TelemetryRecord.owner_user_id == current_user.id,
                )
                .first()
            )
            if rec is not None:
                rec.latitude = None
                rec.longitude = None
                rec.gps_accuracy_m = None
                rec.location_accuracy_m = None
                rec.is_pinned_point = False
                rec.location_source = None
                rec.located_at = None
                rec.point_label = None
                rec.location_label = None
    else:
        assert payload.lat is not None and payload.lon is not None and payload.coord_source is not None
        batch.lat = round(payload.lat, 7)
        batch.lon = round(payload.lon, 7)
        batch.accuracy_m = payload.accuracy_m
        batch.coord_source = payload.coord_source
        batch.location_status = "CONFIRMED"
        if payload.zone_id is not None:
            batch.zone_id = payload.zone_id
        if batch.season_id is None and batch.zone_id is not None:
            batch.season_id = resolve_season_id_for_timestamp(
                db,
                batch.zone_id,
                batch.completed_at or batch.created_at or now,
                owner_user_id=current_user.id,
            )
        batch.updated_at = now

        if batch.telemetry_record_id is not None:
            rec = (
                db.query(TelemetryRecord)
                .filter(
                    TelemetryRecord.id == batch.telemetry_record_id,
                    TelemetryRecord.owner_user_id == current_user.id,
                )
                .first()
            )
            if rec is not None:
                rec.latitude = batch.lat
                rec.longitude = batch.lon
                rec.gps_accuracy_m = batch.accuracy_m
                rec.location_accuracy_m = batch.accuracy_m
                rec.location_source = batch.coord_source
                rec.is_pinned_point = True
                rec.located_at = now
                if batch.zone_id is not None:
                    rec.zone_id = batch.zone_id
                if rec.season_id is None and batch.season_id is not None:
                    rec.season_id = batch.season_id
                if payload.point_label is not None:
                    cleaned_label = payload.point_label.strip()
                    rec.point_label = cleaned_label[:60] if cleaned_label else None
                    rec.location_label = cleaned_label[:100] if cleaned_label else None
                db.flush()
                if rec.is_field_soil and rec.data_quality != "HARDWARE_ERROR" and rec.zone_id is not None:
                    auto_rebuild_zone_boundary_if_unlocked(db, rec.zone_id)

    db.commit()
    db.refresh(batch)
    return _serialize_batches_with_metrics(db, [batch], current_user)[0]
