import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../theme/app_theme.dart';
import '../widgets/esp32_control_card.dart';
import '../widgets/session_control_card.dart';

class ControlTab extends StatelessWidget {
  final DeviceControlState? controlState;
  final bool isControlBusy;
  final MeasurementSession? activeSession;
  final bool isSessionBusy;
  final Future<void> Function(
    String action,
    int? targetCount,
    bool isFieldSoil,
    String envLabel,
  ) onDeviceCommand;
  final Future<bool> Function(String name, bool isFieldSoil) onStartSession;
  final Future<void> Function(int sessionId) onStopSession;
  final Future<void> Function() onRefresh;

  const ControlTab({
    super.key,
    required this.controlState,
    required this.isControlBusy,
    required this.activeSession,
    required this.isSessionBusy,
    required this.onDeviceCommand,
    required this.onStartSession,
    required this.onStopSession,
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
            onCommand: onDeviceCommand,
          ),
          const SizedBox(height: 16),
          SessionControlCard(
            activeSession: activeSession,
            isBusy: isSessionBusy,
            onStart: onStartSession,
            onStop: onStopSession,
          ),
        ],
      ),
    );
  }
}
