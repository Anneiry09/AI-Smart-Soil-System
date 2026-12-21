import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/device_control.dart';
import '../models/soil_data.dart';
import '../theme/app_theme.dart';

class HistoryTab extends StatefulWidget {
  final List<SoilData> medianHistory;
  final List<RawSoilData> rawHistory;
  final Future<void> Function() onRefresh;
  final Future<void> Function(int rawId) onDeleteSingleRaw;
  final Future<void> Function(String scope) onDeleteBulkRaw;

  const HistoryTab({
    super.key,
    required this.medianHistory,
    required this.rawHistory,
    required this.onRefresh,
    required this.onDeleteSingleRaw,
    required this.onDeleteBulkRaw,
  });

  @override
  State<HistoryTab> createState() => _HistoryTabState();
}

class _HistoryTabState extends State<HistoryTab> {
  int _tabIndex = 0; // 0: Đã tính trung vị, 1: Dữ liệu đo thô

  @override
  Widget build(BuildContext context) {
    final fullFmt = DateFormat('HH:mm:ss dd/MM');
    final timeOnlyFmt = DateFormat('HH:mm:ss');

    return RefreshIndicator(
      onRefresh: widget.onRefresh,
      color: AppColors.botanical,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 44),
        children: [
          Row(
            children: [
              const Expanded(
                child: Text(
                  'Đối chiếu dữ liệu đo',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 8),
              Text(
                _tabIndex == 0
                    ? '${widget.medianHistory.length} bản trung vị'
                    : '${widget.rawHistory.length} mẫu thô',
                style: const TextStyle(
                  fontSize: 12.5,
                  color: AppColors.inkSecondary,
                  fontFeatures: AppTheme.tabularFigures,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          SizedBox(
            width: double.infinity,
            child: SegmentedButton<int>(
              segments: const [
                ButtonSegment(value: 0, label: Text('Đã tính trung vị')),
                ButtonSegment(value: 1, label: Text('Dữ liệu đo thô')),
              ],
              selected: {_tabIndex},
              onSelectionChanged: (sel) => setState(() => _tabIndex = sel.first),
            ),
          ),
          if (_tabIndex == 1) ...[
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: widget.rawHistory.isEmpty
                        ? null
                        : () => widget.onDeleteBulkRaw('unconsumed'),
                    icon: const Icon(Icons.cleaning_services_outlined, size: 16),
                    label: const Text('Xóa đang gom'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppColors.dangerInk,
                      side: const BorderSide(color: AppColors.dangerBorder),
                    ),
                    onPressed: widget.rawHistory.isEmpty
                        ? null
                        : () => widget.onDeleteBulkRaw('all'),
                    icon: const Icon(Icons.delete_sweep_outlined, size: 16),
                    label: const Text('Xóa hết thô'),
                  ),
                ),
              ],
            ),
          ],
          const SizedBox(height: 14),
          if (_tabIndex == 0) ...[
            if (widget.medianHistory.isEmpty)
              _EmptyHistoryCard(
                message: 'Chưa có bản ghi trung vị nào. Hãy bấm nút Đo tròn ở giữa màn hình để bắt đầu đo 1 điểm.',
              )
            else
              ...widget.medianHistory.map((item) {
                final rangeText = (item.rawStartId != null && item.rawEndId != null)
                    ? 'Mã #${item.id ?? "-"} · mẫu thô #${item.rawStartId}–#${item.rawEndId} (${item.sampleCount} mẫu)'
                    : 'Mã #${item.id ?? "-"} · ${item.sampleCount} mẫu';
                final quality = item.dataQuality;
                final String? qualityLabel;
                final StatusTone qualityTone;
                if (quality == 'AIR_IDLE') {
                  qualityLabel = 'Ngoài không khí · không chạy AI';
                  qualityTone = StatusTone.warning;
                } else if (quality == 'HARDWARE_ERROR') {
                  qualityLabel = 'Lỗi cảm biến · không lên bản đồ';
                  qualityTone = StatusTone.danger;
                } else if (quality == 'OUTLIER') {
                  qualityLabel = 'Giá trị bất thường';
                  qualityTone = StatusTone.warning;
                } else {
                  qualityLabel = null;
                  qualityTone = StatusTone.optimal;
                }
                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: SurfaceCard(
                    padding: const EdgeInsets.all(14),
                    radius: 14,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Expanded(
                              child: Text(
                                fullFmt.format(item.createdAt),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 14,
                                  fontWeight: FontWeight.w700,
                                  color: AppColors.inkPrimary,
                                  fontFeatures: AppTheme.tabularFigures,
                                ),
                              ),
                            ),
                            if (item.environmentLabel != null && item.environmentLabel!.isNotEmpty) ...[
                              const SizedBox(width: 6),
                              Flexible(
                                child: StatusPill(label: item.environmentLabel!, tone: StatusTone.info),
                              ),
                            ],
                          ],
                        ),
                        const SizedBox(height: 4),
                        Text(
                          rangeText,
                          style: const TextStyle(
                            fontSize: 12,
                            color: AppColors.inkMuted,
                            fontFeatures: AppTheme.tabularFigures,
                          ),
                        ),
                        if (qualityLabel != null) ...[
                          const SizedBox(height: 6),
                          StatusPill(label: qualityLabel, tone: qualityTone),
                        ],
                        const SizedBox(height: 10),
                        _MetricSummaryStrip(
                          moisture: '${item.moisture.toStringAsFixed(1)}%',
                          temperature: '${item.temperature.toStringAsFixed(1)}°C',
                          ph: item.ph.toStringAsFixed(1),
                          ec: '${item.ec.round()}',
                        ),
                      ],
                    ),
                  ),
                );
              }),
          ] else ...[
            if (widget.rawHistory.isEmpty)
              _EmptyHistoryCard(
                message: 'Chưa có mẫu đo thô. Hãy bấm nút Đo tròn ở giữa màn hình để bắt đầu lấy mẫu.',
              )
            else
              ...widget.rawHistory.map((raw) {
                final groupLabel = raw.medianRecordId != null ? 'TV #${raw.medianRecordId}' : 'Đang gom';
                final qualityTone = raw.dataQuality == 'VALID'
                    ? StatusTone.optimal
                    : (raw.dataQuality == 'HARDWARE_ERROR' ? StatusTone.danger : StatusTone.warning);

                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: SurfaceCard(
                    padding: const EdgeInsets.all(14),
                    radius: 14,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Row(
                          children: [
                            Text(
                              'Thô #${raw.id}',
                              style: const TextStyle(
                                fontSize: 13.5,
                                fontWeight: FontWeight.w700,
                                color: AppColors.inkPrimary,
                                fontFeatures: AppTheme.tabularFigures,
                              ),
                            ),
                            const SizedBox(width: 8),
                            Text(
                              timeOnlyFmt.format(raw.createdAt),
                              style: const TextStyle(
                                fontSize: 12,
                                color: AppColors.inkSecondary,
                                fontFeatures: AppTheme.tabularFigures,
                              ),
                            ),
                            const Spacer(),
                            IconButton(
                              visualDensity: VisualDensity.compact,
                              padding: EdgeInsets.zero,
                              constraints: const BoxConstraints(minWidth: 32, minHeight: 32),
                              tooltip: 'Xóa mẫu thô #${raw.id}',
                              icon: const Icon(Icons.delete_outline_rounded, color: AppColors.dangerDot, size: 20),
                              onPressed: () => widget.onDeleteSingleRaw(raw.id),
                            ),
                          ],
                        ),
                        const SizedBox(height: 6),
                        Wrap(
                          spacing: 6,
                          runSpacing: 6,
                          children: [
                            StatusPill(label: raw.dataQuality, tone: qualityTone),
                            StatusPill(label: groupLabel, tone: StatusTone.neutral),
                            if (raw.environmentLabel != null && raw.environmentLabel!.isNotEmpty)
                              StatusPill(label: raw.environmentLabel!, tone: StatusTone.info),
                          ],
                        ),
                        const SizedBox(height: 10),
                        _MetricSummaryStrip(
                          moisture: '${raw.moisture.toStringAsFixed(1)}%',
                          temperature: '${raw.temperature.toStringAsFixed(1)}°C',
                          ph: raw.ph.toStringAsFixed(1),
                          ec: '${raw.ec.round()}',
                        ),
                      ],
                    ),
                  ),
                );
              }),
          ],
        ],
      ),
    );
  }
}

class _MetricSummaryStrip extends StatelessWidget {
  final String moisture;
  final String temperature;
  final String ph;
  final String ec;

  const _MetricSummaryStrip({
    required this.moisture,
    required this.temperature,
    required this.ph,
    required this.ec,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      decoration: BoxDecoration(
        color: AppColors.subtle,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Row(
        children: [
          Expanded(child: _cell('Độ ẩm', moisture, AppColors.water)),
          Expanded(child: _cell('Nhiệt', temperature, AppColors.inkPrimary)),
          Expanded(child: _cell('pH', ph, AppColors.botanical)),
          Expanded(child: _cell('EC', ec, AppColors.inkPrimary)),
        ],
      ),
    );
  }

  Widget _cell(String label, String value, Color valueColor) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: const TextStyle(fontSize: 11, color: AppColors.inkMuted)),
        const SizedBox(height: 2),
        Text(
          value,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w700,
            color: valueColor,
            fontFeatures: AppTheme.tabularFigures,
          ),
        ),
      ],
    );
  }
}

class _EmptyHistoryCard extends StatelessWidget {
  final String message;

  const _EmptyHistoryCard({required this.message});

  @override
  Widget build(BuildContext context) {
    return SurfaceCard(
      padding: const EdgeInsets.all(20),
      child: Column(
        children: [
          const Icon(Icons.history_toggle_off_rounded, size: 36, color: AppColors.inkMuted),
          const SizedBox(height: 8),
          Text(
            message,
            textAlign: TextAlign.center,
            style: const TextStyle(fontSize: 13.5, color: AppColors.inkSecondary, height: 1.45),
          ),
        ],
      ),
    );
  }
}
