DateTime? _parseUtcTimestamp(dynamic raw) {
  if (raw == null) return null;
  final str = raw.toString().trim();
  if (str.isEmpty) return null;
  final hasTz = RegExp(r'(Z|[+-]\d{2}:?\d{2})$', caseSensitive: false).hasMatch(str);
  final clean = hasTz ? str : '${str}Z';
  return DateTime.tryParse(clean)?.toLocal();
}

String translateWifiErrorCode(String? code, [String? fallback]) {
  switch (code) {
    case 'not_found':
      return 'Không tìm thấy mạng Wi-Fi (kiểm tra tên SSID hoặc băng tần 2.4 GHz).';
    case 'auth_fail':
      return 'Sai mật khẩu Wi-Fi hoặc không xác thực được.';
    case 'backend_unreachable':
      return 'Kết nối được Wi-Fi nhưng không tới được máy chủ — ESP32 đã tự quay về mạng cũ.';
    case 'timeout':
      return 'Hết thời gian chờ thiết bị phản hồi.';
    case 'cannot_delete_last':
      return 'Không thể xóa mạng Wi-Fi duy nhất đang kết nối.';
    case 'invalid_password':
      return 'Mật khẩu Wi-Fi không hợp lệ (để trống hoặc dài 8–63 ký tự).';
    default:
      if (fallback != null && fallback.trim().isNotEmpty) return fallback;
      if (code != null && code.trim().isNotEmpty) return 'Mã lỗi: $code';
      return '';
  }
}

class WifiSavedNetwork {
  final String ssid;
  final int? rssi;
  final bool isConnected;

  const WifiSavedNetwork({
    required this.ssid,
    this.rssi,
    this.isConnected = false,
  });

  factory WifiSavedNetwork.fromJson(Map<String, dynamic> json) {
    return WifiSavedNetwork(
      ssid: (json['ssid'] ?? '').toString(),
      rssi: (json['rssi'] as num?)?.toInt(),
      isConnected: json['is_connected'] == true,
    );
  }
}

class WifiStatusInfo {
  final String? connectedSsid;
  final int? rssi;
  final String? apSsid;
  final List<WifiSavedNetwork> savedNetworks;
  final DateTime? updatedAt;

  const WifiStatusInfo({
    this.connectedSsid,
    this.rssi,
    this.apSsid,
    this.savedNetworks = const [],
    this.updatedAt,
  });

  factory WifiStatusInfo.fromJson(Map<String, dynamic> json) {
    final rawSaved = (json['saved_networks'] as List<dynamic>?) ?? const [];
    return WifiStatusInfo(
      connectedSsid: json['connected_ssid']?.toString(),
      rssi: (json['rssi'] as num?)?.toInt(),
      apSsid: json['ap_ssid']?.toString(),
      savedNetworks: rawSaved
          .whereType<Map>()
          .map((e) => WifiSavedNetwork.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      updatedAt: _parseUtcTimestamp(json['updated_at']),
    );
  }
}

class WifiCommandItem {
  final int id;
  final String deviceId;
  final String action;
  final String ssid;
  final bool confirmDisconnect;
  final String status;
  final String? errorCode;
  final String? errorMessage;
  final DateTime? createdAt;
  final DateTime? expiresAt;
  final DateTime? ackedAt;

  const WifiCommandItem({
    required this.id,
    required this.deviceId,
    required this.action,
    required this.ssid,
    this.confirmDisconnect = false,
    required this.status,
    this.errorCode,
    this.errorMessage,
    this.createdAt,
    this.expiresAt,
    this.ackedAt,
  });

  factory WifiCommandItem.fromJson(Map<String, dynamic> json) {
    return WifiCommandItem(
      id: (json['id'] as num?)?.toInt() ?? 0,
      deviceId: (json['device_id'] ?? 'ESP32_SOIL_01').toString(),
      action: (json['action'] ?? '').toString(),
      ssid: (json['ssid'] ?? '').toString(),
      confirmDisconnect: json['confirm_disconnect'] == true,
      status: (json['status'] ?? 'pending').toString(),
      errorCode: json['error_code']?.toString(),
      errorMessage: json['error_message']?.toString(),
      createdAt: _parseUtcTimestamp(json['created_at']),
      expiresAt: _parseUtcTimestamp(json['expires_at']),
      ackedAt: _parseUtcTimestamp(json['acked_at']),
    );
  }

  String get actionLabelVi {
    switch (action) {
      case 'add':
        return 'Thêm sẵn';
      case 'switch':
        return 'Đổi Wi-Fi';
      case 'forget':
        return 'Quên mạng';
      default:
        return action;
    }
  }

  String get statusLabelVi {
    switch (status) {
      case 'pending':
        return 'Chờ ESP32 nhận';
      case 'in_progress':
        return 'ESP32 đang xử lý';
      case 'succeeded':
        return 'Thành công';
      case 'failed':
        return 'Thất bại';
      case 'expired':
        return 'Hết hạn';
      default:
        return status;
    }
  }

  String get friendlyErrorVi => translateWifiErrorCode(errorCode, errorMessage);
}

class WifiOverview {
  final String deviceId;
  final WifiStatusInfo? wifiStatus;
  final WifiCommandItem? activeCommand;
  final List<WifiCommandItem> recentCommands;

  const WifiOverview({
    required this.deviceId,
    this.wifiStatus,
    this.activeCommand,
    this.recentCommands = const [],
  });

  factory WifiOverview.fromJson(Map<String, dynamic> json) {
    final rawStatus = json['wifi_status'];
    final rawActive = json['active_command'];
    final rawRecent = (json['recent_commands'] as List<dynamic>?) ?? const [];

    return WifiOverview(
      deviceId: (json['device_id'] ?? 'ESP32_SOIL_01').toString(),
      wifiStatus: rawStatus is Map
          ? WifiStatusInfo.fromJson(Map<String, dynamic>.from(rawStatus))
          : null,
      activeCommand: rawActive is Map
          ? WifiCommandItem.fromJson(Map<String, dynamic>.from(rawActive))
          : null,
      recentCommands: rawRecent
          .whereType<Map>()
          .map((e) => WifiCommandItem.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
    );
  }
}
