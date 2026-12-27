import pytest

from app.modules.soil_ai.models import AIEvaluation
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _setup_ai_owner_and_devices(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    db_session = request.getfixturevalue("db_session")
    admin, headers = create_auth_user(
        db_session,
        email="ai.tester@smartsoil.vn",
        role="ADMIN",
        full_name="AI Lab Admin",
    )
    seed_devices_for_user(
        db_session,
        admin,
        "ESP32_AI_PERSIST",
        "ESP32_WATER_ONLY",
        "ESP32_AI_GUARD",
        "ESP32_AI_WEATHER_SKIP",
    )
    client.headers.update(headers)


def test_valid_ingest_persists_ai_evaluation_in_background_and_get_is_readonly(client, db_session):
    res = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_AI_PERSIST",
        "moisture": 55.0, "temperature": 27.5, "ec": 750.0, "ph": 6.6,
        "nitrogen": 115.0, "phosphorus": 45.0, "potassium": 160.0,
    })
    assert res.status_code == 201
    assert res.json()["data_quality"] == "VALID"

    # BackgroundTasks của FastAPI chạy xong trước khi TestClient.post trả về
    evals = db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_AI_PERSIST").all()
    assert len(evals) == 1
    eval_row = evals[0]
    eval_id = eval_row.id
    assert eval_row.model_a_version is not None
    assert isinstance(eval_row.shap_explanation, list) and len(eval_row.shap_explanation) > 0
    assert isinstance(eval_row.recommended_crops, list) and len(eval_row.recommended_crops) > 0

    # Gọi GET /recommendations nhiều lần không tạo thêm bản ghi DB
    r1 = client.get("/api/v1/recommendations/ESP32_AI_PERSIST")
    r2 = client.get("/api/v1/recommendations/ESP32_AI_PERSIST")
    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json()["evaluation_id"] == eval_id
    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_AI_PERSIST").count() == 1

    hist = client.get("/api/v1/recommendations/ESP32_AI_PERSIST/history")
    assert hist.status_code == 200
    assert len(hist.json()) == 1


def test_non_field_telemetry_does_not_persist_ai_evaluation(client, db_session):
    client.post("/api/v1/sessions/start", json={
        "device_id": "ESP32_WATER_ONLY",
        "session_name": "Test nuoc",
        "environment_type": "water_tap",
    })
    res = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_WATER_ONLY",
        "moisture": 100.0, "temperature": 26.0, "ec": 180.0, "ph": 7.0,
        "nitrogen": 5.0, "phosphorus": 5.0, "potassium": 5.0,
    })
    assert res.status_code == 201
    assert res.json()["data_quality"] == "VALID"
    assert res.json()["is_field_soil"] is False

    count = db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_WATER_ONLY").count()
    assert count == 0


def test_freeform_field_soil_triggers_ai_and_non_field_never_pollutes_median(client, db_session):
    from app.modules.recommendations.service import compute_ai_evaluation_for_device

    # 1. Free-form custom label with is_field_soil=True -> VALID, is_field_soil=True, triggers AI
    for _ in range(2):
        r_field = client.post("/api/v1/telemetry/", json={
            "device_id": "ESP32_AI_GUARD",
            "moisture": 55.0, "temperature": 27.5, "ec": 750.0, "ph": 6.5,
            "nitrogen": 100.0, "phosphorus": 40.0, "potassium": 150.0,
            "environment_label": "Gốc sầu riêng bệnh vàng lá",
            "is_field_soil": True,
        })
        assert r_field.status_code == 201
        assert r_field.json()["data_quality"] == "VALID"
        assert r_field.json()["is_field_soil"] is True

    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_AI_GUARD").count() == 2

    # 2. Flood with 12 non-field samples (explicit is_field_soil=False + legacy soil_dry & water_acid)
    for i in range(6):
        r_custom = client.post("/api/v1/telemetry/", json={
            "device_id": "ESP32_AI_GUARD",
            "moisture": 99.0, "temperature": 26.0, "ec": 120.0, "ph": 2.5,
            "nitrogen": 1.0, "phosphorus": 1.0, "potassium": 1.0,
            "environment_label": "Nước máy test",
            "is_field_soil": False,
        })
        assert r_custom.status_code == 201
        assert r_custom.json()["data_quality"] == "VALID"
        assert r_custom.json()["is_field_soil"] is False

    for env_type in ("soil_dry", "water_acid"):
        s = client.post("/api/v1/sessions/start", json={
            "device_id": "ESP32_AI_GUARD",
            "session_name": f"Legacy {env_type}",
            "environment_type": env_type,
        })
        assert s.status_code == 201
        assert s.json()["is_field_soil"] is False
        for _ in range(3):
            r_leg = client.post("/api/v1/telemetry/", json={
                "device_id": "ESP32_AI_GUARD",
                "moisture": 98.0, "temperature": 25.0, "ec": 150.0, "ph": 2.8,
                "nitrogen": 2.0, "phosphorus": 2.0, "potassium": 2.0,
            })
            assert r_leg.status_code == 201
            assert r_leg.json()["data_quality"] == "VALID"
            assert r_leg.json()["is_field_soil"] is False

    # Still exactly 2 AI evaluations (0 added for the 12 non-field records)
    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_AI_GUARD").count() == 2

    # compute_ai_evaluation_for_device must filter BEFORE limit(10) so the 12 newer non-field rows
    # neither enter nor crowd out the latest valid field-soil record!
    computed = compute_ai_evaluation_for_device(db_session, "ESP32_AI_GUARD")
    assert computed is not None
    assert computed["sample_count"] == 1
    assert computed["telemetry"]["ph"] == 6.5
    assert computed["telemetry"]["moisture"] == 55.0


def test_care_actions_log_linked_to_zone_and_evaluation(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Care", "latitude": 10.95, "longitude": 106.84}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo 1", "crop_type": "durian"}).json()

    ca_res = client.post("/api/v1/recommendations/care-actions", json={
        "zone_id": zone["id"],
        "action_type": "LIMING",
        "dosage_note": "Bon 20kg voi bot/1000m2",
        "performed_by": "An",
    })
    assert ca_res.status_code == 201
    assert ca_res.json()["action_type"] == "LIMING"

    list_res = client.get(f"/api/v1/recommendations/care-actions/{zone['id']}")
    assert list_res.status_code == 200
    assert len(list_res.json()) == 1


def test_get_recommendations_with_snapshot_does_not_call_weather(client, db_session, monkeypatch):
    res = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_AI_WEATHER_SKIP",
        "moisture": 55.0, "temperature": 27.5, "ec": 750.0, "ph": 6.6,
        "nitrogen": 115.0, "phosphorus": 45.0, "potassium": 160.0,
    })
    assert res.status_code == 201
    eval_row = db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_AI_WEATHER_SKIP").first()
    assert eval_row is not None
    assert eval_row.payload_snapshot and "weather" in eval_row.payload_snapshot

    def _fail_weather(*args, **kwargs):
        raise AssertionError("get_weather_by_coords must not be called when snapshot already contains weather")

    monkeypatch.setattr("app.modules.recommendations.router.get_weather_by_coords", _fail_weather)

    r = client.get("/api/v1/recommendations/ESP32_AI_WEATHER_SKIP")
    assert r.status_code == 200
    body = r.json()
    assert body["evaluation_id"] == eval_row.id
    assert body["weather"] == eval_row.payload_snapshot["weather"]


def test_weather_service_caches_fallback_on_failure(monkeypatch):
    from app.modules.soil_ai import weather_service

    assert getattr(weather_service, "FALLBACK_CACHE_TTL_SECONDS", None) == 120
    weather_service._weather_cache.clear()
    calls = {"count": 0}

    def _fail_urlopen(*args, **kwargs):
        calls["count"] += 1
        raise OSError("network unreachable")

    monkeypatch.setattr(weather_service.urllib.request, "urlopen", _fail_urlopen)
    try:
        first = weather_service.get_weather_by_coords(10.823, 106.629)
        second = weather_service.get_weather_by_coords(10.823, 106.629)

        assert first["source"] == "fallback"
        assert second["source"] == "fallback"
        assert calls["count"] == 1
    finally:
        weather_service._weather_cache.clear()


def test_latest_measurement_not_polluted_by_older_100_pct_records(client, db_session):
    """Đo mới 19% sau nhiều lần đo cũ 100% phải chấm AI theo đúng 19%, không bị trung vị cũ kéo lên 100%."""
    for _ in range(4):
        r_old = client.post("/api/v1/telemetry/", json={
            "device_id": "ESP32_AI_PERSIST",
            "moisture": 100.0, "temperature": 28.0, "ec": 120.0, "ph": 5.9,
            "nitrogen": 10.0, "phosphorus": 10.0, "potassium": 10.0,
        })
        assert r_old.status_code == 201

    r_new = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_AI_PERSIST",
        "moisture": 19.0, "temperature": 30.5, "ec": 120.0, "ph": 5.9,
        "nitrogen": 15.0, "phosphorus": 12.0, "potassium": 40.0,
    })
    assert r_new.status_code == 201

    rec = client.get("/api/v1/recommendations/ESP32_AI_PERSIST")
    assert rec.status_code == 200
    body = rec.json()
    assert body["telemetry"]["moisture"] == 19.0
    pillars = body["ai_evaluation"]["pillars"]
    phys = next(p for p in pillars if p["key"] == "physical")
    assert "19" in phys["value_text"]
    assert "100.0%" not in phys["value_text"]


def test_delete_zone_enforces_owner_and_preserves_telemetry_history(client, db_session):
    from app.modules.telemetry.models import TelemetryRecord

    zone_res = client.post("/api/v1/farms/zones/quick", json={
        "name": "Lô sắp xóa",
        "crop_type": "durian",
        "soil_type": "red_basalt",
    })
    assert zone_res.status_code == 201
    zone_id = zone_res.json()["id"]

    # Gắn 1 bản ghi đo vào lô
    t_res = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_AI_PERSIST",
        "moisture": 35.0, "temperature": 26.0, "ec": 500.0, "ph": 6.2,
    })
    assert t_res.status_code == 201
    rec_id = t_res.json()["record_id"]
    rec_row = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == rec_id).first()
    rec_row.zone_id = zone_id
    db_session.commit()

    # Tài khoản khác bị chặn 403
    _, other_headers = create_auth_user(db_session, email="other.delzone@smartsoil.vn")
    r_forbid = client.delete(f"/api/v1/farms/zones/{zone_id}", headers=other_headers)
    assert r_forbid.status_code == 403

    # Chính chủ xóa thành công -> lô biến mất, bản ghi đo vẫn còn với zone_id=None
    r_del = client.delete(f"/api/v1/farms/zones/{zone_id}")
    assert r_del.status_code == 200
    assert r_del.json()["status"] == "deleted"

    db_session.expire_all()
    kept_rec = db_session.query(TelemetryRecord).filter(TelemetryRecord.id == rec_id).first()
    assert kept_rec is not None
    assert kept_rec.zone_id is None

