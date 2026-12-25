"""Tests for per-zone isolation in GET /api/v1/map/survey-area when zone_id is omitted ('Tất cả các lô')."""

from datetime import datetime, timezone

from conftest import create_auth_user, seed_devices_for_user

from app.modules.farms.models import Farm, Zone
from app.modules.telemetry.models import SoilBatch, TelemetryRecord


def _add_point(db_session, *, owner_id: int, device_id: str, zone_id, lat: float, lon: float, idx: int):
    now = datetime.now(timezone.utc)
    rec = TelemetryRecord(
        device_id=device_id,
        owner_user_id=owner_id,
        zone_id=zone_id,
        moisture=58.0 + idx,
        temperature=27.0,
        ec=550.0,
        ph=6.2,
        nitrogen=60.0,
        phosphorus=35.0,
        potassium=120.0,
        latitude=lat,
        longitude=lon,
        location_accuracy_m=4.0,
        location_source="gps_filtered",
        is_field_soil=True,
        data_quality="VALID",
        created_at=now,
    )
    db_session.add(rec)
    db_session.flush()
    batch = SoilBatch(
        device_id=device_id,
        owner_user_id=owner_id,
        zone_id=zone_id,
        control_epoch=100 + idx,
        batch_seq=idx,
        mode="SINGLE_BATCH",
        sample_status="READY",
        location_status="CONFIRMED",
        telemetry_record_id=rec.id,
        lat=lat,
        lon=lon,
        accuracy_m=4.0,
        coord_source="gps_filtered",
        completed_at=now,
    )
    db_session.add(batch)
    db_session.flush()
    return batch


def test_survey_area_all_zones_isolates_polygons_and_excludes_empty_or_unassigned(
    client, db_session, monkeypatch
):
    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 75.0, "rainfall": 5.0, "source": "test"},
    )
    owner, headers = create_auth_user(db_session, email="allzones@smartsoil.vn")
    seed_devices_for_user(db_session, owner, "ESP32_ALLZ_01")

    farm = Farm(owner_user_id=owner.id, name="Vườn Tổng")
    db_session.add(farm)
    db_session.flush()

    zone_a = Zone(farm_id=farm.id, name="Lô A", crop_type="durian")
    zone_b = Zone(farm_id=farm.id, name="Lô B", crop_type=None)
    zone_empty = Zone(farm_id=farm.id, name="Lô Trống", crop_type="rice")
    db_session.add_all([zone_a, zone_b, zone_empty])
    db_session.flush()

    # 3 điểm Lô A (~10m cụm)
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=zone_a.id, lat=10.82000, lon=106.62000, idx=1)
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=zone_a.id, lat=10.82008, lon=106.62000, idx=2)
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=zone_a.id, lat=10.82004, lon=106.62008, idx=3)

    # 3 điểm Lô B cách Lô A ~500m
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=zone_b.id, lat=10.82500, lon=106.62000, idx=4)
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=zone_b.id, lat=10.82508, lon=106.62000, idx=5)
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=zone_b.id, lat=10.82504, lon=106.62008, idx=6)

    # 1 điểm không gắn zone_id ở giữa đường -> không được nối Lô A và Lô B lại
    _add_point(db_session, owner_id=owner.id, device_id="ESP32_ALLZ_01", zone_id=None, lat=10.82250, lon=106.62000, idx=7)
    db_session.commit()

    resp = client.get(
        "/api/v1/map/survey-area",
        params={"buffer_m": 1.5, "metric": "moisture"},
        headers=headers,
    )
    assert resp.status_code == 200
    data = resp.json()

    zone_areas = data.get("zone_areas")
    assert isinstance(zone_areas, list)
    assert len(zone_areas) == 2

    by_id = {z["zone_id"]: z for z in zone_areas}
    assert set(by_id.keys()) == {zone_a.id, zone_b.id}
    assert zone_empty.id not in by_id
    assert by_id[zone_a.id]["zone_name"] == "Lô A"
    assert by_id[zone_a.id]["crop_type"] == "durian"
    assert by_id[zone_b.id]["crop_type"] is None
    assert by_id[zone_a.id]["sample_count"] == 3
    assert by_id[zone_b.id]["sample_count"] == 3

    # Tổng diện tích phải bằng tổng 2 lô tách biệt (~100-300 m²), KHÔNG phải bao lồi 500m khổng lồ (> 5000 m²)
    sum_area = round(by_id[zone_a.id]["area_m2"] + by_id[zone_b.id]["area_m2"], 2)
    assert abs(data["area_m2"] - sum_area) < 0.5
    assert data["area_m2"] < 1000.0
