import json
import os
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime
from typing import Any, Dict, Generator, List, Optional, Tuple

from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.engine.url import make_url
from sqlalchemy.orm import sessionmaker

from app.core.config import settings


def ensure_sqlite_parent_dir(db_url: str) -> None:
    if "sqlite" in db_url:
        try:
            url_obj = make_url(db_url)
            if url_obj.database and url_obj.database != ":memory:":
                db_dir = os.path.dirname(os.path.abspath(url_obj.database))
                if db_dir:
                    os.makedirs(db_dir, exist_ok=True)
        except Exception:
            pass


def create_configured_engine(db_url: str) -> Engine:
    """Khởi tạo SQLAlchemy Engine chuẩn hóa cho SQLite WAL, MySQL 8+ và Microsoft SQL Server."""
    if db_url.startswith("sqlite"):
        ensure_sqlite_parent_dir(db_url)
        eng = create_engine(
            db_url,
            connect_args={"check_same_thread": False},
            echo=False,
        )

        @event.listens_for(eng, "connect")
        def _set_sqlite_pragma(dbapi_connection, connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA journal_mode=WAL;")
            cursor.execute("PRAGMA synchronous=NORMAL;")
            cursor.execute("PRAGMA foreign_keys=ON;")
            cursor.close()

        return eng

    return create_engine(
        db_url,
        pool_pre_ping=True,
        pool_recycle=3600,
        pool_size=10,
        max_overflow=20,
        echo=False,
    )


def ensure_sqlite_migrations(eng: Engine) -> None:
    """
    Tự động bổ sung các cột mới vào bảng cũ trên SQLite, MySQL và SQL Server
    (chỉ thêm cột còn thiếu, giữ nguyên 100% dữ liệu đã thu thập trước đó).
    """
    dialect = eng.dialect.name.lower()
    inspector = inspect(eng)
    existing_tables = set(inspector.get_table_names())

    with eng.begin() as conn:
        if dialect == "sqlite" and "telemetry_records" in existing_tables:
            cols = {c["name"] for c in inspector.get_columns("telemetry_records")}
            if "record_uuid" not in cols:
                conn.execute(text("ALTER TABLE telemetry_records ADD COLUMN record_uuid VARCHAR(64)"))
            if "quality_flag" not in cols:
                conn.execute(
                    text("ALTER TABLE telemetry_records ADD COLUMN quality_flag VARCHAR(24) DEFAULT 'VALID'")
                )

        if "measurement_samples" in existing_tables:
            sample_cols = {c["name"] for c in inspector.get_columns("measurement_samples")}
            if dialect == "mssql":
                spatial_ddl = [
                    ("zone_name", "ALTER TABLE dbo.measurement_samples ADD zone_name NVARCHAR(150) NULL"),
                    ("point_label", "ALTER TABLE dbo.measurement_samples ADD point_label NVARCHAR(120) NULL"),
                    ("latitude", "ALTER TABLE dbo.measurement_samples ADD latitude FLOAT NULL"),
                    ("longitude", "ALTER TABLE dbo.measurement_samples ADD longitude FLOAT NULL"),
                    ("gps_accuracy_m", "ALTER TABLE dbo.measurement_samples ADD gps_accuracy_m FLOAT NULL"),
                ]
            elif dialect == "mysql":
                spatial_ddl = [
                    ("zone_name", "ALTER TABLE measurement_samples ADD COLUMN zone_name VARCHAR(150) NULL"),
                    ("point_label", "ALTER TABLE measurement_samples ADD COLUMN point_label VARCHAR(120) NULL"),
                    ("latitude", "ALTER TABLE measurement_samples ADD COLUMN latitude DOUBLE NULL"),
                    ("longitude", "ALTER TABLE measurement_samples ADD COLUMN longitude DOUBLE NULL"),
                    ("gps_accuracy_m", "ALTER TABLE measurement_samples ADD COLUMN gps_accuracy_m DOUBLE NULL"),
                ]
            else:
                spatial_ddl = [
                    ("zone_name", "ALTER TABLE measurement_samples ADD COLUMN zone_name VARCHAR(150)"),
                    ("point_label", "ALTER TABLE measurement_samples ADD COLUMN point_label VARCHAR(120)"),
                    ("latitude", "ALTER TABLE measurement_samples ADD COLUMN latitude FLOAT"),
                    ("longitude", "ALTER TABLE measurement_samples ADD COLUMN longitude FLOAT"),
                    ("gps_accuracy_m", "ALTER TABLE measurement_samples ADD COLUMN gps_accuracy_m FLOAT"),
                ]
            for col_name, ddl in spatial_ddl:
                if col_name not in sample_cols:
                    conn.execute(text(ddl))


class DualStorageManager:
    """
    Bộ điều phối lưu trữ đa tầng:
    - 2 Kho lưu trữ chính song song (Dual Primary): MySQL 8+ & Microsoft SQL Server.
    - 1 Kho lưu trữ phụ Offline (Secondary Storage): SQLite WAL (offline_buffer.db)
      với 2 cờ đồng bộ độc lập (synced_mysql, synced_mssql).
    Khi mất mạng hoặc 1 trong 2 DB chính tạm ngắt, dữ liệu tự động lưu vào SQLite phụ.
    Khi có mạng trở lại, gọi sync_pending_to_primaries() sẽ đẩy bù sang đúng kho còn thiếu
    (chống trùng lặp tuyệt đối nhờ UNIQUE record_uuid) và ghi nhật ký vào sync_audit_logs.
    """

    def __init__(
        self,
        mysql_url: Optional[str] = None,
        mssql_url: Optional[str] = None,
        offline_db_path: Optional[str] = None,
        auto_connect: Optional[bool] = None,
    ):
        explicit_urls = (mysql_url is not None) or (mssql_url is not None)
        self.mysql_url = mysql_url if mysql_url is not None else settings.EFFECTIVE_MYSQL_URL
        self.mssql_url = mssql_url if mssql_url is not None else settings.EFFECTIVE_MSSQL_URL
        self.offline_db_path = offline_db_path or settings.OFFLINE_BUFFER_DB_PATH

        self.primary_engines: Dict[str, Optional[Engine]] = {"mysql": None, "mssql": None}
        self.primary_sessions: Dict[str, Optional[sessionmaker]] = {"mysql": None, "mssql": None}
        self.primary_errors: Dict[str, Optional[str]] = {"mysql": None, "mssql": None}

        self._init_offline_queue_db()
        should_connect = auto_connect if auto_connect is not None else (explicit_urls or settings.ENABLE_DUAL_DB)
        if should_connect:
            self._connect_primaries()
        else:
            self.primary_errors["mysql"] = "Dual-DB đang tắt (ENABLE_DUAL_DB=false)"
            self.primary_errors["mssql"] = "Dual-DB đang tắt (ENABLE_DUAL_DB=false)"

    @contextmanager
    def _get_offline_conn(self) -> Generator[sqlite3.Connection, None, None]:
        os.makedirs(os.path.dirname(os.path.abspath(self.offline_db_path)), exist_ok=True)
        conn = sqlite3.connect(self.offline_db_path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        try:
            yield conn
        finally:
            conn.close()

    def _init_offline_queue_db(self) -> None:
        with self._get_offline_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS offline_sync_queue (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    record_uuid TEXT NOT NULL UNIQUE,
                    record_type TEXT NOT NULL,
                    device_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    synced_mysql INTEGER NOT NULL DEFAULT 0,
                    synced_mssql INTEGER NOT NULL DEFAULT 0,
                    synced_mysql_at TEXT,
                    synced_mssql_at TEXT,
                    last_error TEXT
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_queue_sync_flags ON offline_sync_queue (synced_mysql, synced_mssql);"
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS local_sync_audit (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    sync_batch_id TEXT NOT NULL,
                    target_db TEXT NOT NULL,
                    records_synced INTEGER NOT NULL DEFAULT 0,
                    records_skipped INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    error_message TEXT,
                    synced_at TEXT NOT NULL
                );
                """
            )
            conn.commit()

    def _connect_single_primary(self, name: str, url: str) -> None:
        if not url:
            self.primary_engines[name] = None
            self.primary_sessions[name] = None
            self.primary_errors[name] = "Chưa cấu hình chuỗi kết nối"
            return

        try:
            eng = create_configured_engine(url)
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
            self.primary_engines[name] = eng
            self.primary_sessions[name] = sessionmaker(autocommit=False, autoflush=False, bind=eng)
            self.primary_errors[name] = None
        except Exception as exc:
            self.primary_engines[name] = None
            self.primary_sessions[name] = None
            self.primary_errors[name] = str(exc)

    def _connect_primaries(self) -> None:
        self._connect_single_primary("mysql", self.mysql_url)
        self._connect_single_primary("mssql", self.mssql_url)

    def init_primary_schemas(self, base_metadata) -> None:
        for name, eng in self.primary_engines.items():
            if eng is not None:
                try:
                    base_metadata.create_all(bind=eng)
                    ensure_sqlite_migrations(eng)
                except Exception as exc:
                    self.primary_errors[name] = f"Schema init error: {exc}"

    def is_target_online(self, target: str) -> bool:
        eng = self.primary_engines.get(target)
        if eng is None:
            return False
        try:
            with eng.connect() as conn:
                conn.execute(text("SELECT 1"))
            self.primary_errors[target] = None
            return True
        except Exception as exc:
            self.primary_errors[target] = str(exc)
            return False

    def reconnect_primaries(self, base_metadata=None) -> Dict[str, bool]:
        self._connect_primaries()
        if base_metadata is not None:
            self.init_primary_schemas(base_metadata)
        return {
            "mysql": self.is_target_online("mysql"),
            "mssql": self.is_target_online("mssql"),
        }

    def _insert_record_into_engine(
        self,
        target: str,
        record_type: str,
        payload: Dict[str, Any],
    ) -> Tuple[bool, Optional[str]]:
        sess_factory = self.primary_sessions.get(target)
        if sess_factory is None:
            return False, self.primary_errors.get(target) or f"{target} chưa kết nối"

        from app.modules.farms.models import Device
        from app.modules.telemetry.models import MeasurementSample, TelemetryRecord

        db = sess_factory()
        try:
            rec_uuid = payload["record_uuid"]
            created_at = payload.get("created_at")
            if isinstance(created_at, str):
                created_at = datetime.fromisoformat(created_at)
            elif created_at is None:
                created_at = datetime.utcnow()

            if record_type == "telemetry":
                exists = (
                    db.query(TelemetryRecord.id)
                    .filter(TelemetryRecord.record_uuid == rec_uuid)
                    .first()
                )
                if not exists:
                    if not db.query(Device.device_id).filter(Device.device_id == payload["device_id"]).first():
                        db.add(Device(device_id=payload["device_id"], name=payload["device_id"], calibration_config={}))
                        db.flush()
                    db.add(
                        TelemetryRecord(
                            record_uuid=rec_uuid,
                            device_id=payload["device_id"],
                            moisture=round(float(payload["moisture"]), 2),
                            temperature=round(float(payload["temperature"]), 2),
                            ec=round(float(payload["ec"]), 2),
                            ph=round(float(payload["ph"]), 2),
                            nitrogen=round(float(payload["nitrogen"]), 2)
                            if payload.get("nitrogen") is not None
                            else None,
                            phosphorus=round(float(payload["phosphorus"]), 2)
                            if payload.get("phosphorus") is not None
                            else None,
                            potassium=round(float(payload["potassium"]), 2)
                            if payload.get("potassium") is not None
                            else None,
                            data_quality=payload.get("data_quality") or payload.get("quality_flag", "VALID"),
                            created_at=created_at,
                        )
                    )
                    db.commit()
                return True, None

            if record_type == "measurement_sample":
                exists = (
                    db.query(MeasurementSample.id)
                    .filter(MeasurementSample.record_uuid == rec_uuid)
                    .first()
                )
                if not exists:
                    db.add(
                        MeasurementSample(
                            record_uuid=rec_uuid,
                            device_id=payload["device_id"],
                            farm_owner=payload["farm_owner"],
                            zone_name=payload.get("zone_name"),
                            point_label=payload.get("point_label"),
                            latitude=round(float(payload["latitude"]), 7)
                            if payload.get("latitude") is not None
                            else None,
                            longitude=round(float(payload["longitude"]), 7)
                            if payload.get("longitude") is not None
                            else None,
                            gps_accuracy_m=round(float(payload["gps_accuracy_m"]), 2)
                            if payload.get("gps_accuracy_m") is not None
                            else None,
                            sample_type=payload["sample_type"],
                            environment_detail=payload.get("environment_detail"),
                            moisture=round(float(payload["moisture"]), 2),
                            temperature=round(float(payload["temperature"]), 2),
                            ec=round(float(payload["ec"]), 2),
                            ph=round(float(payload["ph"]), 2),
                            nitrogen=round(float(payload["nitrogen"]), 2)
                            if payload.get("nitrogen") is not None
                            else None,
                            phosphorus=round(float(payload["phosphorus"]), 2)
                            if payload.get("phosphorus") is not None
                            else None,
                            potassium=round(float(payload["potassium"]), 2)
                            if payload.get("potassium") is not None
                            else None,
                            auto_condition_tags=payload.get("auto_condition_tags", ""),
                            confirmed_condition_tags=payload.get("confirmed_condition_tags"),
                            condition_summary=payload.get("condition_summary", ""),
                            note=payload.get("note"),
                            created_at=created_at,
                        )
                    )
                    db.commit()
                return True, None

            return False, f"Loại bản ghi không hỗ trợ: {record_type}"
        except Exception as exc:
            db.rollback()
            self.primary_errors[target] = str(exc)
            return False, str(exc)
        finally:
            db.close()

    def persist_dual_with_offline_fallback(
        self,
        record_type: str,
        payload: Dict[str, Any],
        simulate_offline: bool = False,
        already_written_target: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Ghi đồng thời vào cả MySQL và SQL Server.
        Nếu 1 hoặc cả 2 kho chính đang mất kết nối (hoặc simulate_offline=True),
        lưu ngay vào hàng đợi SQLite phụ để chờ đồng bộ lại khi có mạng.
        """
        rec_uuid = payload.get("record_uuid") or str(uuid.uuid4())
        payload = dict(payload)
        payload["record_uuid"] = rec_uuid
        if not payload.get("created_at"):
            payload["created_at"] = datetime.utcnow().isoformat()
        elif isinstance(payload["created_at"], datetime):
            payload["created_at"] = payload["created_at"].isoformat()

        if simulate_offline:
            mysql_ok, mysql_err = False, "Offline mode"
            mssql_ok, mssql_err = False, "Offline mode"
        else:
            if already_written_target == "mysql":
                mysql_ok, mysql_err = True, None
            else:
                mysql_ok, mysql_err = self._insert_record_into_engine("mysql", record_type, payload)

            if already_written_target == "mssql":
                mssql_ok, mssql_err = True, None
            else:
                mssql_ok, mssql_err = self._insert_record_into_engine("mssql", record_type, payload)

        queued_offline = False
        if not mysql_ok or not mssql_ok:
            queued_offline = True
            now_iso = datetime.utcnow().isoformat()
            err_parts = [e for e in (mysql_err, mssql_err) if e]
            with self._get_offline_conn() as conn:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO offline_sync_queue (
                        record_uuid, record_type, device_id, payload_json, created_at,
                        synced_mysql, synced_mssql, synced_mysql_at, synced_mssql_at, last_error
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec_uuid,
                        record_type,
                        payload.get("device_id", "ESP32_SOIL_01"),
                        json.dumps(payload, default=str, ensure_ascii=False),
                        now_iso,
                        1 if mysql_ok else 0,
                        1 if mssql_ok else 0,
                        now_iso if mysql_ok else None,
                        now_iso if mssql_ok else None,
                        "; ".join(err_parts)[:500] if err_parts else None,
                    ),
                )
                conn.commit()

        return {
            "record_uuid": rec_uuid,
            "mysql_written": mysql_ok,
            "mssql_written": mssql_ok,
            "queued_in_sqlite_offline": queued_offline,
            "errors": {
                "mysql": mysql_err if not mysql_ok else None,
                "mssql": mssql_err if not mssql_ok else None,
            },
        }

    def sync_pending_to_primaries(self, limit: int = 200) -> Dict[str, Any]:
        """Đẩy toàn bộ bản ghi tồn đọng từ SQLite phụ sang MySQL & SQL Server và ghi nhật ký đồng bộ."""
        batch_id = f"SYNC-{datetime.utcnow().strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:6]}"
        summary: Dict[str, Any] = {"sync_batch_id": batch_id, "targets": {}}

        for target in ("mysql", "mssql"):
            flag_col = f"synced_{target}"
            time_col = f"synced_{target}_at"

            with self._get_offline_conn() as conn:
                rows = conn.execute(
                    f"""
                    SELECT id, record_uuid, record_type, payload_json
                    FROM offline_sync_queue
                    WHERE {flag_col} = 0
                    ORDER BY id ASC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()

            if not rows:
                summary["targets"][target] = {"status": "IDLE", "synced_count": 0, "failed_count": 0}
                continue

            if not self.is_target_online(target):
                err_msg = self.primary_errors.get(target) or f"{target} đang ngoại tuyến"
                self._write_audit_log(batch_id, target, 0, len(rows), "OFFLINE", err_msg)
                summary["targets"][target] = {
                    "status": "OFFLINE",
                    "synced_count": 0,
                    "failed_count": len(rows),
                    "error": err_msg,
                }
                continue

            synced_ids: List[int] = []
            failed_count = 0
            last_err = None

            for row in rows:
                payload = json.loads(row["payload_json"])
                ok, err = self._insert_record_into_engine(target, row["record_type"], payload)
                if ok:
                    synced_ids.append(int(row["id"]))
                else:
                    failed_count += 1
                    last_err = err

            if synced_ids:
                now_iso = datetime.utcnow().isoformat()
                placeholders = ",".join("?" for _ in synced_ids)
                with self._get_offline_conn() as conn:
                    conn.execute(
                        f"UPDATE offline_sync_queue SET {flag_col} = 1, {time_col} = ? WHERE id IN ({placeholders})",
                        [now_iso, *synced_ids],
                    )
                    conn.commit()

            status_str = "SUCCESS" if failed_count == 0 else ("PARTIAL" if synced_ids else "FAILED")
            self._write_audit_log(batch_id, target, len(synced_ids), failed_count, status_str, last_err)
            summary["targets"][target] = {
                "status": status_str,
                "synced_count": len(synced_ids),
                "failed_count": failed_count,
                "error": last_err,
            }

        summary["queue_stats"] = self.get_queue_stats()
        return summary

    def _write_audit_log(
        self,
        batch_id: str,
        target_db: str,
        records_synced: int,
        records_skipped: int,
        status: str,
        error_message: Optional[str],
    ) -> None:
        now_dt = datetime.utcnow()
        with self._get_offline_conn() as conn:
            conn.execute(
                """
                INSERT INTO local_sync_audit (
                    sync_batch_id, target_db, records_synced, records_skipped, status, error_message, synced_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (batch_id, target_db, records_synced, records_skipped, status, error_message, now_dt.isoformat()),
            )
            conn.commit()

        sess_factory = self.primary_sessions.get(target_db)
        if sess_factory is not None and status in ("SUCCESS", "PARTIAL"):
            from app.modules.telemetry.models import SyncAuditLog

            db = sess_factory()
            try:
                db.add(
                    SyncAuditLog(
                        sync_batch_id=batch_id,
                        target_db=target_db,
                        records_synced=records_synced,
                        records_skipped=records_skipped,
                        status=status,
                        error_message=error_message,
                        synced_at=now_dt,
                    )
                )
                db.commit()
            except Exception:
                db.rollback()
            finally:
                db.close()

    def get_queue_stats(self) -> Dict[str, int]:
        with self._get_offline_conn() as conn:
            total = conn.execute("SELECT COUNT(*) FROM offline_sync_queue").fetchone()[0]
            pending_mysql = conn.execute(
                "SELECT COUNT(*) FROM offline_sync_queue WHERE synced_mysql = 0"
            ).fetchone()[0]
            pending_mssql = conn.execute(
                "SELECT COUNT(*) FROM offline_sync_queue WHERE synced_mssql = 0"
            ).fetchone()[0]
            fully_synced = conn.execute(
                "SELECT COUNT(*) FROM offline_sync_queue WHERE synced_mysql = 1 AND synced_mssql = 1"
            ).fetchone()[0]
            return {
                "total_queued": int(total),
                "pending_mysql": int(pending_mysql),
                "pending_mssql": int(pending_mssql),
                "fully_synced_both": int(fully_synced),
            }

    def get_recent_audit_logs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._get_offline_conn() as conn:
            rows = conn.execute(
                """
                SELECT id, sync_batch_id, target_db, records_synced, records_skipped, status, error_message, synced_at
                FROM local_sync_audit
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_status(self) -> Dict[str, Any]:
        return {
            "architecture": "Dual-Primary (MySQL + SQL Server) + Secondary Offline (SQLite WAL)",
            "primary_storages": {
                "mysql": {
                    "configured": bool(self.mysql_url),
                    "online": self.is_target_online("mysql"),
                    "error": self.primary_errors.get("mysql"),
                },
                "mssql": {
                    "configured": bool(self.mssql_url),
                    "online": self.is_target_online("mssql"),
                    "error": self.primary_errors.get("mssql"),
                },
            },
            "secondary_offline_storage": {
                "engine": "SQLite WAL",
                "path": self.offline_db_path,
                "queue_stats": self.get_queue_stats(),
            },
        }


storage_manager = DualStorageManager()
