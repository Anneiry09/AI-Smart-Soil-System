from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_admin_auth
from app.modules.farms.models import Device, Zone
from app.modules.geo_map.geometry import (
    build_idw_grid,
    compute_convex_hull,
    compute_polygon_area_m2,
    haversine_distance_m,
)
from app.modules.geo_map.schemas import MapCheckinRequest, MapCheckinResponse
from app.modules.telemetry.models import TelemetryRecord

router = APIRouter(prefix="/map", tags=["Soil Geospatial Map"])

SUPPORTED_METRICS = {"moisture", "temperature", "ec", "ph", "nitrogen", "phosphorus", "potassium"}


@router.post(
    "/checkin",
    response_model=MapCheckinResponse,
    summary="Chốt tọa độ GPS (Kinh độ, Vĩ độ) tại điểm đo cho thiết bị",
    dependencies=[Depends(require_admin_auth)],
)
def checkin_device_location(payload: MapCheckinRequest, db: Session = Depends(get_db)):
    now = datetime.now(timezone.utc)
    loc_at = payload.located_at or now
    if loc_at.tzinfo is None:
        loc_at = loc_at.replace(tzinfo=timezone.utc)

    if payload.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == payload.zone_id).first()
        if not zone:
            raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    device = db.query(Device).filter(Device.device_id == payload.device_id).first()
    if not device:
        device = Device(device_id=payload.device_id, name=payload.device_id, calibration_config={})
        db.add(device)
        db.flush()

    attached_id: Optional[int] = None
    if payload.attach_to_latest:
        latest = (
            db.query(TelemetryRecord)
            .filter(TelemetryRecord.device_id == payload.device_id)
            .order_by(desc(TelemetryRecord.created_at))
            .first()
        )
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

    # Nếu one_shot và đã gắn xong vào bản ghi mới nhất thì không để treo current_location nữa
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
    dependencies=[Depends(require_admin_auth)],
)
def clear_device_location(device_id: str, db: Session = Depends(get_db)):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if device:
        device.current_location = None
        db.commit()
    return {"status": "cleared", "device_id": device_id}


@router.delete(
    "/points/{record_id}",
    summary="Gỡ bỏ vị trí của 1 điểm cụ thể khỏi bản đồ (giữ nguyên số đo cảm biến)",
    dependencies=[Depends(require_admin_auth)],
)
def remove_single_map_point(record_id: int, db: Session = Depends(get_db)):
    rec = db.query(TelemetryRecord).filter(TelemetryRecord.id == record_id).first()
    if not rec:
        return {"status": "not_found", "cleared_count": 0}

    # Gỡ tọa độ trên tất cả các bản ghi trùng tọa độ này của cùng thiết bị (nếu trước đó bị dính nhiều dòng)
    cleared = 0
    if rec.latitude is not None and rec.longitude is not None:
        lat_r = round(float(rec.latitude), 6)
        lon_r = round(float(rec.longitude), 6)
        rows = (
            db.query(TelemetryRecord)
            .filter(
                TelemetryRecord.device_id == rec.device_id,
                TelemetryRecord.latitude.is_not(None),
                TelemetryRecord.longitude.is_not(None),
            )
            .all()
        )
        for row in rows:
            if row.id == record_id or (round(float(row.latitude), 6) == lat_r and round(float(row.longitude), 6) == lon_r):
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
        if dev and dev.current_location:
            cur_lat = dev.current_location.get("latitude")
            cur_lon = dev.current_location.get("longitude")
            if cur_lat is not None and cur_lon is not None and round(float(cur_lat), 6) == lat_r and round(float(cur_lon), 6) == lon_r:
                dev.current_location = None
        db.commit()

    return {"status": "ok", "record_id": record_id, "cleared_count": cleared}


@router.delete(
    "/points",
    summary="Gỡ bỏ hàng loạt điểm tọa độ khỏi bản đồ (mặc định có thể lọc theo source=manual_pin)",
    dependencies=[Depends(require_admin_auth)],
)
def remove_map_points(
    device_id: Optional[str] = Query(None, description="Lọc theo mã thiết bị"),
    source: Optional[str] = Query(None, description="Lọc theo nguồn tọa độ (vd: manual_pin)"),
    db: Session = Depends(get_db),
):
    query = db.query(TelemetryRecord).filter(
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

    # Đồng thời xóa current_location đang treo trên device nếu khớp nguồn
    dev_query = db.query(Device)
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
    db: Session = Depends(get_db),
):
    selected_metric = metric if metric in SUPPORTED_METRICS else "moisture"

    query = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.latitude.is_not(None),
            TelemetryRecord.longitude.is_not(None),
            TelemetryRecord.data_quality.notin_(["HARDWARE_ERROR", "AIR_IDLE"]),
        )
        .order_by(desc(TelemetryRecord.created_at))
    )
    if device_id:
        query = query.filter(TelemetryRecord.device_id == device_id)
    if session_id is not None:
        query = query.filter(TelemetryRecord.session_id == session_id)

    rows = query.limit(limit).all()

    # Giữ bản ghi mới nhất cho mỗi tọa độ duy nhất (tránh chồng chéo hàng chục điểm tại cùng 1 góc)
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
