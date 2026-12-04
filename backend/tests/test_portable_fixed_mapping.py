import math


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
