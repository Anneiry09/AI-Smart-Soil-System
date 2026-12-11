import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../theme/app_theme.dart';

class Esp32ControlCard extends StatefulWidget {
  final DeviceControlState? state;
  final bool isBusy;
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
      statusLabel = 'Đo liên tục (1s/mẫu)';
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
          const SizedBox(height: 14),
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
