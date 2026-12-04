import 'package:flutter/material.dart';
import '../models/device_control.dart';

class Esp32ControlCard extends StatelessWidget {
  final DeviceControlState? state;
  final bool isBusy;
  final Future<void> Function(String action, int? targetCount) onCommand;

  const Esp32ControlCard({
    super.key,
    required this.state,
    required this.isBusy,
    required this.onCommand,
  });

  @override
  Widget build(BuildContext context) {
    final s = state;
    final batchSize = s?.batchSize ?? 10;
    final collected = s?.collectedInBatch ?? 0;
    final progress = batchSize > 0 ? (collected / batchSize).clamp(0.0, 1.0) : 0.0;

    String statusLabel;
    Color statusColor;
    if (s == null) {
      statusLabel = 'Đang kiểm tra trạng thái ESP32...';
      statusColor = Colors.grey;
    } else if (s.mode == 'SINGLE_BATCH') {
      statusLabel = 'Đang đo 1 lô ($collected/${s.targetSampleCount ?? batchSize} mẫu)';
      statusColor = Colors.orange.shade800;
    } else if (s.mode == 'CONTINUOUS') {
      statusLabel = 'Đang đo liên tục (1s/mẫu)';
      statusColor = const Color(0xFF1B5E20);
    } else if (s.isOnline) {
      statusLabel = 'ESP32 Online • Đang tạm dừng';
      statusColor = Colors.blueGrey;
    } else {
      statusLabel = 'ESP32 Ngoại tuyến • Đang tắt';
      statusColor = Colors.red.shade700;
    }

    return Card(
      elevation: 1.5,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(14),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                const Icon(Icons.memory, color: Color(0xFF1B5E20), size: 22),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    'Điều khiển ESP32 (HTTP Polling)',
                    style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: statusColor.withValues(alpha: 0.12),
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: statusColor.withValues(alpha: 0.4)),
                  ),
                  child: Text(
                    statusLabel,
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.bold,
                      color: statusColor,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 10),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  'Tiến độ gom lô: $collected/$batchSize mẫu',
                  style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                ),
                Text(
                  'Lượt #${s?.controlEpoch ?? 1}',
                  style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
                ),
              ],
            ),
            const SizedBox(height: 6),
            ClipRRect(
              borderRadius: BorderRadius.circular(6),
              child: LinearProgressIndicator(
                value: progress,
                minHeight: 7,
                backgroundColor: Colors.grey.shade200,
                valueColor: AlwaysStoppedAnimation<Color>(statusColor),
              ),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: ElevatedButton.icon(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF1B5E20),
                      foregroundColor: Colors.white,
                      padding: const EdgeInsets.symmetric(vertical: 10),
                    ),
                    onPressed: isBusy ? null : () => onCommand('start_batch', 10),
                    icon: const Icon(Icons.bolt, size: 17),
                    label: const Text('Đo 1 lô (10 mẫu)', style: TextStyle(fontSize: 12)),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(vertical: 10),
                    ),
                    onPressed: isBusy ? null : () => onCommand('start_continuous', null),
                    icon: const Icon(Icons.play_arrow, size: 17),
                    label: const Text('Đo liên tục', style: TextStyle(fontSize: 12)),
                  ),
                ),
                const SizedBox(width: 8),
                OutlinedButton(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: Colors.red.shade700,
                    side: BorderSide(color: Colors.red.shade300),
                    padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                  ),
                  onPressed: isBusy ? null : () => onCommand('stop', null),
                  child: const Icon(Icons.stop, size: 18),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
