import 'dart:convert';
import 'package:http/http.dart' as http;
import '../models/ai_recommendation.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';

class ApiService {
  static const String primaryRoot = 'http://smartsoil.duckdns.org/api/v1';
  static const String fallbackRoot = 'http://221.121.4.208/api/v1';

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
}
