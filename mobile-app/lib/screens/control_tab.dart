import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';
import '../widgets/esp32_control_card.dart';
import '../widgets/session_control_card.dart';
import '../widgets/wifi_control_card.dart';

class ControlTab extends StatelessWidget {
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
  final MeasurementSession? activeSession;
  final bool isSessionBusy;
  final WifiOverview? wifiOverview;
  final bool isWifiBusy;
  final Future<void> Function(
    String action,
    int? targetCount,
    bool isFieldSoil,
    String envLabel,
  ) onDeviceCommand;
  final Future<bool> Function(String name, bool isFieldSoil) onStartSession;
  final Future<void> Function(int sessionId) onStopSession;
  final Future<bool> Function(
    String action,
    String ssid,
    String? password,
    bool confirmDisconnect,
  )? onWifiCommand;
  final Future<void> Function() onRefresh;

  const ControlTab({
    super.key,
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
    required this.activeSession,
    required this.isSessionBusy,
    this.wifiOverview,
    this.isWifiBusy = false,
    required this.onDeviceCommand,
    required this.onStartSession,
    required this.onStopSession,
    this.onWifiCommand,
    required this.onRefresh,
  });

  @override
  Widget build(BuildContext context) {
    return RefreshIndicator(
      onRefresh: onRefresh,
      color: AppColors.botanical,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 28),
        children: [
          Esp32ControlCard(
            state: controlState,
            isBusy: isControlBusy,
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
          SessionControlCard(
            activeSession: activeSession,
            isBusy: isSessionBusy,
            onStart: onStartSession,
            onStop: onStopSession,
          ),
          const SizedBox(height: 16),
          WifiControlCard(
            overview: wifiOverview,
            isBusy: isWifiBusy,
            onWifiCommand: onWifiCommand ??
                (String _, String _, String? _, bool _) async => false,
          ),
        ],
      ),
    );
  }
}
