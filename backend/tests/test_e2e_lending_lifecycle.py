"""
Kiểm thử E2E nghiệm thu toàn trình vòng đời sở hữu thiết bị (Single-Owner Lending Lifecycle):
1. Admin đăng nhập -> cấp phát thiết bị ESP32_FIELD_01 (claim_code, qr_uri, plain_api_key).
2. Mạch ESP32_FIELD_01 gửi POST /telemetry/raw khi UNCLAIMED kèm X-Device-Key -> 200 OK (unclaimed_ignored),
   DB có 0 bản ghi rác, Admin thấy thiết bị is_online == True.
3. Nông dân A đăng ký -> đăng nhập -> quét QR claim ESP32_FIELD_01 (200 OK).
4. Nông dân B đăng ký -> quét cùng mã QR -> bị chặn 409 Conflict đúng thông báo chuẩn, không lộ thông tin A.
5. A tạo Vườn Sầu Riêng + Lô A, bấm start_batch, ESP32 gửi đủ 10 mẫu thô + App A gửi tọa độ nháp GNSS
   và xác nhận CONFIRMED -> sinh bản ghi trung vị, đánh giá AI và vùng khảo sát Voronoi cho A.
6. A bấm Unbind để cho B mượn máy -> B quét QR claim thành công (200 OK).
7. B đăng nhập chỉ thấy thiết bị sạch (0 vườn, 0 bản ghi, NO_DATA); B tạo Vườn Cà Phê + đo 1 lô 10 mẫu mới
   -> AI của B chỉ tính trên mẫu của B; trong khi A đăng nhập lại vẫn xem đầy đủ Vườn Sầu Riêng,
   bản đồ Voronoi và chẩn đoán AI cũ của A ở chế độ lịch sử.
8. B làm mất điện thoại -> Admin gọi Force Unbind -> thiết bị dừng đo và trở về UNCLAIMED,
   device_ownership_logs ghi đủ 4 sự kiện (CLAIMED(A) -> UNBOUND(A) -> CLAIMED(B) -> FORCE_UNBOUND(B by Admin)).
"""

from app.core.config import settings
from app.core.security import hash_password
from app.modules.auth.models import DeviceOwnershipLog, User
from app.modules.farms.models import Device
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord


def _send_batch_of_10_samples(
    client,
    *,
    device_id: str,
    device_key: str,
    control_epoch: int,
    moisture: float,
    temperature: float,
    ec: float,
    ph: float,
    nitrogen: float,
    phosphorus: float,
    potassium: float,
) -> dict:
    last_body = {}
    for seq in range(1, 11):
        res = client.post(
            "/api/v1/telemetry/raw",
            headers={"X-Device-Key": device_key},
            json={
                "device_id": device_id,
                "control_epoch": control_epoch,
                "sample_seq": seq,
                "age_ms": 200,
                "moisture": moisture,
                "temperature": temperature,
                "ec": ec,
                "ph": ph,
                "nitrogen": nitrogen,
                "phosphorus": phosphorus,
                "potassium": potassium,
            },
        )
        assert res.status_code in (200, 201), res.text
        last_body = res.json()
        assert last_body["accepted_seq"] == seq
    return last_body


def test_e2e_full_device_lending_lifecycle(client, db_session, monkeypatch):
    # Bật đầy đủ xác thực phần cứng X-Device-Key như trên Production
    monkeypatch.setattr(settings, "ENFORCE_DEVICE_KEY", True)

    # =========================================================================
    # BƯỚC 1: Admin đăng nhập -> cấp phát thiết bị ESP32_FIELD_01
    # =========================================================================
    admin = User(
        email="admin.e2e@smartsoil.vn",
        password_hash=hash_password("AdminPass#2026"),
        full_name="Quản trị viên Hệ thống",
        role="ADMIN",
        is_active=True,
        email_verified=True,
        token_version=1,
    )
    db_session.add(admin)
    db_session.commit()
    db_session.refresh(admin)

    admin_login = client.post(
        "/api/v1/auth/login",
        json={"email": "admin.e2e@smartsoil.vn", "password": "AdminPass#2026"},
    )
    assert admin_login.status_code == 200, admin_login.text
    admin_headers = {"Authorization": f"Bearer {admin_login.json()['access_token']}"}

    provision_res = client.post(
        "/api/v1/admin/devices",
        headers=admin_headers,
        json={
            "device_id": "ESP32_FIELD_01",
            "name": "Máy Đo Thực Địa 01",
            "firmware_version": "2.0.0",
            "issue_api_key": True,
        },
    )
    assert provision_res.status_code == 201, provision_res.text
    provisioned = provision_res.json()
    claim_code = provisioned["claim_code"]
    qr_uri = provisioned["qr_uri"]
    device_key = provisioned["plain_api_key"]

    assert claim_code.startswith("NT-")
    assert qr_uri == f"smartsoil://claim?device_id=ESP32_FIELD_01&claim_code={claim_code}"
    assert device_key and device_key.startswith("soil_")

    # =========================================================================
    # BƯỚC 2: ESP32 cắm điện khi UNCLAIMED -> gửi raw kèm X-Device-Key
    # =========================================================================
    unclaimed_raw = client.post(
        "/api/v1/telemetry/raw",
        headers={"X-Device-Key": device_key},
        json={
            "device_id": "ESP32_FIELD_01",
            "control_epoch": 1,
            "sample_seq": 1,
            "age_ms": 150,
            "moisture": 55.0,
            "temperature": 27.0,
            "ec": 700.0,
            "ph": 6.5,
            "nitrogen": 45.0,
            "phosphorus": 25.0,
            "potassium": 80.0,
        },
    )
    assert unclaimed_raw.status_code == 200, unclaimed_raw.text
    unclaimed_body = unclaimed_raw.json()
    assert unclaimed_body["status"] == "unclaimed_ignored"
    assert unclaimed_body["accepted_seq"] == 1
    assert unclaimed_body["should_measure"] is False

    # DB có 0 bản ghi rác nhưng Admin thấy thiết bị is_online == True
    assert db_session.query(RawTelemetryRecord).count() == 0
    assert db_session.query(TelemetryRecord).count() == 0
    assert db_session.query(SoilBatch).count() == 0

    admin_devices = client.get("/api/v1/admin/devices", headers=admin_headers)
    assert admin_devices.status_code == 200
    dev_row = next(d for d in admin_devices.json() if d["device_id"] == "ESP32_FIELD_01")
    assert dev_row["is_online"] is True
    assert dev_row["owner_user_id"] is None

    # =========================================================================
    # BƯỚC 3: Nông dân A đăng ký -> đăng nhập -> quét QR claim ESP32_FIELD_01
    # =========================================================================
    reg_a = client.post(
        "/api/v1/auth/register",
        json={
            "email": "farmer.a@smartsoil.vn",
            "password": "FarmerAPass#2026",
            "full_name": "Nông dân Nguyễn Văn A",
            "phone": "0901111111",
        },
    )
    assert reg_a.status_code == 201, reg_a.text
    verify_a = client.post(
        "/api/v1/auth/verify-otp",
        json={
            "identifier": "farmer.a@smartsoil.vn",
            "code": client.captured_otps[-1]["code"],
            "channel": "email",
        },
    )
    assert verify_a.status_code == 200, verify_a.text
    user_a_id = verify_a.json()["user"]["id"]

    login_a = client.post(
        "/api/v1/auth/login",
        json={"email": "farmer.a@smartsoil.vn", "password": "FarmerAPass#2026"},
    )
    assert login_a.status_code == 200, login_a.text
    headers_a = {"Authorization": f"Bearer {login_a.json()['access_token']}"}

    claim_a = client.post(
        "/api/v1/devices/claim",
        headers=headers_a,
        json={"claim_code": qr_uri},
    )
    assert claim_a.status_code == 200, claim_a.text
    assert claim_a.json()["device_id"] == "ESP32_FIELD_01"

    # =========================================================================
    # BƯỚC 4: Nông dân B đăng ký -> quét cùng mã QR -> bị chặn 409 Conflict
    # =========================================================================
    reg_b = client.post(
        "/api/v1/auth/register",
        json={
            "email": "farmer.b@smartsoil.vn",
            "password": "FarmerBPass#2026",
            "full_name": "Nông dân Trần Thị B",
            "phone": "0902222222",
        },
    )
    assert reg_b.status_code == 201, reg_b.text
    verify_b = client.post(
        "/api/v1/auth/verify-otp",
        json={
            "identifier": "farmer.b@smartsoil.vn",
            "code": client.captured_otps[-1]["code"],
            "channel": "email",
        },
    )
    assert verify_b.status_code == 200, verify_b.text
    user_b_id = verify_b.json()["user"]["id"]
    headers_b = {"Authorization": f"Bearer {verify_b.json()['access_token']}"}

    claim_b_blocked = client.post(
        "/api/v1/devices/claim",
        headers=headers_b,
        json={"claim_code": qr_uri},
    )
    assert claim_b_blocked.status_code == 409, claim_b_blocked.text
    detail_409 = claim_b_blocked.json()["detail"]
    assert (
        detail_409
        == "Thiết bị đang được liên kết với tài khoản khác. Chủ sở hữu hiện tại cần hủy kết nối trước."
    )
    # Tuyệt đối không lộ email / tên / số điện thoại của A
    assert "farmer.a@smartsoil.vn" not in detail_409
    assert "Nguyễn Văn A" not in detail_409
    assert "0901111111" not in detail_409

    # =========================================================================
    # BƯỚC 5: A tạo Vườn Sầu Riêng + Lô A, đo 10 mẫu + GNSS draft -> CONFIRMED
    # =========================================================================
    farm_a = client.post(
        "/api/v1/farms/",
        headers=headers_a,
        json={"name": "Vườn Sầu Riêng", "location": "Tiền Giang"},
    )
    assert farm_a.status_code == 201, farm_a.text
    farm_a_id = farm_a.json()["id"]

    zone_a = client.post(
        f"/api/v1/farms/{farm_a_id}/zones",
        headers=headers_a,
        json={"name": "Lô A", "crop_type": "Sầu riêng"},
    )
    assert zone_a.status_code == 201, zone_a.text
    zone_a_id = zone_a.json()["id"]

    ctrl_a = client.post(
        "/api/v1/farms/devices/ESP32_FIELD_01/control",
        headers=headers_a,
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "zone_id": zone_a_id,
            "client_has_gps": True,
            "environment_label": "Gốc sầu riêng Lô A",
        },
    )
    assert ctrl_a.status_code == 200, ctrl_a.text
    ctrl_a_body = ctrl_a.json()
    epoch_a = ctrl_a_body["control_epoch"]
    batch_a_id = ctrl_a_body["active_batch_id"]
    assert ctrl_a_body["is_measuring"] is True
    assert batch_a_id is not None

    # App A gửi tọa độ nháp GNSS đạt chuẩn (4.5m) song song trong lúc ESP32 đo
    draft_a = client.put(
        f"/api/v1/batches/ESP32_FIELD_01/{epoch_a}/location-draft",
        headers=headers_a,
        json={
            "lat": 10.351200,
            "lon": 106.362100,
            "accuracy_m": 4.5,
            "coord_source": "gps_filtered",
            "zone_id": zone_a_id,
        },
    )
    assert draft_a.status_code == 200, draft_a.text
    assert draft_a.json()["location_status"] == "DRAFT"

    # ESP32 gửi đủ 10 mẫu thô (đất hơi chua, ẩm tốt)
    final_raw_a = _send_batch_of_10_samples(
        client,
        device_id="ESP32_FIELD_01",
        device_key=device_key,
        control_epoch=epoch_a,
        moisture=62.0,
        temperature=27.5,
        ec=820.0,
        ph=6.4,
        nitrogen=52.0,
        phosphorus=32.0,
        potassium=95.0,
    )
    assert final_raw_a["batch_status"] == "READY"
    assert final_raw_a["should_measure"] is False
    median_a_id = final_raw_a["median_record_id"]
    assert median_a_id is not None

    # App A xác nhận vị trí CONFIRMED cho lô đo
    confirm_a = client.patch(
        f"/api/v1/batches/{batch_a_id}/location",
        headers=headers_a,
        json={
            "location_status": "CONFIRMED",
            "lat": 10.351200,
            "lon": 106.362100,
            "accuracy_m": 4.5,
            "coord_source": "gps_filtered",
            "zone_id": zone_a_id,
            "point_label": "Gốc sầu riêng #1",
        },
    )
    assert confirm_a.status_code == 200, confirm_a.text
    assert confirm_a.json()["location_status"] == "CONFIRMED"

    # Kiểm chứng A đã có bản ghi trung vị, đánh giá AI và vùng khảo sát Voronoi
    ai_a_res = client.get("/api/v1/recommendations/ESP32_FIELD_01", headers=headers_a)
    assert ai_a_res.status_code == 200, ai_a_res.text
    ai_a_body = ai_a_res.json()
    assert ai_a_body.get("status") != "NO_DATA"
    assert ai_a_body["ai_evaluation"] is not None
    assert abs(ai_a_body["telemetry"]["ph"] - 6.4) < 0.05

    survey_a_res = client.get(
        f"/api/v1/map/survey-area?zone_id={zone_a_id}&metric=moisture",
        headers=headers_a,
    )
    assert survey_a_res.status_code == 200, survey_a_res.text
    survey_a = survey_a_res.json()
    assert survey_a["sample_count"] == 1
    assert len(survey_a["voronoi_cells"]) == 1
    assert survey_a["boundary"] is not None

    # =========================================================================
    # BƯỚC 6: A bấm Unbind -> B quét QR claim thành công (200 OK)
    # =========================================================================
    unbind_a = client.post("/api/v1/devices/ESP32_FIELD_01/unbind", headers=headers_a)
    assert unbind_a.status_code == 200, unbind_a.text

    claim_b_ok = client.post(
        "/api/v1/devices/claim",
        headers=headers_b,
        json={"claim_code": qr_uri},
    )
    assert claim_b_ok.status_code == 200, claim_b_ok.text
    assert claim_b_ok.json()["device_id"] == "ESP32_FIELD_01"

    # =========================================================================
    # BƯỚC 7: B thấy máy sạch hoàn toàn -> tạo Vườn Cà Phê & đo 10 mẫu mới;
    #         AI của B độc lập với A; A vẫn xem đầy đủ dữ liệu lịch sử cũ của A
    # =========================================================================
    assert client.get("/api/v1/farms/", headers=headers_b).json() == []
    assert client.get("/api/v1/telemetry/history", headers=headers_b).json() == []
    latest_b_empty = client.get("/api/v1/telemetry/latest", headers=headers_b)
    assert latest_b_empty.status_code == 200
    assert latest_b_empty.json()["status"] == "NO_DATA"
    ai_b_empty = client.get("/api/v1/recommendations/ESP32_FIELD_01", headers=headers_b)
    assert ai_b_empty.status_code == 200
    assert ai_b_empty.json()["status"] == "NO_DATA"

    # B tạo Vườn Cà Phê + Lô Cà Phê 1 và đo 10 mẫu với chỉ số khác hẳn A (đất chua mạnh pH 4.6, khô 24%)
    farm_b = client.post(
        "/api/v1/farms/",
        headers=headers_b,
        json={"name": "Vườn Cà Phê", "location": "Đắk Lắk"},
    )
    assert farm_b.status_code == 201, farm_b.text
    farm_b_id = farm_b.json()["id"]

    zone_b = client.post(
        f"/api/v1/farms/{farm_b_id}/zones",
        headers=headers_b,
        json={"name": "Lô Cà Phê 1", "crop_type": "Cà phê"},
    )
    assert zone_b.status_code == 201, zone_b.text
    zone_b_id = zone_b.json()["id"]

    ctrl_b = client.post(
        "/api/v1/farms/devices/ESP32_FIELD_01/control",
        headers=headers_b,
        json={
            "action": "start_batch",
            "target_sample_count": 10,
            "zone_id": zone_b_id,
            "client_has_gps": True,
            "environment_label": "Đất đỏ bazan Cà phê",
        },
    )
    assert ctrl_b.status_code == 200, ctrl_b.text
    epoch_b = ctrl_b.json()["control_epoch"]
    batch_b_id = ctrl_b.json()["active_batch_id"]
    assert epoch_b > epoch_a

    final_raw_b = _send_batch_of_10_samples(
        client,
        device_id="ESP32_FIELD_01",
        device_key=device_key,
        control_epoch=epoch_b,
        moisture=24.0,
        temperature=31.0,
        ec=280.0,
        ph=4.6,
        nitrogen=18.0,
        phosphorus=12.0,
        potassium=25.0,
    )
    assert final_raw_b["batch_status"] == "READY"
    median_b_id = final_raw_b["median_record_id"]
    assert median_b_id is not None
    assert median_b_id != median_a_id

    confirm_b = client.patch(
        f"/api/v1/batches/{batch_b_id}/location",
        headers=headers_b,
        json={
            "location_status": "CONFIRMED",
            "lat": 12.667500,
            "lon": 108.037800,
            "accuracy_m": 5.0,
            "coord_source": "gps_filtered",
            "zone_id": zone_b_id,
            "point_label": "Cà phê điểm 1",
        },
    )
    assert confirm_b.status_code == 200, confirm_b.text

    # AI của B chỉ tính trên mẫu của B (pH ~ 4.6, moisture ~ 24.0 — KHÔNG trộn pH 6.4 của A)
    ai_b_res = client.get("/api/v1/recommendations/ESP32_FIELD_01", headers=headers_b)
    assert ai_b_res.status_code == 200, ai_b_res.text
    ai_b_body = ai_b_res.json()
    assert abs(ai_b_body["telemetry"]["ph"] - 4.6) < 0.05
    assert abs(ai_b_body["telemetry"]["moisture"] - 24.0) < 0.5

    # Xác minh A đăng nhập lại: 0 máy hiện tại, has_historical_data == True,
    # vẫn xem đầy đủ Vườn Sầu Riêng, Voronoi và chẩn đoán AI cũ (pH ~ 6.4) của A
    login_a_again = client.post(
        "/api/v1/auth/login",
        json={"email": "farmer.a@smartsoil.vn", "password": "FarmerAPass#2026"},
    )
    assert login_a_again.status_code == 200
    headers_a2 = {"Authorization": f"Bearer {login_a_again.json()['access_token']}"}

    my_dev_a = client.get("/api/v1/devices/my", headers=headers_a2)
    assert my_dev_a.status_code == 200
    assert my_dev_a.json()["devices"] == []
    assert my_dev_a.json()["has_historical_data"] is True

    farms_a_after = client.get("/api/v1/farms/", headers=headers_a2).json()
    assert [f["name"] for f in farms_a_after] == ["Vườn Sầu Riêng"]

    survey_a_after = client.get(
        f"/api/v1/map/survey-area?zone_id={zone_a_id}&metric=moisture",
        headers=headers_a2,
    ).json()
    assert survey_a_after["sample_count"] == 1
    assert len(survey_a_after["voronoi_cells"]) == 1
    assert survey_a_after["boundary"] is not None

    ai_a_after = client.get("/api/v1/recommendations/ESP32_FIELD_01", headers=headers_a2).json()
    assert ai_a_after["is_online"] is False
    assert ai_a_after["device_status"] == "OFFLINE"
    assert abs(ai_a_after["telemetry"]["ph"] - 6.4) < 0.05
    assert abs(ai_a_after["telemetry"]["moisture"] - 62.0) < 0.5

    # A không được điều khiển thiết bị khi máy đã thuộc B
    ctrl_a_forbidden = client.post(
        "/api/v1/farms/devices/ESP32_FIELD_01/control",
        headers=headers_a2,
        json={"action": "start_batch", "target_sample_count": 10},
    )
    assert ctrl_a_forbidden.status_code == 403

    # =========================================================================
    # BƯỚC 8: B đang đo nhưng làm mất điện thoại -> Admin Force Unbind
    # =========================================================================
    start_b_again = client.post(
        "/api/v1/farms/devices/ESP32_FIELD_01/control",
        headers=headers_b,
        json={"action": "start_batch", "target_sample_count": 10, "zone_id": zone_b_id},
    )
    assert start_b_again.status_code == 200
    assert start_b_again.json()["is_measuring"] is True

    force_res = client.post(
        "/api/v1/admin/devices/ESP32_FIELD_01/force-unbind",
        headers=admin_headers,
        json={"note": "Nông dân B báo mất điện thoại"},
    )
    assert force_res.status_code == 200, force_res.text
    forced_dev = force_res.json()
    assert forced_dev["owner_user_id"] is None
    assert forced_dev["is_measuring"] is False

    # Kiểm tra trực tiếp trong DB: thiết bị trở về UNCLAIMED và không đo nữa
    db_session.expire_all()
    dev_db = db_session.query(Device).filter(Device.device_id == "ESP32_FIELD_01").one()
    assert dev_db.owner_user_id is None
    assert dev_db.is_measuring is False
    assert db_session.query(AIEvaluation).count() == 2

    # Kiểm tra bảng device_ownership_logs ghi đủ 4 sự kiện theo đúng trình tự
    logs_res = client.get(
        "/api/v1/admin/devices/ESP32_FIELD_01/ownership-logs",
        headers=admin_headers,
    )
    assert logs_res.status_code == 200, logs_res.text
    logs_db = (
        db_session.query(DeviceOwnershipLog)
        .filter(DeviceOwnershipLog.device_id == "ESP32_FIELD_01")
        .order_by(DeviceOwnershipLog.id.asc())
        .all()
    )
    assert len(logs_db) == 4
    assert [(log.action, log.user_id, log.performed_by_user_id) for log in logs_db] == [
        ("CLAIMED", user_a_id, user_a_id),
        ("UNBOUND", user_a_id, user_a_id),
        ("CLAIMED", user_b_id, user_b_id),
        ("FORCE_UNBOUND", user_b_id, admin.id),
    ]
    assert logs_db[-1].note == "Nông dân B báo mất điện thoại"
