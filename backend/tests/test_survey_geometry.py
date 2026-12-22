"""
Unit tests và integration test cho AEQD Geometry Engine (survey_geometry.py)
và endpoint GET /api/v1/map/survey-area.
"""

from datetime import datetime, timedelta, timezone
import math
from typing import List, Optional, Tuple

import numpy as np
from pyproj import Transformer
import shapely
from shapely.geometry import shape

from app.modules.farms.models import Device, Farm, Zone
from app.modules.geo_map.survey_geometry import SurveyInputPoint, build_survey_area_geometry
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.models import SoilBatch, TelemetryRecord
from tests.conftest import create_auth_user

BASE_LAT = 21.0285
BASE_LON = 105.8542
_BASE_PROJ = f"+proj=aeqd +lat_0={BASE_LAT} +lon_0={BASE_LON} +datum=WGS84 +units=m +no_defs"
_TO_WGS84 = Transformer.from_crs(_BASE_PROJ, "EPSG:4326", always_xy=True)
_TO_AEQD = Transformer.from_crs("EPSG:4326", _BASE_PROJ, always_xy=True)


def _xy_to_latlon(dx_m: float, dy_m: float) -> Tuple[float, float]:
    lon, lat = _TO_WGS84.transform(dx_m, dy_m)
    return float(lat), float(lon)


def _geojson_area_m2(geojson_dict: dict) -> float:
    geom = shape(geojson_dict)
    projected = shapely.transform(
        geom,
        lambda coords: np.column_stack(_TO_AEQD.transform(coords[:, 0], coords[:, 1])),
    )
    return float(projected.area)


def _make_point(
    batch_id: int,
    dx_m: float,
    dy_m: float,
    accuracy_m: Optional[float] = 3.0,
    coord_source: str = "gps_filtered",
    measured_at: Optional[str] = "2026-04-12T08:00:00+00:00",
    moisture: float = 45.0,
    ai_summary: Optional[dict] = None,
) -> SurveyInputPoint:
    lat, lon = _xy_to_latlon(dx_m, dy_m)
    return SurveyInputPoint(
        batch_id=batch_id,
        telemetry_record_id=batch_id * 10,
        lat=lat,
        lon=lon,
        accuracy_m=accuracy_m,
        coord_source=coord_source,
        measured_at=measured_at,
        metrics={
            "moisture": moisture,
            "temperature": 26.5,
            "ec": 420.0,
            "ph": 6.5,
            "nitrogen": 40.0,
            "phosphorus": 25.0,
            "potassium": 110.0,
        },
        ai_summary=ai_summary,
        point_label=f"Điểm #{batch_id}",
    )


def test_survey_geometry_empty_zero_points():
    res = build_survey_area_geometry([], buffer_m=1.5)
    assert res["hull_type"] == "none"
    assert res["area_m2"] == 0.0
    assert res["sample_count"] == 0
    assert res["buffer_m"] == 1.5
    assert res["raw_hull"] is None
    assert res["boundary"] is None
    assert res["voronoi_cells"] == []
    assert res["points"] == []
    assert res["outlier_batch_ids"] == []


def test_survey_geometry_single_point_circle():
    buffer_m = 2.0
    pts = [_make_point(1, 0.0, 0.0, moisture=52.3)]
    res = build_survey_area_geometry(pts, buffer_m=buffer_m, metric="moisture")

    expected_area = math.pi * (buffer_m ** 2)
    assert res["hull_type"] == "point"
    assert res["sample_count"] == 1
    assert res["raw_hull"] is None
    assert res["boundary"] is not None
    assert shape(res["boundary"]).is_valid
    assert abs(res["area_m2"] - expected_area) < 0.3
    assert len(res["voronoi_cells"]) == 1
    assert res["voronoi_cells"][0]["batch_id"] == 1
    assert res["voronoi_cells"][0]["value"] == 52.3
    assert shape(res["voronoi_cells"][0]["geometry"]).is_valid


def test_survey_geometry_two_points_capsule_10m():
    buffer_m = 1.5
    pts = [
        _make_point(1, 0.0, 0.0, moisture=40.0),
        _make_point(2, 10.0, 0.0, moisture=55.0),
    ]
    res = build_survey_area_geometry(pts, buffer_m=buffer_m)

    expected_area = 10.0 * 2.0 * buffer_m + math.pi * (buffer_m ** 2)
    assert res["hull_type"] == "line"
    assert res["sample_count"] == 2
    assert res["raw_hull"] is None
    assert shape(res["boundary"]).is_valid
    assert abs(res["area_m2"] - expected_area) < 0.4
    assert len(res["voronoi_cells"]) == 2
    assert {c["batch_id"] for c in res["voronoi_cells"]} == {1, 2}

    total_cell_area = sum(_geojson_area_m2(c["geometry"]) for c in res["voronoi_cells"])
    boundary_area = _geojson_area_m2(res["boundary"])
    assert abs(total_cell_area - boundary_area) < 0.1


def test_survey_geometry_three_collinear_points():
    buffer_m = 1.5
    pts = [
        _make_point(1, 0.0, 0.0, moisture=30.0),
        _make_point(2, 6.0, 0.0, moisture=45.0),
        _make_point(3, 12.0, 0.0, moisture=60.0),
    ]
    res = build_survey_area_geometry(pts, buffer_m=buffer_m)

    assert res["hull_type"] == "line"
    assert res["sample_count"] == 3
    assert res["raw_hull"] is None
    assert shape(res["boundary"]).is_valid
    assert len(res["voronoi_cells"]) == 3
    assert {c["batch_id"] for c in res["voronoi_cells"]} == {1, 2, 3}

    boundary_area = _geojson_area_m2(res["boundary"])
    cells_area = sum(_geojson_area_m2(c["geometry"]) for c in res["voronoi_cells"])
    assert abs(cells_area - boundary_area) < 0.1


def test_survey_geometry_deduplicates_close_points_keeping_newest():
    pts = [
        _make_point(10, 0.0, 0.0, measured_at="2026-04-12T08:00:00+00:00", moisture=35.0),
        _make_point(11, 0.1, 0.05, measured_at="2026-04-12T08:05:00+00:00", moisture=48.0),
    ]
    res = build_survey_area_geometry(pts, buffer_m=1.5)

    assert res["hull_type"] == "point"
    assert res["sample_count"] == 2
    # Voronoi chỉ dựng cho điểm mới nhất (batch_id = 11) sau khi khử trùng < 0.2 m
    assert len(res["voronoi_cells"]) == 1
    assert res["voronoi_cells"][0]["batch_id"] == 11
    assert res["voronoi_cells"][0]["value"] == 48.0
    # Danh sách points vẫn trả đầy đủ cả 2 điểm
    assert len(res["points"]) == 2
    assert {p["batch_id"] for p in res["points"]} == {10, 11}


def test_survey_geometry_six_points_z_shape_convex():
    coords = [
        (0.0, 10.0),
        (5.0, 10.0),
        (10.0, 10.0),
        (5.0, 5.0),
        (0.0, 0.0),
        (10.0, 0.0),
    ]
    pts = [_make_point(i + 1, x, y, moisture=40.0 + i) for i, (x, y) in enumerate(coords)]
    buffer_m = 1.5
    res = build_survey_area_geometry(pts, buffer_m=buffer_m, use_concave=False)

    assert res["hull_type"] == "convex"
    assert res["sample_count"] == 6
    assert res["raw_hull"] is not None
    assert res["boundary"] is not None
    assert shape(res["raw_hull"]).is_valid
    assert shape(res["boundary"]).is_valid
    assert len(res["voronoi_cells"]) == 6

    # Hình vuông 10x10 m + buffer tròn 1.5 m -> 100 + 4 * 10 * 1.5 + pi * 1.5^2 ≈ 167.07 m²
    expected_area = 100.0 + 4.0 * 10.0 * buffer_m + math.pi * (buffer_m ** 2)
    assert abs(res["area_m2"] - expected_area) < 0.8


def test_survey_geometry_ten_points_l_shape_concave_smaller_than_convex():
    # 10 điểm tạo hình chữ L rộng 20m x 20m với cạnh dày 3m
    l_coords = [
        (0.0, 0.0),
        (0.0, 7.0),
        (0.0, 14.0),
        (0.0, 20.0),
        (3.0, 20.0),
        (3.0, 12.0),
        (3.0, 3.0),
        (10.0, 3.0),
        (20.0, 3.0),
        (20.0, 0.0),
    ]
    pts = [_make_point(i + 1, x, y, moisture=35.0 + i) for i, (x, y) in enumerate(l_coords)]

    convex_res = build_survey_area_geometry(pts, buffer_m=1.5, use_concave=False)
    concave_res = build_survey_area_geometry(pts, buffer_m=1.5, use_concave=True, concave_ratio=0.35)

    assert convex_res["hull_type"] == "convex"
    assert concave_res["hull_type"] == "concave"
    assert shape(concave_res["raw_hull"]).is_valid
    assert shape(concave_res["boundary"]).is_valid
    assert concave_res["area_m2"] < convex_res["area_m2"]
    assert len(concave_res["voronoi_cells"]) == 10


def test_survey_geometry_outlier_detection_and_exclusion():
    pts = [
        _make_point(1, 0.0, 0.0),
        _make_point(2, 6.0, 0.0),
        _make_point(3, 3.0, 5.0),
        _make_point(4, 60.0, 0.0),  # Ngoại lai > 25 m so với điểm gần nhất
    ]

    res_keep = build_survey_area_geometry(pts, buffer_m=1.5, exclude_outliers=False)
    assert res_keep["outlier_batch_ids"] == [4]
    assert res_keep["sample_count"] == 4
    assert len(res_keep["voronoi_cells"]) == 4

    res_excl = build_survey_area_geometry(pts, buffer_m=1.5, exclude_outliers=True)
    assert res_excl["outlier_batch_ids"] == [4]
    assert res_excl["sample_count"] == 3
    assert res_excl["hull_type"] == "convex"
    assert {c["batch_id"] for c in res_excl["voronoi_cells"]} == {1, 2, 3}
    assert res_excl["area_m2"] < res_keep["area_m2"]

    # Điểm ngoại lai vẫn được giữ trong danh sách points với cờ is_outlier = True
    by_id = {p["batch_id"]: p for p in res_excl["points"]}
    assert set(by_id.keys()) == {1, 2, 3, 4}
    assert by_id[4]["is_outlier"] is True
    assert by_id[4]["excluded_low_accuracy"] is False
    assert by_id[1]["is_outlier"] is False


def test_survey_geometry_all_outliers_excluded_no_zero_division():
    pts = [
        _make_point(1, 0.0, 0.0),
        _make_point(2, 40.0, 0.0),
        _make_point(3, 80.0, 0.0),
    ]
    res = build_survey_area_geometry(pts, buffer_m=1.5, exclude_outliers=True)

    assert res["hull_type"] == "none"
    assert res["area_m2"] == 0.0
    assert res["sample_count"] == 0
    assert res["raw_hull"] is None
    assert res["boundary"] is None
    assert res["voronoi_cells"] == []
    assert sorted(res["outlier_batch_ids"]) == [1, 2, 3]
    assert len(res["points"]) == 3
    assert all(p["is_outlier"] is True for p in res["points"])


def test_survey_geometry_accuracy_threshold_15m_vs_25m():
    pts = [
        _make_point(1, 0.0, 0.0, accuracy_m=5.0, coord_source="gps_filtered"),
        _make_point(2, 8.0, 0.0, accuracy_m=15.0, coord_source="gps_web"),
        _make_point(3, 4.0, 6.0, accuracy_m=None, coord_source="manual_pin"),
        _make_point(4, 10.0, 10.0, accuracy_m=20.0, coord_source="gps_filtered"),  # 15 < acc <= 25
        _make_point(5, 12.0, 12.0, accuracy_m=30.0, coord_source="gps_filtered"),  # > 25: loại bỏ hoàn toàn
    ]
    res = build_survey_area_geometry(pts, buffer_m=1.5)

    assert res["hull_type"] == "convex"
    assert res["sample_count"] == 3
    assert {c["batch_id"] for c in res["voronoi_cells"]} == {1, 2, 3}

    by_id = {p["batch_id"]: p for p in res["points"]}
    assert set(by_id.keys()) == {1, 2, 3, 4}
    assert 5 not in by_id
    assert by_id[4]["excluded_low_accuracy"] is True
    assert by_id[4]["is_outlier"] is False
    assert by_id[3]["excluded_low_accuracy"] is False


def test_api_get_survey_area_integration(client, db_session, monkeypatch):
    monkeypatch.setattr(
        "app.modules.recommendations.service.get_weather_by_coords",
        lambda lat, lon: {"humidity": 75.0, "rainfall": 0.0, "source": "mock"},
    )
    now = datetime.now(timezone.utc)
    owner, auth_headers = create_auth_user(db_session, email="survey.owner@smartsoil.vn")

    farm = Farm(owner_user_id=owner.id, name="Trang trại thử nghiệm AEQD")
    db_session.add(farm)
    db_session.flush()

    zone = Zone(farm_id=farm.id, name="Vườn thử nghiệm AEQD", crop_type="Lúa", soil_type="Phù sa")
    db_session.add(zone)
    db_session.flush()

    device = Device(
        device_id="ESP32_SURVEY_01",
        name="Survey Probe 01",
        zone_id=zone.id,
        owner_user_id=owner.id,
        claimed_at=now,
    )
    db_session.add(device)
    db_session.flush()

    def _add_batch(
        seq: int,
        dx_m: float,
        dy_m: float,
        *,
        sample_status: str = "READY",
        location_status: str = "CONFIRMED",
        accuracy_m: Optional[float] = 4.0,
        coord_source: Optional[str] = "gps_filtered",
        data_quality: str = "VALID",
        moisture: float = 50.0,
        with_ai: bool = False,
    ) -> SoilBatch:
        lat, lon = _xy_to_latlon(dx_m, dy_m)
        rec = TelemetryRecord(
            device_id=device.device_id,
            owner_user_id=owner.id,
            zone_id=zone.id,
            moisture=moisture,
            temperature=27.0,
            ec=450.0,
            ph=6.4,
            nitrogen=42.0,
            phosphorus=28.0,
            potassium=120.0,
            data_quality=data_quality,
            point_label=f"P{seq}",
            environment_label="field_soil",
            created_at=now + timedelta(minutes=seq),
        )
        db_session.add(rec)
        db_session.flush()

        batch = SoilBatch(
            device_id=device.device_id,
            owner_user_id=owner.id,
            control_epoch=1,
            batch_seq=seq,
            mode="SINGLE_BATCH",
            zone_id=zone.id,
            telemetry_record_id=rec.id,
            sample_status=sample_status,
            location_status=location_status,
            lat=lat if location_status != "UNLOCATED" else None,
            lon=lon if location_status != "UNLOCATED" else None,
            accuracy_m=accuracy_m,
            coord_source=coord_source,
            completed_at=now + timedelta(minutes=seq),
        )
        db_session.add(batch)
        db_session.flush()

        if with_ai:
            # Thêm 2 bản ghi AIEvaluation cho cùng 1 telemetry để kiểm tra DISTINCT ON lấy bản mới nhất
            db_session.add(
                AIEvaluation(
                    telemetry_id=rec.id,
                    device_id=device.device_id,
                    owner_user_id=owner.id,
                    health_code="MODERATE",
                    health_score=70.0,
                    soil_profile_code="LOAM",
                    risk_level="LOW",
                    created_at=now + timedelta(minutes=seq, seconds=1),
                )
            )
            db_session.add(
                AIEvaluation(
                    telemetry_id=rec.id,
                    device_id=device.device_id,
                    owner_user_id=owner.id,
                    health_code="GOOD",
                    health_score=88.5,
                    soil_profile_code="ALLUVIAL",
                    risk_level="NONE",
                    recommended_crops=[{"crop": "Lúa", "score": 0.92}],
                    action_plan=[{"action": "Duy trì độ ẩm"}],
                    created_at=now + timedelta(minutes=seq, seconds=10),
                )
            )
            db_session.flush()

        return batch

    # 3 điểm hợp lệ dựng hull/Voronoi (bao gồm manual_pin với accuracy_m=None)
    b1 = _add_batch(1, 0.0, 0.0, accuracy_m=4.0, coord_source="gps_filtered", moisture=48.0, with_ai=True)
    b2 = _add_batch(2, 10.0, 0.0, accuracy_m=8.5, coord_source="gps_web", moisture=52.0)
    b3 = _add_batch(3, 5.0, 8.0, accuracy_m=None, coord_source="manual_pin", moisture=56.0)

    # 1 điểm 15..25 m: không dựng hull/Voronoi nhưng giữ trong points với excluded_low_accuracy=True
    b_low = _add_batch(4, 15.0, 15.0, accuracy_m=20.0, coord_source="gps_filtered", moisture=41.0)

    # Các điểm phải bị lọc bỏ hoàn toàn
    _add_batch(5, 2.0, 2.0, accuracy_m=30.0, coord_source="gps_filtered")  # GPS > 25m
    _add_batch(6, 3.0, 3.0, location_status="UNLOCATED", coord_source=None)  # UNLOCATED
    _add_batch(7, 4.0, 4.0, location_status="DRAFT", accuracy_m=5.0)  # DRAFT
    _add_batch(8, 5.0, 5.0, sample_status="COLLECTING", accuracy_m=5.0)  # COLLECTING
    _add_batch(9, 6.0, 6.0, data_quality="HARDWARE_ERROR", accuracy_m=5.0)  # HARDWARE_ERROR

    db_session.commit()

    resp = client.get(
        "/api/v1/map/survey-area",
        params={"zone_id": zone.id, "buffer_m": 1.5, "metric": "moisture"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()

    assert data["metric"] == "moisture"
    assert data["hull_type"] == "convex"
    assert data["sample_count"] == 3
    assert data["area_m2"] > 40.0
    assert data["raw_hull"] is not None
    assert data["boundary"] is not None
    assert shape(data["boundary"]).is_valid

    voronoi_ids = {c["batch_id"] for c in data["voronoi_cells"]}
    assert voronoi_ids == {b1.id, b2.id, b3.id}

    points_by_id = {p["batch_id"]: p for p in data["points"]}
    assert set(points_by_id.keys()) == {b1.id, b2.id, b3.id, b_low.id}
    assert points_by_id[b_low.id]["excluded_low_accuracy"] is True
    assert points_by_id[b_low.id]["is_outlier"] is False
    assert points_by_id[b3.id]["coord_source"] == "manual_pin"
    assert points_by_id[b3.id]["excluded_low_accuracy"] is False

    # Kiểm tra ai_summary lấy đúng bản mới nhất từ DISTINCT ON
    ai_sum = points_by_id[b1.id]["ai_summary"]
    assert ai_sum is not None
    assert ai_sum["health_code"] == "GOOD"
    assert ai_sum["health_score"] == 88.5
    assert ai_sum["soil_profile_code"] == "ALLUVIAL"
    assert ai_sum["overall_title"]
    assert ai_sum["health_label_vi"]
    # b2 là mẫu VALID chưa có AIEvaluation -> tự động chấm bù khi tải bản đồ
    assert points_by_id[b2.id]["ai_summary"] is not None
    assert points_by_id[b2.id]["ai_summary"]["health_score"] is not None
    assert points_by_id[b2.id]["data_quality"] == "VALID"


def test_survey_geometry_health_score_metric_and_data_quality():
    pts = [
        SurveyInputPoint(
            batch_id=1,
            lat=10.8230,
            lon=106.6290,
            accuracy_m=4.0,
            coord_source="gps_filtered",
            measured_at="2026-12-22T01:00:00+00:00",
            metrics={"moisture": 55.0},
            ai_summary={"health_score": 84.0, "overall_title": "Đất phì nhiêu tốt"},
            data_quality="VALID",
        ),
        SurveyInputPoint(
            batch_id=2,
            lat=10.8230,
            lon=106.6291,
            accuracy_m=4.0,
            coord_source="gps_filtered",
            measured_at="2026-12-22T01:05:00+00:00",
            metrics={"moisture": 32.0},
            ai_summary={"health_score": 52.0, "overall_title": "Đất trung bình"},
            data_quality="VALID",
        ),
        SurveyInputPoint(
            batch_id=3,
            lat=10.8231,
            lon=106.62905,
            accuracy_m=4.0,
            coord_source="gps_filtered",
            measured_at="2026-12-22T01:10:00+00:00",
            metrics={"moisture": 3.0},
            ai_summary=None,
            data_quality="AIR_IDLE",
        ),
    ]
    res = build_survey_area_geometry(pts, buffer_m=1.5, metric="health_score")
    vals_by_batch = {c["batch_id"]: c["value"] for c in res["voronoi_cells"]}
    assert vals_by_batch == {1: 84.0, 2: 52.0, 3: None}
    qual_by_batch = {p["batch_id"]: p["data_quality"] for p in res["points"]}
    assert qual_by_batch == {1: "VALID", 2: "VALID", 3: "AIR_IDLE"}


def test_api_survey_area_health_score_enriches_ai_summary_and_skips_air_idle_backfill(
    client, db_session, monkeypatch
):
    weather_calls = []

    def _mock_weather(lat: float, lon: float):
        weather_calls.append((lat, lon))
        return {"humidity": 76.0, "rainfall": 1.5, "source": "mock"}

    monkeypatch.setattr("app.modules.recommendations.service.get_weather_by_coords", _mock_weather)

    now = datetime.now(timezone.utc).replace(microsecond=0)
    owner, auth_headers = create_auth_user(db_session, email="survey.ai.backfill@smartsoil.vn")
    farm = Farm(owner_user_id=owner.id, name="Trang trại AI Map")
    db_session.add(farm)
    db_session.flush()
    zone = Zone(farm_id=farm.id, name="Lô AI Map", crop_type="Sầu riêng")
    db_session.add(zone)
    db_session.flush()
    device = Device(device_id="ESP32_SURVEY_AI_01", name="Probe AI", zone_id=zone.id, owner_user_id=owner.id, claimed_at=now)
    db_session.add(device)
    db_session.flush()

    def _seed(seq, dx, dy, *, moisture=55.0, ec=700.0, ph=6.5, dq="VALID"):
        lat, lon = _xy_to_latlon(dx, dy)
        rec = TelemetryRecord(
            device_id=device.device_id,
            owner_user_id=owner.id,
            zone_id=zone.id,
            moisture=moisture,
            temperature=27.0,
            ec=ec,
            ph=ph,
            nitrogen=80.0 if ec > 0 else 0.0,
            phosphorus=35.0 if ec > 0 else 0.0,
            potassium=120.0 if ec > 0 else 0.0,
            data_quality=dq,
            is_field_soil=True,
            latitude=lat,
            longitude=lon,
            point_label=f"Điểm {seq}",
            created_at=now + timedelta(minutes=seq),
        )
        db_session.add(rec)
        db_session.flush()
        batch = SoilBatch(
            device_id=device.device_id,
            owner_user_id=owner.id,
            control_epoch=0,
            batch_seq=seq,
            mode="SINGLE_BATCH",
            zone_id=zone.id,
            telemetry_record_id=rec.id,
            sample_status="READY",
            location_status="CONFIRMED",
            lat=lat,
            lon=lon,
            accuracy_m=5.0,
            coord_source="gps_filtered",
            completed_at=now + timedelta(minutes=seq),
        )
        db_session.add(batch)
        db_session.flush()
        return batch, rec

    # 1. Điểm cũ có AIEvaluation legacy (payload_snapshot=None)
    b_legacy, r_legacy = _seed(1, 0.0, 0.0, moisture=30.0, ph=4.7)
    db_session.add(
        AIEvaluation(
            telemetry_id=r_legacy.id,
            device_id=device.device_id,
            owner_user_id=owner.id,
            health_code="KEM",
            health_score=34.0,
            soil_profile_code="ACID_POOR",
            risk_level="HIGH",
            payload_snapshot=None,
            created_at=now + timedelta(minutes=1),
        )
    )
    # 2. Điểm VALID đã đồng bộ trước đó nhưng thiếu AIEvaluation -> cần tự chấm bù
    b_missing, r_missing = _seed(2, 8.0, 0.0, moisture=58.0, ph=6.6, ec=820.0)
    # 3. Điểm AIR_IDLE (< 5% ẩm, EC/NPK=0) -> giữ trên bản đồ nhưng KHÔNG chấm AI
    b_air, r_air = _seed(3, 4.0, 7.0, moisture=2.5, ec=0.0, ph=6.8, dq="AIR_IDLE")
    db_session.commit()

    resp = client.get(
        "/api/v1/map/survey-area",
        params={"zone_id": zone.id, "metric": "health_score"},
        headers=auth_headers,
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["metric"] == "health_score"
    pts_by_id = {p["batch_id"]: p for p in body["points"]}
    cells_by_id = {c["batch_id"]: c for c in body["voronoi_cells"]}

    # Legacy row vẫn có fallback overall_title & health_label_vi rõ ràng
    legacy_ai = pts_by_id[b_legacy.id]["ai_summary"]
    assert legacy_ai["health_score"] == 34.0
    assert legacy_ai["health_label_vi"]
    assert legacy_ai["overall_title"]
    assert cells_by_id[b_legacy.id]["value"] == 34.0

    # Điểm VALID thiếu AI đã được chấm bù đầy đủ và lưu xuống DB
    backfilled_ai = pts_by_id[b_missing.id]["ai_summary"]
    assert backfilled_ai is not None
    assert backfilled_ai["health_score"] is not None
    assert backfilled_ai["overall_title"]
    assert backfilled_ai["overall_summary"]
    assert backfilled_ai["health_label_vi"]
    assert cells_by_id[b_missing.id]["value"] == backfilled_ai["health_score"]
    db_session.expire_all()
    assert db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == r_missing.id).count() == 1

    # Điểm AIR_IDLE không chấm AI và mang đúng data_quality
    assert pts_by_id[b_air.id]["ai_summary"] is None
    assert pts_by_id[b_air.id]["data_quality"] == "AIR_IDLE"
    assert cells_by_id[b_air.id]["value"] is None
    assert db_session.query(AIEvaluation).filter(AIEvaluation.telemetry_id == r_air.id).count() == 0
    assert len(weather_calls) == 1
