import 'package:flutter/material.dart';
import '../models/auth_models.dart';
import '../models/device_control.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';
import '../utils/farmer_labels.dart';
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
  final VoidCallback? onSelectWorkingZone;
  final VoidCallback? onManageZones;
  final String? initialEnvironmentLabel;
  final ValueChanged<String>? onEnvironmentLabelChanged;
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
    this.onSelectWorkingZone,
    this.onManageZones,
    this.initialEnvironmentLabel,
    this.onEnvironmentLabelChanged,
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
    this.onDisconnectBle,
    this.onOpenOfflineQueue,
  });

  FarmZoneItem? get _activeZone {
    if (selectedZoneId == null) return null;
    for (final z in zones) {
      if (z.id == selectedZoneId) return z;
    }
    return null;
  }

  void _openWifiSheet(BuildContext context) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => SafeArea(
        top: false,
        child: ConstrainedBox(
          constraints: BoxConstraints(
            maxHeight: MediaQuery.of(ctx).size.height * 0.88,
          ),
          child: SingleChildScrollView(
            padding: EdgeInsets.fromLTRB(
              16,
              12,
              16,
              16 + MediaQuery.of(ctx).viewInsets.bottom,
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    const Expanded(
                      child: Text(
                        'Cài đặt Wi-Fi cho máy đo',
                        style: TextStyle(
                          fontSize: 16.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                    ),
                    IconButton(
                      tooltip: 'Đóng',
                      onPressed: () => Navigator.of(ctx).pop(),
                      icon: const Icon(Icons.close_rounded, size: 20),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                WifiControlCard(
                  overview: hasActiveDevice ? wifiOverview : null,
                  isBusy: isWifiBusy || !hasActiveDevice || isOfflineMode,
                  isOfflineMode: isOfflineMode,
                  onWifiCommand:
                      hasActiveDevice && !isOfflineMode && onWifiCommand != null
                          ? onWifiCommand!
                          : (String _, String _, String? _, bool _) async =>
                              false,
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  void _openContinuousMeasureSheet(BuildContext context) {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => SafeArea(
        top: false,
        child: SingleChildScrollView(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const Expanded(
                    child: Text(
                      'Đo tự động tại chỗ',
                      style: TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: 'Đóng',
                    onPressed: () => Navigator.of(ctx).pop(),
                    icon: const Icon(Icons.close_rounded, size: 20),
                  ),
                ],
              ),
              const SizedBox(height: 8),
              Esp32ControlCard(
                state: hasActiveDevice ? controlState : null,
                isBusy: isControlBusy,
                isEnabled: hasActiveDevice && !isOfflineMode,
                isOfflineMode: isOfflineMode,
                zones: zones,
                selectedZoneId: selectedZoneId,
                onZoneChanged: onZoneChanged,
                initialEnvironmentLabel: initialEnvironmentLabel,
                onEnvironmentLabelChanged: onEnvironmentLabelChanged,
                gpsStatusText: gpsStatusText,
                gpsLowConfidence: gpsLowConfidence,
                gpsWarningText: gpsWarningText,
                gpsAccuracyM: gpsAccuracyM,
                gpsReducedAccuracy: gpsReducedAccuracy,
                gpsAvailable: gpsAvailable,
                onCommand: (action, target, isField, env) async {
                  Navigator.of(ctx).pop();
                  await onDeviceCommand(action, target, isField, env);
                },
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _openManageDeviceSheet(BuildContext context) {
    final totalQueueCount = offlinePendingCount + offlineRejectedCount;
    final bleConnected =
        connectedBleDeviceId != null && connectedBleDeviceId!.isNotEmpty;

    showModalBottomSheet<void>(
      context: context,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => SafeArea(
        top: false,
        child: Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              Row(
                children: [
                  const Expanded(
                    child: Text(
                      'Đồng bộ & Quản lý thiết bị',
                      style: TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: 'Đóng',
                    onPressed: () => Navigator.of(ctx).pop(),
                    icon: const Icon(Icons.close_rounded, size: 20),
                  ),
                ],
              ),
              const SizedBox(height: 10),
              if (onOpenOfflineQueue != null) ...[
                ElevatedButton.icon(
                  style: ElevatedButton.styleFrom(
                    minimumSize: const Size(double.infinity, 48),
                    backgroundColor: AppColors.botanical,
                    foregroundColor: Colors.white,
                  ),
                  onPressed: () {
                    Navigator.of(ctx).pop();
                    onOpenOfflineQueue?.call();
                  },
                  icon: const Icon(Icons.cloud_sync_rounded, size: 20),
                  label: Text(
                    totalQueueCount > 0
                        ? 'Hàng đợi đồng bộ ($totalQueueCount chờ)'
                        : 'Xem hàng đợi đồng bộ ngoại tuyến',
                  ),
                ),
                const SizedBox(height: 10),
              ],
              if (bleConnected && onDisconnectBle != null) ...[
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(double.infinity, 46),
                    foregroundColor: AppColors.dangerInk,
                    side: const BorderSide(color: AppColors.dangerBorder),
                  ),
                  onPressed: () {
                    Navigator.of(ctx).pop();
                    onDisconnectBle?.call();
                  },
                  icon: const Icon(Icons.bluetooth_disabled_rounded, size: 19),
                  label: Text('Ngắt Bluetooth ($connectedBleDeviceId)'),
                ),
                const SizedBox(height: 10),
              ],
              if (onPairDevice != null) ...[
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(double.infinity, 46),
                  ),
                  onPressed: isOfflineMode
                      ? null
                      : () {
                          Navigator.of(ctx).pop();
                          onPairDevice?.call();
                        },
                  icon: const Icon(Icons.qr_code_scanner_rounded, size: 19),
                  label: Text(
                    isOfflineMode
                        ? 'Quét QR kết nối thêm máy (Cần mạng)'
                        : 'Quét QR kết nối thêm máy',
                  ),
                ),
                const SizedBox(height: 10),
              ],
              if (hasActiveDevice && onUnbindDevice != null)
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(double.infinity, 46),
                    foregroundColor: AppColors.dangerInk,
                    backgroundColor: AppColors.dangerBg,
                    side: const BorderSide(color: AppColors.dangerBorder),
                  ),
                  onPressed: isOfflineMode
                      ? null
                      : () {
                          Navigator.of(ctx).pop();
                          onUnbindDevice?.call();
                        },
                  icon: const Icon(Icons.link_off_rounded, size: 19),
                  label: const Text('Hủy kết nối thiết bị này'),
                ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildDeviceCard(BuildContext context) {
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
                  isHistoryMode
                      ? Icons.history_rounded
                      : Icons.qr_code_scanner_rounded,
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
                  ? 'Quét mã QR trên hộp máy đo mới để tiếp tục đo ngoài vườn.'
                  : 'Quét mã QR dán trên hộp máy đo hoặc nhập mã ghép nối để bắt đầu.',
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

    final current =
        activeDevice ?? (ownedDevices.isNotEmpty ? ownedDevices.first : null);
    final bleConnected =
        connectedBleDeviceId != null && connectedBleDeviceId!.isNotEmpty;
    final activeZone = _activeZone;

    return SurfaceCard(
      padding: const EdgeInsets.all(14),
      accentBorderLeft: bleConnected ? AppColors.water : AppColors.botanical,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              Container(
                width: 40,
                height: 40,
                decoration: BoxDecoration(
                  color: bleConnected ? AppColors.infoBg : AppColors.optimalBg,
                  borderRadius: BorderRadius.circular(11),
                ),
                child: Icon(
                  bleConnected
                      ? Icons.bluetooth_connected_rounded
                      : Icons.memory_rounded,
                  color: bleConnected ? AppColors.water : AppColors.botanical,
                  size: 21,
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      current?.displayLabel ?? 'Máy đo đang kết nối',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      bleConnected
                          ? 'Đang giữ kết nối Bluetooth (BLE)'
                          : (current?.isOnline == true
                              ? 'Sẵn sàng đo 1 chạm qua Wi-Fi'
                              : 'Ngoại tuyến Wi-Fi · Dùng nút Đo BLE khi ra vườn'),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.inkSecondary,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 6),
              StatusPill(
                label: bleConnected
                    ? 'BLE'
                    : (current?.isOnline == true ? 'Trực tuyến' : 'Ngoại tuyến'),
                tone: bleConnected
                    ? StatusTone.info
                    : (current?.isOnline == true
                        ? StatusTone.optimal
                        : StatusTone.neutral),
                showDot: true,
              ),
            ],
          ),
          if (ownedDevices.length > 1 && current != null) ...[
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              key: ValueKey<String>(
                'dev-${current.deviceId}-${ownedDevices.length}',
              ),
              initialValue: current.deviceId,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Đổi máy đo đang thao tác',
                contentPadding: EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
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
          InkWell(
            key: const Key('device-working-zone-row'),
            borderRadius: BorderRadius.circular(10),
            onTap: onSelectWorkingZone ?? onManageZones,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: AppColors.canvas,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: AppColors.border),
              ),
              child: Row(
                children: [
                  const Text(
                    'Lô đang đo:',
                    style: TextStyle(
                      fontSize: 13,
                      color: AppColors.inkSecondary,
                    ),
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      activeZone != null
                          ? '${activeZone.name} · ${CropCatalog.shortLabel(activeZone.cropType)}'
                          : 'Chưa chọn lô vườn',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      textAlign: TextAlign.right,
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w700,
                        color: activeZone != null
                            ? AppColors.botanical
                            : AppColors.warningInk,
                      ),
                    ),
                  ),
                  const SizedBox(width: 4),
                  const Icon(
                    Icons.chevron_right_rounded,
                    size: 18,
                    color: AppColors.inkMuted,
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildActionRow({
    required Key key,
    required IconData icon,
    required Color iconColor,
    required String title,
    required String subtitle,
    String? badge,
    VoidCallback? onTap,
  }) {
    return InkWell(
      key: key,
      onTap: onTap,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 13),
        child: Row(
          children: [
            Container(
              width: 36,
              height: 36,
              decoration: BoxDecoration(
                color: iconColor.withValues(alpha: 0.12),
                borderRadius: BorderRadius.circular(10),
              ),
              child: Icon(icon, size: 19, color: iconColor),
            ),
            const SizedBox(width: 12),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    title,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    subtitle,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 12.5,
                      color: AppColors.inkSecondary,
                    ),
                  ),
                ],
              ),
            ),
            if (badge != null) ...[
              const SizedBox(width: 8),
              StatusPill(label: badge, tone: StatusTone.warning),
            ],
            const SizedBox(width: 4),
            const Icon(
              Icons.chevron_right_rounded,
              size: 20,
              color: AppColors.inkMuted,
            ),
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final totalQueueCount = offlinePendingCount + offlineRejectedCount;
    final bool isContinuousRunning =
        controlState?.isMeasuring == true && controlState?.mode == 'CONTINUOUS';
    final wifiSsid = wifiOverview?.wifiStatus?.connectedSsid;

    return RefreshIndicator(
      onRefresh: onRefresh,
      color: AppColors.botanical,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 48),
        children: [
          _buildDeviceCard(context),
          const SizedBox(height: 14),
          SurfaceCard(
            padding: EdgeInsets.zero,
            child: Column(
              children: [
                _buildActionRow(
                  key: const Key('device-row-zones'),
                  icon: Icons.yard_outlined,
                  iconColor: AppColors.botanical,
                  title: 'Quản lý lô vườn & cây trồng',
                  subtitle: zones.isEmpty
                      ? 'Tạo lô đầu tiên và chọn cây đang trồng'
                      : '${zones.length} lô · Tạo lô mới hoặc đổi loại cây',
                  onTap: onManageZones,
                ),
                const Divider(height: 1),
                _buildActionRow(
                  key: const Key('device-row-continuous'),
                  icon: Icons.autorenew_rounded,
                  iconColor: AppColors.tempAccent,
                  title: 'Đo tự động tại chỗ',
                  subtitle: isContinuousRunning
                      ? 'Đang đo liên tục — chạm để xem hoặc dừng'
                      : FarmerLabels.continuousDescription,
                  badge: isContinuousRunning ? 'Đang bật' : null,
                  onTap: () => _openContinuousMeasureSheet(context),
                ),
                const Divider(height: 1),
                _buildActionRow(
                  key: const Key('device-row-wifi'),
                  icon: Icons.wifi_rounded,
                  iconColor: AppColors.water,
                  title: 'Cài đặt Wi-Fi cho máy đo',
                  subtitle: (wifiSsid != null && wifiSsid.isNotEmpty)
                      ? 'Đang kết nối: $wifiSsid'
                      : 'Đổi mạng Wi-Fi 2.4 GHz hoặc cấu hình qua QR',
                  onTap: () => _openWifiSheet(context),
                ),
                const Divider(height: 1),
                _buildActionRow(
                  key: const Key('device-row-manage'),
                  icon: Icons.tune_rounded,
                  iconColor: AppColors.inkSecondary,
                  title: 'Đồng bộ & Quản lý thiết bị',
                  subtitle: totalQueueCount > 0
                      ? '$totalQueueCount điểm ngoại tuyến chờ đẩy lên'
                      : 'Hàng đợi đồng bộ, quét QR thêm máy, hủy kết nối',
                  badge: totalQueueCount > 0 ? '$totalQueueCount chờ' : null,
                  onTap: () => _openManageDeviceSheet(context),
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          const Padding(
            padding: EdgeInsets.symmetric(horizontal: 4),
            child: Text(
              'Mẹo: Bấm nút Đo tròn ở chính giữa thanh dưới để đo ngay 1 điểm cho lô đang chọn — không cần nhập nhãn môi trường.',
              style: TextStyle(
                fontSize: 12.5,
                height: 1.4,
                color: AppColors.inkMuted,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
