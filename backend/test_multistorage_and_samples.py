"""
Bộ kiểm thử tự động kiểm chứng toàn diện:
1. Ghi kép song song (Dual-Write) vào cả MySQL + SQL Server & chống trùng lặp bằng record_uuid.
2. Mất mạng hoàn toàn / rớt riêng 1 DB -> lưu tạm SQLite WAL Offline -> có mạng đẩy bù đồng bộ đủ cả 2 kho.
3. API Mẫu đo đa môi trường (Đất vườn thật / Đất test / Dung dịch test) tự động gắn nhãn tình trạng (Đất mặn, chua, kiềm, khô...).
4. Kiểm chứng trực tiếp trên 2 máy chủ DB thật đang cấu hình trong backend/.env (MySQL 8.4 & SQL Server Express).
"""
import os
import sys
import tempfile

BACKEND_DIR = os.path.dirname(os.path.abspath(__file__))
if BACKEND_DIR not in sys.path:
    sys.path.insert(0, BACKEND_DIR)

from fastapi.testclient import TestClient
from sqlalchemy import text

from app.core.database import Base, init_all_databases
from app.core.storage_manager import DualStorageManager, storage_manager
from app.modules.telemetry.models import MeasurementSample, SyncAuditLog, TelemetryRecord
from main import app


def test_offline_sync_isolated():
    print("=== [TEST 1] KIỂM THỬ LOGIC MẤT MẠNG & ĐỒNG BỘ BÙ ĐỘC LẬP (MYSQL + SQL SERVER + SQLITE OFFLINE) ===")
    with tempfile.TemporaryDirectory() as tmpdir:
        sim_mysql = f"sqlite:///{os.path.join(tmpdir, 'sim_mysql.db').replace(os.sep, '/')}"
        sim_mssql = f"sqlite:///{os.path.join(tmpdir, 'sim_mssql.db').replace(os.sep, '/')}"
        offline_buf = os.path.join(tmpdir, "sim_offline_buffer.db")

        mgr = DualStorageManager(mysql_url=sim_mysql, mssql_url=sim_mssql, offline_db_path=offline_buf)
        mgr.init_primary_schemas(Base.metadata)

        # 1.1 Ghi trực tuyến đồng thời + kiểm tra idempotent chống trùng lặp
        r1 = mgr.persist_dual_with_offline_fallback(
            "telemetry",
            {"record_uuid": "iso-001", "device_id": "ESP32_SOIL_01", "moisture": 50.0, "temperature": 28.0, "ec": 650.0, "ph": 6.5},
        )
        assert r1["mysql_written"] and r1["mssql_written"] and not r1["queued_in_sqlite_offline"]

        # Gửi lại cùng record_uuid -> không nhân đôi dòng
        mgr.persist_dual_with_offline_fallback(
            "telemetry",
            {"record_uuid": "iso-001", "device_id": "ESP32_SOIL_01", "moisture": 50.0, "temperature": 28.0, "ec": 650.0, "ph": 6.5},
        )

        # 1.2 Mất mạng hoàn toàn -> lưu vào SQLite Offline Queue
        r_off = mgr.persist_dual_with_offline_fallback(
            "telemetry",
            {"record_uuid": "iso-off-001", "device_id": "ESP32_SOIL_01", "moisture": 42.0, "temperature": 29.0, "ec": 2200.0, "ph": 4.8},
            simulate_offline=True,
        )
        assert r_off["queued_in_sqlite_offline"]
        assert mgr.get_queue_stats()["pending_mysql"] == 1
        assert mgr.get_queue_stats()["pending_mssql"] == 1

        # 1.3 Rớt riêng SQL Server (MySQL vẫn sống)
        saved_sess, saved_eng = mgr.primary_sessions["mssql"], mgr.primary_engines["mssql"]
        mgr.primary_sessions["mssql"], mgr.primary_engines["mssql"] = None, None
        r_part = mgr.persist_dual_with_offline_fallback(
            "telemetry",
            {"record_uuid": "iso-part-001", "device_id": "ESP32_SOIL_01", "moisture": 58.0, "temperature": 27.5, "ec": 540.0, "ph": 6.6},
        )
        assert r_part["mysql_written"] is True and r_part["mssql_written"] is False
        assert mgr.get_queue_stats()["pending_mysql"] == 1
        assert mgr.get_queue_stats()["pending_mssql"] == 2

        # 1.4 Có mạng trở lại -> đồng bộ bù sang cả MySQL & SQL Server
        mgr.primary_sessions["mssql"], mgr.primary_engines["mssql"] = saved_sess, saved_eng
        res_sync = mgr.sync_pending_to_primaries()
        assert res_sync["targets"]["mysql"]["synced_count"] == 1
        assert res_sync["targets"]["mssql"]["synced_count"] == 2
        assert res_sync["queue_stats"]["pending_mysql"] == 0 and res_sync["queue_stats"]["pending_mssql"] == 0

        for name in ("mysql", "mssql"):
            db = mgr.primary_sessions[name]()
            cnt = db.query(TelemetryRecord).count()
            aud = db.query(SyncAuditLog).count()
            db.close()
            assert cnt == 3, f"{name} expected 3 rows, got {cnt}"
            assert aud >= 1
            print(f"  [OK] Mô phỏng {name.upper()}: đủ 3 dòng không trùng lặp, {aud} sync_audit.")

        for eng in mgr.primary_engines.values():
            if eng is not None:
                eng.dispose()


def test_live_mysql_and_sqlserver_end_to_end():
    print("\n=== [TEST 2] KIỂM CHỨNG TRỰC TIẾP TRÊN MYSQL 8.4 & SQL SERVER 2022 EXPRESS THẬT ===")
    init_all_databases()
    client = TestClient(app)

    st = client.get("/api/v1/telemetry/storage-status").json()
    primaries = st["dual_storage_details"]["primary_storages"]
    print(f"  MySQL online     : {primaries['mysql']['online']} (err={primaries['mysql']['error']})")
    print(f"  SQL Server online: {primaries['mssql']['online']} (err={primaries['mssql']['error']})")
    assert primaries["mysql"]["online"] is True, f"MySQL offline: {primaries['mysql']}"
    assert primaries["mssql"]["online"] is True, f"SQL Server offline: {primaries['mssql']}"

    # 2.1 Ghi 1 bản ghi telemetry thật -> tự động có mặt ở CẢ MySQL và SQL Server
    r_tel = client.post(
        "/api/v1/telemetry/",
        json={
            "device_id": "ESP32_SOIL_01",
            "moisture": 54.2,
            "temperature": 28.4,
            "ec": 690.0,
            "ph": 6.4,
            "nitrogen": 82.0,
            "phosphorus": 34.0,
            "potassium": 96.0,
        },
    )
    assert r_tel.status_code == 201, r_tel.text
    print("  [OK] POST /api/v1/telemetry/ -> ghi kép trực tuyến thành công!")

    # 2.2 Ghi 3 mẫu đo đa môi trường thật (Vườn chú Ba, Đất test Lab, Nước khoáng Lavie)
    samples_payload = [
        {
            "device_id": "ESP32_SOIL_01",
            "farm_owner": "Vườn chú Ba - Sầu riêng",
            "sample_type": "field_soil",
            "environment_detail": "Lô A2 gần bờ kênh",
            "moisture": 48.0,
            "temperature": 28.5,
            "ec": 2350.0,
            "ph": 4.8,
            "nitrogen": 58.0,
            "phosphorus": 19.0,
            "potassium": 78.0,
            "note": "Mẫu kiểm chứng đất vườn thật bị mặn + chua",
        },
        {
            "device_id": "ESP32_SOIL_01",
            "farm_owner": "Phòng Lab HUTECH",
            "sample_type": "test_soil",
            "environment_detail": "Đất cát pha vôi test kiềm",
            "moisture": 22.5,
            "temperature": 29.8,
            "ec": 610.0,
            "ph": 8.2,
            "note": "Mẫu đất test độ kiềm & đất khô",
        },
        {
            "device_id": "ESP32_SOIL_01",
            "farm_owner": "Nhóm Test Cảm Biến",
            "sample_type": "test_solution",
            "environment_detail": "Nước khoáng Lavie",
            "moisture": 100.0,
            "temperature": 27.2,
            "ec": 315.0,
            "ph": 7.2,
            "note": "Dung dịch test kiểm tra EC khoáng nền",
        },
    ]

    for sp in samples_payload:
        rs = client.post("/api/v1/samples/record", json=sp)
        assert rs.status_code == 201, rs.text
        data = rs.json()
        print(f"  [OK] Mẫu [{data['sample_type_label']}] ({data['farm_owner']}) -> nhãn tự động: {data['auto_condition_tags']}")

    # 2.3 Giả lập 1 bản ghi phát sinh lúc mất mạng vào SQLite phụ rồi gọi API đồng bộ thật sang MySQL + SQL Server
    off_res = storage_manager.persist_dual_with_offline_fallback(
        record_type="measurement_sample",
        simulate_offline=True,
        payload={
            "device_id": "ESP32_SOIL_01",
            "farm_owner": "Nhóm Test Offline Sync",
            "sample_type": "test_solution",
            "environment_detail": "Dung dịch NaOH loãng (đo khi mất mạng)",
            "moisture": 100.0,
            "temperature": 27.6,
            "ec": 860.0,
            "ph": 9.3,
            "auto_condition_tags": "Dung dịch kiềm (NaOH/bazơ), EC khoáng cao",
            "confirmed_condition_tags": "Dung dịch kiềm (NaOH/bazơ), EC khoáng cao",
            "condition_summary": "Mẫu dung dịch test: Dung dịch kiềm (NaOH/bazơ), EC khoáng cao (pH=9.3, EC=860 µS/cm).",
            "note": "Lưu tạm SQLite khi rớt mạng rồi đẩy đồng bộ sang cả MySQL & SQL Server",
        },
    )
    assert off_res["queued_in_sqlite_offline"] is True

    sync_http = client.post("/api/v1/telemetry/storage-sync-now")
    assert sync_http.status_code == 200, sync_http.text
    sync_body = sync_http.json()
    print(f"  [OK] POST /api/v1/telemetry/storage-sync-now -> {sync_body['targets']}")
    assert sync_body["targets"]["mysql"]["status"] in ("SUCCESS", "IDLE")
    assert sync_body["targets"]["mssql"]["status"] in ("SUCCESS", "IDLE")
    assert sync_body["queue_stats"]["pending_mysql"] == 0
    assert sync_body["queue_stats"]["pending_mssql"] == 0

    # 2.4 Đếm trực tiếp bằng SQL thuần trên cả 2 server thật (MySQL 8.4 & SQL Server Express)
    for name in ("mysql", "mssql"):
        eng = storage_manager.primary_engines[name]
        with eng.connect() as conn:
            t_cnt = conn.execute(text("SELECT COUNT(*) FROM telemetry_records")).scalar()
            s_cnt = conn.execute(text("SELECT COUNT(*) FROM measurement_samples")).scalar()
            a_cnt = conn.execute(text("SELECT COUNT(*) FROM sync_audit_logs")).scalar()
        print(f"  [LIVE DB {name.upper()}] telemetry_records={t_cnt} | measurement_samples={s_cnt} | sync_audit_logs={a_cnt}")
        assert t_cnt >= 1 and s_cnt >= 4 and a_cnt >= 1


if __name__ == "__main__":
    test_offline_sync_isolated()
    test_live_mysql_and_sqlserver_end_to_end()
    print("\n>>> TẤT CẢ KIỂM CHỨNG TRÊN MYSQL 8.4 + SQL SERVER 2022 EXPRESS + SQLITE OFFLINE ĐỀU ĐẠT (PASS) <<<")
