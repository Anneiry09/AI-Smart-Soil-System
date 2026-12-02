from datetime import timezone
from sqlalchemy import create_engine, text
from app.modules.telemetry.models import TelemetryRecord
from sqlalchemy.orm import sessionmaker


def test_migrate_preserves_ids_creates_devices_and_tags_quality(tmp_path):
    from scripts.migrate_sqlite_to_pg import migrate_sqlite_to_target

    src_db = tmp_path / "old.db"
    dst_db = tmp_path / "new.db"

    src_eng = create_engine(f"sqlite:///{src_db}")
    with src_eng.begin() as conn:
        conn.execute(text("""
            CREATE TABLE telemetry_records (
                id INTEGER PRIMARY KEY, device_id TEXT, moisture REAL,
                temperature REAL, ec REAL, ph REAL,
                nitrogen REAL, phosphorus REAL, potassium REAL, created_at TEXT
            )
        """))
        conn.execute(text(
            "INSERT INTO telemetry_records VALUES "
            "(10, 'ESP32_SOIL_01', 55.0, 28.0, 650.0, 6.5, 45.0, 25.0, 80.0, '2026-11-19 01:08:28')"
        ))
        conn.execute(text(
            "INSERT INTO telemetry_records VALUES "
            "(11, 'ESP32_SOIL_01', 100.0, -40.0, 20000.0, 14.0, 0.0, 0.0, 0.0, '2026-11-19 02:00:00')"
        ))
    src_eng.dispose()

    # Dry-run không được ghi dữ liệu vào đích
    dry_summary = migrate_sqlite_to_target(str(src_db), f"sqlite:///{dst_db}", dry_run=True)
    assert dry_summary["source_count"] == 2
    assert dry_summary["migrated_count"] == 0

    # Chạy thật
    summary = migrate_sqlite_to_target(str(src_db), f"sqlite:///{dst_db}", dry_run=False)
    assert summary["source_count"] == 2
    assert summary["migrated_count"] == 2
    assert summary["devices_created"] == 1
    assert summary["quality_breakdown"]["VALID"] == 1
    assert summary["quality_breakdown"]["HARDWARE_ERROR"] == 1

    # Chạy lại lần 2 phải idempotent (không trùng lặp, skipped = 2)
    rerun = migrate_sqlite_to_target(str(src_db), f"sqlite:///{dst_db}", dry_run=False)
    assert rerun["migrated_count"] == 0
    assert rerun["skipped_existing"] == 2

    dst_eng = create_engine(f"sqlite:///{dst_db}")
    with sessionmaker(bind=dst_eng)() as db:
        r10 = db.query(TelemetryRecord).filter(TelemetryRecord.id == 10).first()
        assert r10 is not None
        assert r10.data_quality == "VALID"
        assert r10.created_at.year == 2026
    dst_eng.dispose()
