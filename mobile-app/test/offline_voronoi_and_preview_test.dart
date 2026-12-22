import 'package:flutter_test/flutter_test.dart';
import 'package:latlong2/latlong.dart';
import 'package:smart_soil_app/models/survey_map.dart';
import 'package:smart_soil_app/utils/offline_geo_utils.dart';
import 'package:smart_soil_app/utils/offline_soil_preview.dart';

void main() {
  group('computeOfflineVoronoiCells', () {
    test('returns empty result for 0 points', () {
      final res = computeOfflineVoronoiCells(const []);
      expect(res.cells, isEmpty);
      expect(res.boundaryRing, isEmpty);
      expect(res.areaM2, 0.0);
      expect(res.pointCount, 0);
    });

    test('builds circular buffered cell for 1 point', () {
      const p1 = LatLng(10.8230, 106.6290);
      final res = computeOfflineVoronoiCells(
        [
          OfflineVoronoiInputPoint(id: 'b1', point: p1, value: 82.0),
        ],
        bufferM: 2.0,
      );

      expect(res.pointCount, 1);
      expect(res.cells.length, 1);
      expect(res.cells.first.id, 'b1');
      expect(res.cells.first.value, 82.0);
      expect(isPointInPolygon(p1, res.cells.first.polygonRing), isTrue);
      // π * 2² ≈ 12.56 m²
      expect(res.areaM2, inInclusiveRange(11.0, 13.5));
    });

    test('splits 2 points capsule into 2 cells each containing its own seed', () {
      const p1 = LatLng(10.82300, 106.62900);
      const p2 = LatLng(10.82300, 106.62910); // ~10.9m east
      final res = computeOfflineVoronoiCells(
        [
          OfflineVoronoiInputPoint(id: 'good', point: p1, value: 85.0),
          OfflineVoronoiInputPoint(id: 'poor', point: p2, value: 30.0),
        ],
        bufferM: 1.5,
      );

      expect(res.pointCount, 2);
      expect(res.cells.length, 2);
      final goodCell = res.cells.firstWhere((c) => c.id == 'good');
      final poorCell = res.cells.firstWhere((c) => c.id == 'poor');

      expect(isPointInPolygon(p1, goodCell.polygonRing), isTrue);
      expect(isPointInPolygon(p2, goodCell.polygonRing), isFalse);
      expect(isPointInPolygon(p2, poorCell.polygonRing), isTrue);
      expect(isPointInPolygon(p1, poorCell.polygonRing), isFalse);
      expect(res.areaM2, greaterThan(25.0));
    });

    test('partitions 3+ non-collinear points into disjoint Voronoi cells inside buffered hull', () {
      const p1 = LatLng(10.82300, 106.62900);
      const p2 = LatLng(10.82300, 106.62915);
      const p3 = LatLng(10.82312, 106.62908);
      const p4 = LatLng(10.82304, 106.62907); // interior point

      final res = computeOfflineVoronoiCells(
        [
          OfflineVoronoiInputPoint(id: 'p1', point: p1, value: 85.0),
          OfflineVoronoiInputPoint(id: 'p2', point: p2, value: 55.0),
          OfflineVoronoiInputPoint(id: 'p3', point: p3, value: 32.0),
          OfflineVoronoiInputPoint(id: 'p4', point: p4, value: 78.0),
        ],
        bufferM: 1.5,
      );

      expect(res.pointCount, 4);
      expect(res.cells.length, 4);
      expect(res.boundaryRing.length, greaterThanOrEqualTo(6));
      expect(res.areaM2, greaterThan(100.0));

      final map = {'p1': p1, 'p2': p2, 'p3': p3, 'p4': p4};
      for (final entry in map.entries) {
        final own = res.cells.firstWhere((c) => c.id == entry.key);
        expect(isPointInPolygon(entry.value, own.polygonRing), isTrue);
        for (final other in res.cells.where((c) => c.id != entry.key)) {
          expect(isPointInPolygon(entry.value, other.polygonRing), isFalse);
        }
      }
    });

    test('handles 3 collinear points and deduplicates close points (< 0.2m) keeping newest', () {
      const p1 = LatLng(10.82300, 106.62900);
      const p1Dup = LatLng(10.8230005, 106.6290005); // ~0.08m away
      const p2 = LatLng(10.82300, 106.62908);
      const p3 = LatLng(10.82300, 106.62916);

      final tOld = DateTime.utc(2026, 12, 22, 1, 0);
      final tNew = DateTime.utc(2026, 12, 22, 2, 0);

      final res = computeOfflineVoronoiCells(
        [
          OfflineVoronoiInputPoint(id: 'old_p1', point: p1, value: 20.0, measuredAt: tOld),
          OfflineVoronoiInputPoint(id: 'new_p1', point: p1Dup, value: 88.0, measuredAt: tNew),
          OfflineVoronoiInputPoint(id: 'p2', point: p2, value: 60.0, measuredAt: tNew),
          OfflineVoronoiInputPoint(id: 'p3', point: p3, value: 40.0, measuredAt: tNew),
        ],
        bufferM: 1.5,
      );

      expect(res.pointCount, 3);
      expect(res.cells.length, 3);
      expect(res.cells.any((c) => c.id == 'new_p1' && c.value == 88.0), isTrue);
      expect(res.cells.any((c) => c.id == 'old_p1'), isFalse);
      for (final c in res.cells) {
        expect(c.polygonRing.length, greaterThanOrEqualTo(3));
        for (final pt in c.polygonRing) {
          expect(pt.latitude.isFinite && pt.longitude.isFinite, isTrue);
        }
      }
    });
  });

  group('estimateOfflineHealthScore', () {
    test('returns optimal score >= 75 for healthy balanced soil', () {
      final score = estimateOfflineHealthScore(const {
        'moisture': 58.0,
        'ph': 6.5,
        'ec': 780.0,
        'nitrogen': 75.0,
        'phosphorus': 38.0,
        'potassium': 125.0,
      });
      expect(score, isNotNull);
      expect(score!, greaterThanOrEqualTo(75.0));

      final preview = evaluateBasicAgronomicPreview(const {
        'moisture': 58.0,
        'ph': 6.5,
        'ec': 780.0,
        'nitrogen': 75.0,
        'phosphorus': 38.0,
        'potassium': 125.0,
      });
      expect(preview.estimatedHealthScore, score);
    });

    test('returns danger score < 45 for severely acidic saline dry soil', () {
      final score = estimateOfflineHealthScore(const {
        'moisture': 22.0,
        'ph': 4.6,
        'ec': 2400.0,
        'nitrogen': 18.0,
        'phosphorus': 8.0,
        'potassium': 25.0,
      });
      expect(score, isNotNull);
      expect(score!, lessThan(45.0));
    });

    test('returns null for dry/air-idle sample with moisture < 5%', () {
      final score = estimateOfflineHealthScore(const {
        'moisture': 3.2,
        'ph': 6.8,
        'ec': 0.0,
        'nitrogen': 0.0,
        'phosphorus': 0.0,
        'potassium': 0.0,
      });
      expect(score, isNull);
    });
  });
}
