from app.modules.soil_ai.models import AIEvaluation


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
    eval_id = evals[0].id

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


def test_non_valid_telemetry_does_not_persist_ai_evaluation(client, db_session):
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
    assert res.json()["data_quality"] == "TEST_ENV"

    count = db_session.query(AIEvaluation).filter(AIEvaluation.device_id == "ESP32_WATER_ONLY").count()
    assert count == 0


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
