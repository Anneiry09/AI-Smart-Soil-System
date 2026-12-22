"""TDD tests cho Task 3: Offline Sync Service & POST /api/v1/telemetry/offline-sync."""

from datetime import datetime, timedelta, timezone
import uuid

import pytest

from app.modules.farms.models import Device, Farm, Zone
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _mock_weather(monkeypatch):
    """Chặn mọi lời gọi mạng Open-Meteo trong toàn bộ suite offline-sync."""
    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 76.0, "rainfall": 0.0, "source": "mock"},
    )


def _make_valid_raw_samples(
    count: int = 10,
    *,
    base_moisture: float = 52.0,
    base_temp: float = 27.0,
    base_ec: float = 750.0,
    base_ph: float = 6.2,
    base_time: datetime | None = None,
) -> list[dict]:
    samples = []
    for i in range(count):
        item = {
            "moisture": round(base_moisture + (i - count // 2) * 0.4, 2),
            "temperature": round(base_temp + (i % 3) * 0.2, 2),
            "ec": round(base_ec + i * 5.0, 2),
            "ph": round(base_ph + (i % 2) * 0.1, 2),
            "nitrogen": 95.0 + i,
            "phosphorus": 38.0 + (i % 3),
            "potassium": 135.0 + i,
        }
        if base_time is not None:
            item["captured_at"] = (base_time + timedelta(seconds=5 * i)).isoformat()
        samples.append(item)
    return samples


def _create_farm_and_zone(db_session, owner_id: int, farm_name: str = "Farm A", zone_name: str = "Zone A") -> tuple[Farm, Zone]:
    farm = Farm(owner_user_id=owner_id, name=farm_name, latitude=10.823, longitude=106.629)
    db_session.add(farm)
    db_session.flush()
    zone = Zone(farm_id=farm.id, name=zone_name, crop_type="Lúa")
    db_session.add(zone)
    db_session.commit()
    db_session.refresh(farm)
    db_session.refresh(zone)
    return farm, zone


def test_offline_sync_happy_path_median_calibration_timestamp_and_survey_area(client, db_session):
    user, headers = create_auth_user(db_session, email="happy-offline@smartsoil.vn", role="USER")
    devices = seed_devices_for_user(db_session, user, "ESP32_OFF_HAPPY")
    dev, _ = devices["ESP32_OFF_HAPPY"]
    dev.calibration_config = {"ph_offset": 0.3, "ph_scale": 1.0, "ec_scale": 1.1, "moisture_offset": 1.5}
    db_session.commit()

    farm, zone = _create_farm_and_zone(db_session, user.id)
    measured_at = (datetime.now(timezone.utc) - timedelta(hours=2)).replace(microsecond=0)
    raw_uuid_upper = str(uuid.uuid4()).upper()
    expected_uuid = raw_uuid_upper.lower()

    payload = {
        "batches": [
            {
                "client_batch_uuid": raw_uuid_upper,
                "device_id": dev.device_id,
                "farm_id": farm.id,
                "zone_id": zone.id,
                "measured_at": measured_at.isoformat(),
                "latitude": 10.823,
                "longitude": 106.629,
                "accuracy_m": 6.5,
                "coord_source": "gps_filtered",
                "point_label": "Góc Đông Bắc",
                "environment_label": "Ruộng thử nghiệm offline",
                "raw_samples": _make_valid_raw_samples(10, base_time=measured_at - timedelta(seconds=45)),
            }
        ]
    }

    res = client.post("/api/v1/telemetry/offline-sync", json=payload, headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 1
    assert body["synced"] == 1
    assert body["duplicates"] == 0
    assert body["rejected"] == 0
    assert body["failed"] == 0
    assert len(body["results"]) == 1

    item_res = body["results"][0]
    assert item_res["client_batch_uuid"] == expected_uuid
    assert item_res["status"] == "SYNCED"
    assert item_res["batch_id"] is not None
    assert item_res["telemetry_record_id"] is not None
    assert item_res["data_quality"] == "VALID"
    assert item_res["location_status"] == "CONFIRMED"

    db_session.expire_all()
    batch = db_session.query(SoilBatch).filter(SoilBatch.id == item_res["batch_id"]).one()
    assert batch.ingestion_source == "OFFLINE_BLE"
    assert batch.sample_status == "READY"
    assert batch.location_status == "CONFIRMED"
    assert batch.control_epoch == 0
    assert batch.batch_seq == 0
    assert batch.client_batch_uuid == expected_uuid
    assert batch.zone_id == zone.id
    assert batch.telemetry_record_id == item_res["telemetry_record_id"]

    rec = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == item_res["telemetry_record_id"]).one()
    assert rec.created_at == measured_at
    assert rec.located_at == measured_at
    assert rec.is_field_soil is True
    assert rec.is_pinned_point is True
    assert rec.sample_count == 10
    assert rec.calibrated_data is not None
    assert rec.calibrated_data["ph"] == round(rec.ph + 0.3, 2)
    assert rec.calibrated_data["moisture"] == round(rec.moisture + 1.5, 2)
    assert rec.calibrated_data["ec"] == round(rec.ec * 1.1, 2)

    raw_rows = (
        db_session.query(RawTelemetryRecord)
        .filter(RawTelemetryRecord.batch_id == batch.id)
        .order_by(RawTelemetryRecord.id.asc())
        .all()
    )
    assert len(raw_rows) == 10
    assert all(r.control_epoch == 0 for r in raw_rows)
    assert all(r.sample_seq is None for r in raw_rows)
    assert all(r.median_record_id == rec.id for r in raw_rows)
    assert rec.raw_start_id == raw_rows[0].id
    assert rec.raw_end_id == raw_rows[-1].id

    # Điểm offline CONFIRMED xuất hiện ngay trên /api/v1/map/survey-area
    survey_res = client.get(f"/api/v1/map/survey-area?zone_id={zone.id}", headers=headers)
    assert survey_res.status_code == 200
    survey_body = survey_res.json()
    assert survey_body["sample_count"] == 1
    assert len(survey_body["points"]) == 1
    assert survey_body["points"][0]["batch_id"] == batch.id
    assert survey_body["points"][0]["telemetry_record_id"] == rec.id

    # BackgroundTask đã tạo đúng 1 bản ghi AIEvaluation
    evals = db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == rec.id).all()
    assert len(evals) == 1
    assert evals[0].created_at == measured_at


def test_offline_sync_idempotent_duplicate_ignored(client, db_session):
    user, headers = create_auth_user(db_session, email="dup-offline@smartsoil.vn", role="USER")
    devices = seed_devices_for_user(db_session, user, "ESP32_OFF_DUP")
    dev, _ = devices["ESP32_OFF_DUP"]

    measured_at = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0)
    batch_uuid = str(uuid.uuid4())
    payload = {
        "batches": [
            {
                "client_batch_uuid": batch_uuid,
                "device_id": dev.device_id,
                "measured_at": measured_at.isoformat(),
                "raw_samples": _make_valid_raw_samples(5),
            }
        ]
    }

    r1 = client.post("/api/v1/telemetry/offline-sync", json=payload, headers=headers)
    assert r1.status_code == 200
    first = r1.json()["results"][0]
    assert first["status"] == "SYNCED"

    # Gửi lại đúng client_batch_uuid (kể cả viết HOA) -> DUPLICATE_IGNORED, 0 dòng mới
    payload["batches"][0]["client_batch_uuid"] = batch_uuid.upper()
    r2 = client.post("/api/v1/telemetry/offline-sync", json=payload, headers=headers)
    assert r2.status_code == 200
    b2 = r2.json()
    assert b2["total"] == 1
    assert b2["synced"] == 0
    assert b2["duplicates"] == 1
    second = b2["results"][0]
    assert second["status"] == "DUPLICATE_IGNORED"
    assert second["batch_id"] == first["batch_id"]
    assert second["telemetry_record_id"] == first["telemetry_record_id"]

    db_session.expire_all()
    assert db_session.query(SoilBatch).filter(SoilBatch.device_id == dev.device_id).count() == 1
    assert db_session.query(TelemetryRecord).filter(TelemetryRecord.device_id == dev.device_id).count() == 1
    assert db_session.query(RawTelemetryRecord).filter(RawTelemetryRecord.device_id == dev.device_id).count() == 5


def test_offline_sync_partial_ownership_rejection_does_not_abort_valid_sibling(client, db_session):
    user_a, headers_a = create_auth_user(db_session, email="owner-a@smartsoil.vn", role="USER")
    user_b, _ = create_auth_user(db_session, email="owner-b@smartsoil.vn", role="USER")
    dev_a, _ = seed_devices_for_user(db_session, user_a, "ESP32_OFF_A")["ESP32_OFF_A"]
    dev_b, _ = seed_devices_for_user(db_session, user_b, "ESP32_OFF_B")["ESP32_OFF_B"]

    measured_at = (datetime.now(timezone.utc) - timedelta(minutes=30)).replace(microsecond=0)
    uuid_a = str(uuid.uuid4())
    uuid_b = str(uuid.uuid4())

    payload = {
        "batches": [
            {
                "client_batch_uuid": uuid_a,
                "device_id": dev_a.device_id,
                "measured_at": measured_at.isoformat(),
                "raw_samples": _make_valid_raw_samples(5),
            },
            {
                "client_batch_uuid": uuid_b,
                "device_id": dev_b.device_id,
                "measured_at": (measured_at + timedelta(minutes=5)).isoformat(),
                "raw_samples": _make_valid_raw_samples(5),
            },
        ]
    }

    res = client.post("/api/v1/telemetry/offline-sync", json=payload, headers=headers_a)
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == 2
    assert body["synced"] == 1
    assert body["rejected"] == 1
    assert body["results"][0]["client_batch_uuid"] == uuid_a
    assert body["results"][0]["status"] == "SYNCED"
    assert body["results"][1]["client_batch_uuid"] == uuid_b
    assert body["results"][1]["status"] == "REJECTED_OWNERSHIP"
    assert body["results"][1]["batch_id"] is None
    assert body["results"][1]["telemetry_record_id"] is None

    db_session.expire_all()
    assert db_session.query(SoilBatch).filter(SoilBatch.device_id == dev_a.device_id).count() == 1
    assert db_session.query(SoilBatch).filter(SoilBatch.device_id == dev_b.device_id).count() == 0
    assert db_session.query(TelemetryRecord).filter(TelemetryRecord.device_id == dev_b.device_id).count() == 0


def test_offline_sync_cross_user_uuid_collision_rejected(client, db_session):
    user_a, headers_a = create_auth_user(db_session, email="uuid-a@smartsoil.vn", role="USER")
    user_b, headers_b = create_auth_user(db_session, email="uuid-b@smartsoil.vn", role="USER")
    dev_a, _ = seed_devices_for_user(db_session, user_a, "ESP32_UUID_A")["ESP32_UUID_A"]
    dev_b, _ = seed_devices_for_user(db_session, user_b, "ESP32_UUID_B")["ESP32_UUID_B"]

    shared_uuid = str(uuid.uuid4())
    measured_at = (datetime.now(timezone.utc) - timedelta(minutes=20)).replace(microsecond=0)

    r_a = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": shared_uuid,
                    "device_id": dev_a.device_id,
                    "measured_at": measured_at.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5),
                }
            ]
        },
        headers=headers_a,
    )
    assert r_a.status_code == 200
    assert r_a.json()["results"][0]["status"] == "SYNCED"

    # User B cố gửi trùng client_batch_uuid của User A -> REJECTED_OWNERSHIP, không lộ batch_id của A
    r_b = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": shared_uuid,
                    "device_id": dev_b.device_id,
                    "measured_at": measured_at.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5),
                }
            ]
        },
        headers=headers_b,
    )
    assert r_b.status_code == 200
    b_res = r_b.json()["results"][0]
    assert b_res["status"] == "REJECTED_OWNERSHIP"
    assert b_res["batch_id"] is None
    assert b_res["telemetry_record_id"] is None
    assert b_res["location_status"] is None


def test_offline_sync_rejects_unowned_zone_and_forces_user_field_soil(client, db_session):
    user_a, headers_a = create_auth_user(db_session, email="zone-a@smartsoil.vn", role="USER")
    user_b, _ = create_auth_user(db_session, email="zone-b@smartsoil.vn", role="USER")
    dev_a, _ = seed_devices_for_user(db_session, user_a, "ESP32_ZONE_A")["ESP32_ZONE_A"]
    # Kể cả khi device trước đó có cờ is_field_soil=False, USER đồng bộ offline vẫn phải ép True
    dev_a.is_field_soil = False
    dev_a.current_environment_type = "water_tap"
    db_session.commit()

    _farm_b, zone_b = _create_farm_and_zone(db_session, user_b.id, farm_name="Farm B", zone_name="Zone B")
    farm_a, zone_a = _create_farm_and_zone(db_session, user_a.id, farm_name="Farm A", zone_name="Zone A")

    measured_at = (datetime.now(timezone.utc) - timedelta(minutes=25)).replace(microsecond=0)
    uuid_bad_zone = str(uuid.uuid4())
    uuid_ok_zone = str(uuid.uuid4())

    res = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": uuid_bad_zone,
                    "device_id": dev_a.device_id,
                    "zone_id": zone_b.id,
                    "measured_at": measured_at.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5),
                },
                {
                    "client_batch_uuid": uuid_ok_zone,
                    "device_id": dev_a.device_id,
                    "farm_id": farm_a.id,
                    "zone_id": zone_a.id,
                    "measured_at": (measured_at + timedelta(minutes=2)).isoformat(),
                    "raw_samples": _make_valid_raw_samples(5),
                },
            ]
        },
        headers=headers_a,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["rejected"] == 1
    assert body["synced"] == 1
    assert body["results"][0]["status"] == "REJECTED_ZONE"
    assert body["results"][1]["status"] == "SYNCED"

    db_session.expire_all()
    rec = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == body["results"][1]["telemetry_record_id"]).one()
    assert rec.is_field_soil is True
    assert rec.zone_id == zone_a.id


def test_offline_sync_high_accuracy_downgrades_to_unlocated_and_hardware_error_skips_ai(client, db_session):
    user, headers = create_auth_user(db_session, email="acc-hw@smartsoil.vn", role="USER")
    dev, _ = seed_devices_for_user(db_session, user, "ESP32_OFF_HW")["ESP32_OFF_HW"]

    measured_at = (datetime.now(timezone.utc) - timedelta(minutes=40)).replace(microsecond=0)
    uuid_unloc = str(uuid.uuid4())
    uuid_hw = str(uuid.uuid4())

    hw_samples = [
        {"moisture": 150.0, "temperature": 25.0, "ec": 25000.0, "ph": 15.0}
        for _ in range(5)
    ]

    res = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": uuid_unloc,
                    "device_id": dev.device_id,
                    "measured_at": measured_at.isoformat(),
                    "latitude": 10.823,
                    "longitude": 106.629,
                    "accuracy_m": 32.0,
                    "coord_source": "gps_filtered",
                    "raw_samples": _make_valid_raw_samples(5),
                },
                {
                    "client_batch_uuid": uuid_hw,
                    "device_id": dev.device_id,
                    "measured_at": (measured_at + timedelta(minutes=3)).isoformat(),
                    "latitude": 10.824,
                    "longitude": 106.630,
                    "accuracy_m": 5.0,
                    "coord_source": "gps_filtered",
                    "raw_samples": hw_samples,
                },
            ]
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["synced"] == 2

    res_unloc = body["results"][0]
    assert res_unloc["status"] == "SYNCED"
    assert res_unloc["location_status"] == "UNLOCATED"
    assert res_unloc["data_quality"] == "VALID"

    res_hw = body["results"][1]
    assert res_hw["status"] == "SYNCED"
    assert res_hw["data_quality"] == "HARDWARE_ERROR"

    db_session.expire_all()
    b_unloc = db_session.query(SoilBatch).filter(SoilBatch.id == res_unloc["batch_id"]).one()
    assert b_unloc.location_status == "UNLOCATED"
    assert b_unloc.lat is None
    assert b_unloc.lon is None
    r_unloc = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == res_unloc["telemetry_record_id"]).one()
    assert r_unloc.latitude is None
    assert r_unloc.is_pinned_point is False

    # Lô HARDWARE_ERROR không được tạo bản ghi AIEvaluation
    hw_evals = (
        db_session.query(AIEvaluation)
        .filter(AIEvaluation.telemetry_id == res_hw["telemetry_record_id"])
        .all()
    )
    assert len(hw_evals) == 0


def test_offline_sync_does_not_disturb_active_online_control_epoch(client, db_session):
    user, headers = create_auth_user(db_session, email="epoch-safe@smartsoil.vn", role="USER")
    dev, _ = seed_devices_for_user(db_session, user, "ESP32_OFF_EPOCH")["ESP32_OFF_EPOCH"]
    dev.is_measuring = True
    dev.control_epoch = 7
    dev.target_sample_count = 10
    db_session.commit()

    measured_at = (datetime.now(timezone.utc) - timedelta(hours=1)).replace(microsecond=0)
    res = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "measured_at": measured_at.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5),
                }
            ]
        },
        headers=headers,
    )
    assert res.status_code == 200
    item_res = res.json()["results"][0]
    assert item_res["status"] == "SYNCED"

    db_session.expire_all()
    refreshed_dev = db_session.query(Device).filter(Device.device_id == dev.device_id).one()
    assert refreshed_dev.control_epoch == 7
    assert refreshed_dev.is_measuring is True

    batch = db_session.query(SoilBatch).filter(SoilBatch.id == item_res["batch_id"]).one()
    assert batch.control_epoch == 0


def test_offline_sync_sorts_batches_chronologically_and_validates_raw_samples_bounds(client, db_session, monkeypatch):
    user, headers = create_auth_user(db_session, email="chrono@smartsoil.vn", role="USER")
    dev, _ = seed_devices_for_user(db_session, user, "ESP32_OFF_CHRONO")["ESP32_OFF_CHRONO"]

    # Bắt thứ tự chấm AI đồng bộ trong offline_sync_service
    captured_ai_order: list[int] = []
    from app.modules.recommendations import service as rec_service

    orig_eval = rec_service.evaluate_and_persist_single_record_ai_in_session

    def _spy_eval(db, record, weather_cache=None):
        captured_ai_order.append(record.id)
        return orig_eval(db, record, weather_cache=weather_cache)

    monkeypatch.setattr(
        "app.modules.telemetry.offline_sync_service.evaluate_and_persist_single_record_ai_in_session",
        _spy_eval,
    )

    now = datetime.now(timezone.utc).replace(microsecond=0)
    t2 = now - timedelta(hours=1)
    t1 = now - timedelta(hours=3)
    uuid_t2 = str(uuid.uuid4())
    uuid_t1 = str(uuid.uuid4())

    # Gửi T2 trước, T1 sau (out-of-order)
    res = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": uuid_t2,
                    "device_id": dev.device_id,
                    "measured_at": t2.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5, base_ph=6.7),
                },
                {
                    "client_batch_uuid": uuid_t1,
                    "device_id": dev.device_id,
                    "measured_at": t1.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5, base_ph=5.2),
                },
            ]
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["synced"] == 2
    # Kết quả trả về giữ đúng thứ tự request [T2, T1]
    assert body["results"][0]["client_batch_uuid"] == uuid_t2
    assert body["results"][1]["client_batch_uuid"] == uuid_t1

    db_session.expire_all()
    b_t2 = db_session.query(SoilBatch).filter(SoilBatch.id == body["results"][0]["batch_id"]).one()
    b_t1 = db_session.query(SoilBatch).filter(SoilBatch.id == body["results"][1]["batch_id"]).one()
    assert b_t1.batch_seq < b_t2.batch_seq
    assert captured_ai_order == [
        body["results"][1]["telemetry_record_id"],
        body["results"][0]["telemetry_record_id"],
    ]

    # Ràng buộc raw_samples: rỗng (0) và vượt trần (51) đều trả HTTP 422
    res_empty = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "measured_at": t1.isoformat(),
                    "raw_samples": [],
                }
            ]
        },
        headers=headers,
    )
    assert res_empty.status_code == 422

    res_over = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "measured_at": t1.isoformat(),
                    "raw_samples": _make_valid_raw_samples(51),
                }
            ]
        },
        headers=headers,
    )
    assert res_over.status_code == 422


def test_offline_sync_median_quality_not_poisoned_and_air_idle_appears_on_map(client, db_session):
    """Tái hiện bug Test 4B:
    - Điểm #4: 9 mẫu độ ẩm 6.1% + 1 mẫu nhiễu 4.2% (EC=0) -> trung vị 6.1% phải là VALID và chạy AI.
    - Điểm #1/#3: 10 mẫu độ ẩm 0.0% (EC=0) -> AIR_IDLE, bỏ qua AI nhưng VẪN hiển thị đầy đủ trên bản đồ.
    - Điểm HARDWARE_ERROR -> vẫn bị loại khỏi bản đồ.
    """
    user, headers = create_auth_user(db_session, email="test4b-map@smartsoil.vn", role="USER")
    dev, _ = seed_devices_for_user(db_session, user, "ESP32_OFF_4B")["ESP32_OFF_4B"]
    farm, zone = _create_farm_and_zone(db_session, user.id, farm_name="Farm 4B", zone_name="Zone 4B")

    t0 = (datetime.now(timezone.utc) - timedelta(minutes=30)).replace(microsecond=0)

    # Điểm có 1 mẫu nhiễu tụt dưới 5% (AIR_IDLE) nhưng 9 mẫu còn lại là đất thật (6.1%, EC > 0)
    noisy_borderline_samples = [
        {"moisture": 4.2, "temperature": 32.1, "ec": 0.0, "ph": 5.8, "nitrogen": 0.0, "phosphorus": 0.0, "potassium": 0.0}
    ] + [
        {"moisture": 6.1, "temperature": 32.1, "ec": 120.0, "ph": 5.8, "nitrogen": 15.0, "phosphorus": 8.0, "potassium": 20.0}
        for _ in range(9)
    ]

    # Điểm không khí 0%
    air_samples = [
        {"moisture": 0.0, "temperature": 32.1, "ec": 0.0, "ph": 7.9, "nitrogen": 0.0, "phosphorus": 0.0, "potassium": 0.0}
        for _ in range(10)
    ]

    # Điểm lỗi phần cứng
    hw_samples = [
        {"moisture": 150.0, "temperature": -45.0, "ec": 25000.0, "ph": 15.0}
        for _ in range(6)
    ]

    res = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "farm_id": farm.id,
                    "zone_id": zone.id,
                    "measured_at": t0.isoformat(),
                    "latitude": 10.8230,
                    "longitude": 106.6290,
                    "accuracy_m": 6.0,
                    "coord_source": "gps_filtered",
                    "point_label": "Điểm 4 độ ẩm sát ngưỡng",
                    "raw_samples": noisy_borderline_samples,
                },
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "farm_id": farm.id,
                    "zone_id": zone.id,
                    "measured_at": (t0 + timedelta(minutes=2)).isoformat(),
                    "latitude": 10.8235,
                    "longitude": 106.6295,
                    "accuracy_m": 7.0,
                    "coord_source": "gps_filtered",
                    "point_label": "Điểm không khí",
                    "environment_label": "không khí test3",
                    "raw_samples": air_samples,
                },
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "farm_id": farm.id,
                    "zone_id": zone.id,
                    "measured_at": (t0 + timedelta(minutes=4)).isoformat(),
                    "latitude": 10.8240,
                    "longitude": 106.6300,
                    "accuracy_m": 5.0,
                    "coord_source": "gps_filtered",
                    "point_label": "Điểm lỗi cảm biến",
                    "raw_samples": hw_samples,
                },
            ]
        },
        headers=headers,
    )
    assert res.status_code == 200
    body = res.json()
    assert body["synced"] == 3

    r_noisy, r_air, r_hw = body["results"]
    assert r_noisy["data_quality"] == "VALID"
    assert r_air["data_quality"] == "AIR_IDLE"
    assert r_hw["data_quality"] == "HARDWARE_ERROR"

    db_session.expire_all()
    assert db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == r_noisy["telemetry_record_id"]).count() == 1
    assert db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == r_air["telemetry_record_id"]).count() == 0
    assert db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == r_hw["telemetry_record_id"]).count() == 0

    # Cả Điểm 4 (VALID) và Điểm không khí (AIR_IDLE) đều phải xuất hiện trên bản đồ; chỉ loại HARDWARE_ERROR
    survey_res = client.get(f"/api/v1/map/survey-area?zone_id={zone.id}", headers=headers)
    assert survey_res.status_code == 200
    survey_body = survey_res.json()
    survey_batch_ids = {p["batch_id"] for p in survey_body["points"]}
    assert r_noisy["batch_id"] in survey_batch_ids
    assert r_air["batch_id"] in survey_batch_ids
    assert r_hw["batch_id"] not in survey_batch_ids

    geo_res = client.get(f"/api/v1/map/geojson?device_id={dev.device_id}", headers=headers)
    assert geo_res.status_code == 200
    geo_rec_ids = {
        f["properties"]["id"]
        for f in geo_res.json()["geojson"]["features"]
        if f["geometry"]["type"] == "Point"
    }
    assert r_noisy["telemetry_record_id"] in geo_rec_ids
    assert r_air["telemetry_record_id"] in geo_rec_ids
    assert r_hw["telemetry_record_id"] not in geo_rec_ids


def test_offline_sync_evaluates_ai_synchronously_caches_weather_and_returns_ai_fields(
    client, db_session, monkeypatch
):
    user, headers = create_auth_user(db_session, email="sync-ai-now@smartsoil.vn", role="USER")
    dev, _ = seed_devices_for_user(db_session, user, "ESP32_SYNC_AI_01")["ESP32_SYNC_AI_01"]
    farm, zone = _create_farm_and_zone(db_session, user.id, farm_name="Farm Sync AI", zone_name="Zone Sync AI")

    weather_calls = []

    def _counting_weather(lat: float, lon: float):
        weather_calls.append((lat, lon))
        return {"humidity": 75.0, "rainfall": 0.0, "source": "mock"}

    monkeypatch.setattr("app.modules.recommendations.service.get_weather_by_coords", _counting_weather)

    t0 = (datetime.now(timezone.utc) - timedelta(minutes=25)).replace(microsecond=0)
    uuid1 = str(uuid.uuid4())
    uuid2 = str(uuid.uuid4())
    payload = {
        "batches": [
            {
                "client_batch_uuid": uuid1,
                "device_id": dev.device_id,
                "farm_id": farm.id,
                "zone_id": zone.id,
                "measured_at": t0.isoformat(),
                "latitude": 10.8231,
                "longitude": 106.6291,
                "accuracy_m": 6.0,
                "coord_source": "gps_filtered",
                "point_label": "Điểm tốt",
                "raw_samples": _make_valid_raw_samples(5, base_moisture=58.0, base_ph=6.5, base_ec=800.0),
            },
            {
                "client_batch_uuid": uuid2,
                "device_id": dev.device_id,
                "farm_id": farm.id,
                "zone_id": zone.id,
                "measured_at": (t0 + timedelta(minutes=2)).isoformat(),
                "latitude": 10.8233,
                "longitude": 106.6294,
                "accuracy_m": 6.0,
                "coord_source": "gps_filtered",
                "point_label": "Điểm chua",
                "raw_samples": _make_valid_raw_samples(5, base_moisture=30.0, base_ph=4.6, base_ec=1900.0),
            },
        ]
    }

    res = client.post("/api/v1/telemetry/offline-sync", json=payload, headers=headers)
    assert res.status_code == 200
    body = res.json()
    assert body["synced"] == 2
    assert len(weather_calls) == 1

    for item in body["results"]:
        assert item["ai_health_score"] is not None
        assert item["ai_health_code"] in {"TOT", "TRUNG_BINH", "KEM"}
        assert isinstance(item["ai_overall_title"], str) and len(item["ai_overall_title"].strip()) > 0

    # Gửi lại trùng UUID -> DUPLICATE_IGNORED vẫn giữ ai_health_score và không nhân bản AIEvaluation
    res_dup = client.post("/api/v1/telemetry/offline-sync", json={"batches": [payload["batches"][0]]}, headers=headers)
    assert res_dup.status_code == 200
    dup_item = res_dup.json()["results"][0]
    assert dup_item["status"] == "DUPLICATE_IGNORED"
    assert dup_item["ai_health_score"] == body["results"][0]["ai_health_score"]
    db_session.expire_all()
    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == dev.device_id).count() == 2


def test_offline_sync_ai_exception_does_not_rollback_synced_batch(client, db_session, monkeypatch):
    user, headers = create_auth_user(db_session, email="sync-ai-fail@smartsoil.vn", role="USER")
    dev, _ = seed_devices_for_user(db_session, user, "ESP32_SYNC_AI_ERR")["ESP32_SYNC_AI_ERR"]

    def _boom(*args, **kwargs):
        raise RuntimeError("AI model failure")

    monkeypatch.setattr("app.modules.recommendations.service.compute_ai_evaluation_for_single_record", _boom)

    t0 = (datetime.now(timezone.utc) - timedelta(minutes=10)).replace(microsecond=0)
    res = client.post(
        "/api/v1/telemetry/offline-sync",
        json={
            "batches": [
                {
                    "client_batch_uuid": str(uuid.uuid4()),
                    "device_id": dev.device_id,
                    "measured_at": t0.isoformat(),
                    "raw_samples": _make_valid_raw_samples(5),
                }
            ]
        },
        headers=headers,
    )
    assert res.status_code == 200
    item = res.json()["results"][0]
    assert item["status"] == "SYNCED"
    assert item["telemetry_record_id"] is not None
    assert item["ai_health_score"] is None
    db_session.expire_all()
    assert db_session.query(SoilBatch).filter(SoilBatch.id == item["batch_id"]).count() == 1
    assert db_session.query(TelemetryRecord).filter(TelemetryRecord.id == item["telemetry_record_id"]).count() == 1
    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == dev.device_id).count() == 0
