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
