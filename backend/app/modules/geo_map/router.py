from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import and_, desc, or_
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import (
    assert_active_device_owner,
    assert_zone_owner,
    get_current_user,
)
from app.modules.auth.models import User
from app.modules.farms.models import Device
from app.modules.geo_map.geometry import (
    build_idw_grid,
    compute_convex_hull,
    compute_polygon_area_m2,
    haversine_distance_m,
)
from app.modules.geo_map.schemas import MapCheckinRequest, MapCheckinResponse
from app.modules.geo_map.survey_geometry import SurveyInputPoint, build_survey_area_geometry
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import SoilBatch, TelemetryRecord

router = APIRouter(prefix="/map", tags=["Soil Geospatial Map"])

SUPPORTED_METRICS = {"moisture", "temperature", "ec", "ph", "nitrogen", "phosphorus", "potassium"}


@router.post(
    "/checkin",
    response_model=MapCheckinResponse,
    summary="Chốt tọa độ GPS (Kinh độ, Vĩ độ) tại điểm đo cho thiết bị",
)
def checkin_device_location(
    payload: MapCheckinRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    loc_at = payload.located_at or now
    if loc_at.tzinfo is None:
        loc_at = loc_at.replace(tzinfo=timezone.utc)

    device = assert_active_device_owner(db, payload.device_id, current_user)
    if payload.zone_id is not None:
        assert_zone_owner(db, payload.zone_id, current_user)

    attached_id: Optional[int] = None
    if payload.attach_to_latest:
        latest_q = db.query(TelemetryRecord).filter(
            TelemetryRecord.device_id == payload.device_id,
            TelemetryRecord.owner_user_id == current_user.id,
        )
        if current_user.role != "ADMIN":
            latest_q = latest_q.filter(TelemetryRecord.is_field_soil.is_(True))
        latest = latest_q.order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id)).first()
        if latest and latest.latitude is None:
            latest.latitude = round(payload.latitude, 7)
            latest.longitude = round(payload.longitude, 7)
            latest.location_accuracy_m = payload.location_accuracy_m
            latest.location_label = payload.location_label
            latest.location_source = payload.location_source
            latest.located_at = loc_at
            if payload.zone_id is not None:
                latest.zone_id = payload.zone_id
            attached_id = latest.id

    if payload.one_shot and attached_id is not None:
        device.current_location = None
    else:
        loc_payload: Dict[str, Any] = {
            "latitude": round(payload.latitude, 7),
            "longitude": round(payload.longitude, 7),
            "location_accuracy_m": payload.location_accuracy_m,
            "location_label": payload.location_label,
            "location_source": payload.location_source,
            "located_at": loc_at.isoformat(),
            "one_shot": payload.one_shot,
        }
        if payload.zone_id is not None:
            loc_payload["zone_id"] = payload.zone_id
        device.current_location = loc_payload

    db.commit()
    return MapCheckinResponse(
        device_id=payload.device_id,
        latitude=round(payload.latitude, 7),
        longitude=round(payload.longitude, 7),
        location_accuracy_m=payload.location_accuracy_m,
        location_label=payload.location_label,
        location_source=payload.location_source,
        located_at=loc_at,
        attached_record_id=attached_id,
    )


@router.delete(
    "/checkin/{device_id}",
    summary="Xóa trạng thái vị trí đang chốt của thiết bị",
)
def clear_device_location(
    device_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    device = assert_active_device_owner(db, device_id, current_user)
    device.current_location = None
    db.commit()
    return {"status": "cleared", "device_id": device_id}


@router.delete(
    "/points/{record_id}",
    summary="Gỡ bỏ vị trí của 1 điểm cụ thể khỏi bản đồ (giữ nguyên số đo cảm biến)",
)
def remove_single_map_point(
    record_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rec = db.query(TelemetryRecord).filter(TelemetryRecord.id == record_id).first()
    if not rec:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Không tìm thấy điểm đo #{record_id}.",
        )
    if rec.owner_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền gỡ vị trí điểm đo của tài khoản khác.",
        )

    cleared = 0
    if rec.latitude is not None and rec.longitude is not None:
        lat_r = round(float(rec.latitude), 6)
        lon_r = round(float(rec.longitude), 6)
        rows = (
            db.query(TelemetryRecord)
            .filter(
                TelemetryRecord.device_id == rec.device_id,
                TelemetryRecord.owner_user_id == current_user.id,
                TelemetryRecord.latitude.is_not(None),
                TelemetryRecord.longitude.is_not(None),
            )
            .all()
        )
        for row in rows:
            if row.id == record_id or (
                round(float(row.latitude), 6) == lat_r and round(float(row.longitude), 6) == lon_r
            ):
                row.latitude = None
                row.longitude = None
                row.gps_accuracy_m = None
                row.location_accuracy_m = None
                row.is_pinned_point = False
                row.point_label = None
                row.location_label = None
                row.location_source = None
                row.located_at = None
                cleared += 1

        dev = db.query(Device).filter(Device.device_id == rec.device_id).first()
        if dev and dev.owner_user_id == current_user.id and dev.current_location:
            cur_lat = dev.current_location.get("latitude")
            cur_lon = dev.current_location.get("longitude")
            if (
                cur_lat is not None
                and cur_lon is not None
                and round(float(cur_lat), 6) == lat_r
                and round(float(cur_lon), 6) == lon_r
            ):
                dev.current_location = None
        db.commit()

    return {"status": "ok", "record_id": record_id, "cleared_count": cleared}


@router.delete(
    "/points",
    summary="Gỡ bỏ hàng loạt điểm tọa độ khỏi bản đồ của người dùng hiện tại",
)
def remove_map_points(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    source: Optional[str] = Query(None, description="Lọc theo nguồn tọa độ (vd: manual_pin)"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).filter(
        TelemetryRecord.owner_user_id == current_user.id,
        TelemetryRecord.latitude.is_not(None),
        TelemetryRecord.longitude.is_not(None),
    )
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)
    if source:
        query = query.filter(TelemetryRecord.location_source == source)

    rows = query.all()
    for row in rows:
        row.latitude = None
        row.longitude = None
        row.gps_accuracy_m = None
        row.location_accuracy_m = None
        row.is_pinned_point = False
        row.point_label = None
        row.location_label = None
        row.location_source = None
        row.located_at = None

    dev_query = db.query(Device).filter(Device.owner_user_id == current_user.id)
    if device_id:
        dev_query = dev_query.filter(Device.device_id == device_id)
    for dev in dev_query.all():
        if dev.current_location and (source is None or dev.current_location.get("location_source") == source):
            dev.current_location = None

    db.commit()
    return {"status": "ok", "cleared_count": len(rows)}


@router.get(
    "/geojson",
    summary="Xuất GeoJSON bản đồ khu đất (đa giác Convex Hull, diện tích m², điểm đo & lưới nội suy IDW)",
)
def get_soil_map_geojson(
    device_id: Optional[str] = Query(None, description="Lọc theo thiết bị (bỏ trống để gộp nhiều thiết bị)"),
    session_id: Optional[int] = Query(None, description="Lọc theo phiên đo"),
    metric: str = Query("moisture", description="Chỉ số dùng cho nội suy IDW (moisture, ph, ec, temperature)"),
    limit: int = Query(200, ge=1, le=1000),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    selected_metric = metric if metric in SUPPORTED_METRICS else "moisture"

    query = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.owner_user_id == current_user.id,
            TelemetryRecord.is_field_soil.is_(True),
            TelemetryRecord.latitude.is_not(None),
            TelemetryRecord.longitude.is_not(None),
            TelemetryRecord.data_quality.notin_(["HARDWARE_ERROR", "AIR_IDLE"]),
        )
        .order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id))
    )
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)
    if session_id is not None:
        query = query.filter(TelemetryRecord.session_id == session_id)

    rows = query.limit(limit).all()

    seen_coords: Dict[Tuple[float, float], TelemetryRecord] = {}
    for r in rows:
        key = (round(float(r.latitude), 6), round(float(r.longitude), 6))
        if key not in seen_coords:
            seen_coords[key] = r

    unique_records = list(seen_coords.values())
    features: List[Dict[str, Any]] = []
    point_dicts: List[Dict[str, Any]] = []
    coords_lon_lat: List[Tuple[float, float]] = []

    for r in unique_records:
        lon, lat = float(r.longitude), float(r.latitude)
        coords_lon_lat.append((lon, lat))
        props = {
            "id": r.id,
            "device_id": r.device_id,
            "location_label": r.location_label or f"Điểm #{r.id}",
            "location_source": r.location_source,
            "location_accuracy_m": r.location_accuracy_m,
            "located_at": r.located_at.isoformat() if r.located_at else None,
            "created_at": r.created_at.isoformat() if r.created_at else None,
            "sample_count": r.sample_count,
            "data_quality": r.data_quality,
            "moisture": r.moisture,
            "temperature": r.temperature,
            "ec": r.ec,
            "ph": r.ph,
            "nitrogen": r.nitrogen,
            "phosphorus": r.phosphorus,
            "potassium": r.potassium,
            "latitude": lat,
            "longitude": lon,
        }
        point_dicts.append(props)
        features.append({
            "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [lon, lat]},
            "properties": props,
        })

    n_pts = len(coords_lon_lat)
    geometry_mode = "empty"
    area_m2 = 0.0
    distance_m = 0.0
    idw_grid: List[Dict[str, Any]] = []

    if n_pts == 1:
        geometry_mode = "point"
    elif n_pts == 2:
        geometry_mode = "line"
        distance_m = round(haversine_distance_m(coords_lon_lat[0], coords_lon_lat[1]), 2)
        features.insert(0, {
            "type": "Feature",
            "geometry": {
                "type": "LineString",
                "coordinates": [[coords_lon_lat[0][0], coords_lon_lat[0][1]], [coords_lon_lat[1][0], coords_lon_lat[1][1]]],
            },
            "properties": {"feature_role": "boundary_line", "distance_m": distance_m},
        })
    elif n_pts >= 3:
        hull = compute_convex_hull(coords_lon_lat)
        if len(hull) >= 3:
            geometry_mode = "polygon"
            area_m2 = compute_polygon_area_m2(hull)
            closed_ring = [[p[0], p[1]] for p in hull] + [[hull[0][0], hull[0][1]]]
            features.insert(0, {
                "type": "Feature",
                "geometry": {"type": "Polygon", "coordinates": [closed_ring]},
                "properties": {"feature_role": "boundary_polygon", "area_m2": area_m2, "vertices": len(hull)},
            })
            idw_grid = build_idw_grid(point_dicts, hull, metric=selected_metric, resolution=10)
        else:
            geometry_mode = "line"
            distance_m = round(haversine_distance_m(hull[0], hull[-1]), 2)
            features.insert(0, {
                "type": "Feature",
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[hull[0][0], hull[0][1]], [hull[-1][0], hull[-1][1]]],
                },
                "properties": {"feature_role": "boundary_line", "distance_m": distance_m},
            })

    return {
        "geometry_mode": geometry_mode,
        "point_count": n_pts,
        "area_m2": area_m2,
        "distance_m": distance_m,
        "metric": selected_metric,
        "idw_grid": idw_grid,
        "geojson": {"type": "FeatureCollection", "features": features},
    }


@router.get(
    "/survey-area",
    summary="Dựng vùng khảo sát đất trên hệ phẳng cục bộ AEQD (ranh giới bo tròn, diện tích m², Voronoi & điểm đo)",
)
def get_survey_area(
    zone_id: Optional[int] = Query(None, description="Lọc theo khu vực (zone)"),
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    session_id: Optional[int] = Query(None, description="Lọc theo phiên đo"),
    buffer_m: float = Query(1.5, ge=0.5, le=5.0, description="Bán kính đệm bo tròn (m)"),
    use_concave: bool = Query(False, description="Bật đa giác lõm Concave Hull khi >= 8 điểm"),
    concave_ratio: float = Query(0.45, ge=0.1, le=1.0, description="Hệ số tỉ lệ Concave Hull"),
    exclude_outliers: bool = Query(False, description="Loại bỏ điểm ngoại lai (> 25 m) khỏi hull/Voronoi"),
    metric: str = Query("moisture", description="Chỉ số gán màu các ô Voronoi"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    if zone_id is not None:
        assert_zone_owner(db, zone_id, current_user)

    selected_metric = metric if metric in SUPPORTED_METRICS else "moisture"

    query = (
        db.query(SoilBatch, TelemetryRecord)
        .join(TelemetryRecord, SoilBatch.telemetry_record_id == TelemetryRecord.id)
        .filter(
            SoilBatch.owner_user_id == current_user.id,
            TelemetryRecord.owner_user_id == current_user.id,
            TelemetryRecord.is_field_soil.is_(True),
            SoilBatch.sample_status == "READY",
            SoilBatch.location_status == "CONFIRMED",
            SoilBatch.lat.is_not(None),
            SoilBatch.lon.is_not(None),
            SoilBatch.coord_source.in_(["gps_filtered", "gps_web", "manual_pin"]),
            TelemetryRecord.data_quality.notin_(["HARDWARE_ERROR", "AIR_IDLE"]),
            or_(
                SoilBatch.coord_source == "manual_pin",
                and_(SoilBatch.accuracy_m.is_not(None), SoilBatch.accuracy_m <= 25.0),
            ),
        )
        .order_by(desc(TelemetryRecord.created_at), desc(SoilBatch.id))
    )

    if zone_id is not None:
        query = query.filter(SoilBatch.zone_id == zone_id)
    if device_id:
        query = query.filter(SoilBatch.device_id == device_id)
    if session_id is not None:
        query = query.filter(SoilBatch.session_id == session_id)

    rows = query.all()

    telemetry_ids = [rec.id for _, rec in rows]
    eval_by_telemetry: Dict[int, AIEvaluation] = {}
    if telemetry_ids:
        tel_evals = (
            db.query(AIEvaluation)
            .filter(
                AIEvaluation.telemetry_id.in_(telemetry_ids),
                AIEvaluation.owner_user_id == current_user.id,
            )
            .distinct(AIEvaluation.telemetry_id)
            .order_by(AIEvaluation.telemetry_id, desc(AIEvaluation.created_at), desc(AIEvaluation.id))
            .all()
        )
        eval_by_telemetry = {e.telemetry_id: e for e in tel_evals if e.telemetry_id is not None}

    survey_points: List[SurveyInputPoint] = []
    for batch, rec in rows:
        eval_row = eval_by_telemetry.get(rec.id)
        ai_summary = (
            {
                "evaluation_id": eval_row.id,
                "health_code": eval_row.health_code,
                "health_score": eval_row.health_score,
                "soil_profile_code": eval_row.soil_profile_code,
                "risk_level": eval_row.risk_level,
                "recommended_crops": eval_row.recommended_crops,
                "action_plan": eval_row.action_plan,
            }
            if eval_row
            else None
        )
        measured_dt = batch.completed_at or rec.created_at
        survey_points.append(
            SurveyInputPoint(
                batch_id=batch.id,
                telemetry_record_id=rec.id,
                lat=float(batch.lat),
                lon=float(batch.lon),
                accuracy_m=float(batch.accuracy_m) if batch.accuracy_m is not None else None,
                coord_source=str(batch.coord_source),
                measured_at=measured_dt.isoformat() if measured_dt else None,
                metrics={
                    "moisture": rec.moisture,
                    "temperature": rec.temperature,
                    "ec": rec.ec,
                    "ph": rec.ph,
                    "nitrogen": rec.nitrogen,
                    "phosphorus": rec.phosphorus,
                    "potassium": rec.potassium,
                },
                ai_summary=ai_summary,
                environment_label=rec.environment_label,
                point_label=rec.point_label or rec.location_label or f"Lô #{batch.id}",
            )
        )

    result = build_survey_area_geometry(
        points=survey_points,
        buffer_m=buffer_m,
        use_concave=use_concave,
        concave_ratio=concave_ratio,
        exclude_outliers=exclude_outliers,
        metric=selected_metric,
    )
    result["metric"] = selected_metric
    return result
