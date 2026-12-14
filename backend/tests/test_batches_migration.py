"""Kiểm thử ORM SoilBatch, RawTelemetryRecord timing/batch fields và SQL backfill migration 0009."""

import importlib.util
from datetime import datetime, timezone
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from app.modules.farms.models import Device
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord

MIGRATION_0009_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0009_soil_batches_and_raw_timing.py"
)


def _load_migration_0009():
    spec = importlib.util.spec_from_file_location("migration_0009", MIGRATION_0009_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _create_device(db_session, device_id: str = "esp32-batch-01") -> Device:
    dev = Device(device_id=device_id, name=f"Device {device_id}")
    db_session.add(dev)
    db_session.flush()
    return dev


def test_soil_batch_orm_and_unique_constraint(db_session):
    _create_device(db_session, "esp32-uniq-01")

    batch1 = SoilBatch(
        device_id="esp32-uniq-01",
        control_epoch=10,
        batch_seq=0,
    )
    db_session.add(batch1)
    db_session.commit()
    db_session.refresh(batch1)

    assert batch1.id is not None
    assert batch1.mode == "SINGLE_BATCH"
    assert batch1.sample_status == "COLLECTING"
    assert batch1.location_status == "UNLOCATED"
    assert batch1.created_at is not None
    assert batch1.updated_at is not None

    # Cùng device_id + control_epoch nhưng khác batch_seq thì hợp lệ
    batch_seq_1 = SoilBatch(
        device_id="esp32-uniq-01",
        control_epoch=10,
        batch_seq=1,
        mode="CONTINUOUS",
    )
    db_session.add(batch_seq_1)
    db_session.commit()

    # Trùng (device_id, control_epoch, batch_seq) phải ném IntegrityError
    dup = SoilBatch(
        device_id="esp32-uniq-01",
        control_epoch=10,
        batch_seq=0,
    )
    db_session.add(dup)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def test_raw_telemetry_batch_and_timing_fields(db_session):
    _create_device(db_session, "esp32-raw-01")

    batch = SoilBatch(
        device_id="esp32-raw-01",
        control_epoch=2,
        batch_seq=3,
        sample_status="COLLECTING",
    )
    db_session.add(batch)
    db_session.commit()
    db_session.refresh(batch)

    measured_ts = datetime(2026, 12, 13, 10, 0, 0, tzinfo=timezone.utc)
    received_ts = datetime(2026, 12, 13, 10, 0, 2, tzinfo=timezone.utc)

    raw = RawTelemetryRecord(
        device_id="esp32-raw-01",
        batch_id=batch.id,
        control_epoch=2,
        batch_seq=3,
        moisture=45.2,
        temperature=27.5,
        ec=420.0,
        ph=6.4,
        nitrogen=22.0,
        phosphorus=15.0,
        potassium=110.0,
        measured_at=measured_ts,
        received_at=received_ts,
    )
    db_session.add(raw)
    db_session.commit()
    db_session.refresh(raw)

    assert raw.batch_id == batch.id
    assert raw.batch_seq == 3
    assert raw.measured_at == measured_ts
    assert raw.received_at == received_ts


def test_migration_0009_backfill_rules(db_session):
    mod = _load_migration_0009()
    assert mod.revision == "0009_soil_batches_and_raw_timing"
    assert mod.down_revision == "0008_sample_interval_5000ms"

    _create_device(db_session, "esp32-bf-01")
    ts = datetime(2026, 12, 1, 8, 30, 0, tzinfo=timezone.utc)

    # 1) manual_pin -> CONFIRMED + coord_source = 'manual_pin'
    rec_manual = TelemetryRecord(
        device_id="esp32-bf-01",
        moisture=40.0,
        temperature=26.0,
        ec=300.0,
        ph=6.5,
        latitude=10.771,
        longitude=106.701,
        location_source="manual_pin",
        gps_accuracy_m=None,
        created_at=ts,
    )
    # 2) mobile_gps accuracy 8m -> CONFIRMED + coord_source = 'gps_filtered'
    rec_mobile_gps = TelemetryRecord(
        device_id="esp32-bf-01",
        moisture=41.0,
        temperature=26.5,
        ec=310.0,
        ph=6.6,
        latitude=10.772,
        longitude=106.702,
        location_source="mobile_gps",
        gps_accuracy_m=8.0,
        created_at=ts,
    )
    # 3) web_gps accuracy 120m -> UNLOCATED (lat/lon/accuracy_m/coord_source = NULL)
    rec_web_low_acc = TelemetryRecord(
        device_id="esp32-bf-01",
        moisture=42.0,
        temperature=27.0,
        ec=320.0,
        ph=6.7,
        latitude=10.773,
        longitude=106.703,
        location_source="web_gps",
        gps_accuracy_m=120.0,
        created_at=ts,
    )
    # 4) ip_geo -> UNLOCATED ngay cả khi accuracy thấp
    rec_ip_geo = TelemetryRecord(
        device_id="esp32-bf-01",
        moisture=43.0,
        temperature=27.5,
        ec=330.0,
        ph=6.8,
        latitude=10.774,
        longitude=106.704,
        location_source="ip_geo",
        gps_accuracy_m=5.0,
        created_at=ts,
    )
    db_session.add_all([rec_manual, rec_mobile_gps, rec_web_low_acc, rec_ip_geo])
    db_session.flush()

    raw_linked = RawTelemetryRecord(
        device_id="esp32-bf-01",
        control_epoch=1,
        moisture=40.0,
        temperature=26.0,
        ec=300.0,
        ph=6.5,
        median_record_id=rec_manual.id,
        measured_at=None,
        created_at=ts,
    )
    db_session.add(raw_linked)
    db_session.commit()

    # Chạy SQL backfill trực tiếp từ migration 0009
    mod.run_backfill(db_session)
    db_session.commit()

    batches = {
        b.telemetry_record_id: b
        for b in db_session.query(SoilBatch).filter(SoilBatch.device_id == "esp32-bf-01").all()
    }
    assert len(batches) == 4

    b_manual = batches[rec_manual.id]
    assert b_manual.control_epoch == -rec_manual.id
    assert b_manual.batch_seq == 0
    assert b_manual.mode == "SINGLE_BATCH"
    assert b_manual.sample_status == "READY"
    assert b_manual.location_status == "CONFIRMED"
    assert b_manual.lat == pytest.approx(10.771)
    assert b_manual.lon == pytest.approx(106.701)
    assert b_manual.accuracy_m is None
    assert b_manual.coord_source == "manual_pin"
    assert b_manual.started_at == ts
    assert b_manual.completed_at == ts

    b_mobile = batches[rec_mobile_gps.id]
    assert b_mobile.location_status == "CONFIRMED"
    assert b_mobile.lat == pytest.approx(10.772)
    assert b_mobile.lon == pytest.approx(106.702)
    assert b_mobile.accuracy_m == pytest.approx(8.0)
    assert b_mobile.coord_source == "gps_filtered"

    b_web = batches[rec_web_low_acc.id]
    assert b_web.location_status == "UNLOCATED"
    assert b_web.lat is None
    assert b_web.lon is None
    assert b_web.accuracy_m is None
    assert b_web.coord_source is None

    b_ip = batches[rec_ip_geo.id]
    assert b_ip.location_status == "UNLOCATED"
    assert b_ip.lat is None
    assert b_ip.lon is None
    assert b_ip.accuracy_m is None
    assert b_ip.coord_source is None

    # Kiểm tra raw_telemetry_records được backfill measured_at và batch_id
    db_session.refresh(raw_linked)
    assert raw_linked.measured_at == ts
    assert raw_linked.batch_id == b_manual.id

    # Idempotency: chạy lại lần 2 không tạo bản ghi trùng
    mod.run_backfill(db_session)
    db_session.commit()
    assert db_session.query(SoilBatch).filter(SoilBatch.device_id == "esp32-bf-01").count() == 4
