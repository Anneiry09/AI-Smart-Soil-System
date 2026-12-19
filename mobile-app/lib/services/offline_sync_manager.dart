import 'dart:async';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter/foundation.dart';

import '../models/offline_models.dart';
import 'api_service.dart';
import 'offline_local_store.dart';

class OfflineSyncSnapshot {
  final bool isOnline;
  final bool isSyncing;
  final int pendingCount;
  final int rejectedCount;
  final int failedCount;
  final int syncedCount;
  final String? statusMessage;

  const OfflineSyncSnapshot({
    this.isOnline = true,
    this.isSyncing = false,
    this.pendingCount = 0,
    this.rejectedCount = 0,
    this.failedCount = 0,
    this.syncedCount = 0,
    this.statusMessage,
  });

  int get unsyncedCount => pendingCount + failedCount + rejectedCount;

  OfflineSyncSnapshot copyWith({
    bool? isOnline,
    bool? isSyncing,
    int? pendingCount,
    int? rejectedCount,
    int? failedCount,
    int? syncedCount,
    String? statusMessage,
    bool clearStatusMessage = false,
  }) {
    return OfflineSyncSnapshot(
      isOnline: isOnline ?? this.isOnline,
      isSyncing: isSyncing ?? this.isSyncing,
      pendingCount: pendingCount ?? this.pendingCount,
      rejectedCount: rejectedCount ?? this.rejectedCount,
      failedCount: failedCount ?? this.failedCount,
      syncedCount: syncedCount ?? this.syncedCount,
      statusMessage: clearStatusMessage
          ? null
          : (statusMessage ?? this.statusMessage),
    );
  }
}

class OfflineSyncSummary {
  final int synced;
  final int duplicates;
  final int rejected;
  final int failed;
  final bool skippedBecauseOffline;
  final bool skippedBecauseBusy;

  const OfflineSyncSummary({
    this.synced = 0,
    this.duplicates = 0,
    this.rejected = 0,
    this.failed = 0,
    this.skippedBecauseOffline = false,
    this.skippedBecauseBusy = false,
  });
}

class OfflineSyncManager {
  static const int maxBatchesPerRequest = 20;

  final OfflineLocalStore _store;
  final Stream<List<ConnectivityResult>> _connectivityStream;
  final Future<List<ConnectivityResult>> Function() _checkConnectivityFn;
  final Future<bool> Function() _refreshSessionFn;
  final Future<Map<String, dynamic>> Function(List<Map<String, dynamic>>)
  _syncBatchesFn;
  final VoidCallback? _onSyncCompletedWithNewData;

  final ValueNotifier<OfflineSyncSnapshot> state = ValueNotifier(
    const OfflineSyncSnapshot(),
  );

  int? _userId;
  StreamSubscription<List<ConnectivityResult>>? _connectivitySub;
  Future<OfflineSyncSummary>? _activeSync;
  bool _disposed = false;

  OfflineSyncManager({
    required OfflineLocalStore store,
    Stream<List<ConnectivityResult>>? connectivityStream,
    Future<List<ConnectivityResult>> Function()? checkConnectivityFn,
    Future<bool> Function()? refreshSessionFn,
    Future<Map<String, dynamic>> Function(List<Map<String, dynamic>>)?
    syncBatchesFn,
    VoidCallback? onSyncCompletedWithNewData,
  }) : _store = store,
       _connectivityStream =
           connectivityStream ?? Connectivity().onConnectivityChanged,
       _checkConnectivityFn =
           checkConnectivityFn ?? (() => Connectivity().checkConnectivity()),
       _refreshSessionFn =
           refreshSessionFn ?? ApiService.tryRefreshSessionForSync,
       _syncBatchesFn = syncBatchesFn ?? ApiService.syncOfflineBatches,
       _onSyncCompletedWithNewData = onSyncCompletedWithNewData;

  static bool _hasConnectivity(List<ConnectivityResult> results) {
    return results.any((r) => r != ConnectivityResult.none);
  }

  Future<void> initialize(int userId) async {
    if (_disposed) return;
    _userId = userId;

    await _store.resetStuckSyncingToPending(userId);

    var online = state.value.isOnline;
    try {
      final results = await _checkConnectivityFn();
      online = _hasConnectivity(results);
    } catch (_) {
      // Giữ trạng thái mặc định nếu plugin kiểm tra mạng không khả dụng.
    }

    if (!_disposed) {
      state.value = state.value.copyWith(isOnline: online);
    }
    await refreshCounts();

    await _connectivitySub?.cancel();
    if (_disposed) return;
    _connectivitySub = _connectivityStream.listen(
      _onConnectivityChanged,
      onError: (_) {},
    );
  }

  Future<void> _onConnectivityChanged(List<ConnectivityResult> results) async {
    if (_disposed) return;
    final wasOnline = state.value.isOnline;
    final nowOnline = _hasConnectivity(results);

    state.value = state.value.copyWith(isOnline: nowOnline);

    if (!wasOnline && nowOnline) {
      try {
        await _refreshSessionFn();
      } catch (_) {}
      if (!_disposed) {
        await _enqueueSync(manual: false, trustOnlineState: true);
      }
    }
  }

  Future<OfflineSyncSummary> syncNow({bool manual = false}) {
    return _enqueueSync(manual: manual, trustOnlineState: false);
  }

  Future<OfflineSyncSummary> _enqueueSync({
    required bool manual,
    required bool trustOnlineState,
  }) {
    final userId = _userId;
    if (_disposed || userId == null) {
      return Future.value(const OfflineSyncSummary());
    }
    if (_activeSync != null) {
      return Future.value(const OfflineSyncSummary(skippedBecauseBusy: true));
    }

    final future = _runSync(
      userId: userId,
      manual: manual,
      trustOnlineState: trustOnlineState,
    );
    _activeSync = future;
    return future.whenComplete(() {
      if (identical(_activeSync, future)) {
        _activeSync = null;
      }
    });
  }

  Future<OfflineSyncSummary> _runSync({
    required int userId,
    required bool manual,
    required bool trustOnlineState,
  }) async {
    var isOnline = trustOnlineState ? true : state.value.isOnline;
    if (!trustOnlineState) {
      try {
        final currentConn = await _checkConnectivityFn();
        isOnline = _hasConnectivity(currentConn);
      } catch (_) {}
    }

    if (!isOnline) {
      if (!_disposed) {
        state.value = state.value.copyWith(
          isOnline: false,
          statusMessage: manual
              ? 'Thiết bị đang ngoại tuyến. Dữ liệu sẽ tự động đồng bộ khi có mạng.'
              : state.value.statusMessage,
        );
      }
      await refreshCounts();
      return const OfflineSyncSummary(skippedBecauseOffline: true);
    }

    final allItems = await _store.loadQueue(userId);
    final candidates = allItems
        .where(
          (item) =>
              item.status == OfflineBatchStatus.pending ||
              item.status == OfflineBatchStatus.failed,
        )
        .toList();

    if (candidates.isEmpty) {
      await refreshCounts();
      if (!_disposed && manual) {
        state.value = state.value.copyWith(
          isOnline: true,
          statusMessage: 'Không có điểm đo nào chờ đồng bộ.',
        );
      }
      return const OfflineSyncSummary();
    }

    if (!_disposed) {
      state.value = state.value.copyWith(
        isOnline: true,
        isSyncing: true,
        statusMessage: 'Đang đồng bộ ${candidates.length} điểm đo...',
      );
    }

    var totalSynced = 0;
    var totalDuplicates = 0;
    var totalRejected = 0;
    var totalFailed = 0;
    var hitOfflineError = false;

    try {
      for (var i = 0; i < candidates.length; i += maxBatchesPerRequest) {
        final end = (i + maxBatchesPerRequest < candidates.length)
            ? i + maxBatchesPerRequest
            : candidates.length;
        final chunk = candidates.sublist(i, end);
        final chunkUuids = chunk
            .map((b) => b.clientBatchUuid.toLowerCase())
            .toSet();

        final markUtc = DateTime.now().toUtc();
        await _store.updateBatchStatuses(userId, (current) {
          return current.map((item) {
            if (chunkUuids.contains(item.clientBatchUuid.toLowerCase())) {
              return item.copyWith(
                status: OfflineBatchStatus.syncing,
                updatedAtUtc: markUtc,
              );
            }
            return item;
          }).toList();
        });

        try {
          final payload = chunk.map((b) => b.toSyncPayloadJson()).toList();
          final response = await _syncBatchesFn(payload);
          final rawResults =
              (response['results'] as List<dynamic>?) ?? const [];

          final resultsByUuid = <String, Map<String, dynamic>>{};
          for (final entry in rawResults) {
            if (entry is Map) {
              final map = Map<String, dynamic>.from(entry);
              final uuid = map['client_batch_uuid']
                  ?.toString()
                  .trim()
                  .toLowerCase();
              if (uuid != null && uuid.isNotEmpty) {
                resultsByUuid[uuid] = map;
              }
            }
          }

          final nowUtc = DateTime.now().toUtc();
          await _store.updateBatchStatuses(userId, (current) {
            return current.map((item) {
              final key = item.clientBatchUuid.toLowerCase();
              if (!chunkUuids.contains(key)) {
                return item;
              }
              final res = resultsByUuid[key];
              if (res == null) {
                totalFailed++;
                return item.copyWith(
                  status: OfflineBatchStatus.failed,
                  retryCount: item.retryCount + 1,
                  lastError: 'Máy chủ không trả kết quả cho điểm đo này.',
                  updatedAtUtc: nowUtc,
                );
              }

              final statusStr = (res['status'] ?? '')
                  .toString()
                  .trim()
                  .toUpperCase();
              final msg = res['message']?.toString().trim();
              final serverBatchId = (res['batch_id'] as num?)?.toInt();
              final serverTelemetryId =
                  (res['telemetry_record_id'] as num?)?.toInt();

              if (statusStr == 'SYNCED') {
                totalSynced++;
                return item.copyWith(
                  status: OfflineBatchStatus.synced,
                  serverBatchId: serverBatchId,
                  serverTelemetryId: serverTelemetryId,
                  clearLastError: true,
                  updatedAtUtc: nowUtc,
                );
              }
              if (statusStr == 'DUPLICATE_IGNORED') {
                totalDuplicates++;
                return item.copyWith(
                  status: OfflineBatchStatus.synced,
                  serverBatchId: serverBatchId,
                  serverTelemetryId: serverTelemetryId,
                  clearLastError: true,
                  updatedAtUtc: nowUtc,
                );
              }
              if (statusStr == 'REJECTED_OWNERSHIP') {
                totalRejected++;
                return item.copyWith(
                  status: OfflineBatchStatus.rejectedOwnership,
                  lastError: (msg != null && msg.isNotEmpty)
                      ? msg
                      : 'Thiết bị không còn thuộc quyền sở hữu của tài khoản này.',
                  updatedAtUtc: nowUtc,
                );
              }

              totalFailed++;
              return item.copyWith(
                status: OfflineBatchStatus.failed,
                retryCount: item.retryCount + 1,
                lastError: (msg != null && msg.isNotEmpty)
                    ? msg
                    : 'Đồng bộ thất bại ($statusStr).',
                updatedAtUtc: nowUtc,
              );
            }).toList();
          });
        } catch (error) {
          final nowUtc = DateTime.now().toUtc();
          if (ApiService.isNetworkOfflineError(error)) {
            hitOfflineError = true;
            await _store.updateBatchStatuses(userId, (current) {
              return current.map((item) {
                final key = item.clientBatchUuid.toLowerCase();
                if (chunkUuids.contains(key) &&
                    item.status == OfflineBatchStatus.syncing) {
                  return item.copyWith(
                    status: OfflineBatchStatus.pending,
                    updatedAtUtc: nowUtc,
                  );
                }
                return item;
              }).toList();
            });
            break;
          }

          final errMsg = error.toString().replaceFirst(
            RegExp(r'^Exception:\s*'),
            '',
          );
          await _store.updateBatchStatuses(userId, (current) {
            return current.map((item) {
              final key = item.clientBatchUuid.toLowerCase();
              if (chunkUuids.contains(key)) {
                totalFailed++;
                return item.copyWith(
                  status: OfflineBatchStatus.failed,
                  retryCount: item.retryCount + 1,
                  lastError: errMsg,
                  updatedAtUtc: nowUtc,
                );
              }
              return item;
            }).toList();
          });
        }
      }
    } finally {
      final counts = await _computeCounts(userId);
      if (!_disposed) {
        String? statusMessage;
        if (hitOfflineError) {
          statusMessage =
              'Mất kết nối mạng khi đang đồng bộ. Dữ liệu đã được giữ lại an toàn.';
        } else if (totalRejected > 0) {
          statusMessage =
              'Đã đồng bộ $totalSynced điểm đo ($totalRejected mục bị từ chối quyền sở hữu).';
        } else if (totalFailed > 0) {
          statusMessage =
              'Đã đồng bộ $totalSynced điểm đo ($totalFailed mục gặp lỗi, có thể thử lại).';
        } else if (totalSynced > 0 || totalDuplicates > 0) {
          statusMessage = 'Đồng bộ thành công ${totalSynced + totalDuplicates} điểm đo.';
        }

        state.value = state.value.copyWith(
          isOnline: hitOfflineError ? false : true,
          isSyncing: false,
          pendingCount: counts.pending,
          rejectedCount: counts.rejected,
          failedCount: counts.failed,
          syncedCount: counts.synced,
          statusMessage: statusMessage,
        );
      }
    }

    if (totalSynced > 0 && !_disposed) {
      _onSyncCompletedWithNewData?.call();
    }

    return OfflineSyncSummary(
      synced: totalSynced,
      duplicates: totalDuplicates,
      rejected: totalRejected,
      failed: totalFailed,
      skippedBecauseOffline: hitOfflineError,
    );
  }

  Future<void> refreshCounts() async {
    final userId = _userId;
    if (_disposed || userId == null) return;
    final counts = await _computeCounts(userId);
    if (_disposed) return;
    state.value = state.value.copyWith(
      pendingCount: counts.pending,
      rejectedCount: counts.rejected,
      failedCount: counts.failed,
      syncedCount: counts.synced,
    );
  }

  Future<({int pending, int rejected, int failed, int synced})> _computeCounts(
    int userId,
  ) async {
    final items = await _store.loadQueue(userId);
    var pending = 0;
    var rejected = 0;
    var failed = 0;
    var synced = 0;
    for (final item in items) {
      switch (item.status) {
        case OfflineBatchStatus.pending:
        case OfflineBatchStatus.syncing:
          pending++;
          break;
        case OfflineBatchStatus.rejectedOwnership:
          rejected++;
          break;
        case OfflineBatchStatus.failed:
          failed++;
          break;
        case OfflineBatchStatus.synced:
          synced++;
          break;
      }
    }
    return (
      pending: pending,
      rejected: rejected,
      failed: failed,
      synced: synced,
    );
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    unawaited(_connectivitySub?.cancel());
    _connectivitySub = null;
    state.dispose();
  }
}
