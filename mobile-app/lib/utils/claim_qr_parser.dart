import 'dart:convert';

final RegExp _prefixedCodePattern = RegExp(r'^NT-[A-Z0-9]{6,12}$');
final RegExp _bareCodePattern = RegExp(r'^[A-Z0-9]{6,12}$');

String? _normalizeClaimCode(String? raw) {
  if (raw == null) return null;
  final compact = raw.trim().toUpperCase().replaceAll(RegExp(r'\s+'), '');
  if (compact.isEmpty) return null;
  if (_prefixedCodePattern.hasMatch(compact)) {
    return compact;
  }
  if (_bareCodePattern.hasMatch(compact)) {
    return compact.startsWith('NT') && compact.length > 6
        ? 'NT-${compact.substring(2)}'
        : 'NT-$compact';
  }
  return null;
}

/// Giải mã payload mã QR hoặc mã nhập tay trên hộp máy đo.
/// Hỗ trợ:
/// 1. `smartsoil://claim?device_id=...&claim_code=...` (hoặc `&code=...`)
/// 2. JSON `{"device_id": "...", "claim_code": "..."}`
/// 3. Mã thuần `NT-8492K7` hoặc `8492K7`
({String? deviceId, String claimCode})? parseClaimQrPayload(String raw) {
  final trimmed = raw.trim();
  if (trimmed.isEmpty) return null;

  // 1. URI smartsoil://claim?...
  if (trimmed.toLowerCase().startsWith('smartsoil://')) {
    final uri = Uri.tryParse(trimmed);
    if (uri == null || uri.host.toLowerCase() != 'claim') return null;
    final code = _normalizeClaimCode(
      uri.queryParameters['claim_code'] ?? uri.queryParameters['code'],
    );
    if (code == null) return null;
    final rawDeviceId = uri.queryParameters['device_id']?.trim();
    return (
      deviceId: (rawDeviceId != null && rawDeviceId.isNotEmpty) ? rawDeviceId : null,
      claimCode: code,
    );
  }

  // 2. JSON object
  if (trimmed.startsWith('{') && trimmed.endsWith('}')) {
    try {
      final decoded = json.decode(trimmed);
      if (decoded is Map) {
        final map = Map<String, dynamic>.from(decoded);
        final code = _normalizeClaimCode(
          (map['claim_code'] ?? map['code'])?.toString(),
        );
        if (code == null) return null;
        final rawDeviceId = map['device_id']?.toString().trim();
        return (
          deviceId: (rawDeviceId != null && rawDeviceId.isNotEmpty) ? rawDeviceId : null,
          claimCode: code,
        );
      }
    } catch (_) {
      return null;
    }
  }

  // 3. Mã nhập tay thuần (loại bỏ URL / chuỗi WIFI QR / chuỗi rác)
  if (trimmed.contains('://') || trimmed.contains(':')) {
    return null;
  }
  final normalized = _normalizeClaimCode(trimmed);
  if (normalized == null) return null;
  return (deviceId: null, claimCode: normalized);
}
