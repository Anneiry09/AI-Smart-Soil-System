import 'dart:convert';
import 'package:flutter_secure_storage/flutter_secure_storage.dart';
import '../models/auth_models.dart';

class AuthStorage {
  static const String _kAccessToken = 'smartsoil_access_token';
  static const String _kRefreshToken = 'smartsoil_refresh_token';
  static const String _kUserJson = 'smartsoil_user_json';
  static const String _kActiveDeviceId = 'smartsoil_active_device_id';

  final FlutterSecureStorage? _secure;
  final Map<String, String>? _memory;

  AuthStorage({FlutterSecureStorage? storage})
      : _secure = storage ??
            const FlutterSecureStorage(
              aOptions: AndroidOptions(encryptedSharedPreferences: true),
            ),
        _memory = null;

  AuthStorage.inMemory([Map<String, String>? initial])
      : _secure = null,
        _memory = Map<String, String>.from(initial ?? const {});

  Future<String?> _read(String key) async {
    if (_memory != null) return _memory[key];
    try {
      return await _secure!.read(key: key);
    } catch (_) {
      return null;
    }
  }

  Future<void> _write(String key, String? value) async {
    if (_memory != null) {
      if (value == null || value.isEmpty) {
        _memory.remove(key);
      } else {
        _memory[key] = value;
      }
      return;
    }
    try {
      if (value == null || value.isEmpty) {
        await _secure!.delete(key: key);
      } else {
        await _secure!.write(key: key, value: value);
      }
    } catch (_) {
      // Bỏ qua lỗi nền tảng khi chạy trên môi trường không hỗ trợ keystore
    }
  }

  Future<String?> readAccessToken() => _read(_kAccessToken);

  Future<String?> readRefreshToken() => _read(_kRefreshToken);

  Future<AuthUser?> readUser() async {
    final raw = await _read(_kUserJson);
    if (raw == null || raw.isEmpty) return null;
    try {
      return AuthUser.fromJson(Map<String, dynamic>.from(json.decode(raw) as Map));
    } catch (_) {
      return null;
    }
  }

  Future<String?> readActiveDeviceId() => _read(_kActiveDeviceId);

  Future<void> saveActiveDeviceId(String? deviceId) => _write(_kActiveDeviceId, deviceId);

  Future<void> saveTokens({
    required String accessToken,
    String? refreshToken,
  }) async {
    await _write(_kAccessToken, accessToken);
    if (refreshToken != null && refreshToken.isNotEmpty) {
      await _write(_kRefreshToken, refreshToken);
    }
  }

  Future<void> saveSession({
    required String accessToken,
    required String refreshToken,
    required AuthUser user,
  }) async {
    await _write(_kAccessToken, accessToken);
    await _write(_kRefreshToken, refreshToken);
    await _write(_kUserJson, json.encode(user.toJson()));
  }

  Future<void> saveUser(AuthUser user) => _write(_kUserJson, json.encode(user.toJson()));

  Future<void> clearSession() async {
    await _write(_kAccessToken, null);
    await _write(_kRefreshToken, null);
    await _write(_kUserJson, null);
    await _write(_kActiveDeviceId, null);
  }
}
