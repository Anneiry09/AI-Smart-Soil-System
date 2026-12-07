"""
Script làm sạch toàn bộ dữ liệu trong Database (PostgreSQL hoặc SQLite) để bắt đầu đợt đo hiệu chuẩn mới
(nước cất, nước khoáng, mẫu đất sạch).

Cách dùng:
    python scripts/reset_database.py --confirm
    python scripts/reset_database.py --confirm --keep-devices
"""

import argparse
import os
import sys
from typing import Dict

from sqlalchemy import Engine, inspect, text

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from app.core.database import engine as default_engine  # noqa: E402

DATA_TABLES_ORDER = [
    "raw_telemetry_records",
    "care_actions",
    "ai_evaluations",
    "telemetry_records",
    "measurement_sessions",
]

ENTITY_TABLES_ORDER = [
    "devices",
    "zones",
    "farms",
]


def reset_all_data(db_engine: Engine, keep_devices: bool = False) -> Dict[str, int]:
    """
    Xóa sạch dữ liệu trong các bảng và đặt lại bộ đếm ID về 1.
    Trả về số lượng bản ghi đã xóa ở từng bảng.
    """
    existing_tables = set(inspect(db_engine).get_table_names())
    target_tables = list(DATA_TABLES_ORDER)
    if not keep_devices:
        target_tables.extend(ENTITY_TABLES_ORDER)
    tables_to_clear = [t for t in target_tables if t in existing_tables]

    deleted_counts: Dict[str, int] = {}
    dialect = db_engine.dialect.name

    with db_engine.begin() as conn:
        for tbl in tables_to_clear:
            cnt = conn.execute(text(f"SELECT COUNT(*) FROM {tbl}")).scalar() or 0
            deleted_counts[tbl] = int(cnt)

        if not tables_to_clear:
            return deleted_counts

        if dialect == "postgresql":
            joined = ", ".join(tables_to_clear)
            conn.execute(text(f"TRUNCATE TABLE {joined} RESTART IDENTITY CASCADE"))
        else:
            for tbl in tables_to_clear:
                conn.execute(text(f"DELETE FROM {tbl}"))
            if "sqlite_sequence" in existing_tables:
                for tbl in tables_to_clear:
                    conn.execute(text("DELETE FROM sqlite_sequence WHERE name = :t"), {"t": tbl})

        if keep_devices and "devices" in existing_tables:
            device_cols = {c["name"] for c in inspect(conn).get_columns("devices")}
            if {"is_measuring", "target_sample_count", "collected_in_batch", "control_epoch"}.issubset(device_cols):
                conn.execute(
                    text(
                        "UPDATE devices SET is_measuring = FALSE, target_sample_count = NULL, "
                        "collected_in_batch = 0, control_epoch = control_epoch + 1"
                    )
                )

    return deleted_counts


def main() -> None:
    parser = argparse.ArgumentParser(description="Xóa sạch toàn bộ dữ liệu trong Database (yêu cầu --confirm).")
    parser.add_argument("--confirm", action="store_true", help="Bắt buộc xác nhận trước khi xóa dữ liệu")
    parser.add_argument("--keep-devices", action="store_true", help="Giữ lại danh sách devices/zones/farms")
    args = parser.parse_args()

    if not args.confirm:
        print("[ABORT] Vui lòng truyền thêm cờ --confirm để xác nhận xóa toàn bộ dữ liệu!")
        sys.exit(1)

    summary = reset_all_data(default_engine, keep_devices=args.keep_devices)
    print(f"[OK] Đã làm sạch Database ({default_engine.dialect.name}):", summary)


if __name__ == "__main__":
    main()
