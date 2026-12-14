import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';

class Esp32ControlCard extends StatefulWidget {
  final DeviceControlState? state;
  final bool isBusy;
  final List<FarmZoneItem> zones;
  final int? selectedZoneId;
  final ValueChanged<int?>? onZoneChanged;
  final String? gpsStatusText;
  final bool gpsLowConfidence;
  final String? gpsWarningText;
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
    this.zones = const [],
    this.selectedZoneId,
    this.onZoneChanged,
    this.gpsStatusText,
    this.gpsLowConfidence = false,
    this.gpsWarningText,
    required this.onCommand,
  });

  @override
  State<Esp32ControlCard> createState() => _Esp32ControlCardState();
}

class _Esp32ControlCardState extends State<Esp32ControlCard> {
  static const List<(String, bool)> _quickSuggestions = [
    ('Đất vườn thực tế', true),
    ('Gốc cây bệnh', true),
    ('Vùng trũng', true),
    ('Nước máy test', false),
    ('Nước cất', false),
    ('Ngoài không khí', false),
  ];

  late bool _isFieldSoil;
  late TextEditingController _envLabelCtrl;
  bool _userDirty = false;

  @override
  void initState() {
    super.initState();
    _isFieldSoil = widget.state?.isFieldSoil ?? true;
    _envLabelCtrl = TextEditingController(
      text: widget.state?.currentEnvironmentLabel ?? 'Đất trồng thực tế',
    );
  }

  @override
  void didUpdateWidget(covariant Esp32ControlCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    final nextState = widget.state;
    if (nextState != null && !_userDirty) {
      _isFieldSoil = nextState.isFieldSoil;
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
      _isFieldSoil,
      _envLabelCtrl.text.trim(),
    );
    if (mounted) {
      _userDirty = false;
    }
  }

  @override
  Widget build(BuildContext context) {
    final s = widget.state;
    final batchSize = s?.batchSize ?? 10;
    final collected = s?.collectedInBatch ?? 0;
    final progress = batchSize > 0 ? (collected / batchSize).clamp(0.0, 1.0) : 0.0;

    final String statusLabel;
    final StatusTone statusTone;
    if (s == null) {
      statusLabel = 'Chờ trạng thái ESP32';
      statusTone = StatusTone.neutral;
    } else if (s.mode == 'SINGLE_BATCH') {
      statusLabel = 'Đang đo lô ($collected/${s.targetSampleCount ?? batchSize})';
      statusTone = StatusTone.warning;
    } else if (s.mode == 'CONTINUOUS') {
      final sampleSec = (s.sampleIntervalMs / 1000).round().clamp(1, 60);
      statusLabel = 'Đo liên tục (${sampleSec}s/mẫu)';
      statusTone = StatusTone.optimal;
    } else if (s.isOnline) {
      statusLabel = 'Đang tạm dừng';
      statusTone = StatusTone.info;
    } else {
      statusLabel = 'Ngoại tuyến';
      statusTone = StatusTone.danger;
    }

    final palette = StatusPalette.of(statusTone);

    return SurfaceCard(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            crossAxisAlignment: WrapCrossAlignment.center,
            alignment: WrapAlignment.spaceBetween,
            children: [
              const Row(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Icon(Icons.memory_rounded, color: AppColors.botanical, size: 22),
                  SizedBox(width: 8),
                  Text(
                    'Điều khiển ESP32',
                    style: TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                ],
              ),
              StatusPill(label: statusLabel, tone: statusTone, showDot: true),
            ],
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: AppColors.canvas,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppColors.border),
            ),
            child: Column(
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        'Tiến độ gom lô: $collected/$batchSize mẫu',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                          fontFeatures: AppTheme.tabularFigures,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Text(
                      'Lượt #${s?.controlEpoch ?? 1}',
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.inkSecondary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: progress,
                    minHeight: 7,
                    backgroundColor: AppColors.subtle,
                    valueColor: AlwaysStoppedAnimation<Color>(palette.dot),
                  ),
                ),
                if (widget.gpsStatusText != null && widget.gpsStatusText!.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Row(
                    children: [
                      Icon(
                        widget.gpsLowConfidence
                            ? Icons.gps_not_fixed_rounded
                            : Icons.gps_fixed_rounded,
                        size: 15,
                        color: widget.gpsLowConfidence
                            ? AppColors.warningDot
                            : AppColors.optimalDot,
                      ),
                      const SizedBox(width: 6),
                      Expanded(
                        child: Text(
                          'GPS cụm: ${widget.gpsStatusText!}',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w600,
                            color: widget.gpsLowConfidence
                                ? AppColors.warningInk
                                : AppColors.optimalInk,
                            fontFeatures: AppTheme.tabularFigures,
                          ),
                        ),
                      ),
                      if (widget.gpsLowConfidence)
                        const StatusPill(
                          label: 'Độ tin cậy thấp',
                          tone: StatusTone.warning,
                        ),
                    ],
                  ),
                ],
                if (widget.gpsWarningText != null && widget.gpsWarningText!.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                    decoration: BoxDecoration(
                      color: AppColors.warningBg,
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: AppColors.warningBorder),
                    ),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Icon(
                          Icons.warning_amber_rounded,
                          size: 16,
                          color: AppColors.warningDot,
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            widget.gpsWarningText!,
                            style: const TextStyle(
                              fontSize: 11.5,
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
          SwitchListTile.adaptive(
            contentPadding: EdgeInsets.zero,
            dense: true,
            activeTrackColor: AppColors.botanical,
            title: const Text(
              'Đất thực địa (chạy AI)',
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w600,
                color: AppColors.inkPrimary,
              ),
            ),
            subtitle: Text(
              _isFieldSoil
                  ? 'Dữ liệu dùng để chạy AI chẩn đoán & khuyến nghị'
                  : 'Mẫu thử nghiệm — lưu dữ liệu nhưng không chạy AI',
              style: const TextStyle(fontSize: 11.5, color: AppColors.inkSecondary),
            ),
            value: _isFieldSoil,
            onChanged: widget.isBusy
                ? null
                : (val) {
                    setState(() {
                      _userDirty = true;
                      _isFieldSoil = val;
                      final cur = _envLabelCtrl.text.trim();
                      if (cur.isEmpty ||
                          cur == 'Đất trồng thực tế' ||
                          cur == 'Mẫu thử nghiệm') {
                        _envLabelCtrl.text =
                            val ? 'Đất trồng thực tế' : 'Mẫu thử nghiệm';
                      }
                    });
                  },
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _envLabelCtrl,
                  maxLength: 120,
                  onChanged: (_) {
                    _userDirty = true;
                  },
                  decoration: const InputDecoration(
                    labelText: 'Nhãn môi trường đo (tự do)',
                    hintText: 'Ví dụ: Gốc sầu riêng bệnh vàng lá',
                    counterText: '',
                  ),
                ),
              ),
              const SizedBox(width: 8),
              OutlinedButton(
                onPressed: widget.isBusy ? null : () => _trigger('set_environment', null),
                child: const Text('Gắn nhãn'),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: _quickSuggestions
                .map(
                  (item) => ActionChip(
                    visualDensity: VisualDensity.compact,
                    label: Text(item.$1, style: const TextStyle(fontSize: 11.5)),
                    onPressed: widget.isBusy
                        ? null
                        : () {
                            setState(() {
                              _userDirty = true;
                              _envLabelCtrl.text = item.$1;
                              _isFieldSoil = item.$2;
                            });
                          },
                  ),
                )
                .toList(),
          ),
          const SizedBox(height: 12),
          if (widget.zones.isNotEmpty) ...[
            Builder(
              builder: (context) {
                final effectiveZoneId = widget.zones.any((z) => z.id == widget.selectedZoneId)
                    ? widget.selectedZoneId
                    : null;
                return DropdownButtonFormField<int?>(
                  key: ValueKey<String>(
                    '${effectiveZoneId ?? "none"}_${widget.zones.length}',
                  ),
                  initialValue: effectiveZoneId,
                  isExpanded: true,
                  decoration: const InputDecoration(
                    labelText: 'Lô gắn điểm bản đồ (tự động định vị)',
                    isDense: true,
                    contentPadding: EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                  ),
                  items: [
                    const DropdownMenuItem<int?>(
                      value: null,
                      child: Text(
                        'Chung (không gắn lô cụ thể)',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                    ...widget.zones.map(
                      (z) => DropdownMenuItem<int?>(
                        value: z.id,
                        child: Text(
                          z.displayLabel,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ),
                  ],
                  onChanged: widget.isBusy ? null : widget.onZoneChanged,
                );
              },
            ),
            const SizedBox(height: 10),
          ],
          const Row(
            children: [
              Icon(Icons.my_location_rounded, size: 14, color: AppColors.botanical),
              SizedBox(width: 6),
              Expanded(
                child: Text(
                  'Chu kỳ 5s/mẫu (~45 giây/lô) • Lọc cụm GNSS song song khi đo',
                  style: TextStyle(fontSize: 11.5, color: AppColors.inkSecondary),
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          SizedBox(
            width: double.infinity,
            child: ElevatedButton.icon(
              onPressed: widget.isBusy ? null : () => _trigger('start_batch', 10),
              icon: const Icon(Icons.bolt_rounded, size: 19),
              label: const Text('Đo 1 lô (10 mẫu)'),
            ),
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: OutlinedButton.icon(
                  onPressed: widget.isBusy ? null : () => _trigger('start_continuous', null),
                  icon: const Icon(Icons.play_arrow_rounded, size: 19),
                  label: const Text('Đo liên tục'),
                ),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.dangerInk,
                    side: const BorderSide(color: AppColors.dangerBorder),
                    backgroundColor: AppColors.dangerBg,
                  ),
                  onPressed: widget.isBusy ? null : () => _trigger('stop', null),
                  icon: const Icon(Icons.stop_rounded, size: 19),
                  label: const Text('Dừng đo'),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }
}
