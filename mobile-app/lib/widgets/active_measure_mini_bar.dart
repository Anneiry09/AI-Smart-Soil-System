import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';

/// Thanh tiến trình đo nổi toàn app hiển thị ngay trên thanh 4 tab khi đang đo Online
/// (cả chế độ Đo 1 điểm từ nút giữa và Đo tự động tại chỗ từ tab Thiết bị).
class ActiveMeasureMiniBar extends StatelessWidget {
  final DeviceControlState controlState;
  final bool isBusy;
  final double? gpsAccuracyM;
  final bool gpsReducedAccuracy;
  final bool gpsAvailable;
  final VoidCallback onStop;

  const ActiveMeasureMiniBar({
    super.key,
    required this.controlState,
    required this.isBusy,
    this.gpsAccuracyM,
    this.gpsReducedAccuracy = false,
    this.gpsAvailable = true,
    required this.onStop,
  });

  IconData _gpsIcon(StatusTone tone) {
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

  @override
  Widget build(BuildContext context) {
    final int batchSize =
        controlState.batchSize > 0 ? controlState.batchSize : 10;
    final int target = (controlState.targetSampleCount != null &&
            controlState.targetSampleCount! > 0)
        ? controlState.targetSampleCount!
        : batchSize;
    final int collected = controlState.collectedInBatch;
    final bool isContinuous = controlState.mode == 'CONTINUOUS';
    final int denom = isContinuous ? batchSize : target;
    final double progress =
        denom > 0 ? (collected / denom).clamp(0.0, 1.0) : 0.0;

    final String mainLine = isContinuous
        ? 'Đang đo tự động tại chỗ… ($collected/$batchSize)'
        : FarmerLabels.formatRemainingCountdown(
            collected,
            target,
            controlState.sampleIntervalMs,
          );

    final gpsInfo = FarmerLabels.gpsSignal(
      gpsAccuracyM,
      isReducedAccuracy: gpsReducedAccuracy,
      hasGpsCapability: gpsAvailable,
    );
    final gpsPalette = StatusPalette.of(gpsInfo.tone);

    return Container(
      key: const Key('active-measure-mini-bar'),
      margin: const EdgeInsets.fromLTRB(12, 6, 12, 22),
      padding: const EdgeInsets.fromLTRB(12, 9, 12, 9),
      decoration: BoxDecoration(
        color: AppColors.surface,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.borderStrong, width: 1.2),
        boxShadow: const [
          BoxShadow(
            color: Color(0x1E13221C),
            blurRadius: 12,
            offset: Offset(0, 3),
          ),
        ],
      ),
      child: Column(
        mainAxisSize: MainAxisSize.min,
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(
                Icons.sensors_rounded,
                size: 16,
                color: AppColors.botanical,
              ),
              const SizedBox(width: 6),
              Expanded(
                child: Text(
                  mainLine,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                    fontFeatures: AppTheme.tabularFigures,
                  ),
                ),
              ),
              if (!isContinuous) ...[
                const SizedBox(width: 6),
                Text(
                  '($collected/$target)',
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.botanical,
                    fontFeatures: AppTheme.tabularFigures,
                  ),
                ),
              ],
            ],
          ),
          const SizedBox(height: 6),
          ClipRRect(
            borderRadius: BorderRadius.circular(999),
            child: LinearProgressIndicator(
              value: progress,
              minHeight: 5,
              backgroundColor: AppColors.subtle,
              valueColor: const AlwaysStoppedAnimation<Color>(
                AppColors.botanical,
              ),
            ),
          ),
          const SizedBox(height: 7),
          Row(
            children: [
              Expanded(
                child: Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 8,
                    vertical: 5,
                  ),
                  decoration: BoxDecoration(
                    color: gpsPalette.bg,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: gpsPalette.border),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        _gpsIcon(gpsInfo.tone),
                        size: 14,
                        color: gpsPalette.dot,
                      ),
                      const SizedBox(width: 5),
                      Expanded(
                        child: Text(
                          gpsInfo.label,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: gpsPalette.ink,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
              const SizedBox(width: 8),
              OutlinedButton.icon(
                key: const Key('mini-bar-stop-btn'),
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(44, 34),
                  tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                  foregroundColor: AppColors.dangerInk,
                  backgroundColor: AppColors.dangerBg,
                  side: const BorderSide(color: AppColors.dangerDot),
                  padding: const EdgeInsets.symmetric(horizontal: 10),
                  textStyle: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                onPressed: isBusy ? null : onStop,
                icon: const Icon(Icons.stop_rounded, size: 16),
                label: const Text('Dừng đo'),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
