import pytest

from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _setup_session_admin_and_devices(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    db_session = request.getfixturevalue("db_session")
    _, headers = create_auth_user(
        db_session,
        email="session.admin@smartsoil.vn",
        role="ADMIN",
        full_name="Session Admin",
    )
    # Seed UNCLAIMED devices to verify /api/v1/sessions/start auto-claims for Admin
    seed_devices_for_user(db_session, None, "ESP32_SESS_01", "ESP32_CAL_TEST")
    client.headers.update(headers)


def test_classify_quality_and_calibration_traceability():
    from app.modules.telemetry.quality import (
        apply_calibration,
        classify_telemetry_quality,
        resolve_is_field_soil,
    )

    q_ok = classify_telemetry_quality(55.0, 28.0, 650.0, 6.5, 45.0, 25.0, 80.0, "field_production")
    assert q_ok == "VALID"
    assert resolve_is_field_soil(None, "field_production") is True

    q_err = classify_telemetry_quality(6553.5, -40.0, 20000.0, 14.0, 0.0, 0.0, 0.0, "field_production")
    assert q_err == "HARDWARE_ERROR"

    # Non-field environments still have pure sensor quality VALID, while resolve_is_field_soil -> False
    q_water = classify_telemetry_quality(99.0, 27.0, 600.0, 4.2, 10.0, 10.0, 10.0, "water_acid")
    assert q_water == "VALID"
    for non_field in ("water_acid", "water_tap", "soil_dry", "soil_moist", "soil_fertilized", "air_idle", "other_test", "custom_lab"):
        assert resolve_is_field_soil(None, non_field) is False
    assert resolve_is_field_soil(True, "custom_label") is True
    assert resolve_is_field_soil(False, "field_production") is False

    raw = {"moisture": 50.0, "temperature": 28.0, "ec": 600.0, "ph": 6.8, "nitrogen": 40.0, "phosphorus": 20.0, "potassium": 60.0}
    cfg = {"ph_offset": -0.2, "moisture_offset": 2.5, "ec_scale": 1.1}
    cal = apply_calibration(raw, cfg)
    assert cal["ph"] == 6.6
    assert cal["moisture"] == 52.5
    assert cal["ec"] == 660.0
    assert cal["applied_config"] == cfg


def test_start_session_auto_closes_previous_active_session(client):
    s1 = client.post("/api/v1/sessions/start", json={
        "device_id": "ESP32_SESS_01",
        "session_name": "Phien 1",
        "environment_type": "soil_dry",
    })
    assert s1.status_code == 201
    s1_id = s1.json()["id"]
    assert s1.json()["is_active"] is True

    s2 = client.post("/api/v1/sessions/start", json={
        "device_id": "ESP32_SESS_01",
        "session_name": "Phien 2",
        "environment_type": "soil_moist",
    })
    assert s2.status_code == 201
    assert s2.json()["is_active"] is True

    all_sessions = client.get("/api/v1/sessions/?device_id=ESP32_SESS_01").json()
    active_count = sum(1 for s in all_sessions if s["is_active"])
    assert active_count == 1
    old = next(s for s in all_sessions if s["id"] == s1_id)
    assert old["is_active"] is False
    assert old["ended_at"] is not None


def test_water_test_excluded_from_clean_csv_and_extreme_raw_persists(client):
    s_res = client.post("/api/v1/sessions/start", json={
        "device_id": "ESP32_CAL_TEST",
        "session_name": "Test nuoc chanh",
        "environment_type": "water_acid",
    })
    assert s_res.status_code == 201
    sid = s_res.json()["id"]

    ing_water = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_CAL_TEST",
        "moisture": 99.0, "temperature": 27.0, "ec": 600.0, "ph": 4.2,
        "nitrogen": 10.0, "phosphorus": 10.0, "potassium": 10.0,
    })
    assert ing_water.status_code == 201

    # Dừng phiên test -> gửi mẫu lỗi phần cứng cực trị (6553.5) vẫn phải lưu được DB
    stop_res = client.post(f"/api/v1/sessions/{sid}/stop")
    assert stop_res.status_code == 200

    ing_err = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_CAL_TEST",
        "moisture": 6553.5, "temperature": -40.0, "ec": 65535.0, "ph": 6553.5,
        "nitrogen": 0.0, "phosphorus": 0.0, "potassium": 0.0,
    })
    assert ing_err.status_code == 201

    # Gửi 1 mẫu đất hợp lệ
    ing_ok = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_CAL_TEST",
        "moisture": 58.0, "temperature": 28.0, "ec": 720.0, "ph": 6.4,
        "nitrogen": 50.0, "phosphorus": 30.0, "potassium": 90.0,
    })
    assert ing_ok.status_code == 201

    clean_csv = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_CAL_TEST&clean_only=true")
    assert clean_csv.status_code == 200
    assert "is_field_soil" in clean_csv.text
    assert "is_clean_for_training" not in clean_csv.text
    assert "4.2" not in clean_csv.text
    assert "6553.5" not in clean_csv.text
    assert "6.4" in clean_csv.text

    field_csv = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_CAL_TEST&field_only=true")
    assert field_csv.status_code == 200
    assert field_csv.text == clean_csv.text

    session_csv = client.get(f"/api/v1/telemetry/export-csv?session_id={sid}")
    assert session_csv.status_code == 200
    assert "4.2" in session_csv.text
