from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from main import app


def _make_client():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng, autocommit=False, autoflush=False)

    def _override_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app), Session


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


def test_control_defaults_to_off_and_ignores_paused_raw_packets():
    client, Session = _make_client()
    try:
        # 1. Thiết bị mới mặc định TẮT (an toàn khi mới cắm nguồn)
        ctrl = client.get("/api/v1/farms/devices/ESP32_RAW_01/control")
        assert ctrl.status_code == 200
        body = ctrl.json()
        assert body["is_measuring"] is False
        assert body["mode"] == "OFF"
        assert body["is_online"] is True  # heartbeat=true cập nhật last_seen_at

        # 2. Gửi mẫu thô khi đang TẮT -> ignored_paused, không ghi DB
        r = client.post("/api/v1/telemetry/raw", json=_valid_raw())
        assert r.status_code == 200
        res = r.json()
        assert res["status"] == "ignored_paused"
        assert res["should_measure"] is False
        assert res["raw_record_id"] is None
        assert res["median_record_id"] is None

        with Session() as db:
            assert db.query(RawTelemetryRecord).count() == 0
            assert db.query(TelemetryRecord).count() == 0
    finally:
        app.dependency_overrides.clear()


def test_single_batch_10_valid_samples_creates_median_with_id_range_and_auto_stops():
    client, Session = _make_client()
    try:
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
    finally:
        app.dependency_overrides.clear()


def test_stop_mid_batch_isolates_epoch_no_cross_environment_mixing():
    client, _ = _make_client()
    try:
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
    finally:
        app.dependency_overrides.clear()


def test_hardware_error_spike_saved_in_raw_but_excluded_from_median_and_counter():
    client, _ = _make_client()
    try:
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
    finally:
        app.dependency_overrides.clear()


def test_test_env_batch_creates_test_env_median_without_ai_or_clean_csv():
    client, Session = _make_client()
    try:
        # Tạo phiên đo thử nghiệm nước chanh (water_acid -> TEST_ENV)
        sess = client.post(
            "/api/v1/sessions/start",
            json={
                "device_id": "ESP32_RAW_01",
                "session_name": "Test nuoc chanh",
                "environment_type": "water_acid",
            },
        )
        assert sess.status_code == 201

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

        hist = client.get("/api/v1/telemetry/history?device_id=ESP32_RAW_01").json()
        assert len(hist) == 1
        assert hist[0]["data_quality"] == "TEST_ENV"
        assert hist[0]["ph"] == 2.8
        assert hist[0]["raw_start_id"] is not None
        assert hist[0]["raw_end_id"] is not None

        # Không sinh AIEvaluation cho TEST_ENV
        with Session() as db:
            assert db.query(AIEvaluation).count() == 0

        # Không lọt vào CSV sạch cho AI
        clean_csv = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_RAW_01&clean_only=true")
        assert clean_csv.status_code == 200
        assert len(clean_csv.text.strip().splitlines()) == 1  # Chỉ có header

        # Nhưng xuất CSV thô có đủ 10 dòng + header
        raw_csv = client.get("/api/v1/telemetry/raw/export-csv?device_id=ESP32_RAW_01")
        assert raw_csv.status_code == 200
        assert len(raw_csv.text.strip().splitlines()) == 11
    finally:
        app.dependency_overrides.clear()


def test_web_dashboard_contains_esp32_control_and_dual_columns():
    client, _ = _make_client()
    try:
        html = client.get("/").text
        tel_js = client.get("/static/js/telemetry.js").text
        assert 'id="esp32-control-card"' in html
        assert 'id="raw-logs-tbody"' in html
        assert 'id="logs-tbody"' in html
        assert "sendEsp32Control(" in html
        assert "/api/v1/farms/devices/ESP32_SOIL_01/control" in tel_js
        assert "/api/v1/telemetry/raw/history" in tel_js
        assert "raw_start_id" in tel_js
        assert "raw_end_id" in tel_js
    finally:
        app.dependency_overrides.clear()
