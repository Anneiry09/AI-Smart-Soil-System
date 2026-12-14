import 'dart:math' as math;
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/services/gps_session_collector.dart';

void main() {
  group('haversineDistanceM', () {
    test('returns ~0 for identical coordinates and accurate meter distance for ~10m step', () {
      expect(haversineDistanceM(10.8231, 106.6297, 10.8231, 106.6297), closeTo(0.0, 1e-6));

      // ~0.00009 deg latitude is ~10.01 m
      final d = haversineDistanceM(10.8231, 106.6297, 10.82319, 106.6297);
      expect(d, greaterThan(9.5));
      expect(d, lessThan(10.5));
    });
  });

  group('filterGpsCluster 6-step GNSS pipeline', () {
    final baseTime = DateTime.utc(2026, 12, 14, 8, 0, 0);

    test('Step 1: rejects cached samples older than startedAt - 2s', () {
      final onlyStale = [
        GpsFixSample(
          lat: 10.8000,
          lon: 106.6000,
          accuracyM: 3.0,
          timestamp: baseTime.subtract(const Duration(seconds: 3)),
        ),
        GpsFixSample(
          lat: 10.8001,
          lon: 106.6001,
          accuracyM: 3.5,
          timestamp: baseTime.subtract(const Duration(seconds: 10)),
        ),
      ];
      expect(filterGpsCluster(onlyStale, baseTime), isNull);

      // Mix 1 stale cache at wildly wrong location + 5 fresh post-warmup samples
      final mixed = [
        GpsFixSample(
          lat: 21.0000,
          lon: 105.0000,
          accuracyM: 1.5,
          timestamp: baseTime.subtract(const Duration(seconds: 5)),
        ),
        for (int i = 0; i < 5; i++)
          GpsFixSample(
            lat: 10.8231,
            lon: 106.6297,
            accuracyM: 4.0,
            timestamp: baseTime.add(Duration(seconds: 6 + i)),
          ),
      ];
      final est = filterGpsCluster(mixed, baseTime);
      expect(est, isNotNull);
      expect(est!.lat, closeTo(10.8231, 1e-6));
      expect(est.lon, closeTo(106.6297, 1e-6));
    });

    test('Step 2: drops first 5s warm-up when >= 3 post-warmup samples exist, else falls back', () {
      // 3 warm-up samples with drifted coords + 5 post-warmup samples at true location
      final withPostWarmup = [
        for (int i = 0; i < 3; i++)
          GpsFixSample(
            lat: 10.9000,
            lon: 106.9000,
            accuracyM: 3.0,
            timestamp: baseTime.add(Duration(seconds: i)),
          ),
        for (int i = 0; i < 5; i++)
          GpsFixSample(
            lat: 10.8231,
            lon: 106.6297,
            accuracyM: 4.0,
            timestamp: baseTime.add(Duration(seconds: 5 + i)),
          ),
      ];
      final est = filterGpsCluster(withPostWarmup, baseTime);
      expect(est, isNotNull);
      expect(est!.lat, closeTo(10.8231, 1e-6));
      expect(est.lon, closeTo(106.6297, 1e-6));

      // Fallback: only 2 samples after 5s, so keep all fresh samples after Step 1
      final shortSession = [
        GpsFixSample(
          lat: 10.8200,
          lon: 106.6200,
          accuracyM: 4.0,
          timestamp: baseTime.add(const Duration(seconds: 1)),
        ),
        GpsFixSample(
          lat: 10.8200,
          lon: 106.6200,
          accuracyM: 4.0,
          timestamp: baseTime.add(const Duration(seconds: 3)),
        ),
        GpsFixSample(
          lat: 10.8200,
          lon: 106.6200,
          accuracyM: 4.0,
          timestamp: baseTime.add(const Duration(seconds: 6)),
        ),
        GpsFixSample(
          lat: 10.8200,
          lon: 106.6200,
          accuracyM: 4.0,
          timestamp: baseTime.add(const Duration(seconds: 7)),
        ),
        GpsFixSample(
          lat: 10.8200,
          lon: 106.6200,
          accuracyM: 4.0,
          timestamp: baseTime.add(const Duration(seconds: 8)),
        ),
      ];
      // Here 3 samples are >= 5s (6,7,8), so let's make only 2 samples >= 5s
      final fallbackSamples = shortSession.sublist(0, 4); // t=1,3,6,7 -> only 2 post-warmup
      final fallbackEst = filterGpsCluster(fallbackSamples, baseTime);
      expect(fallbackEst, isNotNull);
      // 4 samples all <= 8m (< 5 so lowConfidence = true), top 50% of 4 = 2 samples
      expect(fallbackEst!.lowConfidence, isTrue);
      expect(fallbackEst.sampleCount, 2);
      expect(fallbackEst.lat, closeTo(10.8200, 1e-6));
    });

    test('Step 3: dense canopy (< 5 samples <= 8m) selects best 50% and sets lowConfidence=true', () {
      // 6 post-warmup samples under heavy canopy: accuracies 10, 12, 14, 18, 22, 26
      final canopy = [
        for (int i = 0; i < 6; i++)
          GpsFixSample(
            lat: 10.8230 + i * 0.00001,
            lon: 106.6290 + i * 0.00001,
            accuracyM: [26.0, 12.0, 22.0, 10.0, 18.0, 14.0][i],
            timestamp: baseTime.add(Duration(seconds: 6 + i)),
          ),
      ];
      final est = filterGpsCluster(canopy, baseTime);
      expect(est, isNotNull);
      expect(est!.lowConfidence, isTrue);
      // Top 50% of 6 = 3 samples with accuracies 10, 12, 14 -> median = 12.0
      expect(est.sampleCount, 3);
      expect(est.highPrecisionCount, 0);
      expect(est.accuracyM, closeTo(12.0, 1e-6));
    });

    test('Step 4 & 5: trims 20% farthest outliers using cos(medLat) and computes weighted average', () {
      // At latitude 60 deg, cos(60) = 0.5:
      // A delta of 0.0010 in lon equals 0.0005 in corrected distance,
      // while a delta of 0.0007 in lat is FARTHER (0.0007 > 0.0005)!
      // Without cos(lat), the lon-shifted point would be wrongly trimmed instead of the lat-shifted outlier.
      final highLatSamples = [
        // 3 tight center samples at (60.0, 10.0), acc = 2.0
        for (int i = 0; i < 3; i++)
          GpsFixSample(
            lat: 60.0,
            lon: 10.0,
            accuracyM: 2.0,
            timestamp: baseTime.add(Duration(seconds: 6 + i)),
          ),
        // Point A: shifted in lon by +0.0010 -> cos(60)*0.0010 = 0.0005 (closer!)
        GpsFixSample(
          lat: 60.0,
          lon: 10.0010,
          accuracyM: 2.0,
          timestamp: baseTime.add(const Duration(seconds: 9)),
        ),
        // Point B: shifted in lat by +0.0007 -> dy = 0.0007 (farthest! should be trimmed as top 20% of 5 = 1)
        GpsFixSample(
          lat: 60.0007,
          lon: 10.0,
          accuracyM: 2.0,
          timestamp: baseTime.add(const Duration(seconds: 10)),
        ),
      ];

      final est = filterGpsCluster(highLatSamples, baseTime);
      expect(est, isNotNull);
      expect(est!.lowConfidence, isFalse);
      expect(est.sampleCount, 4); // 5 - floor(5 * 0.2) = 4
      // Point B (lat=60.0007) was trimmed, so final lat must be exactly 60.0!
      expect(est.lat, closeTo(60.0, 1e-9));
      // Point A (lon=10.0010) was kept among 4 equal-weight samples -> lon = 10.00025
      expect(est.lon, closeTo(10.00025, 1e-9));
    });

    test('Step 5 & 6: weights by 1/max(acc,1)^2 and outputs median accuracy (NEVER / sqrt(N))', () {
      // 5 post-warmup samples <= 8.0m (lowConfidence = false, 20% trim drops 1 far outlier):
      // - 2 high-precision samples at Point A (10.80000, 106.60000): acc = 0.5 (clamped to 1.0) and acc = 1.0 -> w = 1.0 each
      // - 2 lower-precision samples at Point B (10.80010, 106.60010): acc = 5.0 -> w = 1/25 = 0.04 each
      // - 1 far outlier at (10.80100, 106.60100) trimmed by Step 4
      final samples = <GpsFixSample>[
        GpsFixSample(
          lat: 10.80000,
          lon: 106.60000,
          accuracyM: 0.5,
          timestamp: baseTime.add(const Duration(seconds: 6)),
        ),
        GpsFixSample(
          lat: 10.80000,
          lon: 106.60000,
          accuracyM: 1.0,
          timestamp: baseTime.add(const Duration(seconds: 7)),
        ),
        GpsFixSample(
          lat: 10.80010,
          lon: 106.60010,
          accuracyM: 5.0,
          timestamp: baseTime.add(const Duration(seconds: 8)),
        ),
        GpsFixSample(
          lat: 10.80010,
          lon: 106.60010,
          accuracyM: 5.0,
          timestamp: baseTime.add(const Duration(seconds: 9)),
        ),
        GpsFixSample(
          lat: 10.80100,
          lon: 106.60100,
          accuracyM: 5.0,
          timestamp: baseTime.add(const Duration(seconds: 10)),
        ),
      ];

      final est = filterGpsCluster(samples, baseTime);
      expect(est, isNotNull);
      expect(est!.lowConfidence, isFalse);
      expect(est.sampleCount, 4); // 5 - floor(5 * 0.2) = 4
      expect(est.highPrecisionCount, 5); // all 5 samples have accuracyM <= 5.0

      // Weighted centroid: sumW = 1.0 + 1.0 + 0.04 + 0.04 = 2.08
      // Pulled strongly toward Point A (10.80000) vs unweighted mean (10.80005),
      // and proves acc=0.5 was clamped to 1.0 rather than given weight 4.0.
      const double expectedLat =
          (2.0 * 10.80000 + 0.08 * 10.80010) / 2.08;
      const double expectedLon =
          (2.0 * 106.60000 + 0.08 * 106.60010) / 2.08;
      expect(est.lat, closeTo(expectedLat, 1e-7));
      expect(est.lon, closeTo(expectedLon, 1e-7));
      expect(est.lat, lessThan(10.80001));

      // Median accuracy of kept [0.5, 1.0, 5.0, 5.0] is (1.0 + 5.0)/2 = 3.0 (NEVER 3.0 / sqrt(4) = 1.5!)
      expect(est.accuracyM, closeTo(3.0, 1e-6));
      expect(est.accuracyM, greaterThan(3.0 / math.sqrt(est.sampleCount) + 1.0));
    });

    test('CONTINUOUS movement detection ignores stale cache > 50 m before startedAt - 2s', () {
      final samplesWithStaleCache = [
        // Stale OS cache from 10s before start, ~55 m away (0.0005 deg lat)
        GpsFixSample(
          lat: 10.823600,
          lon: 106.629700,
          accuracyM: 3.0,
          timestamp: baseTime.subtract(const Duration(seconds: 10)),
        ),
        // Stationary fresh samples at actual location
        GpsFixSample(
          lat: 10.823100,
          lon: 106.629700,
          accuracyM: 3.5,
          timestamp: baseTime.add(const Duration(seconds: 6)),
        ),
        GpsFixSample(
          lat: 10.823110,
          lon: 106.629700,
          accuracyM: 3.5,
          timestamp: baseTime.add(const Duration(seconds: 9)),
        ),
      ];

      final res = checkGpsDisplacement(
        samplesWithStaleCache,
        startedAt: baseTime,
        thresholdM: 5.0,
      );
      expect(res.movedTooFar, isFalse);
      expect(res.maxDisplacementM, lessThan(5.0));
    });

    test('CONTINUOUS movement detection triggers movedTooFar when displacement > 5.0 m', () {
      final staticSamples = [
        GpsFixSample(
          lat: 10.823100,
          lon: 106.629700,
          accuracyM: 3.5,
          timestamp: baseTime.add(const Duration(seconds: 1)),
        ),
        // ~2.2 m away
        GpsFixSample(
          lat: 10.823120,
          lon: 106.629700,
          accuracyM: 3.5,
          timestamp: baseTime.add(const Duration(seconds: 5)),
        ),
      ];
      final staticRes = checkGpsDisplacement(staticSamples, thresholdM: 5.0);
      expect(staticRes.movedTooFar, isFalse);
      expect(staticRes.maxDisplacementM, lessThan(5.0));

      final movedSamples = [
        ...staticSamples,
        // ~11.1 m away (0.0001 deg latitude)
        GpsFixSample(
          lat: 10.823200,
          lon: 106.629700,
          accuracyM: 3.5,
          timestamp: baseTime.add(const Duration(seconds: 12)),
        ),
      ];
      final movedRes = checkGpsDisplacement(movedSamples, thresholdM: 5.0);
      expect(movedRes.movedTooFar, isTrue);
      expect(movedRes.maxDisplacementM, greaterThan(10.0));
    });
  });
}
