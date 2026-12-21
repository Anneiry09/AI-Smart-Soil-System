import 'dart:async';

import 'package:flutter/material.dart';

import '../models/offline_models.dart';
import '../services/offline_local_store.dart';
import '../services/offline_sync_manager.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';

/// Mở bottom sheet quản lý hàng đợi đồng bộ các điểm đo ngoại tuyến.
Future<void> showOfflineQueueSheet(
  BuildContext context, {
  required int userId,
  required OfflineLocalStore store,
  required OfflineSyncManager syncManager,
  VoidCallback? onQueueChanged,
}) {
  return showModalBottomSheet<void>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(ctx).size.height * 0.86,
        ),
        child: OfflineQueueSheet(
          userId: userId,
          store: store,
          syncManager: syncManager,
          onQueueChanged: onQueueChanged,
        ),
      ),
    ),
  );
}

class OfflineQueueSheet extends StatefulWidget {
  final int userId;
  final OfflineLocalStore store;
  final OfflineSyncManager syncManager;
  final VoidCallback? onQueueChanged;

  const OfflineQueueSheet({
    super.key,
    required this.userId,
    required this.store,
    required this.syncManager,
    this.onQueueChanged,
  });

  @override
  State<OfflineQueueSheet> createState() => _OfflineQueueSheetState();
}

class _OfflineQueueSheetState extends State<OfflineQueueSheet> {
  List<OfflineBatchRecord> _items = const [];
  bool _loading = true;
  bool _busyAction = false;

  @override
  void initState() {
    super.initState();
    widget.syncManager.state.addListener(_onSyncStateChanged);
    unawaited(_loadQueue());
  }

  @override
  void dispose() {
    widget.syncManager.state.removeListener(_onSyncStateChanged);
    super.dispose();
  }

  void _onSyncStateChanged() {
    if (mounted) {
      unawaited(_loadQueue());
    }
  }

  Future<void> _loadQueue() async {
    final loaded = await widget.store.loadQueue(widget.userId);
    final sorted = List<OfflineBatchRecord>.from(loaded)
      ..sort((a, b) => b.measuredAtUtc.compareTo(a.measuredAtUtc));
    if (!mounted) return;
    setState(() {
      _items = sorted;
      _loading = false;
    });
  }

  Future<void> _syncNow() async {
    if (_busyAction) return;
    setState(() => _busyAction = true);
    try {
      await widget.syncManager.syncNow(manual: true);
      await _loadQueue();
      widget.onQueueChanged?.call();
    } finally {
      if (mounted) {
        setState(() => _busyAction = false);
      }
    }
  }

  Future<void> _clearSynced() async {
    if (_busyAction) return;
    setState(() => _busyAction = true);
    try {
      await widget.store.removeSyncedBatches(widget.userId);
      await widget.syncManager.refreshCounts();
      await _loadQueue();
      widget.onQueueChanged?.call();
    } finally {
      if (mounted) {
        setState(() => _busyAction = false);
      }
    }
  }

  Future<void> _deleteItem(OfflineBatchRecord item) async {
    if (_busyAction) return;
    setState(() => _busyAction = true);
    try {
      await widget.store.deleteBatch(widget.userId, item.clientBatchUuid);
      await widget.syncManager.refreshCounts();
      await _loadQueue();
      widget.onQueueChanged?.call();
    } finally {
      if (mounted) {
        setState(() => _busyAction = false);
      }
    }
  }

  ({String label, StatusTone tone}) _statusBadge(OfflineBatchStatus status) {
    switch (status) {
      case OfflineBatchStatus.pending:
        return (label: 'Chờ đồng bộ', tone: StatusTone.warning);
      case OfflineBatchStatus.syncing:
        return (label: 'Đang đồng bộ', tone: StatusTone.info);
      case OfflineBatchStatus.synced:
        return (label: 'Đã đồng bộ', tone: StatusTone.optimal);
      case OfflineBatchStatus.rejectedOwnership:
        return (label: 'Bị từ chối sở hữu', tone: StatusTone.danger);
      case OfflineBatchStatus.failed:
        return (label: 'Đồng bộ lỗi', tone: StatusTone.danger);
    }
  }

  bool _canRemoveItem(OfflineBatchStatus status) {
    return status == OfflineBatchStatus.rejectedOwnership ||
        status == OfflineBatchStatus.failed ||
        status == OfflineBatchStatus.synced;
  }

  Widget _buildItemCard(OfflineBatchRecord item) {
    final badge = _statusBadge(item.status);
    final title = (item.pointLabel != null && item.pointLabel!.trim().isNotEmpty)
        ? item.pointLabel!.trim()
        : 'Điểm đo ${item.deviceId}';
    final ph = item.calibratedPreview['ph'];
    final moisture = item.calibratedPreview['moisture'];
    final ec = item.calibratedPreview['ec'];
    final metricsParts = <String>[
      if (moisture != null) 'Ẩm ${moisture.toStringAsFixed(1)}%',
      if (ph != null) 'pH ${ph.toStringAsFixed(1)}',
      if (ec != null) 'EC ${ec.toStringAsFixed(0)}',
    ];
    final showWarning = item.status == OfflineBatchStatus.rejectedOwnership ||
        item.status == OfflineBatchStatus.failed;
    final warningText = (item.lastError != null && item.lastError!.trim().isNotEmpty)
        ? item.lastError!.trim()
        : (item.status == OfflineBatchStatus.rejectedOwnership
            ? 'Thiết bị không còn thuộc quyền sở hữu của tài khoản này.'
            : 'Chưa thể gửi lên máy chủ. Bấm «Đồng bộ ngay» để thử lại.');

    return Padding(
      padding: const EdgeInsets.only(bottom: 10),
      child: SurfaceCard(
        padding: const EdgeInsets.all(12),
        radius: 14,
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        title,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        '${item.deviceId} · ${FarmerLabels.formatFriendlyTime(item.measuredAtUtc)} · ${item.rawSamples.length} mẫu',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 12,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                StatusPill(
                  label: badge.label,
                  tone: badge.tone,
                  showDot: true,
                ),
              ],
            ),
            if (metricsParts.isNotEmpty) ...[
              const SizedBox(height: 6),
              Text(
                '${metricsParts.join(' · ')} · ${item.lat != null && item.lon != null ? 'Đã gắn vị trí' : 'Chưa chọn vị trí'}',
                style: const TextStyle(
                  fontSize: 12.5,
                  color: AppColors.inkSecondary,
                  fontFeatures: AppTheme.tabularFigures,
                ),
              ),
            ],
            if (showWarning) ...[
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(9),
                decoration: BoxDecoration(
                  color: AppColors.dangerBg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.dangerBorder),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Icon(
                      Icons.warning_amber_rounded,
                      size: 17,
                      color: AppColors.dangerDot,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        warningText,
                        style: const TextStyle(
                          fontSize: 12.5,
                          height: 1.35,
                          fontWeight: FontWeight.w500,
                          color: AppColors.dangerInk,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
            if (_canRemoveItem(item.status)) ...[
              const SizedBox(height: 6),
              Align(
                alignment: Alignment.centerRight,
                child: TextButton.icon(
                  style: TextButton.styleFrom(
                    foregroundColor: AppColors.dangerInk,
                    visualDensity: VisualDensity.compact,
                  ),
                  onPressed: _busyAction ? null : () => _deleteItem(item),
                  icon: const Icon(Icons.delete_outline_rounded, size: 17),
                  label: const Text('Xóa mục này'),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return ValueListenableBuilder<OfflineSyncSnapshot>(
      valueListenable: widget.syncManager.state,
      builder: (context, snapshot, _) {
        final hasSynced =
            _items.any((item) => item.status == OfflineBatchStatus.synced);
        final isSyncing = snapshot.isSyncing || _busyAction;

        return Padding(
          padding: const EdgeInsets.fromLTRB(16, 12, 16, 18),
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
              const SizedBox(height: 12),
              Row(
                children: [
                  const Icon(
                    Icons.cloud_sync_rounded,
                    color: AppColors.botanical,
                    size: 22,
                  ),
                  const SizedBox(width: 8),
                  const Expanded(
                    child: Text(
                      'Hàng đợi đồng bộ ngoại tuyến',
                      style: TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  if (Navigator.of(context).canPop())
                    IconButton(
                      icon: const Icon(Icons.close_rounded, size: 20),
                      onPressed: () => Navigator.of(context).pop(),
                    ),
                ],
              ),
              if (snapshot.statusMessage != null &&
                  snapshot.statusMessage!.trim().isNotEmpty) ...[
                const SizedBox(height: 6),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 8,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.infoBg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AppColors.infoBorder),
                  ),
                  child: Text(
                    snapshot.statusMessage!,
                    style: const TextStyle(
                      fontSize: 12.5,
                      color: AppColors.infoInk,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 10),
              Row(
                children: [
                  Expanded(
                    child: ElevatedButton.icon(
                      onPressed: isSyncing ? null : _syncNow,
                      icon: isSyncing
                          ? const SizedBox(
                              width: 16,
                              height: 16,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: Colors.white,
                              ),
                            )
                          : const Icon(Icons.sync_rounded, size: 18),
                      label: Text(isSyncing ? 'Đang đồng bộ...' : 'Đồng bộ ngay'),
                    ),
                  ),
                  if (hasSynced) ...[
                    const SizedBox(width: 8),
                    OutlinedButton(
                      onPressed: isSyncing ? null : _clearSynced,
                      child: const Text('Dọn mục đã đồng bộ'),
                    ),
                  ],
                ],
              ),
              const SizedBox(height: 12),
              if (_loading)
                const Padding(
                  padding: EdgeInsets.symmetric(vertical: 28),
                  child: Center(
                    child: CircularProgressIndicator(color: AppColors.botanical),
                  ),
                )
              else if (_items.isEmpty)
                const SurfaceCard(
                  backgroundColor: AppColors.subtle,
                  padding: EdgeInsets.all(16),
                  child: Text(
                    'Chưa có điểm đo ngoại tuyến nào trong hàng đợi.',
                    textAlign: TextAlign.center,
                    style: TextStyle(
                      fontSize: 13.5,
                      color: AppColors.inkSecondary,
                    ),
                  ),
                )
              else
                Flexible(
                  child: ListView.builder(
                    shrinkWrap: true,
                    itemCount: _items.length,
                    itemBuilder: (ctx, idx) => _buildItemCard(_items[idx]),
                  ),
                ),
            ],
          ),
        );
      },
    );
  }
}
