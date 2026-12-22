from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import desc

from app.modules.recommendations.service import (
    compute_ai_evaluation_for_single_record,
    evaluate_and_persist_single_record_ai,
    run_sequential_offline_ai_evaluations,
)
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import TelemetryRecord
from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture()
def seeded_user_and_device(db_session):
    user, _headers = create_auth_user(
        db_session,
        email="offline.ai.tester@smartsoil.vn",
        role="USER",
        full_name="Offline AI Tester",
    )
    devices = seed_devices_for_user(db_session, user, "ESP32_OFFLINE_AI_01")
    dev, _ = devices["ESP32_OFFLINE_AI_01"]
    return user, dev


def test_single_record_ai_does_not_blend_distant_points(db_session, monkeypatch, seeded_user_and_device):
    user, dev = seeded_user_and_device
    weather_calls = []

    def _mock_weather(lat: float, lon: float):
        weather_calls.append((lat, lon))
        return {"humidity": 75.0, "rainfall": 0.0, "source": "mock"}

    monkeypatch.setattr("app.modules.recommendations.service.get_weather_by_coords", _mock_weather)

    rec1 = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=20.0,
        temperature=28.0,
        ec=500.0,
        ph=4.5,
        nitrogen=60.0,
        phosphorus=22.0,
        potassium=85.0,
        calibrated_data={
            "moisture": 22.0,
            "temperature": 28.5,
            "ec": 520.0,
            "ph": 4.6,
            "nitrogen": 65.0,
            "phosphorus": 25.0,
            "potassium": 90.0,
        },
        data_quality="VALID",
        is_field_soil=True,
        latitude=10.85,
        longitude=106.75,
        sample_count=5,
    )
    rec2 = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=60.0,
        temperature=26.5,
        ec=780.0,
        ph=6.8,
        nitrogen=130.0,
        phosphorus=55.0,
        potassium=180.0,
        calibrated_data=None,
        data_quality="VALID",
        is_field_soil=True,
        latitude=None,
        longitude=None,
        sample_count=5,
    )
    db_session.add_all([rec1, rec2])
    db_session.commit()
    db_session.refresh(rec1)
    db_session.refresh(rec2)

    run_sequential_offline_ai_evaluations(
        [
            (rec1.id, dev.device_id, user.id),
            (rec2.id, dev.device_id, user.id),
        ],
        db_session.get_bind(),
    )

    db_session.expire_all()
    evals = (
        db_session.query(AIEvaluation)
        .filter(AIEvaluation.device_id == dev.device_id)
        .order_by(AIEvaluation.telemetry_id.asc())
        .all()
    )
    assert len(evals) == 2

    by_tid = {e.telemetry_id: e for e in evals}
    e1 = by_tid[rec1.id]
    e2 = by_tid[rec2.id]

    assert e1.payload_snapshot is not None
    assert e2.payload_snapshot is not None
    assert e1.payload_snapshot["sample_count"] == 1
    assert e2.payload_snapshot["sample_count"] == 1
    assert e1.payload_snapshot["telemetry"]["ph"] == 4.6
    assert e1.payload_snapshot["telemetry"]["moisture"] == 22.0
    assert e2.payload_snapshot["telemetry"]["ph"] == 6.8
    assert e2.payload_snapshot["telemetry"]["moisture"] == 60.0

    meta1 = e1.payload_snapshot["ai_evaluation"]["analysis_meta"]
    meta2 = e2.payload_snapshot["ai_evaluation"]["analysis_meta"]
    assert meta1["aggregation"] == "single_median_record_offline"
    assert meta2["aggregation"] == "single_median_record_offline"
    assert meta1["sample_count"] == 1
    assert meta2["sample_count"] == 1
    assert meta1["weather_source"] == "mock"
    assert weather_calls[0] == (10.85, 106.75)
    assert len(weather_calls) == 2


def test_single_record_ai_skips_non_field_or_hardware_error(db_session, monkeypatch, seeded_user_and_device):
    user, dev = seeded_user_and_device

    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 75.0, "rainfall": 0.0, "source": "mock"},
    )

    rec_non_field = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=55.0,
        temperature=27.0,
        ec=700.0,
        ph=6.5,
        nitrogen=100.0,
        phosphorus=40.0,
        potassium=140.0,
        data_quality="VALID",
        is_field_soil=False,
    )
    rec_bad_quality = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=55.0,
        temperature=27.0,
        ec=700.0,
        ph=6.5,
        nitrogen=100.0,
        phosphorus=40.0,
        potassium=140.0,
        data_quality="HARDWARE_ERROR",
        is_field_soil=True,
    )
    rec_hw_metrics = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=0.0,
        temperature=0.0,
        ec=0.0,
        ph=0.0,
        nitrogen=0.0,
        phosphorus=0.0,
        potassium=0.0,
        data_quality="VALID",
        is_field_soil=True,
    )
    db_session.add_all([rec_non_field, rec_bad_quality, rec_hw_metrics])
    db_session.commit()
    for rec in (rec_non_field, rec_bad_quality, rec_hw_metrics):
        db_session.refresh(rec)

    assert compute_ai_evaluation_for_single_record(db_session, rec_non_field) is None
    assert compute_ai_evaluation_for_single_record(db_session, rec_bad_quality) is None
    assert compute_ai_evaluation_for_single_record(db_session, rec_hw_metrics) is None

    for rec in (rec_non_field, rec_bad_quality, rec_hw_metrics):
        ok = evaluate_and_persist_single_record_ai(
            rec.id,
            dev.device_id,
            db_session.get_bind(),
            user.id,
        )
        assert ok is False

    db_session.expire_all()
    count = db_session.query(AIEvaluation).filter(AIEvaluation.device_id == dev.device_id).count()
    assert count == 0


def test_late_offline_ai_preserves_measured_at_and_does_not_override_newer_online_diagnosis(
    db_session, monkeypatch, seeded_user_and_device
):
    user, dev = seeded_user_and_device

    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 75.0, "rainfall": 0.0, "source": "mock"},
    )

    now = datetime.now(timezone.utc).replace(microsecond=0)
    older_measured_at = now - timedelta(hours=3)

    online_rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=55.0,
        temperature=27.5,
        ec=750.0,
        ph=6.6,
        nitrogen=115.0,
        phosphorus=45.0,
        potassium=160.0,
        data_quality="VALID",
        is_field_soil=True,
        created_at=now,
    )
    db_session.add(online_rec)
    db_session.flush()

    online_eval = AIEvaluation(
        telemetry_id=online_rec.id,
        device_id=dev.device_id,
        owner_user_id=user.id,
        model_a_version="xgb-v1",
        model_b_version="rf-crop-v1.0",
        health_code="TOT",
        health_score=85.0,
        payload_snapshot={"telemetry": {"ph": 6.6, "moisture": 55.0}},
        created_at=now,
    )
    offline_rec = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=25.0,
        temperature=29.0,
        ec=510.0,
        ph=4.8,
        nitrogen=70.0,
        phosphorus=28.0,
        potassium=95.0,
        data_quality="VALID",
        is_field_soil=True,
        created_at=older_measured_at,
    )
    db_session.add_all([online_eval, offline_rec])
    db_session.commit()
    db_session.refresh(online_eval)
    db_session.refresh(offline_rec)

    ok = evaluate_and_persist_single_record_ai(
        offline_rec.id,
        dev.device_id,
        db_session.get_bind(),
        user.id,
    )
    assert ok is True

    db_session.expire_all()
    offline_eval = (
        db_session.query(AIEvaluation)
        .filter(AIEvaluation.telemetry_id == offline_rec.id)
        .first()
    )
    assert offline_eval is not None
    assert offline_eval.created_at == offline_rec.created_at
    assert offline_eval.created_at == older_measured_at

    latest = (
        db_session.query(AIEvaluation)
        .filter(
            AIEvaluation.device_id == dev.device_id,
            AIEvaluation.owner_user_id == user.id,
        )
        .order_by(desc(AIEvaluation.created_at), desc(AIEvaluation.id))
        .first()
    )
    assert latest is not None
    assert latest.id == online_eval.id


def test_single_record_ai_in_session_caches_weather_and_is_idempotent(
    db_session, monkeypatch, seeded_user_and_device
):
    from app.modules.recommendations.service import evaluate_and_persist_single_record_ai_in_session

    user, dev = seeded_user_and_device
    weather_calls = []

    def _mock_weather(lat: float, lon: float):
        weather_calls.append((lat, lon))
        return {"humidity": 74.0, "rainfall": 2.0, "source": "mock"}

    monkeypatch.setattr("app.modules.recommendations.service.get_weather_by_coords", _mock_weather)

    t0 = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=1)
    rec1 = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=52.0,
        temperature=27.0,
        ec=760.0,
        ph=6.4,
        nitrogen=95.0,
        phosphorus=40.0,
        potassium=140.0,
        data_quality="VALID",
        is_field_soil=True,
        latitude=10.8231,
        longitude=106.6297,
        created_at=t0,
    )
    rec2 = TelemetryRecord(
        device_id=dev.device_id,
        owner_user_id=user.id,
        moisture=38.0,
        temperature=28.0,
        ec=620.0,
        ph=5.1,
        nitrogen=50.0,
        phosphorus=20.0,
        potassium=80.0,
        data_quality="VALID",
        is_field_soil=True,
        latitude=10.8234,  # cùng ô lưới 0.01 độ (~30m)
        longitude=106.6299,
        created_at=t0 + timedelta(minutes=3),
    )
    db_session.add_all([rec1, rec2])
    db_session.commit()
    db_session.refresh(rec1)
    db_session.refresh(rec2)

    weather_cache = {}
    ev1 = evaluate_and_persist_single_record_ai_in_session(db_session, rec1, weather_cache=weather_cache)
    ev2 = evaluate_and_persist_single_record_ai_in_session(db_session, rec2, weather_cache=weather_cache)
    ev1_again = evaluate_and_persist_single_record_ai_in_session(db_session, rec1, weather_cache=weather_cache)

    assert ev1 is not None and ev1.health_score is not None
    assert ev2 is not None and ev2.health_score is not None
    assert ev1_again is not None and ev1_again.id == ev1.id
    assert len(weather_calls) == 1
    assert db_session.query(AIEvaluation).filter(AIEvaluation.device_id == dev.device_id).count() == 2
