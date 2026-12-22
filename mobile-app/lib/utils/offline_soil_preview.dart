import 'dart:math';

import '../models/offline_models.dart';
import '../theme/app_theme.dart';

const String kOfflineAgronomicDisclaimer =
    'Chờ có mạng để phân tích AI chuyên sâu';

/// Sinh UUID v4 chuẩn RFC 4122 (36 ký tự thường), mặc định dùng `Random.secure()`.
String generateUuidV4({Random? random}) {
  final rng = random ?? Random.secure();
  final bytes = List<int>.generate(16, (_) => rng.nextInt(256));
  bytes[6] = (bytes[6] & 0x0f) | 0x40;
  bytes[8] = (bytes[8] & 0x3f) | 0x80;

  String hex(int value) => value.toRadixString(16).padLeft(2, '0');
  final buf = StringBuffer();
  for (var i = 0; i < 16; i++) {
    if (i == 4 || i == 6 || i == 8 || i == 10) {
      buf.write('-');
    }
    buf.write(hex(bytes[i]));
  }
  return buf.toString();
}

/// Kiểm tra mẫu lỗi phần cứng — khớp 100% dải vật lý RS485 trong Backend `quality.py`.
bool isHardwareErrorRawSample(OfflineRawSample sample) {
  if (!sample.moisture.isFinite ||
      !sample.temperature.isFinite ||
      !sample.ec.isFinite ||
      !sample.ph.isFinite) {
    return true;
  }
  if ((sample.nitrogen != null && !sample.nitrogen!.isFinite) ||
      (sample.phosphorus != null && !sample.phosphorus!.isFinite) ||
      (sample.potassium != null && !sample.potassium!.isFinite)) {
    return true;
  }
  return sample.moisture < 0.0 ||
      sample.moisture > 100.0 ||
      sample.temperature <= -30.0 ||
      sample.temperature > 80.0 ||
      sample.ec < 0.0 ||
      sample.ec >= 19000.0 ||
      sample.ph < 0.0 ||
      sample.ph >= 13.5;
}

class OfflineMedianResult {
  final OfflineRawSample sample;
  final int validCount;
  final bool isHardwareError;

  const OfflineMedianResult({
    required this.sample,
    required this.validCount,
    required this.isHardwareError,
  });
}

double _round2(double value) {
  if (!value.isFinite) return 0.0;
  final rounded = (value * 100.0).roundToDouble() / 100.0;
  return rounded == 0.0 ? 0.0 : rounded;
}

double _medianFinite(Iterable<double> values) {
  final sorted = values.where((v) => v.isFinite).toList()..sort();
  if (sorted.isEmpty) return 0.0;
  final mid = sorted.length ~/ 2;
  if (sorted.length.isOdd) return sorted[mid];
  return (sorted[mid - 1] + sorted[mid]) / 2.0;
}

double? _medianOptional(Iterable<double?> values) {
  final nonNull = values.whereType<double>().where((v) => v.isFinite).toList();
  if (nonNull.isEmpty) return null;
  return _round2(_medianFinite(nonNull));
}

/// Tính trung vị 7 chỉ số thô: lọc bỏ mọi mẫu `HARDWARE_ERROR` TRƯỚC khi tính trung vị
/// (khớp 100% Backend `offline_sync_service.py`; chỉ fallback toàn bộ danh sách khi không còn mẫu hợp lệ nào).
OfflineMedianResult computeMedianRawSample(List<OfflineRawSample> samples) {
  if (samples.isEmpty) {
    throw ArgumentError.value(samples, 'samples', 'Danh sách mẫu không được rỗng.');
  }

  final valid = samples.where((s) => !isHardwareErrorRawSample(s)).toList();
  final allHwError = valid.isEmpty;
  final used = allHwError ? samples : valid;

  var latestCapturedAt = used.first.capturedAtUtc.toUtc();
  for (final s in used) {
    final t = s.capturedAtUtc.toUtc();
    if (t.isAfter(latestCapturedAt)) {
      latestCapturedAt = t;
    }
  }

  final medianSample = OfflineRawSample(
    moisture: _round2(_medianFinite(used.map((s) => s.moisture))),
    temperature: _round2(_medianFinite(used.map((s) => s.temperature))),
    ec: _round2(_medianFinite(used.map((s) => s.ec))),
    ph: _round2(_medianFinite(used.map((s) => s.ph))),
    nitrogen: _medianOptional(used.map((s) => s.nitrogen)),
    phosphorus: _medianOptional(used.map((s) => s.phosphorus)),
    potassium: _medianOptional(used.map((s) => s.potassium)),
    capturedAtUtc: latestCapturedAt,
  );

  return OfflineMedianResult(
    sample: medianSample,
    validCount: valid.length,
    isHardwareError: allHwError,
  );
}

double _cfgDouble(Map<String, dynamic> cfg, String key, double fallback) {
  final raw = cfg[key];
  if (raw is num) return raw.toDouble();
  if (raw is String) return double.tryParse(raw.trim()) ?? fallback;
  return fallback;
}

/// Áp dụng hiệu chuẩn cục bộ — khớp 100% phép tính `quality.py:apply_calibration`.
Map<String, double?> applyLocalCalibration(
  OfflineRawSample median,
  Map<String, dynamic>? config,
) {
  final cfg = config ?? const <String, dynamic>{};
  final mOff = _cfgDouble(cfg, 'moisture_offset', 0.0);
  final tOff = _cfgDouble(cfg, 'temp_offset', 0.0);
  final phOff = _cfgDouble(cfg, 'ph_offset', 0.0);
  final phScale = _cfgDouble(cfg, 'ph_scale', 1.0);
  final ecScale = _cfgDouble(cfg, 'ec_scale', 1.0);

  final moisture = _round2((median.moisture + mOff).clamp(0.0, 100.0));
  final temperature = _round2(median.temperature + tOff);
  final ph = _round2((median.ph * phScale + phOff).clamp(0.0, 14.0));
  final ec = _round2(max(0.0, median.ec * ecScale));

  return <String, double?>{
    'moisture': moisture,
    'temperature': temperature,
    'ec': ec,
    'ph': ph,
    'nitrogen': median.nitrogen != null ? _round2(median.nitrogen!) : null,
    'phosphorus':
        median.phosphorus != null ? _round2(median.phosphorus!) : null,
    'potassium': median.potassium != null ? _round2(median.potassium!) : null,
  };
}

class OfflineAgronomicItem {
  final String key;
  final String label;
  final String status;
  final String message;
  final StatusTone tone;

  const OfflineAgronomicItem({
    required this.key,
    required this.label,
    required this.status,
    required this.message,
    required this.tone,
  });
}

class OfflineAgronomicPreview {
  final List<OfflineAgronomicItem> items;
  final String disclaimer;
  final String overallLabel;
  final StatusTone overallTone;
  final double? estimatedHealthScore;

  const OfflineAgronomicPreview({
    required this.items,
    required this.disclaimer,
    required this.overallLabel,
    required this.overallTone,
    this.estimatedHealthScore,
  });
}

/// Ước lượng điểm sức khỏe đất tạm thời (10..95) khi đang ngoại tuyến,
/// đồng bộ thang phạt với fallback luật của `SoilAIEvaluator` trên Backend.
/// Trả về `null` nếu độ ẩm < 5% (ngoài không khí / quá khô) hoặc thiếu chỉ số cơ bản.
double? estimateOfflineHealthScore(Map<String, double?> calibrated) {
  final moisture = calibrated['moisture'];
  final ph = calibrated['ph'];
  final ec = calibrated['ec'];
  if (moisture == null || !moisture.isFinite || moisture < 5.0) {
    return null;
  }
  if ((ph == null || !ph.isFinite) && (ec == null || !ec.isFinite)) {
    return null;
  }

  final n = calibrated['nitrogen'];
  final p = calibrated['phosphorus'];
  final k = calibrated['potassium'];
  final ecVal = (ec != null && ec.isFinite) ? ec : 0.0;
  final nVal = (n != null && n.isFinite) ? n : 0.0;
  final pVal = (p != null && p.isFinite) ? p : 0.0;
  final kVal = (k != null && k.isFinite) ? k : 0.0;

  if (ecVal == 0.0 && nVal == 0.0 && pVal == 0.0 && kVal == 0.0) {
    return null;
  }

  double score = 80.0;
  if (ph != null && ph.isFinite && (ph < 5.5 || ph > 7.5)) {
    score -= 20.0;
  }
  if (ec != null && ec.isFinite) {
    if (ec >= 2000.0) {
      score -= 35.0;
    } else if (ec >= 1500.0) {
      score -= 15.0;
    }
  }
  if (moisture < 35.0 || moisture > 75.0) {
    score -= 15.0;
  }
  if (n != null || p != null || k != null) {
    if (nVal < 50.0 || pVal < 15.0 || kVal < 60.0) {
      score -= 15.0;
    }
    if ((nVal + pVal + kVal) < 100.0) {
      score -= 15.0;
    }
  }
  return double.parse(score.clamp(10.0, 95.0).toStringAsFixed(1));
}

/// Đánh giá nông học cơ bản ngay khi ngoại tuyến (pH, Độ ẩm, EC) và luôn kèm khuyến cáo chờ AI.
OfflineAgronomicPreview evaluateBasicAgronomicPreview(
  Map<String, double?> calibrated,
) {
  final items = <OfflineAgronomicItem>[];

  final ph = calibrated['ph'];
  if (ph == null || !ph.isFinite) {
    items.add(
      const OfflineAgronomicItem(
        key: 'ph',
        label: 'Độ pH',
        status: 'Chưa có dữ liệu',
        message: 'Không có số đo pH hợp lệ.',
        tone: StatusTone.neutral,
      ),
    );
  } else if (ph < 5.5) {
    final severe = ph < 5.0;
    items.add(
      OfflineAgronomicItem(
        key: 'ph',
        label: 'Độ pH',
        status: severe ? 'Đất chua nặng' : 'Đất chua',
        message:
            'pH ${ph.toStringAsFixed(2)} (< 5.5) cho thấy đất bị chua, nên cân nhắc bón vôi cải tạo.',
        tone: severe ? StatusTone.danger : StatusTone.warning,
      ),
    );
  } else if (ph > 7.5) {
    items.add(
      OfflineAgronomicItem(
        key: 'ph',
        label: 'Độ pH',
        status: 'Đất kiềm',
        message:
            'pH ${ph.toStringAsFixed(2)} (> 7.5) nghiêng kiềm, cần theo dõi khả năng hấp thu vi lượng.',
        tone: StatusTone.warning,
      ),
    );
  } else {
    items.add(
      OfflineAgronomicItem(
        key: 'ph',
        label: 'Độ pH',
        status: 'Tốt',
        message:
            'pH ${ph.toStringAsFixed(2)} nằm trong vùng thuận lợi (5.5 – 7.5).',
        tone: StatusTone.optimal,
      ),
    );
  }

  final moisture = calibrated['moisture'];
  if (moisture == null || !moisture.isFinite) {
    items.add(
      const OfflineAgronomicItem(
        key: 'moisture',
        label: 'Độ ẩm đất',
        status: 'Chưa có dữ liệu',
        message: 'Không có số đo độ ẩm hợp lệ.',
        tone: StatusTone.neutral,
      ),
    );
  } else if (moisture < 35.0) {
    final severe = moisture < 25.0;
    items.add(
      OfflineAgronomicItem(
        key: 'moisture',
        label: 'Độ ẩm đất',
        status: severe ? 'Đất rất khô' : 'Đất khô',
        message:
            'Độ ẩm ${moisture.toStringAsFixed(1)}% (< 35%), cần bổ sung tưới nước.',
        tone: severe ? StatusTone.danger : StatusTone.warning,
      ),
    );
  } else if (moisture > 75.0) {
    items.add(
      OfflineAgronomicItem(
        key: 'moisture',
        label: 'Độ ẩm đất',
        status: 'Quá ẩm',
        message:
            'Độ ẩm ${moisture.toStringAsFixed(1)}% (> 75%), chú ý thoát nước tránh úng rễ.',
        tone: StatusTone.warning,
      ),
    );
  } else {
    items.add(
      OfflineAgronomicItem(
        key: 'moisture',
        label: 'Độ ẩm đất',
        status: 'Tốt',
        message:
            'Độ ẩm ${moisture.toStringAsFixed(1)}% nằm trong ngưỡng tối ưu (35% – 75%).',
        tone: StatusTone.optimal,
      ),
    );
  }

  final ec = calibrated['ec'];
  if (ec == null || !ec.isFinite) {
    items.add(
      const OfflineAgronomicItem(
        key: 'ec',
        label: 'Độ dẫn điện (EC)',
        status: 'Chưa có dữ liệu',
        message: 'Không có số đo EC hợp lệ.',
        tone: StatusTone.neutral,
      ),
    );
  } else if (ec < 300.0) {
    items.add(
      OfflineAgronomicItem(
        key: 'ec',
        label: 'Độ dẫn điện (EC)',
        status: 'Nghèo muối / dinh dưỡng',
        message:
            'EC ${ec.toStringAsFixed(0)} µS/cm (< 300), đất nghèo khoáng hòa tan.',
        tone: StatusTone.warning,
      ),
    );
  } else if (ec > 1500.0) {
    final severe = ec > 2500.0;
    items.add(
      OfflineAgronomicItem(
        key: 'ec',
        label: 'Độ dẫn điện (EC)',
        status: severe ? 'Mặn / EC rất cao' : 'Mặn / EC cao',
        message:
            'EC ${ec.toStringAsFixed(0)} µS/cm (> 1500), cảnh báo tích tụ muối cao.',
        tone: severe ? StatusTone.danger : StatusTone.warning,
      ),
    );
  } else {
    items.add(
      OfflineAgronomicItem(
        key: 'ec',
        label: 'Độ dẫn điện (EC)',
        status: 'Tốt',
        message:
            'EC ${ec.toStringAsFixed(0)} µS/cm trong ngưỡng ổn định (300 – 1500 µS/cm).',
        tone: StatusTone.optimal,
      ),
    );
  }

  final hasDanger = items.any((i) => i.tone == StatusTone.danger);
  final hasWarning = items.any((i) => i.tone == StatusTone.warning);
  final allOptimal = items.every((i) => i.tone == StatusTone.optimal);

  final StatusTone overallTone;
  final String overallLabel;
  if (hasDanger) {
    overallTone = StatusTone.danger;
    overallLabel = 'Cần lưu ý khẩn';
  } else if (hasWarning) {
    overallTone = StatusTone.warning;
    overallLabel = 'Cần theo dõi';
  } else if (allOptimal) {
    overallTone = StatusTone.optimal;
    overallLabel = 'Chỉ số cơ bản ổn định';
  } else {
    overallTone = StatusTone.neutral;
    overallLabel = 'Chưa đủ dữ liệu';
  }

  return OfflineAgronomicPreview(
    items: items,
    disclaimer: kOfflineAgronomicDisclaimer,
    overallLabel: overallLabel,
    overallTone: overallTone,
    estimatedHealthScore: estimateOfflineHealthScore(calibrated),
  );
}
