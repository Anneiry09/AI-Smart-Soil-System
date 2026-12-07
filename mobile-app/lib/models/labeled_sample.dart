class LabeledSample {
  final int id;
  final String recordUuid;
  final String deviceId;
  final String farmOwner;
  final String? zoneName;
  final String? pointLabel;
  final double? latitude;
  final double? longitude;
  final double? gpsAccuracyM;
  final String sampleType;
  final String sampleTypeLabel;
  final String? environmentDetail;
  final double moisture;
  final double temperature;
  final double ec;
  final double ph;
  final double? nitrogen;
  final double? phosphorus;
  final double? potassium;
  final List<String> autoConditionTags;
  final List<String> confirmedConditionTags;
  final String? conditionSummary;
  final String? note;
  final DateTime createdAt;

  LabeledSample({
    required this.id,
    required this.recordUuid,
    required this.deviceId,
    required this.farmOwner,
    this.zoneName,
    this.pointLabel,
    this.latitude,
    this.longitude,
    this.gpsAccuracyM,
    required this.sampleType,
    required this.sampleTypeLabel,
    this.environmentDetail,
    required this.moisture,
    required this.temperature,
    required this.ec,
    required this.ph,
    this.nitrogen,
    this.phosphorus,
    this.potassium,
    required this.autoConditionTags,
    required this.confirmedConditionTags,
    this.conditionSummary,
    this.note,
    required this.createdAt,
  });

  List<String> get displayTags =>
      confirmedConditionTags.isNotEmpty ? confirmedConditionTags : autoConditionTags;

  bool get hasGps => latitude != null && longitude != null;

  factory LabeledSample.fromJson(Map<String, dynamic> json) {
    List<String> parseList(dynamic raw) {
      if (raw is List) {
        return raw.map((e) => e.toString()).where((e) => e.trim().isNotEmpty).toList();
      }
      return [];
    }

    return LabeledSample(
      id: (json['id'] as num?)?.toInt() ?? 0,
      recordUuid: json['record_uuid']?.toString() ?? '',
      deviceId: json['device_id']?.toString() ?? 'ESP32_SOIL_01',
      farmOwner: json['farm_owner']?.toString() ?? '',
      zoneName: json['zone_name']?.toString(),
      pointLabel: json['point_label']?.toString(),
      latitude: (json['latitude'] as num?)?.toDouble(),
      longitude: (json['longitude'] as num?)?.toDouble(),
      gpsAccuracyM: (json['gps_accuracy_m'] as num?)?.toDouble(),
      sampleType: json['sample_type']?.toString() ?? 'field_soil',
      sampleTypeLabel: json['sample_type_label']?.toString() ?? 'Đất vườn thật',
      environmentDetail: json['environment_detail']?.toString(),
      moisture: (json['moisture'] as num?)?.toDouble() ?? 0.0,
      temperature: (json['temperature'] as num?)?.toDouble() ?? 0.0,
      ec: (json['ec'] as num?)?.toDouble() ?? 0.0,
      ph: (json['ph'] as num?)?.toDouble() ?? 7.0,
      nitrogen: (json['nitrogen'] as num?)?.toDouble(),
      phosphorus: (json['phosphorus'] as num?)?.toDouble(),
      potassium: (json['potassium'] as num?)?.toDouble(),
      autoConditionTags: parseList(json['auto_condition_tags']),
      confirmedConditionTags: parseList(json['confirmed_condition_tags']),
      conditionSummary: json['condition_summary']?.toString(),
      note: json['note']?.toString(),
      createdAt: json['created_at'] != null
          ? DateTime.tryParse(json['created_at'].toString())?.toLocal() ?? DateTime.now()
          : DateTime.now(),
    );
  }
}
