import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';

class Esp32ControlCard extends StatefulWidget {
  final DeviceControlState? state;
  final bool isBusy;
  final bool isEnabled;
  final bool isOfflineMode;
  final List<FarmZoneItem> zones;
  final int? selectedZoneId;
  final ValueChanged<int?>? onZoneChanged;
  final String? initialEnvironmentLabel;
  final ValueChanged<String>? onEnvironmentLabelChanged;
  final String? gpsStatusText;
  final bool gpsLowConfidence;
  final String? gpsWarningText;
  final double? gpsAccuracyM;
  final bool gpsReducedAccuracy;
  final bool gpsAvailable;
  final Future<void> Function(
    String action,
    int? targetCount,
    bool isFieldSoil,
    String envLabel,
  ) onCommand;

  const Esp32ControlCard({
    super.key,
    required this.state,
    required this.isBusy,
    this.isEnabled = true,
    this.isOfflineMode = false,
    this.zones = const [],
    this.selectedZoneId,
    this.onZoneChanged,
    this.initialEnvironmentLabel,
    this.onEnvironmentLabelChanged,
    this.gpsStatusText,
    this.gpsLowConfidence = false,
    this.gpsWarningText,
    this.gpsAccuracyM,
    this.gpsReducedAccuracy = false,
    this.gpsAvailable = true,
    required this.onCommand,
  });

  @override
  State<Esp32ControlCard> createState() => _Esp32ControlCardState();
}

class _Esp32ControlCardState extends State<Esp32ControlCard> {
  Future<void> _trigger(String action, int? targetCount) async {
    final fallbackLabel = widget.initialEnvironmentLabel?.trim();
    await widget.onCommand(
      action,
      targetCount,
      true,
      (fallbackLabel != null && fallbackLabel.isNotEmpty)
          ? fallbackLabel
          : 'Đất trồng thực tế',
    );
  }

  IconData _gpsSignalIcon(StatusTone tone) {
    switch (tone) {
      case StatusTone.optimal:
        return Icons.gps_fixed_rounded;
      case StatusTone.warning:
        return Icons.gps_not_fixed_rounded;
      case StatusTone.danger:
        return Icons.location_off_rounded;
      case StatusTone.info:
        return Icons.my_location_rounded;
      case StatusTone.neutral:
        return Icons.location_disabled_rounded;
    }
  }

  Widget _buildIdleBody(BuildContext context) {
    final bool canTrigger = widget.isEnabled && !widget.isBusy;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: AppColors.canvas,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: AppColors.border),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              const Text(
                'Đo tự động tại chỗ',
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                  color: AppColors.inkPrimary,
                ),
              ),
              const SizedBox(height: 4),
              const Text(
                FarmerLabels.continuousDescription,
                style: TextStyle(
                  fontSize: 13.5,
                  height: 1.35,
                  color: AppColors.inkSecondary,
                ),
              ),
              const SizedBox(height: 12),
              OutlinedButton.icon(
                key: const Key('continuous-measure-cta'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(double.infinity, 48),
                  foregroundColor: AppColors.botanical,
                  side: BorderSide(
                    color: canTrigger ? AppColors.botanical : AppColors.border,
                  ),
                  textStyle: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                onPressed: canTrigger
                    ? () => _trigger('start_continuous', null)
                    : null,
                icon: const Icon(Icons.play_arrow_rounded, size: 22),
                label: Text(
                  widget.isOfflineMode
                      ? 'Đo tự động tại chỗ (Cần có mạng)'
                      : 'Bắt đầu đo tự động tại chỗ',
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildMeasuringBody(BuildContext context, DeviceControlState s) {
    final batchSize = s.batchSize > 0 ? s.batchSize : 10;
    final targetCount =
        (s.targetSampleCount != null && s.targetSampleCount! > 0)
            ? s.targetSampleCount!
            : batchSize;
    final collected = s.collectedInBatch;
    final isContinuous = s.mode == 'CONTINUOUS';
    final progressDenom = isContinuous ? batchSize : targetCount;
    final progress =
        progressDenom > 0 ? (collected / progressDenom).clamp(0.0, 1.0) : 0.0;

    final String mainLine = isContinuous
        ? 'Đang đo tự động tại chỗ… ($collected/$batchSize)'
        : FarmerLabels.formatRemainingCountdown(
            collected,
            targetCount,
            s.sampleIntervalMs,
          );
    final String hintLine = isContinuous
        ? FarmerLabels.continuousDescription
        : FarmerLabels.measureActiveHint;

    final gpsInfo = FarmerLabels.gpsSignal(
      widget.gpsAccuracyM,
      isReducedAccuracy: widget.gpsReducedAccuracy,
      hasGpsCapability: widget.gpsAvailable,
    );
    final gpsPalette = StatusPalette.of(gpsInfo.tone);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(14),
          decoration: BoxDecoration(
            color: AppColors.canvas,
            borderRadius: BorderRadius.circular(14),
            border: Border.all(color: AppColors.border),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                crossAxisAlignment: CrossAxisAlignment.baseline,
                textBaseline: TextBaseline.alphabetic,
                children: [
                  Expanded(
                    child: Text(
                      mainLine,
                      style: const TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                  ),
                  if (!isContinuous) ...[
                    const SizedBox(width: 8),
                    Text(
                      '($collected/$targetCount)',
                      style: const TextStyle(
                        fontSize: 14.5,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkSecondary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 10),
              ClipRRect(
                borderRadius: BorderRadius.circular(999),
                child: LinearProgressIndicator(
                  value: progress,
                  minHeight: 10,
                  backgroundColor: AppColors.subtle,
                  valueColor: const AlwaysStoppedAnimation<Color>(
                    AppColors.botanical,
                  ),
                ),
              ),
              const SizedBox(height: 10),
              Text(
                hintLine,
                style: const TextStyle(
                  fontSize: 15,
                  height: 1.35,
                  color: AppColors.inkSecondary,
                ),
              ),
              const SizedBox(height: 10),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
                decoration: BoxDecoration(
                  color: gpsPalette.bg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: gpsPalette.border),
                ),
                child: Row(
                  children: [
                    Icon(
                      _gpsSignalIcon(gpsInfo.tone),
                      size: 18,
                      color: gpsPalette.dot,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        gpsInfo.label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                          color: gpsPalette.ink,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              if (widget.gpsWarningText != null &&
                  widget.gpsWarningText!.isNotEmpty) ...[
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 9,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.warningBg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AppColors.warningBorder),
                  ),
                  child: Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      const Icon(
                        Icons.warning_amber_rounded,
                        size: 19,
                        color: AppColors.warningDot,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          widget.gpsWarningText!,
                          style: const TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                            color: AppColors.warningInk,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ),
        const SizedBox(height: 14),
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(double.infinity, 48),
            foregroundColor: AppColors.dangerInk,
            side: const BorderSide(color: AppColors.dangerDot, width: 1.5),
            backgroundColor: AppColors.dangerBg,
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(12),
            ),
            textStyle: const TextStyle(
              fontSize: 15.5,
              fontWeight: FontWeight.w700,
            ),
          ),
          onPressed: widget.isBusy ? null : () => _trigger('stop', null),
          icon: const Icon(Icons.stop_rounded, size: 22),
          label: const Text('Dừng đo'),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.state;
    final bool isMeasuring = s?.isMeasuring ?? false;

    final String statusLabel;
    final StatusTone statusTone;
    if (widget.isOfflineMode) {
      statusLabel = 'Cần có mạng';
      statusTone = StatusTone.warning;
    } else if (s == null) {
      statusLabel = 'Chờ kết nối máy';
      statusTone = StatusTone.neutral;
    } else if (isMeasuring) {
      statusLabel =
          s.mode == 'CONTINUOUS' ? 'Đang đo tại chỗ' : 'Đang đo đất';
      statusTone = StatusTone.warning;
    } else if (s.isOnline) {
      statusLabel = 'Sẵn sàng đo';
      statusTone = StatusTone.optimal;
    } else {
      statusLabel = 'Chưa kết nối';
      statusTone = StatusTone.danger;
    }

    return SurfaceCard(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              const Icon(
                Icons.eco_rounded,
                color: AppColors.botanical,
                size: 22,
              ),
              const SizedBox(width: 8),
              const Expanded(
                child: Text(
                  'Đo liên tục & Mặc định đo',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 16.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Flexible(
                child: StatusPill(
                  label: statusLabel,
                  tone: statusTone,
                  showDot: true,
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          if (isMeasuring && s != null)
            _buildMeasuringBody(context, s)
          else
            _buildIdleBody(context),
        ],
      ),
    );
  }
}
