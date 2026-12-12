from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import asc, desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import generate_device_api_key, hash_api_key, require_admin_auth
from app.modules.farms.models import Device, Farm, Zone
from app.modules.farms.schemas import (
    BoundaryLockUpdate,
    BoundaryRebuildRequest,
    DeviceCalibrationUpdate,
    DeviceLocationUpdate,
    DeviceRegisterRequest,
    DeviceResponse,
    FarmCreate,
    FarmResponse,
    ManualBoundaryUpdate,
    WifiCommandAckRequest,
    WifiCommandCreate,
    WifiCommandResponse,
    WifiOverviewResponse,
    WifiSyncRequest,
    ZoneCreate,
    ZoneResponse,
    ZoneWithFarmResponse,
)
from app.modules.farms.wifi_service import (
    ack_wifi_command,
    enqueue_wifi_command,
    get_device_wifi_overview,
    sync_device_wifi_status,
)
from app.modules.geo_map.geometry import (
    compute_convex_hull,
    compute_spherical_area_m2,
    has_self_intersection,
)
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.control_service import apply_device_control_command, get_device_control_state
from app.modules.telemetry.models import TelemetryRecord
from app.modules.telemetry.schemas import DeviceControlCommand, DeviceControlState

router = APIRouter(prefix="/farms", tags=["Farms & Devices"])


@router.get("/", response_model=List[FarmResponse], summary="Danh sách trang trại / vườn")
def list_farms(db: Session = Depends(get_db)):
    return db.query(Farm).order_by(Farm.id.asc()).all()


@router.post(
    "/",
    response_model=FarmResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo vườn mới",
    dependencies=[Depends(require_admin_auth)],
)
def create_farm(payload: FarmCreate, db: Session = Depends(get_db)):
    farm = Farm(**payload.model_dump())
    db.add(farm)
    db.commit()
    db.refresh(farm)
    return farm


@router.get("/zones", response_model=List[ZoneWithFarmResponse], summary="Danh sách toàn bộ lô/khu vực kèm tên trang trại")
def list_all_zones(db: Session = Depends(get_db)):
    rows = (
        db.query(Zone, Farm.name.label("farm_name"))
        .join(Farm, Zone.farm_id == Farm.id)
        .order_by(Farm.id.asc(), Zone.id.asc())
        .all()
    )
    return [
        ZoneWithFarmResponse(
            id=zone.id,
            farm_id=zone.farm_id,
            farm_name=farm_name,
            name=zone.name,
            crop_type=zone.crop_type,
            soil_type=zone.soil_type,
            notes=zone.notes,
            boundary_geojson=zone.boundary_geojson,
            area_m2=zone.area_m2,
            boundary_source=zone.boundary_source or "auto",
            boundary_locked=bool(zone.boundary_locked),
            created_at=zone.created_at,
        )
        for zone, farm_name in rows
    ]


@router.post(
    "/{farm_id}/zones",
    response_model=ZoneResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo lô/khu vực trồng trong vườn",
    dependencies=[Depends(require_admin_auth)],
)
def create_zone(farm_id: int, payload: ZoneCreate, db: Session = Depends(get_db)):
    farm = db.query(Farm).filter(Farm.id == farm_id).first()
    if not farm:
        raise HTTPException(status_code=404, detail="Không tìm thấy vườn")
    zone = Zone(farm_id=farm_id, **payload.model_dump())
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


@router.get("/{farm_id}/zones", response_model=List[ZoneResponse], summary="Danh sách lô/khu vực trong vườn")
def list_zones(farm_id: int, db: Session = Depends(get_db)):
    return db.query(Zone).filter(Zone.farm_id == farm_id).order_by(Zone.id.asc()).all()


@router.post(
    "/devices",
    response_model=DeviceResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Đăng ký hoặc cập nhật thiết bị ESP32",
    dependencies=[Depends(require_admin_auth)],
)
def register_device(payload: DeviceRegisterRequest, db: Session = Depends(get_db)):
    if payload.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == payload.zone_id).first()
        if not zone:
            raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    existing = db.query(Device).filter(Device.device_id == payload.device_id).first()
    plain_key = generate_device_api_key() if payload.issue_api_key else None

    if existing:
        existing.name = payload.name
        existing.zone_id = payload.zone_id
        if payload.firmware_version is not None:
            existing.firmware_version = payload.firmware_version
        if plain_key:
            existing.api_key_hash = hash_api_key(plain_key)
        db.commit()
        db.refresh(existing)
        resp = DeviceResponse.model_validate(existing)
        resp.plain_api_key = plain_key
        return resp

    device = Device(
        device_id=payload.device_id,
        name=payload.name,
        zone_id=payload.zone_id,
        firmware_version=payload.firmware_version,
        api_key_hash=hash_api_key(plain_key) if plain_key else None,
        calibration_config={},
    )
    db.add(device)
    db.commit()
    db.refresh(device)
    resp = DeviceResponse.model_validate(device)
    resp.plain_api_key = plain_key
    return resp


@router.get("/devices", response_model=List[DeviceResponse], summary="Danh sách thiết bị ESP32")
def list_devices(db: Session = Depends(get_db)):
    return db.query(Device).order_by(Device.id.asc()).all()


@router.patch(
    "/devices/{device_id}/calibration",
    response_model=DeviceResponse,
    summary="Cập nhật hệ số hiệu chuẩn cảm biến",
    dependencies=[Depends(require_admin_auth)],
)
def update_device_calibration(
    device_id: str,
    payload: DeviceCalibrationUpdate,
    db: Session = Depends(get_db),
):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị")

    new_cfg = dict(device.calibration_config or {})
    updates = payload.model_dump(exclude_none=True)
    new_cfg.update(updates)
    device.calibration_config = new_cfg
    db.commit()
    db.refresh(device)
    return device


@router.patch(
    "/devices/{device_id}/location",
    response_model=DeviceResponse,
    summary="Cập nhật chế độ triển khai (PORTABLE/FIXED) và tọa độ cố định cho thiết bị",
    dependencies=[Depends(require_admin_auth)],
)
def update_device_location(
    device_id: str,
    payload: DeviceLocationUpdate,
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    if payload.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == payload.zone_id).first()
        if not zone:
            raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        device = Device(device_id=device_id, name=device_id, calibration_config={})
        db.add(device)
        db.flush()

    device.deployment_mode = payload.deployment_mode
    if payload.zone_id is not None:
        device.zone_id = payload.zone_id
    if payload.deployment_mode == "FIXED":
        if payload.latitude is None or payload.longitude is None:
            raise HTTPException(status_code=400, detail="Chế độ FIXED yêu cầu nhập đầy đủ latitude và longitude.")
        device.latitude = round(payload.latitude, 7)
        device.longitude = round(payload.longitude, 7)
        device.location_updated_at = now
    else:
        # Chuyển về PORTABLE: không tự gán tọa độ cho gói tin chạy nền nữa
        device.latitude = payload.latitude
        device.longitude = payload.longitude
        device.location_updated_at = now

    db.commit()
    db.refresh(device)
    return device


def _collect_zone_points_for_boundary(db: Session, zone_id: int) -> List[Tuple[float, float]]:
    """Thu thập tọa độ (lon, lat) từ các điểm đã chốt (PORTABLE) và thiết bị FIXED thuộc zone."""
    coords: List[Tuple[float, float]] = []

    pinned_rows = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.zone_id == zone_id,
            TelemetryRecord.is_pinned_point.is_(True),
            TelemetryRecord.latitude.is_not(None),
            TelemetryRecord.longitude.is_not(None),
        )
        .order_by(asc(TelemetryRecord.located_at), asc(TelemetryRecord.id))
        .all()
    )
    for r in pinned_rows:
        pt = (float(r.longitude), float(r.latitude))
        if pt not in coords:
            coords.append(pt)

    fixed_devices = (
        db.query(Device)
        .filter(
            Device.zone_id == zone_id,
            Device.deployment_mode == "FIXED",
            Device.latitude.is_not(None),
            Device.longitude.is_not(None),
        )
        .order_by(asc(Device.id))
        .all()
    )
    for d in fixed_devices:
        pt = (float(d.longitude), float(d.latitude))
        if pt not in coords:
            coords.append(pt)

    return coords


@router.post(
    "/zones/{zone_id}/boundary/rebuild",
    summary="Dựng lại đa giác ranh giới khu đất (ordered hoặc convex_hull) & tính diện tích trắc địa m²",
    dependencies=[Depends(require_admin_auth)],
)
def rebuild_zone_boundary(
    zone_id: int,
    payload: BoundaryRebuildRequest,
    db: Session = Depends(get_db),
):
    zone = db.query(Zone).filter(Zone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    if zone.boundary_locked and not payload.force:
        raise HTTPException(
            status_code=409,
            detail="Ranh giới khu đất đang bị khóa. Hãy mở khóa ranh giới trước khi dựng lại (hoặc truyền force=true).",
        )

    coords = _collect_zone_points_for_boundary(db, zone_id)
    if len(coords) < 3:
        raise HTTPException(
            status_code=400,
            detail=f"Cần tối thiểu 3 điểm tọa độ phân biệt trong khu vực để dựng đa giác (hiện có {len(coords)} điểm).",
        )

    if payload.mode == "convex_hull":
        ring = compute_convex_hull(coords)
        if len(ring) < 3:
            raise HTTPException(status_code=400, detail="Các điểm đo thẳng hàng, không thể dựng đa giác bao lồi.")
    else:
        ring = coords
        if has_self_intersection(ring):
            raise HTTPException(
                status_code=400,
                detail="Thứ tự chốt điểm tạo thành đa giác tự cắt. Hãy chọn chế độ Bao lồi (convex_hull) hoặc vẽ ranh giới thủ công.",
            )

    area_m2 = compute_spherical_area_m2(ring)
    if area_m2 <= 0:
        raise HTTPException(
            status_code=400,
            detail="Các điểm đo thẳng hàng hoặc có diện tích bằng 0, không thể dựng đa giác.",
        )

    closed_ring = [[p[0], p[1]] for p in ring] + [[ring[0][0], ring[0][1]]]
    boundary_geojson = {
        "type": "Polygon",
        "coordinates": [closed_ring],
    }

    zone.boundary_geojson = boundary_geojson
    zone.area_m2 = area_m2
    zone.boundary_source = "auto"
    zone.boundary_locked = False
    db.commit()
    db.refresh(zone)

    return {
        "zone_id": zone.id,
        "zone_name": zone.name,
        "mode": payload.mode,
        "boundary_source": zone.boundary_source,
        "boundary_locked": bool(zone.boundary_locked),
        "vertex_count": len(ring),
        "area_m2": area_m2,
        "area_ha": round(area_m2 / 10000.0, 4),
        "boundary_geojson": boundary_geojson,
    }


@router.put(
    "/zones/{zone_id}/boundary",
    summary="Lưu đa giác ranh giới khu đất vẽ thủ công (hỗ trợ hình lõm, chống tự cắt)",
    dependencies=[Depends(require_admin_auth)],
)
def update_zone_manual_boundary(
    zone_id: int,
    payload: ManualBoundaryUpdate,
    db: Session = Depends(get_db),
):
    zone = db.query(Zone).filter(Zone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    ring: List[Tuple[float, float]] = []
    for pt in payload.coordinates:
        coord = (round(float(pt[0]), 7), round(float(pt[1]), 7))
        if not ring or ring[-1] != coord:
            ring.append(coord)
    while len(ring) > 1 and ring[-1] == ring[0]:
        ring.pop()

    if len(ring) < 3 or len(set(ring)) < 3:
        raise HTTPException(
            status_code=400,
            detail="Cần tối thiểu 3 đỉnh phân biệt để tạo đa giác ranh giới.",
        )

    if has_self_intersection(ring):
        raise HTTPException(
            status_code=400,
            detail="Đa giác ranh giới bị tự cắt. Vui lòng sắp xếp lại thứ tự đỉnh không cắt nhau.",
        )

    area_m2 = compute_spherical_area_m2(ring)
    if area_m2 <= 0:
        raise HTTPException(
            status_code=400,
            detail="Các đỉnh thẳng hàng hoặc diện tích bằng 0, không thể lưu ranh giới.",
        )

    closed_ring = [[p[0], p[1]] for p in ring] + [[ring[0][0], ring[0][1]]]
    boundary_geojson = {
        "type": "Polygon",
        "coordinates": [closed_ring],
    }

    zone.boundary_geojson = boundary_geojson
    zone.area_m2 = area_m2
    zone.boundary_source = "manual"
    zone.boundary_locked = payload.boundary_locked
    db.commit()
    db.refresh(zone)

    return {
        "zone_id": zone.id,
        "zone_name": zone.name,
        "boundary_source": zone.boundary_source,
        "boundary_locked": bool(zone.boundary_locked),
        "vertex_count": len(ring),
        "area_m2": area_m2,
        "area_ha": round(area_m2 / 10000.0, 4),
        "boundary_geojson": boundary_geojson,
    }


@router.patch(
    "/zones/{zone_id}/boundary/lock",
    summary="Khóa hoặc mở khóa ranh giới khu đất (chống ghi đè khi dựng lại tự động)",
    dependencies=[Depends(require_admin_auth)],
)
def set_zone_boundary_lock(
    zone_id: int,
    payload: BoundaryLockUpdate,
    db: Session = Depends(get_db),
):
    zone = db.query(Zone).filter(Zone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    zone.boundary_locked = payload.boundary_locked
    db.commit()
    db.refresh(zone)

    return {
        "zone_id": zone.id,
        "zone_name": zone.name,
        "boundary_source": zone.boundary_source or "auto",
        "boundary_locked": bool(zone.boundary_locked),
    }


@router.get(
    "/zones/{zone_id}/map-summary",
    summary="Lấy tổng quan bản đồ khu đất: đa giác ranh giới, diện tích, các điểm đo & đánh giá AI mới nhất",
)
def get_zone_map_summary(zone_id: int, db: Session = Depends(get_db)):
    zone = db.query(Zone).filter(Zone.id == zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    # 1. Các điểm đã chốt (chế độ PORTABLE)
    pinned_rows = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.zone_id == zone_id,
            TelemetryRecord.is_pinned_point.is_(True),
            TelemetryRecord.latitude.is_not(None),
            TelemetryRecord.longitude.is_not(None),
        )
        .order_by(asc(TelemetryRecord.located_at), asc(TelemetryRecord.id))
        .all()
    )

    # 2. Bản ghi mới nhất của từng thiết bị FIXED thuộc zone (1 query DISTINCT ON thay cho vòng lặp N+1)
    fixed_device_ids = [
        row[0]
        for row in db.query(Device.device_id)
        .filter(
            Device.zone_id == zone_id,
            Device.deployment_mode == "FIXED",
            Device.latitude.is_not(None),
            Device.longitude.is_not(None),
        )
        .all()
    ]
    fixed_latest_rows: List[TelemetryRecord] = []
    if fixed_device_ids:
        fixed_latest_rows = (
            db.query(TelemetryRecord)
            .filter(
                TelemetryRecord.device_id.in_(fixed_device_ids),
                TelemetryRecord.latitude.is_not(None),
                TelemetryRecord.longitude.is_not(None),
            )
            .distinct(TelemetryRecord.device_id)
            .order_by(TelemetryRecord.device_id, desc(TelemetryRecord.created_at), desc(TelemetryRecord.id))
            .all()
        )

    combined_records: List[TelemetryRecord] = list(pinned_rows)
    seen_ids = {r.id for r in combined_records}
    for r in fixed_latest_rows:
        if r.id not in seen_ids:
            combined_records.append(r)

    # 3. Nạp đánh giá AI theo lô (tối đa 2 câu DISTINCT ON thay cho 2N query trong vòng lặp)
    record_ids = [r.id for r in combined_records]
    eval_by_telemetry: Dict[int, AIEvaluation] = {}
    if record_ids:
        tel_evals = (
            db.query(AIEvaluation)
            .filter(AIEvaluation.telemetry_id.in_(record_ids))
            .distinct(AIEvaluation.telemetry_id)
            .order_by(AIEvaluation.telemetry_id, desc(AIEvaluation.created_at), desc(AIEvaluation.id))
            .all()
        )
        eval_by_telemetry = {e.telemetry_id: e for e in tel_evals if e.telemetry_id is not None}

    missing_device_ids = list({r.device_id for r in combined_records if r.id not in eval_by_telemetry})
    eval_by_device: Dict[str, AIEvaluation] = {}
    if missing_device_ids:
        dev_evals = (
            db.query(AIEvaluation)
            .filter(AIEvaluation.device_id.in_(missing_device_ids))
            .distinct(AIEvaluation.device_id)
            .order_by(AIEvaluation.device_id, desc(AIEvaluation.created_at), desc(AIEvaluation.id))
            .all()
        )
        eval_by_device = {e.device_id: e for e in dev_evals}

    points_out: List[Dict[str, Any]] = []
    for r in combined_records:
        eval_row: Optional[AIEvaluation] = eval_by_telemetry.get(r.id) or eval_by_device.get(r.device_id)

        ai_summary = None
        if eval_row:
            ai_summary = {
                "evaluation_id": eval_row.id,
                "health_code": eval_row.health_code,
                "health_score": eval_row.health_score,
                "soil_profile_code": eval_row.soil_profile_code,
                "risk_level": eval_row.risk_level,
                "recommended_crops": eval_row.recommended_crops,
                "action_plan": eval_row.action_plan,
            }

        points_out.append({
            "id": r.id,
            "device_id": r.device_id,
            "zone_id": r.zone_id,
            "is_pinned_point": r.is_pinned_point,
            "point_label": r.point_label or r.location_label or f"Điểm #{r.id}",
            "latitude": r.latitude,
            "longitude": r.longitude,
            "gps_accuracy_m": r.gps_accuracy_m if r.gps_accuracy_m is not None else r.location_accuracy_m,
            "location_source": r.location_source,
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
            "ai_evaluation": ai_summary,
        })

    return {
        "zone_id": zone.id,
        "zone_name": zone.name,
        "crop_type": zone.crop_type,
        "soil_type": zone.soil_type,
        "area_m2": zone.area_m2,
        "area_ha": round(zone.area_m2 / 10000.0, 4) if zone.area_m2 is not None else None,
        "boundary_source": zone.boundary_source or "auto",
        "boundary_locked": bool(zone.boundary_locked),
        "boundary_geojson": zone.boundary_geojson,
        "point_count": len(points_out),
        "points": points_out,
    }


@router.get(
    "/devices/{device_id}/control",
    response_model=DeviceControlState,
    summary="ESP32/Web/App đọc trạng thái bật-tắt đo của thiết bị (HTTP Polling)",
)
def read_device_control(
    device_id: str,
    heartbeat: bool = Query(
        True,
        description="ESP32 giữ true để cập nhật last_seen_at; Web/App truyền false để chỉ đọc trạng thái",
    ),
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    return get_device_control_state(
        db=db,
        device_id=device_id,
        touch_last_seen=heartbeat,
        x_device_key=x_device_key,
    )


@router.post(
    "/devices/{device_id}/control",
    response_model=DeviceControlState,
    summary="Bật đo liên tục, đo 1 lô 10 mẫu tự tắt, hoặc tắt/tạm dừng ESP32",
    dependencies=[Depends(require_admin_auth)],
)
def update_device_control(
    device_id: str,
    payload: DeviceControlCommand,
    db: Session = Depends(get_db),
):
    return apply_device_control_command(db=db, device_id=device_id, cmd=payload)


@router.get(
    "/devices/{device_id}/wifi",
    response_model=WifiOverviewResponse,
    summary="Xem trạng thái Wi-Fi hiện tại và danh sách lệnh Wi-Fi gần nhất của ESP32",
)
def read_device_wifi(
    device_id: str,
    db: Session = Depends(get_db),
):
    return get_device_wifi_overview(db=db, device_id=device_id)


@router.post(
    "/devices/{device_id}/wifi/commands",
    response_model=WifiCommandResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Gửi lệnh quản lý Wi-Fi từ xa cho ESP32 (add / switch / forget)",
    dependencies=[Depends(require_admin_auth)],
)
def create_device_wifi_command(
    device_id: str,
    payload: WifiCommandCreate,
    db: Session = Depends(get_db),
):
    return enqueue_wifi_command(db=db, device_id=device_id, payload=payload)


@router.post(
    "/devices/{device_id}/wifi/sync",
    summary="ESP32 đồng bộ trạng thái kết nối Wi-Fi và danh sách SSID đã lưu",
)
def sync_device_wifi(
    device_id: str,
    payload: WifiSyncRequest,
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    wifi_status = sync_device_wifi_status(
        db=db,
        device_id=device_id,
        payload=payload,
        x_device_key=x_device_key,
    )
    return {"status": "ok", "wifi_status": wifi_status}


@router.post(
    "/devices/{device_id}/wifi/commands/{command_id}/ack",
    response_model=WifiCommandResponse,
    summary="ESP32 xác nhận kết quả thực thi lệnh Wi-Fi (xóa sạch mật khẩu ngay sau ACK)",
)
def ack_device_wifi_command(
    device_id: str,
    command_id: int,
    payload: WifiCommandAckRequest,
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    db: Session = Depends(get_db),
):
    return ack_wifi_command(
        db=db,
        device_id=device_id,
        command_id=command_id,
        payload=payload,
        x_device_key=x_device_key,
    )
