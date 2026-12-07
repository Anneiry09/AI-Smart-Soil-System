import 'dart:convert';
import 'package:http/http.dart' as http;
import '../models/ai_recommendation.dart';
import '../models/device_control.dart';
import '../models/labeled_sample.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../models/soil_zone_map.dart';
import '../models/zone_map_summary.dart';

class ApiService {
  static const String primaryRoot = 'http://smartsoil.duckdns.org/api/v1';
  static const String fallbackRoot = 'http://221.121.4.208/api/v1';

  static const List<String> sampleRootCandidates = [
    primaryRoot,
    fallbackRoot,
    'http://192.168.1.33:8000/api/v1',
    'http://10.0.2.2:8000/api/v1',
    'http://localhost:8000/api/v1',
  ];

  static String? activeSamplesUrl;

  static List<String> _samplesCandidateBases() {
    final seen = <String>{};
    final result = <String>[];
    final ordered = <String>[
      ?activeSamplesUrl,
      ...sampleRootCandidates.map((r) => '$r/samples'),
    ];
    for (final base in ordered) {
      if (seen.add(base)) {
        result.add(base);
      }
    }
    return result;
  }

  static Future<http.Response> _requestWithFallback(
    Future<http.Response> Function(String root) fn,
  ) async {
    try {
      final res = await fn(primaryRoot).timeout(const Duration(seconds: 4));
      if (res.statusCode < 500) return res;
    } catch (_) {
      // Thử lại qua IP trực tiếp nếu DNS DuckDNS bị trễ
    }
    return await fn(fallbackRoot).timeout(const Duration(seconds: 5));
  }

  static dynamic _decodeBody(http.Response res) => json.decode(utf8.decode(res.bodyBytes));

  static Future<SoilData> fetchLatestTelemetry({String deviceId = 'ESP32_SOIL_01'}) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/telemetry/latest?device_id=$deviceId')),
    );
    if (res.statusCode == 200) {
      return SoilData.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception('Server phản hồi lỗi (Mã ${res.statusCode})');
  }

  static Future<List<SoilData>> fetchTelemetryHistory({
    String deviceId = 'ESP32_SOIL_01',
    int limit = 15,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/telemetry/history?device_id=$deviceId&limit=$limit')),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list.map((item) => SoilData.fromJson(Map<String, dynamic>.from(item))).toList();
    }
    throw Exception('Không thể tải lịch sử (Mã ${res.statusCode})');
  }

  static Future<AiRecommendation?> fetchAiRecommendation({String deviceId = 'ESP32_SOIL_01'}) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/recommendations/$deviceId')),
    );
    if (res.statusCode == 200) {
      final data = Map<String, dynamic>.from(_decodeBody(res));
      if (data['status'] == 'NO_DATA' || data['ai_evaluation'] == null) {
        return null;
      }
      return AiRecommendation.fromJson(data);
    }
    return null;
  }

  static Future<List<MeasurementSession>> fetchSessions({String deviceId = 'ESP32_SOIL_01'}) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/sessions/?device_id=$deviceId')),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list.map((e) => MeasurementSession.fromJson(Map<String, dynamic>.from(e))).toList();
    }
    throw Exception('Không thể tải danh sách phiên đo (${res.statusCode})');
  }

  static Future<MeasurementSession> startSession({
    required String deviceId,
    required String sessionName,
    required String environmentType,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/sessions/start'),
        headers: {'Content-Type': 'application/json'},
        body: json.encode({
          'device_id': deviceId,
          'session_name': sessionName,
          'environment_type': environmentType,
        }),
      ),
    );
    if (res.statusCode == 201) {
      return MeasurementSession.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception('Không thể bắt đầu phiên đo (${res.statusCode})');
  }

  static Future<MeasurementSession> stopSession(int sessionId) async {
    final res = await _requestWithFallback(
      (root) => http.post(Uri.parse('$root/sessions/$sessionId/stop')),
    );
    if (res.statusCode == 200) {
      return MeasurementSession.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception('Không thể kết thúc phiên đo (${res.statusCode})');
  }

  static String _extractError(http.Response res, String fallback) {
    try {
      final decoded = _decodeBody(res);
      if (decoded is Map && decoded['detail'] != null) {
        return decoded['detail'].toString();
      }
    } catch (_) {}
    return '$fallback (Mã ${res.statusCode})';
  }

  static Future<List<FarmZoneItem>> fetchAllZones() async {
    final farmRes = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/farms/')),
    );
    if (farmRes.statusCode != 200) {
      throw Exception(_extractError(farmRes, 'Không tải được danh sách vườn'));
    }
    final farms = _decodeBody(farmRes) as List<dynamic>;
    final result = <FarmZoneItem>[];
    for (final f in farms) {
      final farmMap = Map<String, dynamic>.from(f);
      final farmId = (farmMap['id'] as num).toInt();
      final farmName = (farmMap['name'] ?? 'Vườn #$farmId').toString();
      final zRes = await _requestWithFallback(
        (root) => http.get(Uri.parse('$root/farms/$farmId/zones')),
      );
      if (zRes.statusCode == 200) {
        final zones = _decodeBody(zRes) as List<dynamic>;
        for (final z in zones) {
          final zMap = Map<String, dynamic>.from(z);
          result.add(FarmZoneItem(
            id: (zMap['id'] as num).toInt(),
            farmId: farmId,
            farmName: farmName,
            name: (zMap['name'] ?? 'Lô #${zMap['id']}').toString(),
            areaM2: (zMap['area_m2'] as num?)?.toDouble(),
          ));
        }
      }
    }
    return result;
  }

  static Future<FarmZoneItem> createQuickZone(String zoneName) async {
    final farmRes = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/farms/')),
    );
    int farmId;
    String farmName;
    final farms = farmRes.statusCode == 200 ? (_decodeBody(farmRes) as List<dynamic>) : [];
    if (farms.isNotEmpty) {
      final first = Map<String, dynamic>.from(farms.first);
      farmId = (first['id'] as num).toInt();
      farmName = (first['name'] ?? 'Trang trại chính').toString();
    } else {
      final createFarm = await _requestWithFallback(
        (root) => http.post(
          Uri.parse('$root/farms/'),
          headers: {'Content-Type': 'application/json'},
          body: json.encode({'name': 'Trang trại chính', 'location': 'Việt Nam'}),
        ),
      );
      if (createFarm.statusCode != 201) {
        throw Exception(_extractError(createFarm, 'Không tạo được trang trại mặc định'));
      }
      final created = Map<String, dynamic>.from(_decodeBody(createFarm));
      farmId = (created['id'] as num).toInt();
      farmName = (created['name'] ?? 'Trang trại chính').toString();
    }

    final zRes = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/farms/$farmId/zones'),
        headers: {'Content-Type': 'application/json'},
        body: json.encode({'name': zoneName.trim()}),
      ),
    );
    if (zRes.statusCode != 201) {
      throw Exception(_extractError(zRes, 'Không tạo được lô/khu vực mới'));
    }
    final zMap = Map<String, dynamic>.from(_decodeBody(zRes));
    return FarmZoneItem(
      id: (zMap['id'] as num).toInt(),
      farmId: farmId,
      farmName: farmName,
      name: (zMap['name'] ?? zoneName).toString(),
      areaM2: (zMap['area_m2'] as num?)?.toDouble(),
    );
  }

  static Future<List<SoilData>> fetchUnpinnedMedians({
    String deviceId = 'ESP32_SOIL_01',
    int limit = 20,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.get(
        Uri.parse('$root/telemetry/unpinned-medians?device_id=$deviceId&limit=$limit'),
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list.map((item) => SoilData.fromJson(Map<String, dynamic>.from(item))).toList();
    }
    throw Exception(_extractError(res, 'Không thể tải danh sách lô chưa chốt'));
  }

  static Future<Map<String, dynamic>> pinMeasurementPoint({
    required String deviceId,
    int? telemetryRecordId,
    int? zoneId,
    required double latitude,
    required double longitude,
    double? gpsAccuracyM,
    String? pointLabel,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/telemetry/pin-point'),
        headers: {'Content-Type': 'application/json'},
        body: json.encode({
          'device_id': deviceId,
          'telemetry_record_id': telemetryRecordId,
          'zone_id': zoneId,
          'latitude': latitude,
          'longitude': longitude,
          'gps_accuracy_m': gpsAccuracyM,
          'point_label': pointLabel,
        }),
      ),
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res));
    }
    throw Exception(_extractError(res, 'Không thể chốt điểm đo'));
  }

  static Future<int> removeSingleMapPoint(int recordId) async {
    final res = await _requestWithFallback(
      (root) => http.delete(Uri.parse('$root/map/points/$recordId')),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res));
      return (map['cleared_count'] as num?)?.toInt() ?? 0;
    }
    throw Exception(_extractError(res, 'Không thể gỡ điểm #$recordId khỏi bản đồ'));
  }

  static Future<Map<String, dynamic>> updateDeviceLocation({
    required String deviceId,
    required String deploymentMode,
    required double latitude,
    required double longitude,
    int? zoneId,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.patch(
        Uri.parse('$root/farms/devices/$deviceId/location'),
        headers: {'Content-Type': 'application/json'},
        body: json.encode({
          'deployment_mode': deploymentMode,
          'latitude': latitude,
          'longitude': longitude,
          'zone_id': zoneId,
        }),
      ),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res));
    }
    throw Exception(_extractError(res, 'Không thể cập nhật vị trí thiết bị'));
  }

  static Future<Map<String, dynamic>> rebuildZoneBoundary({
    required int zoneId,
    String mode = 'convex_hull',
  }) async {
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/farms/zones/$zoneId/boundary/rebuild'),
        headers: {'Content-Type': 'application/json'},
        body: json.encode({'mode': mode}),
      ),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res));
    }
    throw Exception(_extractError(res, 'Không thể dựng bản đồ diện tích'));
  }

  static Future<ZoneMapSummary> fetchZoneMapSummary(int zoneId) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/farms/zones/$zoneId/map-summary')),
    );
    if (res.statusCode == 200) {
      return ZoneMapSummary.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể tải bản đồ khu đất'));
  }

  static Future<DeviceControlState> fetchDeviceControl({
    String deviceId = 'ESP32_SOIL_01',
  }) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/farms/devices/$deviceId/control?heartbeat=false')),
    );
    if (res.statusCode == 200) {
      return DeviceControlState.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể đọc trạng thái điều khiển ESP32'));
  }

  static Future<DeviceControlState> sendDeviceControl({
    String deviceId = 'ESP32_SOIL_01',
    required String action,
    int? targetSampleCount,
    String? environmentType,
    String? environmentLabel,
  }) async {
    final payload = <String, dynamic>{'action': action};
    if (targetSampleCount != null) {
      payload['target_sample_count'] = targetSampleCount;
    }
    if (environmentType != null && environmentType.isNotEmpty) {
      payload['environment_type'] = environmentType;
    }
    if (environmentLabel != null) {
      payload['environment_label'] = environmentLabel;
    }
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/farms/devices/$deviceId/control'),
        headers: {'Content-Type': 'application/json'},
        body: json.encode(payload),
      ),
    );
    if (res.statusCode == 200) {
      return DeviceControlState.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể gửi lệnh điều khiển ESP32'));
  }

  static Future<List<RawSoilData>> fetchRawTelemetryHistory({
    String deviceId = 'ESP32_SOIL_01',
    int limit = 25,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/telemetry/raw/history?device_id=$deviceId&limit=$limit')),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list.map((e) => RawSoilData.fromJson(Map<String, dynamic>.from(e))).toList();
    }
    throw Exception(_extractError(res, 'Không thể tải dữ liệu đo thô'));
  }

  static Future<int> deleteRawRecord(int rawId) async {
    final res = await _requestWithFallback(
      (root) => http.delete(Uri.parse('$root/telemetry/raw/$rawId')),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res));
      return (map['deleted_count'] as num?)?.toInt() ?? 1;
    }
    throw Exception(_extractError(res, 'Không thể xóa mẫu thô #$rawId'));
  }

  static Future<int> deleteRawBulk({
    String deviceId = 'ESP32_SOIL_01',
    String scope = 'unconsumed',
  }) async {
    final res = await _requestWithFallback(
      (root) => http.delete(Uri.parse('$root/telemetry/raw?device_id=$deviceId&scope=$scope')),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res));
      return (map['deleted_count'] as num?)?.toInt() ?? 0;
    }
    throw Exception(_extractError(res, 'Không thể xóa dữ liệu thô'));
  }

  // ===========================================================================
  // CÁC API MẪU ĐO ĐA MÔI TRƯỜNG & BẢN ĐỒ KHU VỰC ĐO (dev-tri)
  // ===========================================================================

  static Future<LabeledSample> recordMeasurementSample({
    required String farmOwner,
    required String sampleType,
    String deviceId = 'ESP32_SOIL_01',
    String? zoneName,
    String? pointLabel,
    double? latitude,
    double? longitude,
    double? gpsAccuracyM,
    String? environmentDetail,
    String? note,
    SoilData? liveData,
  }) async {
    final payload = <String, dynamic>{
      'device_id': deviceId,
      'farm_owner': farmOwner.trim(),
      'zone_name': (zoneName != null && zoneName.trim().isNotEmpty)
          ? zoneName.trim()
          : farmOwner.trim(),
      if (pointLabel != null && pointLabel.trim().isNotEmpty)
        'point_label': pointLabel.trim(),
      'latitude': ?latitude,
      'longitude': ?longitude,
      'gps_accuracy_m': ?gpsAccuracyM,
      'sample_type': sampleType,
      if (environmentDetail != null && environmentDetail.trim().isNotEmpty)
        'environment_detail': environmentDetail.trim(),
      if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
      if (liveData != null) ...{
        'moisture': liveData.moisture,
        'temperature': liveData.temperature,
        'ec': liveData.ec,
        'ph': liveData.ph,
        'nitrogen': liveData.nitrogen,
        'phosphorus': liveData.phosphorus,
        'potassium': liveData.potassium,
      },
    };

    String? lastError;
    for (final base in _samplesCandidateBases()) {
      final uri = Uri.parse('$base/record');
      try {
        final response = await http
            .post(
              uri,
              headers: {'Content-Type': 'application/json'},
              body: json.encode(payload),
            )
            .timeout(const Duration(seconds: 5));

        if (response.statusCode == 200 || response.statusCode == 201) {
          activeSamplesUrl = base;
          final Map<String, dynamic> data =
              json.decode(utf8.decode(response.bodyBytes));
          return LabeledSample.fromJson(data);
        }
        if (response.statusCode == 404) {
          continue;
        }
        lastError = 'HTTP ${response.statusCode}: ${utf8.decode(response.bodyBytes)}';
      } catch (e) {
        lastError = e.toString();
        continue;
      }
    }

    throw Exception(
      lastError ?? 'Không kết nối được API /api/v1/samples/record trên máy chủ.',
    );
  }

  static Future<List<LabeledSample>> fetchLabeledSamples({
    String? sampleType,
    int limit = 50,
  }) async {
    final queryParams = <String, String>{
      'limit': '$limit',
      if (sampleType != null && sampleType.isNotEmpty) 'sample_type': sampleType,
    };

    for (final base in _samplesCandidateBases()) {
      final uri = Uri.parse('$base/').replace(queryParameters: queryParams);
      try {
        final response = await http.get(uri).timeout(const Duration(seconds: 4));
        if (response.statusCode == 200) {
          activeSamplesUrl = base;
          final List<dynamic> list = json.decode(utf8.decode(response.bodyBytes));
          return list
              .map((item) => LabeledSample.fromJson(item as Map<String, dynamic>))
              .toList();
        }
        if (response.statusCode == 404) {
          continue;
        }
      } catch (_) {
        continue;
      }
    }

    return [];
  }

  static Future<Map<String, dynamic>?> fetchSamplesSummary() async {
    for (final base in _samplesCandidateBases()) {
      final uri = Uri.parse('$base/summary');
      try {
        final response = await http.get(uri).timeout(const Duration(seconds: 4));
        if (response.statusCode == 200) {
          activeSamplesUrl = base;
          return json.decode(utf8.decode(response.bodyBytes)) as Map<String, dynamic>;
        }
        if (response.statusCode == 404) {
          continue;
        }
      } catch (_) {
        continue;
      }
    }
    return null;
  }

  static Future<List<SoilZoneMapData>> fetchZonesMap({String? zoneName}) async {
    final queryParams = <String, String>{
      if (zoneName != null && zoneName.isNotEmpty) 'zone_name': zoneName,
    };

    for (final base in _samplesCandidateBases()) {
      final uri = Uri.parse('$base/zones/map').replace(
        queryParameters: queryParams.isEmpty ? null : queryParams,
      );
      try {
        final response = await http.get(uri).timeout(const Duration(seconds: 5));
        if (response.statusCode == 200) {
          activeSamplesUrl = base;
          final Map<String, dynamic> data =
              json.decode(utf8.decode(response.bodyBytes));
          final List<dynamic> zonesRaw = data['zones'] as List<dynamic>? ?? [];
          return zonesRaw
              .whereType<Map<String, dynamic>>()
              .map(SoilZoneMapData.fromJson)
              .toList();
        }
        if (response.statusCode == 404) continue;
      } catch (_) {
        continue;
      }
    }
    return [];
  }

  static Future<bool> seedDemoZonePoints() async {
    for (final base in _samplesCandidateBases()) {
      final uri = Uri.parse('$base/zones/seed-demo');
      try {
        final response = await http.post(uri).timeout(const Duration(seconds: 6));
        if (response.statusCode == 200 || response.statusCode == 201) {
          activeSamplesUrl = base;
          return true;
        }
        if (response.statusCode == 404) continue;
      } catch (_) {
        continue;
      }
    }
    return false;
  }
}
