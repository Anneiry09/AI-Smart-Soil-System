from sqlalchemy.orm import sessionmaker

from app.modules.farms.models import Device
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord
from app.modules.telemetry.quality import classify_telemetry_quality, resolve_is_field_soil


def test_distilled_and_mineral_water_marked_non_field_with_valid_quality():
    q_dist = classify_telemetry_quality(99.5, 26.0, 0.0, 7.0, 0.0, 0.0, 0.0, "water_distilled")
    assert q_dist == "VALID"
    assert resolve_is_field_soil(None, "water_distilled") is False

    q_min = classify_telemetry_quality(99.5, 26.0, 180.0, 7.2, 5.0, 2.0, 4.0, "water_mineral")
    assert q_min == "VALID"
    assert resolve_is_field_soil(None, "water_mineral") is False


def test_reset_all_data_clears_tables_and_resets_ids(test_engine):
    from scripts.reset_database import reset_all_data

    Session = sessionmaker(bind=test_engine)

    with Session() as db:
        db.add(Device(device_id="ESP32_RESET_1", name="Node 1"))
        db.flush()
        db.add(
            RawTelemetryRecord(
                device_id="ESP32_RESET_1", moisture=55.0, temperature=28.0, ec=600.0, ph=6.5
            )
        )
        db.add(
            TelemetryRecord(
                device_id="ESP32_RESET_1", moisture=55.0, temperature=28.0, ec=600.0, ph=6.5
            )
        )
        db.commit()

    summary = reset_all_data(test_engine, keep_devices=False)
    assert summary["raw_telemetry_records"] == 1
    assert summary["telemetry_records"] == 1
    assert summary["devices"] == 1

    with Session() as db:
        assert db.query(RawTelemetryRecord).count() == 0
        assert db.query(TelemetryRecord).count() == 0
        assert db.query(Device).count() == 0

        # Kiểm chứng RESTART IDENTITY đã đặt lại sequence về 1
        new_dev = Device(device_id="ESP32_RESET_2", name="Node 2")
        db.add(new_dev)
        db.commit()
        assert new_dev.id == 1

    reset_all_data(test_engine, keep_devices=False)
