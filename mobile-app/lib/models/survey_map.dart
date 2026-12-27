import 'package:latlong2/latlong.dart';

DateTime? _parseUtcDateTime(dynamic raw) {
  if (raw == null) return null;
  final text = raw.toString().trim();
  if (text.isEmpty) return null;
  final hasTz = RegExp(r'(Z|[+-]\d{2}:?\d{2})$', caseSensitive: false).hasMatch(text);
  return DateTime.tryParse(hasTz ? text : '${text}Z')?.toLocal();
}

List<LatLng> _parseRingCoords(dynamic rawRing) {
  if (rawRing is! List) return const [];
  final out = <LatLng>[];
  for (final pt in rawRing) {
    if (pt is List && pt.length >= 2) {
      final lon = (pt[0] as num?)?.toDouble();
      final lat = (pt[1] as num?)?.toDouble();
      if (lat != null && lon != null && lat.isFinite && lon.isFinite) {
        out.add(LatLng(lat, lon));
      }
    }
  }
  return out;
}

/// Parse GeoJSON `Polygon` hoặc `MultiPolygon` thành danh sách các vòng bao ngoài (`List<List<LatLng>>`).
List<List<LatLng>> parseGeoJsonPolygons(dynamic geometryJson) {
  if (geometryJson is! Map) return const [];
  final type = geometryJson['type']?.toString();
  final coords = geometryJson['coordinates'];
  if (coords is! List) return const [];

  if (type == 'Polygon') {
    if (coords.isEmpty) return const [];
    final ring = _parseRingCoords(coords.first);
    return ring.length >= 3 ? [ring] : const [];
  }

  if (type == 'MultiPolygon') {
    final result = <List<LatLng>>[];
    for (final poly in coords) {
      if (poly is List && poly.isNotEmpty) {
        final ring = _parseRingCoords(poly.first);
        if (ring.length >= 3) {
          result.add(ring);
        }
      }
    }
    return result;
  }

  return const [];
}

/// Kiểm tra điểm có nằm trong đa giác kín (thuật toán ray-casting) để hỗ trợ chạm ô Voronoi.
bool isPointInPolygon(LatLng point, List<LatLng> ring) {
  if (ring.length < 3) return false;
  bool inside = false;
  final double px = point.longitude;
  final double py = point.latitude;

  for (int i = 0, j = ring.length - 1; i < ring.length; j = i++) {
    final double xi = ring[i].longitude;
    final double yi = ring[i].latitude;
    final double xj = ring[j].longitude;
    final double yj = ring[j].latitude;

    final bool intersects = ((yi > py) != (yj > py)) &&
        (px < (xj - xi) * (py - yi) / ((yj - yi) == 0 ? 1e-12 : (yj - yi)) + xi);
    if (intersects) {
      inside = !inside;
    }
  }
  return inside;
}

/// Một lô đo đất (`soil_batches`) dùng cho `/api/v1/batches/unlocated`, `location-draft`, `PATCH /location`.
class SoilBatchItem {
  final int id;
  final String deviceId;
  final int controlEpoch;
  final int batchSeq;
  final String mode;
  final int? zoneId;
  final int? telemetryRecordId;
  final String sampleStatus; // COLLECTING | READY | ABORTED
  final String locationStatus; // PENDING_GPS | DRAFT | CONFIRMED | UNLOCATED
  final double? lat;
  final double? lon;
  final double? accuracyM;
  final String? coordSource;
  final DateTime? startedAt;
  final DateTime? completedAt;
  final Map<String, dynamic>? metrics;

  const SoilBatchItem({
    required this.id,
    required this.deviceId,
    required this.controlEpoch,
    required this.batchSeq,
    required this.mode,
    this.zoneId,
    this.telemetryRecordId,
    required this.sampleStatus,
    required this.locationStatus,
    this.lat,
    this.lon,
    this.accuracyM,
    this.coordSource,
    this.startedAt,
    this.completedAt,
    this.metrics,
  });

  double? metricValue(String key) => (metrics?[key] as num?)?.toDouble();

  String? get environmentLabel => metrics?['environment_label']?.toString();
  String? get pointLabel => metrics?['point_label']?.toString();

  String get locationStatusLabelVi {
    switch (locationStatus) {
      case 'DRAFT':
        return 'Nháp chờ xác nhận';
      case 'PENDING_GPS':
        return 'Chờ GPS';
      case 'CONFIRMED':
        return 'Đã xác nhận';
      case 'UNLOCATED':
      default:
        return 'Chưa có vị trí';
    }
  }

  factory SoilBatchItem.fromJson(Map<String, dynamic> json) {
    final rawMetrics = json['metrics'];
    return SoilBatchItem(
      id: (json['id'] as num).toInt(),
      deviceId: (json['device_id'] ?? '').toString(),
      controlEpoch: (json['control_epoch'] as num?)?.toInt() ?? 0,
      batchSeq: (json['batch_seq'] as num?)?.toInt() ?? 0,
      mode: (json['mode'] ?? 'SINGLE_BATCH').toString(),
      zoneId: (json['zone_id'] as num?)?.toInt(),
      telemetryRecordId: (json['telemetry_record_id'] as num?)?.toInt(),
      sampleStatus: (json['sample_status'] ?? 'READY').toString(),
      locationStatus: (json['location_status'] ?? 'UNLOCATED').toString(),
      lat: (json['lat'] as num?)?.toDouble(),
      lon: (json['lon'] as num?)?.toDouble(),
      accuracyM: (json['accuracy_m'] as num?)?.toDouble(),
      coordSource: json['coord_source']?.toString(),
      startedAt: _parseUtcDateTime(json['started_at']),
      completedAt: _parseUtcDateTime(json['completed_at']),
      metrics: rawMetrics is Map ? Map<String, dynamic>.from(rawMetrics) : null,
    );
  }
}

/// Một ô phân vùng Voronoi cắt khít biên (hỗ trợ cả Polygon & MultiPolygon).
class VoronoiCellData {
  final int batchId;
  final double? value;
  final List<List<LatLng>> polygons;

  const VoronoiCellData({
    required this.batchId,
    required this.value,
    required this.polygons,
  });

  bool containsPoint(LatLng point) {
    for (final ring in polygons) {
      if (isPointInPolygon(point, ring)) return true;
    }
    return false;
  }

  factory VoronoiCellData.fromJson(Map<String, dynamic> json) {
    return VoronoiCellData(
      batchId: (json['batch_id'] as num).toInt(),
      value: (json['value'] as num?)?.toDouble(),
      polygons: parseGeoJsonPolygons(json['geometry']),
    );
  }
}

/// Điểm khảo sát đã xác nhận trên bản đồ "Vùng đã khảo sát".
class SurveyPointData {
  final int batchId;
  final int? telemetryRecordId;
  final double lat;
  final double lon;
  final double? accuracyM;
  final String coordSource;
  final DateTime? measuredAt;
  final String? environmentLabel;
  final String? pointLabel;
  final Map<String, double?> metrics;
  final Map<String, dynamic>? aiSummary;
  final String? dataQuality;
  final bool isOutlier;
  final bool excludedLowAccuracy;

  const SurveyPointData({
    required this.batchId,
    this.telemetryRecordId,
    required this.lat,
    required this.lon,
    this.accuracyM,
    required this.coordSource,
    this.measuredAt,
    this.environmentLabel,
    this.pointLabel,
    required this.metrics,
    this.aiSummary,
    this.dataQuality,
    this.isOutlier = false,
    this.excludedLowAccuracy = false,
  });

  double? metricValue(String key) => metrics[key];

  String? _aiString(String key) {
    final raw = aiSummary?[key];
    if (raw == null) return null;
    final text = raw.toString().trim();
    return text.isEmpty ? null : text;
  }

  double? get aiHealthScore => (aiSummary?['health_score'] as num?)?.toDouble();
  String? get aiHealthCode => _aiString('health_code');
  String? get aiRiskLevel => _aiString('risk_level');
  String? get aiHealthLabelVi => _aiString('health_label_vi');
  String? get aiProfileName => _aiString('profile_name');
  String? get aiOverallTitle => _aiString('overall_title');
  String? get aiOverallSummary => _aiString('overall_summary');
  String? get aiConfidenceAdvisoryVi => _aiString('confidence_advisory_vi');
  bool get aiNpkLocked => aiSummary?['npk_locked'] == true;
  String? get aiSensorGuardStatus => _aiString('sensor_guard_status');

  List<Map<String, dynamic>> get aiRecommendedCrops {
    final raw = aiSummary?['recommended_crops'];
    if (raw is! List) return const [];
    return raw
        .whereType<Map>()
        .map((e) => Map<String, dynamic>.from(e))
        .toList(growable: false);
  }

  List<Map<String, dynamic>> get aiActionPlan {
    final raw = aiSummary?['action_plan'];
    if (raw is! List) return const [];
    return raw
        .whereType<Map>()
        .map((e) => Map<String, dynamic>.from(e))
        .toList(growable: false);
  }

  String get coordSourceLabelVi {
    switch (coordSource) {
      case 'manual_pin':
        return 'Ghim tay (manual_pin)';
      case 'gps_web':
        return 'GPS trình duyệt (gps_web)';
      case 'gps_filtered':
      default:
        return 'GPS lọc cụm (gps_filtered)';
    }
  }

  factory SurveyPointData.fromJson(Map<String, dynamic> json) {
    final parsedMetrics = <String, double?>{};
    final rawMetrics = json['metrics'];
    if (rawMetrics is Map) {
      rawMetrics.forEach((k, v) {
        parsedMetrics[k.toString()] = (v as num?)?.toDouble();
      });
    }
    final rawAi = json['ai_summary'];
    return SurveyPointData(
      batchId: (json['batch_id'] as num).toInt(),
      telemetryRecordId: (json['telemetry_record_id'] as num?)?.toInt(),
      lat: (json['lat'] as num).toDouble(),
      lon: (json['lon'] as num).toDouble(),
      accuracyM: (json['accuracy_m'] as num?)?.toDouble(),
      coordSource: (json['coord_source'] ?? 'gps_filtered').toString(),
      measuredAt: _parseUtcDateTime(json['measured_at']),
      environmentLabel: json['environment_label']?.toString(),
      pointLabel: json['point_label']?.toString(),
      metrics: parsedMetrics,
      aiSummary: rawAi is Map ? Map<String, dynamic>.from(rawAi) : null,
      dataQuality: json['data_quality']?.toString(),
      isOutlier: json['is_outlier'] == true,
      excludedLowAccuracy: json['excluded_low_accuracy'] == true,
    );
  }
}

/// Vùng khảo sát tách biệt của từng Lô vườn trong chế độ "Tất cả các lô".
class ZoneSurveySlice {
  final int zoneId;
  final String zoneName;
  final String? cropType;
  final int sampleCount;
  final double areaM2;
  final String hullType;
  final List<List<LatLng>> boundaryPolygons;
  final List<List<LatLng>> rawHullPolygons;
  final List<VoronoiCellData> voronoiCells;
  final List<SurveyPointData> points;
  final List<int> outlierBatchIds;

  const ZoneSurveySlice({
    required this.zoneId,
    required this.zoneName,
    this.cropType,
    required this.sampleCount,
    required this.areaM2,
    this.hullType = 'none',
    this.boundaryPolygons = const [],
    this.rawHullPolygons = const [],
    this.voronoiCells = const [],
    this.points = const [],
    this.outlierBatchIds = const [],
  });

  /// Tâm trung bình của các điểm trong lô để đặt nhãn tên lô trên bản đồ.
  LatLng? get labelAnchor {
    if (points.isEmpty) return null;
    double sumLat = 0;
    double sumLon = 0;
    for (final p in points) {
      sumLat += p.lat;
      sumLon += p.lon;
    }
    return LatLng(sumLat / points.length, sumLon / points.length);
  }

  factory ZoneSurveySlice.fromJson(Map<String, dynamic> json) {
    final rawCells = json['voronoi_cells'];
    final cells = rawCells is List
        ? rawCells
            .whereType<Map>()
            .map((e) => VoronoiCellData.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <VoronoiCellData>[];

    final rawPoints = json['points'];
    final pts = rawPoints is List
        ? rawPoints
            .whereType<Map>()
            .map((e) => SurveyPointData.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <SurveyPointData>[];

    final rawOutliers = json['outlier_batch_ids'];
    final outliers = rawOutliers is List
        ? rawOutliers.whereType<num>().map((e) => e.toInt()).toList()
        : const <int>[];

    final rawCrop = json['crop_type']?.toString().trim();
    return ZoneSurveySlice(
      zoneId: (json['zone_id'] as num).toInt(),
      zoneName: (json['zone_name'] ?? 'Lô #${json['zone_id']}').toString(),
      cropType: (rawCrop != null && rawCrop.isNotEmpty) ? rawCrop : null,
      sampleCount: (json['sample_count'] as num?)?.toInt() ?? pts.length,
      areaM2: (json['area_m2'] as num?)?.toDouble() ?? 0.0,
      hullType: (json['hull_type'] ?? 'none').toString(),
      boundaryPolygons: parseGeoJsonPolygons(json['boundary']),
      rawHullPolygons: parseGeoJsonPolygons(json['raw_hull']),
      voronoiCells: cells,
      points: pts,
      outlierBatchIds: outliers,
    );
  }
}

/// Dữ liệu tổng hợp cho bản đồ "Vùng đã khảo sát" từ `GET /api/v1/map/survey-area`.
class SurveyAreaData {
  final double areaM2;
  final int sampleCount;
  final double bufferM;
  final String hullType; // none | point | line | convex | concave | multi_zone
  final String metric;
  final List<List<LatLng>> rawHullPolygons;
  final List<List<LatLng>> boundaryPolygons;
  final List<VoronoiCellData> voronoiCells;
  final List<SurveyPointData> points;
  final List<int> outlierBatchIds;
  final List<ZoneSurveySlice> zoneAreas;

  const SurveyAreaData({
    required this.areaM2,
    required this.sampleCount,
    required this.bufferM,
    required this.hullType,
    this.metric = 'moisture',
    this.rawHullPolygons = const [],
    this.boundaryPolygons = const [],
    this.voronoiCells = const [],
    this.points = const [],
    this.outlierBatchIds = const [],
    this.zoneAreas = const [],
  });

  SurveyPointData? findPointByBatchId(int batchId) {
    for (final pt in points) {
      if (pt.batchId == batchId) return pt;
    }
    return null;
  }

  factory SurveyAreaData.fromJson(Map<String, dynamic> json) {
    final rawCells = json['voronoi_cells'];
    final cells = rawCells is List
        ? rawCells
            .whereType<Map>()
            .map((e) => VoronoiCellData.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <VoronoiCellData>[];

    final rawPoints = json['points'];
    final pts = rawPoints is List
        ? rawPoints
            .whereType<Map>()
            .map((e) => SurveyPointData.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <SurveyPointData>[];

    final rawOutliers = json['outlier_batch_ids'];
    final outliers = rawOutliers is List
        ? rawOutliers.whereType<num>().map((e) => e.toInt()).toList()
        : const <int>[];

    final rawZones = json['zone_areas'];
    final zones = rawZones is List
        ? rawZones
            .whereType<Map>()
            .map((e) => ZoneSurveySlice.fromJson(Map<String, dynamic>.from(e)))
            .toList()
        : const <ZoneSurveySlice>[];

    return SurveyAreaData(
      areaM2: (json['area_m2'] as num?)?.toDouble() ?? 0.0,
      sampleCount: (json['sample_count'] as num?)?.toInt() ?? 0,
      bufferM: (json['buffer_m'] as num?)?.toDouble() ?? 1.5,
      hullType: (json['hull_type'] ?? 'none').toString(),
      metric: (json['metric'] ?? 'moisture').toString(),
      rawHullPolygons: parseGeoJsonPolygons(json['raw_hull']),
      boundaryPolygons: parseGeoJsonPolygons(json['boundary']),
      voronoiCells: cells,
      points: pts,
      outlierBatchIds: outliers,
      zoneAreas: zones,
    );
  }
}
