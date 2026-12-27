from datetime import datetime, timedelta, timezone
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.modules.soil_ai.gemini_client import GeminiAnalysisOutcome, GeminiSoilAnalyzer
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import TelemetryRecord
from tests.conftest import create_auth_user, seed_devices_for_user


def _mock_gemini_ok(score: float = 82.0) -> GeminiAnalysisOutcome:
    return GeminiAnalysisOutcome(
        ok=True,
        model_used="gemini-3-flash-preview",
        latency_ms=310,
        evaluation={
            "provider": "gemini",
            "model_version": "gemini-3-flash-preview",
            "is_hardware_error": False,
            "overall_title": "Đất ổn định (Gemini)",
            "overall_summary": "Độ ẩm và pH thuận lợi.",
            "primary_risk": "Thổ nhưỡng ổn định",
            "risk_level": "LOW",
            "soil_health": {
                "health_score": score,
                "code": "GOOD",
                "label_vi": "Đất khỏe",
                "model_version": "gemini-3-flash-preview",
            },
            "soil_profile": {
                "profile_code": "DAT_TRUNG_TINH_TOT",
                "profile_name": "Đất thịt trung tính",
                "common_match": "Đất canh tác tốt",
                "tags": ["Cân bằng"],
                "measurement_warnings": ["NPK chỉ là nội suy theo EC."],
            },
            "pillars": [],
            "crop_recommendations": [
                {"crop_vi": "Cà phê Robusta", "crop_en": "Robusta Coffee", "confidence_percent": 89.0}
            ],
            "action_plan": [
                {
                    "step": 1,
                    "priority": "CHAM_SOC",
                    "priority_vi": "Chăm sóc",
                    "title": "Duy trì tưới đều",
                    "detail": "Theo dõi ẩm độ đất.",
                }
            ],
            "target_crop_evaluation": None,
            "stage_soil_analysis": None,
        },
        error_message=None,
    )


def _seed_record_and_eval(db_session, user, device_id: str, gemini_meta=None, gemini_eval=None):
    seed_devices_for_user(db_session, user, device_id)
    rec = TelemetryRecord(
        device_id=device_id,
        owner_user_id=user.id,
        moisture=35.0,
        temperature=25.0,
        ec=400.0,
        ph=6.2,
        nitrogen=50.0,
        phosphorus=30.0,
        potassium=100.0,
        data_quality="VALID",
        is_field_soil=True,
        latitude=12.825,
        longitude=108.075,
        sample_count=10,
    )
    db_session.add(rec)
    db_session.commit()
    db_session.refresh(rec)

    snap = {
        "telemetry_id": rec.id,
        "sample_count": 10,
        "weather": {"location": "Đắk Lắk", "temperature": 26.0, "humidity": 78.0, "rainfall": 12.0},
        "telemetry": {
            "moisture": 35.0,
            "temperature": 25.0,
            "ec": 400.0,
            "ph": 6.2,
            "nitrogen": 50.0,
            "phosphorus": 30.0,
            "potassium": 100.0,
        },
        "ai_evaluation": {
            "is_hardware_error": False,
            "overall_title": "Đất cân bằng (Internal)",
            "overall_summary": "Tốt",
            "risk_level": "LOW",
            "soil_health": {"health_score": 85.0, "code": "GOOD", "label_vi": "Đất tốt"},
            "pillars": [],
            "crop_recommendations": [],
            "action_plan": [],
        },
    }
    if gemini_meta is not None:
        snap["gemini_meta"] = gemini_meta
    if gemini_eval is not None:
        snap["gemini_evaluation"] = gemini_eval

    ev = AIEvaluation(
        telemetry_id=rec.id,
        device_id=device_id,
        owner_user_id=user.id,
        health_code="GOOD",
        health_score=85.0,
        risk_level="LOW",
        payload_snapshot=snap,
    )
    db_session.add(ev)
    db_session.commit()
    db_session.refresh(ev)
    return rec, ev


def test_get_recommendations_includes_gemini_fields_and_preserves_legacy_contract(
    client, db_session
):
    user, headers = create_auth_user(db_session, email="rec_api@smartsoil.vn")
    _, ev = _seed_record_and_eval(db_session, user, "ESP32_REC_01")

    # Legacy snapshot without gemini keys -> additive fields are None, contract preserved
    res_legacy = client.get("/api/v1/recommendations/ESP32_REC_01", headers=headers)
    assert res_legacy.status_code == 200
    body_legacy = res_legacy.json()
    assert body_legacy["evaluation_id"] == ev.id
    assert body_legacy["ai_evaluation"]["overall_title"] == "Đất cân bằng (Internal)"
    assert body_legacy["gemini_meta"] is None
    assert body_legacy["gemini_evaluation"] is None

    # With completed Gemini data
    snap = dict(ev.payload_snapshot)
    snap["gemini_meta"] = {
        "status": "COMPLETED",
        "model": "gemini-3-flash-preview",
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "latency_ms": 300,
        "error": None,
    }
    snap["gemini_evaluation"] = _mock_gemini_ok(82.0).evaluation
    ev.payload_snapshot = snap
    flag_modified(ev, "payload_snapshot")
    db_session.commit()

    res_dual = client.get("/api/v1/recommendations/ESP32_REC_01", headers=headers)
    assert res_dual.status_code == 200
    body_dual = res_dual.json()
    assert body_dual["gemini_meta"]["status"] == "COMPLETED"
    assert body_dual["gemini_evaluation"]["soil_health"]["health_score"] == 82.0


def test_trigger_gemini_analyze_enforces_owner_cooldown_and_stale_recovery(
    client, db_session, monkeypatch
):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "GEMINI_AI_ENABLED", True)
    monkeypatch.setattr(settings, "GEMINI_RETRY_COOLDOWN_SECONDS", 15)
    monkeypatch.setattr(GeminiSoilAnalyzer, "analyze", lambda self, inp: _mock_gemini_ok(83.0))

    owner, owner_headers = create_auth_user(db_session, email="owner_retry@smartsoil.vn")
    other, other_headers = create_auth_user(db_session, email="other_retry@smartsoil.vn")

    stale_meta = {
        "status": "PENDING",
        "model": "gemini-3-flash-preview",
        "updated_at": (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(),
        "latency_ms": None,
        "error": None,
    }
    _, ev = _seed_record_and_eval(db_session, owner, "ESP32_RETRY_01", gemini_meta=stale_meta)

    # Wrong owner -> 403
    r_forbidden = client.post(
        f"/api/v1/recommendations/{ev.id}/gemini-analyze",
        headers=other_headers,
    )
    assert r_forbidden.status_code == 403

    # Missing evaluation -> 404
    r_missing = client.post(
        "/api/v1/recommendations/999999/gemini-analyze",
        headers=owner_headers,
    )
    assert r_missing.status_code == 404

    # Stale PENDING -> allowed, 202 Accepted and runs background task
    r_ok = client.post(
        f"/api/v1/recommendations/{ev.id}/gemini-analyze",
        headers=owner_headers,
    )
    assert r_ok.status_code == 202
    assert r_ok.json()["evaluation_id"] == ev.id
    assert r_ok.json()["gemini_meta"]["status"] == "PENDING"

    # After TestClient finishes background task, Gemini result is persisted
    r_get = client.get("/api/v1/recommendations/ESP32_RETRY_01", headers=owner_headers)
    assert r_get.status_code == 200
    assert r_get.json()["gemini_meta"]["status"] == "COMPLETED"
    assert r_get.json()["gemini_evaluation"]["soil_health"]["health_score"] == 83.0

    # Immediate retry within cooldown -> 429
    r_cooldown = client.post(
        f"/api/v1/recommendations/{ev.id}/gemini-analyze",
        headers=owner_headers,
    )
    assert r_cooldown.status_code == 429


def test_soil_ai_evaluate_include_gemini_opt_in(client, db_session, monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(settings, "GEMINI_AI_ENABLED", True)
    calls = {"n": 0}

    def _mock(self, inp):
        calls["n"] += 1
        return _mock_gemini_ok(80.0)

    monkeypatch.setattr(GeminiSoilAnalyzer, "analyze", _mock)
    _, headers = create_auth_user(db_session, email="eval_optin@smartsoil.vn")

    payload = {
        "moisture": 35.0,
        "temperature": 25.0,
        "ec": 420.0,
        "ph": 6.1,
        "latitude": 12.825,
        "longitude": 108.075,
    }
    r_default = client.post("/api/v1/soil-ai/evaluate", json=payload, headers=headers)
    assert r_default.status_code == 200
    assert calls["n"] == 0
    assert "gemini_evaluation" not in r_default.json()

    r_with_gemini = client.post(
        "/api/v1/soil-ai/evaluate",
        json={**payload, "include_gemini": True},
        headers=headers,
    )
    assert r_with_gemini.status_code == 200
    assert calls["n"] == 1
    body = r_with_gemini.json()
    assert body["gemini_meta"]["status"] == "COMPLETED"
    assert body["gemini_evaluation"]["soil_health"]["health_score"] == 80.0
