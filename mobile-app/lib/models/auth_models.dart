import 'package:flutter/foundation.dart';

class AuthUser {
  final int id;
  final String email;
  final String fullName;
  final String? phone;
  final String? avatarData;
  final String role;
  final bool isActive;
  final String accountStatus;
  final bool emailVerified;
  final bool phoneVerified;
  final String preferredOtpChannel;
  final bool hasPassword;
  final DateTime? createdAt;

  const AuthUser({
    required this.id,
    required this.email,
    required this.fullName,
    this.phone,
    this.avatarData,
    required this.role,
    required this.isActive,
    this.accountStatus = 'ACTIVE',
    this.emailVerified = false,
    this.phoneVerified = false,
    this.preferredOtpChannel = 'email',
    this.hasPassword = true,
    this.createdAt,
  });

  bool get isAdmin =>
      role.toUpperCase() == 'ADMIN' || role.toUpperCase() == 'SUPER_ADMIN';

  bool get isStaff => isAdmin || role.toUpperCase() == 'TECHNICIAN';

  AuthUser copyWith({
    String? fullName,
    String? phone,
    String? avatarData,
    bool clearAvatar = false,
    bool? hasPassword,
  }) {
    return AuthUser(
      id: id,
      email: email,
      fullName: fullName ?? this.fullName,
      phone: phone ?? this.phone,
      avatarData: clearAvatar ? null : (avatarData ?? this.avatarData),
      role: role,
      isActive: isActive,
      accountStatus: accountStatus,
      emailVerified: emailVerified,
      phoneVerified: phoneVerified,
      preferredOtpChannel: preferredOtpChannel,
      hasPassword: hasPassword ?? this.hasPassword,
      createdAt: createdAt,
    );
  }

  factory AuthUser.fromJson(Map<String, dynamic> json) {
    return AuthUser(
      id: (json['id'] as num).toInt(),
      email: (json['email'] ?? '').toString(),
      fullName: (json['full_name'] ?? '').toString(),
      phone: json['phone']?.toString(),
      avatarData: json['avatar_data']?.toString(),
      role: (json['role'] ?? 'USER').toString(),
      isActive: json['is_active'] != false,
      accountStatus: (json['account_status'] ?? 'ACTIVE').toString(),
      emailVerified: json['email_verified'] == true,
      phoneVerified: json['phone_verified'] == true,
      preferredOtpChannel: (json['preferred_otp_channel'] ?? 'email').toString(),
      hasPassword: json['has_password'] != false,
      createdAt: json['created_at'] != null
          ? DateTime.tryParse(json['created_at'].toString())?.toLocal()
          : null,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'email': email,
        'full_name': fullName,
        'phone': phone,
        'avatar_data': avatarData,
        'role': role,
        'is_active': isActive,
        'account_status': accountStatus,
        'email_verified': emailVerified,
        'phone_verified': phoneVerified,
        'preferred_otp_channel': preferredOtpChannel,
        'has_password': hasPassword,
        if (createdAt != null) 'created_at': createdAt!.toUtc().toIso8601String(),
      };
}

class FirebaseWebConfig {
  final String apiKey;
  final String authDomain;
  final String projectId;
  final String appId;
  final String messagingSenderId;

  const FirebaseWebConfig({
    required this.apiKey,
    required this.authDomain,
    required this.projectId,
    required this.appId,
    required this.messagingSenderId,
  });

  bool get isComplete =>
      apiKey.isNotEmpty &&
      authDomain.isNotEmpty &&
      projectId.isNotEmpty &&
      appId.isNotEmpty &&
      messagingSenderId.isNotEmpty;

  static FirebaseWebConfig? tryFromJson(dynamic raw) {
    if (raw is! Map) return null;
    final map = Map<String, dynamic>.from(raw);
    final cfg = FirebaseWebConfig(
      apiKey: (map['api_key'] ?? '').toString().trim(),
      authDomain: (map['auth_domain'] ?? '').toString().trim(),
      projectId: (map['project_id'] ?? '').toString().trim(),
      appId: (map['app_id'] ?? '').toString().trim(),
      messagingSenderId: (map['messaging_sender_id'] ?? '').toString().trim(),
    );
    return cfg.isComplete ? cfg : null;
  }
}

class FirebaseMobileConfig {
  final String projectId;
  final String messagingSenderId;
  final String? androidApiKey;
  final String? androidAppId;
  final String? iosApiKey;
  final String? iosAppId;
  final String? iosBundleId;

  const FirebaseMobileConfig({
    required this.projectId,
    required this.messagingSenderId,
    this.androidApiKey,
    this.androidAppId,
    this.iosApiKey,
    this.iosAppId,
    this.iosBundleId,
  });

  bool get hasAndroidConfig =>
      projectId.isNotEmpty &&
      messagingSenderId.isNotEmpty &&
      (androidApiKey?.isNotEmpty ?? false) &&
      (androidAppId?.isNotEmpty ?? false);

  bool get hasIosConfig =>
      projectId.isNotEmpty &&
      messagingSenderId.isNotEmpty &&
      (iosApiKey?.isNotEmpty ?? false) &&
      (iosAppId?.isNotEmpty ?? false);

  static String? _trimOrNull(dynamic value) {
    final s = value?.toString().trim();
    return (s != null && s.isNotEmpty) ? s : null;
  }

  static FirebaseMobileConfig? tryFromJson(dynamic raw) {
    if (raw is! Map) return null;
    final map = Map<String, dynamic>.from(raw);
    final projectId = (map['project_id'] ?? '').toString().trim();
    final messagingSenderId =
        (map['messaging_sender_id'] ?? '').toString().trim();
    if (projectId.isEmpty || messagingSenderId.isEmpty) return null;
    return FirebaseMobileConfig(
      projectId: projectId,
      messagingSenderId: messagingSenderId,
      androidApiKey: _trimOrNull(map['android_api_key']),
      androidAppId: _trimOrNull(map['android_app_id']),
      iosApiKey: _trimOrNull(map['ios_api_key']),
      iosAppId: _trimOrNull(map['ios_app_id']),
      iosBundleId: _trimOrNull(map['ios_bundle_id']),
    );
  }
}

class AuthConfig {
  final bool emailEnabled;
  final bool smsEnabled;
  final String smsProvider;
  final bool googleEnabled;
  final String? googleWebClientId;
  final int otpExpireSeconds;
  final FirebaseWebConfig? firebaseWebConfig;
  final FirebaseMobileConfig? firebaseMobileConfig;

  const AuthConfig({
    required this.emailEnabled,
    required this.smsEnabled,
    this.smsProvider = 'firebase',
    required this.googleEnabled,
    this.googleWebClientId,
    this.otpExpireSeconds = 300,
    this.firebaseWebConfig,
    this.firebaseMobileConfig,
  });

  const AuthConfig.fallback()
      : emailEnabled = true,
        smsEnabled = false,
        smsProvider = 'firebase',
        googleEnabled = false,
        googleWebClientId = null,
        otpExpireSeconds = 300,
        firebaseWebConfig = null,
        firebaseMobileConfig = null;

  bool get isFirebaseSmsConfiguredForCurrentPlatform {
    if (!smsEnabled || smsProvider.toLowerCase() != 'firebase') return false;
    if (kIsWeb) {
      return firebaseWebConfig != null && firebaseWebConfig!.isComplete;
    }
    if (defaultTargetPlatform == TargetPlatform.android) {
      return firebaseMobileConfig?.hasAndroidConfig == true;
    }
    if (defaultTargetPlatform == TargetPlatform.iOS) {
      return firebaseMobileConfig?.hasIosConfig == true;
    }
    return false;
  }

  factory AuthConfig.fromJson(Map<String, dynamic> json) {
    final rawClientId = json['google_web_client_id']?.toString().trim();
    final rawProvider = json['sms_provider']?.toString().trim();
    return AuthConfig(
      emailEnabled: json['email_enabled'] == true,
      smsEnabled: json['sms_enabled'] == true,
      smsProvider:
          (rawProvider != null && rawProvider.isNotEmpty) ? rawProvider : 'firebase',
      googleEnabled: json['google_enabled'] == true,
      googleWebClientId:
          (rawClientId != null && rawClientId.isNotEmpty) ? rawClientId : null,
      otpExpireSeconds: (json['otp_expire_seconds'] as num?)?.toInt() ?? 300,
      firebaseWebConfig:
          FirebaseWebConfig.tryFromJson(json['firebase_web_config']),
      firebaseMobileConfig:
          FirebaseMobileConfig.tryFromJson(json['firebase_mobile_config']),
    );
  }
}

class OtpChallengeResponse {
  final bool requiresVerification;
  final String channel;
  final String provider;
  final String? phoneE164;
  final String maskedDestination;
  final int expiresInSeconds;
  final int resendAfterSeconds;
  final String message;

  const OtpChallengeResponse({
    this.requiresVerification = true,
    required this.channel,
    this.provider = 'email_smtp',
    this.phoneE164,
    required this.maskedDestination,
    required this.expiresInSeconds,
    required this.resendAfterSeconds,
    required this.message,
  });

  factory OtpChallengeResponse.fromJson(Map<String, dynamic> json) {
    final rawProvider = json['provider']?.toString().trim();
    final rawPhone = json['phone_e164']?.toString().trim();
    return OtpChallengeResponse(
      requiresVerification: json['requires_verification'] != false,
      channel: (json['channel'] ?? 'email').toString(),
      provider: (rawProvider != null && rawProvider.isNotEmpty)
          ? rawProvider
          : 'email_smtp',
      phoneE164: (rawPhone != null && rawPhone.isNotEmpty) ? rawPhone : null,
      maskedDestination: (json['masked_destination'] ?? '').toString(),
      expiresInSeconds: (json['expires_in_seconds'] as num?)?.toInt() ?? 300,
      resendAfterSeconds: (json['resend_after_seconds'] as num?)?.toInt() ?? 60,
      message: (json['message'] ?? '').toString(),
    );
  }
}

class AuthTokenResponse {
  final String accessToken;
  final String refreshToken;
  final String tokenType;
  final int expiresIn;
  final AuthUser user;

  const AuthTokenResponse({
    required this.accessToken,
    required this.refreshToken,
    required this.tokenType,
    required this.expiresIn,
    required this.user,
  });

  factory AuthTokenResponse.fromJson(Map<String, dynamic> json) {
    return AuthTokenResponse(
      accessToken: (json['access_token'] ?? '').toString(),
      refreshToken: (json['refresh_token'] ?? '').toString(),
      tokenType: (json['token_type'] ?? 'bearer').toString(),
      expiresIn: (json['expires_in'] as num?)?.toInt() ?? 1800,
      user: AuthUser.fromJson(Map<String, dynamic>.from(json['user'] as Map)),
    );
  }
}

class OwnedDevice {
  final int id;
  final String deviceId;
  final String name;
  final int? zoneId;
  final String? firmwareVersion;
  final String deploymentMode;
  final double? latitude;
  final double? longitude;
  final bool isMeasuring;
  final bool isActive;
  final bool isOnline;
  final DateTime? lastSeenAt;
  final DateTime? claimedAt;
  final Map<String, dynamic> calibrationConfig;

  const OwnedDevice({
    required this.id,
    required this.deviceId,
    required this.name,
    this.zoneId,
    this.firmwareVersion,
    this.deploymentMode = 'PORTABLE',
    this.latitude,
    this.longitude,
    required this.isMeasuring,
    required this.isActive,
    required this.isOnline,
    this.lastSeenAt,
    this.claimedAt,
    this.calibrationConfig = const {},
  });

  String get displayLabel => name.isNotEmpty ? '$name ($deviceId)' : deviceId;

  factory OwnedDevice.fromJson(Map<String, dynamic> json) {
    final rawCal = json['calibration_config'];
    return OwnedDevice(
      id: (json['id'] as num?)?.toInt() ?? 0,
      deviceId: (json['device_id'] ?? '').toString(),
      name: (json['name'] ?? json['device_id'] ?? '').toString(),
      zoneId: (json['zone_id'] as num?)?.toInt(),
      firmwareVersion: json['firmware_version']?.toString(),
      deploymentMode: (json['deployment_mode'] ?? 'PORTABLE').toString(),
      latitude: (json['latitude'] as num?)?.toDouble(),
      longitude: (json['longitude'] as num?)?.toDouble(),
      isMeasuring: json['is_measuring'] == true,
      isActive: json['is_active'] != false,
      isOnline: json['is_online'] == true,
      lastSeenAt: json['last_seen_at'] != null
          ? DateTime.tryParse(json['last_seen_at'].toString())?.toLocal()
          : null,
      claimedAt: json['claimed_at'] != null
          ? DateTime.tryParse(json['claimed_at'].toString())?.toLocal()
          : null,
      calibrationConfig: rawCal is Map
          ? Map<String, dynamic>.from(rawCal)
          : const {},
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'device_id': deviceId,
        'name': name,
        'zone_id': zoneId,
        'firmware_version': firmwareVersion,
        'deployment_mode': deploymentMode,
        'latitude': latitude,
        'longitude': longitude,
        'is_measuring': isMeasuring,
        'is_active': isActive,
        'is_online': isOnline,
        if (lastSeenAt != null) 'last_seen_at': lastSeenAt!.toUtc().toIso8601String(),
        if (claimedAt != null) 'claimed_at': claimedAt!.toUtc().toIso8601String(),
        'calibration_config': calibrationConfig,
      };
}

class MyDevicesSummary {
  final List<OwnedDevice> devices;
  final bool hasHistoricalData;
  final int historicalFarmCount;
  final int historicalRecordCount;

  const MyDevicesSummary({
    required this.devices,
    required this.hasHistoricalData,
    this.historicalFarmCount = 0,
    this.historicalRecordCount = 0,
  });

  factory MyDevicesSummary.fromJson(Map<String, dynamic> json) {
    final rawDevices = (json['devices'] as List<dynamic>?) ?? const [];
    return MyDevicesSummary(
      devices: rawDevices
          .whereType<Map>()
          .map((e) => OwnedDevice.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      hasHistoricalData: json['has_historical_data'] == true,
      historicalFarmCount: (json['historical_farm_count'] as num?)?.toInt() ?? 0,
      historicalRecordCount: (json['historical_record_count'] as num?)?.toInt() ?? 0,
    );
  }

  Map<String, dynamic> toJson() => {
        'devices': devices.map((d) => d.toJson()).toList(),
        'has_historical_data': hasHistoricalData,
        'historical_farm_count': historicalFarmCount,
        'historical_record_count': historicalRecordCount,
      };
}
