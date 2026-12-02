import 'package:flutter/material.dart';
import '../models/measurement_session.dart';

class SessionControlCard extends StatefulWidget {
  final MeasurementSession? activeSession;
  final bool isBusy;
  final Future<void> Function(String name, String envType) onStart;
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
    return Card(
      elevation: 1.5,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Row(
              children: [
                Icon(Icons.science_outlined, color: Color(0xFF1B5E20), size: 22),
                SizedBox(width: 8),
                Text('Quản lý Phiên Đo Thực Tế', style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold)),
              ],
            ),
            const SizedBox(height: 10),
            if (active != null && active.isActive) ...[
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.green.shade50,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.green.shade300),
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Đang mở: ${active.sessionName}',
                            style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                          ),
                          Text(
                            'Môi trường: ${_envOptions[active.environmentType] ?? active.environmentType}',
                            style: const TextStyle(fontSize: 11.5, color: Colors.black54),
                          ),
                        ],
                      ),
                    ),
                    ElevatedButton(
                      onPressed: widget.isBusy ? null : () => widget.onStop(active.id),
                      style: ElevatedButton.styleFrom(backgroundColor: Colors.red.shade600, foregroundColor: Colors.white),
                      child: const Text('Kết thúc'),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 10),
            ],
            DropdownButtonFormField<String>(
              initialValue: _selectedEnv,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Loại môi trường đo',
                border: OutlineInputBorder(),
                isDense: true,
              ),
              items: _envOptions.entries
                  .map((e) => DropdownMenuItem(value: e.key, child: Text(e.value, style: const TextStyle(fontSize: 13))))
                  .toList(),
              onChanged: widget.isBusy ? null : (v) => setState(() => _selectedEnv = v ?? 'field_production'),
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: TextField(
                    controller: _nameController,
                    decoration: const InputDecoration(
                      hintText: 'Tên phiên (vd: Test chau sau rieng)',
                      border: OutlineInputBorder(),
                      isDense: true,
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                ElevatedButton.icon(
                  onPressed: widget.isBusy
                      ? null
                      : () {
                          final name = _nameController.text.trim().isEmpty
                              ? (_envOptions[_selectedEnv] ?? 'Phiên đo mới')
                              : _nameController.text.trim();
                          widget.onStart(name, _selectedEnv);
                          _nameController.clear();
                        },
                  style: ElevatedButton.styleFrom(backgroundColor: const Color(0xFF1B5E20), foregroundColor: Colors.white),
                  icon: const Icon(Icons.play_arrow, size: 18),
                  label: const Text('Bắt đầu'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
