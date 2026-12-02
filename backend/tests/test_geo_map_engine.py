import math


def test_telemetry_ingest_and_query_persists_geo_and_sample_count(client):
    payload = {
        "device_id": "ESP32_GEO_01",
        "moisture": 58.2,
        "temperature": 27.4,
        "ec": 720.0,
        "ph": 6.5,
        "nitrogen": 52.0,
        "phosphorus": 28.0,
        "potassium": 88.0,
        "latitude": 10.82315,
        "longitude": 106.62972,
        "location_accuracy_m": 4.2,
        "location_label": "Góc Tây Bắc",
        "location_source": "web_gps",
        "located_at": "2026-12-02T15:30:00Z",
        "sample_count": 10,
    }
    res = client.post("/api/v1/telemetry/", json=payload)
    assert res.status_code == 201

    latest = client.get("/api/v1/telemetry/latest?device_id=ESP32_GEO_01").json()
    assert latest["latitude"] == 10.82315
    assert latest["longitude"] == 106.62972
    assert latest["location_accuracy_m"] == 4.2
    assert latest["location_label"] == "Góc Tây Bắc"
    assert latest["location_source"] == "web_gps"
    assert latest["located_at"] is not None
    assert latest["sample_count"] == 10

    csv_res = client.get("/api/v1/telemetry/export-csv?device_id=ESP32_GEO_01")
    assert csv_res.status_code == 200
    assert "latitude,longitude,location_accuracy_m,location_label,location_source,located_at,sample_count" in csv_res.text
    assert "10.82315" in csv_res.text


def test_convex_hull_4_corners_any_order_and_area_m2():
    from app.modules.geo_map.geometry import compute_convex_hull, compute_polygon_area_m2

    # Tạo hình vuông ~10m x 10m tại TP.HCM, truyền theo thứ tự CHÉO (NW -> SE -> NE -> SW)
    lat0, lon0 = 10.823100, 106.629700
    dlat = 10.0 / 111320.0
    dlon = 10.0 / (111320.0 * math.cos(math.radians(lat0)))

    crossed = [
        (lon0, lat0 + dlat),          # NW
        (lon0 + dlon, lat0),          # SE
        (lon0 + dlon, lat0 + dlat),   # NE
        (lon0, lat0),                 # SW
    ]
    hull = compute_convex_hull(crossed)
    assert len(hull) == 4
    area = compute_polygon_area_m2(hull)
    assert 98.0 <= area <= 102.0


def test_map_checkin_and_geojson_api_handles_1_2_and_4_points(client):
    lat0, lon0 = 10.823100, 106.629700
    dlat = 10.0 / 111320.0
    dlon = 10.0 / (111320.0 * math.cos(math.radians(lat0)))
    corners = [
        ("Góc 1 (NW)", lat0 + dlat, lon0, 40.0),
        ("Góc 2 (SE)", lat0, lon0 + dlon, 70.0),
        ("Góc 3 (NE)", lat0 + dlat, lon0 + dlon, 55.0),
        ("Góc 4 (SW)", lat0, lon0, 65.0),
    ]

    for idx, (label, lat, lon, moist) in enumerate(corners, 1):
        chk = client.post("/api/v1/map/checkin", json={
            "device_id": "ESP32_MAP_01",
            "latitude": lat,
            "longitude": lon,
            "location_accuracy_m": 3.5,
            "location_label": label,
            "location_source": "web_gps",
        })
        assert chk.status_code == 200

        # ESP32 gửi telemetry KHÔNG kèm tọa độ -> tự động thừa hưởng tọa độ vừa check-in
        ing = client.post("/api/v1/telemetry/", json={
            "device_id": "ESP32_MAP_01",
            "moisture": moist, "temperature": 28.0, "ec": 700.0, "ph": 6.5,
            "nitrogen": 50.0, "phosphorus": 30.0, "potassium": 85.0, "sample_count": 10,
        })
        assert ing.status_code == 201

        if idx == 1:
            g1 = client.get("/api/v1/map/geojson?device_id=ESP32_MAP_01").json()
            assert g1["geometry_mode"] == "point"
            assert g1["point_count"] == 1
        elif idx == 2:
            g2 = client.get("/api/v1/map/geojson?device_id=ESP32_MAP_01").json()
            assert g2["geometry_mode"] == "line"
            assert g2["distance_m"] > 10.0

    g4 = client.get("/api/v1/map/geojson?device_id=ESP32_MAP_01&metric=moisture").json()
    assert g4["geometry_mode"] == "polygon"
    assert g4["point_count"] == 4
    assert 98.0 <= g4["area_m2"] <= 102.0
    assert len(g4["idw_grid"]) > 0
    geom_types = {f["geometry"]["type"] for f in g4["geojson"]["features"]}
    assert "Polygon" in geom_types
    assert "Point" in geom_types


def test_checkin_is_one_shot_and_points_can_be_removed(client):
    # Chốt 1 điểm chấm tay (mặc định one_shot=True)
    chk = client.post("/api/v1/map/checkin", json={
        "device_id": "ESP32_ONESHOT",
        "latitude": 10.8235,
        "longitude": 106.6299,
        "location_label": "Chấm nhầm",
        "location_source": "manual_pin",
    })
    assert chk.status_code == 200

    # Bản ghi 1 nhận tọa độ vừa chốt
    r1 = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_ONESHOT",
        "moisture": 50.0, "temperature": 28.0, "ec": 600.0, "ph": 6.5,
        "nitrogen": 40.0, "phosphorus": 20.0, "potassium": 60.0, "sample_count": 10,
    })
    assert r1.status_code == 201
    id1 = r1.json()["record_id"]

    # Bản ghi 2 KHÔNG được tự động dính tọa độ cũ nữa
    r2 = client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_ONESHOT",
        "moisture": 51.0, "temperature": 28.0, "ec": 610.0, "ph": 6.5,
        "nitrogen": 40.0, "phosphorus": 20.0, "potassium": 60.0, "sample_count": 10,
    })
    assert r2.status_code == 201

    hist = client.get("/api/v1/telemetry/history?device_id=ESP32_ONESHOT&limit=5").json()
    by_id = {x["id"]: x for x in hist}
    assert by_id[id1]["latitude"] == 10.8235
    assert by_id[r2.json()["record_id"]]["latitude"] is None

    # Gỡ riêng 1 điểm khỏi bản đồ (vẫn giữ số đo cảm biến)
    del_one = client.delete(f"/api/v1/map/points/{id1}")
    assert del_one.status_code == 200
    assert del_one.json()["cleared_count"] == 1

    g_after = client.get("/api/v1/map/geojson?device_id=ESP32_ONESHOT").json()
    assert g_after["point_count"] == 0

    # Gỡ hàng loạt các điểm manual_pin
    client.post("/api/v1/telemetry/", json={
        "device_id": "ESP32_ONESHOT",
        "moisture": 52.0, "temperature": 28.0, "ec": 620.0, "ph": 6.5,
        "latitude": 10.8240, "longitude": 106.6300, "location_source": "manual_pin", "sample_count": 10,
    })
    del_bulk = client.delete("/api/v1/map/points?device_id=ESP32_ONESHOT&source=manual_pin")
    assert del_bulk.status_code == 200
    assert del_bulk.json()["cleared_count"] == 1
    assert client.get("/api/v1/map/geojson?device_id=ESP32_ONESHOT").json()["point_count"] == 0
