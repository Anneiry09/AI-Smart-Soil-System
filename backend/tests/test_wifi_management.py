from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import inspect

from app.core.config import settings
from app.modules.farms.models import Device
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture()
def wifi_owner(db_session):
    user, headers = create_auth_user(
        db_session, email="wifi.owner@smartsoil.vn", role="USER"
    )
    seed_devices_for_user(
        db_session,
        user,
        "ESP32_WIFI_01",
        "ESP32_WIFI_AUTH",
        "ESP32_WIFI_PW",
        "ESP32_WIFI_SW",
        "ESP32_WIFI_LEAK",
        "ESP32_WIFI_ACK",
        "ESP32_WIFI_TTL",
        "ESP32_WIFI_FORGET",
        "ESP32_THROTTLE",
        "ESP32_WIFI_IDEMP",
    )
    return user, headers


@pytest.fixture(autouse=True)
def _attach_wifi_owner_headers(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    _, headers = request.getfixturevalue("wifi_owner")
    client.headers.update(headers)


def _register_device(
    db_session,
    owner,
    device_id: str = "ESP32_WIFI_01",
    issue_api_key: bool = True,
):
    seeded = seed_devices_for_user(
        db_session, owner, device_id, issue_api_key=issue_api_key
    )
    dev, plain_key = seeded[device_id]
    return {"device_id": dev.device_id, "plain_api_key": plain_key}


def test_wifi_schema_columns_and_indexes_exist(test_engine):
    insp = inspect(test_engine)
    assert "device_wifi_commands" in set(insp.get_table_names())

    zone_cols = {c["name"] for c in insp.get_columns("zones")}
    assert {"boundary_source", "boundary_locked"}.issubset(zone_cols)

    device_cols = {c["name"] for c in insp.get_columns("devices")}
    assert "wifi_status" in device_cols

    cmd_indexes = {idx["name"] for idx in insp.get_indexes("device_wifi_commands")}
    assert {"uq_one_active_wifi_switch_per_device", "idx_wifi_cmd_device_status"}.issubset(cmd_indexes)


def test_enqueue_wifi_commands_requires_admin_auth(client, db_session):
    owner_headers = {"Authorization": client.headers.pop("Authorization")}
    _, stranger_headers = create_auth_user(
        db_session, email="wifi.stranger@smartsoil.vn", role="USER"
    )

    url = "/api/v1/farms/devices/ESP32_WIFI_AUTH/wifi/commands"
    payload = {"action": "add", "ssid": "FarmNet24", "password": "password123"}

    # Missing JWT -> 401
    assert client.post(url, json=payload).status_code == 401

    # Non-owner JWT -> 403
    assert client.post(url, json=payload, headers=stranger_headers).status_code == 403

    # Valid owner JWT -> 201 for add, switch, forget
    r_add = client.post(
        url,
        json={"action": "add", "ssid": "FarmNet24", "password": "password123"},
        headers=owner_headers,
    )
    assert r_add.status_code == 201
    assert "password" not in r_add.json()

    r_switch = client.post(
        url,
        json={"action": "switch", "ssid": "BackupWiFi", "password": "password456"},
        headers=owner_headers,
    )
    assert r_switch.status_code == 201
    assert "password" not in r_switch.json()

    r_forget = client.post(
        url,
        json={"action": "forget", "ssid": "OldWiFi"},
        headers=owner_headers,
    )
    assert r_forget.status_code == 201
    assert "password" not in r_forget.json()


def test_wifi_password_validation_open_and_wpa2_bounds(client):
    url = "/api/v1/farms/devices/ESP32_WIFI_PW/wifi/commands"

    # Empty string (Open Wi-Fi) -> accepted
    r_open = client.post(url, json={"action": "add", "ssid": "OpenFarm", "password": ""})
    assert r_open.status_code == 201

    # None -> normalized to Open Wi-Fi -> accepted
    r_none = client.post(url, json={"action": "add", "ssid": "OpenFarm2", "password": None})
    assert r_none.status_code == 201

    # 8 chars -> accepted
    r_min = client.post(url, json={"action": "add", "ssid": "WpaMin", "password": "a" * 8})
    assert r_min.status_code == 201

    # 63 chars -> accepted
    r_max = client.post(url, json={"action": "add", "ssid": "WpaMax", "password": "b" * 63})
    assert r_max.status_code == 201

    # 1..7 chars -> rejected (400 or 422)
    for bad_len in (1, 4, 7):
        r_short = client.post(url, json={"action": "add", "ssid": "ShortPw", "password": "x" * bad_len})
        assert r_short.status_code in (400, 422)

    # >63 chars -> rejected (400 or 422)
    r_long = client.post(url, json={"action": "add", "ssid": "LongPw", "password": "y" * 64})
    assert r_long.status_code in (400, 422)


def test_single_active_switch_enforced_when_pending_and_in_progress(client):
    device_id = "ESP32_WIFI_SW"
    cmd_url = f"/api/v1/farms/devices/{device_id}/wifi/commands"

    r1 = client.post(cmd_url, json={"action": "switch", "ssid": "NetA", "password": "password123"})
    assert r1.status_code == 201
    assert r1.json()["status"] == "pending"

    # Second switch while first is pending -> 409 Conflict
    r2 = client.post(cmd_url, json={"action": "switch", "ssid": "NetB", "password": "password456"})
    assert r2.status_code == 409

    # Heartbeat transitions first switch to in_progress
    hb = client.get(f"/api/v1/farms/devices/{device_id}/control?heartbeat=true")
    assert hb.status_code == 200
    assert hb.json()["pending_wifi_command"]["id"] == r1.json()["id"]

    # Second switch while first is in_progress -> still 409 Conflict
    r3 = client.post(cmd_url, json={"action": "switch", "ssid": "NetC", "password": "password789"})
    assert r3.status_code == 409


def test_no_password_leak_on_dashboard_and_heartbeat_claims_command(client):
    device_id = "ESP32_WIFI_LEAK"
    secret_pw = "SuperSecretPass99"

    r = client.post(
        f"/api/v1/farms/devices/{device_id}/wifi/commands",
        json={"action": "switch", "ssid": "Greenhouse24", "password": secret_pw},
    )
    assert r.status_code == 201
    cmd_id = r.json()["id"]
    assert secret_pw not in r.text
    assert "password" not in r.json()

    # Dashboard GET /wifi must NEVER contain password
    overview = client.get(f"/api/v1/farms/devices/{device_id}/wifi")
    assert overview.status_code == 200
    assert secret_pw not in overview.text
    ov_json = overview.json()
    assert ov_json["active_command"]["id"] == cmd_id
    assert ov_json["active_command"]["status"] == "pending"
    assert "password" not in ov_json["active_command"]
    assert all("password" not in item for item in ov_json["recent_commands"])

    # Dashboard GET /control?heartbeat=false must NEVER include pending_wifi_command or password
    dash_ctrl = client.get(f"/api/v1/farms/devices/{device_id}/control?heartbeat=false")
    assert dash_ctrl.status_code == 200
    assert secret_pw not in dash_ctrl.text
    assert dash_ctrl.json()["pending_wifi_command"] is None

    # ESP32 heartbeat GET /control?heartbeat=true delivers pending_wifi_command WITH password and transitions to in_progress
    esp_ctrl = client.get(f"/api/v1/farms/devices/{device_id}/control?heartbeat=true")
    assert esp_ctrl.status_code == 200
    pending = esp_ctrl.json()["pending_wifi_command"]
    assert pending is not None
    assert pending["id"] == cmd_id
    assert pending["action"] == "switch"
    assert pending["ssid"] == "Greenhouse24"
    assert pending["password"] == secret_pw

    # Overview now shows status == in_progress and still no password
    overview2 = client.get(f"/api/v1/farms/devices/{device_id}/wifi")
    assert overview2.status_code == 200
    assert secret_pw not in overview2.text
    assert overview2.json()["active_command"]["status"] == "in_progress"


def test_ack_marks_status_saves_error_code_and_wipes_password_in_db(client, db_session):
    from app.modules.farms.models import DeviceWifiCommand

    device_id = "ESP32_WIFI_ACK"
    cmd_url = f"/api/v1/farms/devices/{device_id}/wifi/commands"

    # 1. Failed ACK
    r_fail = client.post(cmd_url, json={"action": "switch", "ssid": "BadNet", "password": "wrongpassword"})
    assert r_fail.status_code == 201
    fail_id = r_fail.json()["id"]

    ack_fail = client.post(
        f"{cmd_url}/{fail_id}/ack",
        json={
            "success": False,
            "error_code": "auth_fail",
            "error_message": "Sai mật khẩu Wi-Fi",
        },
    )
    assert ack_fail.status_code == 200
    body = ack_fail.json()
    assert body["status"] == "failed"
    assert body["error_code"] == "auth_fail"
    assert body["acked_at"] is not None
    assert "password" not in body

    db_session.expire_all()
    row_fail = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == fail_id).one()
    assert row_fail.status == "failed"
    assert row_fail.error_code == "auth_fail"
    assert row_fail.password is None

    # 2. Succeeded ACK with wifi_status update
    r_ok = client.post(cmd_url, json={"action": "switch", "ssid": "GoodNet", "password": "goodpassword"})
    assert r_ok.status_code == 201
    ok_id = r_ok.json()["id"]

    ack_ok = client.post(
        f"{cmd_url}/{ok_id}/ack",
        json={
            "success": True,
            "wifi_status": {
                "connected_ssid": "GoodNet",
                "rssi": -58,
                "ap_ssid": "SmartSoil-Setup-0001",
                "saved_networks": [
                    {"ssid": "GoodNet", "rssi": -58, "is_connected": True},
                ],
            },
        },
    )
    assert ack_ok.status_code == 200
    assert ack_ok.json()["status"] == "succeeded"
    assert ack_ok.json()["error_code"] is None

    db_session.expire_all()
    row_ok = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == ok_id).one()
    assert row_ok.status == "succeeded"
    assert row_ok.password is None

    dev = db_session.query(Device).filter(Device.device_id == device_id).one()
    assert dev.wifi_status["connected_ssid"] == "GoodNet"
    assert dev.wifi_status["rssi"] == -58


def test_ttl_expiration_wipes_password_and_unblocks_new_switch(client, db_session):
    from app.modules.farms.models import DeviceWifiCommand

    device_id = "ESP32_WIFI_TTL"
    cmd_url = f"/api/v1/farms/devices/{device_id}/wifi/commands"

    r1 = client.post(
        cmd_url,
        json={"action": "switch", "ssid": "StaleNet", "password": "stalePassword123", "ttl_seconds": 300},
    )
    assert r1.status_code == 201
    cmd1_id = r1.json()["id"]

    # Force expires_at into the past directly in PostgreSQL
    row1 = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd1_id).one()
    assert row1.password == "stalePassword123"
    row1.expires_at = datetime.now(timezone.utc) - timedelta(seconds=10)
    db_session.commit()

    # Heartbeat expires stale command and returns no pending command
    hb = client.get(f"/api/v1/farms/devices/{device_id}/control?heartbeat=true")
    assert hb.status_code == 200
    assert hb.json()["pending_wifi_command"] is None

    db_session.expire_all()
    row1_after = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd1_id).one()
    assert row1_after.status == "expired"
    assert row1_after.error_code == "timeout"
    assert row1_after.password is None

    # Now a new switch command succeeds (no longer blocked by 409)
    r2 = client.post(cmd_url, json={"action": "switch", "ssid": "FreshNet", "password": "freshPassword123"})
    assert r2.status_code == 201
    assert r2.json()["status"] == "pending"


def test_forget_blocks_sole_connected_network_unless_confirmed(client):
    device_id = "ESP32_WIFI_FORGET"
    sync_url = f"/api/v1/farms/devices/{device_id}/wifi/sync"
    cmd_url = f"/api/v1/farms/devices/{device_id}/wifi/commands"

    r_sync = client.post(
        sync_url,
        json={
            "connected_ssid": "OnlyNet",
            "rssi": -65,
            "ap_ssid": "SmartSoil-Setup-1234",
            "saved_networks": [
                {"ssid": "OnlyNet", "rssi": -65, "is_connected": True},
            ],
        },
    )
    assert r_sync.status_code == 200

    # Without confirm_disconnect -> 409 Conflict
    r_blocked = client.post(cmd_url, json={"action": "forget", "ssid": "OnlyNet"})
    assert r_blocked.status_code == 409

    # With confirm_disconnect=True -> 201 Created
    r_ok = client.post(
        cmd_url,
        json={"action": "forget", "ssid": "OnlyNet", "confirm_disconnect": True},
    )
    assert r_ok.status_code == 201
    assert r_ok.json()["confirm_disconnect"] is True


def test_wifi_sync_enforces_device_key_and_strips_password(client, db_session, wifi_owner, monkeypatch):
    owner, _ = wifi_owner
    dev = _register_device(db_session, owner, device_id="ESP32_WIFI_SYNC", issue_api_key=True)
    api_key = dev["plain_api_key"]
    sync_url = "/api/v1/farms/devices/ESP32_WIFI_SYNC/wifi/sync"

    payload_with_extra_pw = {
        "connected_ssid": "FarmMain",
        "rssi": -60,
        "ap_ssid": "SmartSoil-Setup-9999",
        "password": "SHOULD_NEVER_BE_SAVED",
        "saved_networks": [
            {
                "ssid": "FarmMain",
                "rssi": -60,
                "is_connected": True,
                "password": "ALSO_NEVER_SAVED",
            }
        ],
    }

    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)

    assert client.post(sync_url, json=payload_with_extra_pw).status_code == 401
    assert (
        client.post(sync_url, json=payload_with_extra_pw, headers={"X-Device-Key": "wrong"}).status_code == 403
    )

    ok = client.post(sync_url, json=payload_with_extra_pw, headers={"X-Device-Key": api_key})
    assert ok.status_code == 200
    assert "SHOULD_NEVER_BE_SAVED" not in ok.text
    assert "ALSO_NEVER_SAVED" not in ok.text

    db_session.expire_all()
    row = db_session.query(Device).filter(Device.device_id == "ESP32_WIFI_SYNC").one()
    assert row.wifi_status["connected_ssid"] == "FarmMain"
    assert "password" not in row.wifi_status
    assert all("password" not in item for item in row.wifi_status["saved_networks"])


def test_last_seen_at_write_throttling_within_5_seconds(client, db_session):
    device_id = "ESP32_THROTTLE"
    ctrl_url = f"/api/v1/farms/devices/{device_id}/control?heartbeat=true"
    dash_url = f"/api/v1/farms/devices/{device_id}/control?heartbeat=false"

    # First heartbeat writes last_seen_at
    r1 = client.get(ctrl_url)
    assert r1.status_code == 200
    assert client.get(dash_url).json()["is_online"] is True

    db_session.expire_all()
    dev1 = db_session.query(Device).filter(Device.device_id == device_id).one()
    first_seen = dev1.last_seen_at
    assert first_seen is not None

    # Immediate second heartbeat (< 5s) keeps is_online=True without overwriting last_seen_at in DB
    r2 = client.get(ctrl_url)
    assert r2.status_code == 200
    assert client.get(dash_url).json()["is_online"] is True

    db_session.expire_all()
    dev2 = db_session.query(Device).filter(Device.device_id == device_id).one()
    assert dev2.last_seen_at == first_seen

    # Move last_seen_at back by 6 seconds -> next heartbeat DOES update last_seen_at
    stale_ts = datetime.now(timezone.utc) - timedelta(seconds=6)
    dev2.last_seen_at = stale_ts
    db_session.commit()

    r3 = client.get(ctrl_url)
    assert r3.status_code == 200
    assert client.get(dash_url).json()["is_online"] is True

    db_session.expire_all()
    dev3 = db_session.query(Device).filter(Device.device_id == device_id).one()
    assert dev3.last_seen_at > stale_ts


def test_partial_unique_index_and_edge_cases(client, db_session, wifi_owner, monkeypatch):
    import pytest
    from sqlalchemy.exc import IntegrityError
    from app.modules.farms.models import DeviceWifiCommand

    owner, _ = wifi_owner
    dev = _register_device(db_session, owner, device_id="ESP32_WIFI_EDGE", issue_api_key=True)
    api_key = dev["plain_api_key"]
    cmd_url = "/api/v1/farms/devices/ESP32_WIFI_EDGE/wifi/commands"

    # SSID > 32 UTF-8 bytes rejected
    r_bad_ssid = client.post(cmd_url, json={"action": "add", "ssid": "A" * 33, "password": "password123"})
    assert r_bad_ssid.status_code == 422

    # forget always stores password=None even if caller passes a password
    r_forget = client.post(cmd_url, json={"action": "forget", "ssid": "OldNet", "password": "ignoredPassword"})
    assert r_forget.status_code == 201
    forget_row = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == r_forget.json()["id"]).one()
    assert forget_row.password is None

    # Direct PostgreSQL partial unique index enforcement for two active switch rows
    exp = datetime.now(timezone.utc) + timedelta(minutes=10)
    db_session.add(
        DeviceWifiCommand(
            device_id="ESP32_WIFI_EDGE",
            action="switch",
            ssid="Net1",
            password="password123",
            status="pending",
            expires_at=exp,
        )
    )
    db_session.commit()

    db_session.add(
        DeviceWifiCommand(
            device_id="ESP32_WIFI_EDGE",
            action="switch",
            ssid="Net2",
            password="password456",
            status="in_progress",
            expires_at=exp,
        )
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # ACK enforces X-Device-Key when enabled and returns 404 for unknown command_id
    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)
    assert client.post(f"{cmd_url}/999999/ack", json={"success": True}).status_code == 401
    assert (
        client.post(f"{cmd_url}/999999/ack", json={"success": True}, headers={"X-Device-Key": "wrong"}).status_code
        == 403
    )
    assert (
        client.post(f"{cmd_url}/999999/ack", json={"success": True}, headers={"X-Device-Key": api_key}).status_code
        == 404
    )


def test_unauthenticated_heartbeat_cannot_claim_or_leak_pending_wifi_command(
    client, db_session, wifi_owner, monkeypatch
):
    from app.modules.farms.models import DeviceWifiCommand

    owner, _ = wifi_owner
    dev = _register_device(db_session, owner, device_id="ESP32_WIFI_HB_AUTH", issue_api_key=True)
    api_key = dev["plain_api_key"]
    secret_pw = "HeartbeatSecret99"

    r_cmd = client.post(
        "/api/v1/farms/devices/ESP32_WIFI_HB_AUTH/wifi/commands",
        json={"action": "switch", "ssid": "SecureFarm", "password": secret_pw},
    )
    assert r_cmd.status_code == 201
    cmd_id = r_cmd.json()["id"]

    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)
    hb_url = "/api/v1/farms/devices/ESP32_WIFI_HB_AUTH/control?heartbeat=true"

    r_401 = client.get(hb_url)
    assert r_401.status_code == 401
    assert secret_pw not in r_401.text

    r_403 = client.get(hb_url, headers={"X-Device-Key": "wrong_key"})
    assert r_403.status_code == 403
    assert secret_pw not in r_403.text

    # Command must remain unclaimed ("pending")
    db_session.expire_all()
    row = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd_id).one()
    assert row.status == "pending"

    # Valid X-Device-Key claims it and transitions to in_progress
    r_ok = client.get(hb_url, headers={"X-Device-Key": api_key})
    assert r_ok.status_code == 200
    assert r_ok.json()["pending_wifi_command"]["id"] == cmd_id
    assert r_ok.json()["pending_wifi_command"]["password"] == secret_pw

    db_session.expire_all()
    row_after = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd_id).one()
    assert row_after.status == "in_progress"


def test_ack_is_idempotent_on_terminal_and_expired_commands(client, db_session):
    from app.modules.farms.models import DeviceWifiCommand

    device_id = "ESP32_WIFI_IDEMP"
    cmd_url = f"/api/v1/farms/devices/{device_id}/wifi/commands"

    # 1. Double-ACK idempotency: second ACK with conflicting payload preserves original terminal state
    r1 = client.post(cmd_url, json={"action": "switch", "ssid": "StableNet", "password": "password123"})
    assert r1.status_code == 201
    cmd1_id = r1.json()["id"]

    ack1 = client.post(f"{cmd_url}/{cmd1_id}/ack", json={"success": True})
    assert ack1.status_code == 200
    first_acked_at = ack1.json()["acked_at"]
    assert ack1.json()["status"] == "succeeded"
    assert ack1.json()["error_code"] is None

    ack2 = client.post(
        f"{cmd_url}/{cmd1_id}/ack",
        json={"success": False, "error_code": "auth_fail", "error_message": "Late duplicate"},
    )
    assert ack2.status_code == 200
    assert ack2.json()["status"] == "succeeded"
    assert ack2.json()["error_code"] is None
    assert ack2.json()["error_message"] is None
    assert ack2.json()["acked_at"] == first_acked_at

    db_session.expire_all()
    row1 = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd1_id).one()
    assert row1.status == "succeeded"
    assert row1.error_code is None
    assert row1.password is None

    # 2. Late ACK on an already-expired command keeps status="expired" and password=None
    r2 = client.post(cmd_url, json={"action": "switch", "ssid": "ExpiredNet", "password": "password456"})
    assert r2.status_code == 201
    cmd2_id = r2.json()["id"]

    row2 = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd2_id).one()
    row2.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db_session.commit()

    late_ack = client.post(f"{cmd_url}/{cmd2_id}/ack", json={"success": True})
    assert late_ack.status_code == 200
    assert late_ack.json()["status"] == "expired"
    assert late_ack.json()["error_code"] == "timeout"
    assert late_ack.json()["acked_at"] is None

    db_session.expire_all()
    row2_after = db_session.query(DeviceWifiCommand).filter(DeviceWifiCommand.id == cmd2_id).one()
    assert row2_after.status == "expired"
    assert row2_after.password is None


