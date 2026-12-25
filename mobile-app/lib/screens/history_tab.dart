import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/device_control.dart';
import '../models/soil_data.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';

class HistoryTab extends StatefulWidget {
  final List<SoilData> medianHistory;
  final List<RawSoilData> rawHistory;
  final Future<void> Function() onRefresh;
  final Future<void> Function(int rawId) onDeleteSingleRaw;
  final Future<void> Function(String scope) onDeleteBulkRaw;

  /// Bản đồ `zoneId -> FarmZoneItem` để gắn tên lô & cây trồng thân thiện trên từng thẻ lịch sử.
  final Map<int, FarmZoneItem> zonesById;

  /// Phân trang phía server (10 mẫu/trang). Nếu null, widget tự phân trang cục bộ theo [pageSize].
  final int pageSize;
  final int currentMedianPage;
  final int? totalMedianCount;
  final bool isLoadingMedianPage;
  final Future<void> Function(int page)? onLoadMedianPage;

  final int currentRawPage;
  final int? totalRawCount;
  final bool isLoadingRawPage;
  final Future<void> Function(int page)? onLoadRawPage;

  const HistoryTab({
    super.key,
    required this.medianHistory,
    required this.rawHistory,
    required this.onRefresh,
    required this.onDeleteSingleRaw,
    required this.onDeleteBulkRaw,
    this.zonesById = const {},
    this.pageSize = 10,
    this.currentMedianPage = 1,
    this.totalMedianCount,
    this.isLoadingMedianPage = false,
    this.onLoadMedianPage,
    this.currentRawPage = 1,
    this.totalRawCount,
    this.isLoadingRawPage = false,
    this.onLoadRawPage,
  });

  @override
  State<HistoryTab> createState() => _HistoryTabState();
}

class _HistoryTabState extends State<HistoryTab> {
  final ScrollController _scrollController = ScrollController();
  int _localMedianPage = 1;
  int _localRawPage = 1;
  StateSetter? _rawSheetSetter;

  bool get _isServerPagedMedian => widget.onLoadMedianPage != null;
  bool get _isServerPagedRaw => widget.onLoadRawPage != null;

  int get _effectiveMedianPage =>
      _isServerPagedMedian ? widget.currentMedianPage : _localMedianPage;
  int get _effectiveRawPage =>
      _isServerPagedRaw ? widget.currentRawPage : _localRawPage;

  int get _totalMedian =>
      widget.totalMedianCount ?? widget.medianHistory.length;
  int get _totalRaw => widget.totalRawCount ?? widget.rawHistory.length;

  int get _totalMedianPages {
    if (_totalMedian <= 0) return 1;
    return (_totalMedian + widget.pageSize - 1) ~/ widget.pageSize;
  }

  int get _totalRawPages {
    if (_totalRaw <= 0) return 1;
    return (_totalRaw + widget.pageSize - 1) ~/ widget.pageSize;
  }

  @override
  void didUpdateWidget(covariant HistoryTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (!_isServerPagedMedian && _localMedianPage > _totalMedianPages) {
      _localMedianPage = _totalMedianPages;
    }
    if (!_isServerPagedRaw && _localRawPage > _totalRawPages) {
      _localRawPage = _totalRawPages;
    }
    if (_rawSheetSetter != null) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          _rawSheetSetter?.call(() {});
        }
      });
    }
  }

  @override
  void dispose() {
    _scrollController.dispose();
    super.dispose();
  }

  Future<void> _goToMedianPage(int nextPage) async {
    final clamped = nextPage.clamp(1, _totalMedianPages);
    if (clamped == _effectiveMedianPage) return;
    if (_isServerPagedMedian) {
      await widget.onLoadMedianPage!(clamped);
    } else {
      setState(() => _localMedianPage = clamped);
    }
    if (_scrollController.hasClients) {
      _scrollController.jumpTo(0);
    }
  }

  Future<void> _goToRawPage(int nextPage) async {
    final clamped = nextPage.clamp(1, _totalRawPages);
    if (clamped == _effectiveRawPage) return;
    if (_isServerPagedRaw) {
      await widget.onLoadRawPage!(clamped);
      _rawSheetSetter?.call(() {});
    } else {
      setState(() => _localRawPage = clamped);
      _rawSheetSetter?.call(() {});
    }
  }

  List<SoilData> _visibleMedianItems() {
    if (_isServerPagedMedian) return widget.medianHistory;
    final start = (_localMedianPage - 1) * widget.pageSize;
    if (start >= widget.medianHistory.length) return const [];
    final end = (start + widget.pageSize).clamp(0, widget.medianHistory.length);
    return widget.medianHistory.sublist(start, end);
  }

  List<RawSoilData> _visibleRawItems() {
    if (_isServerPagedRaw) return widget.rawHistory;
    final start = (_localRawPage - 1) * widget.pageSize;
    if (start >= widget.rawHistory.length) return const [];
    final end = (start + widget.pageSize).clamp(0, widget.rawHistory.length);
    return widget.rawHistory.sublist(start, end);
  }

  String _zoneLabelForRecord(SoilData item) {
    final zid = item.zoneId;
    if (zid != null && widget.zonesById.containsKey(zid)) {
      final z = widget.zonesById[zid]!;
      return '${z.name} · ${CropCatalog.shortLabel(z.cropType)}';
    }
    final env = item.environmentLabel?.trim();
    if (env != null && env.isNotEmpty) return env;
    return 'Điểm đo đất';
  }

  Widget _buildPagerBar({
    required Key prevKey,
    required Key nextKey,
    required Key labelKey,
    required int page,
    required int totalPages,
    required bool isLoading,
    required ValueChanged<int> onChangePage,
  }) {
    final bool prevDisabled = page <= 1 || isLoading;
    final bool nextDisabled = page >= totalPages || isLoading;

    return SurfaceCard(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
      radius: 14,
      child: Row(
        children: [
          OutlinedButton(
            key: prevKey,
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(84, 38),
              padding: const EdgeInsets.symmetric(horizontal: 10),
              textStyle: const TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w700,
              ),
            ),
            onPressed: prevDisabled ? null : () => onChangePage(page - 1),
            child: const Text('← Trước'),
          ),
          Expanded(
            child: Center(
              child: isLoading
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(
                        strokeWidth: 2.2,
                        color: AppColors.botanical,
                      ),
                    )
                  : Text(
                      'Trang $page / $totalPages',
                      key: labelKey,
                      style: const TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
            ),
          ),
          ElevatedButton(
            key: nextKey,
            style: ElevatedButton.styleFrom(
              minimumSize: const Size(84, 38),
              backgroundColor: AppColors.botanical,
              foregroundColor: Colors.white,
              padding: const EdgeInsets.symmetric(horizontal: 12),
              textStyle: const TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.w700,
              ),
            ),
            onPressed: nextDisabled ? null : () => onChangePage(page + 1),
            child: const Text('Sau →'),
          ),
        ],
      ),
    );
  }

  void _openRawHistorySheet(BuildContext context) {
    if (_isServerPagedRaw && widget.rawHistory.isEmpty) {
      widget.onLoadRawPage!(1);
    }
    final timeOnlyFmt = DateFormat('HH:mm:ss dd/MM');

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (sheetCtx) {
        return StatefulBuilder(
          builder: (sheetCtx, setSheetState) {
            _rawSheetSetter = setSheetState;
            final rawItems = _visibleRawItems();
            final page = _effectiveRawPage;
            final totalPages = _totalRawPages;
            final startIdx = _totalRaw == 0 ? 0 : ((page - 1) * widget.pageSize) + 1;
            final endIdx =
                (_totalRaw == 0) ? 0 : (startIdx + rawItems.length - 1).clamp(startIdx, _totalRaw);

            return SafeArea(
              top: false,
              child: ConstrainedBox(
                constraints: BoxConstraints(
                  maxHeight: MediaQuery.of(sheetCtx).size.height * 0.88,
                ),
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 10, 16, 16),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Center(
                        child: Container(
                          width: 36,
                          height: 4,
                          decoration: BoxDecoration(
                            color: AppColors.borderStrong,
                            borderRadius: BorderRadius.circular(999),
                          ),
                        ),
                      ),
                      const SizedBox(height: 10),
                      Row(
                        children: [
                          Expanded(
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                const Text(
                                  'Dữ liệu đo thô (Kỹ thuật)',
                                  style: TextStyle(
                                    fontSize: 16,
                                    fontWeight: FontWeight.w700,
                                    color: AppColors.inkPrimary,
                                  ),
                                ),
                                Text(
                                  _totalRaw > 0
                                      ? 'Hiển thị $startIdx–$endIdx / $_totalRaw mẫu (${widget.pageSize} mẫu/trang)'
                                      : 'Chưa có mẫu đo thô',
                                  style: const TextStyle(
                                    fontSize: 12.5,
                                    color: AppColors.inkSecondary,
                                    fontFeatures: AppTheme.tabularFigures,
                                  ),
                                ),
                              ],
                            ),
                          ),
                          IconButton(
                            tooltip: 'Đóng',
                            onPressed: () => Navigator.of(sheetCtx).pop(),
                            icon: const Icon(Icons.close_rounded, size: 20),
                          ),
                        ],
                      ),
                      const SizedBox(height: 10),
                      Row(
                        children: [
                          Expanded(
                            child: OutlinedButton.icon(
                              onPressed: rawItems.isEmpty
                                  ? null
                                  : () async {
                                      await widget.onDeleteBulkRaw('unconsumed');
                                      setSheetState(() {});
                                    },
                              icon: const Icon(
                                Icons.cleaning_services_outlined,
                                size: 16,
                              ),
                              label: const Text('Xóa đang gom'),
                            ),
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: OutlinedButton.icon(
                              style: OutlinedButton.styleFrom(
                                foregroundColor: AppColors.dangerInk,
                                side: const BorderSide(
                                  color: AppColors.dangerBorder,
                                ),
                              ),
                              onPressed: rawItems.isEmpty
                                  ? null
                                  : () async {
                                      await widget.onDeleteBulkRaw('all');
                                      setSheetState(() {});
                                    },
                              icon: const Icon(
                                Icons.delete_sweep_outlined,
                                size: 16,
                              ),
                              label: const Text('Xóa hết thô'),
                            ),
                          ),
                        ],
                      ),
                      const SizedBox(height: 10),
                      Flexible(
                        child: widget.isLoadingRawPage && rawItems.isEmpty
                            ? const Center(
                                child: Padding(
                                  padding: EdgeInsets.all(24),
                                  child: CircularProgressIndicator(
                                    color: AppColors.botanical,
                                  ),
                                ),
                              )
                            : rawItems.isEmpty
                                ? const _EmptyHistoryCard(
                                    message:
                                        'Chưa có mẫu đo thô. Hãy bấm nút Đo tròn ở giữa màn hình để bắt đầu lấy mẫu.',
                                  )
                                : ListView.separated(
                                    shrinkWrap: true,
                                    itemCount: rawItems.length,
                                    separatorBuilder: (_, _) =>
                                        const SizedBox(height: 8),
                                    itemBuilder: (ctx, idx) {
                                      final raw = rawItems[idx];
                                      final groupLabel =
                                          raw.medianRecordId != null
                                              ? 'TV #${raw.medianRecordId}'
                                              : 'Đang gom';
                                      final qualityTone =
                                          raw.dataQuality == 'VALID'
                                              ? StatusTone.optimal
                                              : (raw.dataQuality ==
                                                      'HARDWARE_ERROR'
                                                  ? StatusTone.danger
                                                  : StatusTone.warning);
                                      return SurfaceCard(
                                        padding: const EdgeInsets.all(12),
                                        radius: 12,
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            Row(
                                              children: [
                                                Text(
                                                  'Thô #${raw.id}',
                                                  style: const TextStyle(
                                                    fontSize: 13.5,
                                                    fontWeight: FontWeight.w700,
                                                    color: AppColors.inkPrimary,
                                                    fontFeatures:
                                                        AppTheme.tabularFigures,
                                                  ),
                                                ),
                                                const SizedBox(width: 8),
                                                Expanded(
                                                  child: Text(
                                                    timeOnlyFmt
                                                        .format(raw.createdAt),
                                                    maxLines: 1,
                                                    overflow:
                                                        TextOverflow.ellipsis,
                                                    style: const TextStyle(
                                                      fontSize: 12,
                                                      color: AppColors
                                                          .inkSecondary,
                                                      fontFeatures: AppTheme
                                                          .tabularFigures,
                                                    ),
                                                  ),
                                                ),
                                                IconButton(
                                                  visualDensity:
                                                      VisualDensity.compact,
                                                  padding: EdgeInsets.zero,
                                                  constraints:
                                                      const BoxConstraints(
                                                    minWidth: 32,
                                                    minHeight: 32,
                                                  ),
                                                  tooltip:
                                                      'Xóa mẫu thô #${raw.id}',
                                                  icon: const Icon(
                                                    Icons
                                                        .delete_outline_rounded,
                                                    color: AppColors.dangerDot,
                                                    size: 19,
                                                  ),
                                                  onPressed: () async {
                                                    await widget
                                                        .onDeleteSingleRaw(
                                                      raw.id,
                                                    );
                                                    setSheetState(() {});
                                                  },
                                                ),
                                              ],
                                            ),
                                            const SizedBox(height: 6),
                                            Wrap(
                                              spacing: 6,
                                              runSpacing: 6,
                                              children: [
                                                StatusPill(
                                                  label: raw.dataQuality,
                                                  tone: qualityTone,
                                                ),
                                                StatusPill(
                                                  label: groupLabel,
                                                  tone: raw.medianRecordId !=
                                                          null
                                                      ? StatusTone.info
                                                      : StatusTone.neutral,
                                                ),
                                              ],
                                            ),
                                            const SizedBox(height: 8),
                                            _MetricSummaryStrip(
                                              moisture:
                                                  '${raw.moisture.toStringAsFixed(1)}%',
                                              temperature:
                                                  '${raw.temperature.toStringAsFixed(1)}°C',
                                              ph: raw.ph.toStringAsFixed(1),
                                              ec: '${raw.ec.round()}',
                                            ),
                                          ],
                                        ),
                                      );
                                    },
                                  ),
                      ),
                      if (totalPages > 1 || _totalRaw > 0) ...[
                        const SizedBox(height: 10),
                        _buildPagerBar(
                          prevKey: const Key('raw-pager-prev'),
                          nextKey: const Key('raw-pager-next'),
                          labelKey: const Key('raw-pager-label'),
                          page: page,
                          totalPages: totalPages,
                          isLoading: widget.isLoadingRawPage,
                          onChangePage: _goToRawPage,
                        ),
                      ],
                    ],
                  ),
                ),
              ),
            );
          },
        );
      },
    ).whenComplete(() {
      _rawSheetSetter = null;
    });
  }

  @override
  Widget build(BuildContext context) {
    final fullFmt = DateFormat('HH:mm dd/MM/yyyy');
    final items = _visibleMedianItems();
    final page = _effectiveMedianPage;
    final totalPages = _totalMedianPages;
    final startIdx =
        _totalMedian == 0 ? 0 : ((page - 1) * widget.pageSize) + 1;
    final endIdx = _totalMedian == 0
        ? 0
        : (startIdx + items.length - 1).clamp(startIdx, _totalMedian);

    return RefreshIndicator(
      onRefresh: widget.onRefresh,
      color: AppColors.botanical,
      child: ListView(
        controller: _scrollController,
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 48),
        children: [
          Row(
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Lịch sử đo đất',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      _totalMedian > 0
                          ? 'Hiển thị $startIdx–$endIdx / $_totalMedian lần đo (${widget.pageSize} mẫu/trang)'
                          : '0 lần đo đã chốt',
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.inkSecondary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              OutlinedButton.icon(
                key: const Key('history-open-raw-btn'),
                style: OutlinedButton.styleFrom(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 8,
                  ),
                  minimumSize: const Size(0, 38),
                  textStyle: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                onPressed: () => _openRawHistorySheet(context),
                icon: const Icon(Icons.list_alt_rounded, size: 17),
                label: const Text('Dữ liệu thô'),
              ),
            ],
          ),
          const SizedBox(height: 14),
          if (widget.isLoadingMedianPage && items.isEmpty)
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 40),
              child: Center(
                child: CircularProgressIndicator(color: AppColors.botanical),
              ),
            )
          else if (items.isEmpty)
            const _EmptyHistoryCard(
              message:
                  'Chưa có lần đo nào được chốt. Hãy bấm nút Đo tròn ở giữa màn hình để bắt đầu đo 1 điểm.',
            )
          else
            ...items.map((item) {
              final quality = item.dataQuality;
              final String? qualityLabel;
              final StatusTone qualityTone;
              if (quality == 'AIR_IDLE') {
                qualityLabel = 'Ngoài không khí';
                qualityTone = StatusTone.warning;
              } else if (quality == 'HARDWARE_ERROR') {
                qualityLabel = 'Lỗi cảm biến';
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
                            child: Column(
                              crossAxisAlignment: CrossAxisAlignment.start,
                              children: [
                                Text(
                                  _zoneLabelForRecord(item),
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 14,
                                    fontWeight: FontWeight.w700,
                                    color: AppColors.inkPrimary,
                                  ),
                                ),
                                const SizedBox(height: 2),
                                Text(
                                  fullFmt.format(item.createdAt),
                                  style: const TextStyle(
                                    fontSize: 12,
                                    color: AppColors.inkMuted,
                                    fontFeatures: AppTheme.tabularFigures,
                                  ),
                                ),
                              ],
                            ),
                          ),
                          if (qualityLabel != null) ...[
                            const SizedBox(width: 6),
                            StatusPill(label: qualityLabel, tone: qualityTone),
                          ],
                        ],
                      ),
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
          if (totalPages > 1 || _totalMedian > widget.pageSize) ...[
            const SizedBox(height: 6),
            _buildPagerBar(
              prevKey: const Key('median-pager-prev'),
              nextKey: const Key('median-pager-next'),
              labelKey: const Key('median-pager-label'),
              page: page,
              totalPages: totalPages,
              isLoading: widget.isLoadingMedianPage,
              onChangePage: _goToMedianPage,
            ),
          ],
        ],
      ),
    );
  }
}

class _EmptyHistoryCard extends StatelessWidget {
  final String message;

  const _EmptyHistoryCard({required this.message});

  @override
  Widget build(BuildContext context) {
    return SurfaceCard(
      padding: const EdgeInsets.all(24),
      child: Column(
        children: [
          const Icon(Icons.inbox_outlined, size: 40, color: AppColors.inkMuted),
          const SizedBox(height: 10),
          Text(
            message,
            textAlign: TextAlign.center,
            style: const TextStyle(
              fontSize: 13.5,
              color: AppColors.inkSecondary,
              height: 1.45,
            ),
          ),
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
        color: AppColors.canvas,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Row(
        children: [
          Expanded(child: _MiniMetric(label: 'Ẩm', value: moisture)),
          Expanded(child: _MiniMetric(label: 'pH', value: ph)),
          Expanded(child: _MiniMetric(label: 'Nhiệt', value: temperature)),
          Expanded(child: _MiniMetric(label: 'EC', value: ec)),
        ],
      ),
    );
  }
}

class _MiniMetric extends StatelessWidget {
  final String label;
  final String value;

  const _MiniMetric({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Column(
      children: [
        Text(
          label,
          style: const TextStyle(fontSize: 11.5, color: AppColors.inkMuted),
        ),
        const SizedBox(height: 2),
        Text(
          value,
          maxLines: 1,
          overflow: TextOverflow.ellipsis,
          style: const TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w700,
            color: AppColors.inkPrimary,
            fontFeatures: AppTheme.tabularFigures,
          ),
        ),
      ],
    );
  }
}
