import 'package:flutter/material.dart';
import '../models/measurement_session.dart';
import '../theme/app_theme.dart';

class SessionControlCard extends StatefulWidget {
  final MeasurementSession? activeSession;
  final bool isBusy;
  final Future<bool> Function(String name, String envType) onStart;
  final Future<void> Function(int sessionId) onStop;

  const SessionControlCard({
    super.key,
    required this.activeSession,
    required this.isBusy,
    required this.onStart,
    required this.onStop,
  });

  @override
  State<SessionControlCard> createState() => _SessionControlCardState();
}

class _SessionControlCardState extends State<SessionControlCard> {
  static const Map<String, String> _envOptions = {
    'field_production': 'Đất vườn thực tế (Sạch cho AI)',
    'soil_dry': 'Test đất khô',
    'soil_moist': 'Test đất ẩm',
    'soil_fertilized': 'Test đất bón phân',
    'water_tap': 'Test nước máy',
    'water_acid': 'Test nước chanh / giấm (Chua)',
    'water_alkaline': 'Test baking soda (Kiềm)',
    'water_saline': 'Test nước muối (EC cao)',
    'air_idle': 'Ngoài không khí',
  };

  String _selectedEnv = 'field_production';
  final TextEditingController _nameController = TextEditingController();

  @override
  void dispose() {
    _nameController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final active = widget.activeSession;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (active != null && active.isActive) ...[
          Container(
            padding: const EdgeInsets.all(14),
            decoration: BoxDecoration(
              color: AppColors.optimalBg,
              borderRadius: BorderRadius.circular(14),
              border: Border.all(color: AppColors.optimalBorder),
            ),
            child: Row(
              children: [
                const Icon(Icons.science_rounded, color: AppColors.botanical, size: 20),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Đang mở: ${active.sessionName}',
                        style: const TextStyle(
                          fontWeight: FontWeight.w700,
                          fontSize: 13.5,
                          color: AppColors.optimalInk,
                        ),
                      ),
                      const SizedBox(height: 2),
                      Text(
                        _envOptions[active.environmentType] ?? active.environmentType,
                        style: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                ElevatedButton(
                  onPressed: widget.isBusy ? null : () => widget.onStop(active.id),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppColors.dangerDot,
                    foregroundColor: Colors.white,
                    padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
                  ),
                  child: const Text('Kết thúc'),
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
        ],
        SurfaceCard(
          padding: EdgeInsets.zero,
          child: Theme(
            data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
            child: ExpansionTile(
              initiallyExpanded: false,
              tilePadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
              childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
              leading: const Icon(Icons.science_outlined, color: AppColors.botanical, size: 20),
              title: const Text(
                'Quản lý phiên đo thực tế',
                style: TextStyle(
                  fontSize: 14.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.inkPrimary,
                ),
              ),
              subtitle: const Text(
                'Mở để gắn phiên phân loại mẫu thử nghiệm',
                style: TextStyle(fontSize: 12, color: AppColors.inkSecondary),
              ),
              children: [
                DropdownButtonFormField<String>(
                  initialValue: _selectedEnv,
                  isExpanded: true,
                  decoration: const InputDecoration(labelText: 'Loại môi trường phiên'),
                  items: _envOptions.entries
                      .map((e) => DropdownMenuItem(
                            value: e.key,
                            child: Text(e.value, style: const TextStyle(fontSize: 13)),
                          ))
                      .toList(),
                  onChanged: widget.isBusy
                      ? null
                      : (v) => setState(() => _selectedEnv = v ?? 'field_production'),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: TextField(
                        controller: _nameController,
                        decoration: const InputDecoration(
                          hintText: 'Tên phiên (ví dụ: Test chậu 1)',
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    ElevatedButton.icon(
                      onPressed: widget.isBusy
                          ? null
                          : () async {
                              final name = _nameController.text.trim().isEmpty
                                  ? (_envOptions[_selectedEnv] ?? 'Phiên đo mới')
                                  : _nameController.text.trim();
                              final ok = await widget.onStart(name, _selectedEnv);
                              if (ok && mounted) {
                                _nameController.clear();
                              }
                            },
                      icon: const Icon(Icons.play_arrow_rounded, size: 18),
                      label: const Text('Bắt đầu'),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ),
      ],
    );
  }
}
