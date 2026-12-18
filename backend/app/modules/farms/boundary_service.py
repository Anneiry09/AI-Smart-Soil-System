from typing import List, Tuple

from sqlalchemy import asc
from sqlalchemy.orm import Session

from app.modules.farms.models import Device, Farm, Zone
from app.modules.geo_map.geometry import compute_convex_hull, compute_spherical_area_m2
from app.modules.telemetry.models import TelemetryRecord


def collect_zone_points_for_boundary(db: Session, zone_id: int) -> List[Tuple[float, float]]:
    """Thu thập tọa độ (lon, lat) từ các điểm đã chốt (PORTABLE) và thiết bị FIXED thuộc zone và chủ sở hữu vườn."""
    owner_row = (
        db.query(Farm.owner_user_id)
        .join(Zone, Zone.farm_id == Farm.id)
        .filter(Zone.id == zone_id)
        .first()
    )
    if owner_row is None:
        return []
    farm_owner_id = owner_row[0]

    coords: List[Tuple[float, float]] = []

    pinned_rows = (
        db.query(TelemetryRecord.longitude, TelemetryRecord.latitude)
        .filter(
            TelemetryRecord.zone_id == zone_id,
            TelemetryRecord.owner_user_id == farm_owner_id,
            TelemetryRecord.is_pinned_point.is_(True),
            TelemetryRecord.is_field_soil.is_(True),
            TelemetryRecord.data_quality != "HARDWARE_ERROR",
            TelemetryRecord.latitude.is_not(None),
            TelemetryRecord.longitude.is_not(None),
        )
        .order_by(asc(TelemetryRecord.located_at), asc(TelemetryRecord.id))
        .all()
    )
    for lon, lat in pinned_rows:
        pt = (float(lon), float(lat))
        if pt not in coords:
            coords.append(pt)

    fixed_devices = (
        db.query(Device.longitude, Device.latitude)
        .filter(
            Device.zone_id == zone_id,
            Device.owner_user_id == farm_owner_id,
            Device.deployment_mode == "FIXED",
            Device.latitude.is_not(None),
            Device.longitude.is_not(None),
        )
        .order_by(asc(Device.id))
        .all()
    )
    for lon, lat in fixed_devices:
        pt = (float(lon), float(lat))
        if pt not in coords:
            coords.append(pt)

    return coords


def auto_rebuild_zone_boundary_if_unlocked(db: Session, zone_id: int) -> bool:
    """Tự động dựng lại đa giác bao lồi (convex_hull) cho zone nếu chưa khóa và có >= 3 điểm hợp lệ.

    KHÔNG gọi db.commit() bên trong để caller commit nguyên tử cùng giao dịch đo/chốt điểm.
    """
    zone = db.query(Zone).filter(Zone.id == zone_id).with_for_update().first()
    if not zone or zone.boundary_locked:
        return False

    coords = collect_zone_points_for_boundary(db, zone_id)
    if len(coords) < 3:
        return False

    ring = compute_convex_hull(coords)
    if len(ring) < 3:
        return False

    area_m2 = compute_spherical_area_m2(ring)
    if area_m2 <= 0:
        return False

    closed_ring = [[p[0], p[1]] for p in ring] + [[ring[0][0], ring[0][1]]]
    zone.boundary_geojson = {
        "type": "Polygon",
        "coordinates": [closed_ring],
    }
    zone.area_m2 = area_m2
    zone.boundary_source = "auto"
    return True
