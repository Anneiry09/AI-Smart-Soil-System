import pytest
from sqlalchemy import inspect
from sqlalchemy.exc import IntegrityError

from app.core.config import validate_postgres_url
from app.core.database import build_engine_kwargs
from tests.conftest import resolve_test_database_url


def test_config_and_engine_reject_missing_or_sqlite_database_url():
    with pytest.raises(ValueError):
        validate_postgres_url(None)
    with pytest.raises(ValueError):
        validate_postgres_url("")
    with pytest.raises(ValueError):
        validate_postgres_url("sqlite:///./test.db")
    with pytest.raises(ValueError):
        build_engine_kwargs("sqlite:///./test.db")


def test_test_database_guard_rejects_missing_or_non_test_db():
    with pytest.raises(RuntimeError):
        resolve_test_database_url("")
    with pytest.raises(RuntimeError):
        resolve_test_database_url("sqlite:///:memory:")
    with pytest.raises(RuntimeError):
        resolve_test_database_url("postgresql+psycopg://soil:pass@127.0.0.1:5432/smart_soil")
    assert resolve_test_database_url("postgresql+psycopg://soil:pass@127.0.0.1:5432/smart_soil_test").endswith(
        "/smart_soil_test"
    )


def test_postgres_engine_kwargs_sets_bounded_pool():
    kwargs = build_engine_kwargs("postgresql+psycopg://soil:pass@localhost:5432/smart_soil")
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_size"] == 5
    assert kwargs["max_overflow"] == 5
    assert kwargs["pool_recycle"] == 1800


def test_all_eight_tables_created(test_engine):
    tables = set(inspect(test_engine).get_table_names())
    expected = {
        "farms",
        "zones",
        "devices",
        "measurement_sessions",
        "telemetry_records",
        "raw_telemetry_records",
        "ai_evaluations",
        "care_actions",
    }
    assert expected.issubset(tables)


def test_partial_unique_active_session_per_device(db_session):
    from app.modules.farms.models import Device
    from app.modules.telemetry.session_models import MeasurementSession

    db_session.add(Device(device_id="ESP32_SOIL_01", name="Node 01"))
    db_session.commit()

    db_session.add(
        MeasurementSession(device_id="ESP32_SOIL_01", session_name="S1", environment_type="soil_dry", is_active=True)
    )
    db_session.commit()

    db_session.add(
        MeasurementSession(device_id="ESP32_SOIL_01", session_name="S2", environment_type="soil_moist", is_active=True)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    # Closed sessions can coexist
    db_session.add(
        MeasurementSession(device_id="ESP32_SOIL_01", session_name="S3", environment_type="water_tap", is_active=False)
    )
    db_session.commit()


def test_raw_extreme_values_persist_without_check_error(db_session):
    from app.modules.farms.models import Device
    from app.modules.telemetry.models import TelemetryRecord

    db_session.add(Device(device_id="ESP32_ERR", name="Node Err"))
    db_session.commit()

    rec = TelemetryRecord(
        device_id="ESP32_ERR",
        moisture=6553.5,
        temperature=-3276.8,
        ec=65535.0,
        ph=6553.5,
        nitrogen=0.0,
        phosphorus=0.0,
        potassium=0.0,
        data_quality="HARDWARE_ERROR",
        is_field_soil=False,
    )
    db_session.add(rec)
    db_session.commit()
    assert rec.id is not None
    assert rec.moisture == 6553.5


def test_raw_telemetry_table_and_device_control_columns_exist(test_engine):
    insp = inspect(test_engine)

    tables = set(insp.get_table_names())
    assert "raw_telemetry_records" in tables

    device_cols = {c["name"] for c in insp.get_columns("devices")}
    assert {
        "is_measuring",
        "target_sample_count",
        "collected_in_batch",
        "control_epoch",
        "sample_interval_ms",
        "is_field_soil",
    }.issubset(device_cols)

    session_cols = {c["name"] for c in insp.get_columns("measurement_sessions")}
    assert "is_field_soil" in session_cols

    tel_cols = {c["name"] for c in insp.get_columns("telemetry_records")}
    assert {"raw_start_id", "raw_end_id", "is_field_soil"}.issubset(tel_cols)
    assert "is_clean_for_training" not in tel_cols

    raw_cols = {c["name"] for c in insp.get_columns("raw_telemetry_records")}
    assert {
        "id",
        "device_id",
        "control_epoch",
        "moisture",
        "ph",
        "data_quality",
        "is_field_soil",
        "sample_seq",
        "median_record_id",
        "created_at",
    }.issubset(raw_cols)

    tel_indexes = {idx["name"] for idx in insp.get_indexes("telemetry_records")}
    assert {"idx_telemetry_unpinned", "idx_telemetry_zone_pinned", "idx_telemetry_field_ai"}.issubset(tel_indexes)
    assert "idx_telemetry_clean_training" not in tel_indexes

    raw_indexes = {idx["name"] for idx in insp.get_indexes("raw_telemetry_records")}
    assert {"idx_raw_unconsumed_batch", "idx_raw_device_id_desc", "uq_raw_device_epoch_seq"}.issubset(raw_indexes)

    ai_indexes = {idx["name"] for idx in insp.get_indexes("ai_evaluations")}
    assert "idx_ai_eval_telemetry_created" in ai_indexes


def test_auto_create_tables_defaults_to_false():
    from app.core.config import settings

    assert settings.AUTO_CREATE_TABLES is False
