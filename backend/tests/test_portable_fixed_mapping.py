import math

import pytest

from tests.conftest import create_auth_user, seed_devices_for_user


@pytest.fixture(autouse=True)
def _setup_mapping_owner_and_devices(request):
    if "client" not in request.fixturenames:
        return
    client = request.getfixturevalue("client")
    db_session = request.getfixturevalue("db_session")
    owner, headers = create_auth_user(
        db_session, email="mapping.owner@smartsoil.vn", role="ADMIN"
    )
    seed_devices_for_user(
        db_session,
        owner,
        "ESP32_PORT_01",
        "ESP32_FIXED_01",
        "ESP32_PIN_1TO1",
        "ESP32_BATCH_0",
        "ESP32_BATCH_1",
        "ESP32_BATCH_2",
        "ESP32_BATCH_3",
        "ESP32_BATCH_4",
        "ESP32_FIX_Q_0",
        "ESP32_FIX_Q_1",
        "ESP32_SWITCH_01",
        "ESP32_BOWTIE",
    )
    client.headers.update(headers)


def test_portable_pin_point_median_and_boundary_rebuild_ordered_and_convex(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Dong Nai", "latitude": 10.95, "longitude": 106.84}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Sau Rieng 1", "crop_type": "durian"}).json()
    zone_id = zone["id"]

    # Chưa có mẫu VALID gần đây -> pin-point phải trả 400
    bad_pin = client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_PORT_01",
        "zone_id": zone_id,
        "latitude": 10.9500,
        "longitude": 106.8400,
        "gps_accuracy_m": 4.2,
        "point_label": "Góc 1",
    })
    assert bad_pin.status_code == 400

    # Tạo 4 góc hình vuông ~20m x 20m (diện tích ~400 m²)
    lat0, lon0 = 10.950000, 106.840000
    dlat = 20.0 / 111320.0
    dlon = 20.0 / (111320.0 * math.cos(math.radians(lat0)))
    corners = [
        ("Góc 1", lat0, lon0, 45.0),
        ("Góc 2", lat0, lon0 + dlon, 55.0),
        ("Góc 3", lat0 + dlat, lon0 + dlon, 65.0),
        ("Góc 4", lat0 + dlat, lon0, 60.0),
    ]

    for label, lat, lon, moist in corners:
        # ESP32 gửi 3 mẫu chạy nền ở chế độ PORTABLE (không có tọa độ)
        for delta in (-1.0, 0.0, 15.0):
            ing = client.post("/api/v1/telemetry/", json={
                "device_id": "ESP32_PORT_01",
                "moisture": moist + delta,
                "temperature": 28.0,
                "ec": 720.0,
                "ph": 6.5,
                "nitrogen": 50.0,
                "phosphorus": 25.0,
                "potassium": 80.0,
                "sample_count": 10,
            })
            assert ing.status_code == 201

        # Gói nền PORTABLE phải để latitude=None
        latest_bg = client.get("/api/v1/telemetry/latest?device_id=ESP32_PORT_01").json()
        assert latest_bg["latitude"] is None

        # Chốt điểm -> tính trung vị các mẫu VALID gần nhất và lưu bản ghi is_pinned_point=True
        pin = client.post("/api/v1/telemetry/pin-point", json={
            "device_id": "ESP32_PORT_01",
            "zone_id": zone_id,
            "latitude": lat,
            "longitude": lon,
            "gps_accuracy_m": 4.5,
            "point_label": label,
        })
        assert pin.status_code == 201
        pdata = pin.json()
        assert pdata["is_pinned_point"] is True
        assert pdata["point_label"] == label
        assert pdata["gps_accuracy_m"] == 4.5

    # Dựng đa giác theo thứ tự (ordered)
    reb_ord = client.post(f"/api/v1/farms/zones/{zone_id}/boundary/rebuild", json={"mode": "ordered"})
    assert reb_ord.status_code == 200
    assert 390.0 <= reb_ord.json()["area_m2"] <= 410.0
    assert reb_ord.json()["boundary_geojson"]["type"] == "Polygon"

    # Dựng đa giác bao lồi (convex_hull)
    reb_hull = client.post(f"/api/v1/farms/zones/{zone_id}/boundary/rebuild", json={"mode": "convex_hull"})
    assert reb_hull.status_code == 200
    assert 390.0 <= reb_hull.json()["area_m2"] <= 410.0

    # Kiểm tra /map-summary trả về đủ boundary + 4 điểm đã chốt
    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary")
    assert summary.status_code == 200
    sdata = summary.json()
    assert sdata["boundary_geojson"]["type"] == "Polygon"
    assert len(sdata["points"]) == 4
    assert all(p["is_pinned_point"] is True for p in sdata["points"])


def test_fixed_mode_auto_attaches_device_coordinates_to_telemetry(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Fixed"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Fixed"}).json()

    # Cập nhật vị trí cố định cho thiết bị FIXED
    loc_res = client.patch("/api/v1/farms/devices/ESP32_FIXED_01/location", json={
        "deployment_mode": "FIXED",
        "zone_id": zone["id"],
        "latitude": 10.95123,
        "longitude": 106.84567,
    })
    assert loc_res.status_code == 200
    assert loc_res.json()["deployment_mode"] == "FIXED"

    # ESP32 gửi payload bình thường (KHÔNG có lat/lon) -> tự động gắn tọa độ FIXED
    ing = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_FIXED_01",
        "moisture": 62.0,
        "temperature": 27.5,
        "ec": 800.0,
        "ph": 6.4,
        "nitrogen": 55.0,
        "phosphorus": 30.0,
        "potassium": 90.0,
        "sample_count": 10,
    })
    assert ing.status_code == 201

    latest = client.get("/api/v1/telemetry/latest?device_id=ESP32_FIXED_01").json()
    assert latest["latitude"] == 10.95123
    assert latest["longitude"] == 106.84567

    summary = client.get(f"/api/v1/farms/zones/{zone['id']}/map-summary").json()
    assert len(summary["points"]) == 1
    assert summary["points"][0]["device_id"] == "ESP32_FIXED_01"


def test_pin_point_1_to_1_no_30s_limit_blocks_duplicates_and_hardware_error_and_unpin_restores(client):
    from datetime import datetime, timedelta, timezone

    farm = client.post("/api/v1/farms/", json={"name": "Vuon Test 1-1"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo 1-1"}).json()
    zone_id = zone["id"]

    # 1. Tạo bản ghi trung vị cũ hơn 20 phút (trước đây sẽ bị lỗi 30 giây!)
    old_ts = (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat()
    ing_old = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_PIN_1TO1",
        "moisture": 58.0,
        "temperature": 27.0,
        "ec": 750.0,
        "ph": 6.4,
        "nitrogen": 45.0,
        "phosphorus": 22.0,
        "potassium": 70.0,
        "sample_count": 10,
        "environment_label": "Đất chậu 1",
        "timestamp": old_ts,
    })
    assert ing_old.status_code == 201
    old_rec_id = ing_old.json()["record_id"]

    # 2. Tạo thêm 1 bản ghi lỗi phần cứng (HARDWARE_ERROR -> phải bị loại khỏi /unpinned-medians & bị chặn chốt)
    ing_err = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_PIN_1TO1",
        "moisture": 100.0,
        "temperature": -40.0,
        "ec": 20000.0,
        "ph": 14.0,
        "sample_count": 1,
    })
    assert ing_err.status_code == 201
    err_rec_id = ing_err.json()["record_id"]

    # /unpinned-medians chỉ trả về bản ghi hợp lệ (không có HARDWARE_ERROR)
    unpinned = client.get("/api/v1/telemetry/unpinned-medians?device_id=ESP32_PIN_1TO1").json()
    assert [u["id"] for u in unpinned] == [old_rec_id]

    # Chặn chốt bản ghi HARDWARE_ERROR
    err_pin = client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_PIN_1TO1",
        "telemetry_record_id": err_rec_id,
        "zone_id": zone_id,
        "latitude": 10.951,
        "longitude": 106.841,
    })
    assert err_pin.status_code == 400

    # 3. Chốt điểm 1-1 cho bản ghi đo cách đây 20 phút -> thành công và giữ nguyên chính ID đó (không nhân bản dòng!)
    hist_before = client.get("/api/v1/telemetry/history?device_id=ESP32_PIN_1TO1").json()
    pin1 = client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_PIN_1TO1",
        "telemetry_record_id": old_rec_id,
        "zone_id": zone_id,
        "latitude": 10.9510,
        "longitude": 106.8410,
        "gps_accuracy_m": 3.8,
        "point_label": "Gốc sầu riêng 1",
    })
    assert pin1.status_code == 201
    assert pin1.json()["id"] == old_rec_id
    assert pin1.json()["is_pinned_point"] is True
    hist_after = client.get("/api/v1/telemetry/history?device_id=ESP32_PIN_1TO1").json()
    assert len(hist_after) == len(hist_before)  # Không tạo thêm dòng nhân bản!

    # 4. Bấm đúp chốt lại chính bản ghi đó -> 409 Conflict; gọi không kèm ID -> 400 (hết bản ghi chưa chốt)
    pin_dup = client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_PIN_1TO1",
        "telemetry_record_id": old_rec_id,
        "zone_id": zone_id,
        "latitude": 10.9520,
        "longitude": 106.8420,
    })
    assert pin_dup.status_code == 409

    pin_empty = client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_PIN_1TO1",
        "zone_id": zone_id,
        "latitude": 10.9520,
        "longitude": 106.8420,
    })
    assert pin_empty.status_code == 400

    # 5. Gỡ điểm khỏi bản đồ -> bản ghi quay lại danh sách /unpinned-medians để chốt lại đúng vị trí
    unpin = client.delete(f"/api/v1/map/points/{old_rec_id}")
    assert unpin.status_code == 200
    assert unpin.json()["cleared_count"] == 1

    unpinned_again = client.get("/api/v1/telemetry/unpinned-medians?device_id=ESP32_PIN_1TO1").json()
    assert [u["id"] for u in unpinned_again] == [old_rec_id]

    re_pin = client.post("/api/v1/telemetry/pin-point", json={
        "device_id": "ESP32_PIN_1TO1",
        "telemetry_record_id": old_rec_id,
        "zone_id": zone_id,
        "latitude": 10.9530,
        "longitude": 106.8430,
        "point_label": "Gốc sầu riêng 1 (đã sửa)",
        "environment_label": "Gốc sầu riêng bệnh vàng lá",
        "is_field_soil": False,
    })
    assert re_pin.status_code == 201
    assert re_pin.json()["id"] == old_rec_id
    assert re_pin.json()["latitude"] == 10.9530
    assert re_pin.json()["environment_label"] == "Gốc sầu riêng bệnh vàng lá"
    assert re_pin.json()["is_field_soil"] is False


def test_flat_zones_endpoint_returns_farm_name(client):
    farm1 = client.post("/api/v1/farms/", json={"name": "Vườn Bến Tre"}).json()
    farm2 = client.post("/api/v1/farms/", json={"name": "Vườn Đồng Nai"}).json()
    z1 = client.post(
        f"/api/v1/farms/{farm1['id']}/zones",
        json={"name": "Lô A", "crop_type": "coconut", "soil_type": "alluvial", "notes": "Gần kênh"},
    ).json()
    z2 = client.post(
        f"/api/v1/farms/{farm2['id']}/zones",
        json={"name": "Lô B", "crop_type": "durian"},
    ).json()

    res = client.get("/api/v1/farms/zones")
    assert res.status_code == 200
    items = res.json()
    assert len(items) == 2
    assert [item["id"] for item in items] == [z1["id"], z2["id"]]
    assert items[0]["farm_id"] == farm1["id"]
    assert items[0]["farm_name"] == "Vườn Bến Tre"
    assert items[0]["name"] == "Lô A"
    assert items[0]["crop_type"] == "coconut"
    assert items[0]["soil_type"] == "alluvial"
    assert items[0]["notes"] == "Gần kênh"
    assert "boundary_geojson" in items[0]
    assert "area_m2" in items[0]
    assert "created_at" in items[0]
    assert items[1]["farm_id"] == farm2["id"]
    assert items[1]["farm_name"] == "Vườn Đồng Nai"


def test_map_summary_avoids_n_plus_1_queries(client, test_engine):
    from sqlalchemy import event

    farm = client.post("/api/v1/farms/", json={"name": "Vuon Batch Query"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo 5 Diem"}).json()
    zone_id = zone["id"]

    # Tạo 5 điểm đã chốt (mỗi điểm có bản ghi telemetry + AI evaluation từ background task)
    for idx in range(5):
        ing = client.post("/api/v1/telemetry/", json={
            "device_id": f"ESP32_BATCH_{idx}",
            "moisture": 50.0 + idx,
            "temperature": 27.5,
            "ec": 750.0,
            "ph": 6.5,
            "nitrogen": 45.0,
            "phosphorus": 25.0,
            "potassium": 80.0,
            "sample_count": 10,
        })
        assert ing.status_code == 201
        rec_id = ing.json()["record_id"]

        pin = client.post("/api/v1/telemetry/pin-point", json={
            "device_id": f"ESP32_BATCH_{idx}",
            "telemetry_record_id": rec_id,
            "zone_id": zone_id,
            "latitude": 10.950 + idx * 0.0002,
            "longitude": 106.840 + idx * 0.0002,
            "point_label": f"Điểm {idx + 1}",
        })
        assert pin.status_code == 201

    # Thêm 2 thiết bị FIXED thuộc cùng zone
    for idx in range(2):
        dev_id = f"ESP32_FIX_Q_{idx}"
        loc = client.patch(f"/api/v1/farms/devices/{dev_id}/location", json={
            "deployment_mode": "FIXED",
            "zone_id": zone_id,
            "latitude": 10.960 + idx * 0.0002,
            "longitude": 106.850 + idx * 0.0002,
        })
        assert loc.status_code == 200
        for _ in range(2):
            ing = client.post("/api/v1/telemetry/", json={
                "device_id": dev_id,
                "moisture": 58.0,
                "temperature": 28.0,
                "ec": 780.0,
                "ph": 6.4,
                "nitrogen": 42.0,
                "phosphorus": 24.0,
                "potassium": 78.0,
                "sample_count": 10,
            })
            assert ing.status_code == 201

    executed_sql = []

    def _count_sql(conn, cursor, statement, parameters, context, executemany):
        executed_sql.append(statement)

    event.listen(test_engine, "before_cursor_execute", _count_sql)
    try:
        res = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary")
    finally:
        event.remove(test_engine, "before_cursor_execute", _count_sql)

    assert res.status_code == 200
    body = res.json()
    assert body["point_count"] == 7
    assert all(p["ai_evaluation"] is not None for p in body["points"])
    assert len(executed_sql) <= 8, f"Phát hiện N+1 query ({len(executed_sql)} câu SQL): {executed_sql}"


def test_map_summary_skips_fixed_device_records_with_null_coordinates(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Switch Mode"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Switch"}).json()
    zone_id = zone["id"]

    # 1. Thiết bị gửi dữ liệu ở chế độ PORTABLE (chưa có tọa độ -> latitude=None, longitude=None)
    ing_portable = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_SWITCH_01",
        "moisture": 54.0,
        "temperature": 27.5,
        "ec": 720.0,
        "ph": 6.4,
        "nitrogen": 45.0,
        "phosphorus": 24.0,
        "potassium": 75.0,
        "sample_count": 10,
    })
    assert ing_portable.status_code == 201

    # 2. Chuyển thiết bị sang FIXED và gắn vào zone (chưa gửi bản ghi mới nào sau khi chuyển)
    loc = client.patch("/api/v1/farms/devices/ESP32_SWITCH_01/location", json={
        "deployment_mode": "FIXED",
        "zone_id": zone_id,
        "latitude": 10.955,
        "longitude": 106.845,
    })
    assert loc.status_code == 200

    # 3. map-summary KHÔNG được trả điểm có latitude/longitude là None
    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary")
    assert summary.status_code == 200
    body = summary.json()
    assert body["point_count"] == 0
    assert all(p["latitude"] is not None and p["longitude"] is not None for p in body["points"])


def test_manual_boundary_polygon_lock_and_self_intersection_guards(client):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Manual Poly"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Hinh L"}).json()
    zone_id = zone["id"]

    # Pin 4 points in self-intersecting bowtie order
    bowtie_pts = [
        (10.9500, 106.8400),
        (10.9504, 106.8404),
        (10.9500, 106.8404),
        (10.9504, 106.8400),
    ]
    for idx, (lat, lon) in enumerate(bowtie_pts, 1):
        ing = client.post("/api/v1/telemetry/", json={
            "device_id": "ESP32_BOWTIE",
            "moisture": 55.0,
            "temperature": 27.5,
            "ec": 720.0,
            "ph": 6.5,
            "nitrogen": 50.0,
            "phosphorus": 25.0,
            "potassium": 80.0,
            "sample_count": 10,
        })
        assert ing.status_code == 201
        pin = client.post("/api/v1/telemetry/pin-point", json={
            "device_id": "ESP32_BOWTIE",
            "telemetry_record_id": ing.json()["record_id"],
            "zone_id": zone_id,
            "latitude": lat,
            "longitude": lon,
            "point_label": f"Đỉnh {idx}",
        })
        assert pin.status_code == 201

    # 1. rebuild(mode="ordered") on bowtie order -> 400
    bad_ordered = client.post(
        f"/api/v1/farms/zones/{zone_id}/boundary/rebuild",
        json={"mode": "ordered"},
    )
    assert bad_ordered.status_code == 400

    # 2. PUT /boundary with self-intersecting polygon -> 400
    bad_manual = client.put(
        f"/api/v1/farms/zones/{zone_id}/boundary",
        json={
            "coordinates": [
                [106.8400, 10.9500],
                [106.8404, 10.9504],
                [106.8404, 10.9500],
                [106.8400, 10.9504],
            ],
            "boundary_locked": True,
        },
    )
    assert bad_manual.status_code == 400

    # 3. PUT /boundary with valid L-shaped concave polygon -> 200, manual & locked
    l_coords = [
        [106.8400, 10.9500],
        [106.8404, 10.9500],
        [106.8404, 10.9502],
        [106.8402, 10.9502],
        [106.8402, 10.9504],
        [106.8400, 10.9504],
    ]
    put_res = client.put(
        f"/api/v1/farms/zones/{zone_id}/boundary",
        json={"coordinates": l_coords, "boundary_locked": True},
    )
    assert put_res.status_code == 200
    pdata = put_res.json()
    assert pdata["boundary_source"] == "manual"
    assert pdata["boundary_locked"] is True
    assert pdata["vertex_count"] == 6
    assert pdata["area_m2"] > 0
    assert pdata["boundary_geojson"]["type"] == "Polygon"

    summary = client.get(f"/api/v1/farms/zones/{zone_id}/map-summary").json()
    assert summary["boundary_source"] == "manual"
    assert summary["boundary_locked"] is True

    # 4. Locked boundary refuses rebuild -> 409 Conflict
    locked_reb = client.post(
        f"/api/v1/farms/zones/{zone_id}/boundary/rebuild",
        json={"mode": "convex_hull"},
    )
    assert locked_reb.status_code == 409

    # 5. Force rebuild overrides lock -> 200, resets boundary_source="auto"
    force_reb = client.post(
        f"/api/v1/farms/zones/{zone_id}/boundary/rebuild",
        json={"mode": "convex_hull", "force": True},
    )
    assert force_reb.status_code == 200
    assert force_reb.json()["boundary_source"] == "auto"
    assert force_reb.json()["boundary_locked"] is False

    # 6. Lock via PATCH, verify 409, then unlock via PATCH and rebuild succeeds
    lock_on = client.patch(
        f"/api/v1/farms/zones/{zone_id}/boundary/lock",
        json={"boundary_locked": True},
    )
    assert lock_on.status_code == 200
    assert lock_on.json()["boundary_locked"] is True
    assert client.post(
        f"/api/v1/farms/zones/{zone_id}/boundary/rebuild",
        json={"mode": "convex_hull"},
    ).status_code == 409

    lock_off = client.patch(
        f"/api/v1/farms/zones/{zone_id}/boundary/lock",
        json={"boundary_locked": False},
    )
    assert lock_off.status_code == 200
    assert lock_off.json()["boundary_locked"] is False

    reb_ok = client.post(
        f"/api/v1/farms/zones/{zone_id}/boundary/rebuild",
        json={"mode": "convex_hull"},
    )
    assert reb_ok.status_code == 200
    assert reb_ok.json()["boundary_source"] == "auto"
    assert reb_ok.json()["boundary_locked"] is False


def test_manual_boundary_and_lock_enforce_admin_api_key(client, db_session):
    farm = client.post("/api/v1/farms/", json={"name": "Vuon Auth"}).json()
    zone = client.post(f"/api/v1/farms/{farm['id']}/zones", json={"name": "Lo Auth"}).json()
    zone_id = zone["id"]

    owner_headers = {"Authorization": client.headers.pop("Authorization")}
    _, stranger_headers = create_auth_user(
        db_session, email="stranger.boundary@smartsoil.vn", role="USER"
    )

    valid_poly = {
        "coordinates": [
            [106.8400, 10.9500],
            [106.8404, 10.9500],
            [106.8404, 10.9504],
        ],
        "boundary_locked": True,
    }

    assert client.put(f"/api/v1/farms/zones/{zone_id}/boundary", json=valid_poly).status_code == 401
    assert client.put(
        f"/api/v1/farms/zones/{zone_id}/boundary",
        json=valid_poly,
        headers=stranger_headers,
    ).status_code == 403

    assert client.patch(
        f"/api/v1/farms/zones/{zone_id}/boundary/lock",
        json={"boundary_locked": True},
    ).status_code == 401
    assert client.patch(
        f"/api/v1/farms/zones/{zone_id}/boundary/lock",
        json={"boundary_locked": True},
        headers=stranger_headers,
    ).status_code == 403

    assert client.put(
        f"/api/v1/farms/zones/{zone_id}/boundary",
        json=valid_poly,
        headers=owner_headers,
    ).status_code == 200
    assert client.patch(
        f"/api/v1/farms/zones/{zone_id}/boundary/lock",
        json={"boundary_locked": False},
        headers=owner_headers,
    ).status_code == 200

