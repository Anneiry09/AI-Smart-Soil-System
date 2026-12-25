"""Tests for server-side pagination (offset/limit + X-Total-Count) on median and raw telemetry history."""

from datetime import datetime, timedelta, timezone

from conftest import create_auth_user

from app.modules.farms.models import Device, Farm, Zone
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord


def test_median_and_raw_history_pagination_with_total_count(client, db_session):
    user, headers = create_auth_user(db_session, email="pager@smartsoil.vn")

    device = Device(
        device_id="ESP32_PAGE_01",
        name="Máy phân trang",
        owner_user_id=user.id,
        is_active=True,
    )
    farm = Farm(name="Vườn phân trang", location="Đắk Lắk", owner_user_id=user.id)
    db_session.add_all([device, farm])
    db_session.flush()
    zone_a = Zone(farm_id=farm.id, name="Lô A", crop_type="durian")
    zone_b = Zone(farm_id=farm.id, name="Lô B", crop_type="coffee_robusta")
    db_session.add_all([zone_a, zone_b])
    db_session.flush()

    base_time = datetime(2026, 12, 20, 8, 0, 0, tzinfo=timezone.utc)
    for i in range(25):
        rec = TelemetryRecord(
            device_id="ESP32_PAGE_01",
            owner_user_id=user.id,
            zone_id=zone_a.id if i < 15 else zone_b.id,
            moisture=50.0 + i * 0.2,
            temperature=26.5,
            ec=800.0,
            ph=6.4,
            nitrogen=40.0,
            phosphorus=20.0,
            potassium=80.0,
            is_field_soil=True,
            data_quality="VALID",
            created_at=base_time + timedelta(minutes=i),
        )
        raw = RawTelemetryRecord(
            device_id="ESP32_PAGE_01",
            owner_user_id=user.id,
            control_epoch=1,
            moisture=50.0 + i * 0.2,
            temperature=26.5,
            ec=800.0,
            ph=6.4,
            nitrogen=40.0,
            phosphorus=20.0,
            potassium=80.0,
            is_field_soil=True,
            data_quality="VALID",
            created_at=base_time + timedelta(seconds=i * 5),
        )
        db_session.add_all([rec, raw])
    db_session.commit()

    # Median pagination: 10 / 10 / 5 newest-first
    p1 = client.get(
        "/api/v1/telemetry/history?device_id=ESP32_PAGE_01&limit=10&offset=0",
        headers=headers,
    )
    assert p1.status_code == 200
    assert p1.headers.get("X-Total-Count") == "25"
    items1 = p1.json()
    assert len(items1) == 10
    assert items1[0]["id"] > items1[-1]["id"]

    p2 = client.get(
        "/api/v1/telemetry/history?device_id=ESP32_PAGE_01&limit=10&offset=10",
        headers=headers,
    )
    assert p2.status_code == 200
    assert p2.headers.get("X-Total-Count") == "25"
    items2 = p2.json()
    assert len(items2) == 10
    assert items1[-1]["id"] > items2[0]["id"]

    p3 = client.get(
        "/api/v1/telemetry/history?device_id=ESP32_PAGE_01&limit=10&offset=20",
        headers=headers,
    )
    assert p3.status_code == 200
    assert p3.headers.get("X-Total-Count") == "25"
    items3 = p3.json()
    assert len(items3) == 5
    assert items2[-1]["id"] > items3[0]["id"]

    # Out-of-range offset returns [] with preserved total count
    p_empty = client.get(
        "/api/v1/telemetry/history?device_id=ESP32_PAGE_01&limit=10&offset=100",
        headers=headers,
    )
    assert p_empty.status_code == 200
    assert p_empty.headers.get("X-Total-Count") == "25"
    assert p_empty.json() == []

    # Zone filter returns exact zone total
    p_zone = client.get(
        f"/api/v1/telemetry/history?device_id=ESP32_PAGE_01&zone_id={zone_a.id}&limit=10&offset=0",
        headers=headers,
    )
    assert p_zone.status_code == 200
    assert p_zone.headers.get("X-Total-Count") == "15"
    assert len(p_zone.json()) == 10

    # Raw pagination: 10 / 10 / 5 newest-first
    r1 = client.get(
        "/api/v1/telemetry/raw/history?device_id=ESP32_PAGE_01&limit=10&offset=0",
        headers=headers,
    )
    assert r1.status_code == 200
    assert r1.headers.get("X-Total-Count") == "25"
    raw1 = r1.json()
    assert len(raw1) == 10

    r3 = client.get(
        "/api/v1/telemetry/raw/history?device_id=ESP32_PAGE_01&limit=10&offset=20",
        headers=headers,
    )
    assert r3.status_code == 200
    assert r3.headers.get("X-Total-Count") == "25"
    raw3 = r3.json()
    assert len(raw3) == 5
    assert raw1[-1]["id"] > raw3[0]["id"]
