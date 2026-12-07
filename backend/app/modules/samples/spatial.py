import math
from typing import Dict, List, Optional, Tuple


def compute_convex_hull(points: List[Tuple[float, float]]) -> List[List[float]]:
    """
    Tính đa giác bao lồi (Convex Hull - thuật toán Andrew's Monotone Chain)
    cho tập hợp các tọa độ (lat, lng) trong cùng 1 khu vực đo.
    Trả về danh sách đỉnh theo thứ tự vòng khép kín [[lat, lng], ...].
    """
    unique = sorted({(round(p[0], 7), round(p[1], 7)) for p in points})
    if len(unique) <= 2:
        return [[p[0], p[1]] for p in unique]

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

    hull = lower[:-1] + upper[:-1]
    return [[p[0], p[1]] for p in hull]


def compute_centroid(points: List[Tuple[float, float]]) -> List[float]:
    if not points:
        return [0.0, 0.0]
    avg_lat = sum(p[0] for p in points) / len(points)
    avg_lng = sum(p[1] for p in points) / len(points)
    return [round(avg_lat, 7), round(avg_lng, 7)]


def compute_polygon_area_m2(polygon: List[List[float]]) -> float:
    """
    Tính diện tích xấp xỉ (m²) của đa giác GPS bằng phép chiếu phẳng cục bộ
    quanh tâm khu vực + công thức Shoelace (độ chính xác cao cho quy mô lô vườn).
    """
    if len(polygon) < 3:
        return 0.0

    ref_lat = sum(p[0] for p in polygon) / len(polygon)
    ref_lng = sum(p[1] for p in polygon) / len(polygon)
    lat_scale = 111320.0
    lng_scale = 111320.0 * math.cos(math.radians(ref_lat))

    xy = [((p[1] - ref_lng) * lng_scale, (p[0] - ref_lat) * lat_scale) for p in polygon]
    area = 0.0
    n = len(xy)
    for i in range(n):
        x1, y1 = xy[i]
        x2, y2 = xy[(i + 1) % n]
        area += x1 * y2 - x2 * y1
    return round(abs(area) / 2.0, 1)


def compute_point_severity(
    ph: float,
    ec: float,
    moisture: float,
    sample_type: str = "field_soil",
) -> Tuple[int, str]:
    """
    Chấm mức độ bất ổn của 1 điểm cắm cảm biến (0 = tốt, càng cao càng cần xử lý ưu tiên).
    """
    if sample_type == "test_solution":
        if ph < 5.0 or ph > 8.5 or ec >= 1500:
            return 2, "critical"
        if ph < 5.8 or ph > 7.8:
            return 1, "warning"
        return 0, "optimal"

    score = 0
    if ph < 4.5 or ph > 8.0:
        score += 3
    elif ph < 5.5 or ph > 7.5:
        score += 2
    elif ph < 5.8 or ph > 7.0:
        score += 1

    if ec >= 1500:
        score += 3
    elif ec >= 1000:
        score += 2

    if moisture < 25 or moisture > 80:
        score += 2
    elif moisture < 35 or moisture > 70:
        score += 1

    if score >= 3:
        return score, "critical"
    if score >= 1:
        return score, "warning"
    return 0, "optimal"


def build_zone_health_summary(points_data: List[Dict]) -> Tuple[str, Optional[Dict]]:
    """Tổng hợp trạng thái chung của khu vực và chỉ ra điểm bất ổn nhất cần xử lý cục bộ."""
    if not points_data:
        return "Chưa có dữ liệu", None

    worst = max(points_data, key=lambda p: p.get("severity_score", 0))
    worst_score = worst.get("severity_score", 0)
    if worst_score >= 3:
        return "Cần xử lý cục bộ", worst
    if worst_score >= 1:
        return "Cần theo dõi", worst
    return "Đất đồng đều & tốt", worst
