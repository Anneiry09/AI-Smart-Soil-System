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
  static const List<String> _quickSuggestions = [
    'Đất vườn thực tế',
    'Gốc cây bệnh',
    'Vùng trũng',
  ];

  late TextEditingController _envLabelCtrl;
  bool _userDirty = false;

  @override
  void initState() {
    super.initState();
    _envLabelCtrl = TextEditingController(
      text: widget.state?.currentEnvironmentLabel ?? 'Đất trồng thực tế',
    );
  }

  @override
  void didUpdateWidget(covariant Esp32ControlCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    final nextState = widget.state;
    if (nextState != null && !_userDirty) {
      if (nextState.currentEnvironmentLabel != null &&
          nextState.currentEnvironmentLabel!.isNotEmpty) {
        _envLabelCtrl.text = nextState.currentEnvironmentLabel!;
      }
    }
  }

  @override
  void dispose() {
    _envLabelCtrl.dispose();
    super.dispose();
  }

  Future<void> _trigger(String action, int? targetCount) async {
    await widget.onCommand(
      action,
      targetCount,
      true,
      _envLabelCtrl.text.trim(),
    );
    if (mounted) {
      _userDirty = false;
    }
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

  Future<void> _openSettingsSheet() async {
    await showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (sheetCtx) {
        return SafeArea(
          top: false,
          child: StatefulBuilder(
            builder: (ctx, setSheetState) {
            return Padding(
              padding: EdgeInsets.fromLTRB(
                16,
                12,
                16,
                MediaQuery.of(ctx).viewInsets.bottom + 20,
              ),
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Center(
                      child: Container(
                        width: 40,
                        height: 4,
                        decoration: BoxDecoration(
                          color: AppColors.borderStrong,
                          borderRadius: BorderRadius.circular(999),
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    Row(
                      children: [
                        const Icon(
                          Icons.tune_rounded,
                          color: AppColors.botanical,
                          size: 22,
                        ),
                        const SizedBox(width: 8),
                        const Expanded(
                          child: Text(
                            'Tùy chỉnh máy đo',
                            style: TextStyle(
                              fontSize: 17,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                        ),
                        IconButton(
                          tooltip: 'Đóng',
                          onPressed: () => Navigator.of(ctx).pop(),
                          icon: const Icon(Icons.close_rounded),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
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
                              fontSize: 15.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                          const SizedBox(height: 4),
                          const Text(
                            FarmerLabels.continuousDescription,
                            style: TextStyle(
                              fontSize: 15,
                              height: 1.35,
                              color: AppColors.inkSecondary,
                            ),
                          ),
                          const SizedBox(height: 12),
                          OutlinedButton.icon(
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(double.infinity, 48),
                              textStyle: const TextStyle(
                                fontSize: 15.5,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                            onPressed: widget.isBusy
                                ? null
                                : () {
                                    Navigator.of(ctx).pop();
                                    _trigger('start_continuous', null);
                                  },
                            icon: const Icon(Icons.play_arrow_rounded, size: 22),
                            label: const Text('Đo tự động tại chỗ'),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 16),
                    const Divider(),
                    const SizedBox(height: 10),
                    TextField(
                      controller: _envLabelCtrl,
                      maxLength: 120,
                      style: const TextStyle(
                        fontSize: 15,
                        color: AppColors.inkPrimary,
                      ),
                      onChanged: (_) {
                        _userDirty = true;
                        if (mounted) {
                          setState(() {});
                        }
                        setSheetState(() {});
                      },
                      decoration: const InputDecoration(
                        labelText: 'Nhãn vị trí hoặc loại đất',
                        hintText: 'Ví dụ: Gốc sầu riêng vàng lá',
                        labelStyle: TextStyle(
                          fontSize: 15,
                          color: AppColors.inkSecondary,
                        ),
                        hintStyle: TextStyle(
                          fontSize: 15,
                          color: AppColors.inkMuted,
                        ),
                        counterText: '',
                        contentPadding: EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 14,
                        ),
                      ),
                    ),
                    const SizedBox(height: 10),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: _quickSuggestions
                          .map(
                            (label) => ActionChip(
                              label: Text(
                                label,
                                style: const TextStyle(
                                  fontSize: 15,
                                  color: AppColors.inkPrimary,
                                ),
                              ),
                              padding: const EdgeInsets.symmetric(
                                horizontal: 8,
                                vertical: 6,
                              ),
                              onPressed: (widget.isBusy || !widget.isEnabled)
                                  ? null
                                  : () {
                                      if (mounted) {
                                        setState(() {
                                          _userDirty = true;
                                          _envLabelCtrl.text = label;
                                        });
                                      }
                                      setSheetState(() {});
                                    },
                            ),
                          )
                          .toList(),
                    ),
                    const SizedBox(height: 14),
                    ElevatedButton.icon(
                      style: ElevatedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        textStyle: const TextStyle(
                          fontSize: 15.5,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      onPressed: widget.isBusy
                          ? null
                          : () {
                              Navigator.of(ctx).pop();
                              _trigger('set_environment', null);
                            },
                      icon: const Icon(Icons.bookmark_added_outlined, size: 20),
                      label: const Text('Lưu nhãn môi trường'),
                    ),
                  ],
                ),
              ),
            );
            },
          ),
        );
      },
    );
  }

  Widget _buildIdleBody(BuildContext context) {
    final envSummary = _envLabelCtrl.text.trim().isNotEmpty
        ? _envLabelCtrl.text.trim()
        : 'Đất trồng thực tế';
    final bool canTrigger = widget.isEnabled && !widget.isBusy;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Text(
          widget.isOfflineMode
              ? 'Đang ở chế độ Ngoại tuyến — chức năng đo trực tuyến tạm khóa. Hãy dùng «Đo 1 điểm (Offline BLE)» ở thẻ phía trên.'
              : (widget.isEnabled
                  ? FarmerLabels.measurePreHint
                  : 'Hãy kết nối máy đo bằng mã QR trước khi bấm đo đất.'),
          style: const TextStyle(
            fontSize: 15,
            height: 1.35,
            color: AppColors.inkSecondary,
          ),
        ),
        const SizedBox(height: 14),
        ElevatedButton.icon(
          key: const Key('measure-primary-cta'),
          style: ElevatedButton.styleFrom(
            backgroundColor: AppColors.botanical,
            foregroundColor: Colors.white,
            minimumSize: const Size(double.infinity, 56),
            shape: RoundedRectangleBorder(
              borderRadius: BorderRadius.circular(14),
            ),
            textStyle: const TextStyle(
              fontSize: 17.5,
              fontWeight: FontWeight.w700,
            ),
          ),
          onPressed: canTrigger ? () => _trigger('start_batch', 10) : null,
          icon: const Icon(Icons.sensors_rounded, size: 24),
          label: const Text(FarmerLabels.measurePrimaryCta),
        ),
        if (widget.zones.isNotEmpty) ...[
          const SizedBox(height: 14),
          Builder(
            builder: (context) {
              final effectiveZoneId =
                  widget.zones.any((z) => z.id == widget.selectedZoneId)
                      ? widget.selectedZoneId
                      : null;
              return DropdownButtonFormField<int?>(
                key: ValueKey<String>(
                  '${effectiveZoneId ?? "none"}_${widget.zones.length}',
                ),
                initialValue: effectiveZoneId,
                isExpanded: true,
                style: const TextStyle(
                  fontSize: 15,
                  color: AppColors.inkPrimary,
                  fontWeight: FontWeight.w500,
                ),
                decoration: const InputDecoration(
                  labelText: 'Khu vực / lô đo',
                  labelStyle: TextStyle(
                    fontSize: 15,
                    color: AppColors.inkSecondary,
                  ),
                  contentPadding: EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 14,
                  ),
                ),
                items: [
                  const DropdownMenuItem<int?>(
                    value: null,
                    child: Text(
                      'Chung (không chọn lô cụ thể)',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(fontSize: 15),
                    ),
                  ),
                  ...widget.zones.map(
                    (z) => DropdownMenuItem<int?>(
                      value: z.id,
                      child: Text(
                        z.displayLabel,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(fontSize: 15),
                      ),
                    ),
                  ),
                ],
                onChanged: widget.isBusy ? null : widget.onZoneChanged,
              );
            },
          ),
        ],
        const SizedBox(height: 12),
        Row(
          children: [
            Expanded(
              child: Text(
                envSummary,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 15,
                  color: AppColors.inkSecondary,
                ),
              ),
            ),
            const SizedBox(width: 10),
            OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                minimumSize: const Size(48, 48),
                padding: const EdgeInsets.symmetric(horizontal: 14),
                textStyle: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                ),
              ),
              onPressed: canTrigger ? _openSettingsSheet : null,
              icon: const Icon(Icons.tune_rounded, size: 19),
              label: const Text('Tùy chỉnh'),
            ),
          ],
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
                  'Máy đo đất',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 17,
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
