import 'package:flutter/material.dart';
import '../models/device_control.dart';
import '../theme/app_theme.dart';

class Esp32ControlCard extends StatefulWidget {
  final DeviceControlState? state;
  final bool isBusy;
  final Future<void> Function(
    String action,
    int? targetCount,
    String envType,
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
  static const Map<String, String> _envOptions = {
    'field_production': 'Đất trồng thực tế',
    'water_distilled': 'Nước cất',
    'water_mineral': 'Nước khoáng',
    'water_tap': 'Nước máy',
    'water_acid': 'Nước chanh / Axit',
    'water_alkaline': 'Nước kiềm / Baking soda',
    'water_saline': 'Nước muối',
    'air_idle': 'Ngoài không khí',
    'other_test': 'Môi trường thử nghiệm',
  };

  late String _envType;
  late TextEditingController _envLabelCtrl;
  bool _userDirty = false;
  bool _userEditedLabel = false;

  @override
  void initState() {
    super.initState();
    _envType = widget.state?.currentEnvironmentType ?? 'field_production';
    _envLabelCtrl = TextEditingController(
      text: widget.state?.currentEnvironmentLabel ?? _envOptions[_envType] ?? '',
    );
  }

  @override
  void didUpdateWidget(covariant Esp32ControlCard oldWidget) {
    super.didUpdateWidget(oldWidget);
    final nextState = widget.state;
    if (nextState != null && !_userDirty) {
      if (_envOptions.containsKey(nextState.currentEnvironmentType)) {
        _envType = nextState.currentEnvironmentType;
      }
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
      _envType,
      _envLabelCtrl.text.trim(),
    );
    if (mounted) {
      _userDirty = false;
      _userEditedLabel = false;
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
          DropdownButtonFormField<String>(
            key: ValueKey<String>(_envType),
            initialValue: _envType,
            isExpanded: true,
            decoration: const InputDecoration(labelText: 'Loại môi trường đo'),
            items: _envOptions.entries
                .map((e) => DropdownMenuItem<String>(value: e.key, child: Text(e.value)))
                .toList(),
            onChanged: (val) {
              if (val == null) return;
              setState(() {
                _userDirty = true;
                _envType = val;
                if (!_userEditedLabel || _envOptions.values.contains(_envLabelCtrl.text.trim())) {
                  _envLabelCtrl.text = _envOptions[val] ?? '';
                }
              });
            },
          ),
          const SizedBox(height: 10),
          Row(
            children: [
              Expanded(
                child: TextField(
                  controller: _envLabelCtrl,
                  onChanged: (_) {
                    _userDirty = true;
                    _userEditedLabel = true;
                  },
                  decoration: const InputDecoration(
                    labelText: 'Tên môi trường gắn nhãn',
                    hintText: 'Ví dụ: Đất chậu 1 - Sầu riêng',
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
