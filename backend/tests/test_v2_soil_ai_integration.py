"""Integration tests for zero-pickle Model 1 (crop-sdm-v1.2) and Model 2 (soil-guard-sqi-v1.1)."""

import pytest

from app.modules.farms.models import Device
from app.modules.soil_ai.models import AIEvaluation
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture()
def auth_client_and_device(client, db_session, monkeypatch):
    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 78.0, "rainfall": 4.0, "source": "mock"},
    )
    user, headers = create_auth_user(
        db_session,
        email="v2.soil.ai@smartsoil.vn",
        role="ADMIN",
        full_name="V2 AI Tester",
    )
    devices = seed_devices_for_user(db_session, user, "ESP32_V2_AI_01")
    dev, _ = devices["ESP32_V2_AI_01"]
    client.headers.update(headers)
    return client, db_session, user, dev


def _make_valid_soil_batch(
    base_moisture: float = 52.0,
    base_temp: float = 25.5,
    base_ec: float = 680.0,
    base_ph: float = 6.2,
    count: int = 10,
):
    """Realistic 10-sample ESP32 batch with mild natural sensor micro-fluctuation."""
    m_offsets = [-0.6, -0.3, 0.0, 0.4, 0.2, -0.2, 0.5, 0.1, -0.4, 0.3]
    t_offsets = [-0.2, -0.1, 0.0, 0.1, 0.2, 0.0, -0.1, 0.1, 0.2, -0.2]
    e_offsets = [-12.0, -5.0, 4.0, 10.0, -8.0, 6.0, 14.0, -4.0, 2.0, -7.0]
    p_offsets = [-0.04, 0.02, 0.0, -0.02, 0.05, 0.01, -0.03, 0.03, -0.01, 0.02]
    return [
        {
            "moisture": round(base_moisture + m_offsets[i % len(m_offsets)], 2),
            "temperature": round(base_temp + t_offsets[i % len(t_offsets)], 2),
            "ec": round(base_ec + e_offsets[i % len(e_offsets)], 2),
            "ph": round(base_ph + p_offsets[i % len(p_offsets)], 3),
        }
        for i in range(count)
    ]


def test_soil_ai_health_reports_zero_pickle_v2_models(client):
    res = client.get("/api/v1/soil-ai/health")
    assert res.status_code == 200
    body = res.json()

    assert body["status"] == "online"
    assert body["model_a_loaded"] is True
    assert body["model_b_loaded"] is True
    assert body["anomaly_iforest_loaded"] is True
    assert body["tree_shap_ready"] is True
    assert body["model_a_classes"] == ["KEM", "TRUNG_BINH", "TOT"]
    assert body["model_b_supported_crops_count"] == 29
    assert body["engine_version"] == "v2"
    assert body["model_a_version"] == "soil-guard-sqi-v1.2"
    assert body["model_b_version"] == "crop-sdm-v2.0"
    assert body["zero_pickle"] is True
    assert body["env_grid_cells"] > 40000


def test_evaluate_endpoint_fuses_gps_soilgrids_pedotransfer_and_29_crop_sdm(auth_client_and_device):
    client, _db, _user, _dev = auth_client_and_device

    # 1. Đà Lạt (Lâm Đồng highland)
    dalat_raw = _make_valid_soil_batch(base_moisture=48.0, base_temp=21.0, base_ec=550.0, base_ph=5.6)
    res_dalat = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 48.0,
            "temperature": 21.0,
            "ec": 550.0,
            "ph": 5.6,
            "nitrogen": 75.0,
            "phosphorus": 32.0,
            "potassium": 110.0,
            "latitude": 11.94,
            "longitude": 108.45,
            "raw_samples": dalat_raw,
        },
    )
    assert res_dalat.status_code == 200
    body_dl = res_dalat.json()

    # 2. ĐBSCL (Bến Tre / Mekong Delta)
    mekong_raw = _make_valid_soil_batch(base_moisture=58.0, base_temp=28.5, base_ec=820.0, base_ph=6.4)
    res_mekong = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 58.0,
            "temperature": 28.5,
            "ec": 820.0,
            "ph": 6.4,
            "nitrogen": 90.0,
            "phosphorus": 38.0,
            "potassium": 135.0,
            "latitude": 10.24,
            "longitude": 106.38,
            "raw_samples": mekong_raw,
        },
    )
    assert res_mekong.status_code == 200
    body_mk = res_mekong.json()

    for body in (body_dl, body_mk):
        assert body["status"] == "SUCCESS"
        assert body["is_hardware_error"] is False
        assert body["model_b_version"] == "crop-sdm-v2.0"
        assert body["soil_health"]["model_version"] == "soil-guard-sqi-v1.2"
        assert 0.0 <= body["soil_health"]["health_score"] <= 100.0
        assert len(body["shap_top_factors"]) > 0

        sg = body["sensor_guard"]
        assert sg["status"] == "VALID_SOIL"
        assert sg["is_valid_soil"] is True
        assert sg["window_size"] == 10
        assert body["anomaly_detection"]["is_anomaly"] is False

        hyd = body["soil_hydraulics"]
        assert hyd["usda_texture"] != "unknown"
        assert isinstance(hyd["usda_texture_vi"], str) and len(hyd["usda_texture_vi"]) > 0
        assert hyd["fc_vol_pct"] > hyd["wp_vol_pct"]
        assert hyd["awc_vol_pct"] > 0.0
        assert 0.0 <= hyd["sqi_score"] <= 100.0
        assert hyd["sqi_tier"] in ("LOW", "MODERATE", "HIGH")
        assert hyd["moisture_status"] in ("DROUGHT_STRESS", "WATER_DEFICIT", "OPTIMAL", "EXCESS_WET")
        assert hyd["env_context"]["source"] == "env_grid_vn_sea"

        crops = body["crop_recommendations"]
        assert len(crops) == 5
        for c in crops:
            # Backwards-compatible v1 keys
            assert "crop_en" in c and "crop_vi" in c
            assert "probability" in c and "confidence_percent" in c
            # Rich v1.2 keys
            assert "crop_id" in c and "suitability_score" in c and "ecological_lift" in c
            assert c["recommendation_tier"] in (
                "HIGH_SUITABILITY",
                "MODERATE_SUITABILITY",
                "LOW_SUITABILITY",
            )
            assert c["risk_tier"] in (
                "perennial_high_capex",
                "staple_mid_cycle",
                "short_cycle_veg",
            )

    # Confirm distinct ecological recommendations between Đà Lạt highland & Mekong Delta
    dl_ids = [c["crop_id"] for c in body_dl["crop_recommendations"]]
    mk_ids = [c["crop_id"] for c in body_mk["crop_recommendations"]]
    assert dl_ids != mk_ids


def test_sensor_guard_detects_10_sample_stuck_and_submerged_batches(auth_client_and_device):
    client, _db, _user, _dev = auth_client_and_device

    # 1. Stuck sensor: 10 identical values across all 4 channels (zero variance)
    stuck_batch = [
        {"moisture": 45.0, "temperature": 27.0, "ec": 600.0, "ph": 6.5}
        for _ in range(10)
    ]
    res_stuck = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 45.0,
            "temperature": 27.0,
            "ec": 600.0,
            "ph": 6.5,
            "nitrogen": 60.0,
            "phosphorus": 25.0,
            "potassium": 90.0,
            "latitude": 10.82,
            "longitude": 106.63,
            "raw_samples": stuck_batch,
        },
    )
    assert res_stuck.status_code == 200
    body_stuck = res_stuck.json()
    assert body_stuck["sensor_guard"]["window_size"] == 10
    assert body_stuck["sensor_guard"]["status"] != "VALID_SOIL"
    assert body_stuck["anomaly_detection"]["is_anomaly"] is True
    assert any(
        "Sensor Guard" in w for w in body_stuck["soil_profile"]["measurement_warnings"]
    )

    # 2. Submerged in water: RS485 moisture rails at 100.0% saturation (tap water EC ~180 uS/cm)
    submerged_batch = [
        {
            "moisture": 100.0,
            "temperature": round(27.0 + (i % 3) * 0.1, 2),
            "ec": round(180.0 + (i % 4) * 2.0, 2),
            "ph": round(7.1 + (i % 2) * 0.02, 2),
        }
        for i in range(10)
    ]
    res_water = client.post(
        "/api/v1/soil-ai/evaluate",
        json={
            "moisture": 100.0,
            "temperature": 27.1,
            "ec": 182.0,
            "ph": 7.11,
            "nitrogen": 5.0,
            "phosphorus": 5.0,
            "potassium": 5.0,
            "latitude": 10.82,
            "longitude": 106.63,
            "raw_samples": submerged_batch,
        },
    )
    assert res_water.status_code == 200
    body_water = res_water.json()
    assert body_water["sensor_guard"]["window_size"] == 10
    assert body_water["sensor_guard"]["status"] != "VALID_SOIL"
    assert body_water["anomaly_detection"]["is_anomaly"] is True


def test_raw_10_sample_ingestion_persists_v2_evaluation_in_postgres(auth_client_and_device):
    client, db_session, _user, dev = auth_client_and_device

    # Attach device to a farm with Đà Lạt GPS coordinates
    farm = client.post(
        "/api/v1/farms/",
        json={"name": "Vuon Da Lat V2", "latitude": 11.94, "longitude": 108.45},
    ).json()
    zone = client.post(
        f"/api/v1/farms/{farm['id']}/zones",
        json={"name": "Lo Arabica", "crop_type": "coffee_arabica"},
    ).json()
    db_dev = db_session.query(Device).filter(Device.device_id == dev.device_id).first()
    db_dev.zone_id = zone["id"]
    db_session.commit()

    # Start a 10-sample single batch
    ctrl = client.post(
        f"/api/v1/farms/devices/{dev.device_id}/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": False},
    )
    assert ctrl.status_code == 200
    epoch = ctrl.json()["control_epoch"]

    # Send 10 realistic valid raw samples via POST /api/v1/telemetry/raw
    samples = _make_valid_soil_batch(
        base_moisture=50.0, base_temp=22.0, base_ec=620.0, base_ph=5.8, count=10
    )
    median_id = None
    for idx, sample in enumerate(samples, start=1):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={
                "device_id": dev.device_id,
                "control_epoch": epoch,
                "sample_seq": idx,
                "moisture": sample["moisture"],
                "temperature": sample["temperature"],
                "ec": sample["ec"],
                "ph": sample["ph"],
                "nitrogen": 80.0,
                "phosphorus": 35.0,
                "potassium": 120.0,
            },
        )
        assert r.status_code in (200, 201), r.text
        if r.json().get("median_record_id") is not None:
            median_id = r.json()["median_record_id"]

    assert median_id is not None

    db_session.expire_all()
    eval_row = (
        db_session.query(AIEvaluation)
        .filter(AIEvaluation.telemetry_id == median_id)
        .first()
    )
    assert eval_row is not None
    assert eval_row.model_a_version == "soil-guard-sqi-v1.2"
    assert eval_row.model_b_version == "crop-sdm-v2.0"
    assert eval_row.payload_snapshot is not None

    ai_eval = eval_row.payload_snapshot["ai_evaluation"]
    assert ai_eval["sensor_guard"]["window_size"] == 10
    assert ai_eval["sensor_guard"]["status"] == "VALID_SOIL"
    assert ai_eval["soil_hydraulics"]["env_context"]["source"] == "env_grid_vn_sea"
    assert ai_eval["soil_hydraulics"]["fc_vol_pct"] > ai_eval["soil_hydraulics"]["wp_vol_pct"]
    assert len(ai_eval["crop_recommendations"]) == 5


def test_gps_fallback_and_nan_inf_rejection(auth_client_and_device):
    from app.modules.soil_ai.evaluator import SoilAIEvaluator

    client, _db_session, _user, _dev = auth_client_and_device

    # 1. Out-of-SEA GPS (New York City) and missing GPS both fall back cleanly to train_medians_fallback
    for lat, lon in ((None, None), (40.71, -74.00)):
        payload = {
            "moisture": 48.0,
            "temperature": 26.0,
            "ec": 650.0,
            "ph": 6.4,
            "nitrogen": 70.0,
            "phosphorus": 30.0,
            "potassium": 110.0,
        }
        if lat is not None and lon is not None:
            payload["latitude"] = lat
            payload["longitude"] = lon
        res = client.post("/api/v1/soil-ai/evaluate", json=payload)
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["soil_hydraulics"]["env_context"]["source"] == "train_medians_fallback"
        assert body["soil_hydraulics"]["usda_texture"] == "unknown"
        assert len(body["crop_recommendations"]) == 5

    # 2. HTTP endpoint rejects NaN / Infinity with 422 (no 500 JSON serialization crash)
    for bad_val in ("NaN", "Infinity", "-Infinity"):
        res_bad = client.post(
            "/api/v1/soil-ai/evaluate",
            content=(
                '{"moisture": ' + bad_val + ', "temperature": 26.0, "ec": 650.0, '
                '"ph": 6.4, "nitrogen": 70.0, "phosphorus": 30.0, "potassium": 110.0}'
            ),
            headers={"Content-Type": "application/json"},
        )
        assert res_bad.status_code == 422

    # 3. Direct non-HTTP caller passing NaN / Inf is safely caught by Layer 0 hardware check
    err_nan = SoilAIEvaluator.check_hardware_error(
        moisture=float("nan"), temperature=26.0, ec=650.0, ph=6.4, n=70.0, p=30.0, k=110.0
    )
    assert err_nan is not None and err_nan["is_hardware_error"] is True

    err_inf = SoilAIEvaluator.check_hardware_error(
        moisture=45.0, temperature=float("inf"), ec=650.0, ph=6.4, n=70.0, p=30.0, k=110.0
    )
    assert err_inf is not None and err_inf["is_hardware_error"] is True


def test_soil_texture_override_endpoint_and_zone_propagation(auth_client_and_device):
    """Phase 1: Verify soil_texture_override on /evaluate (EN + VI + unknown) and auto Zone.soil_type propagation."""
    client, db_session, _user, dev = auth_client_and_device

    base_payload = {
        "moisture": 13.5,
        "temperature": 30.0,
        "ec": 420.0,
        "ph": 6.2,
        "nitrogen": 40.0,
        "phosphorus": 35.0,
        "potassium": 130.0,
        "npk_is_lab_verified": True,
        "latitude": 11.065,
        "longitude": 108.415,
        "target_crop_id": "watermelon",
        "growth_stage": "fruiting",
        "planting_year": 2026,
    }

    # 1. English preset ID -> loamy_sand with WP < 10% and no drought lock
    r_en = client.post(
        "/api/v1/soil-ai/evaluate",
        json={**base_payload, "soil_texture_override": "loamy_sand"},
    )
    assert r_en.status_code == 200, r_en.text
    b_en = r_en.json()
    assert b_en["soil_hydraulics"]["usda_texture"] == "loamy_sand"
    assert b_en["soil_hydraulics"]["wp_vol_pct"] < 10.0
    assert b_en["soil_hydraulics"]["env_context"]["texture_source"] == "field_override"
    assert b_en["diagnostic_facts"]["soil_texture_override"] == "loamy_sand"
    assert b_en["stage_soil_analysis"]["npk_locked"] is False

    # 2. Vietnamese alias ("Đất cát pha") resolves identically to loamy_sand
    r_vi = client.post(
        "/api/v1/soil-ai/evaluate",
        json={**base_payload, "soil_texture_override": "Đất cát pha"},
    )
    assert r_vi.status_code == 200, r_vi.text
    b_vi = r_vi.json()
    assert b_vi["soil_hydraulics"]["usda_texture"] == "loamy_sand"
    assert b_vi["soil_hydraulics"]["wp_vol_pct"] == b_en["soil_hydraulics"]["wp_vol_pct"]
    assert b_vi["diagnostic_facts"]["soil_texture_override"] == "loamy_sand"

    # 3. Unknown legacy string is safely ignored (falls back to SoilGrids 0.05)
    r_unk = client.post(
        "/api/v1/soil-ai/evaluate",
        json={**base_payload, "soil_texture_override": "Loại đất không xác định XYZ"},
    )
    assert r_unk.status_code == 200, r_unk.text
    b_unk = r_unk.json()
    assert "texture_source" not in b_unk["soil_hydraulics"]["env_context"]
    assert b_unk["diagnostic_facts"]["soil_texture_source"] == "soilgrids_0p05"
    assert b_unk["diagnostic_facts"]["soil_texture_override"] is None

    # 4. Zone.soil_type auto-propagates into telemetry batch -> AIEvaluation
    farm = client.post(
        "/api/v1/farms/",
        json={"name": "Vuon Hoa Thang Cat", "latitude": 11.065, "longitude": 108.415},
    ).json()
    zone = client.post(
        f"/api/v1/farms/{farm['id']}/zones",
        json={"name": "Lo Dua Hau Cat Pha", "crop_type": "watermelon", "soil_type": "Đất cát pha"},
    ).json()
    db_dev = db_session.query(Device).filter(Device.device_id == dev.device_id).first()
    db_dev.zone_id = zone["id"]
    db_session.commit()

    ctrl = client.post(
        f"/api/v1/farms/devices/{dev.device_id}/control",
        json={"action": "start_batch", "target_sample_count": 10, "client_has_gps": False},
    )
    assert ctrl.status_code == 200
    epoch = ctrl.json()["control_epoch"]

    samples = _make_valid_soil_batch(
        base_moisture=13.5, base_temp=30.0, base_ec=420.0, base_ph=6.2, count=10
    )
    median_id = None
    for idx, sample in enumerate(samples, start=1):
        r = client.post(
            "/api/v1/telemetry/raw",
            json={
                "device_id": dev.device_id,
                "control_epoch": epoch,
                "sample_seq": idx,
                "moisture": sample["moisture"],
                "temperature": sample["temperature"],
                "ec": sample["ec"],
                "ph": sample["ph"],
                "nitrogen": 40.0,
                "phosphorus": 35.0,
                "potassium": 130.0,
            },
        )
        assert r.status_code in (200, 201), r.text
        if r.json().get("median_record_id") is not None:
            median_id = r.json()["median_record_id"]

    assert median_id is not None
    db_session.expire_all()
    eval_row = (
        db_session.query(AIEvaluation)
        .filter(AIEvaluation.telemetry_id == median_id)
        .first()
    )
    assert eval_row is not None
    ai_eval = eval_row.payload_snapshot["ai_evaluation"]
    assert ai_eval["soil_hydraulics"]["usda_texture"] == "loamy_sand"
    assert ai_eval["soil_hydraulics"]["wp_vol_pct"] < 10.0
    assert ai_eval["soil_hydraulics"]["env_context"]["texture_source"] == "field_override"
    assert ai_eval["diagnostic_facts"]["soil_texture_override"] == "loamy_sand"


def test_recommendations_ram_refresh_on_zone_soil_type_change_and_legacy_snapshot(
    auth_client_and_device, monkeypatch
):
    from datetime import datetime, timezone
    from app.modules.soil_ai.evaluator import SoilAIEvaluator
    from app.modules.telemetry.models import TelemetryRecord

    client, db_session, user, dev = auth_client_and_device

    # 1. Tạo farm + zone chưa chọn soil_type (GPS Hòa Thắng, Bình Thuận)
    farm = client.post(
        "/api/v1/farms/",
        json={"name": "Vườn Hòa Thắng", "latitude": 11.065, "longitude": 108.415},
    ).json()
    zone = client.post(
        f"/api/v1/farms/{farm['id']}/zones",
        json={"name": "Lô W3", "crop_type": "watermelon", "soil_type": None},
    ).json()
    zone_id = zone["id"]

    # Tạo 1 bản ghi telemetry + AIEvaluation gốc (có sensor_guard bất thường N08A để verify bảo toàn)
    rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        zone_id=zone_id,
        moisture=13.5,
        temperature=30.0,
        ec=420.0,
        ph=6.2,
        nitrogen=40.0,
        phosphorus=35.0,
        potassium=130.0,
        latitude=11.065,
        longitude=108.415,
        data_quality="VALID",
        is_field_soil=True,
        sample_count=10,
    )
    db_session.add(rec)
    db_session.commit()
    db_session.refresh(rec)

    evaluator = SoilAIEvaluator.get_instance()
    stuck_samples = [
        {"moisture": 13.5, "temperature": 30.0, "ec_us": 420.0, "ph_raw": 6.2}
        for _ in range(10)
    ]
    base_eval = evaluator.evaluate(
        moisture=13.5,
        temperature=30.0,
        ec=420.0,
        ph=6.2,
        n=40.0,
        p=35.0,
        k=130.0,
        latitude=11.065,
        longitude=108.415,
        raw_samples=stuck_samples,
        target_crop_id="watermelon",
        soil_texture_override=None,
    )
    orig_sg = dict(base_eval["sensor_guard"])
    orig_anom = dict(base_eval["anomaly_detection"])

    eval_row = AIEvaluation(
        telemetry_id=rec.id,
        device_id=dev.device_id,
        owner_user_id=user.id,
        health_code=base_eval["soil_health"]["code"],
        health_score=base_eval["soil_health"]["health_score"],
        soil_profile_code=base_eval["soil_profile"]["profile_code"],
        risk_level=base_eval["risk_level"],
        is_anomaly=bool(orig_anom["is_anomaly"]),
        payload_snapshot={
            "telemetry_id": rec.id,
            "sample_count": 10,
            "weather": {"temperature": 30.0, "humidity": 70.0, "rainfall": 0.0, "source": "mock"},
            "telemetry": {
                "moisture": 13.5,
                "temperature": 30.0,
                "ec": 420.0,
                "ph": 6.2,
                "nitrogen": 40.0,
                "phosphorus": 35.0,
                "potassium": 130.0,
            },
            "ai_evaluation": base_eval,
        },
    )
    db_session.add(eval_row)
    db_session.commit()
    db_session.refresh(eval_row)

    # 2. Đổi zone.soil_type sang chuỗi tự do không khớp preset -> KHÔNG gọi thừa predict_soil_quality
    client.patch(
        f"/api/v1/farms/zones/{zone_id}",
        json={"soil_type": "Đất sỏi cơm tự do"},
    )
    predict_calls = []
    orig_predict = evaluator.v2_engine.predict_soil_quality

    def _spy_predict(*args, **kwargs):
        predict_calls.append(kwargs.get("soil_texture_override"))
        return orig_predict(*args, **kwargs)

    monkeypatch.setattr(evaluator.v2_engine, "predict_soil_quality", _spy_predict)
    res_legacy_txt = client.get(f"/api/v1/recommendations/{dev.device_id}?zone_id={zone_id}")
    assert res_legacy_txt.status_code == 200
    assert predict_calls == []

    # 3. Đổi zone.soil_type sang 'loamy_sand' -> RAM refresh chạy đúng 1 lần, bảo toàn sensor_guard/anomaly_detection, không mutate DB
    patch_res = client.patch(
        f"/api/v1/farms/zones/{zone_id}",
        json={"soil_type": "loamy_sand"},
    )
    assert patch_res.status_code == 200
    res_ov = client.get(f"/api/v1/recommendations/{dev.device_id}?zone_id={zone_id}")
    assert res_ov.status_code == 200
    assert predict_calls == ["loamy_sand"]
    ai_ov = res_ov.json()["ai_evaluation"]
    assert ai_ov["soil_hydraulics"]["usda_texture"] == "loamy_sand"
    assert ai_ov["soil_hydraulics"]["env_context"]["texture_source"] == "field_override"
    assert ai_ov["soil_hydraulics"]["env_context"]["soil_texture_override"] == "loamy_sand"
    assert ai_ov["diagnostic_facts"]["soil_texture_override"] == "loamy_sand"
    assert ai_ov["measurement_metadata"]["lab_verified"]["soil_texture_overridden"] is True
    assert "loamy_sand" in ai_ov["confidence_advisory_vi"]
    assert ai_ov["sensor_guard"] == orig_sg
    assert ai_ov["anomaly_detection"] == orig_anom
    assert ai_ov["soil_health"]["label_vi"]
    assert ai_ov["action_plan"]

    # DB snapshot gốc không bị mutate
    db_session.expire_all()
    reloaded = db_session.query(AIEvaluation).filter(AIEvaluation.id == eval_row.id).first()
    assert reloaded.payload_snapshot["ai_evaluation"]["soil_hydraulics"]["env_context"].get("soil_texture_override") is None

    # 4. Mở vụ cây lâu năm (durian trồng năm hiện tại, giai đoạn flowering) -> trả planting_year & conflict AGE_TOO_YOUNG
    cur_year = datetime.now(timezone.utc).year
    s_res = client.post(
        f"/api/v1/farms/zones/{zone_id}/seasons",
        json={
            "crop_id": "durian",
            "current_stage": "flowering",
            "planted_at": f"{cur_year}-01-01T00:00:00Z",
        },
    )
    assert s_res.status_code == 201, s_res.text
    assert s_res.json()["planting_year"] == cur_year

    res_stage = client.get(f"/api/v1/recommendations/{dev.device_id}?zone_id={zone_id}")
    assert res_stage.status_code == 200
    ai_st = res_stage.json()["ai_evaluation"]
    assert ai_st["active_season"]["planting_year"] == cur_year
    sugg = ai_st["stage_soil_analysis"]["stage_suggestion"]
    assert sugg is not None
    assert sugg["conflict_type"] == "AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE"
    assert sugg["planting_year"] == cur_year

    # 5. Snapshot v1.2 cũ (thiếu measurement_metadata, diagnostic_facts, sensor_guard, soil_hydraulics) -> 0 crash
    legacy_rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        zone_id=None,
        moisture=55.0,
        temperature=27.0,
        ec=600.0,
        ph=6.3,
        data_quality="VALID",
        is_field_soil=True,
        sample_count=5,
    )
    db_session.add(legacy_rec)
    db_session.commit()
    db_session.refresh(legacy_rec)
    legacy_eval = AIEvaluation(
        telemetry_id=legacy_rec.id,
        device_id=dev.device_id,
        owner_user_id=user.id,
        health_code="TOT",
        health_score=84.0,
        soil_profile_code="DAT_CHUA_NHE",
        risk_level="LOW",
        is_anomaly=False,
        payload_snapshot={
            "sample_count": 5,
            "weather": {"temperature": 27.0, "humidity": 75.0, "rainfall": 2.0, "source": "mock"},
            "telemetry": {"moisture": 55.0, "temperature": 27.0, "ec": 600.0, "ph": 6.3},
            "ai_evaluation": {
                "is_hardware_error": False,
                "status": "SUCCESS",
                "soil_health": {"code": "TOT", "label_vi": "Đất phì nhiêu tốt", "health_score": 84.0},
                "risk_level": "LOW",
                "primary_risk": "Thổ nhưỡng ổn định",
                "overall_title": "Đất canh tác ổn định",
                "overall_summary": "Snapshot v1.2 cũ.",
                "soil_profile": {
                    "profile_code": "DAT_CHUA_NHE",
                    "profile_name": "Đất chua nhẹ",
                    "common_match": "Đất phổ thông",
                    "tags": [],
                    "measurement_warnings": [],
                },
                "pillars": [],
                "crop_recommendations": [],
                "action_plan": [],
            },
        },
    )
    db_session.add(legacy_eval)
    db_session.commit()

    res_v12 = client.get(f"/api/v1/recommendations/{dev.device_id}")
    assert res_v12.status_code == 200
    ai_v12 = res_v12.json()["ai_evaluation"]
    assert ai_v12["soil_health"]["health_score"] == 84.0
    assert "measurement_metadata" not in ai_v12


def test_health_endpoint_and_xgboost_runtime_guard(auth_client_and_device):
    """Verify /health reports verified XGBoost 3.x runtime and guard rejects 2.x."""
    from app.modules.soil_ai.v2_engine import SoilV2Engine

    client, _db, _user, _dev = auth_client_and_device
    r = client.get("/health")
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["status"] == "healthy"
    assert body["ai_runtime_verified"] is True
    assert int(str(body["xgboost_version"]).split(".")[0]) >= 3
    assert body["models"]["soil_model"] == "soil-guard-sqi-v1.2"
    assert body["models"]["crop_model"] == "crop-sdm-v2.0"

    eng = SoilV2Engine.get_instance()
    orig_ver = eng.xgboost_version
    try:
        eng.xgboost_version = "2.1.4"
        with pytest.raises(RuntimeError, match="Incompatible xgboost runtime 2.1.4"):
            eng._verify_runtime_compatibility()
    finally:
        eng.xgboost_version = orig_ver


def test_pre_harvest_woody_vs_herbaceous_wording_and_care_focus():
    """Verify woody/shrub crops never get 'đổ ngã' and pre_harvest care_focus avoids 'Hạn chế tưới' clash."""
    from app.modules.soil_ai.evaluator import SoilAIEvaluator

    ev = SoilAIEvaluator.get_instance()

    # 1. Coffee Robusta pre_harvest slight deficit -> Bước 1 tưới nhẹ, Bước 2 không đá nhau bằng 'Hạn chế tưới'
    res_def = ev.evaluate(
        moisture=27.2, temperature=30.0, ec=488.0, ph=6.1,
        latitude=10.88, longitude=106.751,
        target_crop_id="coffee_robusta", growth_stage="pre_harvest",
    )
    care_focus = res_def["stage_soil_analysis"]["care_focus_vi"]
    assert "Hạn chế tưới" not in care_focus
    assert "tránh tưới đẫm" in care_focus

    # 2. Coffee Robusta pre_harvest excess wet + high Lab N -> no 'đổ ngã'
    res_wet = ev.evaluate(
        moisture=48.0, temperature=28.0, ec=450.0, ph=5.8,
        n=95.0, p=30.0, k=120.0, npk_is_lab_verified=True,
        latitude=10.88, longitude=106.751,
        target_crop_id="coffee_robusta", growth_stage="pre_harvest",
    )
    all_text_coffee = " ".join(
        list(res_wet["stage_soil_analysis"]["stage_warnings"])
        + [a["detail"] for a in res_wet["action_plan"]]
        + [c["note_vi"] for c in res_wet["stage_soil_analysis"]["parameter_checks"]]
    )
    assert "đổ ngã" not in all_text_coffee.lower()
    assert "rụng quả" in all_text_coffee.lower()

    # 3. Rice pre_harvest excess wet -> herbaceous cereal still warns about 'đổ ngã'
    res_rice = ev.evaluate(
        moisture=55.0, temperature=28.0, ec=450.0, ph=6.0,
        latitude=10.52, longitude=105.84,
        target_crop_id="rice", growth_stage="pre_harvest",
    )
    all_text_rice = " ".join(res_rice["stage_soil_analysis"]["stage_warnings"])
    assert "đổ ngã" in all_text_rice.lower()
