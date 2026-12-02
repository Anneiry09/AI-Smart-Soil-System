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
