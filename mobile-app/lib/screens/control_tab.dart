import 'package:flutter/material.dart';
import '../models/auth_models.dart';
import '../models/device_control.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';
import '../widgets/esp32_control_card.dart';
import '../widgets/wifi_control_card.dart';

class ControlTab extends StatelessWidget {
  final bool hasActiveDevice;
  final bool hasHistoricalData;
  final List<OwnedDevice> ownedDevices;
  final OwnedDevice? activeDevice;
  final ValueChanged<String>? onSelectDevice;
  final VoidCallback? onPairDevice;
  final VoidCallback? onUnbindDevice;
  final DeviceControlState? controlState;
  final bool isControlBusy;
  final List<FarmZoneItem> zones;
  final int? selectedZoneId;
  final ValueChanged<int?>? onZoneChanged;
  final String? gpsStatusText;
  final bool gpsLowConfidence;
  final String? gpsWarningText;
  final double? gpsAccuracyM;
  final bool gpsReducedAccuracy;
  final bool gpsAvailable;
  final WifiOverview? wifiOverview;
  final bool isWifiBusy;
  final Future<void> Function(
    String action,
    int? targetCount,
    bool isFieldSoil,
    String envLabel,
  ) onDeviceCommand;
  final Future<bool> Function(
    String action,
    String ssid,
    String? password,
    bool confirmDisconnect,
  )? onWifiCommand;
  final Future<void> Function() onRefresh;
  final bool isOfflineMode;
  final int offlinePendingCount;
  final int offlineRejectedCount;
  final String? connectedBleDeviceId;
  final VoidCallback? onMeasureOfflineBle;
  final VoidCallback? onDisconnectBle;
  final VoidCallback? onOpenOfflineQueue;

  const ControlTab({
    super.key,
    this.hasActiveDevice = true,
    this.hasHistoricalData = false,
    this.ownedDevices = const [],
    this.activeDevice,
    this.onSelectDevice,
    this.onPairDevice,
    this.onUnbindDevice,
    required this.controlState,
    required this.isControlBusy,
    this.zones = const [],
    this.selectedZoneId,
    this.onZoneChanged,
    this.gpsStatusText,
    this.gpsLowConfidence = false,
    this.gpsWarningText,
    this.gpsAccuracyM,
    this.gpsReducedAccuracy = false,
    this.gpsAvailable = true,
    this.wifiOverview,
    this.isWifiBusy = false,
    required this.onDeviceCommand,
    this.onWifiCommand,
    required this.onRefresh,
    this.isOfflineMode = false,
    this.offlinePendingCount = 0,
    this.offlineRejectedCount = 0,
    this.connectedBleDeviceId,
    this.onMeasureOfflineBle,
    this.onDisconnectBle,
    this.onOpenOfflineQueue,
  });

  Widget _buildDeviceOwnershipCard(BuildContext context) {
    if (!hasActiveDevice) {
      final isHistoryMode = hasHistoricalData;
      return SurfaceCard(
        padding: const EdgeInsets.all(16),
        backgroundColor: isHistoryMode ? AppColors.warningBg : AppColors.surface,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Icon(
                  isHistoryMode ? Icons.history_rounded : Icons.qr_code_scanner_rounded,
                  color: isHistoryMode ? AppColors.warningDot : AppColors.water,
                  size: 22,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    isHistoryMode
                        ? 'Thiết bị đã ngắt kết nối — Đang xem dữ liệu lịch sử'
                        : 'Chưa có máy đo được kết nối',
                    style: const TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              isHistoryMode
                  ? 'Các nút bấm đo trực tiếp tạm khóa. Quét mã QR trên hộp máy đo mới để tiếp tục đo ngoài vườn.'
                  : 'Quét mã QR dán trên hộp máy đo hoặc nhập mã ghép nối (ví dụ NT-8492K7) để bắt đầu sử dụng.',
              style: const TextStyle(
                fontSize: 13.5,
                color: AppColors.inkSecondary,
                height: 1.4,
              ),
            ),
            const SizedBox(height: 12),
            ElevatedButton.icon(
              style: ElevatedButton.styleFrom(
                minimumSize: const Size(double.infinity, 48),
                backgroundColor: AppColors.botanical,
                foregroundColor: Colors.white,
              ),
              onPressed: isOfflineMode ? null : onPairDevice,
              icon: const Icon(Icons.qr_code_scanner_rounded, size: 20),
              label: Text(
                isOfflineMode
                    ? 'Kết nối thiết bị (Cần có mạng)'
                    : 'Kết nối thiết bị (Quét QR)',
              ),
            ),
          ],
        ),
      );
    }

    final current = activeDevice ?? (ownedDevices.isNotEmpty ? ownedDevices.first : null);
    return SurfaceCard(
      padding: const EdgeInsets.all(14),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(Icons.memory_rounded, color: AppColors.botanical, size: 20),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  current?.displayLabel ?? 'Máy đo đang kết nối',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
              if (current != null)
                StatusPill(
                  label: current.isOnline ? 'Trực tuyến' : 'Ngoại tuyến',
                  tone: current.isOnline ? StatusTone.optimal : StatusTone.neutral,
                  showDot: true,
                ),
            ],
          ),
          if (ownedDevices.length > 1 && current != null) ...[
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              key: ValueKey<String>('dev-${current.deviceId}-${ownedDevices.length}'),
              initialValue: current.deviceId,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Chọn máy đo đang thao tác',
                contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: 10),
              ),
              items: ownedDevices
                  .map(
                    (d) => DropdownMenuItem<String>(
                      value: d.deviceId,
                      child: Text(
                        d.displayLabel,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  )
                  .toList(),
              onChanged: (val) {
                if (val != null) onSelectDevice?.call(val);
              },
            ),
          ],
          const SizedBox(height: 10),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              if (onPairDevice != null)
                OutlinedButton.icon(
                  onPressed: isOfflineMode ? null : onPairDevice,
                  icon: const Icon(Icons.qr_code_scanner_rounded, size: 18),
                  label: Text(
                    isOfflineMode
                        ? 'Kết nối thêm máy (Cần mạng)'
                        : 'Kết nối thêm máy',
                  ),
                ),
              if (onUnbindDevice != null)
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.dangerInk,
                    side: const BorderSide(color: AppColors.dangerBorder),
                  ),
                  onPressed: isOfflineMode ? null : onUnbindDevice,
                  icon: const Icon(Icons.link_off_rounded, size: 18),
                  label: const Text('Hủy kết nối thiết bị'),
                ),
            ],
          ),
        ],
      ),
    );
  }

  Widget _buildOfflineBleCard(BuildContext context) {
    final totalQueueCount = offlinePendingCount + offlineRejectedCount;
    final bleConnected =
        connectedBleDeviceId != null && connectedBleDeviceId!.isNotEmpty;
    return SurfaceCard(
      padding: const EdgeInsets.all(14),
      backgroundColor: isOfflineMode ? AppColors.warningBg : AppColors.surface,
      accentBorderLeft: bleConnected
          ? AppColors.botanical
          : (isOfflineMode ? AppColors.warningDot : AppColors.water),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Icon(
                bleConnected
                    ? Icons.bluetooth_connected_rounded
                    : Icons.bluetooth_audio_rounded,
                color: bleConnected
                    ? AppColors.botanical
                    : (isOfflineMode ? AppColors.warningDot : AppColors.water),
                size: 20,
              ),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'Đo ngoài rẫy không cần mạng (BLE)',
                  style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
            ],
          ),
          if (bleConnected) ...[
            const SizedBox(height: 8),
            Wrap(
              spacing: 8,
              runSpacing: 6,
              crossAxisAlignment: WrapCrossAlignment.center,
              children: [
                StatusPill(
                  label: 'Đang kết nối BLE: $connectedBleDeviceId',
                  tone: StatusTone.optimal,
                  showDot: true,
                ),
                if (onDisconnectBle != null)
                  TextButton.icon(
                    style: TextButton.styleFrom(
                      foregroundColor: AppColors.dangerInk,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 8,
                        vertical: 4,
                      ),
                      minimumSize: const Size(0, 32),
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    ),
                    onPressed: onDisconnectBle,
                    icon: const Icon(Icons.bluetooth_disabled_rounded, size: 16),
                    label: const Text(
                      'Ngắt BLE',
                      style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.w700),
                    ),
                  ),
              ],
            ),
          ],
          const SizedBox(height: 6),
          Text(
            bleConnected
                ? 'Đã giữ sẵn kết nối Bluetooth — bấm nút bên dưới để đo ngay điểm tiếp theo mà không cần quét lại.'
                : 'Kết nối trực tiếp máy đo qua Bluetooth, lưu tạm trên điện thoại và tự động đồng bộ khi có sóng 4G/Wi-Fi.',
            style: const TextStyle(
              fontSize: 13,
              color: AppColors.inkSecondary,
              height: 1.4,
            ),
          ),
          const SizedBox(height: 12),
          ElevatedButton.icon(
            style: ElevatedButton.styleFrom(
              minimumSize: const Size(double.infinity, 48),
              backgroundColor: AppColors.botanical,
              foregroundColor: Colors.white,
            ),
            onPressed: onMeasureOfflineBle,
            icon: Icon(
              bleConnected
                  ? Icons.sensors_rounded
                  : Icons.bluetooth_searching_rounded,
              size: 20,
            ),
            label: Text(
              bleConnected
                  ? 'Đo 1 điểm ngay (BLE đã kết nối)'
                  : 'Đo 1 điểm (Offline BLE)',
            ),
          ),
          if (totalQueueCount > 0 && onOpenOfflineQueue != null) ...[
            const SizedBox(height: 8),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(double.infinity, 44),
                foregroundColor: offlineRejectedCount > 0
                    ? AppColors.dangerInk
                    : AppColors.inkPrimary,
                side: BorderSide(
                  color: offlineRejectedCount > 0
                      ? AppColors.dangerBorder
                      : AppColors.borderStrong,
                ),
              ),
              onPressed: onOpenOfflineQueue,
              icon: const Icon(Icons.cloud_sync_rounded, size: 18),
              label: Text('Hàng đợi đồng bộ ($totalQueueCount)'),
            ),
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: onRefresh,
      color: AppColors.botanical,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
        children: [
          if (!hasActiveDevice || ownedDevices.isNotEmpty || onPairDevice != null || onUnbindDevice != null) ...[
            _buildDeviceOwnershipCard(context),
            const SizedBox(height: 16),
          ],
          if (hasActiveDevice) ...[
            _buildOfflineBleCard(context),
            const SizedBox(height: 16),
          ],
          Esp32ControlCard(
            state: hasActiveDevice ? controlState : null,
            isBusy: isControlBusy,
            isEnabled: hasActiveDevice && !isOfflineMode,
            isOfflineMode: isOfflineMode,
            zones: zones,
            selectedZoneId: selectedZoneId,
            onZoneChanged: onZoneChanged,
            gpsStatusText: gpsStatusText,
            gpsLowConfidence: gpsLowConfidence,
            gpsWarningText: gpsWarningText,
            gpsAccuracyM: gpsAccuracyM,
            gpsReducedAccuracy: gpsReducedAccuracy,
            gpsAvailable: gpsAvailable,
            onCommand: onDeviceCommand,
          ),
          const SizedBox(height: 16),
          WifiControlCard(
            overview: hasActiveDevice ? wifiOverview : null,
            isBusy: isWifiBusy || !hasActiveDevice || isOfflineMode,
            isOfflineMode: isOfflineMode,
            onWifiCommand: hasActiveDevice && !isOfflineMode && onWifiCommand != null
                ? onWifiCommand!
                : (String _, String _, String? _, bool _) async => false,
          ),
        ],
      ),
    );
  }
}
