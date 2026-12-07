import 'package:latlong2/latlong.dart';

class GeoSoilPoint {
  final int id;
  final String deviceId;
  final String farmOwner;
  final String zoneName;
  final String pointLabel;
  final double latitude;
  final double longitude;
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
  final List<String> tags;
  final String conditionSummary;
  final String? note;
  final int severityScore;
  final String severityLevel;
  final DateTime? createdAt;

  GeoSoilPoint({
    required this.id,
    required this.deviceId,
    required this.farmOwner,
    required this.zoneName,
    required this.pointLabel,
    required this.latitude,
    required this.longitude,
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
    required this.tags,
    required this.conditionSummary,
    this.note,
    required this.severityScore,
    required this.severityLevel,
    this.createdAt,
  });

  LatLng get latLng => LatLng(latitude, longitude);

  factory GeoSoilPoint.fromJson(Map<String, dynamic> json) {
    final rawTags = json['tags'];
    final tagsList = rawTags is List
        ? rawTags.map((e) => e.toString()).where((e) => e.trim().isNotEmpty).toList()
        : <String>[];

    return GeoSoilPoint(
      id: (json['id'] as num?)?.toInt() ?? 0,
      deviceId: json['device_id']?.toString() ?? 'ESP32_SOIL_01',
      farmOwner: json['farm_owner']?.toString() ?? '',
      zoneName: json['zone_name']?.toString() ?? '',
      pointLabel: json['point_label']?.toString() ?? 'Điểm đo',
      latitude: (json['latitude'] as num?)?.toDouble() ?? 0.0,
      longitude: (json['longitude'] as num?)?.toDouble() ?? 0.0,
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
      tags: tagsList,
      conditionSummary: json['condition_summary']?.toString() ?? '',
      note: json['note']?.toString(),
      severityScore: (json['severity_score'] as num?)?.toInt() ?? 0,
      severityLevel: json['severity_level']?.toString() ?? 'optimal',
      createdAt: json['created_at'] != null
          ? DateTime.tryParse(json['created_at'].toString())?.toLocal()
          : null,
    );
  }
}

class SoilZoneMapData {
  final String zoneName;
  final int pointCount;
  final bool hasPolygon;
  final double areaM2;
  final LatLng centroid;
  final List<LatLng> boundaryPolygon;
  final String healthStatus;
  final GeoSoilPoint? hotspotPoint;
  final double? avgPh;
  final double? avgEc;
  final double? avgMoisture;
  final double? avgTemperature;
  final List<GeoSoilPoint> points;

  SoilZoneMapData({
    required this.zoneName,
    required this.pointCount,
    required this.hasPolygon,
    required this.areaM2,
    required this.centroid,
    required this.boundaryPolygon,
    required this.healthStatus,
    this.hotspotPoint,
    this.avgPh,
    this.avgEc,
    this.avgMoisture,
    this.avgTemperature,
    required this.points,
  });

  factory SoilZoneMapData.fromJson(Map<String, dynamic> json) {
    final c = json['centroid'] as List? ?? [10.9465, 107.0185];
    final polyRaw = json['boundary_polygon'] as List? ?? [];
    final poly = polyRaw
        .whereType<List>()
        .where((p) => p.length >= 2)
        .map((p) => LatLng((p[0] as num).toDouble(), (p[1] as num).toDouble()))
        .toList();

    final ptsRaw = json['points'] as List? ?? [];
    final pts = ptsRaw
        .whereType<Map<String, dynamic>>()
        .map(GeoSoilPoint.fromJson)
        .toList();

    final avg = json['avg_metrics'] as Map<String, dynamic>? ?? {};
    final hotspotRaw = json['hotspot_point'];

    return SoilZoneMapData(
      zoneName: json['zone_name']?.toString() ?? 'Khu vực đo',
      pointCount: (json['point_count'] as num?)?.toInt() ?? pts.length,
      hasPolygon: json['has_polygon'] == true,
      areaM2: (json['area_m2'] as num?)?.toDouble() ?? 0.0,
      centroid: LatLng(
        (c.isNotEmpty ? (c[0] as num).toDouble() : 10.9465),
        (c.length > 1 ? (c[1] as num).toDouble() : 107.0185),
      ),
      boundaryPolygon: poly,
      healthStatus: json['health_status']?.toString() ?? 'Đất đồng đều & tốt',
      hotspotPoint: hotspotRaw is Map<String, dynamic>
          ? GeoSoilPoint.fromJson(hotspotRaw)
          : null,
      avgPh: (avg['ph'] as num?)?.toDouble(),
      avgEc: (avg['ec'] as num?)?.toDouble(),
      avgMoisture: (avg['moisture'] as num?)?.toDouble(),
      avgTemperature: (avg['temperature'] as num?)?.toDouble(),
      points: pts,
    );
  }
}
