from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple, Union

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import asc, desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.modules.auth.dependencies import (
    assert_active_device_owner,
    assert_farm_owner,
    assert_zone_owner,
    extract_bearer_token,
    get_current_user,
)
from app.modules.auth.models import User
from app.modules.farms.boundary_service import collect_zone_points_for_boundary
from app.modules.farms.models import Device, Farm, Zone
from app.modules.farms.schemas import (
    BoundaryLockUpdate,
    BoundaryRebuildRequest,
    CropSeasonCompleteRequest,
    CropSeasonCreate,
    CropSeasonDetailResponse,
    CropSeasonStageTransition,
    CropSeasonSummary,
    CropSeasonUpdate,
    DeviceLocationUpdate,
    DeviceResponse,
    FarmCreate,
    FarmResponse,
    ManualBoundaryUpdate,
    QuickZoneCreate,
    SeasonCompareResponse,
    WifiCommandAckRequest,
    WifiCommandCreate,
    WifiCommandResponse,
    WifiOverviewResponse,
    WifiSyncRequest,
    ZoneCreate,
    ZoneResponse,
    ZoneUpdate,
    ZoneWithFarmResponse,
)
from app.modules.farms.seasons_service import (
    compare_zone_seasons,
    complete_crop_season,
    get_active_season_for_zone,
    get_active_seasons_map,
    list_zone_seasons_with_stats,
    serialize_season_detail,
    serialize_season_summary,
    start_crop_season,
    sync_zone_crop_change_with_season,
    transition_season_stage,
    update_crop_season,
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
from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.control_service import (
    apply_device_control_command,
    get_device_control_state,
    get_hardware_control_state,
)
from app.modules.telemetry.models import TelemetryRecord
from app.modules.telemetry.schemas import (
    DeviceControlCommand,
    DeviceControlState,
    Esp32HardwareControlResponse,
)
from app.modules.telemetry.session_models import MeasurementSession

router = APIRouter(prefix="/farms", tags=["Farms & Devices"])


@router.get("/", response_model=List[FarmResponse], summary="Danh sách trang trại / vườn của người dùng")
def list_farms(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(Farm)
        .filter(Farm.owner_user_id == current_user.id)
        .order_by(Farm.id.asc())
        .all()
    )


@router.post(
    "/",
    response_model=FarmResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo vườn mới",
)
def create_farm(
    payload: FarmCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    farm = Farm(owner_user_id=current_user.id, **payload.model_dump())
    db.add(farm)
    db.commit()
    db.refresh(farm)
    return farm


@router.get(
    "/zones",
    response_model=List[ZoneWithFarmResponse],
    summary="Danh sách toàn bộ lô/khu vực thuộc quyền sở hữu của người dùng",
)
def list_all_zones(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    rows = (
        db.query(Zone, Farm.name.label("farm_name"))
        .join(Farm, Zone.farm_id == Farm.id)
        .filter(Farm.owner_user_id == current_user.id)
        .order_by(Farm.id.asc(), Zone.id.asc())
        .all()
    )
    zone_ids = [z.id for z, _ in rows]
    active_map = get_active_seasons_map(db, zone_ids, owner_user_id=current_user.id)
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
            active_season=(
                CropSeasonSummary(**serialize_season_summary(active_map[zone.id]))
                if zone.id in active_map
                else None
            ),
            created_at=zone.created_at,
        )
        for zone, farm_name in rows
    ]


def _validate_supported_crop_type(crop_type: Optional[str]) -> Optional[str]:
    if crop_type is None:
        return None
    cleaned = crop_type.strip()
    if not cleaned:
        return None
    evaluator = SoilAIEvaluator.get_instance()
    supported = (
        set(evaluator.v2_engine.crop_ids)
        if evaluator.v2_engine is not None and evaluator.v2_engine.is_ready
        else set()
    )
    if supported and cleaned not in supported:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Loại cây '{cleaned}' không nằm trong danh mục 29 cây chuẩn AI.",
        )
    return cleaned


@router.post(
    "/zones/quick",
    response_model=ZoneWithFarmResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo nhanh lô vườn (tự tạo vườn mặc định nếu người dùng chưa có vườn)",
)
def create_quick_zone(
    payload: QuickZoneCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    validated_crop = _validate_supported_crop_type(payload.crop_type)
    if payload.farm_id is not None:
        farm = assert_farm_owner(db, payload.farm_id, current_user)
    else:
        farm = (
            db.query(Farm)
            .filter(Farm.owner_user_id == current_user.id)
            .order_by(Farm.id.asc())
            .first()
        )
        if farm is None:
            farm = Farm(owner_user_id=current_user.id, name="Vườn của tôi")
            db.add(farm)
            db.flush()

    zone = Zone(
        farm_id=farm.id,
        name=payload.name,
        crop_type=validated_crop,
        soil_type=payload.soil_type,
    )
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return ZoneWithFarmResponse(
        id=zone.id,
        farm_id=zone.farm_id,
        farm_name=farm.name,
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


@router.patch(
    "/zones/{zone_id}",
    response_model=ZoneResponse,
    summary="Cập nhật tên lô vườn hoặc loại cây đang trồng (để trống = Đất trống)",
)
def update_zone(
    zone_id: int,
    payload: ZoneUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    fields = payload.model_fields_set
    if "name" in fields and payload.name is not None:
        zone.name = payload.name
    if "crop_type" in fields:
        validated_crop = _validate_supported_crop_type(payload.crop_type)
        zone.crop_type = validated_crop
        sync_zone_crop_change_with_season(db, zone, current_user, validated_crop)
    if "soil_type" in fields:
        zone.soil_type = payload.soil_type
    if "notes" in fields:
        zone.notes = payload.notes
    db.commit()
    db.refresh(zone)
    active = get_active_season_for_zone(db, zone.id, owner_user_id=current_user.id)
    resp = ZoneResponse.model_validate(zone)
    resp.active_season = (
        CropSeasonSummary(**serialize_season_summary(active)) if active is not None else None
    )
    return resp


@router.delete(
    "/zones/{zone_id}",
    summary="Xóa lô vườn (xóa các vụ mùa thuộc lô, giữ lại lịch sử đo bằng cách gỡ zone_id)",
)
def delete_zone(
    zone_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    db.query(Device).filter(Device.zone_id == zone.id).update(
        {Device.zone_id: None}, synchronize_session=False
    )
    db.delete(zone)
    db.commit()
    return {
        "status": "deleted",
        "zone_id": zone_id,
        "message": "Đã xóa lô vườn thành công.",
    }


@router.get(
    "/zones/{zone_id}/seasons",
    response_model=List[CropSeasonDetailResponse],
    summary="Danh sách toàn bộ vụ mùa (đang chạy & lịch sử) của một lô vườn",
)
def list_zone_seasons(
    zone_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    return list_zone_seasons_with_stats(db, zone, current_user)


@router.post(
    "/zones/{zone_id}/seasons",
    response_model=CropSeasonDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Bắt đầu vụ mùa mới cho lô vườn (mỗi lô tối đa 1 vụ ACTIVE)",
)
def create_zone_season(
    zone_id: int,
    payload: CropSeasonCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    season = start_crop_season(
        db,
        zone,
        current_user,
        crop_id=payload.crop_id,
        season_name=payload.season_name,
        variety=payload.variety,
        current_stage=payload.current_stage,
        planted_at=payload.planted_at,
        expected_harvest_at=payload.expected_harvest_at,
        notes=payload.notes,
        close_existing=payload.close_existing,
    )
    return serialize_season_detail(season)


@router.get(
    "/zones/{zone_id}/seasons/compare",
    response_model=SeasonCompareResponse,
    summary="So sánh diễn biến chỉ số đất và năng suất qua các vụ mùa của lô vườn",
)
def compare_seasons_for_zone(
    zone_id: int,
    limit: int = Query(6, ge=2, le=20, description="Số vụ gần nhất cần so sánh"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    return compare_zone_seasons(db, zone, current_user, limit=limit)


@router.patch(
    "/zones/{zone_id}/seasons/{season_id}",
    response_model=CropSeasonDetailResponse,
    summary="Cập nhật thông tin vụ mùa (tên vụ, giống, ngày xuống giống, ghi chú)",
)
def patch_zone_season(
    zone_id: int,
    season_id: int,
    payload: CropSeasonUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    season = update_crop_season(
        db,
        zone,
        season_id,
        current_user,
        fields_set=payload.model_fields_set,
        season_name=payload.season_name,
        variety=payload.variety,
        planted_at=payload.planted_at,
        expected_harvest_at=payload.expected_harvest_at,
        notes=payload.notes,
    )
    return serialize_season_detail(season)


@router.patch(
    "/zones/{zone_id}/seasons/{season_id}/stage",
    response_model=CropSeasonDetailResponse,
    summary="Chuyển giai đoạn sinh trưởng cho vụ mùa đang hoạt động (ghi nhật ký stage_history)",
)
def update_zone_season_stage(
    zone_id: int,
    season_id: int,
    payload: CropSeasonStageTransition,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    season = transition_season_stage(
        db,
        zone,
        season_id,
        current_user,
        new_stage=payload.stage,
        note=payload.note,
    )
    return serialize_season_detail(season)


@router.post(
    "/zones/{zone_id}/seasons/{season_id}/complete",
    response_model=CropSeasonDetailResponse,
    summary="Kết thúc / thu hoạch vụ mùa (lưu năng suất, tùy chọn đưa lô về Đất trống)",
)
def complete_zone_season_endpoint(
    zone_id: int,
    season_id: int,
    payload: CropSeasonCompleteRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)
    season = complete_crop_season(
        db,
        zone,
        season_id,
        current_user,
        final_status=payload.status,
        yield_kg=payload.yield_kg,
        yield_unit=payload.yield_unit,
        notes=payload.notes,
        clear_zone_crop=payload.clear_zone_crop,
    )
    return serialize_season_detail(season)


@router.post(
    "/{farm_id}/zones",
    response_model=ZoneResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Tạo lô/khu vực trồng trong vườn",
)
def create_zone(
    farm_id: int,
    payload: ZoneCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_farm_owner(db, farm_id, current_user)
    zone = Zone(farm_id=farm_id, **payload.model_dump())
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


@router.get(
    "/{farm_id}/zones",
    response_model=List[ZoneResponse],
    summary="Danh sách lô/khu vực trong vườn",
)
def list_zones(
    farm_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_farm_owner(db, farm_id, current_user)
    zones = db.query(Zone).filter(Zone.farm_id == farm_id).order_by(Zone.id.asc()).all()
    active_map = get_active_seasons_map(db, [z.id for z in zones], owner_user_id=current_user.id)
    out: List[ZoneResponse] = []
    for z in zones:
        resp = ZoneResponse.model_validate(z)
        if z.id in active_map:
            resp.active_season = CropSeasonSummary(**serialize_season_summary(active_map[z.id]))
        out.append(resp)
    return out


@router.get(
    "/devices",
    response_model=List[DeviceResponse],
    summary="Danh sách thiết bị ESP32 đang thuộc quyền sở hữu của người dùng",
)
def list_devices(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(Device)
        .filter(Device.owner_user_id == current_user.id)
        .order_by(Device.id.asc())
        .all()
    )


@router.patch(
    "/devices/{device_id}/location",
    response_model=DeviceResponse,
    summary="Cập nhật chế độ triển khai (PORTABLE/FIXED) và tọa độ cố định cho thiết bị",
)
def update_device_location(
    device_id: str,
    payload: DeviceLocationUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    now = datetime.now(timezone.utc)
    device = assert_active_device_owner(db, device_id, current_user)
    if payload.zone_id is not None:
        assert_zone_owner(db, payload.zone_id, current_user)

    device.deployment_mode = payload.deployment_mode
    if payload.zone_id is not None:
        device.zone_id = payload.zone_id
    if payload.deployment_mode == "FIXED":
        if payload.latitude is None or payload.longitude is None:
            raise HTTPException(
                status_code=400,
                detail="Chế độ FIXED yêu cầu nhập đầy đủ latitude và longitude.",
            )
        device.latitude = round(payload.latitude, 7)
        device.longitude = round(payload.longitude, 7)
        device.location_updated_at = now
    else:
        device.latitude = payload.latitude
        device.longitude = payload.longitude
        device.location_updated_at = now

    db.commit()
    db.refresh(device)
    return device


@router.post(
    "/zones/{zone_id}/boundary/rebuild",
    summary="Dựng lại đa giác ranh giới khu đất (ordered hoặc convex_hull) & tính diện tích trắc địa m²",
)
def rebuild_zone_boundary(
    zone_id: int,
    payload: BoundaryRebuildRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)

    if zone.boundary_locked and not payload.force:
        raise HTTPException(
            status_code=409,
            detail="Ranh giới khu đất đang bị khóa. Hãy mở khóa ranh giới trước khi dựng lại (hoặc truyền force=true).",
        )

    coords = collect_zone_points_for_boundary(db, zone_id)
    if len(coords) < 3:
        raise HTTPException(
            status_code=400,
            detail=f"Cần tối thiểu 3 điểm tọa độ phân biệt trong khu vực để dựng đa giác (hiện có {len(coords)} điểm).",
        )

    if payload.mode == "convex_hull":
        ring = compute_convex_hull(coords)
        if len(ring) < 3:
            raise HTTPException(
                status_code=400,
                detail="Các điểm đo thẳng hàng, không thể dựng đa giác bao lồi.",
            )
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
)
def update_zone_manual_boundary(
    zone_id: int,
    payload: ManualBoundaryUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)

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
)
def set_zone_boundary_lock(
    zone_id: int,
    payload: BoundaryLockUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)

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
def get_zone_map_summary(
    zone_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    zone = assert_zone_owner(db, zone_id, current_user)

    # 1. Các điểm đã chốt (chế độ PORTABLE) thuộc chủ sở hữu và là đất thực địa
    pinned_rows = (
        db.query(TelemetryRecord)
        .filter(
            TelemetryRecord.zone_id == zone_id,
            TelemetryRecord.owner_user_id == current_user.id,
            TelemetryRecord.is_field_soil.is_(True),
            TelemetryRecord.is_pinned_point.is_(True),
            TelemetryRecord.latitude.is_not(None),
            TelemetryRecord.longitude.is_not(None),
        )
        .order_by(asc(TelemetryRecord.located_at), asc(TelemetryRecord.id))
        .all()
    )

    # 2. Bản ghi mới nhất của từng thiết bị FIXED đang thuộc zone và thuộc current_user
    fixed_device_ids = [
        row[0]
        for row in db.query(Device.device_id)
        .filter(
            Device.zone_id == zone_id,
            Device.owner_user_id == current_user.id,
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
                TelemetryRecord.owner_user_id == current_user.id,
                TelemetryRecord.is_field_soil.is_(True),
                TelemetryRecord.latitude.is_not(None),
                TelemetryRecord.longitude.is_not(None),
            )
            .distinct(TelemetryRecord.device_id)
            .order_by(
                TelemetryRecord.device_id,
                desc(TelemetryRecord.created_at),
                desc(TelemetryRecord.id),
            )
            .all()
        )

    combined_records: List[TelemetryRecord] = list(pinned_rows)
    seen_ids = {r.id for r in combined_records}
    for r in fixed_latest_rows:
        if r.id not in seen_ids:
            combined_records.append(r)

    # 3. Nạp đánh giá AI theo lô, cô lập theo owner_user_id
    record_ids = [r.id for r in combined_records]
    eval_by_telemetry: Dict[int, AIEvaluation] = {}
    if record_ids:
        tel_evals = (
            db.query(AIEvaluation)
            .filter(
                AIEvaluation.telemetry_id.in_(record_ids),
                AIEvaluation.owner_user_id == current_user.id,
            )
            .distinct(AIEvaluation.telemetry_id)
            .order_by(
                AIEvaluation.telemetry_id,
                desc(AIEvaluation.created_at),
                desc(AIEvaluation.id),
            )
            .all()
        )
        eval_by_telemetry = {e.telemetry_id: e for e in tel_evals if e.telemetry_id is not None}

    missing_device_ids = list({r.device_id for r in combined_records if r.id not in eval_by_telemetry})
    eval_by_device: Dict[str, AIEvaluation] = {}
    if missing_device_ids:
        dev_evals = (
            db.query(AIEvaluation)
            .filter(
                AIEvaluation.device_id.in_(missing_device_ids),
                AIEvaluation.owner_user_id == current_user.id,
            )
            .distinct(AIEvaluation.device_id)
            .order_by(
                AIEvaluation.device_id,
                desc(AIEvaluation.created_at),
                desc(AIEvaluation.id),
            )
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
    response_model=None,
    summary="ESP32 (heartbeat=true) hoặc Web/App (heartbeat=false) đọc trạng thái điều khiển thiết bị",
)
def read_device_control(
    device_id: str,
    heartbeat: bool = Query(
        True,
        description="ESP32 giữ true để cập nhật last_seen_at và nhận payload tối thiểu; Web/App truyền false kèm JWT",
    ),
    x_device_key: Optional[str] = Header(None, alias="X-Device-Key"),
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> Union[Esp32HardwareControlResponse, DeviceControlState]:
    if heartbeat:
        return get_hardware_control_state(
            db=db,
            device_id=device_id,
            x_device_key=x_device_key,
        )

    token = extract_bearer_token(authorization)
    current_user = get_current_user(token=token, db=db)

    device = db.query(Device).filter(Device.device_id == device_id).first()
    if device is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Thiết bị '{device_id}' chưa được đăng ký trong hệ thống.",
        )

    if current_user.role != "ADMIN":
        if not device.is_active or device.owner_user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bạn không có quyền xem trạng thái điều khiển của thiết bị này.",
            )

    state = get_device_control_state(
        db=db,
        device_id=device_id,
        touch_last_seen=False,
    )
    state.pending_wifi_command = None
    return state


@router.post(
    "/devices/{device_id}/control",
    response_model=DeviceControlState,
    summary="Bật đo liên tục, đo 1 lô 10 mẫu tự tắt, hoặc tắt/tạm dừng ESP32",
)
def update_device_control(
    device_id: str,
    payload: DeviceControlCommand,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_active_device_owner(db, device_id, current_user)
    if payload.zone_id is not None:
        assert_zone_owner(db, payload.zone_id, current_user)

    if payload.session_id is not None:
        if current_user.role != "ADMIN":
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Chỉ Quản trị viên (ADMIN) mới được sử dụng phiên đo thử nghiệm.",
            )
        sess = (
            db.query(MeasurementSession)
            .filter(MeasurementSession.id == payload.session_id)
            .first()
        )
        if sess is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy phiên đo (session).",
            )
        if sess.owner_user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bạn không có quyền sử dụng phiên đo của tài khoản khác.",
            )

    enforce_field_only = current_user.role != "ADMIN"
    if enforce_field_only:
        payload.is_field_soil = True
        payload.environment_type = "field_production"

    return apply_device_control_command(
        db=db,
        device_id=device_id,
        cmd=payload,
        enforce_field_only=enforce_field_only,
    )


@router.get(
    "/devices/{device_id}/wifi",
    response_model=WifiOverviewResponse,
    summary="Xem trạng thái Wi-Fi hiện tại và danh sách lệnh Wi-Fi gần nhất của ESP32",
)
def read_device_wifi(
    device_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_active_device_owner(db, device_id, current_user)
    return get_device_wifi_overview(db=db, device_id=device_id)


@router.post(
    "/devices/{device_id}/wifi/commands",
    response_model=WifiCommandResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Gửi lệnh quản lý Wi-Fi từ xa cho ESP32 (add / switch / forget)",
)
def create_device_wifi_command(
    device_id: str,
    payload: WifiCommandCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_active_device_owner(db, device_id, current_user)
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
