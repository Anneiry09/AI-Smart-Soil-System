from datetime import datetime, timedelta, timezone
from fastapi import BackgroundTasks
from sqlalchemy.orm import sessionmaker

from app.core.config import settings
from app.modules.recommendations.service import (
    build_initial_gemini_meta,
    is_gemini_pending_stale,
    run_and_persist_ai_evaluation,
    run_and_persist_gemini_for_evaluation,
)
from app.modules.soil_ai.gemini_client import GeminiAnalysisOutcome, GeminiSoilAnalyzer
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import TelemetryRecord
from app.modules.telemetry.offline_sync_service import sync_offline_batches
from app.modules.telemetry.schemas import (
    OfflineBatchSyncItem,
    OfflineRawSampleItem,
    OfflineSyncRequest,
)
from tests.conftest import create_auth_user, seed_devices_for_user


def _fake_gemini_outcome(score: float = 81.0) -> GeminiAnalysisOutcome:
    return GeminiAnalysisOutcome(
        ok=True,
        model_used="gemini-3-flash-preview",
        latency_ms=420,
        evaluation={
            "provider": "gemini",
            "model_version": "gemini-3-flash-preview",
            "is_hardware_error": False,
            "overall_title": "Đất cân bằng tốt (Gemini)",
            "overall_summary": "pH và độ ẩm đang phù hợp.",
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
                "profile_name": "Đất thịt nhẹ cân bằng",
                "common_match": "Đất trồng ổn định",
                "tags": ["Cân bằng"],
                "measurement_warnings": ["NPK cảm biến chỉ là nội suy theo EC."],
            },
            "pillars": [],
            "crop_recommendations": [
                {"crop_vi": "Cà phê Robusta", "crop_en": "Robusta Coffee", "confidence_percent": 90.0}
            ],
            "action_plan": [
                {
                    "step": 1,
                    "priority": "CHAM_SOC",
                    "priority_vi": "Chăm sóc",
                    "title": "Duy trì tưới đều",
                    "detail": "Giữ ẩm ổn định.",
                }
            ],
            "target_crop_evaluation": None,
            "stage_soil_analysis": None,
        },
        error_message=None,
    )


def _enable_gemini(monkeypatch):
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "test-key-123")
    monkeypatch.setattr(settings, "GEMINI_AI_ENABLED", True)
    monkeypatch.setattr(settings, "GEMINI_MODEL", "gemini-3-flash-preview")


def test_online_background_task_persists_internal_and_gemini_snapshot(
    db_session, test_engine, monkeypatch
):
    _enable_gemini(monkeypatch)
    seen_inputs = []

    def _mock_analyze(self, inp):
        seen_inputs.append(inp)
        return _fake_gemini_outcome(81.5)

    monkeypatch.setattr(GeminiSoilAnalyzer, "analyze", _mock_analyze)

    user, _ = create_auth_user(db_session, email="online_gem@smartsoil.vn")
    seed_devices_for_user(db_session, user, "ESP32_GEM_01")
    rec = TelemetryRecord(
        device_id="ESP32_GEM_01",
        owner_user_id=user.id,
        moisture=36.0,
        temperature=25.5,
        ec=420.0,
        ph=6.1,
        nitrogen=50.0,
        phosphorus=30.0,
        potassium=110.0,
        data_quality="VALID",
        is_field_soil=True,
        latitude=12.825,
        longitude=108.075,
        sample_count=10,
    )
    db_session.add(rec)
    db_session.commit()
    db_session.refresh(rec)

    run_and_persist_ai_evaluation(rec.id, rec.device_id, test_engine, user.id)

    SessionCheck = sessionmaker(bind=test_engine)
    with SessionCheck() as fresh_db:
        ev = (
            fresh_db.query(AIEvaluation)
            .filter(AIEvaluation.telemetry_id == rec.id)
            .first()
        )
        assert ev is not None
        snap = ev.payload_snapshot or {}
        assert snap.get("ai_evaluation") is not None
        assert snap.get("gemini_meta", {}).get("status") == "COMPLETED"
        assert snap.get("gemini_evaluation", {}).get("provider") == "gemini"
        assert snap["gemini_evaluation"]["soil_health"]["health_score"] == 81.5
    assert len(seen_inputs) == 1
    assert seen_inputs[0].npk_is_lab_verified is False


def test_gemini_failure_keeps_internal_ai_intact(db_session, test_engine, monkeypatch):
    _enable_gemini(monkeypatch)
    monkeypatch.setattr(
        GeminiSoilAnalyzer,
        "analyze",
        lambda self, inp: GeminiAnalysisOutcome(
            ok=False,
            model_used="gemini-3-flash-preview",
            latency_ms=500,
            evaluation=None,
            error_message="Quá thời gian chờ phản hồi từ Gemini AI.",
        ),
    )

    user, _ = create_auth_user(db_session, email="fail_gem@smartsoil.vn")
    seed_devices_for_user(db_session, user, "ESP32_GEM_02")
    rec = TelemetryRecord(
        device_id="ESP32_GEM_02",
        owner_user_id=user.id,
        moisture=34.0,
        temperature=26.0,
        ec=400.0,
        ph=6.0,
        data_quality="VALID",
        is_field_soil=True,
        sample_count=10,
    )
    db_session.add(rec)
    db_session.commit()
    db_session.refresh(rec)

    run_and_persist_ai_evaluation(rec.id, rec.device_id, test_engine, user.id)

    SessionCheck = sessionmaker(bind=test_engine)
    with SessionCheck() as fresh_db:
        ev = fresh_db.query(AIEvaluation).filter(AIEvaluation.telemetry_id == rec.id).first()
        assert ev is not None
        snap = ev.payload_snapshot or {}
        assert snap.get("ai_evaluation") is not None
        assert snap.get("gemini_meta", {}).get("status") == "FAILED"
        assert "Quá thời gian chờ" in (snap["gemini_meta"].get("error") or "")
        assert snap.get("gemini_evaluation") is None


def test_offline_sync_schedules_sequential_gemini_and_is_idempotent(
    db_session, test_engine, monkeypatch
):
    _enable_gemini(monkeypatch)
    call_count = {"n": 0}

    def _mock_analyze(self, inp):
        call_count["n"] += 1
        return _fake_gemini_outcome(79.0 + call_count["n"])

    monkeypatch.setattr(GeminiSoilAnalyzer, "analyze", _mock_analyze)

    user, _ = create_auth_user(db_session, email="offline_gem@smartsoil.vn")
    seed_devices_for_user(db_session, user, "ESP32_OFF_GEM")

    now = datetime.now(timezone.utc)
    batches = []
    for idx in range(2):
        ts = now - timedelta(minutes=10 - idx)
        batches.append(
            OfflineBatchSyncItem(
                client_batch_uuid=f"11111111-1111-4111-8111-11111111111{idx}",
                device_id="ESP32_OFF_GEM",
                measured_at=ts,
                latitude=12.825 + idx * 0.001,
                longitude=108.075,
                accuracy_m=5.0,
                coord_source="gps_filtered",
                raw_samples=[
                    OfflineRawSampleItem(
                        moisture=35.0,
                        temperature=25.0,
                        ec=410.0,
                        ph=6.2,
                        nitrogen=45.0,
                        phosphorus=25.0,
                        potassium=95.0,
                        captured_at=ts,
                    )
                    for _ in range(3)
                ],
            )
        )

    bg = BackgroundTasks()
    resp = sync_offline_batches(db_session, OfflineSyncRequest(batches=batches), user, bg)
    assert resp.synced == 2
    assert len(bg.tasks) == 1

    # Chạy background task tuần tự giống FastAPI sau khi trả HTTP response
    task = bg.tasks[0]
    task.func(*task.args, **task.kwargs)
    assert call_count["n"] == 2

    SessionCheck = sessionmaker(bind=test_engine)
    with SessionCheck() as fresh_db:
        evals = (
            fresh_db.query(AIEvaluation)
            .filter(AIEvaluation.device_id == "ESP32_OFF_GEM")
            .order_by(AIEvaluation.id.asc())
            .all()
        )
        assert len(evals) == 2
        for ev in evals:
            assert ev.payload_snapshot["gemini_meta"]["status"] == "COMPLETED"
            assert ev.payload_snapshot["gemini_evaluation"]["provider"] == "gemini"

        # Idempotent: gọi lại với force=False không gọi Gemini lần nữa
        res = run_and_persist_gemini_for_evaluation(evals[0].id, test_engine, force=False)
        assert res == "SKIPPED"
        assert call_count["n"] == 2


def test_stale_pending_is_detectable_and_recoverable(db_session, test_engine, monkeypatch):
    _enable_gemini(monkeypatch)
    monkeypatch.setattr(GeminiSoilAnalyzer, "analyze", lambda self, inp: _fake_gemini_outcome(84.0))

    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=3)).isoformat()
    stale_meta = {"status": "PENDING", "model": "gemini-3-flash-preview", "updated_at": old_ts}
    fresh_meta = build_initial_gemini_meta(enabled=True)
    assert is_gemini_pending_stale(stale_meta) is True
    assert is_gemini_pending_stale(fresh_meta) is False

    user, _ = create_auth_user(db_session, email="stale_gem@smartsoil.vn")
    seed_devices_for_user(db_session, user, "ESP32_STALE_01")
    rec = TelemetryRecord(
        device_id="ESP32_STALE_01",
        owner_user_id=user.id,
        moisture=33.0,
        temperature=26.0,
        ec=390.0,
        ph=6.0,
        data_quality="VALID",
        is_field_soil=True,
        sample_count=10,
    )
    db_session.add(rec)
    db_session.commit()
    db_session.refresh(rec)

    ev = AIEvaluation(
        telemetry_id=rec.id,
        device_id=rec.device_id,
        owner_user_id=user.id,
        health_code="GOOD",
        health_score=80.0,
        payload_snapshot={
            "telemetry_id": rec.id,
            "sample_count": 10,
            "telemetry": {
                "moisture": 33.0,
                "temperature": 26.0,
                "ec": 390.0,
                "ph": 6.0,
                "nitrogen": None,
                "phosphorus": None,
                "potassium": None,
            },
            "weather": {"location": "Test", "temperature": 27.0, "humidity": 75.0, "rainfall": 10.0},
            "ai_evaluation": {"soil_health": {"health_score": 80.0}},
            "gemini_meta": stale_meta,
            "gemini_evaluation": None,
        },
    )
    db_session.add(ev)
    db_session.commit()
    db_session.refresh(ev)

    status_out = run_and_persist_gemini_for_evaluation(ev.id, test_engine, force=False)
    assert status_out == "COMPLETED"
