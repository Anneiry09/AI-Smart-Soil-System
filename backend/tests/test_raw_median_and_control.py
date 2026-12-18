import io

from openpyxl import load_workbook
import pytest

from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _setup_raw_owner_and_devices(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    db_session = request.getfixturevalue("db_session")
    owner, headers = create_auth_user(
        db_session, email="raw.owner@smartsoil.vn", role="ADMIN"
    )
    seed_devices_for_user(
        db_session,
        owner,
        "ESP32_RAW_01",
        "ESP32_ENV_01",
        "ESP32_DEL_01",
        "ESP32_CONT_01",
        "ESP32_BATCH15",
        "ESP32_EXP_01",
    )
    client.headers.update(headers)


def _valid_raw(device_id="ESP32_RAW_01", moisture=55.0, temp=27.5, ec=800.0, ph=6.5, n=40.0, p=25.0, k=60.0):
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


def test_control_defaults_to_off_and_ignores_paused_raw_packets(client, db_session):
    # 1. Thiết bị mới mặc định TẮT (an toàn khi mới cắm nguồn)
    ctrl = client.get("/api/v1/farms/devices/ESP32_RAW_01/control")
    assert ctrl.status_code == 200
    body = ctrl.json()
    assert body["is_measuring"] is False
    assert body["mode"] == "OFF"

    dash_ctrl = client.get("/api/v1/farms/devices/ESP32_RAW_01/control?heartbeat=false")
    assert dash_ctrl.status_code == 200
    assert dash_ctrl.json()["is_online"] is True  # heartbeat=true trước đó đã cập nhật last_seen_at

    # 2. Gửi mẫu thô khi đang TẮT -> ignored_paused, không ghi DB
    r = client.post("/api/v1/telemetry/raw", json=_valid_raw())
    assert r.status_code == 200
    res = r.json()
    assert res["status"] == "ignored_paused"
    assert res["should_measure"] is False
    assert res["raw_record_id"] is None
    assert res["median_record_id"] is None

    assert db_session.query(RawTelemetryRecord).count() == 0
    assert db_session.query(TelemetryRecord).count() == 0


def test_single_batch_10_valid_samples_creates_median_with_id_range_and_auto_stops(client):
    start = client.post(
        "/api/v1/farms/devices/ESP32_RAW_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    assert start.status_code == 200
    assert start.json()["is_measuring"] is True
    assert start.json()["mode"] == "SINGLE_BATCH"
    assert start.json()["target_sample_count"] == 10

    raw_ids = []
    # 9 mẫu đầu ổn định + 1 mẫu có độ ẩm gai 95% để kiểm chứng lọc trung vị
    moistures = [50.0, 51.0, 52.0, 52.0, 53.0, 54.0, 55.0, 56.0, 57.0, 95.0]
    last_res = None
    for idx, m in enumerate(moistures, start=1):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(moisture=m))
        assert r.status_code == 201
        data = r.json()
        raw_ids.append(data["raw_record_id"])
        last_res = data
        if idx < 10:
            assert data["should_measure"] is True
            assert data["median_record_id"] is None
            assert data["batch_progress"] == idx
        else:
            # Mẫu thứ 10 -> tự tính trung vị & tự tắt ESP32!
            assert data["should_measure"] is False
            assert data["median_record_id"] is not None
            assert data["raw_start_id"] == raw_ids[0]
            assert data["raw_end_id"] == raw_ids[9]

    # Kiểm tra bảng lịch sử trung vị
    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_RAW_01&limit=10").json()
    assert len(hist) == 1
    assert hist[0]["id"] == last_res["median_record_id"]
    assert hist[0]["raw_start_id"] == raw_ids[0]
    assert hist[0]["raw_end_id"] == raw_ids[9]
    assert hist[0]["sample_count"] == 10
    # Median of [50,51,52,52,53,54,55,56,57,95] = (53 + 54) / 2 = 53.5
    assert hist[0]["moisture"] == 53.5

    # Kiểm tra bảng thô đều trỏ tới median_record_id
    raw_hist = client.get("/api/v1/telemetry/raw/history?device_id=ESP32_RAW_01&limit=20").json()
    assert len(raw_hist) == 10
    assert all(item["median_record_id"] == last_res["median_record_id"] for item in raw_hist)

    # Kiểm tra thiết bị đã tự tắt
    ctrl = client.get("/api/v1/farms/devices/ESP32_RAW_01/control?heartbeat=false").json()
    assert ctrl["is_measuring"] is False
    assert ctrl["mode"] == "OFF"


def test_stop_mid_batch_isolates_epoch_no_cross_environment_mixing(client):
    # Lượt 1: bật liên tục, gửi 4 mẫu đất khô (20%) rồi bấm TẮT
    client.post("/api/v1/farms/devices/ESP32_RAW_01/control", json={"action": "start_continuous"})
    run1_ids = []
    for _ in range(4):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(moisture=20.0))
        assert r.status_code == 201
        run1_ids.append(r.json()["raw_record_id"])

    stop_res = client.post("/api/v1/farms/devices/ESP32_RAW_01/control", json={"action": "stop"})
    assert stop_res.status_code == 200
    assert stop_res.json()["is_measuring"] is False

    # Lượt 2: chuyển sang môi trường đất ẩm (70%), đo 1 lô 10 mẫu
    client.post(
        "/api/v1/farms/devices/ESP32_RAW_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    run2_ids = []
    for _ in range(10):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(moisture=70.0))
        assert r.status_code == 201
        run2_ids.append(r.json()["raw_record_id"])

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_RAW_01").json()
    assert len(hist) == 1
    assert hist[0]["moisture"] == 70.0
    assert hist[0]["raw_start_id"] == run2_ids[0]
    assert hist[0]["raw_end_id"] == run2_ids[-1]

    # 4 mẫu dở dang của lượt 1 không bị trộn vào lượt 2
    raw_hist = client.get("/api/v1/telemetry/raw/history?device_id=ESP32_RAW_01&limit=20").json()
    run1_rows = [row for row in raw_hist if row["id"] in run1_ids]
    assert len(run1_rows) == 4
    assert all(row["median_record_id"] is None for row in run1_rows)


def test_hardware_error_spike_saved_in_raw_but_excluded_from_median_and_counter(client):
    client.post(
        "/api/v1/farms/devices/ESP32_RAW_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )

    # Xen 2 mẫu lỗi phần cứng RS485 (-40°C, pH 14, EC 20000) vào giữa 10 mẫu hợp lệ
    for i in range(5):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(moisture=60.0))
        assert r.status_code == 201
        assert r.json()["batch_progress"] == i + 1

    for _ in range(2):
        fault = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(moisture=100.0, temp=-40.0, ec=20000.0, ph=14.0),
        )
        assert fault.status_code == 201
        assert fault.json()["data_quality"] == "HARDWARE_ERROR"
        assert fault.json()["batch_progress"] == 5  # Không tăng bộ đếm
        assert fault.json()["should_measure"] is True

    for i in range(5):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(moisture=60.0))
        assert r.status_code == 201
        if i == 4:
            assert r.json()["median_record_id"] is not None
            assert r.json()["should_measure"] is False

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_RAW_01").json()
    assert len(hist) == 1
    assert hist[0]["moisture"] == 60.0
    assert hist[0]["temperature"] == 27.5

    raw_hist = client.get("/api/v1/telemetry/raw/history?device_id=ESP32_RAW_01&limit=20").json()
    assert len(raw_hist) == 12
    fault_rows = [row for row in raw_hist if row["data_quality"] == "HARDWARE_ERROR"]
    assert len(fault_rows) == 2
    assert all(row["median_record_id"] is None for row in fault_rows)


def test_non_field_batch_creates_valid_median_without_ai_or_clean_csv(client, db_session):
    # Tạo phiên đo thử nghiệm nước chanh (water_acid -> is_field_soil=False, data_quality=VALID)
    sess = client.post(
        "/api/v1/sessions/start",
        json={
            "device_id": "ESP32_RAW_01",
            "session_name": "Test nuoc chanh",
            "environment_type": "water_acid",
        },
    )
    assert sess.status_code == 201
    assert sess.json()["is_field_soil"] is False

    client.post(
        "/api/v1/farms/devices/ESP32_RAW_01/control",
        json={"action": "start_batch", "target_sample_count": 10},
    )
    for _ in range(10):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(moisture=99.0, temp=28.0, ec=900.0, ph=2.8),
        )
        assert r.status_code == 201
        assert r.json()["data_quality"] == "VALID"
        assert r.json()["is_field_soil"] is False

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_RAW_01").json()
    assert len(hist) == 1
    assert hist[0]["data_quality"] == "VALID"
    assert hist[0]["is_field_soil"] is False
    assert hist[0]["ph"] == 2.8
    assert hist[0]["raw_start_id"] is not None
    assert hist[0]["raw_end_id"] is not None

    # Không sinh AIEvaluation cho mẫu không phải đất thực địa
    assert db_session.query(AIEvaluation).count() == 0

    # Không lọt vào CSV sạch cho AI (cả clean_only=true lẫn field_only=true)
    clean_csv = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_RAW_01&clean_only=true")
    assert clean_csv.status_code == 200
    assert len(clean_csv.text.strip().splitlines()) == 1  # Chỉ có header

    field_csv = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_RAW_01&field_only=true")
    assert field_csv.status_code == 200
    assert len(field_csv.text.strip().splitlines()) == 1

    # Nhưng xuất CSV thô có đủ 10 dòng + header
    raw_csv = client.get("/api/v1/telemetry/raw/export-csv?device_id=ESP32_RAW_01")
    assert raw_csv.status_code == 200
    assert len(raw_csv.text.strip().splitlines()) == 11


def test_web_dashboard_contains_esp32_control_and_dual_columns(client):
    html = client.get("/").text
    tel_js = client.get("/static/js/telemetry.js").text
    assert 'id="live-status-bar"' in html
    assert 'id="esp32-control-card"' not in html
    assert 'id="esp32-env-type"' not in html
    assert 'id="esp32-env-label"' not in html
    assert '/api/v1/telemetry/export-xlsx' in html
    assert '/api/v1/telemetry/raw/export-xlsx' in html
    assert "deleteRawBulk('unconsumed')" in html
    assert "deleteRawBulk('all')" in html
    assert 'id="raw-logs-tbody"' in html
    assert 'id="logs-tbody"' in html
    assert "sendEsp32Control(" not in html
    assert "/api/v1/farms/devices/${encodeURIComponent(" in tel_js
    assert "/control?heartbeat=false" in tel_js
    assert "/api/v1/telemetry/raw/history" in tel_js
    assert "deleteRawRecord" in tel_js
    assert "environment_label" in tel_js
    assert "raw_start_id" in tel_js
    assert "raw_end_id" in tel_js


def test_environment_label_stamps_both_raw_and_median_and_exports_xlsx(client):
    # Đặt môi trường nước chanh + tên tự do ngay trong lệnh start_batch
    start = client.post(
        "/api/v1/farms/devices/ESP32_ENV_01/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "environment_type": "water_acid",
            "environment_label": "Nước chanh pha 1:2",
        },
    )
    assert start.status_code == 200
    assert start.json()["current_environment_type"] == "water_acid"
    assert start.json()["current_environment_label"] == "Nước chanh pha 1:2"
    assert start.json()["is_field_soil"] is False

    for _ in range(10):
        r = client.post(
            "/api/v1/telemetry/raw",
            json=_valid_raw(device_id="ESP32_ENV_01", moisture=98.0, ec=750.0, ph=2.6),
        )
        assert r.status_code == 201
        assert r.json()["environment_label"] == "Nước chanh pha 1:2"
        assert r.json()["data_quality"] == "VALID"
        assert r.json()["is_field_soil"] is False

    # Kiểm tra cột Trung vị & cột Thô đều gắn đúng environment_label và is_field_soil
    med = client.get("/api/v1/telemetry/history?device_id=ESP32_ENV_01").json()
    assert len(med) == 1
    assert med[0]["environment_label"] == "Nước chanh pha 1:2"
    assert med[0]["data_quality"] == "VALID"
    assert med[0]["is_field_soil"] is False

    raws = client.get("/api/v1/telemetry/raw/history?device_id=ESP32_ENV_01&limit=20").json()
    assert len(raws) == 10
    assert all(row["environment_label"] == "Nước chanh pha 1:2" for row in raws)

    # Kiểm tra xuất Excel 2 sheet (/export-xlsx)
    xlsx_res = client.get("/api/v1/telemetry/export-xlsx?device_id=ESP32_ENV_01")
    assert xlsx_res.status_code == 200
    assert "spreadsheetml" in xlsx_res.headers["content-type"]
    wb = load_workbook(io.BytesIO(xlsx_res.content))
    assert wb.sheetnames == ["Du_lieu_trung_vi", "Du_lieu_tho"]
    assert wb["Du_lieu_trung_vi"].max_row == 2  # header + 1 median row
    assert wb["Du_lieu_trung_vi"].cell(row=1, column=15).value == "Đất thực địa (AI)"
    assert wb["Du_lieu_trung_vi"].cell(row=2, column=3).value == "Nước chanh pha 1:2"
    assert wb["Du_lieu_trung_vi"].cell(row=2, column=15).value is False
    assert wb["Du_lieu_tho"].max_row == 11  # header + 10 raw rows
    assert wb["Du_lieu_tho"].cell(row=2, column=3).value == "Nước chanh pha 1:2"

    # Kiểm tra xuất Excel riêng cột thô (/raw/export-xlsx)
    raw_xlsx = client.get("/api/v1/telemetry/raw/export-xlsx?device_id=ESP32_ENV_01")
    assert raw_xlsx.status_code == 200
    wb_raw = load_workbook(io.BytesIO(raw_xlsx.content))
    assert wb_raw.sheetnames == ["Du_lieu_tho"]
    assert wb_raw["Du_lieu_tho"].max_row == 11


def test_delete_raw_single_unconsumed_and_all_preserves_median(client):
    # 1. Tạo 1 lô hoàn chỉnh 10 mẫu -> sinh 1 bản ghi Trung vị
    client.post(
        "/api/v1/farms/devices/ESP32_DEL_01/control",
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "environment_type": "field_production",
            "environment_label": "Đất chậu A",
        },
    )
    batch1_raw_ids = []
    for _ in range(10):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(device_id="ESP32_DEL_01"))
        batch1_raw_ids.append(r.json()["raw_record_id"])

    # 2. Mở lượt đo liên tục, gửi 3 mẫu dở dang
    client.post("/api/v1/farms/devices/ESP32_DEL_01/control", json={"action": "start_continuous"})
    pending_ids = []
    for _ in range(3):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(device_id="ESP32_DEL_01"))
        pending_ids.append(r.json()["raw_record_id"])

    # 3. Xóa 1 dòng thô đang gom dở -> collected_in_batch giảm từ 3 xuống 2
    del_one = client.delete(f"/api/v1/telemetry/raw/{pending_ids[0]}")
    assert del_one.status_code == 200
    assert del_one.json()["deleted_count"] == 1
    assert del_one.json()["remaining_in_batch"] == 2

    # 4. Xóa các mẫu đang gom dở (scope=unconsumed) -> còn lại đúng 10 dòng đã chốt
    del_unconsumed = client.delete("/api/v1/telemetry/raw?device_id=ESP32_DEL_01&scope=unconsumed")
    assert del_unconsumed.status_code == 200
    assert del_unconsumed.json()["deleted_count"] == 2
    assert del_unconsumed.json()["remaining_in_batch"] == 0

    # 5. Xóa 1 dòng thô đã chốt trung vị -> vẫn GIỮ NGUYÊN bản ghi trung vị!
    del_consumed = client.delete(f"/api/v1/telemetry/raw/{batch1_raw_ids[0]}")
    assert del_consumed.status_code == 200
    assert len(client.get("/api/v1/telemetry/history?device_id=ESP32_DEL_01").json()) == 1

    # 6. Xóa toàn bộ cột thô (scope=all) -> cột thô rỗng nhưng bản ghi Trung vị vẫn còn nguyên
    del_all = client.delete("/api/v1/telemetry/raw?device_id=ESP32_DEL_01&scope=all")
    assert del_all.status_code == 200
    assert del_all.json()["deleted_count"] == 9
    assert len(client.get("/api/v1/telemetry/raw/history?device_id=ESP32_DEL_01").json()) == 0
    assert len(client.get("/api/v1/telemetry/history?device_id=ESP32_DEL_01").json()) == 1


def test_raw_sample_seq_idempotency_and_continuous_batch_counter(client, db_session):
    # 1. Start CONTINUOUS mode
    start = client.post(
        "/api/v1/farms/devices/ESP32_CONT_01/control",
        json={
            "action": "start_continuous",
            "is_field_soil": True,
            "environment_label": "Gốc sầu riêng bệnh vàng lá",
        },
    )
    assert start.status_code == 200
    assert start.json()["is_field_soil"] is True
    assert start.json()["current_environment_label"] == "Gốc sầu riêng bệnh vàng lá"

    # 2. Send sample_seq=1 twice -> first 201 recorded, second 200 duplicate without double insert/count
    p1 = {**_valid_raw(device_id="ESP32_CONT_01", moisture=52.0), "sample_seq": 1}
    r1 = client.post("/api/v1/telemetry/raw", json=p1)
    assert r1.status_code == 201
    assert r1.json()["status"] == "recorded"
    assert r1.json()["batch_progress"] == 1

    r1_dup = client.post("/api/v1/telemetry/raw", json=p1)
    assert r1_dup.status_code == 200
    dup_body = r1_dup.json()
    assert dup_body["status"] == "duplicate"
    assert dup_body["raw_record_id"] == r1.json()["raw_record_id"]
    assert dup_body["batch_progress"] == 1
    assert dup_body["is_field_soil"] is True

    assert db_session.query(RawTelemetryRecord).filter(RawTelemetryRecord.device_id == "ESP32_CONT_01").count() == 1

    # 3. Send samples 2..12 -> sample 10 emits 1 median, after 12 samples collected_in_batch == 2 (NOT 12!)
    for seq in range(2, 13):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={**_valid_raw(device_id="ESP32_CONT_01", moisture=52.0), "sample_seq": seq},
        )
        assert r.status_code == 201
        if seq == 10:
            assert r.json()["median_record_id"] is not None
            assert r.json()["batch_progress"] == 10
        elif seq == 11:
            assert r.json()["median_record_id"] is None
            assert r.json()["batch_progress"] == 1
        elif seq == 12:
            assert r.json()["median_record_id"] is None
            assert r.json()["batch_progress"] == 2

    ctrl = client.get("/api/v1/farms/devices/ESP32_CONT_01/control?heartbeat=false").json()
    assert ctrl["mode"] == "CONTINUOUS"
    assert ctrl["collected_in_batch"] == 2

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_CONT_01").json()
    assert len(hist) == 1
    assert hist[0]["environment_label"] == "Gốc sầu riêng bệnh vàng lá"
    assert hist[0]["is_field_soil"] is True
    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_CONT_01").count() == 1


def test_single_batch_15_samples_flushes_10_then_5_with_zero_unconsumed_and_auto_stops(client, db_session):
    start = client.post(
        "/api/v1/farms/devices/ESP32_BATCH15/control",
        json={"action": "start_batch", "target_sample_count": 15},
    )
    assert start.status_code == 200
    assert start.json()["mode"] == "SINGLE_BATCH"
    assert start.json()["target_sample_count"] == 15

    median_ids = []
    for idx in range(1, 16):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={**_valid_raw(device_id="ESP32_BATCH15", moisture=50.0 + idx), "sample_seq": idx},
        )
        assert r.status_code == 201
        body = r.json()
        if idx < 10:
            assert body["median_record_id"] is None
            assert body["batch_size"] == 10
            assert body["batch_progress"] == idx
            assert body["should_measure"] is True
        elif idx == 10:
            assert body["median_record_id"] is not None
            median_ids.append(body["median_record_id"])
            assert body["batch_size"] == 10
            assert body["batch_progress"] == 10
            assert body["should_measure"] is True
        elif idx < 15:
            assert body["median_record_id"] is None
            assert body["batch_size"] == 5
            assert body["batch_progress"] == idx - 10
            assert body["should_measure"] is True
        else:
            assert body["median_record_id"] is not None
            median_ids.append(body["median_record_id"])
            assert body["batch_size"] == 5
            assert body["batch_progress"] == 5
            assert body["should_measure"] is False

    assert len(median_ids) == 2

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_BATCH15&limit=10").json()
    assert len(hist) == 2
    sample_counts = sorted(item["sample_count"] for item in hist)
    assert sample_counts == [5, 10]

    unconsumed_count = (
        db_session.query(RawTelemetryRecord)
        .filter(
            RawTelemetryRecord.device_id == "ESP32_BATCH15",
            RawTelemetryRecord.median_record_id.is_(None),
        )
        .count()
    )
    assert unconsumed_count == 0

    ctrl = client.get("/api/v1/farms/devices/ESP32_BATCH15/control?heartbeat=false").json()
    assert ctrl["is_measuring"] is False
    assert ctrl["mode"] == "OFF"
    assert ctrl["collected_in_batch"] == 0


def test_export_csv_and_xlsx_respect_limit_and_time_window(client):
    from datetime import datetime, timedelta, timezone

    base_ts = datetime(2026, 12, 1, 8, 0, 0, tzinfo=timezone.utc)
    for idx in range(5):
        res = client.post(
            "/api/v1/telemetry/",
            json={
                "device_id": "ESP32_EXP_01",
                "moisture": 50.0 + idx,
                "temperature": 27.0,
                "ec": 700.0,
                "ph": 6.5,
                "nitrogen": 40.0,
                "phosphorus": 20.0,
                "potassium": 60.0,
                "sample_count": 10,
                "timestamp": (base_ts + timedelta(hours=idx)).isoformat(),
            },
        )
        assert res.status_code == 201

    # 1. CSV respect limit=2
    csv_lim = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_EXP_01&limit=2")
    assert csv_lim.status_code == 200
    lines = csv_lim.text.strip().splitlines()
    assert len(lines) == 3  # 1 header + 2 rows

    # 2. CSV respect start_at & end_at (hours 1..3 => 3 rows)
    start_q = (base_ts + timedelta(hours=1)).isoformat()
    end_q = (base_ts + timedelta(hours=3)).isoformat()
    csv_win = client.get(
        "/api/v1/telemetry/export-csv",
        params={"device_id": "ESP32_EXP_01", "start_at": start_q, "end_at": end_q},
    )
    assert csv_win.status_code == 200
    win_lines = csv_win.text.strip().splitlines()
    assert len(win_lines) == 4  # 1 header + 3 rows

    # 3. XLSX respect limit=2 & time window and produce valid openpyxl workbook
    xlsx_lim = client.get("/api/v1/telemetry/export-xlsx?device_id=ESP32_EXP_01&limit=2")
    assert xlsx_lim.status_code == 200
    wb_lim = load_workbook(io.BytesIO(xlsx_lim.content))
    assert wb_lim.sheetnames == ["Du_lieu_trung_vi", "Du_lieu_tho"]
    assert wb_lim["Du_lieu_trung_vi"].max_row == 3  # 1 header + 2 rows

    xlsx_win = client.get(
        "/api/v1/telemetry/export-xlsx",
        params={"device_id": "ESP32_EXP_01", "start_at": start_q, "end_at": end_q},
    )
    assert xlsx_win.status_code == 200
    wb_win = load_workbook(io.BytesIO(xlsx_win.content))
    assert wb_win["Du_lieu_trung_vi"].max_row == 4  # 1 header + 3 rows

    # 4. Raw export CSV & XLSX respect limit
    client.post("/api/v1/farms/devices/ESP32_EXP_01/control", json={"action": "start_continuous"})
    for idx in range(4):
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw(device_id="ESP32_EXP_01", moisture=55.0 + idx))
        assert r.status_code == 201

    raw_csv_lim = client.get("/api/v1/telemetry/raw/export-csv?device_id=ESP32_EXP_01&limit=2")
    assert raw_csv_lim.status_code == 200
    assert len(raw_csv_lim.text.strip().splitlines()) == 3

    raw_xlsx_lim = client.get("/api/v1/telemetry/raw/export-xlsx?device_id=ESP32_EXP_01&limit=2")
    assert raw_xlsx_lim.status_code == 200
    wb_raw = load_workbook(io.BytesIO(raw_xlsx_lim.content))
    assert wb_raw.sheetnames == ["Du_lieu_tho"]
    assert wb_raw["Du_lieu_tho"].max_row == 3
