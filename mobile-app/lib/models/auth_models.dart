class AuthUser {
  final int id;
  final String email;
  final String fullName;
  final String? phone;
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

  factory AuthUser.fromJson(Map<String, dynamic> json) {
    return AuthUser(
      id: (json['id'] as num).toInt(),
      email: (json['email'] ?? '').toString(),
      fullName: (json['full_name'] ?? '').toString(),
      phone: json['phone']?.toString(),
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

class AuthConfig {
  final bool emailEnabled;
  final bool smsEnabled;
  final bool googleEnabled;
  final String? googleWebClientId;
  final int otpExpireSeconds;

  const AuthConfig({
    required this.emailEnabled,
    required this.smsEnabled,
    required this.googleEnabled,
    this.googleWebClientId,
    this.otpExpireSeconds = 300,
  });

  const AuthConfig.fallback()
      : emailEnabled = true,
        smsEnabled = false,
        googleEnabled = false,
        googleWebClientId = null,
        otpExpireSeconds = 300;

  factory AuthConfig.fromJson(Map<String, dynamic> json) {
    final rawClientId = json['google_web_client_id']?.toString().trim();
    return AuthConfig(
      emailEnabled: json['email_enabled'] == true,
      smsEnabled: json['sms_enabled'] == true,
      googleEnabled: json['google_enabled'] == true,
      googleWebClientId:
          (rawClientId != null && rawClientId.isNotEmpty) ? rawClientId : null,
      otpExpireSeconds: (json['otp_expire_seconds'] as num?)?.toInt() ?? 300,
    );
  }
}

class OtpChallengeResponse {
  final bool requiresVerification;
  final String channel;
  final String maskedDestination;
  final int expiresInSeconds;
  final int resendAfterSeconds;
  final String message;

  const OtpChallengeResponse({
    this.requiresVerification = true,
    required this.channel,
    required this.maskedDestination,
    required this.expiresInSeconds,
    required this.resendAfterSeconds,
    required this.message,
  });

  factory OtpChallengeResponse.fromJson(Map<String, dynamic> json) {
    return OtpChallengeResponse(
      requiresVerification: json['requires_verification'] != false,
      channel: (json['channel'] ?? 'email').toString(),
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
  });

  String get displayLabel => name.isNotEmpty ? '$name ($deviceId)' : deviceId;

  factory OwnedDevice.fromJson(Map<String, dynamic> json) {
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
    );
  }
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
}
