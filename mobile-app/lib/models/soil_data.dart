import 'package:flutter/material.dart';
import '../theme/app_theme.dart';

class SoilData {
  final int? id;
  final int? zoneId;
  final String deviceId;
  final double moisture;
  final double temperature;
  final double ec;
  final double ph;
  final double nitrogen;
  final double phosphorus;
  final double potassium;
  final int sampleCount;
  final int? rawStartId;
  final int? rawEndId;
  final String? environmentLabel;
  final String? dataQuality;
  final bool isFieldSoil;
  final DateTime createdAt;

  SoilData({
    this.id,
    this.zoneId,
    required this.deviceId,
    required this.moisture,
    required this.temperature,
    required this.ec,
    required this.ph,
    required this.nitrogen,
    required this.phosphorus,
    required this.potassium,
    this.sampleCount = 1,
    this.rawStartId,
    this.rawEndId,
    this.environmentLabel,
    this.dataQuality,
    this.isFieldSoil = true,
    required this.createdAt,
  });

  factory SoilData.fromJson(Map<String, dynamic> json) {
    DateTime parsedDate = DateTime.now();
    if (json['created_at'] != null) {
      final rawStr = json['created_at'].toString().trim();
      if (rawStr.isNotEmpty) {
        final hasTz = RegExp(r'(Z|[+-]\d{2}:?\d{2})$', caseSensitive: false).hasMatch(rawStr);
        final cleanStr = hasTz ? rawStr : '${rawStr}Z';
        parsedDate = DateTime.tryParse(cleanStr)?.toLocal() ?? DateTime.now();
      }
    }

    return SoilData(
      id: (json['id'] as num?)?.toInt(),
      zoneId: (json['zone_id'] as num?)?.toInt(),
      deviceId: (json['device_id'] ?? '').toString(),
      moisture: (json['moisture'] as num?)?.toDouble() ?? 0.0,
      temperature: (json['temperature'] as num?)?.toDouble() ?? 0.0,
      ec: (json['ec'] as num?)?.toDouble() ?? 0.0,
      ph: (json['ph'] as num?)?.toDouble() ?? 0.0,
      nitrogen: (json['nitrogen'] as num?)?.toDouble() ?? 0.0,
      phosphorus: (json['phosphorus'] as num?)?.toDouble() ?? 0.0,
      potassium: (json['potassium'] as num?)?.toDouble() ?? 0.0,
      sampleCount: (json['sample_count'] as num?)?.toInt() ?? 1,
      rawStartId: (json['raw_start_id'] as num?)?.toInt(),
      rawEndId: (json['raw_end_id'] as num?)?.toInt(),
      environmentLabel: json['environment_label']?.toString(),
      dataQuality: json['data_quality']?.toString(),
      isFieldSoil: json['is_field_soil'] != false,
      createdAt: parsedDate,
    );
  }

  // Phát hiện lỗi cảm biến cực trị
  bool get isFault => temperature <= -35 || ec >= 19999 || (moisture >= 99 && ph >= 13.9);

  // Kiểm tra thiết bị có đang hoạt động trong vòng 30 giây không
  bool get isOnline => DateTime.now().difference(createdAt).inSeconds < 30;

  // --- ĐÁNH GIÁ NÔNG HỌC & MÀU SẮC NGỮ NGHĨA DAYLIGHT BOTANICAL ---

  String get phStatus {
    if (ph < 5.0) return 'Đất chua nặng';
    if (ph < 6.0) return 'Hơi chua';
    if (ph <= 7.2) return 'Lý tưởng';
    return 'Đất kiềm';
  }

  StatusTone get phTone {
    if (ph < 5.0) return StatusTone.danger;
    if (ph < 6.0) return StatusTone.warning;
    if (ph <= 7.2) return StatusTone.optimal;
    return StatusTone.warning;
  }

  Color get phColor => StatusPalette.of(phTone).ink;

  String get ecStatus {
    if (ec < 300) return 'Nghèo khoáng';
    if (ec <= 1500) return 'Độ phì tốt';
    if (ec <= 2500) return 'EC cao';
    return 'Quá mặn';
  }

  StatusTone get ecTone {
    if (ec < 300) return StatusTone.warning;
    if (ec <= 1500) return StatusTone.optimal;
    if (ec <= 2500) return StatusTone.warning;
    return StatusTone.danger;
  }

  Color get ecColor => StatusPalette.of(ecTone).ink;

  String get moistureStatus {
    if (moisture < 30) return 'Đất khô';
    if (moisture <= 75) return 'Lý tưởng';
    return 'Ẩm cao';
  }

  StatusTone get moistureTone {
    if (moisture < 30) return StatusTone.danger;
    if (moisture <= 75) return StatusTone.optimal;
    return StatusTone.warning;
  }

  Color get moistureColor => StatusPalette.of(moistureTone).ink;

  String get tempStatus {
    if (temperature < 20) return 'Hơi lạnh';
    if (temperature <= 32) return 'Tối ưu';
    return 'Nóng rễ';
  }

  StatusTone get tempTone {
    if (temperature < 20) return StatusTone.warning;
    if (temperature <= 32) return StatusTone.optimal;
    return StatusTone.danger;
  }

  Color get tempColor => StatusPalette.of(tempTone).ink;
}
