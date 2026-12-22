import 'auth_models.dart';
import 'soil_data.dart';
import 'survey_map.dart';
import 'zone_map_summary.dart';

DateTime _parseUtcDateTime(dynamic raw, {DateTime? fallback}) {
  if (raw != null) {
    final text = raw.toString().trim();
    if (text.isNotEmpty) {
      final hasTz = RegExp(
        r'(Z|[+-]\d{2}:?\d{2})$',
        caseSensitive: false,
      ).hasMatch(text);
      final parsed = DateTime.tryParse(hasTz ? text : '${text}Z');
      if (parsed != null) return parsed.toUtc();
    }
  }
  return (fallback ?? DateTime.now()).toUtc();
}

enum OfflineBatchStatus {
  pending('PENDING'),
  syncing('SYNCING'),
  synced('SYNCED'),
  rejectedOwnership('REJECTED_OWNERSHIP'),
  failed('FAILED');

  final String wireValue;

  const OfflineBatchStatus(this.wireValue);

  static OfflineBatchStatus fromWireValue(String? raw) {
    final normalized = (raw ?? '').trim().toUpperCase();
    for (final value in OfflineBatchStatus.values) {
      if (value.wireValue == normalized) return value;
    }
    return OfflineBatchStatus.pending;
  }
}

class OfflineRawSample {
  final double moisture;
  final double temperature;
  final double ec;
  final double ph;
  final double? nitrogen;
  final double? phosphorus;
  final double? potassium;
  final DateTime capturedAtUtc;

  const OfflineRawSample({
    required this.moisture,
    required this.temperature,
    required this.ec,
    required this.ph,
    this.nitrogen,
    this.phosphorus,
    this.potassium,
    required this.capturedAtUtc,
  });

  factory OfflineRawSample.fromJson(Map<String, dynamic> json) {
    return OfflineRawSample(
      moisture: (json['moisture'] as num).toDouble(),
      temperature: (json['temperature'] as num).toDouble(),
      ec: (json['ec'] as num).toDouble(),
      ph: (json['ph'] as num).toDouble(),
      nitrogen: (json['nitrogen'] as num?)?.toDouble(),
      phosphorus: (json['phosphorus'] as num?)?.toDouble(),
      potassium: (json['potassium'] as num?)?.toDouble(),
      capturedAtUtc: _parseUtcDateTime(
        json['captured_at'] ?? json['captured_at_utc'],
      ),
    );
  }

  Map<String, dynamic> toJson() => {
    'moisture': moisture,
    'temperature': temperature,
    'ec': ec,
    'ph': ph,
    'nitrogen': nitrogen,
    'phosphorus': phosphorus,
    'potassium': potassium,
    'captured_at': capturedAtUtc.toUtc().toIso8601String(),
  };

  /// Khớp 100% với Backend Pydantic schema `OfflineRawSampleItem`.
  Map<String, dynamic> toSyncJson() => {
    'moisture': moisture,
    'temperature': temperature,
    'ec': ec,
    'ph': ph,
    'nitrogen': nitrogen,
    'phosphorus': phosphorus,
    'potassium': potassium,
    'captured_at': capturedAtUtc.toUtc().toIso8601String(),
  };
}

class OfflineBatchRecord {
  final String clientBatchUuid;
  final int userId;
  final String deviceId;
  final int? farmId;
  final int? zoneId;
  final DateTime measuredAtUtc;
  final double? lat;
  final double? lon;
  final double? accuracyM;
  final String? coordSource; // 'gps_filtered' | 'manual_pin'
  final String? pointLabel;
  final String? environmentLabel;
  final List<OfflineRawSample> rawSamples;
  final Map<String, double?> calibratedPreview;
  final OfflineBatchStatus status;
  final int retryCount;
  final String? lastError;
  final int? serverBatchId;
  final int? serverTelemetryId;
  final DateTime createdAtUtc;
  final DateTime updatedAtUtc;

  const OfflineBatchRecord({
    required this.clientBatchUuid,
    required this.userId,
    required this.deviceId,
    this.farmId,
    this.zoneId,
    required this.measuredAtUtc,
    this.lat,
    this.lon,
    this.accuracyM,
    this.coordSource,
    this.pointLabel,
    this.environmentLabel,
    required this.rawSamples,
    required this.calibratedPreview,
    required this.status,
    this.retryCount = 0,
    this.lastError,
    this.serverBatchId,
    this.serverTelemetryId,
    required this.createdAtUtc,
    required this.updatedAtUtc,
  });

  OfflineBatchRecord copyWith({
    String? clientBatchUuid,
    int? userId,
    String? deviceId,
    int? farmId,
    int? zoneId,
    DateTime? measuredAtUtc,
    double? lat,
    double? lon,
    double? accuracyM,
    String? coordSource,
    String? pointLabel,
    String? environmentLabel,
    List<OfflineRawSample>? rawSamples,
    Map<String, double?>? calibratedPreview,
    OfflineBatchStatus? status,
    int? retryCount,
    String? lastError,
    bool clearLastError = false,
    int? serverBatchId,
    int? serverTelemetryId,
    DateTime? createdAtUtc,
    DateTime? updatedAtUtc,
  }) {
    return OfflineBatchRecord(
      clientBatchUuid: clientBatchUuid ?? this.clientBatchUuid,
      userId: userId ?? this.userId,
      deviceId: deviceId ?? this.deviceId,
      farmId: farmId ?? this.farmId,
      zoneId: zoneId ?? this.zoneId,
      measuredAtUtc: measuredAtUtc ?? this.measuredAtUtc,
      lat: lat ?? this.lat,
      lon: lon ?? this.lon,
      accuracyM: accuracyM ?? this.accuracyM,
      coordSource: coordSource ?? this.coordSource,
      pointLabel: pointLabel ?? this.pointLabel,
      environmentLabel: environmentLabel ?? this.environmentLabel,
      rawSamples: rawSamples ?? this.rawSamples,
      calibratedPreview: calibratedPreview ?? this.calibratedPreview,
      status: status ?? this.status,
      retryCount: retryCount ?? this.retryCount,
      lastError: clearLastError ? null : (lastError ?? this.lastError),
      serverBatchId: serverBatchId ?? this.serverBatchId,
      serverTelemetryId: serverTelemetryId ?? this.serverTelemetryId,
      createdAtUtc: createdAtUtc ?? this.createdAtUtc,
      updatedAtUtc: updatedAtUtc ?? this.updatedAtUtc,
    );
  }

  factory OfflineBatchRecord.fromJson(Map<String, dynamic> json) {
    final rawList = (json['raw_samples'] as List<dynamic>?) ?? const [];
    final samples = rawList
        .whereType<Map>()
        .map((e) => OfflineRawSample.fromJson(Map<String, dynamic>.from(e)))
        .toList();

    final preview = <String, double?>{};
    final rawPreview = json['calibrated_preview'];
    if (rawPreview is Map) {
      rawPreview.forEach((k, v) {
        preview[k.toString()] = (v as num?)?.toDouble();
      });
    }

    final measuredAt = _parseUtcDateTime(json['measured_at']);
    return OfflineBatchRecord(
      clientBatchUuid: (json['client_batch_uuid'] ?? '').toString(),
      userId: (json['user_id'] as num).toInt(),
      deviceId: (json['device_id'] ?? '').toString(),
      farmId: (json['farm_id'] as num?)?.toInt(),
      zoneId: (json['zone_id'] as num?)?.toInt(),
      measuredAtUtc: measuredAt,
      lat: (json['lat'] as num?)?.toDouble(),
      lon: (json['lon'] as num?)?.toDouble(),
      accuracyM: (json['accuracy_m'] as num?)?.toDouble(),
      coordSource: json['coord_source']?.toString(),
      pointLabel: json['point_label']?.toString(),
      environmentLabel: json['environment_label']?.toString(),
      rawSamples: samples,
      calibratedPreview: preview,
      status: OfflineBatchStatus.fromWireValue(json['status']?.toString()),
      retryCount: (json['retry_count'] as num?)?.toInt() ?? 0,
      lastError: json['last_error']?.toString(),
      serverBatchId: (json['server_batch_id'] as num?)?.toInt(),
      serverTelemetryId: (json['server_telemetry_id'] as num?)?.toInt(),
      createdAtUtc: _parseUtcDateTime(json['created_at'], fallback: measuredAt),
      updatedAtUtc: _parseUtcDateTime(json['updated_at'], fallback: measuredAt),
    );
  }

  Map<String, dynamic> toJson() => {
    'client_batch_uuid': clientBatchUuid,
    'user_id': userId,
    'device_id': deviceId,
    'farm_id': farmId,
    'zone_id': zoneId,
    'measured_at': measuredAtUtc.toUtc().toIso8601String(),
    'lat': lat,
    'lon': lon,
    'accuracy_m': accuracyM,
    'coord_source': coordSource,
    'point_label': pointLabel,
    'environment_label': environmentLabel,
    'raw_samples': rawSamples.map((s) => s.toJson()).toList(),
    'calibrated_preview': calibratedPreview,
    'status': status.wireValue,
    'retry_count': retryCount,
    'last_error': lastError,
    'server_batch_id': serverBatchId,
    'server_telemetry_id': serverTelemetryId,
    'created_at': createdAtUtc.toUtc().toIso8601String(),
    'updated_at': updatedAtUtc.toUtc().toIso8601String(),
  };

  /// Khớp 100% các trường yêu cầu bởi Backend Pydantic `OfflineBatchSyncItem`.
  Map<String, dynamic> toSyncPayloadJson() => {
    'client_batch_uuid': clientBatchUuid,
    'device_id': deviceId,
    'farm_id': farmId,
    'zone_id': zoneId,
    'measured_at': measuredAtUtc.toUtc().toIso8601String(),
    'latitude': lat,
    'longitude': lon,
    'accuracy_m': accuracyM,
    'coord_source': coordSource,
    'point_label': pointLabel,
    'environment_label': environmentLabel,
    'raw_samples': rawSamples.map((s) => s.toSyncJson()).toList(),
  };
}

Map<String, dynamic> _surveyPointToJson(SurveyPointData pt) => {
  'batch_id': pt.batchId,
  'telemetry_record_id': pt.telemetryRecordId,
  'lat': pt.lat,
  'lon': pt.lon,
  'accuracy_m': pt.accuracyM,
  'coord_source': pt.coordSource,
  if (pt.measuredAt != null)
    'measured_at': pt.measuredAt!.toUtc().toIso8601String(),
  'environment_label': pt.environmentLabel,
  'point_label': pt.pointLabel,
  'metrics': pt.metrics,
  'ai_summary': pt.aiSummary,
  'data_quality': pt.dataQuality,
  'is_outlier': pt.isOutlier,
  'excluded_low_accuracy': pt.excludedLowAccuracy,
};

Map<String, dynamic> _soilDataToJson(SoilData data) => {
  'id': data.id,
  'device_id': data.deviceId,
  'moisture': data.moisture,
  'temperature': data.temperature,
  'ec': data.ec,
  'ph': data.ph,
  'nitrogen': data.nitrogen,
  'phosphorus': data.phosphorus,
  'potassium': data.potassium,
  'sample_count': data.sampleCount,
  'raw_start_id': data.rawStartId,
  'raw_end_id': data.rawEndId,
  'environment_label': data.environmentLabel,
  'data_quality': data.dataQuality,
  'is_field_soil': data.isFieldSoil,
  'created_at': data.createdAt.toUtc().toIso8601String(),
};

class OfflineUserCache {
  final int userId;
  final List<OwnedDevice> ownedDevices;
  final List<FarmZoneItem> zones;
  final List<SurveyPointData> cachedSurveyPoints;
  final SoilData? latestSoilData;
  final DateTime cachedAtUtc;

  const OfflineUserCache({
    required this.userId,
    required this.ownedDevices,
    required this.zones,
    this.cachedSurveyPoints = const [],
    this.latestSoilData,
    required this.cachedAtUtc,
  });

  factory OfflineUserCache.fromJson(Map<String, dynamic> json) {
    final rawDevices = (json['owned_devices'] as List<dynamic>?) ?? const [];
    final rawZones = (json['zones'] as List<dynamic>?) ?? const [];
    final rawPoints =
        (json['cached_survey_points'] as List<dynamic>?) ?? const [];
    final rawLatest = json['latest_soil_data'];

    return OfflineUserCache(
      userId: (json['user_id'] as num).toInt(),
      ownedDevices: rawDevices
          .whereType<Map>()
          .map((e) => OwnedDevice.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      zones: rawZones
          .whereType<Map>()
          .map((e) => FarmZoneItem.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      cachedSurveyPoints: rawPoints
          .whereType<Map>()
          .map((e) => SurveyPointData.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      latestSoilData: rawLatest is Map
          ? SoilData.fromJson(Map<String, dynamic>.from(rawLatest))
          : null,
      cachedAtUtc: _parseUtcDateTime(json['cached_at']),
    );
  }

  Map<String, dynamic> toJson() => {
    'user_id': userId,
    'owned_devices': ownedDevices.map((d) => d.toJson()).toList(),
    'zones': zones.map((z) => z.toJson()).toList(),
    'cached_survey_points': cachedSurveyPoints
        .map(_surveyPointToJson)
        .toList(),
    'latest_soil_data': latestSoilData != null
        ? _soilDataToJson(latestSoilData!)
        : null,
    'cached_at': cachedAtUtc.toUtc().toIso8601String(),
  };
}
