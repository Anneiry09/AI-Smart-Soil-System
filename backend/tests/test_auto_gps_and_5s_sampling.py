from datetime import datetime, timedelta, timezone
import math

import pytest

from app.modules.farms.models import Device, Zone
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _setup_auto_gps_owner_and_devices(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    db_session = request.getfixturevalue("db_session")
    owner, headers = create_auth_user(
        db_session, email="autogps.owner@smartsoil.vn", role="ADMIN"
    )
    seed_devices_for_user(
        db_session,
        owner,
        "ESP32_5S_HB",
        "ESP32_AUTO_01",
        "ESP32_HULL_01",
        "ESP32_LOCK_01",
        "ESP32_NF_01",
        "ESP32_CONT_GPS",
        "ESP32_STOP_GPS",
        "ESP32_PIN_AUTO",
        "ESP32_EXCL_01",
        "ESP32_LEAK_01",
        "ESP32_PARTIAL_01",
    )
    client.headers.update(headers)


def _valid_raw(device_id="ESP32_AUTO_01", moisture=55.0, temp=27.5, ec=800.0, ph=6.5, n=40.0, p=25.0, k=60.0):
    return {
        "device_id": device_id,
        "moisture": moisture,
        "temperature": temp,
        "ec": ec,
        "ph": ph,
        "nitrogen": n,
        "phosphorus": p,
        "potassium": k,
    }


def _send_batch_raws(client, device_id="ESP32_AUTO_01", count=10, **kwargs):
    last_resp = None
    for idx in range(count):
        payload = _valid_raw(device_id=device_id, **kwargs)
        payload["sample_seq"] = idx + 1
        res = client.post("/api/v1/telemetry/raw", json=payload)
        assert res.status_code == 201
        last_resp = res.json()
    return last_resp


def test_default_sample_interval_is_5000ms(client):
    # 1. Unregistered device read-only control state -> 404 (no auto-provision)
    ctrl_unreg = client.get("/api/v1/farms/devices/ESP32_5S_NEW/control?heartbeat=false")
    assert ctrl_unreg.status_code == 404

    ctrl_ro = client.get("/api/v1/farms/devices/ESP32_5S_HB/control?heartbeat=false")
    assert ctrl_ro.status_code == 200
    assert ctrl_ro.json()["sample_interval_ms"] == 5000

    # 2. Registered device via heartbeat=true
    ctrl_hb = client.get("/api/v1/farms/devices/ESP32_5S_HB/control?heartbeat=true")
    assert ctrl_hb.status_code == 200
    assert ctrl_hb.json()["sample_interval_ms"] == 5000

    # 3. Start batch without specifying sample_interval_ms -> keeps 5000ms
    start = client.post(
        "/api/v1/farms/devices/ESP32_5S_HB/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    assert start.status_code == 200
    assert start.json()["sample_interval_ms"] == 5000

    # 4. Raw ingestion piggyback returns 5000ms
    raw_res = client.post("/api/v1/telemetry/raw", json=_valid_raw(device_id="ESP32_5S_HB"))
    assert raw_res.status_code == 201
    assert raw_res.json()["sample_interval_ms"] == 5000
    assert raw_res.json()["auto_boundary_rebuilt"] is False


def test_single_batch_auto_pins_gps_and_clears_one_shot_location(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Auto GPS"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo A1"}).json()
    zone_id = zone["id"]

    # Invalid zone_id rejected with 404
    bad_ctrl = client.post(
        "/api/v1/farms/devices/ESP32_AUTO_01/control",
        json={"action": "start_batch", "zone_id": 999999},
    )
    assert bad_ctrl.status_code == 404

    start = client.post(
        "/api/v1/farms/devices/ESP32_AUTO_01/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "zone_id": zone_id,
            "latitude": 10.9501234,
            "longitude": 106.8405678,
            "location_accuracy_m": 4.8,
            "location_source": "mobile_gps",
            "location_label": "Góc Đông Bắc",
        },
    )
    assert start.status_code == 200
    assert start.json()["mode"] == "SINGLE_BATCH"

    last_raw = _send_batch_raws(client, device_id="ESP32_AUTO_01")
    assert last_raw["should_measure"] is False
    assert last_raw["median_record_id"] is not None
    assert last_raw["auto_boundary_rebuilt"] is False

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_AUTO_01&limit=5").json()
    assert len(hist) == 1
    med = hist[0]
    assert med["id"] == last_raw["median_record_id"]
    assert med["is_pinned_point"] is True
    assert med["zone_id"] == zone_id
    assert med["latitude"] == 10.9501234
    assert med["longitude"] == 106.8405678
    assert med["gps_accuracy_m"] == 4.8
    assert med["location_accuracy_m"] == 4.8
    assert med["location_source"] == "mobile_gps"
    assert med["location_label"] == "Góc Đông Bắc"
    assert med["point_label"] == "Góc Đông Bắc"
    assert med["located_at"] is not None

    # one_shot=True must clear current_location on device
    db_session.expire_all()
    dev = db_session.query(Device).filter(Device.device_id == "ESP32_AUTO_01").first()
    assert dev.current_location is None

    # Starting a second batch WITHOUT GPS must not inherit previous coordinates
    start2 = client.post(
        "/api/v1/farms/devices/ESP32_AUTO_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    assert start2.status_code == 200
    last_raw2 = _send_batch_raws(client, device_id="ESP32_AUTO_01")
    hist2 = client.get("/api/v1/telemetry/history?device_id=ESP32_AUTO_01&limit=5").json()
    med2 = next(r for r in hist2 if r["id"] == last_raw2["median_record_id"])
    assert med2["latitude"] is None
    assert med2["longitude"] is None
    assert med2["is_pinned_point"] is False


def test_three_auto_located_field_batches_auto_rebuild_zone_boundary(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Hull"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Tu Ve"}).json()
    zone_id = zone["id"]

    lat0, lon0 = 10.950000, 106.840000
    dlat = 20.0 / 111320.0
    dlon = 20.0 / (111320.0 * math.cos(math.radians(lat0)))
    points = [
        ("Góc 1", lat0, lon0),
        ("Góc 2", lat0, lon0 + dlon),
        ("Góc 3", lat0 + dlat, lon0 + dlon),
    ]

    for idx, (label, lat, lon) in enumerate(points, start=1):
        start = client.post(
            "/api/v1/farms/devices/ESP32_HULL_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_id,
                "latitude": lat,
                "longitude": lon,
                "location_accuracy_m": 3.5,
                "location_source": "web_gps",
                "location_label": label,
            },
        )
        assert start.status_code == 200
        last_raw = _send_batch_raws(client, device_id="ESP32_HULL_01")
        if idx < 3:
            assert last_raw["auto_boundary_rebuilt"] is False
        else:
            assert last_raw["auto_boundary_rebuilt"] is True

    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary["point_count"] == 3
    assert summary["boundary_source"] == "auto"
    assert summary["boundary_locked"] is False
    assert summary["boundary_geojson"]["type"] == "Polygon"
    assert 190.0 <= summary["area_m2"] <= 210.0


def test_locked_manual_boundary_is_not_overwritten_by_auto_or_manual_pin(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Lock"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Khoa"}).json()
    zone_id = zone["id"]

    manual_coords = [
        [106.8400, 10.9500],
        [106.8405, 10.9500],
        [106.8405, 10.9505],
        [106.8400, 10.9505],
    ]
    put_res = client.put(
        f"/api/v1/farms/zones/{zone_id}/boundary",
        json={"coordinates": manual_coords, "boundary_locked": True},
    )
    assert put_res.status_code == 200
    original_geojson = put_res.json()["boundary_geojson"]
    original_area = put_res.json()["area_m2"]

    # Send 3 auto-located field batches outside manual boundary
    pts = [
        (10.9600, 106.8500),
        (10.9600, 106.8510),
        (10.9610, 106.8510),
    ]
    for lat, lon in pts:
        client.post(
            "/api/v1/farms/devices/ESP32_LOCK_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_id,
                "latitude": lat,
                "longitude": lon,
            },
        )
        last_raw = _send_batch_raws(client, device_id="ESP32_LOCK_01")
        assert last_raw["auto_boundary_rebuilt"] is False

    # Also test manual /pin-point does not overwrite locked boundary
    ing = client.post(
        "/api/v1/telemetry/",
        json={
            "device_id": "ESP32_LOCK_01",
            "moisture": 55.0,
            "temperature": 27.5,
            "ec": 750.0,
            "ph": 6.5,
            "sample_count": 10,
        },
    )
    assert ing.status_code == 201
    pin = client.post(
        "/api/v1/telemetry/pin-point",
        json={
            "device_id": "ESP32_LOCK_01",
            "telemetry_record_id": ing.json()["record_id"],
            "zone_id": zone_id,
            "latitude": 10.9620,
            "longitude": 106.8520,
        },
    )
    assert pin.status_code == 201

    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary["boundary_locked"] is True
    assert summary["boundary_source"] == "manual"
    assert summary["boundary_geojson"] == original_geojson
    assert summary["area_m2"] == original_area


def test_non_field_soil_batch_and_pin_do_not_auto_rebuild_boundary(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon NonField"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Thu Nghiem"}).json()
    zone_id = zone["id"]

    # First 2 field-soil points
    for lat, lon in [(10.9500, 106.8400), (10.9500, 106.8405)]:
        client.post(
            "/api/v1/farms/devices/ESP32_NF_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_id,
                "latitude": lat,
                "longitude": lon,
                "is_field_soil": True,
            },
        )
        res = _send_batch_raws(client, device_id="ESP32_NF_01")
        assert res["auto_boundary_rebuilt"] is False

    # 3rd point is non-field (water_acid -> is_field_soil=False): MUST NOT auto-rebuild boundary
    client.post(
        "/api/v1/farms/devices/ESP32_NF_01/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "zone_id": zone_id,
            "latitude": 10.9505,
            "longitude": 106.8405,
            "environment_type": "water_acid",
            "is_field_soil": False,
        },
    )
    res3 = _send_batch_raws(client, device_id="ESP32_NF_01", moisture=98.0, ec=700.0, ph=2.8)
    assert res3["is_field_soil"] is False
    assert res3["auto_boundary_rebuilt"] is False

    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary["boundary_geojson"] is None
    assert summary["area_m2"] is None

    # Manual /pin-point with is_field_soil=False must also NOT auto-rebuild boundary
    ing = client.post(
        "/api/v1/telemetry/",
        json={
            "device_id": "ESP32_NF_01",
            "moisture": 95.0,
            "temperature": 27.0,
            "ec": 650.0,
            "ph": 3.0,
            "is_field_soil": False,
            "sample_count": 10,
        },
    )
    assert ing.status_code == 201
    pin = client.post(
        "/api/v1/telemetry/pin-point",
        json={
            "device_id": "ESP32_NF_01",
            "telemetry_record_id": ing.json()["record_id"],
            "zone_id": zone_id,
            "latitude": 10.9508,
            "longitude": 106.8408,
            "is_field_soil": False,
        },
    )
    assert pin.status_code == 201
    summary2 = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary2["boundary_geojson"] is None


def test_continuous_mode_checkin_updates_gps_and_ignores_stale_location(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Cont"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Lien Tuc"}).json()
    zone_id = zone["id"]

    # Invalid zone_id in /map/checkin -> 404
    bad_chk = client.post(
        "/api/v1/map/checkin",
        json={
            "device_id": "ESP32_CONT_GPS",
            "latitude": 10.9500,
            "longitude": 106.8400,
            "zone_id": 999999,
            "one_shot": False,
        },
    )
    assert bad_chk.status_code == 404

    # Start CONTINUOUS with initial GPS
    start = client.post(
        "/api/v1/farms/devices/ESP32_CONT_GPS/control",
        json={
            "action": "start_continuous",
            "zone_id": zone_id,
            "latitude": 10.9500,
            "longitude": 106.8400,
            "location_accuracy_m": 5.0,
            "location_source": "mobile_gps",
            "location_label": "Điểm đầu",
        },
    )
    assert start.status_code == 200
    assert start.json()["mode"] == "CONTINUOUS"

    # Batch 1 -> gets initial GPS, current_location kept (one_shot=False)
    for seq in range(1, 11):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={**_valid_raw(device_id="ESP32_CONT_GPS"), "sample_seq": seq},
        )
        assert r.status_code == 201
        if seq == 10:
            med1_id = r.json()["median_record_id"]
            assert med1_id is not None

    db_session.expire_all()
    dev = db_session.query(Device).filter(Device.device_id == "ESP32_CONT_GPS").first()
    assert dev.current_location is not None
    assert dev.current_location["one_shot"] is False

    # Periodic /map/checkin updates GPS to Point 2
    chk2 = client.post(
        "/api/v1/map/checkin",
        json={
            "device_id": "ESP32_CONT_GPS",
            "latitude": 10.9500,
            "longitude": 106.8405,
            "location_accuracy_m": 3.2,
            "location_source": "mobile_gps",
            "location_label": "Điểm giữa",
            "zone_id": zone_id,
            "one_shot": False,
        },
    )
    assert chk2.status_code == 200

    for seq in range(11, 21):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={**_valid_raw(device_id="ESP32_CONT_GPS"), "sample_seq": seq},
        )
        assert r.status_code == 201
        if seq == 20:
            med2_id = r.json()["median_record_id"]
            assert med2_id is not None

    # Checkin with stale located_at (> 5 minutes old) -> must be ignored and cleared!
    stale_ts = (datetime.now(timezone.utc) - timedelta(minutes=6)).isoformat()
    chk_stale = client.post(
        "/api/v1/map/checkin",
        json={
            "device_id": "ESP32_CONT_GPS",
            "latitude": 10.9505,
            "longitude": 106.8405,
            "location_source": "mobile_gps",
            "located_at": stale_ts,
            "zone_id": zone_id,
            "one_shot": False,
        },
    )
    assert chk_stale.status_code == 200

    for seq in range(21, 31):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={**_valid_raw(device_id="ESP32_CONT_GPS"), "sample_seq": seq},
        )
        assert r.status_code == 201
        if seq == 30:
            med3_id = r.json()["median_record_id"]
            assert med3_id is not None
            assert r.json()["auto_boundary_rebuilt"] is False

    hist = {
        rec["id"]: rec
        for rec in client.get("/api/v1/telemetry/history?device_id=ESP32_CONT_GPS&limit=10").json()
    }
    assert hist[med1_id]["latitude"] == 10.9500
    assert hist[med1_id]["longitude"] == 106.8400
    assert hist[med1_id]["is_pinned_point"] is True

    assert hist[med2_id]["latitude"] == 10.9500
    assert hist[med2_id]["longitude"] == 106.8405
    assert hist[med2_id]["is_pinned_point"] is True
    assert hist[med2_id]["zone_id"] == zone_id

    assert hist[med3_id]["latitude"] is None
    assert hist[med3_id]["longitude"] is None
    assert hist[med3_id]["is_pinned_point"] is False

    db_session.expire_all()
    dev = db_session.query(Device).filter(Device.device_id == "ESP32_CONT_GPS").first()
    assert dev.current_location is None


def test_stop_command_clears_current_location_and_prevents_leak(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Stop"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Stop"}).json()
    zone_id = zone["id"]

    # Start continuous with GPS
    start = client.post(
        "/api/v1/farms/devices/ESP32_STOP_GPS/control",
        json={
            "action": "start_continuous",
            "zone_id": zone_id,
            "latitude": 10.9511,
            "longitude": 106.8411,
            "location_source": "web_gps",
        },
    )
    assert start.status_code == 200

    db_session.expire_all()
    dev = db_session.query(Device).filter(Device.device_id == "ESP32_STOP_GPS").first()
    assert dev.current_location is not None

    # Stop must clear current_location immediately
    stop = client.post("/api/v1/farms/devices/ESP32_STOP_GPS/control", json={"action": "stop"})
    assert stop.status_code == 200
    assert stop.json()["mode"] == "OFF"

    db_session.expire_all()
    dev = db_session.query(Device).filter(Device.device_id == "ESP32_STOP_GPS").first()
    assert dev.current_location is None

    # Later batch without GPS must NOT get the old coordinates
    client.post(
        "/api/v1/farms/devices/ESP32_STOP_GPS/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    last_raw = _send_batch_raws(client, device_id="ESP32_STOP_GPS")
    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_STOP_GPS&limit=5").json()
    med = next(r for r in hist if r["id"] == last_raw["median_record_id"])
    assert med["latitude"] is None
    assert med["longitude"] is None
    assert med["is_pinned_point"] is False


def test_manual_pin_point_auto_rebuilds_unlocked_zone_boundary(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon ManualPin"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Pin"}).json()
    zone_id = zone["id"]

    pts = [
        (10.9500, 106.8400),
        (10.9500, 106.8404),
        (10.9504, 106.8404),
    ]
    for idx, (lat, lon) in enumerate(pts, start=1):
        ing = client.post(
            "/api/v1/telemetry/",
            json={
                "device_id": "ESP32_PIN_AUTO",
                "moisture": 55.0,
                "temperature": 27.5,
                "ec": 740.0,
                "ph": 6.4,
                "sample_count": 10,
            },
        )
        assert ing.status_code == 201
        pin = client.post(
            "/api/v1/telemetry/pin-point",
            json={
                "device_id": "ESP32_PIN_AUTO",
                "telemetry_record_id": ing.json()["record_id"],
                "zone_id": zone_id,
                "latitude": lat,
                "longitude": lon,
                "point_label": f"Đỉnh {idx}",
            },
        )
        assert pin.status_code == 201

    db_session.expire_all()
    z = db_session.query(Zone).filter(Zone.id == zone_id).first()
    assert z.boundary_geojson is not None
    assert z.boundary_geojson["type"] == "Polygon"
    assert z.area_m2 is not None and z.area_m2 > 0
    assert z.boundary_source == "auto"
    assert z.boundary_locked is False


def test_non_field_pinned_point_excluded_from_hull_on_subsequent_field_rebuild(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Exclude NonField"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Clean Hull"}).json()
    zone_id = zone["id"]

    lat0, lon0 = 10.950000, 106.840000
    dlat = 20.0 / 111320.0
    dlon = 20.0 / (111320.0 * math.cos(math.radians(lat0)))

    # 2 valid field-soil corners
    for lat, lon in [(lat0, lon0), (lat0, lon0 + dlon)]:
        client.post(
            "/api/v1/farms/devices/ESP32_EXCL_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_id,
                "latitude": lat,
                "longitude": lon,
                "is_field_soil": True,
            },
        )
        assert _send_batch_raws(client, device_id="ESP32_EXCL_01")["auto_boundary_rebuilt"] is False

    # 1 far-away non-field water test point (~1 km away) -> must NOT enter convex hull
    client.post(
        "/api/v1/farms/devices/ESP32_EXCL_01/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "zone_id": zone_id,
            "latitude": lat0 + 0.01,
            "longitude": lon0 + 0.01,
            "environment_type": "water_acid",
            "is_field_soil": False,
        },
    )
    assert _send_batch_raws(client, device_id="ESP32_EXCL_01", moisture=98.0, ec=700.0, ph=2.9)["auto_boundary_rebuilt"] is False

    # 3rd valid field-soil corner forming a 20m x 20m right triangle (~200 m²)
    client.post(
        "/api/v1/farms/devices/ESP32_EXCL_01/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "zone_id": zone_id,
            "latitude": lat0 + dlat,
            "longitude": lon0 + dlon,
            "environment_type": "field_production",
            "is_field_soil": True,
        },
    )
    res3 = _send_batch_raws(client, device_id="ESP32_EXCL_01")
    assert res3["auto_boundary_rebuilt"] is True

    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary["boundary_geojson"]["type"] == "Polygon"
    # If the 1 km away non-field point were included, area would be > 10,000 m²!
    assert 190.0 <= summary["area_m2"] <= 210.0


def test_direct_start_batch_without_gps_after_continuous_does_not_leak_location(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Epoch Leak"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Epoch"}).json()
    zone_id = zone["id"]

    # Start CONTINUOUS with GPS
    start_cont = client.post(
        "/api/v1/farms/devices/ESP32_LEAK_01/control",
        json={
            "action": "start_continuous",
            "zone_id": zone_id,
            "latitude": 10.9522,
            "longitude": 106.8422,
            "location_source": "mobile_gps",
        },
    )
    assert start_cont.status_code == 200

    # Directly switch to start_batch WITHOUT calling stop and WITHOUT GPS
    start_batch = client.post(
        "/api/v1/farms/devices/ESP32_LEAK_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    assert start_batch.status_code == 200

    db_session.expire_all()
    dev = db_session.query(Device).filter(Device.device_id == "ESP32_LEAK_01").first()
    assert dev.current_location is None

    last_raw = _send_batch_raws(client, device_id="ESP32_LEAK_01")
    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_LEAK_01&limit=5").json()
    med = next(r for r in hist if r["id"] == last_raw["median_record_id"])
    assert med["latitude"] is None
    assert med["longitude"] is None
    assert med["is_pinned_point"] is False


def test_control_command_rejects_partial_coordinates_with_422(client):
    res_lat_only = client.post(
        "/api/v1/farms/devices/ESP32_PARTIAL_01/control",
        json={"action": "start_batch", "latitude": 10.9500},
    )
    assert res_lat_only.status_code == 422

    res_lon_only = client.post(
        "/api/v1/farms/devices/ESP32_PARTIAL_01/control",
        json={"action": "start_continuous", "longitude": 106.8400},
    )
    assert res_lon_only.status_code == 422

