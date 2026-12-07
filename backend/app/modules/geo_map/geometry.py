"""
Thuật toán hình học không gian cho bản đồ đất nông nghiệp:
- Andrew's Monotone Chain Convex Hull (dựng đa giác ranh giới từ tập điểm đo bất kỳ thứ tự)
- Haversine distance (đo khoảng cách mét giữa 2 điểm)
- Equirectangular + Shoelace (tính diện tích m² khu đất)
- IDW (Inverse Distance Weighting) nội suy phân bố chỉ số đất bên trong đa giác
"""

import math
from typing import Any, Dict, List, Tuple

EARTH_RADIUS_M = 6371008.8
METERS_PER_DEG_LAT = 111320.0


def haversine_distance_m(p1: Tuple[float, float], p2: Tuple[float, float]) -> float:
    """Khoảng cách (mét) giữa 2 điểm (lon, lat)."""
    lon1, lat1 = math.radians(p1[0]), math.radians(p1[1])
    lon2, lat2 = math.radians(p2[0]), math.radians(p2[1])
    dlat = lat2 - lat1
    dlon = lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return 2 * EARTH_RADIUS_M * math.asin(min(1.0, math.sqrt(a)))


def compute_convex_hull(points: List[Tuple[float, float]]) -> List[Tuple[float, float]]:
    """
    Andrew's Monotone Chain Convex Hull trên danh sách tọa độ (lon, lat).
    Trả về danh sách các đỉnh bao ngoài theo thứ tự ngược chiều kim đồng hồ (không lặp đỉnh cuối).
    """
    unique = sorted(set((float(x), float(y)) for x, y in points))
    if len(unique) <= 2:
        return unique

    def cross(o: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: List[Tuple[float, float]] = []
    for p in unique:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)

    upper: List[Tuple[float, float]] = []
    for p in reversed(unique):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)

    return lower[:-1] + upper[:-1]


def compute_spherical_area_m2(ring: List[Tuple[float, float]]) -> float:
    """
    Tính diện tích bề mặt cầu trắc địa (m²) cho đa giác (lon, lat) bằng công thức Chamberlain–Duquette
    trên bán kính trung bình Trái Đất WGS84 (R = 6,371,008.8 m), không cần PostGIS.
    """
    if len(ring) < 3:
        return 0.0

    n = len(ring)
    total = 0.0
    for i in range(n):
        lon1 = math.radians(ring[i][0])
        lat1 = math.radians(ring[i][1])
        lon2 = math.radians(ring[(i + 1) % n][0])
        lat2 = math.radians(ring[(i + 1) % n][1])
        total += (lon2 - lon1) * (2.0 + math.sin(lat1) + math.sin(lat2))

    area = abs(total) * (EARTH_RADIUS_M ** 2) / 2.0
    return round(area, 2)


def compute_polygon_area_m2(ring: List[Tuple[float, float]]) -> float:
    """Tính diện tích đa giác (m²) bằng công thức diện tích cầu trắc địa."""
    return compute_spherical_area_m2(ring)


def point_in_polygon(lon: float, lat: float, polygon: List[Tuple[float, float]]) -> bool:
    """Kiểm tra điểm (lon, lat) có nằm trong hoặc trên biên đa giác không (ray casting)."""
    n = len(polygon)
    if n < 3:
        return False

    inside = False
    j = n - 1
    for i in range(n):
        xi, yi = polygon[i]
        xj, yj = polygon[j]
        if ((yi > lat) != (yj > lat)) and (lon <= (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def build_idw_grid(
    points: List[Dict[str, Any]],
    hull: List[Tuple[float, float]],
    metric: str = "moisture",
    resolution: int = 10,
) -> List[Dict[str, Any]]:
    """
    Nội suy phân bố chỉ số đất (IDW - Inverse Distance Weighting, p=2) trên lưới bên trong đa giác.
    Trả về danh sách các ô {lat, lon, value}.
    """
    if len(hull) < 3 or len(points) < 3:
        return []

    lons = [p[0] for p in hull]
    lats = [p[1] for p in hull]
    min_lon, max_lon = min(lons), max(lons)
    min_lat, max_lat = min(lats), max(lats)

    if abs(max_lon - min_lon) < 1e-9 or abs(max_lat - min_lat) < 1e-9:
        return []

    valid_pts = [
        (float(pt["longitude"]), float(pt["latitude"]), float(pt[metric]))
        for pt in points
        if pt.get(metric) is not None
    ]
    if not valid_pts:
        return []

    grid: List[Dict[str, Any]] = []
    step_lon = (max_lon - min_lon) / resolution
    step_lat = (max_lat - min_lat) / resolution

    for r in range(resolution):
        cy = min_lat + (r + 0.5) * step_lat
        for c in range(resolution):
            cx = min_lon + (c + 0.5) * step_lon
            if not point_in_polygon(cx, cy, hull):
                continue

            num = 0.0
            den = 0.0
            exact_val = None
            for px, py, val in valid_pts:
                d2 = (cx - px) ** 2 + (cy - py) ** 2
                if d2 < 1e-14:
                    exact_val = val
                    break
                w = 1.0 / d2
                num += w * val
                den += w

            interp = exact_val if exact_val is not None else (num / den if den > 0 else 0.0)
            grid.append({
                "lat": round(cy, 7),
                "lon": round(cx, 7),
                "value": round(interp, 2),
            })

    return grid
