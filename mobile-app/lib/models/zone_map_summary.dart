import 'package:latlong2/latlong.dart';
import '../utils/crop_catalog.dart';
import 'crop_season.dart';
import 'survey_map.dart';

class GpsSample {
  final double latitude;
  final double longitude;
  final double accuracyM;

  const GpsSample({
    required this.latitude,
    required this.longitude,
    required this.accuracyM,
  });
}

class GpsMedianResult {
  final double latitude;
  final double longitude;
  final double medianAccuracyM;
  final int usedSamples;

  const GpsMedianResult({
    required this.latitude,
    required this.longitude,
    required this.medianAccuracyM,
    required this.usedSamples,
  });
}

double _median(List<double> values) {
  final sorted = List<double>.from(values)..sort();
  final mid = sorted.length ~/ 2;
  if (sorted.length.isOdd) {
    return sorted[mid];
  }
  return (sorted[mid - 1] + sorted[mid]) / 2.0;
}

/// Lọc các mẫu GPS có sai số <= maxAccuracyM (mặc định 10m),
/// lấy tối đa 10 mẫu gần nhất và tính trung vị để chống nhảy tọa độ.
GpsMedianResult? computeMedianGps(
  List<GpsSample> samples, {
  double maxAccuracyM = 10.0,
  int maxSamples = 10,
}) {
  final valid = samples.where((s) => s.accuracyM <= maxAccuracyM).toList();
  if (valid.isEmpty) return null;

  final recent = valid.length > maxSamples
      ? valid.sublist(valid.length - maxSamples)
      : valid;

  return GpsMedianResult(
    latitude: _median(recent.map((e) => e.latitude).toList()),
    longitude: _median(recent.map((e) => e.longitude).toList()),
    medianAccuracyM: _median(recent.map((e) => e.accuracyM).toList()),
    usedSamples: recent.length,
  );
}

class FarmZoneItem {
  final int id;
  final int farmId;
  final String farmName;
  final String name;
  final String? cropType;
  final String? soilType;
  final double? areaM2;
  final Map<String, dynamic>? boundaryGeojson;
  final CropSeasonSummary? activeSeason;

  const FarmZoneItem({
    required this.id,
    required this.farmId,
    required this.farmName,
    required this.name,
    this.cropType,
    this.soilType,
    this.areaM2,
    this.boundaryGeojson,
    this.activeSeason,
  });

  String get displayLabel => '$farmName — $name (#$id)';

  String get cropLabelVi => CropCatalog.shortLabel(cropType);

  String get pillLabel {
    final stageShort = activeSeason?.currentStageShortVi;
    if (stageShort != null && stageShort.isNotEmpty) {
      return '$name · $cropLabelVi · $stageShort';
    }
    return '$name · $cropLabelVi';
  }

  List<LatLng> get boundaryPoints {
    final polygons = parseGeoJsonPolygons(boundaryGeojson);
    return polygons.isNotEmpty ? polygons.first : const [];
  }

  factory FarmZoneItem.fromJson(Map<String, dynamic> json) {
    final farmId = (json['farm_id'] as num).toInt();
    final rawBoundary = json['boundary_geojson'];
    final rawCrop = json['crop_type']?.toString().trim();
    final rawSoil = json['soil_type']?.toString().trim();
    final rawSeason = json['active_season'];
    return FarmZoneItem(
      id: (json['id'] as num).toInt(),
      farmId: farmId,
      farmName: (json['farm_name'] ?? 'Vườn #$farmId').toString(),
      name: (json['name'] ?? 'Lô #${json['id']}').toString(),
      cropType: (rawCrop != null && rawCrop.isNotEmpty) ? rawCrop : null,
      soilType: (rawSoil != null && rawSoil.isNotEmpty) ? rawSoil : null,
      areaM2: (json['area_m2'] as num?)?.toDouble(),
      boundaryGeojson: rawBoundary is Map
          ? Map<String, dynamic>.from(rawBoundary)
          : null,
      activeSeason: rawSeason is Map
          ? CropSeasonSummary.fromJson(Map<String, dynamic>.from(rawSeason))
          : null,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'farm_id': farmId,
        'farm_name': farmName,
        'name': name,
        if (cropType != null) 'crop_type': cropType,
        if (soilType != null) 'soil_type': soilType,
        if (areaM2 != null) 'area_m2': areaM2,
        if (boundaryGeojson != null) 'boundary_geojson': boundaryGeojson,
        if (activeSeason != null) 'active_season': activeSeason!.toJson(),
      };
}

class ZoneMapPoint {
  final int recordId;
  final String deviceId;
  final String mode;
  final String? pointLabel;
  final double latitude;
  final double longitude;
  final double? gpsAccuracyM;
  final int sampleCount;
  final double moisture;
  final double temperature;
  final double ec;
  final double ph;
  final double nitrogen;
  final double phosphorus;
  final double potassium;
  final DateTime? measuredAt;
  final double? healthScore;
  final String? soilProfile;
  final String? riskLevel;

  const ZoneMapPoint({
    required this.recordId,
    required this.deviceId,
    required this.mode,
    this.pointLabel,
    required this.latitude,
    required this.longitude,
    this.gpsAccuracyM,
    required this.sampleCount,
    required this.moisture,
    required this.temperature,
    required this.ec,
    required this.ph,
    required this.nitrogen,
    required this.phosphorus,
    required this.potassium,
    this.measuredAt,
    this.healthScore,
    this.soilProfile,
    this.riskLevel,
  });

  static DateTime? _parseUtcToLocal(dynamic raw) {
    if (raw == null) return null;
    final text = raw.toString().trim();
    if (text.isEmpty) return null;
    final hasTz = RegExp(r'(Z|[+-]\d{2}:?\d{2})$', caseSensitive: false).hasMatch(text);
    return DateTime.tryParse(hasTz ? text : '${text}Z')?.toLocal();
  }

  factory ZoneMapPoint.fromJson(Map<String, dynamic> json) {
    final ai = json['ai_evaluation'] is Map
        ? Map<String, dynamic>.from(json['ai_evaluation'])
        : null;
    final rawTime = json['measured_at'] ?? json['located_at'] ?? json['created_at'];
    final modeValue = json['mode'] ??
        json['location_source'] ??
        (json['is_pinned_point'] == true ? 'PORTABLE' : 'FIXED');
    return ZoneMapPoint(
      recordId: ((json['record_id'] ?? json['id']) as num?)?.toInt() ?? 0,
      deviceId: (json['device_id'] ?? '').toString(),
      mode: modeValue.toString(),
      pointLabel: json['point_label']?.toString(),
      latitude: (json['latitude'] as num).toDouble(),
      longitude: (json['longitude'] as num).toDouble(),
      gpsAccuracyM: (json['gps_accuracy_m'] as num?)?.toDouble(),
      sampleCount: (json['sample_count'] as num?)?.toInt() ?? 1,
      moisture: (json['moisture'] as num?)?.toDouble() ?? 0.0,
      temperature: (json['temperature'] as num?)?.toDouble() ?? 0.0,
      ec: (json['ec'] as num?)?.toDouble() ?? 0.0,
      ph: (json['ph'] as num?)?.toDouble() ?? 0.0,
      nitrogen: (json['nitrogen'] as num?)?.toDouble() ?? 0.0,
      phosphorus: (json['phosphorus'] as num?)?.toDouble() ?? 0.0,
      potassium: (json['potassium'] as num?)?.toDouble() ?? 0.0,
      measuredAt: _parseUtcToLocal(rawTime),
      healthScore: (ai?['health_score'] as num?)?.toDouble(),
      soilProfile: (ai?['soil_profile'] ?? ai?['soil_profile_code'])?.toString(),
      riskLevel: ai?['risk_level']?.toString(),
    );
  }
}

class ZoneMapSummary {
  final int zoneId;
  final String zoneName;
  final double? areaM2;
  final int pointCount;
  final String boundarySource;
  final bool boundaryLocked;
  final List<LatLng> boundaryPoints;
  final List<ZoneMapPoint> points;

  const ZoneMapSummary({
    required this.zoneId,
    required this.zoneName,
    this.areaM2,
    required this.pointCount,
    this.boundarySource = 'auto',
    this.boundaryLocked = false,
    required this.boundaryPoints,
    required this.points,
  });

  factory ZoneMapSummary.fromJson(Map<String, dynamic> json) {
    final boundary = <LatLng>[];
    final geo = json['boundary_geojson'];
    if (geo is Map && geo['type'] == 'Polygon' && geo['coordinates'] is List) {
      final coords = geo['coordinates'] as List;
      if (coords.isNotEmpty && coords.first is List) {
        for (final pt in (coords.first as List)) {
          if (pt is List && pt.length >= 2) {
            final lon = (pt[0] as num).toDouble();
            final lat = (pt[1] as num).toDouble();
            boundary.add(LatLng(lat, lon));
          }
        }
      }
    }

    final rawPoints = (json['points'] as List<dynamic>?) ?? const [];
    final parsedPoints = rawPoints
        .map((e) => ZoneMapPoint.fromJson(Map<String, dynamic>.from(e)))
        .toList();

    return ZoneMapSummary(
      zoneId: (json['zone_id'] as num).toInt(),
      zoneName: (json['zone_name'] ?? 'Khu đất').toString(),
      areaM2: (json['area_m2'] as num?)?.toDouble(),
      pointCount: (json['point_count'] as num?)?.toInt() ?? parsedPoints.length,
      boundarySource: (json['boundary_source'] ?? 'auto').toString(),
      boundaryLocked: json['boundary_locked'] == true,
      boundaryPoints: boundary,
      points: parsedPoints,
    );
  }
}
