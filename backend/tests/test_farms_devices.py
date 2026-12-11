def test_create_farm_zone_and_assign_device_calibration(client):
    farm_res = client.post("/api/v1/farms/", json={
        "name": "Vuon Test",
        "location": "Dong Nai",
        "latitude": 10.95,
        "longitude": 106.84,
    })
    assert farm_res.status_code == 201
    farm = farm_res.json()

    zone_res = client.post(f"/api/v1/farms/{farm['id']}/zones", json={
        "name": "Lo Sau Rieng",
        "crop_type": "durian",
        "soil_type": "dat do bazan",
    })
    assert zone_res.status_code == 201
    zone = zone_res.json()
    assert zone["crop_type"] == "durian"

    dev_res = client.post("/api/v1/farms/devices", json={
        "device_id": "ESP32_SOIL_01",
        "name": "Node Vuon A",
        "zone_id": zone["id"],
        "issue_api_key": True,
    })
    assert dev_res.status_code == 201
    assert dev_res.json()["plain_api_key"] is not None

    cal_res = client.patch("/api/v1/farms/devices/ESP32_SOIL_01/calibration", json={
        "ph_offset": -0.3,
        "moisture_offset": 2.0,
        "ec_scale": 1.05,
    })
    assert cal_res.status_code == 200
    assert cal_res.json()["calibration_config"]["ph_offset"] == -0.3
    assert cal_res.json()["calibration_config"]["moisture_offset"] == 2.0


def test_device_api_key_enforcement_when_enabled(client, monkeypatch):
    from app.core.config import settings

    dev_res = client.post("/api/v1/farms/devices", json={
        "device_id": "ESP32_SEC_01",
        "name": "Node Bao Mat",
        "issue_api_key": True,
    })
    assert dev_res.status_code == 201
    api_key = dev_res.json()["plain_api_key"]

    payload = {
        "device_id": "ESP32_SEC_01",
        "moisture": 55.0, "temperature": 28.0, "ec": 700.0, "ph": 6.5,
        "nitrogen": 45.0, "phosphorus": 25.0, "potassium": 80.0,
    }

    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)
    bad = client.post("/api/v1/telemetry/", json=payload)
    assert bad.status_code == 401

    wrong = client.post("/api/v1/telemetry/", json=payload, headers={"X-Device-Key": "wrong_key"})
    assert wrong.status_code == 403

    good = client.post("/api/v1/telemetry/", json=payload, headers={"X-Device-Key": api_key})
    assert good.status_code == 201


def test_admin_api_key_enforcement_on_mutating_routes(client, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "ADMIN_API_KEY", "super-secret")

    # Public read endpoints remain accessible without admin key
    assert client.get("/api/v1/farms/").status_code == 200
    assert client.get("/api/v1/telemetry/latest").status_code == 200

    # Unauthenticated mutating/management requests return 401
    assert client.post("/api/v1/farms/", json={"name": "Vuon Bi Chan"}).status_code == 401
    assert client.post("/api/v1/farms/devices", json={
        "device_id": "ESP32_SOIL_01",
        "name": "Hijack",
        "issue_api_key": True,
    }).status_code == 401
    assert client.post("/api/v1/farms/devices/ESP32_SOIL_01/control", json={
        "action": "start_batch",
    }).status_code == 401
    assert client.patch("/api/v1/farms/devices/ESP32_SOIL_01/calibration", json={
        "ph_offset": 0.2,
    }).status_code == 401
    assert client.delete("/api/v1/telemetry/raw").status_code == 401
    assert client.delete("/api/v1/map/points").status_code == 401
    assert client.post("/api/v1/sessions/start", json={
        "device_id": "ESP32_SOIL_01",
        "session_name": "Phien chan",
    }).status_code == 401
    assert client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_SOIL_01",
        "latitude": 10.8,
        "longitude": 106.6,
    }).status_code == 401
    assert client.post("/api/v1/map/checkin", json={
        "device_id": "ESP32_SOIL_01",
        "latitude": 10.8,
        "longitude": 106.6,
    }).status_code == 401
    assert client.post("/api/v1/recommendations/care-actions", json={
        "zone_id": 1,
        "action_type": "irrigate",
    }).status_code == 401

    # Wrong admin key returns 403
    assert client.post(
        "/api/v1/farms/",
        json={"name": "Vuon Sai Key"},
        headers={"X-Admin-Key": "wrong-key"},
    ).status_code == 403
    assert client.post(
        "/api/v1/farms/devices",
        json={"device_id": "ESP32_SOIL_01", "name": "Sai Bearer"},
        headers={"Authorization": "Bearer wrong-key"},
    ).status_code == 403

    # Valid X-Admin-Key succeeds
    admin_headers = {"X-Admin-Key": "super-secret"}
    farm_res = client.post("/api/v1/farms/", json={"name": "Vuon Hop Le"}, headers=admin_headers)
    assert farm_res.status_code == 201
    dev_res = client.post(
        "/api/v1/farms/devices",
        json={"device_id": "ESP32_SOIL_01", "name": "Node Hop Le", "issue_api_key": True},
        headers=admin_headers,
    )
    assert dev_res.status_code == 201
    ctrl_res = client.post(
        "/api/v1/farms/devices/ESP32_SOIL_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
        headers=admin_headers,
    )
    assert ctrl_res.status_code == 200
    cal_res = client.patch(
        "/api/v1/farms/devices/ESP32_SOIL_01/calibration",
        json={"ph_offset": 0.1},
        headers=admin_headers,
    )
    assert cal_res.status_code == 200

    # Valid Authorization: Bearer token also succeeds
    bearer_headers = {"Authorization": "Bearer super-secret"}
    sess_res = client.post(
        "/api/v1/sessions/start",
        json={"device_id": "ESP32_SOIL_01", "session_name": "Phien Bearer"},
        headers=bearer_headers,
    )
    assert sess_res.status_code == 201
    assert client.delete("/api/v1/telemetry/raw", headers=bearer_headers).status_code == 200
    assert client.delete("/api/v1/map/points", headers=bearer_headers).status_code == 200


def test_device_control_heartbeat_enforces_device_key(client, db_session, monkeypatch):
    from app.core.config import settings
    from app.modules.farms.models import Device

    dev_res = client.post("/api/v1/farms/devices", json={
        "device_id": "ESP32_SEC_01",
        "name": "Node Control Auth",
        "issue_api_key": True,
    })
    assert dev_res.status_code == 201
    api_key = dev_res.json()["plain_api_key"]

    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)

    # ESP32 heartbeat polling requires valid X-Device-Key
    assert client.get("/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=true").status_code == 401
    assert client.get(
        "/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=true",
        headers={"X-Device-Key": "wrong_key"},
    ).status_code == 403
    ok_hb = client.get(
        "/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=true",
        headers={"X-Device-Key": api_key},
    )
    assert ok_hb.status_code == 200
    assert ok_hb.json()["is_online"] is True

    # Web/Flutter dashboard read (heartbeat=false) stays open without X-Device-Key
    ok_dash = client.get("/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=false")
    assert ok_dash.status_code == 200
    assert ok_dash.json()["device_id"] == "ESP32_SEC_01"

    # Unknown device with heartbeat=false returns read-only OFF without creating a DB row
    unknown_res = client.get("/api/v1/farms/devices/UNKNOWN_NODE/control?heartbeat=false")
    assert unknown_res.status_code == 200
    body = unknown_res.json()
    assert body["device_id"] == "UNKNOWN_NODE"
    assert body["mode"] == "OFF"
    assert body["is_measuring"] is False
    assert body["is_online"] is False
    assert db_session.query(Device).filter(Device.device_id == "UNKNOWN_NODE").first() is None
