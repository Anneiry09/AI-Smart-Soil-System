"""Kiểm thử vòng đời lô đo SoilBatch, idempotent /telemetry/raw và endpoint tọa độ /batches/*."""

from datetime import datetime, timezone
import math

import pytest

from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _setup_batch_user_and_devices(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    db_session = request.getfixturevalue("db_session")
    user, headers = create_auth_user(
        db_session, email="batches.farmer@smartsoil.vn", role="USER"
    )
    seed_devices_for_user(
        db_session,
        user,
        "ESP32_B_01",
        "ESP32_LC_01",
        "ESP32_DUP_01",
        "ESP32_AGE_01",
        "ESP32_EXP_AGE",
        "ESP32_DRAIN_01",
        "ESP32_HW_SB",
        "ESP32_CONT_B",
        "ESP32_CONT_UNLOC",
        "ESP32_LEG_01",
        "ESP32_DRF_01",
        "ESP32_Q_01",
        "ESP32_Q_02",
        "ESP32_Q_03",
        "ESP32_Q_04",
        "ESP32_AUTH_B",
        "ESP32_REJ_ACC",
        "ESP32_REJ_IP",
        "ESP32_REJ_DRF",
        "ESP32_CONT_RETRY",
    )
    client.headers.update(headers)


def _valid_raw(
    device_id: str = "ESP32_B_01",
    moisture: float = 55.0,
    temp: float = 27.5,
    ec: float = 800.0,
    ph: float = 6.5,
    n: float = 40.0,
    p: float = 25.0,
    k: float = 60.0,
    **extra,
):
    payload = {
        "device_id": device_id,
        "moisture": moisture,
        "temperature": temp,
        "ec": ec,
        "ph": ph,
        "nitrogen": n,
        "phosphorus": p,
        "potassium": k,
    }
    payload.update(extra)
    return payload


def _hw_error_raw(device_id: str = "ESP32_B_01", **extra):
    return _valid_raw(
        device_id=device_id,
        moisture=100.0,
        temp=-40.0,
        ec=20000.0,
        ph=14.0,
        **extra,
    )


def test_start_batch_creates_collecting_batch_and_aborts_previous(client, db_session):
    # 1. Start with client_has_gps=True -> location_status=PENDING_GPS
    r1 = client.post(
        "/api/v1/farms/devices/ESP32_LC_01/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": True},
    )
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1["active_batch_id"] is not None
    epoch1 = body1["control_epoch"]
    batch1_id = body1["active_batch_id"]

    b1 = db_session.query(SoilBatch).filter(SoilBatch.id == batch1_id).first()
    assert b1 is not None
    assert b1.control_epoch == epoch1
    assert b1.batch_seq == 0
    assert b1.mode == "SINGLE_BATCH"
    assert b1.sample_status == "COLLECTING"
    assert b1.location_status == "PENDING_GPS"

    # 2. Stop mid-batch -> old batch ABORTED & control_epoch bumped
    stop_res = client.post(
        "/api/v1/farms/devices/ESP32_LC_01/control",
        json={"action": "stop"},
    )
    assert stop_res.status_code == 200
    assert stop_res.json()["active_batch_id"] is None
    assert stop_res.json()["control_epoch"] == epoch1 + 1

    db_session.expire_all()
    b1 = db_session.query(SoilBatch).filter(SoilBatch.id == batch1_id).first()
    assert b1.sample_status == "ABORTED"

    # 3. Start with client_has_gps=False -> location_status=UNLOCATED
    r2 = client.post(
        "/api/v1/farms/devices/ESP32_LC_01/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": False},
    )
    assert r2.status_code == 200
    body2 = r2.json()
    assert body2["active_batch_id"] is not None
    b2 = db_session.query(SoilBatch).filter(SoilBatch.id == body2["active_batch_id"]).first()
    assert b2.sample_status == "COLLECTING"
    assert b2.location_status == "UNLOCATED"
    assert b2.control_epoch == epoch1 + 2


def test_raw_duplicate_sample_seq_is_idempotent(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_DUP_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    epoch = start["control_epoch"]
    batch_id = start["active_batch_id"]

    p1 = _valid_raw(device_id="ESP32_DUP_01", control_epoch=epoch, sample_seq=1, age_ms=0)
    r1 = client.post("/api/v1/telemetry/raw", json=p1)
    assert r1.status_code == 201
    b1 = r1.json()
    assert b1["status"] == "recorded"
    assert b1["accepted_seq"] == 1
    assert b1["raw_count"] == 1
    assert b1["batch_status"] == "COLLECTING"
    assert b1["batch_id"] == batch_id
    assert b1["batch_seq"] == 0

    # Gửi trùng sample_seq=1 -> HTTP 200 duplicate, không tăng count
    r1_dup = client.post("/api/v1/telemetry/raw", json=p1)
    assert r1_dup.status_code == 200
    dup = r1_dup.json()
    assert dup["status"] == "duplicate"
    assert dup["accepted_seq"] == 1
    assert dup["raw_count"] == 1
    assert dup["raw_record_id"] == b1["raw_record_id"]
    assert dup["batch_status"] == "COLLECTING"
    assert db_session.query(RawTelemetryRecord).filter(RawTelemetryRecord.device_id == "ESP32_DUP_01").count() == 1

    # Gửi tiếp seq 2..10 -> chốt READY
    for seq in range(2, 11):
        res = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_DUP_01", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert res.status_code == 201
        if seq == 10:
            fin = res.json()
            assert fin["batch_status"] == "READY"
            assert fin["raw_count"] == 10
            assert fin["should_measure"] is False
            assert fin["control_epoch"] == epoch

    # Retry lại đúng seq=10 sau khi lô đã READY -> vẫn trả 200 duplicate để ESP32 pop
    retry10 = client.post(
        "/api/v1/telemetry/raw",
        json=_valid_raw(device_id="ESP32_DUP_01", control_epoch=epoch, sample_seq=10, age_ms=500),
    )
    assert retry10.status_code == 200
    assert retry10.json()["status"] == "duplicate"
    assert retry10.json()["accepted_seq"] == 10
    assert retry10.json()["batch_status"] == "READY"
    assert retry10.json()["should_measure"] is False


def test_raw_delayed_ring_buffer_restores_started_and_completed_at(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_AGE_01/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": False},
    ).json()
    epoch = start["control_epoch"]
    batch_id = start["active_batch_id"]

    t_before = datetime.now(timezone.utc)
    # Xả 10 mẫu trễ từ ring buffer: mẫu #1 cách đây 45s -> mẫu #10 cách đây 0s
    for idx in range(10):
        age_ms = (9 - idx) * 5000
        res = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(
                device_id="ESP32_AGE_01",
                control_epoch=epoch,
                sample_seq=idx + 1,
                age_ms=age_ms,
            ),
        )
        assert res.status_code == 201
        if idx == 9:
            body = res.json()
            assert body["batch_status"] == "READY"
            assert body["raw_count"] == 10
            assert body["accepted_seq"] == 10
            assert body["should_measure"] is False

    db_session.expire_all()
    batch = db_session.query(SoilBatch).filter(SoilBatch.id == batch_id).first()
    assert batch.sample_status == "READY"
    assert batch.location_status == "UNLOCATED"
    assert batch.telemetry_record_id is not None
    assert batch.started_at is not None and batch.completed_at is not None

    span_sec = (batch.completed_at - batch.started_at).total_seconds()
    assert 42.0 <= span_sec <= 48.0
    assert (t_before - batch.started_at).total_seconds() >= 40.0

    # AI nền vẫn chạy ngay cả khi lô đang UNLOCATED
    ai_count = db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == batch.telemetry_record_id).count()
    assert ai_count == 1


def test_raw_expired_age_ms_returns_200_expired_ignored(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_EXP_AGE/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    epoch = start["control_epoch"]

    res = client.post(
        "/api/v1/telemetry/raw",
        json=_valid_raw(
            device_id="ESP32_EXP_AGE",
            control_epoch=epoch,
            sample_seq=3,
            age_ms=600_001,
        ),
    )
    assert res.status_code == 200
    body = res.json()
    assert body["status"] == "expired_ignored"
    assert body["batch_status"] == "EXPIRED_IGNORED"
    assert body["accepted_seq"] == 3
    assert body["control_epoch"] == epoch
    assert body["should_measure"] is True
    assert body["raw_record_id"] is None

    assert db_session.query(RawTelemetryRecord).filter(RawTelemetryRecord.device_id == "ESP32_EXP_AGE").count() == 0


def test_raw_old_epoch_drain_never_stops_new_epoch_should_measure(client, db_session):
    s1 = client.post(
        "/api/v1/farms/devices/ESP32_DRAIN_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    old_epoch = s1["control_epoch"]

    # Gửi 2 mẫu ở epoch cũ
    for seq in (1, 2):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_DRAIN_01", control_epoch=old_epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201

    # Người dùng bấm bắt đầu phiên đo mới -> epoch cũ ABORTED, mở new_epoch
    s2 = client.post(
        "/api/v1/farms/devices/ESP32_DRAIN_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    new_epoch = s2["control_epoch"]
    assert new_epoch == old_epoch + 1

    # ESP32 xả muộn gói seq=3 của old_epoch -> trả 200 + ABORTED + new_epoch + should_measure=True
    drain = client.post(
        "/api/v1/telemetry/raw",
        json=_valid_raw(device_id="ESP32_DRAIN_01", control_epoch=old_epoch, sample_seq=3, age_ms=10_000),
    )
    assert drain.status_code == 200
    d_body = drain.json()
    assert d_body["status"] == "ignored_batch"
    assert d_body["batch_status"] == "ABORTED"
    assert d_body["accepted_seq"] == 3
    assert d_body["control_epoch"] == new_epoch
    assert d_body["should_measure"] is True
    assert d_body["raw_record_id"] is None

    # Xác nhận thiết bị vẫn đang bật đo cho new_epoch
    ctrl = client.get("/api/v1/farms/devices/ESP32_DRAIN_01/control?heartbeat=false").json()
    assert ctrl["is_measuring"] is True
    assert ctrl["control_epoch"] == new_epoch


def test_single_batch_with_hardware_errors_keeps_batch_seq_0_and_collects_10_valid(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_HW_SB/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    epoch = start["control_epoch"]
    batch_id = start["active_batch_id"]

    # 5 mẫu hợp lệ (seq 1..5)
    for seq in range(1, 6):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_HW_SB", moisture=54.0, control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        assert r.json()["batch_seq"] == 0
        assert r.json()["raw_count"] == seq
        assert r.json()["accepted_seq"] == seq

    # 2 mẫu HARDWARE_ERROR (seq 6, 7) -> không tăng raw_count, vẫn trả accepted_seq
    for seq in (6, 7):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_hw_error_raw(device_id="ESP32_HW_SB", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        body = r.json()
        assert body["data_quality"] == "HARDWARE_ERROR"
        assert body["accepted_seq"] == seq
        assert body["batch_seq"] == 0
        assert body["raw_count"] == 5
        assert body["batch_status"] == "COLLECTING"
        assert body["should_measure"] is True

    # 5 mẫu hợp lệ tiếp theo (seq 8..12) -> seq 11 và 12 VẪN ép batch_seq=0, chốt READY tại seq=12!
    for idx, seq in enumerate(range(8, 13), start=6):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_HW_SB", moisture=54.0, control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        body = r.json()
        assert body["accepted_seq"] == seq
        assert body["batch_id"] == batch_id
        assert body["batch_seq"] == 0
        assert body["raw_count"] == idx
        if seq < 12:
            assert body["batch_status"] == "COLLECTING"
            assert body["should_measure"] is True
        else:
            assert body["batch_status"] == "READY"
            assert body["should_measure"] is False
            assert body["median_record_id"] is not None

    # Chỉ có duy nhất 1 lô batch_seq=0 trong epoch này
    batches = db_session.query(SoilBatch).filter(SoilBatch.device_id == "ESP32_HW_SB").all()
    assert len(batches) == 1
    assert batches[0].batch_seq == 0
    assert batches[0].sample_status == "READY"


def test_continuous_mode_with_hardware_errors_splits_batch_seq_and_inherits_confirmed_static_coord(
    client, db_session
):
    # 1. Start CONTINUOUS -> xác nhận tọa độ tĩnh cho batch_seq=0
    start = client.post(
        "/api/v1/farms/devices/ESP32_CONT_B/control",
        json={"action": "start_continuous", "client_has_gps": True},
    ).json()
    epoch = start["control_epoch"]
    batch0_id = start["active_batch_id"]

    # Gửi 4 mẫu hợp lệ + 2 HARDWARE_ERROR + 6 mẫu hợp lệ -> đủ 10 hợp lệ tại seq=12 (vẫn ở batch_seq=0)
    for seq in range(1, 5):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_CONT_B", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        assert r.json()["batch_seq"] == 0

    for seq in (5, 6):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_hw_error_raw(device_id="ESP32_CONT_B", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        assert r.json()["batch_seq"] == 0
        assert r.json()["raw_count"] == 4

    for seq in range(7, 13):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_CONT_B", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        assert r.json()["batch_seq"] == 0
        if seq == 12:
            assert r.json()["batch_status"] == "READY"
            assert r.json()["raw_count"] == 10
            assert r.json()["should_measure"] is True

    # Confirm tọa độ tĩnh cho batch_seq=0 trước khi mẫu seq=13 mở batch_seq=1
    confirm_res = client.patch(
        f"/api/v1/batches/{batch0_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": 10.9512345,
            "lon": 106.8412345,
            "accuracy_m": 4.2,
            "coord_source": "gps_filtered",
        },
    )
    assert confirm_res.status_code == 200
    assert confirm_res.json()["location_status"] == "CONFIRMED"

    # Gửi 10 mẫu hợp lệ tiếp theo (seq 13..22) -> mở batch_seq=1 kế thừa tọa độ CONFIRMED từ batch_seq=0
    batch1_id = None
    for seq in range(13, 23):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_CONT_B", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        body = r.json()
        assert body["batch_seq"] == 1
        batch1_id = body["batch_id"]
        if seq == 22:
            assert body["batch_status"] == "READY"
            assert body["raw_count"] == 10

    db_session.expire_all()
    b1 = db_session.query(SoilBatch).filter(SoilBatch.id == batch1_id).first()
    assert b1.location_status == "CONFIRMED"
    assert b1.lat == pytest.approx(10.9512345)
    assert b1.lon == pytest.approx(106.8412345)
    assert b1.coord_source == "gps_filtered"
    rec1 = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == b1.telemetry_record_id).first()
    assert rec1.is_pinned_point is True
    assert rec1.latitude == pytest.approx(10.9512345)

    # Trường hợp batch_seq=0 CHƯA confirm -> batch_seq=1 phải là UNLOCATED
    start2 = client.post(
        "/api/v1/farms/devices/ESP32_CONT_UNLOC/control",
        json={"action": "start_continuous", "client_has_gps": False},
    ).json()
    epoch2 = start2["control_epoch"]
    for seq in range(1, 12):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_CONT_UNLOC", control_epoch=epoch2, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        if seq == 11:
            assert r.json()["batch_seq"] == 1
            b_unloc = db_session.query(SoilBatch).filter(SoilBatch.id == r.json()["batch_id"]).first()
            assert b_unloc.location_status == "UNLOCATED"
            assert b_unloc.lat is None


def test_legacy_firmware_0_based_payload_without_age_ms_no_collision(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_LEG_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    epoch = start["control_epoch"]

    # Firmware cũ gửi sample_seq = 0..9 và KHÔNG gửi age_ms -> dịch +1 nội bộ (1..10), không va chạm 0->1
    for legacy_seq in range(0, 10):
        payload = _valid_raw(device_id="ESP32_LEG_01", moisture=50.0 + legacy_seq, sample_seq=legacy_seq)
        assert "age_ms" not in payload
        r = client.post("/api/v1/telemetry/raw", json=payload)
        assert r.status_code == 201
        body = r.json()
        assert body["status"] == "recorded"
        assert body["accepted_seq"] == legacy_seq
        assert body["raw_count"] == legacy_seq + 1
        if legacy_seq == 9:
            assert body["batch_status"] == "READY"
            assert body["should_measure"] is False

    # Kiểm tra 10 mẫu đều lưu đủ trong DB với sample_seq nội bộ 1..10
    saved_seqs = sorted(
        row.sample_seq
        for row in db_session.query(RawTelemetryRecord)
        .filter(RawTelemetryRecord.device_id == "ESP32_LEG_01", RawTelemetryRecord.control_epoch == epoch)
        .all()
    )
    assert saved_seqs == list(range(1, 11))

    # Ngược lại, firmware mới (có truyền age_ms) mà gửi sample_seq=0 -> bị từ chối 422
    s_new = client.post(
        "/api/v1/farms/devices/ESP32_LEG_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    ).json()
    bad_zero = client.post(
        "/api/v1/telemetry/raw",
        json=_valid_raw(
            device_id="ESP32_LEG_01",
            control_epoch=s_new["control_epoch"],
            sample_seq=0,
            age_ms=0,
        ),
    )
    assert bad_zero.status_code == 422


def test_put_location_draft_rejects_accuracy_over_25m_and_never_overwrites_confirmed(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_DRF_01/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": True},
    ).json()
    epoch = start["control_epoch"]
    batch_id = start["active_batch_id"]

    # 1. Sai số > 25m -> 422
    bad_draft = client.put(
        f"/api/v1/batches/ESP32_DRF_01/{epoch}/location-draft",
        json={"lat": 10.95, "lon": 106.84, "accuracy_m": 25.1, "coord_source": "gps_filtered"},
    )
    assert bad_draft.status_code == 422

    # 2. Sai số <= 25m -> lưu DRAFT
    ok_draft = client.put(
        f"/api/v1/batches/ESP32_DRF_01/{epoch}/location-draft",
        json={"lat": 10.9501, "lon": 106.8402, "accuracy_m": 4.5, "coord_source": "gps_filtered"},
    )
    assert ok_draft.status_code == 200
    assert ok_draft.json()["location_status"] == "DRAFT"
    assert ok_draft.json()["lat"] == pytest.approx(10.9501)

    # 3. Hoàn tất 10 mẫu khi đang ở DRAFT -> TelemetryRecord CHƯA được gắn is_pinned_point=True!
    for seq in range(1, 11):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_DRF_01", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
    db_session.expire_all()
    b = db_session.query(SoilBatch).filter(SoilBatch.id == batch_id).first()
    rec = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == b.telemetry_record_id).first()
    assert b.sample_status == "READY"
    assert b.location_status == "DRAFT"
    assert rec.is_pinned_point is False
    assert rec.latitude is None

    # 4. Xác nhận thủ công -> CONFIRMED
    confirmed = client.patch(
        f"/api/v1/batches/{batch_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": 10.9555,
            "lon": 106.8455,
            "coord_source": "manual_pin",
        },
    )
    assert confirmed.status_code == 200
    assert confirmed.json()["location_status"] == "CONFIRMED"

    # 5. PUT location-draft đến muộn KHÔNG được phép ghi đè CONFIRMED
    late_draft = client.put(
        f"/api/v1/batches/ESP32_DRF_01/{epoch}/location-draft",
        json={"lat": 10.9999, "lon": 106.8999, "accuracy_m": 2.0, "coord_source": "gps_web"},
    )
    assert late_draft.status_code == 200
    body = late_draft.json()
    assert body["location_status"] == "CONFIRMED"
    assert body["lat"] == pytest.approx(10.9555)
    assert body["lon"] == pytest.approx(106.8455)
    assert body["coord_source"] == "manual_pin"


def test_patch_batch_location_confirm_manual_pin_reset_unlocated_and_unlocated_queue(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Patch"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Patch"}).json()
    zone_id = zone["id"]

    # Tạo 3 lô READY với 3 trạng thái tọa độ: UNLOCATED, PENDING_GPS, DRAFT
    def _make_ready_batch(device_id: str, client_has_gps: bool, put_draft: bool = False) -> int:
        s = client.post(
            f"/api/v1/farms/devices/{device_id}/control",
            json={
                "action": "start_batch",
                "target_sample_count": 10,
                "zone_id": zone_id,
                "client_has_gps": client_has_gps,
            },
        ).json()
        ep = s["control_epoch"]
        bid = s["active_batch_id"]
        if put_draft:
            d = client.put(
                f"/api/v1/batches/{device_id}/{ep}/location-draft",
                json={"lat": 10.9501, "lon": 106.8401, "accuracy_m": 6.0, "coord_source": "gps_filtered"},
            )
            assert d.status_code == 200
        for seq in range(1, 11):
            r = client.post(
                "/api/v1/telemetry/raw",
                json=_valid_raw(device_id=device_id, control_epoch=ep, sample_seq=seq, age_ms=0),
            )
            assert r.status_code == 201
        return bid

    b_unloc_id = _make_ready_batch("ESP32_Q_01", client_has_gps=False, put_draft=False)
    b_pend_id = _make_ready_batch("ESP32_Q_02", client_has_gps=True, put_draft=False)
    b_draft_id = _make_ready_batch("ESP32_Q_03", client_has_gps=True, put_draft=True)

    # Thêm 1 lô đang COLLECTING -> KHÔNG được lọt vào /batches/unlocated
    s_col = client.post(
        "/api/v1/farms/devices/ESP32_Q_04/control",
        json={"action": "start_batch", "target_sample_count": 10, "zone_id": zone_id, "client_has_gps": False},
    ).json()
    b_col_id = s_col["active_batch_id"]

    # GET /api/v1/batches/unlocated phải trả đúng 3 lô READY (UNLOCATED, PENDING_GPS, DRAFT) kèm metrics
    unloc_list = client.get(f"/api/v1/batches/unlocated?zone_id={zone_id}").json()
    returned_ids = {item["id"] for item in unloc_list}
    assert returned_ids == {b_unloc_id, b_pend_id, b_draft_id}
    assert b_col_id not in returned_ids
    for item in unloc_list:
        assert item["metrics"] is not None
        assert item["metrics"]["moisture"] == 55.0
        assert item["metrics"]["ph"] == 6.5

    # PATCH chặn auto-confirm khi accuracy_m > 25.0
    bad_confirm = client.patch(
        f"/api/v1/batches/{b_draft_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": 10.9501,
            "lon": 106.8401,
            "accuracy_m": 30.0,
            "coord_source": "gps_web",
        },
    )
    assert bad_confirm.status_code == 422

    # PATCH chặn auto-confirm khi thiếu accuracy_m
    missing_acc = client.patch(
        f"/api/v1/batches/{b_draft_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": 10.9501,
            "lon": 106.8401,
            "coord_source": "gps_filtered",
        },
    )
    assert missing_acc.status_code == 422

    # PATCH cho phép manual_pin không cần accuracy_m & đồng bộ sang TelemetryRecord + auto-rebuild zone boundary
    lat0, lon0 = 10.950000, 106.840000
    dlat = 20.0 / 111320.0
    dlon = 20.0 / (111320.0 * math.cos(math.radians(lat0)))

    p1 = client.patch(
        f"/api/v1/batches/{b_unloc_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": lat0,
            "lon": lon0,
            "coord_source": "manual_pin",
            "point_label": "Góc A",
        },
    )
    assert p1.status_code == 200
    assert p1.json()["location_status"] == "CONFIRMED"
    assert p1.json()["metrics"]["point_label"] == "Góc A"

    p2 = client.patch(
        f"/api/v1/batches/{b_pend_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": lat0,
            "lon": lon0 + dlon,
            "accuracy_m": 4.0,
            "coord_source": "gps_filtered",
            "point_label": "Góc B",
        },
    )
    assert p2.status_code == 200

    p3 = client.patch(
        f"/api/v1/batches/{b_draft_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": lat0 + dlat,
            "lon": lon0 + dlon,
            "accuracy_m": 5.5,
            "coord_source": "gps_web",
            "point_label": "Góc C",
        },
    )
    assert p3.status_code == 200

    # Sau khi confirm cả 3 lô -> hàng đợi /unlocated rỗng & ranh giới zone được tự dựng
    assert client.get(f"/api/v1/batches/unlocated?zone_id={zone_id}").json() == []
    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary["boundary_geojson"] is not None
    assert 190.0 <= summary["area_m2"] <= 210.0

    # PATCH reset về UNLOCATED -> xóa tọa độ trên cả SoilBatch và TelemetryRecord
    reset_res = client.patch(
        f"/api/v1/batches/{b_unloc_id}/location",
        json={"location_status": "UNLOCATED"},
    )
    assert reset_res.status_code == 200
    rb = reset_res.json()
    assert rb["location_status"] == "UNLOCATED"
    assert rb["lat"] is None
    assert rb["lon"] is None
    assert rb["coord_source"] is None

    db_session.expire_all()
    rec = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == rb["telemetry_record_id"]).first()
    assert rec.latitude is None
    assert rec.longitude is None
    assert rec.is_pinned_point is False
    assert rec.location_source is None

    # Lô vừa reset xuất hiện trở lại trong /batches/unlocated
    unloc_after = client.get(f"/api/v1/batches/unlocated?zone_id={zone_id}").json()
    assert [item["id"] for item in unloc_after] == [b_unloc_id]


def test_batches_auth_public_read_and_admin_write(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_AUTH_B/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": True},
    ).json()
    epoch = start["control_epoch"]
    batch_id = start["active_batch_id"]

    owner_headers = {"Authorization": client.headers.pop("Authorization")}
    _, stranger_headers = create_auth_user(
        db_session, email="stranger.batches@smartsoil.vn", role="USER"
    )

    # Unauthenticated read & write endpoints blocked with 401
    assert client.get("/api/v1/batches").status_code == 401
    assert client.get("/api/v1/batches/unlocated").status_code == 401
    assert (
        client.put(
            f"/api/v1/batches/ESP32_AUTH_B/{epoch}/location-draft",
            json={"lat": 10.95, "lon": 106.84, "accuracy_m": 5.0, "coord_source": "gps_filtered"},
        ).status_code
        == 401
    )
    assert (
        client.patch(
            f"/api/v1/batches/{batch_id}/location",
            json={"location_status": "UNLOCATED"},
        ).status_code
        == 401
    )

    # Non-owner user JWT -> 403
    assert (
        client.put(
            f"/api/v1/batches/ESP32_AUTH_B/{epoch}/location-draft",
            json={"lat": 10.95, "lon": 106.84, "accuracy_m": 5.0, "coord_source": "gps_filtered"},
            headers=stranger_headers,
        ).status_code
        == 403
    )
    assert (
        client.patch(
            f"/api/v1/batches/{batch_id}/location",
            json={"location_status": "UNLOCATED"},
            headers=stranger_headers,
        ).status_code
        == 403
    )

    # Valid owner JWT -> 200
    assert client.get("/api/v1/batches", headers=owner_headers).status_code == 200
    assert client.get("/api/v1/batches/unlocated", headers=owner_headers).status_code == 200
    assert (
        client.put(
            f"/api/v1/batches/ESP32_AUTH_B/{epoch}/location-draft",
            json={"lat": 10.95, "lon": 106.84, "accuracy_m": 5.0, "coord_source": "gps_filtered"},
            headers=owner_headers,
        ).status_code
        == 200
    )
    assert (
        client.patch(
            f"/api/v1/batches/{batch_id}/location",
            json={"location_status": "CONFIRMED", "lat": 10.95, "lon": 106.84, "accuracy_m": 5.0, "coord_source": "gps_filtered"},
            headers=owner_headers,
        ).status_code
        == 200
    )


def test_rejected_control_coords_and_draft_never_pin_telemetry_record(client, db_session):
    from app.modules.farms.models import Device

    # 1. Tọa độ accuracy=500m (> 25m) -> bị từ chối, không lưu current_location và không pin TelemetryRecord
    s_acc = client.post(
        "/api/v1/farms/devices/ESP32_REJ_ACC/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "client_has_gps": False,
            "latitude": 10.9501,
            "longitude": 106.8401,
            "location_accuracy_m": 500.0,
            "location_source": "web_gps",
        },
    ).json()
    dev_acc = db_session.query(Device).filter(Device.device_id == "ESP32_REJ_ACC").first()
    assert dev_acc.current_location is None
    for seq in range(1, 11):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(
                device_id="ESP32_REJ_ACC",
                control_epoch=s_acc["control_epoch"],
                sample_seq=seq,
                age_ms=0,
            ),
        )
        assert r.status_code == 201
    db_session.expire_all()
    b_acc = db_session.query(SoilBatch).filter(SoilBatch.id == s_acc["active_batch_id"]).first()
    rec_acc = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == b_acc.telemetry_record_id).first()
    assert b_acc.location_status == "UNLOCATED"
    assert b_acc.lat is None
    assert rec_acc.is_pinned_point is False
    assert rec_acc.latitude is None

    # 2. Nguồn ip_geo -> bị từ chối ngay cả khi accuracy nhỏ, không pin TelemetryRecord
    s_ip = client.post(
        "/api/v1/farms/devices/ESP32_REJ_IP/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "client_has_gps": False,
            "latitude": 10.9502,
            "longitude": 106.8402,
            "location_accuracy_m": 5.0,
            "location_source": "ip_geo",
        },
    ).json()
    dev_ip = db_session.query(Device).filter(Device.device_id == "ESP32_REJ_IP").first()
    assert dev_ip.current_location is None
    for seq in range(1, 11):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(
                device_id="ESP32_REJ_IP",
                control_epoch=s_ip["control_epoch"],
                sample_seq=seq,
                age_ms=0,
            ),
        )
        assert r.status_code == 201
    db_session.expire_all()
    b_ip = db_session.query(SoilBatch).filter(SoilBatch.id == s_ip["active_batch_id"]).first()
    rec_ip = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == b_ip.telemetry_record_id).first()
    assert b_ip.location_status == "UNLOCATED"
    assert rec_ip.is_pinned_point is False
    assert rec_ip.latitude is None

    # 3. client_has_gps=True (dù có gửi kèm lat/lon) + PUT location-draft -> không set current_location & không pin khi READY
    s_gps = client.post(
        "/api/v1/farms/devices/ESP32_REJ_DRF/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "client_has_gps": True,
            "latitude": 10.9503,
            "longitude": 106.8403,
            "location_accuracy_m": 4.0,
            "location_source": "mobile_gps",
        },
    ).json()
    dev_gps = db_session.query(Device).filter(Device.device_id == "ESP32_REJ_DRF").first()
    assert dev_gps.current_location is None
    draft_res = client.put(
        f"/api/v1/batches/ESP32_REJ_DRF/{s_gps['control_epoch']}/location-draft",
        json={"lat": 10.9503, "lon": 106.8403, "accuracy_m": 4.0, "coord_source": "gps_filtered"},
    )
    assert draft_res.status_code == 200
    assert draft_res.json()["location_status"] == "DRAFT"

    for seq in range(1, 11):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(
                device_id="ESP32_REJ_DRF",
                control_epoch=s_gps["control_epoch"],
                sample_seq=seq,
                age_ms=0,
            ),
        )
        assert r.status_code == 201
    db_session.expire_all()
    b_gps = db_session.query(SoilBatch).filter(SoilBatch.id == s_gps["active_batch_id"]).first()
    rec_gps = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == b_gps.telemetry_record_id).first()
    assert b_gps.sample_status == "READY"
    assert b_gps.location_status == "DRAFT"
    assert rec_gps.is_pinned_point is False
    assert rec_gps.latitude is None


def test_continuous_retry_sample_seq_10_does_not_create_empty_batch_1_and_preserves_inheritance(
    client, db_session
):
    start = client.post(
        "/api/v1/farms/devices/ESP32_CONT_RETRY/control",
        json={"action": "start_continuous", "client_has_gps": True},
    ).json()
    epoch = start["control_epoch"]
    batch0_id = start["active_batch_id"]

    # Gửi đủ 10 mẫu chốt batch_seq=0
    for seq in range(1, 11):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_CONT_RETRY", control_epoch=epoch, sample_seq=seq, age_ms=0),
        )
        assert r.status_code == 201
        if seq == 10:
            assert r.json()["batch_status"] == "READY"
            assert r.json()["batch_seq"] == 0

    assert (
        db_session.query(SoilBatch)
        .filter(SoilBatch.device_id == "ESP32_CONT_RETRY", SoilBatch.control_epoch == epoch)
        .count()
        == 1
    )

    # ESP32 retry sample_seq=10 ngay sau khi batch_seq=0 READY -> duplicate, TUYỆT ĐỐI không tạo batch_seq=1 rỗng
    retry10 = client.post(
        "/api/v1/telemetry/raw",
        json=_valid_raw(device_id="ESP32_CONT_RETRY", control_epoch=epoch, sample_seq=10, age_ms=500),
    )
    assert retry10.status_code == 200
    rbody = retry10.json()
    assert rbody["status"] == "duplicate"
    assert rbody["accepted_seq"] == 10
    assert rbody["batch_seq"] == 0
    assert rbody["batch_status"] == "READY"
    assert rbody["raw_count"] == 10

    db_session.expire_all()
    batches_after_retry = (
        db_session.query(SoilBatch)
        .filter(SoilBatch.device_id == "ESP32_CONT_RETRY", SoilBatch.control_epoch == epoch)
        .all()
    )
    assert len(batches_after_retry) == 1

    # Xác nhận vị trí cho batch_seq=0
    confirm = client.patch(
        f"/api/v1/batches/{batch0_id}/location",
        json={
            "location_status": "CONFIRMED",
            "lat": 10.9511,
            "lon": 106.8411,
            "accuracy_m": 3.5,
            "coord_source": "gps_filtered",
        },
    )
    assert confirm.status_code == 200

    # Gửi sample_seq=11 -> lúc này mới tạo batch_seq=1 và kế thừa đúng CONFIRMED từ batch_seq=0
    r11 = client.post(
        "/api/v1/telemetry/raw",
        json=_valid_raw(device_id="ESP32_CONT_RETRY", control_epoch=epoch, sample_seq=11, age_ms=0),
    )
    assert r11.status_code == 201
    assert r11.json()["batch_seq"] == 1
    batch1_id = r11.json()["batch_id"]

    db_session.expire_all()
    b1 = db_session.query(SoilBatch).filter(SoilBatch.id == batch1_id).first()
    assert b1.batch_seq == 1
    assert b1.location_status == "CONFIRMED"
    assert b1.lat == pytest.approx(10.9511)
    assert b1.lon == pytest.approx(106.8411)
    assert b1.coord_source == "gps_filtered"

