class DeviceControlState {
  final String deviceId;
  final bool isMeasuring;
  final String mode; // OFF | CONTINUOUS | SINGLE_BATCH
  final int? targetSampleCount;
  final int collectedInBatch;
  final int batchSize;
  final int sampleIntervalMs;
  final int pollIntervalMs;
  final int controlEpoch;
  final String currentEnvironmentType;
  final String? currentEnvironmentLabel;
  final bool isFieldSoil;
  final bool isOnline;
  final int? activeBatchId;

  const DeviceControlState({
    required this.deviceId,
    required this.isMeasuring,
    required this.mode,
    this.targetSampleCount,
    required this.collectedInBatch,
    required this.batchSize,
    required this.sampleIntervalMs,
    required this.pollIntervalMs,
    required this.controlEpoch,
    this.currentEnvironmentType = 'field_production',
    this.currentEnvironmentLabel,
    this.isFieldSoil = true,
    required this.isOnline,
    this.activeBatchId,
  });

  factory DeviceControlState.fromJson(Map<String, dynamic> json) {
    return DeviceControlState(
      deviceId: (json['device_id'] ?? 'ESP32_SOIL_01').toString(),
      isMeasuring: json['is_measuring'] == true,
      mode: (json['mode'] ?? 'OFF').toString(),
      targetSampleCount: (json['target_sample_count'] as num?)?.toInt(),
      collectedInBatch: (json['collected_in_batch'] as num?)?.toInt() ?? 0,
      batchSize: (json['batch_size'] as num?)?.toInt() ?? 10,
      sampleIntervalMs: (json['sample_interval_ms'] as num?)?.toInt() ?? 5000,
      pollIntervalMs: (json['poll_interval_ms'] as num?)?.toInt() ?? 2000,
      controlEpoch: (json['control_epoch'] as num?)?.toInt() ?? 1,
      currentEnvironmentType: (json['current_environment_type'] ?? 'field_production').toString(),
      currentEnvironmentLabel: json['current_environment_label']?.toString(),
      isFieldSoil: json['is_field_soil'] != false,
      isOnline: json['is_online'] == true,
      activeBatchId: (json['active_batch_id'] as num?)?.toInt(),
    );
  }
}

class RawSoilData {
  final int id;
  final String deviceId;
  final int controlEpoch;
  final double moisture;
  final double temperature;
  final double ec;
  final double ph;
  final double nitrogen;
  final double phosphorus;
  final double potassium;
  final String dataQuality;
  final bool isFieldSoil;
  final String? environmentLabel;
  final int? medianRecordId;
  final DateTime createdAt;

  const RawSoilData({
    required this.id,
    required this.deviceId,
    required this.controlEpoch,
    required this.moisture,
    required this.temperature,
    required this.ec,
    required this.ph,
    required this.nitrogen,
    required this.phosphorus,
    required this.potassium,
    required this.dataQuality,
    this.isFieldSoil = true,
    this.environmentLabel,
    this.medianRecordId,
    required this.createdAt,
  });

  factory RawSoilData.fromJson(Map<String, dynamic> json) {
    DateTime parsedDate = DateTime.now();
    if (json['created_at'] != null) {
      final rawStr = json['created_at'].toString().trim();
      if (rawStr.isNotEmpty) {
        final hasTz = RegExp(r'(Z|[+-]\d{2}:?\d{2})$', caseSensitive: false).hasMatch(rawStr);
        final cleanStr = hasTz ? rawStr : '${rawStr}Z';
        parsedDate = DateTime.tryParse(cleanStr)?.toLocal() ?? DateTime.now();
      }
    }
    return RawSoilData(
      id: (json['id'] as num).toInt(),
      deviceId: (json['device_id'] ?? 'ESP32_SOIL_01').toString(),
      controlEpoch: (json['control_epoch'] as num?)?.toInt() ?? 1,
      moisture: (json['moisture'] as num?)?.toDouble() ?? 0.0,
      temperature: (json['temperature'] as num?)?.toDouble() ?? 0.0,
      ec: (json['ec'] as num?)?.toDouble() ?? 0.0,
      ph: (json['ph'] as num?)?.toDouble() ?? 0.0,
      nitrogen: (json['nitrogen'] as num?)?.toDouble() ?? 0.0,
      phosphorus: (json['phosphorus'] as num?)?.toDouble() ?? 0.0,
      potassium: (json['potassium'] as num?)?.toDouble() ?? 0.0,
      dataQuality: (json['data_quality'] ?? 'VALID').toString(),
      isFieldSoil: json['is_field_soil'] != false,
      environmentLabel: json['environment_label']?.toString(),
      medianRecordId: (json['median_record_id'] as num?)?.toInt(),
      createdAt: parsedDate,
    );
  }
}
