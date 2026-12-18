from app.core.config import settings
from app.modules.farms.models import Device
from tests.conftest import create_auth_user


def test_create_farm_zone_and_assign_device_calibration(client, db_session):
    _, admin_headers = create_auth_user(
        db_session, email="admin.farms@smartsoil.vn", role="ADMIN"
    )
    _, user_headers = create_auth_user(
        db_session, email="farmer.farms@smartsoil.vn", role="USER"
    )

    farm_res = client.post(
        "/api/v1/farms/",
        json={
            "name": "Vuon Test",
            "location": "Dong Nai",
            "latitude": 10.95,
            "longitude": 106.84,
        },
        headers=user_headers,
    )
    assert farm_res.status_code == 201
    farm = farm_res.json()

    zone_res = client.post(
        f"/api/v1/farms/{farm['id']}/zones",
        json={
            "name": "Lo Sau Rieng",
            "crop_type": "durian",
            "soil_type": "dat do bazan",
        },
        headers=user_headers,
    )
    assert zone_res.status_code == 201
    zone = zone_res.json()
    assert zone["crop_type"] == "durian"

    dev_res = client.post(
        "/api/v1/admin/devices",
        json={
            "device_id": "ESP32_SOIL_01",
            "name": "Node Vuon A",
            "issue_api_key": True,
        },
        headers=admin_headers,
    )
    assert dev_res.status_code == 201
    assert dev_res.json()["plain_api_key"] is not None

    claim_res = client.post(
        "/api/v1/devices/claim",
        json={"claim_code": dev_res.json()["claim_code"]},
        headers=user_headers,
    )
    assert claim_res.status_code == 200

    loc_res = client.patch(
        "/api/v1/farms/devices/ESP32_SOIL_01/location",
        json={"deployment_mode": "PORTABLE", "zone_id": zone["id"]},
        headers=user_headers,
    )
    assert loc_res.status_code == 200
    assert loc_res.json()["zone_id"] == zone["id"]

    cal_res = client.patch(
        "/api/v1/admin/devices/ESP32_SOIL_01/calibration",
        json={
            "ph_offset": -0.3,
            "ph_scale": 1.02,
            "moisture_offset": 2.0,
            "ec_scale": 1.05,
        },
        headers=admin_headers,
    )
    assert cal_res.status_code == 200
    assert cal_res.json()["calibration_config"]["ph_offset"] == -0.3
    assert cal_res.json()["calibration_config"]["ph_scale"] == 1.02
    assert cal_res.json()["calibration_config"]["moisture_offset"] == 2.0


def test_device_api_key_enforcement_when_enabled(client, db_session, monkeypatch):
    _, admin_headers = create_auth_user(
        db_session, email="admin.sec@smartsoil.vn", role="ADMIN"
    )
    _, user_headers = create_auth_user(
        db_session, email="farmer.sec@smartsoil.vn", role="USER"
    )

    dev_res = client.post(
        "/api/v1/admin/devices",
        json={
            "device_id": "ESP32_SEC_01",
            "name": "Node Bao Mat",
            "issue_api_key": True,
        },
        headers=admin_headers,
    )
    assert dev_res.status_code == 201
    api_key = dev_res.json()["plain_api_key"]

    assert (
        client.post(
            "/api/v1/devices/claim",
            json={"claim_code": dev_res.json()["claim_code"]},
            headers=user_headers,
        ).status_code
        == 200
    )

    payload = {
        "device_id": "ESP32_SEC_01",
        "moisture": 55.0,
        "temperature": 28.0,
        "ec": 700.0,
        "ph": 6.5,
        "nitrogen": 45.0,
        "phosphorus": 25.0,
        "potassium": 80.0,
    }

    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)
    bad = client.post("/api/v1/telemetry/", json=payload)
    assert bad.status_code == 401

    wrong = client.post(
        "/api/v1/telemetry/", json=payload, headers={"X-Device-Key": "wrong_key"}
    )
    assert wrong.status_code == 403

    good = client.post(
        "/api/v1/telemetry/", json=payload, headers={"X-Device-Key": api_key}
    )
    assert good.status_code == 201


def test_jwt_and_role_enforcement_on_domain_and_admin_routes(client, db_session):
    # Unauthenticated read and write requests return 401
    assert client.get("/api/v1/farms/").status_code == 401
    assert client.get("/api/v1/telemetry/latest").status_code == 401
    assert client.post("/api/v1/farms/", json={"name": "Vuon Bi Chan"}).status_code == 401
    assert (
        client.post(
            "/api/v1/admin/devices",
            json={"device_id": "ESP32_SOIL_01", "name": "Hijack", "issue_api_key": True},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={"action": "start_batch"},
        ).status_code
        == 401
    )
    assert (
        client.patch(
            "/api/v1/admin/devices/ESP32_SOIL_01/calibration",
            json={"ph_offset": 0.2},
        ).status_code
        == 401
    )
    assert client.delete("/api/v1/telemetry/raw").status_code == 401
    assert client.delete("/api/v1/map/points").status_code == 401
    assert (
        client.post(
            "/api/v1/sessions/start",
            json={"device_id": "ESP32_SOIL_01", "session_name": "Phien chan"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/telemetry/pin-point",
            json={"device_id": "ESP32_SOIL_01", "latitude": 10.8, "longitude": 106.6},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/map/checkin",
            json={"device_id": "ESP32_SOIL_01", "latitude": 10.8, "longitude": 106.6},
        ).status_code
        == 401
    )
    assert (
        client.post(
            "/api/v1/recommendations/care-actions",
            json={"zone_id": 1, "action_type": "irrigate"},
        ).status_code
        == 401
    )

    # Invalid JWT returns 401
    assert (
        client.post(
            "/api/v1/farms/",
            json={"name": "Vuon Sai Token"},
            headers={"Authorization": "Bearer invalid.jwt.token"},
        ).status_code
        == 401
    )

    _, admin_headers = create_auth_user(
        db_session, email="admin.routes@smartsoil.vn", role="ADMIN"
    )
    _, user_headers = create_auth_user(
        db_session, email="user.routes@smartsoil.vn", role="USER"
    )

    # USER blocked from Admin provisioning & test sessions (403)
    assert (
        client.post(
            "/api/v1/admin/devices",
            json={"device_id": "ESP32_SOIL_01", "name": "Node"},
            headers=user_headers,
        ).status_code
        == 403
    )

    # ADMIN provisions device & updates calibration
    dev_res = client.post(
        "/api/v1/admin/devices",
        json={"device_id": "ESP32_SOIL_01", "name": "Node Hop Le", "issue_api_key": True},
        headers=admin_headers,
    )
    assert dev_res.status_code == 201
    assert (
        client.patch(
            "/api/v1/admin/devices/ESP32_SOIL_01/calibration",
            json={"ph_offset": 0.1},
            headers=admin_headers,
        ).status_code
        == 200
    )

    # Admin starts test session on UNCLAIMED device (auto-claims) and later releases via force-unbind
    sess_res = client.post(
        "/api/v1/sessions/start",
        json={"device_id": "ESP32_SOIL_01", "session_name": "Phien Admin"},
        headers=admin_headers,
    )
    assert sess_res.status_code == 201
    assert (
        client.post(
            "/api/v1/admin/devices/ESP32_SOIL_01/force-unbind",
            headers=admin_headers,
        ).status_code
        == 200
    )

    # USER creates farm, claims device, controls measurement, and cleans up own data
    farm_res = client.post(
        "/api/v1/farms/", json={"name": "Vuon Hop Le"}, headers=user_headers
    )
    assert farm_res.status_code == 201
    assert (
        client.post(
            "/api/v1/devices/claim",
            json={"claim_code": dev_res.json()["claim_code"]},
            headers=user_headers,
        ).status_code
        == 200
    )
    ctrl_res = client.post(
        "/api/v1/farms/devices/ESP32_SOIL_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
        headers=user_headers,
    )
    assert ctrl_res.status_code == 200
    assert client.delete("/api/v1/telemetry/raw", headers=user_headers).status_code == 200
    assert client.delete("/api/v1/map/points", headers=user_headers).status_code == 200


def test_device_control_heartbeat_enforces_device_key(client, db_session, monkeypatch):
    _, admin_headers = create_auth_user(
        db_session, email="admin.hb@smartsoil.vn", role="ADMIN"
    )
    _, user_headers = create_auth_user(
        db_session, email="user.hb@smartsoil.vn", role="USER"
    )

    dev_res = client.post(
        "/api/v1/admin/devices",
        json={
            "device_id": "ESP32_SEC_01",
            "name": "Node Control Auth",
            "issue_api_key": True,
        },
        headers=admin_headers,
    )
    assert dev_res.status_code == 201
    api_key = dev_res.json()["plain_api_key"]

    assert (
        client.post(
            "/api/v1/devices/claim",
            json={"claim_code": dev_res.json()["claim_code"]},
            headers=user_headers,
        ).status_code
        == 200
    )

    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)

    # ESP32 heartbeat polling requires valid X-Device-Key
    assert client.get("/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=true").status_code == 401
    assert (
        client.get(
            "/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=true",
            headers={"X-Device-Key": "wrong_key"},
        ).status_code
        == 403
    )
    ok_hb = client.get(
        "/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=true",
        headers={"X-Device-Key": api_key},
    )
    assert ok_hb.status_code == 200
    assert ok_hb.json()["device_id"] == "ESP32_SEC_01"

    # Web/Flutter dashboard read (heartbeat=false) requires JWT (no X-Device-Key needed)
    assert (
        client.get("/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=false").status_code
        == 401
    )
    ok_dash = client.get(
        "/api/v1/farms/devices/ESP32_SEC_01/control?heartbeat=false",
        headers=user_headers,
    )
    assert ok_dash.status_code == 200
    assert ok_dash.json()["device_id"] == "ESP32_SEC_01"
    assert ok_dash.json()["is_online"] is True

    # Unknown device with heartbeat=false returns 404 without creating a DB row
    unknown_res = client.get(
        "/api/v1/farms/devices/UNKNOWN_NODE/control?heartbeat=false",
        headers=user_headers,
    )
    assert unknown_res.status_code == 404
    assert db_session.query(Device).filter(Device.device_id == "UNKNOWN_NODE").first() is None
