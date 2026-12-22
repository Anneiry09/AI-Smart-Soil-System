import 'dart:math' as math;

import 'package:latlong2/latlong.dart';

/// Kết quả dựng hình học ngoại tuyến (bao lồi hoặc đoạn nối) & diện tích ước lượng (m²).
class OfflineSurveyHull {
  final List<LatLng> polygonRing;
  final List<LatLng> polyline;
  final double areaM2;
  final double distanceM;
  final int pointCount;

  const OfflineSurveyHull({
    this.polygonRing = const [],
    this.polyline = const [],
    this.areaM2 = 0.0,
    this.distanceM = 0.0,
    this.pointCount = 0,
  });

  bool get hasPolygon => polygonRing.length >= 3;
  bool get hasPolyline => polyline.length >= 2;
}

class _ProjectedPoint {
  final double x;
  final double y;
  final LatLng original;

  const _ProjectedPoint(this.x, this.y, this.original);
}

double _cross(_ProjectedPoint o, _ProjectedPoint a, _ProjectedPoint b) {
  return (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);
}

/// Dựng bao lồi (Convex Hull) và tính diện tích m² thuần Dart trên hệ phẳng cục bộ
/// (điều chỉnh kinh độ theo `cos(lat)` tương đương phép chiếu AEQD trên Backend).
OfflineSurveyHull computeOfflineSurveyHull(List<LatLng> rawPoints) {
  if (rawPoints.isEmpty) {
    return const OfflineSurveyHull();
  }

  // Khử điểm trùng tọa độ trong bán kính ~0.1 m
  final unique = <LatLng>[];
  for (final pt in rawPoints) {
    if (!pt.latitude.isFinite || !pt.longitude.isFinite) continue;
    final duplicate = unique.any(
      (u) =>
          (u.latitude - pt.latitude).abs() < 1e-6 &&
          (u.longitude - pt.longitude).abs() < 1e-6,
    );
    if (!duplicate) {
      unique.add(pt);
    }
  }

  if (unique.length < 2) {
    return OfflineSurveyHull(pointCount: unique.length);
  }

  double sumLat = 0;
  double sumLon = 0;
  for (final p in unique) {
    sumLat += p.latitude;
    sumLon += p.longitude;
  }
  final lat0 = sumLat / unique.length;
  final lon0 = sumLon / unique.length;
  const earthRadiusM = 6378137.0;
  const degToRad = math.pi / 180.0;
  final cosLat = math.cos(lat0 * degToRad).clamp(1e-6, 1.0);

  final projected = unique
      .map(
        (p) => _ProjectedPoint(
          (p.longitude - lon0) * degToRad * earthRadiusM * cosLat,
          (p.latitude - lat0) * degToRad * earthRadiusM,
          p,
        ),
      )
      .toList();

  if (projected.length == 2) {
    final dx = projected[1].x - projected[0].x;
    final dy = projected[1].y - projected[0].y;
    final dist = math.sqrt(dx * dx + dy * dy);
    return OfflineSurveyHull(
      polyline: [projected[0].original, projected[1].original],
      distanceM: double.parse(dist.toStringAsFixed(2)),
      pointCount: 2,
    );
  }

  // Andrew's Monotone Chain
  projected.sort((a, b) {
    final cmpX = a.x.compareTo(b.x);
    return cmpX != 0 ? cmpX : a.y.compareTo(b.y);
  });

  final lower = <_ProjectedPoint>[];
  for (final p in projected) {
    while (lower.length >= 2 &&
        _cross(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) {
      lower.removeLast();
    }
    lower.add(p);
  }

  final upper = <_ProjectedPoint>[];
  for (int i = projected.length - 1; i >= 0; i--) {
    final p = projected[i];
    while (upper.length >= 2 &&
        _cross(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) {
      upper.removeLast();
    }
    upper.add(p);
  }

  lower.removeLast();
  upper.removeLast();
  final hull = [...lower, ...upper];

  if (hull.length >= 3) {
    double twiceArea = 0.0;
    for (int i = 0; i < hull.length; i++) {
      final a = hull[i];
      final b = hull[(i + 1) % hull.length];
      twiceArea += a.x * b.y - b.x * a.y;
    }
    final areaM2 = (twiceArea.abs()) * 0.5;
    if (areaM2 > 0.05) {
      return OfflineSurveyHull(
        polygonRing: hull.map((p) => p.original).toList(growable: false),
        areaM2: double.parse(areaM2.toStringAsFixed(2)),
        pointCount: unique.length,
      );
    }
  }

  // Các điểm thẳng hàng: nối 2 đầu mút xa nhất
  final first = projected.first;
  final last = projected.last;
  final dx = last.x - first.x;
  final dy = last.y - first.y;
  final dist = math.sqrt(dx * dx + dy * dy);
  return OfflineSurveyHull(
    polyline: [first.original, last.original],
    distanceM: double.parse(dist.toStringAsFixed(2)),
    pointCount: unique.length,
  );
}

/// Đầu vào một điểm đo cho engine Voronoi ngoại tuyến thuần Dart.
class OfflineVoronoiInputPoint {
  final String id;
  final LatLng point;
  final double? value;
  final DateTime? measuredAt;

  const OfflineVoronoiInputPoint({
    required this.id,
    required this.point,
    this.value,
    this.measuredAt,
  });
}

/// Một ô Voronoi cục bộ cắt khít biên vùng khảo sát.
class OfflineVoronoiCell {
  final String id;
  final double? value;
  final List<LatLng> polygonRing;

  const OfflineVoronoiCell({
    required this.id,
    required this.value,
    required this.polygonRing,
  });
}

/// Kết quả phân vùng Voronoi ngoại tuyến (danh sách ô màu, đường viền ngoài và diện tích m²).
class OfflineVoronoiResult {
  final List<OfflineVoronoiCell> cells;
  final List<LatLng> boundaryRing;
  final double areaM2;
  final int pointCount;

  const OfflineVoronoiResult({
    this.cells = const [],
    this.boundaryRing = const [],
    this.areaM2 = 0.0,
    this.pointCount = 0,
  });

  bool get hasCells => cells.isNotEmpty;
}

class _Xy {
  final double x;
  final double y;

  const _Xy(this.x, this.y);
}

class _SeedXy {
  final OfflineVoronoiInputPoint input;
  final double x;
  final double y;
  final int origIndex;

  const _SeedXy(this.input, this.x, this.y, this.origIndex);
}

double _crossXy(_Xy o, _Xy a, _Xy b) =>
    (a.x - o.x) * (b.y - o.y) - (a.y - o.y) * (b.x - o.x);

double _polygonAreaXy(List<_Xy> ring) {
  if (ring.length < 3) return 0.0;
  double twiceArea = 0.0;
  for (int i = 0; i < ring.length; i++) {
    final a = ring[i];
    final b = ring[(i + 1) % ring.length];
    twiceArea += a.x * b.y - b.x * a.y;
  }
  return twiceArea.abs() * 0.5;
}

List<_Xy> _convexHullXy(List<_Xy> pts) {
  if (pts.length <= 2) return List<_Xy>.from(pts);
  final sorted = List<_Xy>.from(pts)
    ..sort((a, b) {
      final c = a.x.compareTo(b.x);
      return c != 0 ? c : a.y.compareTo(b.y);
    });
  final lower = <_Xy>[];
  for (final p in sorted) {
    while (lower.length >= 2 &&
        _crossXy(lower[lower.length - 2], lower[lower.length - 1], p) <= 0) {
      lower.removeLast();
    }
    lower.add(p);
  }
  final upper = <_Xy>[];
  for (int i = sorted.length - 1; i >= 0; i--) {
    final p = sorted[i];
    while (upper.length >= 2 &&
        _crossXy(upper[upper.length - 2], upper[upper.length - 1], p) <= 0) {
      upper.removeLast();
    }
    upper.add(p);
  }
  lower.removeLast();
  upper.removeLast();
  return [...lower, ...upper];
}

List<_Xy> _buildCircleXy(double cx, double cy, double r, {int segments = 24}) {
  return List<_Xy>.generate(segments, (i) {
    final theta = (2 * math.pi * i) / segments;
    return _Xy(cx + r * math.cos(theta), cy + r * math.sin(theta));
  }, growable: false);
}

List<_Xy> _buildCapsuleXy(_Xy a, _Xy b, double r, {int arcSteps = 10}) {
  final dx = b.x - a.x;
  final dy = b.y - a.y;
  final dist = math.sqrt(dx * dx + dy * dy);
  if (dist < 1e-6) {
    return _buildCircleXy(a.x, a.y, r);
  }
  final baseAngle = math.atan2(dy, dx);
  final ring = <_Xy>[];
  // Bán nguyệt quanh B từ (baseAngle - pi/2) đến (baseAngle + pi/2)
  for (int i = 0; i <= arcSteps; i++) {
    final theta = baseAngle - math.pi / 2 + (math.pi * i) / arcSteps;
    ring.add(_Xy(b.x + r * math.cos(theta), b.y + r * math.sin(theta)));
  }
  // Bán nguyệt quanh A từ (baseAngle + pi/2) đến (baseAngle + 3*pi/2)
  for (int i = 0; i <= arcSteps; i++) {
    final theta = baseAngle + math.pi / 2 + (math.pi * i) / arcSteps;
    ring.add(_Xy(a.x + r * math.cos(theta), a.y + r * math.sin(theta)));
  }
  return ring;
}

/// Mở rộng đa giác lồi CCW ra ngoài bán kính `r` với bo góc tròn (tổng Minkowski với hình tròn).
List<_Xy> _buildBufferedConvexHullXy(List<_Xy> hull, double r, {int cornerSteps = 5}) {
  final n = hull.length;
  final ring = <_Xy>[];
  for (int i = 0; i < n; i++) {
    final prev = hull[(i - 1 + n) % n];
    final curr = hull[i];
    final next = hull[(i + 1) % n];

    // Pháp tuyến hướng ra ngoài của 2 cạnh kề đỉnh `curr` (với đa giác CCW: (dy, -dx))
    final e1x = curr.x - prev.x;
    final e1y = curr.y - prev.y;
    final e2x = next.x - curr.x;
    final e2y = next.y - curr.y;

    final startAngle = math.atan2(-e1x, e1y);
    var endAngle = math.atan2(-e2x, e2y);
    while (endAngle <= startAngle) {
      endAngle += 2 * math.pi;
    }
    final sweep = endAngle - startAngle;
    final steps = math.max(1, (cornerSteps * sweep / (math.pi / 2)).ceil());
    for (int s = 0; s <= steps; s++) {
      final theta = startAngle + (sweep * s) / steps;
      ring.add(_Xy(curr.x + r * math.cos(theta), curr.y + r * math.sin(theta)));
    }
  }
  return ring;
}

/// Cắt đa giác lồi theo nửa mặt phẳng `(p - mid) · dir <= 0` (thuật toán Sutherland-Hodgman).
List<_Xy> _clipConvexPolygonHalfPlane(
  List<_Xy> poly,
  double midX,
  double midY,
  double dirX,
  double dirY,
) {
  if (poly.length < 3) return const [];
  final out = <_Xy>[];
  final n = poly.length;

  double eval(_Xy p) => (p.x - midX) * dirX + (p.y - midY) * dirY;

  for (int i = 0; i < n; i++) {
    final curr = poly[i];
    final next = poly[(i + 1) % n];
    final dc = eval(curr);
    final dn = eval(next);
    final currIn = dc <= 1e-9;
    final nextIn = dn <= 1e-9;

    if (currIn && nextIn) {
      out.add(next);
    } else if (currIn && !nextIn) {
      final denom = dc - dn;
      if (denom.abs() > 1e-12) {
        final t = (dc / denom).clamp(0.0, 1.0);
        out.add(_Xy(curr.x + t * (next.x - curr.x), curr.y + t * (next.y - curr.y)));
      }
    } else if (!currIn && nextIn) {
      final denom = dc - dn;
      if (denom.abs() > 1e-12) {
        final t = (dc / denom).clamp(0.0, 1.0);
        out.add(_Xy(curr.x + t * (next.x - curr.x), curr.y + t * (next.y - curr.y)));
      }
      out.add(next);
    }
  }
  return out;
}

/// Dựng phân vùng Voronoi cục bộ cắt khít biên đệm bo tròn (thuần Dart, 0 thư viện native),
/// hỗ trợ 1 điểm (hình tròn), 2 điểm/thẳng hàng (capsule) và >= 3 điểm (bao lồi đệm tròn).
OfflineVoronoiResult computeOfflineVoronoiCells(
  List<OfflineVoronoiInputPoint> inputs, {
  double bufferM = 1.5,
}) {
  final valid = inputs
      .where((e) => e.point.latitude.isFinite && e.point.longitude.isFinite)
      .toList();
  if (valid.isEmpty) {
    return const OfflineVoronoiResult();
  }

  final safeBuffer = bufferM.isFinite && bufferM > 0.2 ? bufferM : 1.5;

  double sumLat = 0;
  double sumLon = 0;
  for (final item in valid) {
    sumLat += item.point.latitude;
    sumLon += item.point.longitude;
  }
  final lat0 = sumLat / valid.length;
  final lon0 = sumLon / valid.length;
  const earthRadiusM = 6378137.0;
  const degToRad = math.pi / 180.0;
  final cosLat = math.cos(lat0 * degToRad).clamp(1e-6, 1.0);

  LatLng toLatLng(_Xy xy) {
    final lat = lat0 + (xy.y / earthRadiusM) / degToRad;
    final lon = lon0 + (xy.x / (earthRadiusM * cosLat)) / degToRad;
    return LatLng(lat, lon);
  }

  final projected = <_SeedXy>[];
  for (int i = 0; i < valid.length; i++) {
    final item = valid[i];
    final x = (item.point.longitude - lon0) * degToRad * earthRadiusM * cosLat;
    final y = (item.point.latitude - lat0) * degToRad * earthRadiusM;
    projected.add(_SeedXy(item, x, y, i));
  }

  // Khử trùng điểm gần nhau < 0.2 m, ưu tiên mẫu mới nhất theo measuredAt (tie-break: sau cùng)
  projected.sort((a, b) {
    final ta = a.input.measuredAt?.millisecondsSinceEpoch ?? -1;
    final tb = b.input.measuredAt?.millisecondsSinceEpoch ?? -1;
    final cmp = tb.compareTo(ta);
    return cmp != 0 ? cmp : b.origIndex.compareTo(a.origIndex);
  });

  final seeds = <_SeedXy>[];
  for (final s in projected) {
    final tooClose = seeds.any((kept) {
      final dx = s.x - kept.x;
      final dy = s.y - kept.y;
      return math.sqrt(dx * dx + dy * dy) < 0.2;
    });
    if (!tooClose) {
      seeds.add(s);
    }
  }

  if (seeds.isEmpty) {
    return const OfflineVoronoiResult();
  }

  final List<_Xy> boundaryXy;
  if (seeds.length == 1) {
    boundaryXy = _buildCircleXy(seeds.first.x, seeds.first.y, safeBuffer);
  } else {
    final hull = _convexHullXy(seeds.map((s) => _Xy(s.x, s.y)).toList());
    if (hull.length >= 3 && _polygonAreaXy(hull) > 1e-3) {
      boundaryXy = _buildBufferedConvexHullXy(hull, safeBuffer);
    } else {
      // 2 điểm hoặc các điểm thẳng hàng: tìm cặp xa nhất và dựng capsule bo tròn
      _Xy bestA = _Xy(seeds.first.x, seeds.first.y);
      _Xy bestB = _Xy(seeds.last.x, seeds.last.y);
      double maxDist = -1.0;
      for (int i = 0; i < seeds.length; i++) {
        for (int j = i + 1; j < seeds.length; j++) {
          final dx = seeds[j].x - seeds[i].x;
          final dy = seeds[j].y - seeds[i].y;
          final d = math.sqrt(dx * dx + dy * dy);
          if (d > maxDist) {
            maxDist = d;
            bestA = _Xy(seeds[i].x, seeds[i].y);
            bestB = _Xy(seeds[j].x, seeds[j].y);
          }
        }
      }
      boundaryXy = _buildCapsuleXy(bestA, bestB, safeBuffer);
    }
  }

  final cells = <OfflineVoronoiCell>[];
  for (int i = 0; i < seeds.length; i++) {
    final si = seeds[i];
    List<_Xy> poly = List<_Xy>.from(boundaryXy);
    for (int j = 0; j < seeds.length; j++) {
      if (i == j) continue;
      final sj = seeds[j];
      final midX = (si.x + sj.x) * 0.5;
      final midY = (si.y + sj.y) * 0.5;
      final dirX = sj.x - si.x;
      final dirY = sj.y - si.y;
      if (dirX * dirX + dirY * dirY < 1e-12) continue;
      poly = _clipConvexPolygonHalfPlane(poly, midX, midY, dirX, dirY);
      if (poly.length < 3) break;
    }
    if (poly.length >= 3 && _polygonAreaXy(poly) > 1e-4) {
      cells.add(
        OfflineVoronoiCell(
          id: si.input.id,
          value: si.input.value,
          polygonRing: poly.map(toLatLng).toList(growable: false),
        ),
      );
    }
  }

  final areaM2 = double.parse(_polygonAreaXy(boundaryXy).toStringAsFixed(1));
  return OfflineVoronoiResult(
    cells: cells,
    boundaryRing: boundaryXy.map(toLatLng).toList(growable: false),
    areaM2: areaM2,
    pointCount: seeds.length,
  );
}

/// Thông số thước tỉ lệ mét cho khung bản đồ ở một vĩ độ và mức zoom xác định.
class MapScaleBarSpec {
  final double barWidthPx;
  final double meters;
  final String label;

  const MapScaleBarSpec({
    required this.barWidthPx,
    required this.meters,
    required this.label,
  });
}

MapScaleBarSpec computeMapScaleBar({
  required double latitude,
  required double zoom,
  double maxWidthPx = 96.0,
}) {
  const steps = <double>[
    1,
    2,
    5,
    10,
    20,
    50,
    100,
    200,
    500,
    1000,
    2000,
    5000,
    10000,
  ];
  final clampedLat = latitude.clamp(-85.0, 85.0);
  final metersPerPixel =
      156543.03392 * math.cos(clampedLat * math.pi / 180.0) / math.pow(2.0, zoom);
  if (!metersPerPixel.isFinite || metersPerPixel <= 0) {
    return const MapScaleBarSpec(barWidthPx: 60.0, meters: 10.0, label: '10 m');
  }

  double chosenMeters = steps.first;
  for (final step in steps) {
    final px = step / metersPerPixel;
    if (px <= maxWidthPx) {
      chosenMeters = step;
    } else {
      break;
    }
  }

  final widthPx = (chosenMeters / metersPerPixel).clamp(28.0, maxWidthPx);
  final String label;
  if (chosenMeters >= 1000) {
    final km = chosenMeters / 1000.0;
    label = km == km.roundToDouble() ? '${km.round()} km' : '${km.toStringAsFixed(1)} km';
  } else {
    label = '${chosenMeters.round()} m';
  }
  return MapScaleBarSpec(
    barWidthPx: widthPx,
    meters: chosenMeters,
    label: label,
  );
}
