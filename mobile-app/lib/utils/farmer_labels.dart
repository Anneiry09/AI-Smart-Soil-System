import '../theme/app_theme.dart';

/// Mức tín hiệu định vị thân thiện cho nông dân (không lộ số kỹ thuật thô).
class GpsSignalInfo {
  final String label;
  final String hint;
  final StatusTone tone;

  const GpsSignalInfo({
    required this.label,
    required this.hint,
    required this.tone,
  });
}

/// Chú giải 3 mức ngưỡng đánh giá luôn kèm biểu tượng ✓ / ! / ✕.
class ThresholdLegendInfo {
  final String goodLabel;
  final String goodRange;
  final String watchLabel;
  final String watchRange;
  final String actionLabel;
  final String actionRange;

  const ThresholdLegendInfo({
    this.goodLabel = '✓ Tốt',
    required this.goodRange,
    this.watchLabel = '! Theo dõi',
    required this.watchRange,
    this.actionLabel = '✕ Cần xử lý',
    required this.actionRange,
  });

  String get goodText => '$goodLabel: $goodRange';
  String get watchText => '$watchLabel: $watchRange';
  String get actionText => '$actionLabel: $actionRange';
}

/// Thông tin hiển thị thân thiện cho từng chỉ số đất.
class MetricDisplayInfo {
  final String key;
  final String label;
  final String unit;
  final String? extraNote;
  final ThresholdLegendInfo legend;

  const MetricDisplayInfo({
    required this.key,
    required this.label,
    required this.unit,
    this.extraNote,
    required this.legend,
  });
}

/// Nguồn ánh xạ nhãn tiếng Việt thân thiện nông dân dùng chung toàn app Flutter.
class FarmerLabels {
  FarmerLabels._();

  // --- 1. Chế độ đo & hướng dẫn thao tác ---

  static const String continuousDescription =
      'Chỉ dùng khi cắm yên que đo 1 chỗ, không cầm đi quanh vườn';
  static const String measurePreHint = 'Cắm sâu que đo, đứng sát máy rồi bấm';
  static const String measureActiveHint =
      'Giữ yên máy cạnh que đo, đừng rút que';
  static const String measurePrimaryCta = 'Đo điểm này';

  static String modeLabel(String? mode) {
    switch (mode?.trim().toUpperCase()) {
      case 'SINGLE_BATCH':
        return 'Đo điểm này';
      case 'CONTINUOUS':
        return 'Đo tự động tại chỗ';
      default:
        return 'Đang chờ đo';
    }
  }

  // --- 2. Tín hiệu định vị GPS ---

  static const String midAccuracySheetWarning =
      'Dưới tán cây sóng hơi lệch. Hãy kéo chấm đỏ về đúng luống để hiện lên bản đồ màu.';

  static GpsSignalInfo gpsSignal(
    double? accuracyM, {
    bool isReducedAccuracy = false,
    bool hasGpsCapability = true,
    bool isDesktopLike = false,
  }) {
    if (isReducedAccuracy) {
      return const GpsSignalInfo(
        label: 'Cần bật Vị trí chính xác',
        hint:
            'Hãy bật Vị trí chính xác trong cài đặt điện thoại hoặc bấm chấm tay trên bản đồ.',
        tone: StatusTone.danger,
      );
    }

    if (!hasGpsCapability) {
      if (isDesktopLike) {
        return const GpsSignalInfo(
          label: 'Không có định vị',
          hint:
              'Máy tính không tự định vị được. Đo xong bạn bấm chọn vị trí trên ảnh vườn.',
          tone: StatusTone.neutral,
        );
      }
      return const GpsSignalInfo(
        label: 'Chưa có định vị',
        hint:
            'Hãy cấp quyền Vị trí chính xác cho ứng dụng hoặc bấm chấm tay trên bản đồ.',
        tone: StatusTone.warning,
      );
    }

    if (accuracyM == null ||
        accuracyM.isNaN ||
        accuracyM.isInfinite ||
        accuracyM < 0) {
      return const GpsSignalInfo(
        label: 'Đang dò vị trí…',
        hint: 'Đứng yên cạnh que đo để máy bắt sóng tốt hơn.',
        tone: StatusTone.info,
      );
    }

    if (accuracyM <= 8.0) {
      return const GpsSignalInfo(
        label: 'Định vị tốt',
        hint: 'Sóng ổn định, có thể lưu ngay khi đo xong.',
        tone: StatusTone.optimal,
      );
    }

    if (accuracyM <= 15.0) {
      return const GpsSignalInfo(
        label: 'Định vị hơi yếu (lệch vài bước chân)',
        hint: 'Nên nhìn lại ảnh vườn khi lưu vị trí.',
        tone: StatusTone.warning,
      );
    }

    if (accuracyM <= 25.0) {
      return const GpsSignalInfo(
        label: 'Sóng yếu dưới tán cây (nên kéo chấm về đúng chỗ)',
        hint: midAccuracySheetWarning,
        tone: StatusTone.warning,
      );
    }

    return const GpsSignalInfo(
      label: 'Sóng quá yếu',
      hint: 'Không tự lưu vị trí được. Đo xong bạn bấm chấm tay trên ảnh vườn.',
      tone: StatusTone.danger,
    );
  }

  // --- 3. Trạng thái vị trí ---

  static String locationStatusLabel(String? status) {
    switch (status?.trim().toUpperCase()) {
      case 'DRAFT':
        return 'Chờ bạn bấm lưu vị trí';
      case 'PENDING_GPS':
        return 'Đang dở định vị';
      case 'UNLOCATED':
        return 'Chưa chọn vị trí';
      case 'CONFIRMED':
        return 'Đã lưu trên bản đồ';
      default:
        return 'Chưa chọn vị trí';
    }
  }

  static StatusTone locationStatusTone(String? status) {
    switch (status?.trim().toUpperCase()) {
      case 'DRAFT':
        return StatusTone.warning;
      case 'PENDING_GPS':
        return StatusTone.info;
      case 'UNLOCATED':
        return StatusTone.neutral;
      case 'CONFIRMED':
        return StatusTone.optimal;
      default:
        return StatusTone.neutral;
    }
  }

  // --- 4. Nguồn tọa độ ---

  static String coordSourceLabel(String? source) {
    switch (source?.trim().toLowerCase()) {
      case 'gps_filtered':
      case 'gps_web':
        return 'Tự định vị bằng điện thoại';
      case 'manual_pin':
      case 'pin_point':
      case 'fixed_device':
        return 'Chấm tay trên bản đồ';
      default:
        return 'Chưa chọn vị trí';
    }
  }

  // --- 5. Bản đồ & 7 chỉ số đất ---

  static const String mapTitle = 'Bản đồ đất đã đo';
  static const String mapEstimateCaption =
      'Màu sắc ước lượng quanh các lỗ đã cắm máy.';
  static const String pinSheetTitle = 'Bạn đang cắm máy ở đây đúng không?';
  static const String pinSheetHint =
      'Nếu bị lệch, kéo chấm đỏ về đúng gốc cây hoặc luống.';
  static const String pinConfirmCta = 'Đúng chỗ, lưu lại';
  static const String pinDeferCta = 'Để sau';
  static const String lowAccuracyTapHint =
      'Điểm này đo lúc sóng yếu nên chưa tô màu. Bấm «Sửa vị trí» để kéo về đúng chỗ.';
  static const String bufferSliderLabel = 'Độ phủ quanh mỗi điểm đo';
  static const String concaveToggleLabel = 'Ôm sát hình dáng vườn';
  static const String concaveToggleHint =
      'Bật khi vườn hình chữ L, chữ U hoặc có ao ở giữa';
  static const String unlocatedTabTitle = 'Chưa có vị trí';

  static const List<String> metricKeys = [
    'moisture',
    'ph',
    'ec',
    'nitrogen',
    'phosphorus',
    'potassium',
    'temperature',
  ];

  static const List<String> mapMetricKeys = [
    'health_score',
    ...metricKeys,
  ];

  static const Map<String, MetricDisplayInfo> _metrics = {
    'health_score': MetricDisplayInfo(
      key: 'health_score',
      label: 'Sức khỏe đất (AI)',
      unit: '/100',
      extraNote: 'Tổng hợp đánh giá tình trạng đất của AI tại từng điểm đo',
      legend: ThresholdLegendInfo(
        goodRange: '75–100',
        watchRange: '45–74',
        actionRange: '< 45',
      ),
    ),
    'moisture': MetricDisplayInfo(
      key: 'moisture',
      label: 'Độ ẩm',
      unit: '%',
      legend: ThresholdLegendInfo(
        goodRange: '40–75%',
        watchRange: '25–40% hoặc 75–85%',
        actionRange: '< 25% hoặc > 85%',
      ),
    ),
    'ph': MetricDisplayInfo(
      key: 'ph',
      label: 'Độ chua (pH)',
      unit: '',
      legend: ThresholdLegendInfo(
        goodRange: '5,5–7,2',
        watchRange: '5,0–5,5 hoặc 7,2–7,8',
        actionRange: '< 5,0 hoặc > 7,8',
      ),
    ),
    'ec': MetricDisplayInfo(
      key: 'ec',
      label: 'Muối hòa tan (EC)',
      unit: 'µS/cm',
      extraNote: 'Phản ánh độ mặn và lượng phân hòa tan',
      legend: ThresholdLegendInfo(
        goodRange: '400–1500 µS/cm',
        watchRange: '200–400 hoặc 1500–2200 µS/cm',
        actionRange: '< 200 hoặc > 2200 µS/cm',
      ),
    ),
    'nitrogen': MetricDisplayInfo(
      key: 'nitrogen',
      label: 'Đạm (N)',
      unit: 'mg/kg',
      legend: ThresholdLegendInfo(
        goodRange: '40–120 mg/kg',
        watchRange: '20–40 hoặc 120–180 mg/kg',
        actionRange: '< 20 hoặc > 180 mg/kg',
      ),
    ),
    'phosphorus': MetricDisplayInfo(
      key: 'phosphorus',
      label: 'Lân (P)',
      unit: 'mg/kg',
      legend: ThresholdLegendInfo(
        goodRange: '20–80 mg/kg',
        watchRange: '10–20 hoặc 80–120 mg/kg',
        actionRange: '< 10 hoặc > 120 mg/kg',
      ),
    ),
    'potassium': MetricDisplayInfo(
      key: 'potassium',
      label: 'Kali (K)',
      unit: 'mg/kg',
      legend: ThresholdLegendInfo(
        goodRange: '60–180 mg/kg',
        watchRange: '30–60 hoặc 180–260 mg/kg',
        actionRange: '< 30 hoặc > 260 mg/kg',
      ),
    ),
    'temperature': MetricDisplayInfo(
      key: 'temperature',
      label: 'Nhiệt độ',
      unit: '°C',
      legend: ThresholdLegendInfo(
        goodRange: '20–32 °C',
        watchRange: '15–20 hoặc 32–36 °C',
        actionRange: '< 15 hoặc > 36 °C',
      ),
    ),
  };

  static List<MetricDisplayInfo> get allMetrics =>
      metricKeys.map(metricInfo).toList(growable: false);

  static MetricDisplayInfo metricInfo(String? metricKey) {
    final normalized = metricKey?.trim().toLowerCase() ?? '';
    return _metrics[normalized] ?? _metrics['moisture']!;
  }

  static ThresholdLegendInfo thresholdLegend(String? metricKey) {
    return metricInfo(metricKey).legend;
  }

  // --- 6. Thời gian, đếm ngược, bản đồ trống, ngoại lai & độ phủ ---

  static String formatRemainingCountdown(
    int collected,
    int batchSize,
    int sampleIntervalMs,
  ) {
    if (batchSize <= 0) return 'Đang hoàn tất kết quả đo…';
    final remaining = (batchSize - collected).clamp(0, batchSize);
    if (remaining <= 0) return 'Đang hoàn tất kết quả đo…';
    final intervalMs = sampleIntervalMs > 0 ? sampleIntervalMs : 1000;
    final sec = ((remaining * intervalMs) / 1000).ceil().clamp(1, 300);
    return 'Đang đo đất… còn khoảng $sec giây';
  }

  static String formatFriendlyTime(DateTime? dt, {DateTime? now}) {
    if (dt == null) return 'Vừa xong';
    final localDt = dt.toLocal();
    final localNow = (now ?? DateTime.now()).toLocal();

    final hh = localDt.hour.toString().padLeft(2, '0');
    final mm = localDt.minute.toString().padLeft(2, '0');

    final dtDay = DateTime.utc(localDt.year, localDt.month, localDt.day);
    final nowDay = DateTime.utc(localNow.year, localNow.month, localNow.day);
    final diffDays = nowDay.difference(dtDay).inDays;

    if (diffDays == 0) return 'Hôm nay, $hh:$mm';
    if (diffDays == 1) return 'Hôm qua, $hh:$mm';

    final dd = localDt.day.toString().padLeft(2, '0');
    final mo = localDt.month.toString().padLeft(2, '0');
    return '$dd/$mo, $hh:$mm';
  }

  static String surveyAreaSubtitle(int sampleCount, double areaM2) {
    final safeCount = sampleCount < 0 ? 0 : sampleCount;
    final String areaTxt;
    if (areaM2.isNaN || areaM2.isInfinite || areaM2 <= 0) {
      areaTxt = '0';
    } else {
      final fixed = areaM2.toStringAsFixed(1);
      areaTxt = fixed.endsWith('.0')
          ? fixed.substring(0, fixed.length - 2)
          : fixed.replaceAll('.', ',');
    }
    return '$safeCount điểm · khoảng $areaTxt m² đã kiểm tra';
  }

  static String? emptyOrFewPointsHint(int sampleCount) {
    if (sampleCount <= 0) {
      return 'Chưa có điểm đo nào. Cắm máy xuống đất rồi bấm «Đo điểm này» để bắt đầu.';
    }
    if (sampleCount == 1 || sampleCount == 2) {
      return 'Đã có $sampleCount điểm. Đo thêm ${3 - sampleCount} điểm ở góc khác để hiện bản đồ màu rộng hơn.';
    }
    return null;
  }

  static String outlierBannerText(int count) {
    final safeCount = count < 0 ? 0 : count;
    return 'Có $safeCount điểm nằm khá xa vườn (hơn 25 m), có thể bị lệch sóng.';
  }

  static String bufferPresetLabel(double bufferM) {
    final val = bufferM.toStringAsFixed(1).replaceAll('.', ',');
    if (bufferM <= 1.7) return '$val m · Gọn';
    if (bufferM <= 2.4) return '$val m · Vừa';
    return '$val m · Rộng';
  }
}
