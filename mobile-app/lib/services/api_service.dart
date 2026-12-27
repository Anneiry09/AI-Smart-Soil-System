import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:flutter/foundation.dart';
import 'package:http/http.dart' as http;
import '../models/ai_recommendation.dart';
import '../models/auth_models.dart';
import '../models/crop_season.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../models/survey_map.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';
import '../utils/crop_catalog.dart';
import 'auth_storage.dart';

class AuthVerificationRequiredException implements Exception {
  final String message;
  final String channel;
  final String? phoneE164;

  const AuthVerificationRequiredException({
    required this.message,
    required this.channel,
    this.phoneE164,
  });

  @override
  String toString() => message;
}

enum _RefreshStatus { refreshed, unauthorized, networkError }

class _RefreshOutcome {
  final _RefreshStatus status;
  final String? accessToken;

  const _RefreshOutcome(this.status, [this.accessToken]);
}

class PagedResult<T> {
  final List<T> items;
  final int totalCount;
  final int page;
  final int pageSize;

  const PagedResult({
    required this.items,
    required this.totalCount,
    required this.page,
    required this.pageSize,
  });

  int get totalPages =>
      totalCount <= 0 ? 1 : ((totalCount + pageSize - 1) ~/ pageSize);
}

class ApiService {
  static const String primaryRoot = String.fromEnvironment(
    'API_ROOT',
    defaultValue: 'https://smartsoil.duckdns.org/api/v1',
  );
  static const String fallbackRoot = String.fromEnvironment(
    'FALLBACK_API_ROOT',
    defaultValue: '',
  );

  static final http.Client _defaultClient = http.Client();
  @visibleForTesting
  static http.Client? clientOverride;

  static http.Client get _client => clientOverride ?? _defaultClient;

  static AuthStorage _storage = AuthStorage();
  static VoidCallback? _onUnauthorized;
  static Future<_RefreshOutcome>? _refreshFuture;

  static AuthStorage get storage => _storage;

  static bool isNetworkOfflineError(Object error) {
    if (error is SocketException ||
        error is TimeoutException ||
        error is http.ClientException) {
      return true;
    }
    final msg = error.toString().toLowerCase();
    return msg.contains('socketexception') ||
        msg.contains('socketfailed') ||
        msg.contains('timeoutexception') ||
        msg.contains('clientexception') ||
        msg.contains('failed host lookup') ||
        msg.contains('network is unreachable') ||
        msg.contains('connection refused') ||
        msg.contains('connection reset') ||
        msg.contains('connection closed') ||
        msg.contains('connection timed out') ||
        msg.contains('no route to host');
  }

  /// Middleware chuẩn hóa lỗi mạng/HTTP tập trung để không bao giờ lộ mã lỗi kỹ thuật
  /// (`ClientException`, `SocketException`, `FormatException`...) ra giao diện người dùng.
  static String friendlyErrorMessage(
    Object error, {
    String fallback = 'Có lỗi xảy ra. Vui lòng thử lại.',
  }) {
    if (error is AuthVerificationRequiredException) {
      return error.message;
    }
    if (isNetworkOfflineError(error)) {
      return 'Không có kết nối mạng. Vui lòng kiểm tra Wi-Fi/4G hoặc dùng chế độ Đo Offline (BLE).';
    }
    if (error is FormatException) {
      return 'Dữ liệu từ máy chủ không hợp lệ. Vui lòng thử lại sau.';
    }
    final cleaned = error
        .toString()
        .replaceFirst(RegExp(r'^(Exception|StateError|HttpException|FormatException):\s*'), '')
        .trim();
    if (cleaned.isEmpty) return fallback;
    final lower = cleaned.toLowerCase();
    if (lower.contains('handshakeexception') ||
        lower.contains('tlsexception') ||
        lower.contains('os error') ||
        lower.contains('errno =') ||
        lower.contains('xmlhttprequest')) {
      return 'Không thể kết nối tới máy chủ. Vui lòng kiểm tra mạng và thử lại.';
    }
    return cleaned;
  }

  static void configureAuth({
    AuthStorage? storage,
    VoidCallback? onUnauthorized,
  }) {
    if (storage != null) {
      _storage = storage;
    }
    _onUnauthorized = onUnauthorized;
  }

  static Future<http.Response> _requestWithFallback(
    Future<http.Response> Function(String root) fn, {
    Duration timeout = const Duration(seconds: 6),
  }) async {
    try {
      final res = await fn(primaryRoot).timeout(timeout);
      if (res.statusCode < 500 || fallbackRoot.isEmpty) return res;
    } catch (_) {
      if (fallbackRoot.isEmpty) rethrow;
    }
    return await fn(fallbackRoot).timeout(timeout);
  }

  static Map<String, String> _buildHeaders({
    String? accessToken,
    bool jsonContent = false,
  }) {
    final headers = <String, String>{};
    if (jsonContent) {
      headers['Content-Type'] = 'application/json';
    }
    if (accessToken != null && accessToken.isNotEmpty) {
      headers['Authorization'] = 'Bearer $accessToken';
    }
    return headers;
  }

  // Mutex single-flight: mọi request nhận 401 đồng thời chỉ gọi /auth/refresh đúng 1 lần
  static Future<_RefreshOutcome> _refreshAccessToken() {
    final active = _refreshFuture;
    if (active != null) return active;

    final future = () async {
      final refreshToken = await _storage.readRefreshToken();
      if (refreshToken == null || refreshToken.isEmpty) {
        return const _RefreshOutcome(_RefreshStatus.unauthorized);
      }
      try {
        final res = await _requestWithFallback(
          (root) => _client.post(
            Uri.parse('$root/auth/refresh'),
            headers: _buildHeaders(jsonContent: true),
            body: json.encode({'refresh_token': refreshToken}),
          ),
        );
        if (res.statusCode == 401 || res.statusCode == 403) {
          return const _RefreshOutcome(_RefreshStatus.unauthorized);
        }
        if (res.statusCode >= 500 || res.statusCode != 200) {
          return const _RefreshOutcome(_RefreshStatus.networkError);
        }
        final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
        final newAccess = (map['access_token'] ?? '').toString();
        final newRefresh = map['refresh_token']?.toString();
        if (newAccess.isEmpty) {
          return const _RefreshOutcome(_RefreshStatus.networkError);
        }
        await _storage.saveTokens(
          accessToken: newAccess,
          refreshToken: newRefresh,
        );
        if (map['user'] is Map) {
          await _storage.saveUser(
            AuthUser.fromJson(Map<String, dynamic>.from(map['user'] as Map)),
          );
        }
        return _RefreshOutcome(_RefreshStatus.refreshed, newAccess);
      } on SocketException {
        return const _RefreshOutcome(_RefreshStatus.networkError);
      } on TimeoutException {
        return const _RefreshOutcome(_RefreshStatus.networkError);
      } on http.ClientException {
        return const _RefreshOutcome(_RefreshStatus.networkError);
      } catch (_) {
        return const _RefreshOutcome(_RefreshStatus.networkError);
      }
    }();

    _refreshFuture = future;
    return future.whenComplete(() {
      if (identical(_refreshFuture, future)) {
        _refreshFuture = null;
      }
    });
  }

  static Future<bool> tryRefreshSessionForSync() async {
    final outcome = await _refreshAccessToken();
    if (outcome.status == _RefreshStatus.refreshed) {
      return true;
    }
    if (outcome.status == _RefreshStatus.unauthorized) {
      await _storage.clearSession();
      _onUnauthorized?.call();
    }
    return false;
  }

  static Future<http.Response> _authorizedRequest(
    Future<http.Response> Function(String root, Map<String, String> headers) fn, {
    bool jsonContent = false,
    Duration timeout = const Duration(seconds: 8),
  }) async {
    final accessToken = await _storage.readAccessToken();
    var res = await _requestWithFallback(
      (root) => fn(
        root,
        _buildHeaders(accessToken: accessToken, jsonContent: jsonContent),
      ),
      timeout: timeout,
    );
    if (res.statusCode == 401) {
      final outcome = await _refreshAccessToken();
      if (outcome.status == _RefreshStatus.refreshed &&
          outcome.accessToken != null &&
          outcome.accessToken!.isNotEmpty) {
        res = await _requestWithFallback(
          (root) => fn(
            root,
            _buildHeaders(
              accessToken: outcome.accessToken,
              jsonContent: jsonContent,
            ),
          ),
          timeout: timeout,
        );
        if (res.statusCode == 401) {
          await _storage.clearSession();
          _onUnauthorized?.call();
        }
      } else if (outcome.status == _RefreshStatus.unauthorized) {
        await _storage.clearSession();
        _onUnauthorized?.call();
      } else {
        throw const SocketException(
          'Mất kết nối máy chủ khi làm mới phiên đăng nhập',
        );
      }
    }
    return res;
  }

  static dynamic _decodeBody(http.Response res) =>
      json.decode(utf8.decode(res.bodyBytes));

  static String _extractError(http.Response res, String fallback) {
    try {
      final decoded = _decodeBody(res);
      if (decoded is Map && decoded['detail'] != null) {
        final detail = decoded['detail'];
        if (detail is String && detail.trim().isNotEmpty) {
          return detail.trim();
        }
        if (detail is List && detail.isNotEmpty && detail.first is Map) {
          final rawMsg = (detail.first as Map)['msg']?.toString();
          if (rawMsg != null && rawMsg.isNotEmpty) {
            final cleaned = rawMsg
                .replaceFirst(RegExp(r'^Value error,\s*', caseSensitive: false), '')
                .trim();
            return cleaned.isNotEmpty ? cleaned : rawMsg;
          }
        }
      }
    } catch (_) {}
    return '$fallback (Mã ${res.statusCode})';
  }

  static String _encodeSeg(String value) => Uri.encodeComponent(value);

  // =========================================================================
  // AUTH & DEVICE BINDING
  // =========================================================================

  static Future<AuthConfig> fetchAuthConfig() async {
    try {
      final res = await _requestWithFallback(
        (root) => _client.get(
          Uri.parse('$root/auth/config'),
          headers: _buildHeaders(),
        ),
      );
      if (res.statusCode == 200) {
        return AuthConfig.fromJson(
          Map<String, dynamic>.from(_decodeBody(res) as Map),
        );
      }
    } catch (_) {}
    return const AuthConfig.fallback();
  }

  static Future<AuthTokenResponse> login({
    required String email,
    required String password,
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/login'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({'email': email.trim(), 'password': password}),
      ),
    );
    if (res.statusCode == 200) {
      final auth = AuthTokenResponse.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveSession(
        accessToken: auth.accessToken,
        refreshToken: auth.refreshToken,
        user: auth.user,
      );
      return auth;
    }
    if (res.statusCode == 403) {
      final channelHeader =
          res.headers['x-auth-verification-channel']?.trim().toLowerCase();
      final phoneHeader = res.headers['x-auth-verification-phone']?.trim();
      final msg = _extractError(res, 'Tài khoản chưa được xác thực');
      if (channelHeader == 'sms' || channelHeader == 'email') {
        throw AuthVerificationRequiredException(
          message: msg,
          channel: channelHeader!,
          phoneE164: (phoneHeader != null && phoneHeader.isNotEmpty)
              ? phoneHeader
              : null,
        );
      }
    }
    throw Exception(_extractError(res, 'Email hoặc mật khẩu không chính xác'));
  }

  static Future<OtpChallengeResponse> register({
    required String email,
    required String password,
    required String fullName,
    String? phone,
    String verificationChannel = 'email',
  }) async {
    final payload = <String, dynamic>{
      'email': email.trim(),
      'password': password,
      'full_name': fullName.trim(),
      'verification_channel': verificationChannel,
    };
    if (phone != null && phone.trim().isNotEmpty) {
      payload['phone'] = phone.trim();
    }
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/register'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return OtpChallengeResponse.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể tạo tài khoản'));
  }

  static Future<AuthTokenResponse> verifyOtp({
    required String identifier,
    required String code,
    required String channel,
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/verify-otp'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({
          'identifier': identifier.trim(),
          'code': code.trim(),
          'channel': channel,
        }),
      ),
    );
    if (res.statusCode == 200) {
      final auth = AuthTokenResponse.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveSession(
        accessToken: auth.accessToken,
        refreshToken: auth.refreshToken,
        user: auth.user,
      );
      return auth;
    }
    throw Exception(_extractError(res, 'Mã OTP không hợp lệ hoặc đã hết hạn'));
  }

  static Future<Map<String, dynamic>> resendOtp({
    required String identifier,
    required String purpose,
    required String channel,
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/resend-otp'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({
          'identifier': identifier.trim(),
          'purpose': purpose,
          'channel': channel,
        }),
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể gửi lại mã OTP'));
  }

  static Future<String> forgotPassword({
    required String identifier,
    String channel = 'email',
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/forgot-password'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({
          'identifier': identifier.trim(),
          'channel': channel,
        }),
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
      final msg = map['message']?.toString().trim();
      return (msg != null && msg.isNotEmpty)
          ? msg
          : 'Mã OTP 6 số có hiệu lực 5 phút đã được gửi.';
    }
    throw Exception(
      _extractError(res, 'Không thể gửi yêu cầu khôi phục mật khẩu'),
    );
  }

  static Future<String> resetPassword({
    required String identifier,
    required String channel,
    required String code,
    required String newPassword,
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/reset-password'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({
          'identifier': identifier.trim(),
          'channel': channel,
          'code': code.trim(),
          'new_password': newPassword,
        }),
      ),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
      final msg = map['message']?.toString().trim();
      return (msg != null && msg.isNotEmpty)
          ? msg
          : 'Đặt lại mật khẩu thành công. Vui lòng đăng nhập lại.';
    }
    throw Exception(_extractError(res, 'Không thể đặt lại mật khẩu'));
  }

  static Future<AuthTokenResponse> verifyPhoneFirebase({
    String? identifier,
    required String firebaseIdToken,
  }) async {
    final payload = <String, dynamic>{
      'firebase_id_token': firebaseIdToken.trim(),
    };
    if (identifier != null && identifier.trim().isNotEmpty) {
      payload['identifier'] = identifier.trim();
    }
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/verify-phone-firebase'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode(payload),
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      final auth = AuthTokenResponse.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveSession(
        accessToken: auth.accessToken,
        refreshToken: auth.refreshToken,
        user: auth.user,
      );
      return auth;
    }
    throw Exception(
      _extractError(res, 'Xác thực số điện thoại qua Firebase thất bại'),
    );
  }

  static Future<String> resetPasswordFirebase({
    required String firebaseIdToken,
    required String newPassword,
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/reset-password-firebase'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({
          'firebase_id_token': firebaseIdToken.trim(),
          'new_password': newPassword,
        }),
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
      final msg = map['message']?.toString().trim();
      return (msg != null && msg.isNotEmpty)
          ? msg
          : 'Đặt lại mật khẩu thành công. Vui lòng đăng nhập lại.';
    }
    throw Exception(_extractError(res, 'Không thể đặt lại mật khẩu'));
  }

  static Future<AuthTokenResponse> loginWithGoogle({
    required String idToken,
  }) async {
    final res = await _requestWithFallback(
      (root) => _client.post(
        Uri.parse('$root/auth/google'),
        headers: _buildHeaders(jsonContent: true),
        body: json.encode({'id_token': idToken}),
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      final auth = AuthTokenResponse.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveSession(
        accessToken: auth.accessToken,
        refreshToken: auth.refreshToken,
        user: auth.user,
      );
      return auth;
    }
    throw Exception(_extractError(res, 'Không thể đăng nhập bằng Google'));
  }

  static Future<AuthUser> updatePreferences({
    required String preferredOtpChannel,
  }) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/auth/preferences'),
        headers: headers,
        body: json.encode({'preferred_otp_channel': preferredOtpChannel}),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      final user = AuthUser.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveUser(user);
      return user;
    }
    throw Exception(
      _extractError(res, 'Không thể cập nhật tùy chọn nhận OTP'),
    );
  }

  static Future<void> logout({bool revokeAll = false}) async {
    try {
      final token = await _storage.readAccessToken();
      if (token != null && token.isNotEmpty) {
        await _requestWithFallback(
          (root) => _client.post(
            Uri.parse('$root/auth/logout'),
            headers: _buildHeaders(accessToken: token, jsonContent: true),
            body: json.encode({'revoke_all': revokeAll}),
          ),
        );
      }
    } catch (_) {
      // Vẫn xóa phiên cục bộ nếu thiết bị đang ngoại tuyến
    } finally {
      await _storage.clearSession();
    }
  }

  static Future<AuthUser> fetchCurrentUser() async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(Uri.parse('$root/auth/me'), headers: headers),
    );
    if (res.statusCode == 200) {
      final user = AuthUser.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveUser(user);
      return user;
    }
    throw Exception(_extractError(res, 'Phiên đăng nhập không hợp lệ'));
  }

  static Future<AuthUser> updateProfile({
    String? fullName,
    String? avatarData,
    bool clearAvatar = false,
  }) async {
    final payload = <String, dynamic>{};
    if (fullName != null && fullName.trim().isNotEmpty) {
      payload['full_name'] = fullName.trim();
    }
    if (clearAvatar) {
      payload['clear_avatar'] = true;
    } else if (avatarData != null) {
      payload['avatar_data'] = avatarData;
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/auth/me'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      final user = AuthUser.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
      await _storage.saveUser(user);
      return user;
    }
    throw Exception(_extractError(res, 'Không thể cập nhật hồ sơ'));
  }

  static Future<AuthUser> changePassword({
    String? currentPassword,
    required String newPassword,
  }) async {
    final payload = <String, dynamic>{'new_password': newPassword};
    if (currentPassword != null && currentPassword.isNotEmpty) {
      payload['current_password'] = currentPassword;
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/auth/me/change-password'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      final body = Map<String, dynamic>.from(_decodeBody(res) as Map);
      final access = body['access_token']?.toString();
      final refresh = body['refresh_token']?.toString();
      if (access != null &&
          access.isNotEmpty &&
          refresh != null &&
          refresh.isNotEmpty) {
        await _storage.saveTokens(
          accessToken: access,
          refreshToken: refresh,
        );
      }
      final user = AuthUser.fromJson(
        Map<String, dynamic>.from(body['user'] as Map),
      );
      await _storage.saveUser(user);
      return user;
    }
    throw Exception(_extractError(res, 'Không thể đổi mật khẩu'));
  }

  static Future<Map<String, dynamic>> exportPersonalData() async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/auth/me/export-data'),
        headers: headers,
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể xuất dữ liệu cá nhân'));
  }

  static Future<OtpChallengeResponse> requestDeleteAccountOtp() async {
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/auth/me/delete-otp'),
        headers: headers,
      ),
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      return OtpChallengeResponse.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    if (res.statusCode == 429) {
      final retryAfter = res.headers['retry-after']?.trim();
      final fallback = (retryAfter != null && retryAfter.isNotEmpty)
          ? 'Vui lòng chờ $retryAfter giây trước khi gửi lại mã OTP.'
          : 'Bạn thao tác quá nhanh, vui lòng thử lại sau.';
      throw Exception(_extractError(res, fallback));
    }
    throw Exception(
      _extractError(res, 'Không thể gửi mã OTP xác nhận xóa tài khoản'),
    );
  }

  static Future<Map<String, dynamic>> deleteOwnAccount({
    required String confirmationText,
    String? password,
    String? otpCode,
    bool keepAnonymizedSoilData = false,
  }) async {
    final payload = <String, dynamic>{
      'confirmation_text': confirmationText,
      if (password != null && password.isNotEmpty) 'password': password,
      if (otpCode != null && otpCode.isNotEmpty) 'otp_code': otpCode,
      'keep_anonymized_soil_data': keepAnonymizedSoilData,
    };
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/auth/me/delete'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
      timeout: const Duration(seconds: 15),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(
      _extractError(
        res,
        'Không thể xóa tài khoản. Vui lòng kiểm tra thông tin xác nhận.',
      ),
    );
  }

  static Future<MyDevicesSummary> fetchMyDevices() async {
    final res = await _authorizedRequest(
      (root, headers) =>
          _client.get(Uri.parse('$root/devices/my'), headers: headers),
    );
    if (res.statusCode == 200) {
      return MyDevicesSummary.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không tải được danh sách máy đo'));
  }

  static Future<OwnedDevice> claimDevice({
    required String claimCode,
    String? deviceId,
  }) async {
    final payload = <String, dynamic>{'claim_code': claimCode.trim()};
    if (deviceId != null && deviceId.trim().isNotEmpty) {
      payload['device_id'] = deviceId.trim();
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/devices/claim'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200 || res.statusCode == 201) {
      return OwnedDevice.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể kết nối máy đo'));
  }

  static Future<void> unbindDevice(String deviceId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/devices/${_encodeSeg(deviceId)}/unbind'),
        headers: headers,
      ),
    );
    if (res.statusCode != 200) {
      throw Exception(_extractError(res, 'Không thể hủy kết nối máy đo'));
    }
  }

  // =========================================================================
  // TELEMETRY, AI, FARMS, MAP & WI-FI
  // =========================================================================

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

  static Future<SoilData?> fetchLatestTelemetry({String? deviceId}) async {
    final query = (deviceId != null && deviceId.isNotEmpty)
        ? '?device_id=${_encodeSeg(deviceId)}'
        : '';
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/telemetry/latest$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      return parseLatestTelemetryJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Server phản hồi lỗi'));
  }

  static int _parseTotalCountHeader(http.Response res, int fallback) {
    final raw = res.headers['x-total-count'];
    if (raw == null || raw.trim().isEmpty) return fallback;
    return int.tryParse(raw.trim()) ?? fallback;
  }

  static Future<PagedResult<SoilData>> fetchTelemetryHistoryPage({
    String? deviceId,
    int page = 1,
    int pageSize = 10,
    int? zoneId,
  }) async {
    final safePage = page < 1 ? 1 : page;
    final offset = (safePage - 1) * pageSize;
    final params = <String, String>{
      'limit': pageSize.toString(),
      'offset': offset.toString(),
    };
    if (deviceId != null && deviceId.isNotEmpty) {
      params['device_id'] = deviceId;
    }
    if (zoneId != null) {
      params['zone_id'] = zoneId.toString();
    }
    final query = Uri(queryParameters: params).query;
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/telemetry/history?$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      final items = list
          .map((item) => SoilData.fromJson(Map<String, dynamic>.from(item as Map)))
          .toList();
      final total = _parseTotalCountHeader(res, offset + items.length);
      return PagedResult<SoilData>(
        items: items,
        totalCount: total,
        page: safePage,
        pageSize: pageSize,
      );
    }
    throw Exception(_extractError(res, 'Không thể tải lịch sử'));
  }

  static Future<List<SoilData>> fetchTelemetryHistory({
    String? deviceId,
    int limit = 15,
  }) async {
    final paged = await fetchTelemetryHistoryPage(
      deviceId: deviceId,
      page: 1,
      pageSize: limit,
    );
    return paged.items;
  }

  static Future<AiRecommendation?> fetchAiRecommendation({
    required String deviceId,
    int? zoneId,
  }) async {
    if (deviceId.isEmpty) return null;
    final query = zoneId != null ? '?zone_id=$zoneId' : '';
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/recommendations/${_encodeSeg(deviceId)}$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final data = Map<String, dynamic>.from(_decodeBody(res) as Map);
      if (data['status'] == 'NO_DATA' || data['ai_evaluation'] == null) {
        return null;
      }
      return AiRecommendation.fromJson(data);
    }
    return null;
  }

  /// Parse an toàn header `Retry-After` (hỗ trợ cả số giây lẫn HTTP-date; trả null nếu chuỗi lạ).
  static int? parseRetryAfterSeconds(String? rawHeader) {
    final trimmed = rawHeader?.trim();
    if (trimmed == null || trimmed.isEmpty) return null;
    final asInt = int.tryParse(trimmed);
    if (asInt != null) {
      return asInt > 0 ? asInt.clamp(1, 300) : null;
    }
    try {
      final dt = HttpDate.parse(trimmed);
      final diff = dt.difference(DateTime.now().toUtc()).inSeconds;
      return diff > 0 ? diff.clamp(1, 300) : null;
    } catch (_) {
      return null;
    }
  }

  /// Nạp danh sách 7 preset loại đất thực địa từ `GET /api/v1/soil-ai/stages` để đồng bộ với Backend.
  static Future<List<SoilTypeOption>> fetchSoilTexturePresets() async {
    try {
      final res = await _authorizedRequest(
        (root, headers) => _client.get(
          Uri.parse('$root/soil-ai/stages'),
          headers: headers,
        ),
      );
      if (res.statusCode == 200) {
        final body = Map<String, dynamic>.from(_decodeBody(res) as Map);
        final rawList = body['soil_texture_presets'];
        if (rawList is List && rawList.isNotEmpty) {
          final parsed = rawList
              .whereType<Map>()
              .map((e) => SoilTypeOption.fromJson(Map<String, dynamic>.from(e)))
              .where((o) => o.soilTypeId != null)
              .toList(growable: false);
          if (parsed.isNotEmpty) {
            SoilTypeCatalog.updateFromMetadata(parsed);
            return parsed;
          }
        }
      }
    } catch (_) {
      // Giữ nguyên danh mục tĩnh cục bộ khi offline hoặc máy chủ cũ chưa có trường này.
    }
    return SoilTypeCatalog.currentOptions
        .where((o) => o.soilTypeId != null)
        .toList(growable: false);
  }

  static Future<GeminiMeta?> triggerGeminiAnalysis(int evaluationId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/recommendations/$evaluationId/gemini-analyze'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200 || res.statusCode == 202) {
      final body = Map<String, dynamic>.from(_decodeBody(res) as Map);
      final rawMeta = body['gemini_meta'];
      if (rawMeta is Map) {
        return GeminiMeta.fromJson(Map<String, dynamic>.from(rawMeta));
      }
      return const GeminiMeta(status: 'PENDING');
    }
    if (res.statusCode == 429) {
      final retrySec = parseRetryAfterSeconds(res.headers['retry-after']);
      final fallback = retrySec != null
          ? 'Gemini AI đang tạm nghỉ chống quá tải (vui lòng thử lại sau $retrySec giây). Kết quả AI Nội bộ vẫn sẵn sàng.'
          : 'Gemini AI đang tạm nghỉ chống quá tải. Vui lòng thử lại sau ít giây — kết quả AI Nội bộ vẫn sẵn sàng.';
      final detail = _extractError(res, fallback);
      final msg = detail.contains('AI Nội bộ')
          ? detail
          : '$detail Kết quả AI Nội bộ vẫn sẵn sàng.';
      throw Exception(msg);
    }
    throw Exception(_extractError(res, 'Không thể yêu cầu Gemini AI phân tích'));
  }

  static Future<List<MeasurementSession>> fetchSessions({
    required String deviceId,
  }) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/sessions/?device_id=${_encodeSeg(deviceId)}'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list
          .map(
            (e) => MeasurementSession.fromJson(
              Map<String, dynamic>.from(e as Map),
            ),
          )
          .toList();
    }
    throw Exception(_extractError(res, 'Không thể tải danh sách phiên đo'));
  }

  static Future<List<FarmZoneItem>> fetchAllZones() async {
    final zRes = await _authorizedRequest(
      (root, headers) =>
          _client.get(Uri.parse('$root/farms/zones'), headers: headers),
    );
    if (zRes.statusCode != 200) {
      throw Exception(_extractError(zRes, 'Không tải được danh sách vùng'));
    }
    final zones = _decodeBody(zRes) as List<dynamic>;
    return zones
        .map((z) => FarmZoneItem.fromJson(Map<String, dynamic>.from(z as Map)))
        .toList();
  }

  static Future<FarmZoneItem> createQuickZone(
    String zoneName, {
    String? cropType,
    String? soilType,
  }) async {
    final cleanedCrop = cropType?.trim();
    final cleanedSoil = soilType?.trim();
    final quickRes = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/zones/quick'),
        headers: headers,
        body: json.encode({
          'name': zoneName.trim(),
          'crop_type':
              (cleanedCrop != null && cleanedCrop.isNotEmpty) ? cleanedCrop : null,
          'soil_type':
              (cleanedSoil != null && cleanedSoil.isNotEmpty) ? cleanedSoil : null,
        }),
      ),
      jsonContent: true,
    );
    if (quickRes.statusCode == 201) {
      return FarmZoneItem.fromJson(
        Map<String, dynamic>.from(_decodeBody(quickRes) as Map),
      );
    }
    if (quickRes.statusCode != 404) {
      throw Exception(_extractError(quickRes, 'Không tạo được lô/khu vực mới'));
    }

    // Fallback tương thích server cũ chưa có /farms/zones/quick
    final farmRes = await _authorizedRequest(
      (root, headers) => _client.get(Uri.parse('$root/farms/'), headers: headers),
    );
    int farmId;
    String farmName;
    final farms =
        farmRes.statusCode == 200 ? (_decodeBody(farmRes) as List<dynamic>) : [];
    if (farms.isNotEmpty) {
      final first = Map<String, dynamic>.from(farms.first as Map);
      farmId = (first['id'] as num).toInt();
      farmName = (first['name'] ?? 'Trang trại chính').toString();
    } else {
      final createFarm = await _authorizedRequest(
        (root, headers) => _client.post(
          Uri.parse('$root/farms/'),
          headers: headers,
          body: json.encode({'name': 'Trang trại chính', 'location': 'Việt Nam'}),
        ),
        jsonContent: true,
      );
      if (createFarm.statusCode != 201) {
        throw Exception(
          _extractError(createFarm, 'Không tạo được trang trại mặc định'),
        );
      }
      final created = Map<String, dynamic>.from(_decodeBody(createFarm) as Map);
      farmId = (created['id'] as num).toInt();
      farmName = (created['name'] ?? 'Trang trại chính').toString();
    }

    final zRes = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/$farmId/zones'),
        headers: headers,
        body: json.encode({
          'name': zoneName.trim(),
          if (cleanedCrop != null && cleanedCrop.isNotEmpty)
            'crop_type': cleanedCrop,
          if (cleanedSoil != null && cleanedSoil.isNotEmpty)
            'soil_type': cleanedSoil,
        }),
      ),
      jsonContent: true,
    );
    if (zRes.statusCode != 201) {
      throw Exception(_extractError(zRes, 'Không tạo được lô/khu vực mới'));
    }
    final zMap = Map<String, dynamic>.from(_decodeBody(zRes) as Map);
    return FarmZoneItem(
      id: (zMap['id'] as num).toInt(),
      farmId: farmId,
      farmName: farmName,
      name: (zMap['name'] ?? zoneName.trim()).toString(),
      cropType: zMap['crop_type']?.toString(),
      soilType: zMap['soil_type']?.toString(),
    );
  }

  static Future<FarmZoneItem> updateZone({
    required int zoneId,
    String? name,
    String? cropType,
    bool updateCropType = true,
    String? soilType,
    bool updateSoilType = false,
    String farmName = 'Vườn của tôi',
  }) async {
    final payload = <String, dynamic>{};
    if (name != null && name.trim().isNotEmpty) {
      payload['name'] = name.trim();
    }
    if (updateCropType) {
      final cleaned = cropType?.trim();
      payload['crop_type'] =
          (cleaned != null && cleaned.isNotEmpty) ? cleaned : '';
    }
    if (updateSoilType) {
      final cleanedSoil = soilType?.trim();
      payload['soil_type'] =
          (cleanedSoil != null && cleanedSoil.isNotEmpty) ? cleanedSoil : '';
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/farms/zones/$zoneId'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode != 200) {
      throw Exception(_extractError(res, 'Không cập nhật được thông tin lô'));
    }
    final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
    map.putIfAbsent('farm_name', () => farmName);
    return FarmZoneItem.fromJson(map);
  }

  static Future<void> deleteZone(int zoneId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.delete(
        Uri.parse('$root/farms/zones/$zoneId'),
        headers: headers,
      ),
    );
    if (res.statusCode != 200 && res.statusCode != 204) {
      throw Exception(_extractError(res, 'Không thể xóa lô vườn'));
    }
  }

  static Future<List<SoilData>> fetchUnpinnedMedians({
    String? deviceId,
    int limit = 20,
  }) async {
    final params = <String, String>{'limit': limit.toString()};
    if (deviceId != null && deviceId.isNotEmpty) {
      params['device_id'] = deviceId;
    }
    final query = Uri(queryParameters: params).query;
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/telemetry/unpinned-medians?$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list
          .map((item) => SoilData.fromJson(Map<String, dynamic>.from(item as Map)))
          .toList();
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
  }) async {
    final body = <String, dynamic>{
      'device_id': deviceId,
      'telemetry_record_id': telemetryRecordId,
      'zone_id': zoneId,
      'latitude': latitude,
      'longitude': longitude,
      'gps_accuracy_m': gpsAccuracyM,
      'point_label': pointLabel,
      'is_field_soil': true,
    };
    if (environmentLabel != null && environmentLabel.trim().isNotEmpty) {
      body['environment_label'] = environmentLabel.trim();
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/telemetry/pin-point'),
        headers: headers,
        body: json.encode(body),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể chốt điểm đo'));
  }

  static Future<int> removeSingleMapPoint(int recordId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.delete(
        Uri.parse('$root/map/points/$recordId'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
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
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/farms/devices/${_encodeSeg(deviceId)}/location'),
        headers: headers,
        body: json.encode({
          'deployment_mode': deploymentMode,
          'latitude': latitude,
          'longitude': longitude,
          'zone_id': zoneId,
        }),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể cập nhật vị trí thiết bị'));
  }

  static Future<Map<String, dynamic>> rebuildZoneBoundary({
    required int zoneId,
    String mode = 'convex_hull',
  }) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/zones/$zoneId/boundary/rebuild'),
        headers: headers,
        body: json.encode({'mode': mode}),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể dựng bản đồ diện tích'));
  }

  static Future<Map<String, dynamic>> setZoneBoundaryLock({
    required int zoneId,
    required bool locked,
  }) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/farms/zones/$zoneId/boundary/lock'),
        headers: headers,
        body: json.encode({'boundary_locked': locked}),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể cập nhật trạng thái khóa ranh giới'));
  }

  static Future<ZoneMapSummary> fetchZoneMapSummary(int zoneId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/farms/zones/$zoneId/map-summary'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      return ZoneMapSummary.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể tải bản đồ khu đất'));
  }

  static Future<DeviceControlState> fetchDeviceControl({
    required String deviceId,
  }) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse(
          '$root/farms/devices/${_encodeSeg(deviceId)}/control?heartbeat=false',
        ),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      return DeviceControlState.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể đọc trạng thái điều khiển máy đo'));
  }

  static Future<DeviceControlState> sendDeviceControl({
    required String deviceId,
    required String action,
    int? targetSampleCount,
    String? environmentLabel,
    double? latitude,
    double? longitude,
    double? locationAccuracyM,
    String? locationSource,
    String? locationLabel,
    int? zoneId,
    bool clientHasGps = false,
  }) async {
    final payload = <String, dynamic>{
      'action': action,
      'client_has_gps': clientHasGps,
      'environment_type': 'field_production',
      'is_field_soil': true,
    };
    if (targetSampleCount != null) {
      payload['target_sample_count'] = targetSampleCount;
    }
    if (environmentLabel != null) {
      payload['environment_label'] = environmentLabel;
    }
    if (latitude != null && longitude != null) {
      payload['latitude'] = latitude;
      payload['longitude'] = longitude;
    }
    if (locationAccuracyM != null &&
        locationAccuracyM.isFinite &&
        locationAccuracyM >= 0) {
      payload['location_accuracy_m'] = locationAccuracyM;
    }
    if (locationSource != null && locationSource.isNotEmpty) {
      payload['location_source'] = locationSource;
    }
    if (locationLabel != null && locationLabel.trim().isNotEmpty) {
      final trimmed = locationLabel.trim();
      payload['location_label'] =
          trimmed.length > 100 ? trimmed.substring(0, 100) : trimmed;
    }
    if (zoneId != null) {
      payload['zone_id'] = zoneId;
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/devices/${_encodeSeg(deviceId)}/control'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return DeviceControlState.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể gửi lệnh điều khiển máy đo'));
  }

  static Future<PagedResult<RawSoilData>> fetchRawTelemetryHistoryPage({
    String? deviceId,
    int page = 1,
    int pageSize = 10,
  }) async {
    final safePage = page < 1 ? 1 : page;
    final offset = (safePage - 1) * pageSize;
    final params = <String, String>{
      'limit': pageSize.toString(),
      'offset': offset.toString(),
    };
    if (deviceId != null && deviceId.isNotEmpty) {
      params['device_id'] = deviceId;
    }
    final query = Uri(queryParameters: params).query;
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/telemetry/raw/history?$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      final items = list
          .map((e) => RawSoilData.fromJson(Map<String, dynamic>.from(e as Map)))
          .toList();
      final total = _parseTotalCountHeader(res, offset + items.length);
      return PagedResult<RawSoilData>(
        items: items,
        totalCount: total,
        page: safePage,
        pageSize: pageSize,
      );
    }
    throw Exception(_extractError(res, 'Không thể tải dữ liệu đo thô'));
  }

  static Future<List<RawSoilData>> fetchRawTelemetryHistory({
    String? deviceId,
    int limit = 25,
  }) async {
    final paged = await fetchRawTelemetryHistoryPage(
      deviceId: deviceId,
      page: 1,
      pageSize: limit,
    );
    return paged.items;
  }

  static Future<int> deleteRawRecord(int rawId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.delete(
        Uri.parse('$root/telemetry/raw/$rawId'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
      return (map['deleted_count'] as num?)?.toInt() ?? 1;
    }
    throw Exception(_extractError(res, 'Không thể xóa mẫu thô #$rawId'));
  }

  static Future<int> deleteRawBulk({
    String? deviceId,
    String scope = 'unconsumed',
  }) async {
    final params = <String, String>{'scope': scope};
    if (deviceId != null && deviceId.isNotEmpty) {
      params['device_id'] = deviceId;
    }
    final query = Uri(queryParameters: params).query;
    final res = await _authorizedRequest(
      (root, headers) => _client.delete(
        Uri.parse('$root/telemetry/raw?$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final map = Map<String, dynamic>.from(_decodeBody(res) as Map);
      return (map['deleted_count'] as num?)?.toInt() ?? 0;
    }
    throw Exception(_extractError(res, 'Không thể xóa dữ liệu thô'));
  }

  static Future<WifiOverview> fetchDeviceWifiOverview({
    required String deviceId,
  }) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/farms/devices/${_encodeSeg(deviceId)}/wifi'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      return WifiOverview.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể tải trạng thái Wi-Fi'));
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
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/devices/${_encodeSeg(deviceId)}/wifi/commands'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return WifiCommandItem.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể gửi lệnh Wi-Fi'));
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
    final res = await _authorizedRequest(
      (root, headers) => _client.put(
        Uri.parse(
          '$root/batches/${_encodeSeg(deviceId)}/$controlEpoch/location-draft',
        ),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200 || res.statusCode == 201) {
      return SoilBatchItem.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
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
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/batches/$batchId/location'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return SoilBatchItem.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(
      _extractError(res, 'Không thể cập nhật vị trí cho lô đo #$batchId'),
    );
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
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/batches/unlocated?$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list
          .map(
            (item) =>
                SoilBatchItem.fromJson(Map<String, dynamic>.from(item as Map)),
          )
          .toList();
    }
    throw Exception(
      _extractError(res, 'Không thể tải danh sách lô chờ gắn vị trí'),
    );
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
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/map/survey-area?$query'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      return SurveyAreaData.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể tải dữ liệu vùng đã khảo sát'));
  }

  static Future<Map<String, dynamic>> syncOfflineBatches(
    List<Map<String, dynamic>> batches,
  ) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/telemetry/offline-sync'),
        headers: headers,
        body: json.encode({'batches': batches}),
      ),
      jsonContent: true,
      timeout: const Duration(seconds: 25),
    );
    if (res.statusCode == 200) {
      return Map<String, dynamic>.from(_decodeBody(res) as Map);
    }
    throw Exception(_extractError(res, 'Không thể đồng bộ dữ liệu đo ngoại tuyến'));
  }

  static Future<List<CropSeasonDetail>> fetchZoneSeasons(int zoneId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/farms/zones/$zoneId/seasons'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      final list = _decodeBody(res) as List<dynamic>;
      return list
          .whereType<Map>()
          .map((e) => CropSeasonDetail.fromJson(Map<String, dynamic>.from(e)))
          .toList();
    }
    throw Exception(_extractError(res, 'Không thể tải danh sách vụ mùa'));
  }

  static Future<CropSeasonDetail> startCropSeason({
    required int zoneId,
    required String cropId,
    String? seasonName,
    String? variety,
    String currentStage = 'seedling',
    DateTime? plantedAt,
    String? notes,
    bool closeExisting = false,
  }) async {
    final payload = <String, dynamic>{
      'crop_id': cropId,
      'current_stage': currentStage,
      'close_existing': closeExisting,
    };
    if (seasonName != null && seasonName.trim().isNotEmpty) {
      payload['season_name'] = seasonName.trim();
    }
    if (variety != null && variety.trim().isNotEmpty) {
      payload['variety'] = variety.trim();
    }
    if (plantedAt != null) {
      payload['planted_at'] = plantedAt.toUtc().toIso8601String();
    }
    if (notes != null && notes.trim().isNotEmpty) {
      payload['notes'] = notes.trim();
    }
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/zones/$zoneId/seasons'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 201 || res.statusCode == 200) {
      return CropSeasonDetail.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể bắt đầu vụ mùa mới'));
  }

  static Future<CropSeasonDetail> transitionSeasonStage({
    required int zoneId,
    required int seasonId,
    required String stage,
    String? note,
  }) async {
    final payload = <String, dynamic>{
      'stage': stage,
      if (note != null && note.trim().isNotEmpty) 'note': note.trim(),
    };
    final res = await _authorizedRequest(
      (root, headers) => _client.patch(
        Uri.parse('$root/farms/zones/$zoneId/seasons/$seasonId/stage'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return CropSeasonDetail.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể chuyển giai đoạn sinh trưởng'));
  }

  static Future<CropSeasonDetail> completeCropSeason({
    required int zoneId,
    required int seasonId,
    String status = 'COMPLETED',
    double? yieldKg,
    String? notes,
    bool clearZoneCrop = false,
  }) async {
    final payload = <String, dynamic>{
      'status': status,
      'clear_zone_crop': clearZoneCrop,
      'yield_kg': ?yieldKg,
      if (notes != null && notes.trim().isNotEmpty) 'notes': notes.trim(),
    };
    final res = await _authorizedRequest(
      (root, headers) => _client.post(
        Uri.parse('$root/farms/zones/$zoneId/seasons/$seasonId/complete'),
        headers: headers,
        body: json.encode(payload),
      ),
      jsonContent: true,
    );
    if (res.statusCode == 200) {
      return CropSeasonDetail.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể kết thúc vụ mùa'));
  }

  static Future<SeasonCompareReport> fetchSeasonComparison(int zoneId) async {
    final res = await _authorizedRequest(
      (root, headers) => _client.get(
        Uri.parse('$root/farms/zones/$zoneId/seasons/compare'),
        headers: headers,
      ),
    );
    if (res.statusCode == 200) {
      return SeasonCompareReport.fromJson(
        Map<String, dynamic>.from(_decodeBody(res) as Map),
      );
    }
    throw Exception(_extractError(res, 'Không thể tải báo cáo so sánh vụ mùa'));
  }
}
