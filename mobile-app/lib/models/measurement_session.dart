class MeasurementSession {
  final int id;
  final String deviceId;
  final String sessionName;
  final String environmentType;
  final bool isFieldSoil;
  final bool isActive;
  final DateTime startedAt;
  final DateTime? endedAt;

  MeasurementSession({
    required this.id,
    required this.deviceId,
    required this.sessionName,
    required this.environmentType,
    this.isFieldSoil = true,
    required this.isActive,
    required this.startedAt,
    this.endedAt,
  });

  factory MeasurementSession.fromJson(Map<String, dynamic> json) {
    DateTime parseUtc(dynamic val) {
      if (val == null) return DateTime.now();
      final s = val.toString().trim();
      if (s.isEmpty) return DateTime.now();
      final hasTz = RegExp(r'(Z|[+-]\d{2}:?\d{2})$', caseSensitive: false).hasMatch(s);
      return DateTime.tryParse(hasTz ? s : '${s}Z')?.toLocal() ?? DateTime.now();
    }

    return MeasurementSession(
      id: (json['id'] as num).toInt(),
      deviceId: json['device_id']?.toString() ?? 'ESP32_SOIL_01',
      sessionName: json['session_name']?.toString() ?? '',
      environmentType: json['environment_type']?.toString() ?? 'field_production',
      isFieldSoil: json['is_field_soil'] != false,
      isActive: json['is_active'] == true,
      startedAt: parseUtc(json['started_at']),
      endedAt: json['ended_at'] != null ? parseUtc(json['ended_at']) : null,
    );
  }
}
