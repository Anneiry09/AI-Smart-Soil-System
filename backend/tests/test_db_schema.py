import pytest
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import Base, build_engine_kwargs


def test_sqlite_engine_kwargs_sets_check_same_thread():
    kwargs = build_engine_kwargs("sqlite:///./test.db")
    assert kwargs["connect_args"] == {"check_same_thread": False}
    assert "pool_size" not in kwargs


def test_postgres_engine_kwargs_sets_bounded_pool():
    kwargs = build_engine_kwargs("postgresql+psycopg://soil:pass@localhost:5432/smart_soil")
    assert kwargs["pool_pre_ping"] is True
    assert kwargs["pool_size"] == 5
    assert kwargs["max_overflow"] == 5
    assert kwargs["pool_recycle"] == 1800


def test_all_seven_tables_created():
    import app.modules.farms.models  # noqa: F401
    import app.modules.telemetry.models  # noqa: F401
    import app.modules.telemetry.session_models  # noqa: F401
    import app.modules.soil_ai.models  # noqa: F401

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=eng)
    tables = set(inspect(eng).get_table_names())
    expected = {
        "farms",
        "zones",
        "devices",
        "measurement_sessions",
        "telemetry_records",
        "ai_evaluations",
        "care_actions",
    }
    assert expected.issubset(tables)


def test_partial_unique_active_session_per_device():
    from app.modules.farms.models import Device
    from app.modules.telemetry.session_models import MeasurementSession

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng)
    with Session() as db:
        db.add(Device(device_id="ESP32_SOIL_01", name="Node 01"))
        db.commit()

        db.add(MeasurementSession(device_id="ESP32_SOIL_01", session_name="S1", environment_type="soil_dry", is_active=True))
        db.commit()

        db.add(MeasurementSession(device_id="ESP32_SOIL_01", session_name="S2", environment_type="soil_moist", is_active=True))
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

        # Closed sessions can coexist
        db.add(MeasurementSession(device_id="ESP32_SOIL_01", session_name="S3", environment_type="water_tap", is_active=False))
        db.commit()


def test_raw_extreme_values_persist_without_check_error():
    from app.modules.farms.models import Device
    from app.modules.telemetry.models import TelemetryRecord

    eng = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng)
    with Session() as db:
        db.add(Device(device_id="ESP32_ERR", name="Node Err"))
        db.commit()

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
            is_clean_for_training=False,
        )
        db.add(rec)
        db.commit()
        assert rec.id is not None
        assert rec.moisture == 6553.5


def test_raw_telemetry_table_and_device_control_columns_exist():
    import app.modules.farms.models  # noqa: F401
    import app.modules.telemetry.models  # noqa: F401

    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    insp = inspect(eng)

    tables = set(insp.get_table_names())
    assert "raw_telemetry_records" in tables

    device_cols = {c["name"] for c in insp.get_columns("devices")}
    assert {
        "is_measuring",
        "target_sample_count",
        "collected_in_batch",
        "control_epoch",
        "sample_interval_ms",
    }.issubset(device_cols)

    tel_cols = {c["name"] for c in insp.get_columns("telemetry_records")}
    assert {"raw_start_id", "raw_end_id"}.issubset(tel_cols)

    raw_cols = {c["name"] for c in insp.get_columns("raw_telemetry_records")}
    assert {
        "id",
        "device_id",
        "control_epoch",
        "moisture",
        "ph",
        "data_quality",
        "median_record_id",
        "created_at",
    }.issubset(raw_cols)
