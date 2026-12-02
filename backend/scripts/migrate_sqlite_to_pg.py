"""
Script di trú dữ liệu không mất dữ liệu (Zero-Data-Loss) từ SQLite (soil_system.db) sang PostgreSQL.
- Bảo toàn ID bản ghi cũ và tự động reset sequence trên PostgreSQL.
- Chuẩn hóa múi giờ UTC (naive datetime -> TIMESTAMPTZ UTC).
- Tự động khởi tạo bản ghi Device mặc định và gắn cờ data_quality qua quality.py.
- Hỗ trợ --dry-run và chạy lại nhiều lần an toàn (idempotent).
"""

import argparse
import os
import sqlite3
import sys
from collections import Counter
from datetime import datetime, timezone
from typing import Any, Dict

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.core.database import Base  # noqa: E402
import app.modules.farms.models  # noqa: E402, F401
import app.modules.telemetry.models  # noqa: E402, F401
import app.modules.telemetry.session_models  # noqa: E402, F401
import app.modules.soil_ai.models  # noqa: E402, F401
from app.modules.farms.models import Device  # noqa: E402
from app.modules.telemetry.models import TelemetryRecord  # noqa: E402
from app.modules.telemetry.quality import classify_telemetry_quality  # noqa: E402


def _parse_utc_timestamp(raw_val: Any) -> datetime:
    if isinstance(raw_val, datetime):
        return raw_val if raw_val.tzinfo else raw_val.replace(tzinfo=timezone.utc)
    if raw_val:
        text_val = str(raw_val).strip().replace(" ", "T")
        if text_val.endswith("Z"):
            text_val = text_val[:-1] + "+00:00"
        dt = datetime.fromisoformat(text_val)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def migrate_sqlite_to_target(sqlite_path: str, target_url: str, dry_run: bool = False) -> Dict[str, Any]:
    if not os.path.exists(sqlite_path):
        raise FileNotFoundError(f"Không tìm thấy tệp SQLite nguồn: {sqlite_path}")

    src_conn = sqlite3.connect(sqlite_path)
    src_conn.row_factory = sqlite3.Row
    rows = src_conn.execute(
        "SELECT id, device_id, moisture, temperature, ec, ph, nitrogen, phosphorus, potassium, created_at "
        "FROM telemetry_records ORDER BY id ASC"
    ).fetchall()
    src_conn.close()

    quality_counter: Counter[str] = Counter()
    for row in rows:
        q, _ = classify_telemetry_quality(
            moisture=float(row["moisture"]),
            temperature=float(row["temperature"]),
            ec=float(row["ec"]),
            ph=float(row["ph"]),
            n=row["nitrogen"],
            p=row["phosphorus"],
            k=row["potassium"],
            environment_type=None,
        )
        quality_counter[q] += 1

    if dry_run:
        return {
            "source_count": len(rows),
            "migrated_count": 0,
            "skipped_existing": 0,
            "devices_created": 0,
            "quality_breakdown": dict(quality_counter),
            "dry_run": True,
        }

    target_engine = create_engine(target_url)
    Base.metadata.create_all(bind=target_engine)
    TargetSession = sessionmaker(autocommit=False, autoflush=False, bind=target_engine)

    migrated = 0
    skipped = 0
    devices_created = 0

    with TargetSession() as db:
        existing_ids = {r[0] for r in db.query(TelemetryRecord.id).all()}
        existing_devices = {d.device_id: d for d in db.query(Device).all()}
        latest_seen_map: Dict[str, datetime] = {}

        batch = []
        for row in rows:
            rec_id = int(row["id"])
            dev_id = str(row["device_id"])
            ts = _parse_utc_timestamp(row["created_at"])

            if dev_id not in latest_seen_map or ts > latest_seen_map[dev_id]:
                latest_seen_map[dev_id] = ts

            if dev_id not in existing_devices:
                dev = Device(device_id=dev_id, name=dev_id, calibration_config={})
                db.add(dev)
                db.flush()
                existing_devices[dev_id] = dev
                devices_created += 1

            if rec_id in existing_ids:
                skipped += 1
                continue

            q, is_clean = classify_telemetry_quality(
                moisture=float(row["moisture"]),
                temperature=float(row["temperature"]),
                ec=float(row["ec"]),
                ph=float(row["ph"]),
                n=row["nitrogen"],
                p=row["phosphorus"],
                k=row["potassium"],
                environment_type=None,
            )

            batch.append(
                TelemetryRecord(
                    id=rec_id,
                    device_id=dev_id,
                    moisture=float(row["moisture"]),
                    temperature=float(row["temperature"]),
                    ec=float(row["ec"]),
                    ph=float(row["ph"]),
                    nitrogen=float(row["nitrogen"]) if row["nitrogen"] is not None else None,
                    phosphorus=float(row["phosphorus"]) if row["phosphorus"] is not None else None,
                    potassium=float(row["potassium"]) if row["potassium"] is not None else None,
                    data_quality=q,
                    is_clean_for_training=is_clean,
                    created_at=ts,
                )
            )
            migrated += 1

            if len(batch) >= 500:
                db.add_all(batch)
                db.flush()
                batch.clear()

        if batch:
            db.add_all(batch)

        for dev_id, last_ts in latest_seen_map.items():
            dev_obj = existing_devices[dev_id]
            if dev_obj.last_seen_at is None:
                dev_obj.last_seen_at = last_ts

        db.commit()

    if target_url.startswith("postgresql"):
        with target_engine.begin() as conn:
            conn.execute(
                text(
                    "SELECT setval(pg_get_serial_sequence('telemetry_records', 'id'), "
                    "COALESCE((SELECT MAX(id) FROM telemetry_records), 1))"
                )
            )

    target_engine.dispose()
    return {
        "source_count": len(rows),
        "migrated_count": migrated,
        "skipped_existing": skipped,
        "devices_created": devices_created,
        "quality_breakdown": dict(quality_counter),
        "dry_run": False,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Migrate SQLite telemetry_records to PostgreSQL.")
    parser.add_argument("--sqlite-path", required=True, help="Đường dẫn tới tệp soil_system.db nguồn")
    parser.add_argument("--target-url", required=True, help="SQLAlchemy DATABASE_URL đích (PostgreSQL)")
    parser.add_argument("--dry-run", action="store_true", help="Chỉ kiểm tra thống kê, không ghi DB")
    args = parser.parse_args()

    result = migrate_sqlite_to_target(args.sqlite_path, args.target_url, dry_run=args.dry_run)
    print("Migration Summary:", result)


if __name__ == "__main__":
    main()
