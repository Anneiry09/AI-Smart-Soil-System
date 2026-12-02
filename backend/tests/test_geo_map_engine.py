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
