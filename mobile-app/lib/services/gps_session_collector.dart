import 'dart:async';
import 'dart:math' as math;
import 'package:geolocator/geolocator.dart';
import 'package:wakelock_plus/wakelock_plus.dart';

/// Một mẫu vị trí GNSS thô thu từ luồng định vị thiết bị.
class GpsFixSample {
  final double lat;
  final double lon;
  final double accuracyM;
  final DateTime timestamp;

  const GpsFixSample({
    required this.lat,
    required this.lon,
    required this.accuracyM,
    required this.timestamp,
  });
}

/// Kết quả ước lượng vị trí sau pipeline lọc cụm GNSS 6 bước.
class FilteredGpsEstimate {
  final double lat;
  final double lon;
  final double accuracyM;
  final int sampleCount;
  final int highPrecisionCount;
  final bool lowConfidence;

  const FilteredGpsEstimate({
    required this.lat,
    required this.lon,
    required this.accuracyM,
    required this.sampleCount,
    required this.highPrecisionCount,
    required this.lowConfidence,
  });
}

/// Kết quả kiểm tra điều kiện GPS trước khi bắt đầu thu cụm.
class GpsPreflightResult {
  final bool hasPreciseGps;
  final bool isReducedAccuracy;
  final String? warning;

  const GpsPreflightResult({
    required this.hasPreciseGps,
    required this.isReducedAccuracy,
    this.warning,
  });
}

/// Ảnh chụp trạng thái hiện tại của bộ thu cụm GPS song song.
class GpsCollectorSnapshot {
  final FilteredGpsEstimate? estimate;
  final int totalSamples;
  final int highPrecisionCount;
  final double? latestAccuracyM;
  final bool movedTooFar;
  final double maxDisplacementM;
  final bool isRunning;
  final bool isReducedAccuracy;
  final String? warning;
  final DateTime? startedAt;

  const GpsCollectorSnapshot({
    this.estimate,
    this.totalSamples = 0,
    this.highPrecisionCount = 0,
    this.latestAccuracyM,
    this.movedTooFar = false,
    this.maxDisplacementM = 0.0,
    this.isRunning = false,
    this.isReducedAccuracy = false,
    this.warning,
    this.startedAt,
  });

  String get formattedStatus {
    final est = estimate;
    if (est != null) {
      return '±${est.accuracyM.toStringAsFixed(1)} m · ${est.sampleCount} mẫu';
    }
    if (latestAccuracyM != null && latestAccuracyM!.isFinite) {
      return 'Đang ổn định GPS (±${latestAccuracyM!.toStringAsFixed(1)} m · $totalSamples mẫu)';
    }
    if (isRunning) {
      return 'Đang thu tín hiệu GNSS...';
    }
    return warning ?? 'Chưa có tín hiệu GPS';
  }
}

/// Khoảng cách Haversine (mét) giữa 2 tọa độ WGS84.
double haversineDistanceM(double lat1, double lon1, double lat2, double lon2) {
  const double earthRadiusM = 6371000.0;
  final double dLat = (lat2 - lat1) * math.pi / 180.0;
  final double dLon = (lon2 - lon1) * math.pi / 180.0;
  final double radLat1 = lat1 * math.pi / 180.0;
  final double radLat2 = lat2 * math.pi / 180.0;

  final double sinHalfLat = math.sin(dLat / 2.0);
  final double sinHalfLon = math.sin(dLon / 2.0);
  final double a = sinHalfLat * sinHalfLat +
      math.cos(radLat1) * math.cos(radLat2) * sinHalfLon * sinHalfLon;
  final double c = 2.0 * math.atan2(math.sqrt(a), math.sqrt(math.max(0.0, 1.0 - a)));
  return earthRadiusM * c;
}

double _medianOfSorted(List<double> sorted) {
  final int n = sorted.length;
  if (n.isOdd) {
    return sorted[n ~/ 2];
  }
  return (sorted[n ~/ 2 - 1] + sorted[n ~/ 2]) / 2.0;
}

/// Kiểm tra dịch chuyển so với điểm neo ổn định (phục vụ cảnh báo đo tĩnh CONTINUOUS).
({bool movedTooFar, double maxDisplacementM}) checkGpsDisplacement(
  List<GpsFixSample> samples, {
  DateTime? startedAt,
  double thresholdM = 5.0,
}) {
  final DateTime? cacheCutoff = startedAt?.subtract(const Duration(seconds: 2));
  final valid = samples
      .where(
        (s) =>
            s.lat.isFinite &&
            s.lon.isFinite &&
            s.accuracyM.isFinite &&
            s.accuracyM > 0 &&
            (cacheCutoff == null || !s.timestamp.isBefore(cacheCutoff)),
      )
      .toList();
  if (valid.length < 2) {
    return (movedTooFar: false, maxDisplacementM: 0.0);
  }

  // Ưu tiên bỏ 5s warm-up nếu đã có đủ >= 2 mẫu sau warm-up
  List<GpsFixSample> afterWarmup = valid;
  if (startedAt != null) {
    final DateTime warmupCutoff = startedAt.add(const Duration(seconds: 5));
    final postWarmup =
        valid.where((s) => !s.timestamp.isBefore(warmupCutoff)).toList();
    if (postWarmup.length >= 2) {
      afterWarmup = postWarmup;
    }
  }

  // Ưu tiên nhóm mẫu có sai số tốt (<= 15 m), fallback <= 25 m rồi toàn bộ afterWarmup
  final tight = afterWarmup.where((s) => s.accuracyM <= 15.0).toList();
  final List<GpsFixSample> series;
  if (tight.length >= 2) {
    series = tight;
  } else {
    final usable = afterWarmup.where((s) => s.accuracyM <= 25.0).toList();
    series = usable.length >= 2 ? usable : afterWarmup;
  }

  final anchor = series.firstWhere(
    (s) => s.accuracyM <= 15.0,
    orElse: () => series.first,
  );

  double maxDist = 0.0;
  for (final s in series) {
    if (identical(s, anchor)) continue;
    final d = haversineDistanceM(anchor.lat, anchor.lon, s.lat, s.lon);
    if (d > maxDist) {
      maxDist = d;
    }
  }
  return (movedTooFar: maxDist > thresholdM, maxDisplacementM: maxDist);
}

/// Pipeline lọc cụm GNSS 6 bước thuần Dart (không phụ thuộc platform).
FilteredGpsEstimate? filterGpsCluster(List<GpsFixSample> samples, DateTime startedAt) {
  if (samples.isEmpty) return null;

  // Bước 1: Loại gói cache có timestamp < startedAt - 2s
  final DateTime cacheCutoff = startedAt.subtract(const Duration(seconds: 2));
  final List<GpsFixSample> fresh = samples
      .where(
        (s) =>
            s.lat.isFinite &&
            s.lon.isFinite &&
            s.accuracyM.isFinite &&
            !s.timestamp.isBefore(cacheCutoff),
      )
      .toList();
  if (fresh.isEmpty) return null;

  // Bước 2: Bỏ 5s khởi động đầu tiên; nếu còn < 3 mẫu thì fallback dùng toàn bộ mẫu sau bước 1
  final DateTime warmupCutoff = startedAt.add(const Duration(seconds: 5));
  final List<GpsFixSample> postWarmup =
      fresh.where((s) => !s.timestamp.isBefore(warmupCutoff)).toList();
  final List<GpsFixSample> afterWarmup = postWarmup.length >= 3 ? postWarmup : fresh;

  // Bước 3: Lọc accuracyM > 0 && <= 8.0; nếu < 5 mẫu thì lấy 50% tốt nhất và gắn lowConfidence = true
  final List<GpsFixSample> positiveAcc =
      afterWarmup.where((s) => s.accuracyM > 0).toList();
  if (positiveAcc.isEmpty) return null;

  final int highPrecisionCount =
      positiveAcc.where((s) => s.accuracyM <= 5.0).length;

  final List<GpsFixSample> goodAcc =
      positiveAcc.where((s) => s.accuracyM <= 8.0).toList();
  bool lowConfidence = false;
  List<GpsFixSample> kept;
  if (goodAcc.length >= 5) {
    kept = List<GpsFixSample>.from(goodAcc);
  } else {
    lowConfidence = true;
    final List<GpsFixSample> sortedByAcc = List<GpsFixSample>.from(positiveAcc)
      ..sort((a, b) => a.accuracyM.compareTo(b.accuracyM));
    final int keepCount = math.max(1, (sortedByAcc.length / 2).ceil());
    kept = sortedByAcc.sublist(0, keepCount);
  }

  // Bước 4: Trung vị (medLat, medLon), hiệu chỉnh kinh độ cos(medLat), cắt 20% điểm xa nhất khi >= 5 mẫu
  if (kept.length >= 5) {
    final List<double> lats = kept.map((s) => s.lat).toList()..sort();
    final List<double> lons = kept.map((s) => s.lon).toList()..sort();
    final double medLat = _medianOfSorted(lats);
    final double medLon = _medianOfSorted(lons);
    final double cosLat = math.cos(medLat * math.pi / 180.0);

    final List<({GpsFixSample sample, double d2})> withDist = kept.map((s) {
      final double dx = (s.lon - medLon) * cosLat;
      final double dy = s.lat - medLat;
      return (sample: s, d2: dx * dx + dy * dy);
    }).toList()
      ..sort((a, b) => a.d2.compareTo(b.d2));

    final int trimCount = (kept.length * 0.2).floor();
    final int retainCount = math.max(1, withDist.length - trimCount);
    kept = withDist.sublist(0, retainCount).map((e) => e.sample).toList();
  }

  // Bước 5: Trung bình có trọng số w_i = 1 / max(accuracyM, 1.0)^2
  double sumW = 0.0;
  double sumLat = 0.0;
  double sumLon = 0.0;
  for (final s in kept) {
    final double clampedAcc = math.max(s.accuracyM, 1.0);
    final double w = 1.0 / (clampedAcc * clampedAcc);
    sumW += w;
    sumLat += w * s.lat;
    sumLon += w * s.lon;
  }
  if (sumW <= 0) return null;

  // Bước 6: Sai số đầu ra = trung vị accuracyM các mẫu giữ lại (tuyệt đối KHÔNG chia sqrt(N))
  final List<double> keptAccs = kept.map((s) => s.accuracyM).toList()..sort();
  final double medianAccuracyM = _medianOfSorted(keptAccs);

  return FilteredGpsEstimate(
    lat: sumLat / sumW,
    lon: sumLon / sumW,
    accuracyM: medianAccuracyM,
    sampleCount: kept.length,
    highPrecisionCount: highPrecisionCount,
    lowConfidence: lowConfidence,
  );
}

/// Bộ thu cụm GNSS song song trong lúc chờ ESP32 lấy mẫu đất (~45s).
class GpsSessionCollector {
  StreamSubscription<Position>? _sub;
  final List<GpsFixSample> _samples = [];
  DateTime? _startedAt;
  bool _isRunning = false;
  bool _disposed = false;
  int _sessionToken = 0;
  bool _wakelockHeld = false;
  bool _isReducedAccuracy = false;
  bool _movedTooFar = false;
  double _maxDisplacementM = 0.0;
  double? _latestAccuracyM;
  String? _lastWarning;
  FilteredGpsEstimate? _latestEstimate;

  bool get isRunning => _isRunning;
  bool get isReducedAccuracy => _isReducedAccuracy;
  bool get movedTooFar => _movedTooFar;
  double get maxDisplacementM => _maxDisplacementM;
  DateTime? get startedAt => _startedAt;
  FilteredGpsEstimate? get latestEstimate => _latestEstimate;
  List<GpsFixSample> get samples => List.unmodifiable(_samples);

  GpsCollectorSnapshot get snapshot => GpsCollectorSnapshot(
        estimate: _latestEstimate,
        totalSamples: _samples.length,
        highPrecisionCount: _latestEstimate?.highPrecisionCount ?? 0,
        latestAccuracyM: _latestAccuracyM,
        movedTooFar: _movedTooFar,
        maxDisplacementM: _maxDisplacementM,
        isRunning: _isRunning,
        isReducedAccuracy: _isReducedAccuracy,
        warning: _lastWarning,
        startedAt: _startedAt,
      );

  /// Kiểm tra quyền vị trí và chặn chế độ vị trí gần đúng (reduced accuracy).
  Future<GpsPreflightResult> checkGpsCapability({bool requestPermission = true}) async {
    try {
      final bool serviceEnabled = await Geolocator.isLocationServiceEnabled();
      if (!serviceEnabled) {
        return const GpsPreflightResult(
          hasPreciseGps: false,
          isReducedAccuracy: false,
          warning: 'Vui lòng bật dịch vụ vị trí (GPS) trên điện thoại.',
        );
      }

      LocationPermission permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.denied && requestPermission) {
        permission = await Geolocator.requestPermission();
      }
      if (permission == LocationPermission.denied ||
          permission == LocationPermission.deniedForever) {
        return const GpsPreflightResult(
          hasPreciseGps: false,
          isReducedAccuracy: false,
          warning: 'Chưa cấp quyền GPS — lô đo sẽ chuyển vào mục Chờ gắn vị trí.',
        );
      }

      try {
        final LocationAccuracyStatus accStatus = await Geolocator.getLocationAccuracy();
        if (accStatus == LocationAccuracyStatus.reduced) {
          return const GpsPreflightResult(
            hasPreciseGps: false,
            isReducedAccuracy: true,
            warning: 'Đang bật vị trí gần đúng — hãy bật Vị trí chính xác trong cài đặt',
          );
        }
      } catch (_) {
        // Một số nền tảng (Web/Desktop) chưa triển khai getLocationAccuracy
      }

      return const GpsPreflightResult(
        hasPreciseGps: true,
        isReducedAccuracy: false,
      );
    } catch (_) {
      return const GpsPreflightResult(
        hasPreciseGps: false,
        isReducedAccuracy: false,
        warning: 'Thiết bị không hỗ trợ GNSS trực tiếp — có thể ghim tay trên bản đồ sau.',
      );
    }
  }

  /// Bắt đầu thu luồng GNSS (`bestForNavigation`, `distanceFilter: 0`) và giữ sáng màn hình.
  Future<bool> start({
    bool requestPermission = true,
    void Function(GpsCollectorSnapshot)? onUpdate,
  }) async {
    if (_disposed) return false;
    final int token = ++_sessionToken;
    await _stopInternal();
    if (_disposed || token != _sessionToken) return false;

    final cap = await checkGpsCapability(requestPermission: requestPermission);
    if (_disposed || token != _sessionToken) return false;

    if (!cap.hasPreciseGps) {
      _isReducedAccuracy = cap.isReducedAccuracy;
      _lastWarning = cap.warning;
      onUpdate?.call(snapshot);
      return false;
    }

    _samples.clear();
    _startedAt = DateTime.now();
    _isRunning = true;
    _isReducedAccuracy = false;
    _movedTooFar = false;
    _maxDisplacementM = 0.0;
    _latestAccuracyM = null;
    _latestEstimate = null;
    _lastWarning = null;

    await _enableWakelockSafely();
    if (_disposed || token != _sessionToken) {
      _isRunning = false;
      if (_wakelockHeld) {
        _wakelockHeld = false;
        await _disableWakelockSafely();
      }
      return false;
    }

    try {
      _sub = Geolocator.getPositionStream(
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.bestForNavigation,
          distanceFilter: 0,
        ),
      ).listen(
        (Position pos) {
          if (_disposed || token != _sessionToken || !_isRunning || _startedAt == null) {
            return;
          }
          final double acc = pos.accuracy.isFinite ? pos.accuracy : -1.0;
          _latestAccuracyM = acc > 0 ? acc : _latestAccuracyM;
          _samples.add(
            GpsFixSample(
              lat: pos.latitude,
              lon: pos.longitude,
              accuracyM: acc,
              timestamp: pos.timestamp,
            ),
          );
          _latestEstimate = filterGpsCluster(_samples, _startedAt!);
          final disp = checkGpsDisplacement(
            _samples,
            startedAt: _startedAt,
            thresholdM: 5.0,
          );
          _movedTooFar = disp.movedTooFar;
          _maxDisplacementM = disp.maxDisplacementM;
          onUpdate?.call(snapshot);
        },
        onError: (Object err) {
          if (_disposed || token != _sessionToken || !_isRunning) return;
          _lastWarning = 'Lỗi luồng GPS: $err';
          onUpdate?.call(snapshot);
        },
      );
      if (_disposed || token != _sessionToken) {
        await _stopInternal();
        return false;
      }
      onUpdate?.call(snapshot);
      return true;
    } catch (e) {
      _isRunning = false;
      _lastWarning = 'Không mở được luồng GPS: $e';
      if (_wakelockHeld) {
        _wakelockHeld = false;
        await _disableWakelockSafely();
      }
      if (!_disposed && token == _sessionToken) {
        onUpdate?.call(snapshot);
      }
      return false;
    }
  }

  Future<void> _stopInternal() async {
    _isRunning = false;
    final sub = _sub;
    _sub = null;
    await sub?.cancel();
    if (_wakelockHeld) {
      _wakelockHeld = false;
      await _disableWakelockSafely();
    }
  }

  Future<void> stop() async {
    _sessionToken++;
    await _stopInternal();
  }

  void dispose() {
    _disposed = true;
    _sessionToken++;
    _isRunning = false;
    _sub?.cancel();
    _sub = null;
    if (_wakelockHeld) {
      _wakelockHeld = false;
      unawaited(_disableWakelockSafely());
    }
  }

  Future<void> _enableWakelockSafely() async {
    try {
      await WakelockPlus.enable();
      _wakelockHeld = true;
    } catch (_) {
      // Bỏ qua an toàn trên môi trường test/desktop chưa đăng ký plugin
    }
  }

  Future<void> _disableWakelockSafely() async {
    try {
      await WakelockPlus.disable();
    } catch (_) {
      // Bỏ qua an toàn trên môi trường test/desktop chưa đăng ký plugin
    }
  }
}
