"""
Engine hình học hệ phẳng cục bộ AEQD cho vùng khảo sát đất nông nghiệp:
- Chiếu tọa độ WGS84 (lon, lat) sang Azimuthal Equidistant (đơn vị mét) đặt tại tâm tập điểm
- Lọc ngưỡng độ chính xác GPS (<= 15 m dựng hình, 15..25 m giữ lại với cờ excluded_low_accuracy)
- Phát hiện điểm ngoại lai (> 25 m so với điểm gần nhất)
- Khử trùng điểm gần nhau (< 0.2 m, giữ mẫu mới nhất)
- Dựng vùng bao (point / line / convex / concave) + buffer bo tròn (m)
- Phân vùng Voronoi cắt theo biên vùng khảo sát và chiếu ngược về GeoJSON WGS84
"""

from dataclasses import dataclass
from datetime import datetime, timezone
import math
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from pyproj import Transformer
import shapely
from shapely.geometry import LineString, MultiPoint, Point, Polygon, mapping
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

from app.modules.geo_map.geometry import haversine_distance_m

ELIGIBLE_ACCURACY_MAX_M = 15.0
VISIBLE_ACCURACY_MAX_M = 25.0
OUTLIER_NEAREST_DIST_M = 25.0
DEDUP_DISTANCE_M = 0.2
COLLINEAR_EPS = 1e-3


@dataclass
class SurveyInputPoint:
    batch_id: int
    lat: float
    lon: float
    accuracy_m: Optional[float]
    coord_source: str
    measured_at: Optional[str]
    metrics: Dict[str, Any]
    ai_summary: Optional[Dict[str, Any]]
    environment_label: Optional[str] = None
    point_label: Optional[str] = None
    telemetry_record_id: Optional[int] = None
    data_quality: Optional[str] = None


def _parse_measured_at_ts(measured_at: Optional[str]) -> float:
    if not measured_at:
        return float("-inf")
    try:
        raw = measured_at.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return float("-inf")


def _extract_polygonal(geom: BaseGeometry) -> Optional[BaseGeometry]:
    if geom is None or geom.is_empty:
        return None
    if geom.geom_type in ("Polygon", "MultiPolygon"):
        return geom if geom.area > 1e-6 else None
    if geom.geom_type == "GeometryCollection":
        polys = [g for g in geom.geoms if g.geom_type in ("Polygon", "MultiPolygon") and not g.is_empty]
        if not polys:
            return None
        merged = unary_union(polys)
        return merged if (not merged.is_empty and merged.area > 1e-6) else None
    return None


def _find_farthest_pair(coords: List[Tuple[float, float]]) -> Tuple[int, int, float]:
    best_i, best_j, best_d = 0, 1, -1.0
    n = len(coords)
    for i in range(n):
        xi, yi = coords[i]
        for j in range(i + 1, n):
            d = math.hypot(coords[j][0] - xi, coords[j][1] - yi)
            if d > best_d:
                best_i, best_j, best_d = i, j, d
    return best_i, best_j, best_d


def _build_collinear_voronoi(
    ordered: List[Tuple[SurveyInputPoint, float, float, float]],
    origin: Tuple[float, float],
    axis: Tuple[float, float],
    buffered: BaseGeometry,
    buffer_m: float,
) -> List[Tuple[SurveyInputPoint, BaseGeometry]]:
    x0, y0 = origin
    ux, uy = axis
    nx, ny = -uy, ux

    t_vals = [item[3] for item in ordered]
    t_min, t_max = t_vals[0], t_vals[-1]
    pad = max(t_max - t_min, 1.0) + max(buffer_m * 10.0, 50.0)

    def _to_xy(t: float, s: float) -> Tuple[float, float]:
        return (x0 + t * ux + s * nx, y0 + t * uy + s * ny)

    cells: List[Tuple[SurveyInputPoint, BaseGeometry]] = []
    k = len(ordered)
    for i, (pt_meta, _, _, t_i) in enumerate(ordered):
        t_lo = (t_min - pad) if i == 0 else (t_vals[i - 1] + t_i) / 2.0
        t_hi = (t_max + pad) if i == k - 1 else (t_i + t_vals[i + 1]) / 2.0
        strip = Polygon([
            _to_xy(t_lo, -pad),
            _to_xy(t_hi, -pad),
            _to_xy(t_hi, pad),
            _to_xy(t_lo, pad),
        ])
        clipped = _extract_polygonal(buffered.intersection(strip))
        if clipped is not None:
            cells.append((pt_meta, clipped))
    return cells


def _build_polygon_voronoi(
    dedup_points: List[Tuple[SurveyInputPoint, float, float]],
    mp: MultiPoint,
    buffered: BaseGeometry,
    buffer_m: float,
) -> List[Tuple[SurveyInputPoint, BaseGeometry]]:
    extend_env = buffered.envelope.buffer(max(buffer_m * 4.0, 20.0))
    vor = shapely.voronoi_polygons(mp, extend_to=extend_env)
    vor_polys = [g for g in vor.geoms if not g.is_empty]

    pt_geoms = [Point(x, y) for _, x, y in dedup_points]
    matched_idx_by_poly: Dict[int, int] = {}
    used_indices = set()

    # Ưu tiên khớp theo .contains(pt)
    for p_idx, poly in enumerate(vor_polys):
        for i, pt_geom in enumerate(pt_geoms):
            if i not in used_indices and poly.contains(pt_geom):
                matched_idx_by_poly[p_idx] = i
                used_indices.add(i)
                break

    # Fallback: khớp điểm gần nhất chưa được gán
    for p_idx, poly in enumerate(vor_polys):
        if p_idx in matched_idx_by_poly:
            continue
        remaining = [i for i in range(len(pt_geoms)) if i not in used_indices]
        if not remaining:
            break
        best_i = min(remaining, key=lambda i: poly.distance(pt_geoms[i]))
        matched_idx_by_poly[p_idx] = best_i
        used_indices.add(best_i)

    cells: List[Tuple[SurveyInputPoint, BaseGeometry]] = []
    for p_idx, poly in enumerate(vor_polys):
        pt_idx = matched_idx_by_poly.get(p_idx)
        if pt_idx is None:
            continue
        clipped = _extract_polygonal(poly.intersection(buffered))
        if clipped is not None:
            cells.append((dedup_points[pt_idx][0], clipped))
    return cells


def build_survey_area_geometry(
    points: List[SurveyInputPoint],
    buffer_m: float = 1.5,
    use_concave: bool = False,
    concave_ratio: float = 0.45,
    exclude_outliers: bool = False,
    metric: str = "moisture",
) -> Dict[str, Any]:
    """
    Dựng vùng khảo sát đất trên hệ phẳng cục bộ AEQD (m), trả về diện tích (m²),
    ranh giới bo tròn, đa giác bao gốc, các ô Voronoi và danh sách điểm có gắn cờ chất lượng.
    """
    retained: List[Tuple[SurveyInputPoint, bool]] = []
    eligible: List[SurveyInputPoint] = []

    for pt in points:
        is_manual = pt.coord_source == "manual_pin"
        if is_manual or (pt.accuracy_m is not None and pt.accuracy_m <= ELIGIBLE_ACCURACY_MAX_M):
            eligible.append(pt)
            retained.append((pt, False))
        elif pt.accuracy_m is not None and ELIGIBLE_ACCURACY_MAX_M < pt.accuracy_m <= VISIBLE_ACCURACY_MAX_M:
            retained.append((pt, True))
        # Ngược lại (không phải manual_pin và accuracy_m is None hoặc > 25 m): loại bỏ hoàn toàn

    outlier_batch_ids: List[int] = []
    if len(eligible) >= 3:
        for i, pi in enumerate(eligible):
            nearest_m = min(
                haversine_distance_m((pi.lon, pi.lat), (pj.lon, pj.lat))
                for j, pj in enumerate(eligible)
                if j != i
            )
            if nearest_m > OUTLIER_NEAREST_DIST_M:
                outlier_batch_ids.append(pi.batch_id)

    outlier_set = set(outlier_batch_ids)
    if exclude_outliers:
        active_points = [pt for pt in eligible if pt.batch_id not in outlier_set]
    else:
        active_points = list(eligible)

    serialized_points: List[Dict[str, Any]] = [
        {
            "batch_id": pt.batch_id,
            "telemetry_record_id": pt.telemetry_record_id,
            "lat": pt.lat,
            "lon": pt.lon,
            "accuracy_m": pt.accuracy_m,
            "coord_source": pt.coord_source,
            "measured_at": pt.measured_at,
            "environment_label": pt.environment_label,
            "point_label": pt.point_label,
            "metrics": dict(pt.metrics) if pt.metrics is not None else {},
            "ai_summary": pt.ai_summary,
            "data_quality": pt.data_quality,
            "is_outlier": (not is_low_acc) and (pt.batch_id in outlier_set),
            "excluded_low_accuracy": is_low_acc,
        }
        for pt, is_low_acc in retained
    ]

    # Guard bắt buộc sau khi lọc exclude_outliers để tránh ZeroDivisionError khi tính tâm AEQD
    if not active_points:
        return {
            "area_m2": 0.0,
            "sample_count": 0,
            "buffer_m": round(float(buffer_m), 2),
            "hull_type": "none",
            "raw_hull": None,
            "boundary": None,
            "voronoi_cells": [],
            "points": serialized_points,
            "outlier_batch_ids": outlier_batch_ids,
        }

    center_lat = sum(p.lat for p in active_points) / len(active_points)
    center_lon = sum(p.lon for p in active_points) / len(active_points)
    proj_str = f"+proj=aeqd +lat_0={center_lat} +lon_0={center_lon} +datum=WGS84 +units=m +no_defs"
    to_aeqd = Transformer.from_crs("EPSG:4326", proj_str, always_xy=True)
    to_wgs84 = Transformer.from_crs(proj_str, "EPSG:4326", always_xy=True)

    # Khử trùng tọa độ < 0.2 m, giữ mẫu mới nhất theo measured_at giảm dần (tie-break batch_id lớn hơn)
    projected: List[Tuple[SurveyInputPoint, float, float]] = []
    for pt in active_points:
        x, y = to_aeqd.transform(pt.lon, pt.lat)
        projected.append((pt, float(x), float(y)))

    projected.sort(
        key=lambda item: (_parse_measured_at_ts(item[0].measured_at), item[0].batch_id),
        reverse=True,
    )

    dedup_points: List[Tuple[SurveyInputPoint, float, float]] = []
    for pt, x, y in projected:
        if any(math.hypot(x - kx, y - ky) < DEDUP_DISTANCE_M for _, kx, ky in dedup_points):
            continue
        dedup_points.append((pt, x, y))

    n_dedup = len(dedup_points)
    raw_hull_geom: Optional[BaseGeometry] = None
    voronoi_entries: List[Tuple[SurveyInputPoint, BaseGeometry]] = []

    if n_dedup == 1:
        pt_meta, x0, y0 = dedup_points[0]
        hull_type = "point"
        buffered = Point(x0, y0).buffer(buffer_m, quad_segs=16, cap_style="round", join_style="round")
        voronoi_entries = [(pt_meta, buffered)]
    else:
        coords_xy = [(x, y) for _, x, y in dedup_points]
        mp = MultiPoint(coords_xy)
        ch = mp.convex_hull

        idx_a, idx_b, max_dist = _find_farthest_pair(coords_xy)
        xa, ya = coords_xy[idx_a]
        xb, yb = coords_xy[idx_b]
        ux = (xb - xa) / max_dist
        uy = (yb - ya) / max_dist
        nx, ny = -uy, ux
        perp_vals = [(x - xa) * nx + (y - ya) * ny for x, y in coords_xy]
        perp_span = max(perp_vals) - min(perp_vals)

        is_collinear = (
            n_dedup == 2
            or ch.geom_type != "Polygon"
            or ch.area < COLLINEAR_EPS
            or perp_span < COLLINEAR_EPS
        )

        if is_collinear:
            hull_type = "line"
            raw_hull_geom = None
            ordered = sorted(
                [
                    (pt, x, y, (x - xa) * ux + (y - ya) * uy)
                    for pt, x, y in dedup_points
                ],
                key=lambda item: item[3],
            )
            line = LineString([(x, y) for _, x, y, _ in ordered])
            buffered = line.buffer(buffer_m, quad_segs=16, cap_style="round", join_style="round")
            voronoi_entries = _build_collinear_voronoi(
                ordered=ordered,
                origin=(xa, ya),
                axis=(ux, uy),
                buffered=buffered,
                buffer_m=buffer_m,
            )
        else:
            if n_dedup >= 8 and use_concave:
                candidate = shapely.concave_hull(mp, ratio=concave_ratio)
                if candidate.geom_type == "Polygon" and not candidate.is_empty and candidate.area > 0:
                    raw_hull_geom = candidate
                    hull_type = "concave"
                else:
                    raw_hull_geom = ch
                    hull_type = "convex"
            else:
                raw_hull_geom = ch
                hull_type = "convex"

            buffered = raw_hull_geom.buffer(buffer_m, quad_segs=16, cap_style="round", join_style="round")
            voronoi_entries = _build_polygon_voronoi(
                dedup_points=dedup_points,
                mp=mp,
                buffered=buffered,
                buffer_m=buffer_m,
            )

    area_m2 = round(float(buffered.area), 1)

    def _to_wgs84_geojson(geom: Optional[BaseGeometry]) -> Optional[Dict[str, Any]]:
        if geom is None or geom.is_empty:
            return None
        wgs_geom = shapely.transform(
            geom,
            lambda coords: np.column_stack(to_wgs84.transform(coords[:, 0], coords[:, 1])),
        )
        return mapping(wgs_geom)

    voronoi_cells_out: List[Dict[str, Any]] = []
    for pt_meta, cell_geom in voronoi_entries:
        cell_geojson = _to_wgs84_geojson(cell_geom)
        if cell_geojson is not None:
            if metric == "health_score":
                cell_val = (
                    pt_meta.ai_summary.get("health_score")
                    if isinstance(pt_meta.ai_summary, dict)
                    else None
                )
            else:
                cell_val = pt_meta.metrics.get(metric) if pt_meta.metrics else None
            voronoi_cells_out.append({
                "batch_id": pt_meta.batch_id,
                "value": cell_val,
                "geometry": cell_geojson,
            })

    return {
        "area_m2": area_m2,
        "sample_count": len(active_points),
        "buffer_m": round(float(buffer_m), 2),
        "hull_type": hull_type,
        "raw_hull": _to_wgs84_geojson(raw_hull_geom),
        "boundary": _to_wgs84_geojson(buffered),
        "voronoi_cells": voronoi_cells_out,
        "points": serialized_points,
        "outlier_batch_ids": outlier_batch_ids,
    }
