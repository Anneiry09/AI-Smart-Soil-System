import csv
import io
from datetime import datetime, timedelta, timezone

from openpyxl import load_workbook
import pytest

from app.core import security
from app.core.config import settings
from app.modules.auth.models import User
from app.modules.farms.models import Device, DeviceWifiCommand, Farm, Zone
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.session_models import MeasurementSession

EXPECTED_HARDWARE_CONTROL_KEYS = {
    "device_id",
    "is_measuring",
    "mode",
    "target_sample_count",
    "sample_interval_ms",
    "poll_interval_ms",
    "control_epoch",
    "pending_wifi_command",
}


def _register_user(
    client,
    email: str,
    password: str = "NongTrai2026!",
    full_name: str = "Nông Dân Test",
) -> dict:
    resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": email,
            "password": password,
            "full_name": full_name,
        },
    )
    assert resp.status_code == 201, resp.text
    otp_code = client.captured_otps[-1]["code"]
    verify_resp = client.post(
        "/api/v1/auth/verify-otp",
        json={"identifier": email.strip().lower(), "code": otp_code, "channel": "email"},
    )
    assert verify_resp.status_code == 200, verify_resp.text
    return verify_resp.json()


def _promote_to_admin(client, db_session, email: str, password: str = "NongTrai2026!") -> dict:
    user_row = db_session.query(User).filter(User.email == email.lower()).first()
    assert user_row is not None
    user_row.role = "ADMIN"
    db_session.commit()
    resp = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()


def _auth_headers(access_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {access_token}"}


def _seed_device(
    db_session,
    device_id: str = "ESP32_SOIL_01",
    claim_code: str = "NT-8492K7",
    is_active: bool = True,
    owner_user_id: int | None = None,
    last_seen_at: datetime | None = None,
) -> Device:
    device = Device(
        device_id=device_id,
        name=f"Node {device_id}",
        claim_code=claim_code,
        is_active=is_active,
        owner_user_id=owner_user_id,
        is_measuring=False,
        control_epoch=1,
        last_seen_at=last_seen_at,
        calibration_config={},
    )
    db_session.add(device)
    db_session.commit()
    db_session.refresh(device)
    return device


def _raw_sample_payload(
    device_id: str = "ESP32_SOIL_01",
    moisture: float = 54.0,
    temperature: float = 27.5,
    ec: float = 620.0,
    ph: float = 6.5,
    control_epoch: int = 1,
    sample_seq: int = 1,
) -> dict:
    return {
        "device_id": device_id,
        "moisture": moisture,
        "temperature": temperature,
        "ec": ec,
        "ph": ph,
        "nitrogen": 115.0,
        "phosphorus": 42.0,
        "potassium": 155.0,
        "control_epoch": control_epoch,
        "sample_seq": sample_seq,
        "age_ms": 100,
    }


def _parse_csv_rows(content: str) -> list[list[str]]:
    reader = csv.reader(io.StringIO(content))
    return [row for row in reader if row]


def _parse_xlsx_sheet_rows(raw_bytes: bytes, sheet_name: str) -> list[tuple]:
    wb = load_workbook(io.BytesIO(raw_bytes), read_only=True)
    try:
        ws = wb[sheet_name]
        return list(ws.iter_rows(values_only=True))
    finally:
        wb.close()


class TestLegacyAdminKeyRemovalAndUnauthenticatedGate:
    def test_legacy_admin_api_key_auth_is_completely_removed(self):
        assert not hasattr(settings, "ADMIN_API_KEY")
        assert not hasattr(security, "verify_admin_api_key")
        assert not hasattr(security, "require_admin_auth")

    def test_removed_device_provisioning_and_calibration_endpoints_not_on_farms_router(self, client):
        user = _register_user(client, email="check_removed@example.com")
        headers = _auth_headers(user["access_token"])

        r_reg = client.post(
            "/api/v1/farms/devices",
            json={"device_id": "ESP32_NEW", "name": "New"},
            headers=headers,
        )
        assert r_reg.status_code in (404, 405)

        r_cal = client.patch(
            "/api/v1/farms/devices/ESP32_SOIL_01/calibration",
            json={"ph_offset": 0.1},
            headers=headers,
        )
        assert r_cal.status_code in (404, 405)

    def test_all_domain_read_and_write_endpoints_reject_unauthenticated_requests_with_401(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")

        # Public health checks remain 200
        assert client.get("/health").status_code == 200
        assert client.get("/api/v1/soil-ai/health").status_code == 200

        protected_endpoints = [
            ("GET", "/api/v1/farms/", None),
            ("POST", "/api/v1/farms/", {"name": "Vườn Không Token"}),
            ("GET", "/api/v1/farms/zones", None),
            ("GET", "/api/v1/farms/1/zones", None),
            ("POST", "/api/v1/farms/1/zones", {"name": "Lô 1"}),
            ("GET", "/api/v1/farms/devices", None),
            (
                "PATCH",
                "/api/v1/farms/devices/ESP32_SOIL_01/location",
                {"deployment_mode": "PORTABLE"},
            ),
            ("POST", "/api/v1/farms/zones/1/boundary/rebuild", {"mode": "convex_hull"}),
            (
                "PUT",
                "/api/v1/farms/zones/1/boundary",
                {
                    "coordinates": [
                        [106.6900, 10.7700],
                        [106.6910, 10.7700],
                        [106.6905, 10.7710],
                    ]
                },
            ),
            ("PATCH", "/api/v1/farms/zones/1/boundary/lock", {"boundary_locked": True}),
            ("GET", "/api/v1/farms/zones/1/map-summary", None),
            ("GET", "/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false", None),
            (
                "POST",
                "/api/v1/farms/devices/ESP32_SOIL_01/control",
                {"action": "start_batch", "target_sample_count": 10},
            ),
            ("GET", "/api/v1/farms/devices/ESP32_SOIL_01/wifi", None),
            (
                "POST",
                "/api/v1/farms/devices/ESP32_SOIL_01/wifi/commands",
                {"action": "add", "ssid": "TestWiFi", "password": "Password123"},
            ),
            ("GET", "/api/v1/telemetry/unpinned-medians", None),
            (
                "POST",
                "/api/v1/telemetry/pin-point",
                {"device_id": "ESP32_SOIL_01", "latitude": 10.77, "longitude": 106.69},
            ),
            ("GET", "/api/v1/telemetry/latest", None),
            ("GET", "/api/v1/telemetry/history", None),
            ("GET", "/api/v1/telemetry/raw/history", None),
            ("GET", "/api/v1/telemetry/export-csv", None),
            ("GET", "/api/v1/telemetry/export-xlsx", None),
            ("GET", "/api/v1/telemetry/raw/export-csv", None),
            ("GET", "/api/v1/telemetry/raw/export-xlsx", None),
            ("DELETE", "/api/v1/telemetry/raw/1", None),
            ("DELETE", "/api/v1/telemetry/raw", None),
            ("GET", "/api/v1/batches", None),
            ("GET", "/api/v1/batches/unlocated", None),
            (
                "PUT",
                "/api/v1/batches/ESP32_SOIL_01/1/location-draft",
                {
                    "lat": 10.77,
                    "lon": 106.69,
                    "accuracy_m": 5.0,
                    "coord_source": "gps_filtered",
                },
            ),
            (
                "PATCH",
                "/api/v1/batches/1/location",
                {
                    "location_status": "CONFIRMED",
                    "lat": 10.77,
                    "lon": 106.69,
                    "accuracy_m": 5.0,
                    "coord_source": "gps_filtered",
                },
            ),
            (
                "POST",
                "/api/v1/sessions/start",
                {"device_id": "ESP32_SOIL_01", "session_name": "Test"},
            ),
            ("POST", "/api/v1/sessions/1/stop", None),
            ("GET", "/api/v1/sessions/", None),
            (
                "POST",
                "/api/v1/map/checkin",
                {"device_id": "ESP32_SOIL_01", "latitude": 10.77, "longitude": 106.69},
            ),
            ("DELETE", "/api/v1/map/checkin/ESP32_SOIL_01", None),
            ("DELETE", "/api/v1/map/points/1", None),
            ("DELETE", "/api/v1/map/points", None),
            ("GET", "/api/v1/map/geojson", None),
            ("GET", "/api/v1/map/survey-area", None),
            (
                "POST",
                "/api/v1/recommendations/care-actions",
                {"zone_id": 1, "action_type": "watering", "dosage_note": "10L"},
            ),
            ("GET", "/api/v1/recommendations/care-actions/1", None),
            ("GET", "/api/v1/recommendations/ESP32_SOIL_01/history", None),
            ("GET", "/api/v1/recommendations/ESP32_SOIL_01", None),
            (
                "POST",
                "/api/v1/soil-ai/evaluate",
                {
                    "moisture": 48.0,
                    "temperature": 27.0,
                    "ec": 600.0,
                    "ph": 6.5,
                    "nitrogen": 80.0,
                    "phosphorus": 35.0,
                    "potassium": 120.0,
                },
            ),
        ]

        for method, url, payload in protected_endpoints:
            resp = client.request(method, url, json=payload)
            assert resp.status_code == 401, f"Expected 401 for {method} {url}, got {resp.status_code}: {resp.text}"


class TestHardwareMinimalControlPayloadAndUiControlSplit:
    def test_heartbeat_true_returns_strict_minimal_hardware_payload_without_leaking_user_context(
        self, client, db_session
    ):
        now = datetime.now(timezone.utc)
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="hw_min_a@example.com")
        user_b = _register_user(client, email="hw_min_b@example.com")
        admin_reg = _register_user(client, email="hw_min_admin@example.com")
        admin_auth = _promote_to_admin(client, db_session, "hw_min_admin@example.com")

        # 1. Unclaimed device heartbeat=true -> strict 8 keys
        hb_unclaimed = client.get("/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=true")
        assert hb_unclaimed.status_code == 200, hb_unclaimed.text
        assert set(hb_unclaimed.json().keys()) == EXPECTED_HARDWARE_CONTROL_KEYS
        assert hb_unclaimed.json()["is_measuring"] is False
        assert hb_unclaimed.json()["mode"] == "OFF"

        # 2. User A claims device, creates farm/zone, starts batch with GPS & Wi-Fi command
        headers_a = _auth_headers(user_a["access_token"])
        headers_b = _auth_headers(user_b["access_token"])
        headers_admin = _auth_headers(admin_auth["access_token"])

        assert (
            client.post(
                "/api/v1/devices/claim",
                json={"claim_code": "NT-8492K7"},
                headers=headers_a,
            ).status_code
            == 200
        )
        farm_r = client.post(
            "/api/v1/farms/",
            json={"name": "Vườn Bí Mật Của A", "latitude": 10.7769, "longitude": 106.7009},
            headers=headers_a,
        )
        assert farm_r.status_code == 201
        zone_r = client.post(
            f"/api/v1/farms/{farm_r.json()['id']}/zones",
            json={"name": "Lô Riêng Tư A1"},
            headers=headers_a,
        )
        assert zone_r.status_code == 201

        start_r = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_r.json()["id"],
                "environment_label": "Góc bí mật nhà A",
                "latitude": 10.7769,
                "longitude": 106.7009,
                "location_accuracy_m": 4.5,
                "location_source": "mobile_gps",
            },
            headers=headers_a,
        )
        assert start_r.status_code == 200

        wifi_r = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/wifi/commands",
            json={"action": "add", "ssid": "VuonA_WiFi", "password": "WifiPasswordA123"},
            headers=headers_a,
        )
        assert wifi_r.status_code == 201

        # 3. ESP32 polls heartbeat=true -> strict 8 keys ONLY, zero user metadata leaked
        hb_claimed = client.get("/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=true")
        assert hb_claimed.status_code == 200, hb_claimed.text
        hb_body = hb_claimed.json()
        assert set(hb_body.keys()) == EXPECTED_HARDWARE_CONTROL_KEYS
        for forbidden in (
            "zone_id",
            "current_location",
            "current_environment_type",
            "current_environment_label",
            "is_field_soil",
            "active_batch_id",
            "last_seen_at",
            "is_online",
            "collected_in_batch",
            "batch_size",
        ):
            assert forbidden not in hb_body
        assert hb_body["is_measuring"] is True
        assert hb_body["mode"] == "SINGLE_BATCH"
        assert hb_body["target_sample_count"] == 10
        assert hb_body["pending_wifi_command"]["ssid"] == "VuonA_WiFi"
        assert hb_body["pending_wifi_command"]["password"] == "WifiPasswordA123"

        # 4. Web/App polls heartbeat=false:
        # - Unknown device -> 404
        assert (
            client.get(
                "/api/v1/farms/devices/ESP32_NONEXISTENT/control?heartbeat=false",
                headers=headers_a,
            ).status_code
            == 404
        )
        # - Non-owner User B -> 403
        assert (
            client.get(
                "/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false",
                headers=headers_b,
            ).status_code
            == 403
        )
        # - Owner User A -> 200 full DeviceControlState, pending_wifi_command is None
        ui_a = client.get(
            "/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false",
            headers=headers_a,
        )
        assert ui_a.status_code == 200
        ui_body = ui_a.json()
        assert ui_body["is_online"] is True
        assert ui_body["active_batch_id"] is not None
        assert ui_body["pending_wifi_command"] is None
        assert ui_body["is_field_soil"] is True

        # - ADMIN can also inspect heartbeat=false -> 200
        ui_admin = client.get(
            "/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false",
            headers=headers_admin,
        )
        assert ui_admin.status_code == 200
        assert ui_admin.json()["pending_wifi_command"] is None

        # - Inactive user calling heartbeat=false -> 403
        user_a_row = db_session.query(User).filter(User.id == user_a["user"]["id"]).first()
        user_a_row.is_active = False
        db_session.commit()
        assert (
            client.get(
                "/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false",
                headers=headers_a,
            ).status_code
            == 403
        )


class TestFullDeviceLendingLifecycleAndIdorIsolation:
    def test_lending_lifecycle_user_a_unbind_to_user_b_preserves_a_history_and_isolates_b(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        _seed_device(db_session, device_id="ESP32_OTHER_99", claim_code="NT-9999K9")

        user_a = _register_user(client, email="lender_a@example.com", full_name="Chủ Cũ A")
        user_b = _register_user(client, email="borrower_b@example.com", full_name="Người Mượn B")
        headers_a = _auth_headers(user_a["access_token"])
        headers_b = _auth_headers(user_b["access_token"])

        # Step 1: User A creates Farm A + Zone A and claims ESP32_SOIL_01
        farm_a = client.post(
            "/api/v1/farms/",
            json={
                "name": "Vườn Sầu Riêng A",
                "location": "Tiền Giang",
                "latitude": 10.3600,
                "longitude": 106.3600,
                "area_ha": 1.2,
            },
            headers=headers_a,
        ).json()
        zone_a = client.post(
            f"/api/v1/farms/{farm_a['id']}/zones",
            json={"name": "Lô Gốc A1", "crop_type": "Sầu riêng", "soil_type": "Phù sa"},
            headers=headers_a,
        ).json()

        assert (
            client.post(
                "/api/v1/devices/claim",
                json={"claim_code": "NT-8492K7"},
                headers=headers_a,
            ).status_code
            == 200
        )

        # GET /farms/devices returns ONLY User A's claimed device and hides sensitive fields
        devs_a = client.get("/api/v1/farms/devices", headers=headers_a)
        assert devs_a.status_code == 200
        assert [d["device_id"] for d in devs_a.json()] == ["ESP32_SOIL_01"]
        for sensitive in ("plain_api_key", "api_key_hash", "claim_code"):
            assert sensitive not in devs_a.json()[0]

        # Step 2: User A runs a 10-sample batch, confirms GPS location, and gets AI evaluation
        ctrl_a = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_a["id"],
                "client_has_gps": True,
            },
            headers=headers_a,
        )
        assert ctrl_a.status_code == 200
        epoch_a = ctrl_a.json()["control_epoch"]
        batch_a_id = ctrl_a.json()["active_batch_id"]
        assert batch_a_id is not None

        draft_r = client.put(
            f"/api/v1/batches/ESP32_SOIL_01/{epoch_a}/location-draft",
            json={
                "lat": 10.3605,
                "lon": 106.3605,
                "accuracy_m": 5.2,
                "coord_source": "gps_filtered",
                "zone_id": zone_a["id"],
            },
            headers=headers_a,
        )
        assert draft_r.status_code == 200

        median_a_id = None
        first_raw_a_id = None
        for seq in range(1, 11):
            raw_r = client.post(
                "/api/v1/telemetry/raw",
                json=_raw_sample_payload(
                    "ESP32_SOIL_01",
                    moisture=58.0,
                    ph=6.6,
                    control_epoch=epoch_a,
                    sample_seq=seq,
                ),
            )
            assert raw_r.status_code == 201, raw_r.text
            if seq == 1:
                first_raw_a_id = raw_r.json()["raw_record_id"]
            if seq == 10:
                median_a_id = raw_r.json()["median_record_id"]
        assert first_raw_a_id is not None and median_a_id is not None

        confirm_r = client.patch(
            f"/api/v1/batches/{batch_a_id}/location",
            json={
                "location_status": "CONFIRMED",
                "lat": 10.3605,
                "lon": 106.3605,
                "accuracy_m": 5.2,
                "coord_source": "gps_filtered",
                "zone_id": zone_a["id"],
                "point_label": "Góc Đông Bắc A",
            },
            headers=headers_a,
        )
        assert confirm_r.status_code == 200

        # Step 3: User A unbinds -> User B claims ESP32_SOIL_01
        assert (
            client.post("/api/v1/devices/ESP32_SOIL_01/unbind", headers=headers_a).status_code
            == 200
        )
        assert (
            client.post(
                "/api/v1/devices/claim",
                json={"claim_code": "NT-8492K7"},
                headers=headers_b,
            ).status_code
            == 200
        )

        # Step 4: Verify User A retains 100% historical read/export access
        assert len(client.get("/api/v1/farms/", headers=headers_a).json()) == 1
        assert len(client.get("/api/v1/farms/zones", headers=headers_a).json()) == 1
        assert len(client.get(f"/api/v1/farms/{farm_a['id']}/zones", headers=headers_a).json()) == 1
        assert client.get("/api/v1/farms/devices", headers=headers_a).json() == []

        map_sum_a = client.get(
            f"/api/v1/farms/zones/{zone_a['id']}/map-summary", headers=headers_a
        )
        assert map_sum_a.status_code == 200
        assert map_sum_a.json()["point_count"] == 1
        assert map_sum_a.json()["points"][0]["id"] == median_a_id
        assert map_sum_a.json()["points"][0]["ai_evaluation"] is not None

        survey_a = client.get("/api/v1/map/survey-area", headers=headers_a)
        assert survey_a.status_code == 200
        assert survey_a.json()["sample_count"] == 1

        geojson_a = client.get("/api/v1/map/geojson", headers=headers_a)
        assert geojson_a.status_code == 200
        assert geojson_a.json()["point_count"] == 1

        latest_a = client.get("/api/v1/telemetry/latest", headers=headers_a)
        assert latest_a.status_code == 200
        assert latest_a.json()["id"] == median_a_id

        hist_a = client.get("/api/v1/telemetry/history", headers=headers_a)
        assert hist_a.status_code == 200
        assert [r["id"] for r in hist_a.json()] == [median_a_id]

        raw_hist_a = client.get("/api/v1/telemetry/raw/history", headers=headers_a)
        assert raw_hist_a.status_code == 200
        assert len(raw_hist_a.json()) == 10

        rec_a = client.get("/api/v1/recommendations/ESP32_SOIL_01", headers=headers_a)
        assert rec_a.status_code == 200
        rec_a_body = rec_a.json()
        assert rec_a_body["evaluation_id"] is not None
        # Since User A unbound the device (now owned by B), A MUST see is_online=False, OFFLINE
        assert rec_a_body["is_online"] is False
        assert rec_a_body["device_status"] == "OFFLINE"

        rec_hist_a = client.get(
            "/api/v1/recommendations/ESP32_SOIL_01/history", headers=headers_a
        )
        assert rec_hist_a.status_code == 200
        assert len(rec_hist_a.json()) == 1
        eval_a_id = rec_hist_a.json()[0]["id"]

        # Exports for User A contain A's 1 median row and 10 raw rows
        csv_a = client.get("/api/v1/telemetry/export-csv", headers=headers_a)
        assert csv_a.status_code == 200
        assert len(_parse_csv_rows(csv_a.text)) == 2  # header + 1 median row

        raw_csv_a = client.get("/api/v1/telemetry/raw/export-csv", headers=headers_a)
        assert raw_csv_a.status_code == 200
        assert len(_parse_csv_rows(raw_csv_a.text)) == 11  # header + 10 raw rows

        xlsx_a = client.get("/api/v1/telemetry/export-xlsx", headers=headers_a)
        assert xlsx_a.status_code == 200
        assert len(_parse_xlsx_sheet_rows(xlsx_a.content, "Du_lieu_trung_vi")) == 2
        assert len(_parse_xlsx_sheet_rows(xlsx_a.content, "Du_lieu_tho")) == 11

        # Meanwhile User A is blocked with 403 from live control/location/wifi on ESP32_SOIL_01
        assert (
            client.post(
                "/api/v1/farms/devices/ESP32_SOIL_01/control",
                json={"action": "start_batch", "target_sample_count": 10},
                headers=headers_a,
            ).status_code
            == 403
        )
        assert (
            client.get(
                "/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false",
                headers=headers_a,
            ).status_code
            == 403
        )
        assert (
            client.patch(
                "/api/v1/farms/devices/ESP32_SOIL_01/location",
                json={"deployment_mode": "PORTABLE"},
                headers=headers_a,
            ).status_code
            == 403
        )
        assert (
            client.get("/api/v1/farms/devices/ESP32_SOIL_01/wifi", headers=headers_a).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/farms/devices/ESP32_SOIL_01/wifi/commands",
                json={"action": "add", "ssid": "AttemptA", "password": "Password123"},
                headers=headers_a,
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/map/checkin",
                json={"device_id": "ESP32_SOIL_01", "latitude": 10.36, "longitude": 106.36},
                headers=headers_a,
            ).status_code
            == 403
        )
        assert (
            client.delete("/api/v1/map/checkin/ESP32_SOIL_01", headers=headers_a).status_code
            == 403
        )

        # Step 5: Verify User B sees a 100% clean slate (zero leak from User A)
        assert client.get("/api/v1/farms/", headers=headers_b).json() == []
        assert client.get("/api/v1/farms/zones", headers=headers_b).json() == []
        assert [d["device_id"] for d in client.get("/api/v1/farms/devices", headers=headers_b).json()] == [
            "ESP32_SOIL_01"
        ]
        assert client.get("/api/v1/map/survey-area", headers=headers_b).json()["sample_count"] == 0
        assert client.get("/api/v1/map/geojson", headers=headers_b).json()["point_count"] == 0
        assert client.get("/api/v1/telemetry/latest", headers=headers_b).json()["status"] == "NO_DATA"
        assert client.get("/api/v1/telemetry/history", headers=headers_b).json() == []
        assert client.get("/api/v1/telemetry/raw/history", headers=headers_b).json() == []
        assert client.get("/api/v1/telemetry/unpinned-medians", headers=headers_b).json() == []
        assert client.get("/api/v1/batches", headers=headers_b).json() == []
        assert client.get("/api/v1/batches/unlocated", headers=headers_b).json() == []
        assert (
            client.get("/api/v1/recommendations/ESP32_SOIL_01", headers=headers_b).json()["status"]
            == "NO_DATA"
        )
        assert (
            client.get("/api/v1/recommendations/ESP32_SOIL_01/history", headers=headers_b).json()
            == []
        )
        assert len(_parse_csv_rows(client.get("/api/v1/telemetry/export-csv", headers=headers_b).text)) == 1
        assert (
            len(_parse_csv_rows(client.get("/api/v1/telemetry/raw/export-csv", headers=headers_b).text))
            == 1
        )
        xlsx_b = client.get("/api/v1/telemetry/export-xlsx", headers=headers_b)
        assert len(_parse_xlsx_sheet_rows(xlsx_b.content, "Du_lieu_trung_vi")) == 1
        assert len(_parse_xlsx_sheet_rows(xlsx_b.content, "Du_lieu_tho")) == 1

        # Step 6: Comprehensive Cross-Entity IDOR attack by User B guessing User A's entity IDs -> ALL 403
        farm_b = client.post(
            "/api/v1/farms/",
            json={"name": "Vườn Của B"},
            headers=headers_b,
        ).json()
        zone_b = client.post(
            f"/api/v1/farms/{farm_b['id']}/zones",
            json={"name": "Lô Của B"},
            headers=headers_b,
        ).json()

        idor_attempts = [
            ("GET", f"/api/v1/farms/{farm_a['id']}/zones", None),
            ("POST", f"/api/v1/farms/{farm_a['id']}/zones", {"name": "Lô Xâm Nhập"}),
            ("GET", f"/api/v1/farms/zones/{zone_a['id']}/map-summary", None),
            (
                "PUT",
                f"/api/v1/farms/zones/{zone_a['id']}/boundary",
                {
                    "coordinates": [
                        [106.3600, 10.3600],
                        [106.3610, 10.3600],
                        [106.3605, 10.3610],
                    ]
                },
            ),
            (
                "PATCH",
                f"/api/v1/farms/zones/{zone_a['id']}/boundary/lock",
                {"boundary_locked": True},
            ),
            (
                "POST",
                f"/api/v1/farms/zones/{zone_a['id']}/boundary/rebuild",
                {"mode": "convex_hull"},
            ),
            ("GET", f"/api/v1/map/survey-area?zone_id={zone_a['id']}", None),
            (
                "POST",
                "/api/v1/farms/devices/ESP32_SOIL_01/control",
                {"action": "start_batch", "zone_id": zone_a["id"]},
            ),
            (
                "PATCH",
                "/api/v1/farms/devices/ESP32_SOIL_01/location",
                {"deployment_mode": "PORTABLE", "zone_id": zone_a["id"]},
            ),
            (
                "POST",
                "/api/v1/map/checkin",
                {
                    "device_id": "ESP32_SOIL_01",
                    "latitude": 10.36,
                    "longitude": 106.36,
                    "zone_id": zone_a["id"],
                },
            ),
            (
                "PATCH",
                f"/api/v1/batches/{batch_a_id}/location",
                {
                    "location_status": "CONFIRMED",
                    "lat": 10.50,
                    "lon": 106.50,
                    "accuracy_m": 4.0,
                    "coord_source": "gps_filtered",
                },
            ),
            (
                "POST",
                "/api/v1/telemetry/pin-point",
                {
                    "device_id": "ESP32_SOIL_01",
                    "telemetry_record_id": median_a_id,
                    "latitude": 10.50,
                    "longitude": 106.50,
                },
            ),
            (
                "POST",
                "/api/v1/telemetry/pin-point",
                {
                    "device_id": "ESP32_SOIL_01",
                    "zone_id": zone_a["id"],
                    "latitude": 10.50,
                    "longitude": 106.50,
                },
            ),
            ("DELETE", f"/api/v1/telemetry/raw/{first_raw_a_id}", None),
            ("DELETE", f"/api/v1/map/points/{median_a_id}", None),
            (
                "POST",
                "/api/v1/recommendations/care-actions",
                {
                    "zone_id": zone_a["id"],
                    "action_type": "lime",
                    "dosage_note": "Bón vôi trái phép",
                },
            ),
            (
                "POST",
                "/api/v1/recommendations/care-actions",
                {
                    "zone_id": zone_b["id"],
                    "evaluation_id": eval_a_id,
                    "action_type": "lime",
                    "dosage_note": "Gắn evaluation_id của A",
                },
            ),
            ("GET", f"/api/v1/recommendations/care-actions/{zone_a['id']}", None),
        ]

        for method, url, payload in idor_attempts:
            resp = client.request(method, url, json=payload, headers=headers_b)
            assert (
                resp.status_code == 403
            ), f"IDOR check failed on {method} {url}: expected 403, got {resp.status_code} ({resp.text})"

        # Also start a batch for B and check location-draft / patch with A's zone_id -> 403
        ctrl_b = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={"action": "start_batch", "target_sample_count": 10, "zone_id": zone_b["id"]},
            headers=headers_b,
        )
        assert ctrl_b.status_code == 200
        epoch_b = ctrl_b.json()["control_epoch"]
        batch_b_id = ctrl_b.json()["active_batch_id"]

        assert (
            client.put(
                f"/api/v1/batches/ESP32_SOIL_01/{epoch_b}/location-draft",
                json={
                    "lat": 10.50,
                    "lon": 106.50,
                    "accuracy_m": 4.0,
                    "coord_source": "gps_filtered",
                    "zone_id": zone_a["id"],
                },
                headers=headers_b,
            ).status_code
            == 403
        )
        assert (
            client.patch(
                f"/api/v1/batches/{batch_b_id}/location",
                json={
                    "location_status": "CONFIRMED",
                    "lat": 10.50,
                    "lon": 106.50,
                    "accuracy_m": 4.0,
                    "coord_source": "gps_filtered",
                    "zone_id": zone_a["id"],
                },
                headers=headers_b,
            ).status_code
            == 403
        )

        # Step 7: Bulk DELETE by User B must leave User A's raw & map records 100% untouched!
        del_raw_b = client.delete("/api/v1/telemetry/raw?scope=all", headers=headers_b)
        assert del_raw_b.status_code == 200
        assert del_raw_b.json()["deleted_count"] == 0

        del_pts_b = client.delete("/api/v1/map/points", headers=headers_b)
        assert del_pts_b.status_code == 200
        assert del_pts_b.json()["cleared_count"] == 0

        db_session.expire_all()
        assert (
            db_session.query(RawTelemetryRecord)
            .filter(RawTelemetryRecord.owner_user_id == user_a["user"]["id"])
            .count()
            == 10
        )
        rec_a_db = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == median_a_id).first()
        assert rec_a_db is not None
        assert rec_a_db.latitude == pytest.approx(10.3605)
        assert rec_a_db.is_pinned_point is True


class TestFarmerFieldSoilEnforcementAndAdminSessions:
    def test_user_is_forced_to_field_soil_and_non_field_records_are_hidden_from_user_views(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        user_a = _register_user(client, email="farmer_field@example.com")
        uid_a = user_a["user"]["id"]
        headers_a = _auth_headers(user_a["access_token"])

        assert (
            client.post(
                "/api/v1/devices/claim",
                json={"claim_code": "NT-8492K7"},
                headers=headers_a,
            ).status_code
            == 200
        )

        farm_a = client.post(
            "/api/v1/farms/",
            json={"name": "Vườn Thực Địa A"},
            headers=headers_a,
        ).json()
        zone_a = client.post(
            f"/api/v1/farms/{farm_a['id']}/zones",
            json={"name": "Lô Thực Địa 1"},
            headers=headers_a,
        ).json()

        # 1. USER attempting POST /control with is_field_soil=False & environment_type="tap_water"
        # is strictly forced to is_field_soil=True, current_environment_type="field_production"
        ctrl_r = client.post(
            "/api/v1/farms/devices/ESP32_SOIL_01/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "is_field_soil": False,
                "environment_type": "tap_water",
            },
            headers=headers_a,
        )
        assert ctrl_r.status_code == 200
        assert ctrl_r.json()["is_field_soil"] is True
        assert ctrl_r.json()["current_environment_type"] == "field_production"

        # 2. USER attempting to pass session_id in POST /control -> 403
        dummy_sess = MeasurementSession(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            session_name="Legacy Session",
            environment_type="tap_water",
            is_field_soil=False,
            is_active=False,
        )
        db_session.add(dummy_sess)
        db_session.commit()
        assert (
            client.post(
                "/api/v1/farms/devices/ESP32_SOIL_01/control",
                json={"action": "start_batch", "session_id": dummy_sess.id},
                headers=headers_a,
            ).status_code
            == 403
        )

        # 3. Seed a non-field (is_field_soil=False) median, raw, and batch row under uid_a in DB
        now = datetime.now(timezone.utc)
        non_field_rec = TelemetryRecord(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            zone_id=zone_a["id"],
            moisture=99.0,
            temperature=25.0,
            ec=120.0,
            ph=7.0,
            nitrogen=10.0,
            phosphorus=5.0,
            potassium=15.0,
            data_quality="VALID",
            is_field_soil=False,
            latitude=10.7701,
            longitude=106.6901,
            gps_accuracy_m=3.0,
            location_accuracy_m=3.0,
            is_pinned_point=True,
            location_source="gps_filtered",
            located_at=now,
            environment_label="Nước máy thử nghiệm",
        )
        unpinned_non_field = TelemetryRecord(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            zone_id=zone_a["id"],
            moisture=95.0,
            temperature=25.0,
            ec=110.0,
            ph=7.0,
            data_quality="VALID",
            is_field_soil=False,
            is_pinned_point=False,
        )
        db_session.add_all([non_field_rec, unpinned_non_field])
        db_session.flush()

        non_field_batch = SoilBatch(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            control_epoch=99,
            batch_seq=0,
            mode="SINGLE_BATCH",
            zone_id=zone_a["id"],
            telemetry_record_id=non_field_rec.id,
            sample_status="READY",
            location_status="CONFIRMED",
            lat=10.7701,
            lon=106.6901,
            accuracy_m=3.0,
            coord_source="gps_filtered",
        )
        non_field_unloc_batch = SoilBatch(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            control_epoch=100,
            batch_seq=0,
            mode="SINGLE_BATCH",
            zone_id=zone_a["id"],
            telemetry_record_id=unpinned_non_field.id,
            sample_status="READY",
            location_status="UNLOCATED",
        )
        non_field_raw = RawTelemetryRecord(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            control_epoch=99,
            batch_seq=0,
            moisture=99.0,
            temperature=25.0,
            ec=120.0,
            ph=7.0,
            data_quality="VALID",
            is_field_soil=False,
        )
        db_session.add_all([non_field_batch, non_field_unloc_batch, non_field_raw])
        db_session.commit()

        # Verify ALL USER endpoints completely exclude is_field_soil=False rows
        assert client.get("/api/v1/telemetry/latest", headers=headers_a).json()["status"] == "NO_DATA"
        assert client.get("/api/v1/telemetry/history", headers=headers_a).json() == []
        assert client.get("/api/v1/telemetry/raw/history", headers=headers_a).json() == []
        assert client.get("/api/v1/telemetry/unpinned-medians", headers=headers_a).json() == []
        assert [b["id"] for b in client.get("/api/v1/batches", headers=headers_a).json() if b["telemetry_record_id"] is not None] == []
        assert client.get("/api/v1/batches/unlocated", headers=headers_a).json() == []
        assert len(_parse_csv_rows(client.get("/api/v1/telemetry/export-csv", headers=headers_a).text)) == 1
        assert (
            len(_parse_csv_rows(client.get("/api/v1/telemetry/raw/export-csv", headers=headers_a).text))
            == 1
        )
        xlsx_res = client.get("/api/v1/telemetry/export-xlsx", headers=headers_a)
        assert len(_parse_xlsx_sheet_rows(xlsx_res.content, "Du_lieu_trung_vi")) == 1
        assert len(_parse_xlsx_sheet_rows(xlsx_res.content, "Du_lieu_tho")) == 1
        raw_xlsx_res = client.get("/api/v1/telemetry/raw/export-xlsx", headers=headers_a)
        assert len(_parse_xlsx_sheet_rows(raw_xlsx_res.content, "Du_lieu_tho")) == 1

        assert (
            client.get(f"/api/v1/farms/zones/{zone_a['id']}/map-summary", headers=headers_a).json()[
                "point_count"
            ]
            == 0
        )
        assert client.get("/api/v1/map/geojson", headers=headers_a).json()["point_count"] == 0
        assert client.get("/api/v1/map/survey-area", headers=headers_a).json()["sample_count"] == 0
        assert (
            client.get("/api/v1/recommendations/ESP32_SOIL_01", headers=headers_a).json()["status"]
            == "NO_DATA"
        )

        # Verify pin-point for USER ignores is_field_soil=False on a valid field median
        field_unpinned = TelemetryRecord(
            device_id="ESP32_SOIL_01",
            owner_user_id=uid_a,
            zone_id=zone_a["id"],
            moisture=48.0,
            temperature=27.0,
            ec=520.0,
            ph=6.4,
            data_quality="VALID",
            is_field_soil=True,
            is_pinned_point=False,
        )
        db_session.add(field_unpinned)
        db_session.commit()

        pin_r = client.post(
            "/api/v1/telemetry/pin-point",
            json={
                "device_id": "ESP32_SOIL_01",
                "telemetry_record_id": field_unpinned.id,
                "zone_id": zone_a["id"],
                "latitude": 10.7755,
                "longitude": 106.6955,
                "is_field_soil": False,
            },
            headers=headers_a,
        )
        assert pin_r.status_code == 201
        assert pin_r.json()["is_field_soil"] is True

    def test_sessions_router_is_admin_only_blocks_other_users_device_with_409_and_no_auto_create(
        self, client, db_session
    ):
        _seed_device(db_session, device_id="ESP32_SOIL_01", claim_code="NT-8492K7")
        _seed_device(db_session, device_id="ESP32_FREE_02", claim_code="NT-2222K2")

        user_a = _register_user(client, email="sess_farmer@example.com")
        headers_a = _auth_headers(user_a["access_token"])

        _register_user(client, email="sess_admin@example.com")
        admin_auth = _promote_to_admin(client, db_session, "sess_admin@example.com")
        headers_admin = _auth_headers(admin_auth["access_token"])

        # USER blocked with 403 across all /sessions/* endpoints
        assert (
            client.post(
                "/api/v1/sessions/start",
                json={"device_id": "ESP32_FREE_02", "session_name": "Farmer Try"},
                headers=headers_a,
            ).status_code
            == 403
        )
        assert client.get("/api/v1/sessions/", headers=headers_a).status_code == 403
        assert client.post("/api/v1/sessions/1/stop", headers=headers_a).status_code == 403

        # User A claims ESP32_SOIL_01 -> ADMIN trying to start test session on A's device gets 409!
        assert (
            client.post(
                "/api/v1/devices/claim",
                json={"claim_code": "NT-8492K7"},
                headers=headers_a,
            ).status_code
            == 200
        )
        conflict_sess = client.post(
            "/api/v1/sessions/start",
            json={
                "device_id": "ESP32_SOIL_01",
                "session_name": "Admin Calibration",
                "environment_type": "tap_water",
                "is_field_soil": False,
            },
            headers=headers_admin,
        )
        assert conflict_sess.status_code == 409
        assert (
            conflict_sess.json()["detail"]
            == "Thiết bị đang thuộc quyền sử dụng của người dùng khác. Không thể mở phiên thử nghiệm."
        )

        # ADMIN trying to start session on unregistered device -> 404 (no auto-create!)
        unknown_sess = client.post(
            "/api/v1/sessions/start",
            json={"device_id": "ESP32_UNKNOWN_99", "session_name": "Ghost"},
            headers=headers_admin,
        )
        assert unknown_sess.status_code == 404
        assert (
            db_session.query(Device).filter(Device.device_id == "ESP32_UNKNOWN_99").count() == 0
        )

        # ADMIN starting session on unclaimed ESP32_FREE_02 -> 201 and stamps owner_user_id = admin.id
        ok_sess = client.post(
            "/api/v1/sessions/start",
            json={
                "device_id": "ESP32_FREE_02",
                "session_name": "Phiên Nước Cất Admin",
                "environment_type": "tap_water",
                "is_field_soil": False,
            },
            headers=headers_admin,
        )
        assert ok_sess.status_code == 201, ok_sess.text
        sess_id = ok_sess.json()["id"]

        db_session.expire_all()
        sess_row = db_session.query(MeasurementSession).filter(MeasurementSession.id == sess_id).first()
        assert sess_row is not None
        assert sess_row.owner_user_id == admin_auth["user"]["id"]
        assert sess_row.is_field_soil is False

        list_r = client.get("/api/v1/sessions/", headers=headers_admin)
        assert list_r.status_code == 200
        assert [s["id"] for s in list_r.json()] == [sess_id]

        stop_r = client.post(f"/api/v1/sessions/{sess_id}/stop", headers=headers_admin)
        assert stop_r.status_code == 200
        assert stop_r.json()["is_active"] is False
