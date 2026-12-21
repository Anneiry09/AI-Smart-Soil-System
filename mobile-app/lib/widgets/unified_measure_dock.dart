import 'package:flutter/material.dart';
import '../theme/app_theme.dart';

/// Trạng thái hoạt động của nút Đo 1 điểm ở chính giữa thanh điều hướng dưới.
enum CenterMeasureMode {
  noDevice,
  measuringOnline,
  onlineWifi,
  offlineBle,
  offlineBleConnected,
}

/// Định tuyến thông minh chế độ đo của nút giữa theo trạng thái điện thoại + ESP32 + BLE:
/// - Chưa có máy -> nhắc ghép QR (`noDevice`)
/// - Đang đo trực tuyến -> hiển thị tiến trình + xác nhận dừng (`measuringOnline`)
/// - Đang giữ kết nối BLE -> đo BLE ngay (`offlineBleConnected`)
/// - Điện thoại Online VÀ ESP32 đang Trực tuyến Wi-Fi -> đo Online 1 chạm (`onlineWifi`)
/// - Mọi trường hợp còn lại (điện thoại mất mạng hoặc ESP32 ngoại tuyến) -> đo Offline BLE (`offlineBle`)
CenterMeasureMode resolveCenterMeasureMode({
  required bool hasActiveDevice,
  required bool isPhoneOffline,
  required bool isDeviceOnline,
  required bool isBleConnected,
  required bool isMeasuringOnline,
}) {
  if (!hasActiveDevice) return CenterMeasureMode.noDevice;
  if (isMeasuringOnline) return CenterMeasureMode.measuringOnline;
  if (isBleConnected) return CenterMeasureMode.offlineBleConnected;
  if (!isPhoneOffline && isDeviceOnline) return CenterMeasureMode.onlineWifi;
  return CenterMeasureMode.offlineBle;
}

String centerMeasureCaption(CenterMeasureMode mode) {
  switch (mode) {
    case CenterMeasureMode.noDevice:
      return 'Ghép máy';
    case CenterMeasureMode.measuringOnline:
      return 'Đang đo';
    case CenterMeasureMode.onlineWifi:
      return 'Đo';
    case CenterMeasureMode.offlineBle:
    case CenterMeasureMode.offlineBleConnected:
      return 'Đo BLE';
  }
}

Color centerMeasureCaptionColor(CenterMeasureMode mode) {
  switch (mode) {
    case CenterMeasureMode.noDevice:
      return AppColors.inkMuted;
    case CenterMeasureMode.measuringOnline:
      return AppColors.warningInk;
    case CenterMeasureMode.onlineWifi:
    case CenterMeasureMode.offlineBleConnected:
      return AppColors.botanical;
    case CenterMeasureMode.offlineBle:
      return AppColors.water;
  }
}

/// Nút tròn to nhô nổi ở chính giữa thanh 4 tab để đo 1 điểm (Online Wi-Fi hoặc Offline BLE).
class CenterMeasureFab extends StatelessWidget {
  final CenterMeasureMode mode;
  final int collectedSamples;
  final int targetSamples;
  final bool isBusy;
  final VoidCallback? onPressed;

  const CenterMeasureFab({
    super.key,
    required this.mode,
    this.collectedSamples = 0,
    this.targetSamples = 10,
    this.isBusy = false,
    this.onPressed,
  });

  @override
  Widget build(BuildContext context) {
    final Color fillColor;
    final Color iconColor;
    final String tooltip;
    switch (mode) {
      case CenterMeasureMode.noDevice:
        fillColor = AppColors.neutralBg;
        iconColor = AppColors.inkSecondary;
        tooltip = 'Ghép nối máy đo (Quét QR)';
        break;
      case CenterMeasureMode.measuringOnline:
        fillColor = AppColors.warningDot;
        iconColor = Colors.white;
        tooltip = 'Đang đo đất — chạm để dừng đo';
        break;
      case CenterMeasureMode.onlineWifi:
        fillColor = AppColors.botanical;
        iconColor = Colors.white;
        tooltip = 'Đo 1 điểm (Online Wi-Fi)';
        break;
      case CenterMeasureMode.offlineBle:
        fillColor = AppColors.water;
        iconColor = Colors.white;
        tooltip = 'Đo 1 điểm ngoài rẫy (Bluetooth BLE)';
        break;
      case CenterMeasureMode.offlineBleConnected:
        fillColor = AppColors.botanical;
        iconColor = Colors.white;
        tooltip = 'Đo 1 điểm ngay (BLE đã kết nối)';
        break;
    }

    final int safeTarget = targetSamples > 0 ? targetSamples : 10;
    final double progress =
        (collectedSamples / safeTarget).clamp(0.0, 1.0);
    final bool showBleCornerBadge = mode == CenterMeasureMode.offlineBleConnected;

    Widget centerContent;
    if (isBusy) {
      centerContent = SizedBox(
        width: 24,
        height: 24,
        child: CircularProgressIndicator(
          strokeWidth: 2.6,
          color: iconColor,
        ),
      );
    } else if (mode == CenterMeasureMode.measuringOnline) {
      centerContent = Stack(
        alignment: Alignment.center,
        children: [
          SizedBox(
            width: 46,
            height: 46,
            child: CircularProgressIndicator(
              value: progress > 0 ? progress : null,
              strokeWidth: 3.2,
              backgroundColor: Colors.white.withValues(alpha: 0.28),
              valueColor: const AlwaysStoppedAnimation<Color>(Colors.white),
            ),
          ),
          Text(
            '$collectedSamples/$safeTarget',
            style: const TextStyle(
              fontSize: 11.5,
              fontWeight: FontWeight.w800,
              color: Colors.white,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
        ],
      );
    } else {
      final IconData iconData;
      switch (mode) {
        case CenterMeasureMode.noDevice:
          iconData = Icons.qr_code_scanner_rounded;
          break;
        case CenterMeasureMode.offlineBle:
          iconData = Icons.bluetooth_searching_rounded;
          break;
        case CenterMeasureMode.onlineWifi:
        case CenterMeasureMode.offlineBleConnected:
        case CenterMeasureMode.measuringOnline:
          iconData = Icons.sensors_rounded;
          break;
      }
      centerContent = Icon(iconData, size: 28, color: iconColor);
    }

    return Semantics(
      label: tooltip,
      button: true,
      child: Tooltip(
        message: tooltip,
        child: SizedBox(
          width: 62,
          height: 62,
          child: Stack(
            clipBehavior: Clip.none,
            children: [
              Positioned.fill(
                child: DecoratedBox(
                  decoration: BoxDecoration(
                    shape: BoxShape.circle,
                    color: fillColor,
                    border: Border.all(
                      color: mode == CenterMeasureMode.noDevice
                          ? AppColors.borderStrong
                          : Colors.white,
                      width: 3.5,
                    ),
                    boxShadow: const [
                      BoxShadow(
                        color: Color(0x3013221C),
                        blurRadius: 12,
                        offset: Offset(0, 4),
                      ),
                    ],
                  ),
                  child: Material(
                    color: Colors.transparent,
                    shape: const CircleBorder(),
                    clipBehavior: Clip.antiAlias,
                    child: InkWell(
                      key: const Key('center-measure-fab'),
                      onTap: isBusy ? null : onPressed,
                      child: Center(child: centerContent),
                    ),
                  ),
                ),
              ),
              if (showBleCornerBadge)
                Positioned(
                  top: -2,
                  right: -2,
                  child: IgnorePointer(
                    child: Container(
                      width: 22,
                      height: 22,
                      decoration: BoxDecoration(
                        color: AppColors.water,
                        shape: BoxShape.circle,
                        border: Border.all(color: Colors.white, width: 2),
                      ),
                      child: const Icon(
                        Icons.bluetooth_connected_rounded,
                        size: 12,
                        color: Colors.white,
                      ),
                    ),
                  ),
                ),
            ],
          ),
        ),
      ),
    );
  }
}

/// Thanh điều hướng 4 tab cân xứng 2 trái – 2 phải quanh nút Đo tròn nhô nổi ở chính giữa.
class UnifiedBottomBar extends StatelessWidget {
  final int selectedIndex;
  final ValueChanged<int> onDestinationSelected;
  final String centerCaption;
  final Color? centerCaptionColor;

  const UnifiedBottomBar({
    super.key,
    required this.selectedIndex,
    required this.onDestinationSelected,
    required this.centerCaption,
    this.centerCaptionColor,
  });

  static const _tabs = <({IconData icon, IconData selectedIcon, String label})>[
    (
      icon: Icons.dashboard_outlined,
      selectedIcon: Icons.dashboard_rounded,
      label: 'Tổng quan',
    ),
    (
      icon: Icons.memory_outlined,
      selectedIcon: Icons.memory_rounded,
      label: 'Thiết bị',
    ),
    (
      icon: Icons.map_outlined,
      selectedIcon: Icons.map_rounded,
      label: 'Bản đồ',
    ),
    (
      icon: Icons.history_outlined,
      selectedIcon: Icons.history_rounded,
      label: 'Lịch sử',
    ),
  ];

  Widget _buildTabItem(int idx) {
    final tab = _tabs[idx];
    final selected = selectedIndex == idx;
    final color = selected ? AppColors.botanical : AppColors.inkSecondary;

    return Expanded(
      child: Material(
        color: Colors.transparent,
        child: InkWell(
          key: Key('nav-tab-$idx'),
          onTap: () => onDestinationSelected(idx),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 2, vertical: 6),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                AnimatedContainer(
                  duration: const Duration(milliseconds: 160),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 3,
                  ),
                  decoration: BoxDecoration(
                    color: selected ? AppColors.optimalBg : Colors.transparent,
                    borderRadius: BorderRadius.circular(999),
                  ),
                  child: Icon(
                    selected ? tab.selectedIcon : tab.icon,
                    size: 21,
                    color: color,
                  ),
                ),
                const SizedBox(height: 2),
                FittedBox(
                  fit: BoxFit.scaleDown,
                  child: Text(
                    tab.label,
                    maxLines: 1,
                    style: TextStyle(
                      fontSize: 11.5,
                      fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                      color: color,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Container(
      key: const Key('unified-bottom-nav'),
      decoration: const BoxDecoration(
        color: AppColors.surface,
        border: Border(top: BorderSide(color: AppColors.border)),
      ),
      child: BottomAppBar(
        shape: const CircularNotchedRectangle(),
        notchMargin: 6,
        color: AppColors.surface,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        padding: EdgeInsets.zero,
        height: 64,
        child: Row(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            _buildTabItem(0),
            _buildTabItem(1),
            SizedBox(
              width: 72,
              child: Align(
                alignment: Alignment.bottomCenter,
                child: Padding(
                  padding: const EdgeInsets.only(bottom: 7, left: 2, right: 2),
                  child: FittedBox(
                    fit: BoxFit.scaleDown,
                    child: Text(
                      centerCaption,
                      maxLines: 1,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w700,
                        color: centerCaptionColor ?? AppColors.botanical,
                      ),
                    ),
                  ),
                ),
              ),
            ),
            _buildTabItem(2),
            _buildTabItem(3),
          ],
        ),
      ),
    );
  }
}
