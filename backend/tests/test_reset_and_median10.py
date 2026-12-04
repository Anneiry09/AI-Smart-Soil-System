from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
import app.modules.farms.models  # noqa: F401
import app.modules.telemetry.models  # noqa: F401
import app.modules.telemetry.session_models  # noqa: F401
import app.modules.soil_ai.models  # noqa: F401
from app.modules.farms.models import Device
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from app.modules.telemetry.quality import classify_telemetry_quality


def test_distilled_and_mineral_water_classified_as_test_env():
    q_dist, clean_dist = classify_telemetry_quality(99.5, 26.0, 0.0, 7.0, 0.0, 0.0, 0.0, "water_distilled")
    assert q_dist == "TEST_ENV"
    assert clean_dist is False

    q_min, clean_min = classify_telemetry_quality(99.5, 26.0, 180.0, 7.2, 5.0, 2.0, 4.0, "water_mineral")
    assert q_min == "TEST_ENV"
    assert clean_min is False


def test_reset_all_data_clears_tables_and_resets_ids(tmp_path):
    from scripts.reset_database import reset_all_data

    db_file = tmp_path / "reset_test.db"
    eng = create_engine(f"sqlite:///{db_file}")
    Base.metadata.create_all(bind=eng)
    Session = sessionmaker(bind=eng)

    with Session() as db:
        db.add(Device(device_id="ESP32_RESET_1", name="Node 1"))
        db.flush()
        db.add(RawTelemetryRecord(
            device_id="ESP32_RESET_1", moisture=55.0, temperature=28.0, ec=600.0, ph=6.5
        ))
        db.add(TelemetryRecord(
            device_id="ESP32_RESET_1", moisture=55.0, temperature=28.0, ec=600.0, ph=6.5
        ))
        db.commit()

    summary = reset_all_data(eng, keep_devices=False)
    assert summary["raw_telemetry_records"] == 1
    assert summary["telemetry_records"] == 1
    assert summary["devices"] == 1

    with Session() as db:
        assert db.query(RawTelemetryRecord).count() == 0
        assert db.query(TelemetryRecord).count() == 0
        assert db.query(Device).count() == 0
    eng.dispose()
