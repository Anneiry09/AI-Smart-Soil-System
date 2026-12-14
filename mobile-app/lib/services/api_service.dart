import 'dart:convert';
import 'package:http/http.dart' as http;
import '../models/ai_recommendation.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../models/survey_map.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';

class ApiService {
  static const String primaryRoot = String.fromEnvironment(
    'API_ROOT',
    defaultValue: 'https://smartsoil.duckdns.org/api/v1',
  );
  static const String fallbackRoot = String.fromEnvironment(
    'FALLBACK_API_ROOT',
    defaultValue: '',
  );
  static const String adminApiKey = String.fromEnvironment(
    'ADMIN_API_KEY',
    defaultValue: '',
  );

  static Map<String, String> _adminHeaders({bool jsonContent = false}) {
    final headers = <String, String>{};
    if (jsonContent) {
      headers['Content-Type'] = 'application/json';
    }
    if (adminApiKey.isNotEmpty) {
      headers['X-Admin-Key'] = adminApiKey;
    }
    return headers;
  }

  static Future<http.Response> _requestWithFallback(
    Future<http.Response> Function(String root) fn,
  ) async {
    try {
      final res = await fn(primaryRoot).timeout(const Duration(seconds: 4));
      if (res.statusCode < 500 || fallbackRoot.isEmpty) return res;
    } catch (_) {
      if (fallbackRoot.isEmpty) rethrow;
      // Thử lại qua địa chỉ dự phòng khi FALLBACK_API_ROOT được cấu hình
    }
    return await fn(fallbackRoot).timeout(const Duration(seconds: 5));
  }

  static dynamic _decodeBody(http.Response res) => json.decode(utf8.decode(res.bodyBytes));

  static SoilData? parseLatestTelemetryJson(Map<String, dynamic> json) {
    if (json['status'] == 'NO_DATA') {
      return null;
    }
    if (json['data'] is Map) {
      final inner = Map<String, dynamic>.from(json['data'] as Map);
      return inner['id'] == null ? null : SoilData.fromJson(inner);
    }
    if (json['id'] == null) {
      return null;
    }
    return SoilData.fromJson(json);
  }

  static Future<SoilData?> fetchLatestTelemetry({String deviceId = 'ESP32_SOIL_01'}) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/telemetry/latest?device_id=$deviceId')),
    );
    if (res.statusCode == 200) {
      return parseLatestTelemetryJson(Map<String, dynamic>.from(_decodeBody(res)));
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
    bool isFieldSoil = true,
    String? environmentType,
  }) async {
    final envType = environmentType ?? (isFieldSoil ? 'field_production' : 'other_test');
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/sessions/start'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode({
          'device_id': deviceId,
          'session_name': sessionName,
          'environment_type': envType,
          'is_field_soil': isFieldSoil,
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
      (root) => http.post(
        Uri.parse('$root/sessions/$sessionId/stop'),
        headers: _adminHeaders(),
      ),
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
    final zRes = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/farms/zones')),
    );
    if (zRes.statusCode != 200) {
      throw Exception(_extractError(zRes, 'Không tải được danh sách vùng'));
    }
    final zones = _decodeBody(zRes) as List<dynamic>;
    return zones.map((z) {
      final zMap = Map<String, dynamic>.from(z);
      final farmId = (zMap['farm_id'] as num).toInt();
      return FarmZoneItem(
        id: (zMap['id'] as num).toInt(),
        farmId: farmId,
        farmName: (zMap['farm_name'] ?? 'Vườn #$farmId').toString(),
        name: (zMap['name'] ?? 'Lô #${zMap['id']}').toString(),
        areaM2: (zMap['area_m2'] as num?)?.toDouble(),
      );
    }).toList();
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
          headers: _adminHeaders(jsonContent: true),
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
        headers: _adminHeaders(jsonContent: true),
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
    String? environmentLabel,
    bool? isFieldSoil,
  }) async {
    final body = <String, dynamic>{
      'device_id': deviceId,
      'telemetry_record_id': telemetryRecordId,
      'zone_id': zoneId,
      'latitude': latitude,
      'longitude': longitude,
      'gps_accuracy_m': gpsAccuracyM,
      'point_label': pointLabel,
    };
    if (environmentLabel != null && environmentLabel.trim().isNotEmpty) {
      body['environment_label'] = environmentLabel.trim();
    }
    if (isFieldSoil != null) {
      body['is_field_soil'] = isFieldSoil;
    }
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/telemetry/pin-point'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode(body),
      ),
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res));
    }
    throw Exception(_extractError(res, 'Không thể chốt điểm đo'));
  }

  static Future<int> removeSingleMapPoint(int recordId) async {
    final res = await _requestWithFallback(
      (root) => http.delete(
        Uri.parse('$root/map/points/$recordId'),
        headers: _adminHeaders(),
      ),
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
        headers: _adminHeaders(jsonContent: true),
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
        headers: _adminHeaders(jsonContent: true),
        body: json.encode({'mode': mode}),
      ),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res));
    }
    throw Exception(_extractError(res, 'Không thể dựng bản đồ diện tích'));
  }

  static Future<Map<String, dynamic>> setZoneBoundaryLock({
    required int zoneId,
    required bool locked,
  }) async {
    final res = await _requestWithFallback(
      (root) => http.patch(
        Uri.parse('$root/farms/zones/$zoneId/boundary/lock'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode({'boundary_locked': locked}),
      ),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res));
    }
    throw Exception(_extractError(res, 'Không thể cập nhật trạng thái khóa ranh giới'));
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
    bool? isFieldSoil,
    double? latitude,
    double? longitude,
    double? locationAccuracyM,
    String? locationSource,
    String? locationLabel,
    int? zoneId,
    bool clientHasGps = false,
    int? sessionId,
  }) async {
    final payload = <String, dynamic>{
      'action': action,
      'client_has_gps': clientHasGps,
    };
    if (targetSampleCount != null) {
      payload['target_sample_count'] = targetSampleCount;
    }
    if (environmentType != null && environmentType.isNotEmpty) {
      payload['environment_type'] = environmentType;
    }
    if (environmentLabel != null) {
      payload['environment_label'] = environmentLabel;
    }
    if (isFieldSoil != null) {
      payload['is_field_soil'] = isFieldSoil;
    }
    if (latitude != null && longitude != null) {
      payload['latitude'] = latitude;
      payload['longitude'] = longitude;
    }
    if (locationAccuracyM != null && locationAccuracyM.isFinite && locationAccuracyM >= 0) {
      payload['location_accuracy_m'] = locationAccuracyM;
    }
    if (locationSource != null && locationSource.isNotEmpty) {
      payload['location_source'] = locationSource;
    }
    if (locationLabel != null && locationLabel.trim().isNotEmpty) {
      final trimmed = locationLabel.trim();
      payload['location_label'] = trimmed.length > 100 ? trimmed.substring(0, 100) : trimmed;
    }
    if (zoneId != null) {
      payload['zone_id'] = zoneId;
    }
    if (sessionId != null) {
      payload['session_id'] = sessionId;
    }
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/farms/devices/$deviceId/control'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
    );
    if (res.statusCode == 200) {
      return DeviceControlState.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể gửi lệnh điều khiển ESP32'));
  }

  static Future<void> checkinDeviceLocation({
    required String deviceId,
    required double latitude,
    required double longitude,
    double? locationAccuracyM,
    String? locationLabel,
    String locationSource = 'mobile_gps',
    int? zoneId,
    bool attachToLatest = false,
    bool oneShot = false,
  }) async {
    final payload = <String, dynamic>{
      'device_id': deviceId,
      'latitude': latitude,
      'longitude': longitude,
      'location_source': locationSource,
      'attach_to_latest': attachToLatest,
      'one_shot': oneShot,
    };
    if (locationAccuracyM != null && locationAccuracyM.isFinite && locationAccuracyM >= 0) {
      payload['location_accuracy_m'] = locationAccuracyM;
    }
    if (locationLabel != null && locationLabel.trim().isNotEmpty) {
      final trimmed = locationLabel.trim();
      payload['location_label'] = trimmed.length > 100 ? trimmed.substring(0, 100) : trimmed;
    }
    if (zoneId != null) {
      payload['zone_id'] = zoneId;
    }
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/map/checkin'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
    );
    if (res.statusCode != 200 && res.statusCode != 201) {
      throw Exception(_extractError(res, 'Không thể đồng bộ vị trí GPS'));
    }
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
      (root) => http.delete(
        Uri.parse('$root/telemetry/raw/$rawId'),
        headers: _adminHeaders(),
      ),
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
      (root) => http.delete(
        Uri.parse('$root/telemetry/raw?device_id=$deviceId&scope=$scope'),
        headers: _adminHeaders(),
      ),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res));
      return (map['deleted_count'] as num?)?.toInt() ?? 0;
    }
    throw Exception(_extractError(res, 'Không thể xóa dữ liệu thô'));
  }

  static Future<WifiOverview> fetchDeviceWifiOverview({
    String deviceId = 'ESP32_SOIL_01',
  }) async {
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/farms/devices/$deviceId/wifi')),
    );
    if (res.statusCode == 200) {
      return WifiOverview.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể tải trạng thái Wi-Fi ESP32'));
  }

  static Future<WifiCommandItem> sendDeviceWifiCommand({
    required String deviceId,
    required String action,
    required String ssid,
    String? password,
    bool confirmDisconnect = false,
  }) async {
    final payload = <String, dynamic>{
      'action': action,
      'ssid': ssid.trim(),
      'confirm_disconnect': confirmDisconnect,
    };
    if (action != 'forget') {
      payload['password'] = password ?? '';
    }
    final res = await _requestWithFallback(
      (root) => http.post(
        Uri.parse('$root/farms/devices/$deviceId/wifi/commands'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return WifiCommandItem.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể gửi lệnh Wi-Fi cho ESP32'));
  }

  static Future<SoilBatchItem> putBatchLocationDraft({
    required String deviceId,
    required int controlEpoch,
    required double lat,
    required double lon,
    required double accuracyM,
    String coordSource = 'gps_filtered',
    int? zoneId,
  }) async {
    final payload = <String, dynamic>{
      'lat': lat,
      'lon': lon,
      'accuracy_m': accuracyM,
      'coord_source': coordSource,
    };
    if (zoneId != null) {
      payload['zone_id'] = zoneId;
    }
    final res = await _requestWithFallback(
      (root) => http.put(
        Uri.parse('$root/batches/$deviceId/$controlEpoch/location-draft'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
    );
    if (res.statusCode == 200 || res.statusCode == 201) {
      return SoilBatchItem.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể lưu tọa độ nháp cho lô đo'));
  }

  static Future<SoilBatchItem> patchBatchLocation({
    required int batchId,
    String locationStatus = 'CONFIRMED',
    double? lat,
    double? lon,
    double? accuracyM,
    String? coordSource,
    int? zoneId,
    String? pointLabel,
  }) async {
    final payload = <String, dynamic>{
      'location_status': locationStatus,
    };
    if (lat != null) payload['lat'] = lat;
    if (lon != null) payload['lon'] = lon;
    if (accuracyM != null && accuracyM.isFinite && accuracyM >= 0) {
      payload['accuracy_m'] = accuracyM;
    }
    if (coordSource != null && coordSource.isNotEmpty) {
      payload['coord_source'] = coordSource;
    }
    if (zoneId != null) {
      payload['zone_id'] = zoneId;
    }
    if (pointLabel != null) {
      payload['point_label'] = pointLabel;
    }
    final res = await _requestWithFallback(
      (root) => http.patch(
        Uri.parse('$root/batches/$batchId/location'),
        headers: _adminHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
    );
    if (res.statusCode == 200) {
      return SoilBatchItem.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể cập nhật vị trí cho lô đo #$batchId'));
  }

  static Future<List<SoilBatchItem>> fetchUnlocatedBatches({
    String? deviceId,
    int? zoneId,
    int limit = 50,
  }) async {
    final params = <String, String>{'limit': limit.toString()};
    if (deviceId != null && deviceId.isNotEmpty) {
      params['device_id'] = deviceId;
    }
    if (zoneId != null) {
      params['zone_id'] = zoneId.toString();
    }
    final query = Uri(queryParameters: params).query;
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/batches/unlocated?$query')),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list
          .map((item) => SoilBatchItem.fromJson(Map<String, dynamic>.from(item)))
          .toList();
    }
    throw Exception(_extractError(res, 'Không thể tải danh sách lô chờ gắn vị trí'));
  }

  static Future<SurveyAreaData> fetchSurveyArea({
    int? zoneId,
    String? deviceId,
    int? sessionId,
    double bufferM = 1.5,
    bool useConcave = false,
    double concaveRatio = 0.45,
    bool excludeOutliers = false,
    String metric = 'moisture',
  }) async {
    final params = <String, String>{
      'buffer_m': bufferM.toStringAsFixed(2),
      'use_concave': useConcave.toString(),
      'concave_ratio': concaveRatio.toStringAsFixed(2),
      'exclude_outliers': excludeOutliers.toString(),
      'metric': metric,
    };
    if (zoneId != null) params['zone_id'] = zoneId.toString();
    if (deviceId != null && deviceId.isNotEmpty) params['device_id'] = deviceId;
    if (sessionId != null) params['session_id'] = sessionId.toString();
    final query = Uri(queryParameters: params).query;
    final res = await _requestWithFallback(
      (root) => http.get(Uri.parse('$root/map/survey-area?$query')),
    );
    if (res.statusCode == 200) {
      return SurveyAreaData.fromJson(Map<String, dynamic>.from(_decodeBody(res)));
    }
    throw Exception(_extractError(res, 'Không thể tải dữ liệu vùng đã khảo sát'));
  }
}
