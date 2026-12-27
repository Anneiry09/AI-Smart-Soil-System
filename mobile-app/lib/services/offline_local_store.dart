import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:path_provider/path_provider.dart';

import '../models/ai_recommendation.dart';
import '../models/offline_models.dart';

/// Lưu trữ cache và hàng đợi đo offline dạng JSON nguyên tử, tách riêng theo `userId`.
class OfflineLocalStore {
  final Future<Directory> Function()? _directoryProvider;
  final bool _inMemory;
  final Map<String, String> _memoryFiles = {};
  final Map<String, Future<void>> _fileLocks = {};

  OfflineLocalStore({Future<Directory> Function()? directoryProvider})
    : _directoryProvider = directoryProvider,
      _inMemory = false;

  OfflineLocalStore.inMemory() : _directoryProvider = null, _inMemory = true;

  String _cacheFileName(int userId) => 'offline_cache_u$userId.json';
  String _queueFileName(int userId) => 'offline_queue_u$userId.json';

  Future<Directory> _resolveDir() async {
    final provider = _directoryProvider;
    if (provider != null) return provider();
    return getApplicationDocumentsDirectory();
  }

  Future<T> _synchronized<T>(String key, Future<T> Function() action) {
    final previous = _fileLocks[key] ?? Future<void>.value();
    final completer = Completer<T>();
    final next = previous.catchError((_) {}).then((_) async {
      try {
        final result = await action();
        completer.complete(result);
      } catch (err, st) {
        completer.completeError(err, st);
      }
    });
    _fileLocks[key] = next.catchError((_) {});
    return completer.future;
  }

  Future<String?> _readRawText(String fileName) async {
    if (_inMemory) {
      return _memoryFiles[fileName];
    }
    try {
      final dir = await _resolveDir();
      final file = File('${dir.path}${Platform.pathSeparator}$fileName');
      if (!await file.exists()) return null;
      return await file.readAsString(encoding: utf8);
    } catch (_) {
      return null;
    }
  }

  Future<void> _atomicWriteJson(String fileName, Object payload) async {
    final encoded = jsonEncode(payload);
    if (_inMemory) {
      _memoryFiles[fileName] = encoded;
      return;
    }
    final dir = await _resolveDir();
    if (!await dir.exists()) {
      await dir.create(recursive: true);
    }
    final targetPath = '${dir.path}${Platform.pathSeparator}$fileName';
    final tmpPath = '$targetPath.tmp';
    final tmpFile = File(tmpPath);
    try {
      await tmpFile.writeAsString(encoded, encoding: utf8, flush: true);
      await tmpFile.rename(targetPath);
    } catch (_) {
      if (await tmpFile.exists()) {
        try {
          await tmpFile.delete();
        } catch (_) {}
      }
      rethrow;
    }
  }

  Future<List<OfflineBatchRecord>> _readQueueUnlocked(int userId) async {
    final raw = await _readRawText(_queueFileName(userId));
    if (raw == null || raw.trim().isEmpty) return <OfflineBatchRecord>[];
    try {
      final decoded = jsonDecode(raw);
      if (decoded is! List) return <OfflineBatchRecord>[];
      final items = <OfflineBatchRecord>[];
      for (final entry in decoded) {
        if (entry is Map) {
          try {
            items.add(
              OfflineBatchRecord.fromJson(Map<String, dynamic>.from(entry)),
            );
          } catch (_) {
            // Bỏ qua bản ghi hỏng lẻ, không làm sập hàng đợi.
          }
        }
      }
      return items;
    } catch (_) {
      return <OfflineBatchRecord>[];
    }
  }

  Future<void> _writeQueueUnlocked(
    int userId,
    List<OfflineBatchRecord> items,
  ) async {
    await _atomicWriteJson(
      _queueFileName(userId),
      items.map((e) => e.toJson()).toList(),
    );
  }

  Future<OfflineUserCache?> loadCache(int userId) {
    final key = _cacheFileName(userId);
    return _synchronized(key, () async {
      final raw = await _readRawText(key);
      if (raw == null || raw.trim().isEmpty) return null;
      try {
        final decoded = jsonDecode(raw);
        if (decoded is! Map) return null;
        return OfflineUserCache.fromJson(Map<String, dynamic>.from(decoded));
      } catch (_) {
        return null;
      }
    });
  }

  Future<void> saveCache(OfflineUserCache cache) {
    final key = _cacheFileName(cache.userId);
    return _synchronized(key, () async {
      await _atomicWriteJson(key, cache.toJson());
    });
  }

  Future<List<OfflineBatchRecord>> loadQueue(int userId) {
    final key = _queueFileName(userId);
    return _synchronized(key, () => _readQueueUnlocked(userId));
  }

  Future<void> upsertBatch(OfflineBatchRecord batch) {
    final key = _queueFileName(batch.userId);
    return _synchronized(key, () async {
      final current = await _readQueueUnlocked(batch.userId);
      final idx = current.indexWhere(
        (item) => item.clientBatchUuid == batch.clientBatchUuid,
      );
      if (idx >= 0) {
        current[idx] = batch;
      } else {
        current.add(batch);
      }
      await _writeQueueUnlocked(batch.userId, current);
    });
  }

  Future<List<OfflineBatchRecord>> updateBatchStatuses(
    int userId,
    List<OfflineBatchRecord> Function(List<OfflineBatchRecord> current) updater,
  ) {
    final key = _queueFileName(userId);
    return _synchronized(key, () async {
      final current = await _readQueueUnlocked(userId);
      final updated = updater(List<OfflineBatchRecord>.from(current));
      await _writeQueueUnlocked(userId, updated);
      return updated;
    });
  }

  Future<int> removeSyncedBatches(int userId) {
    final key = _queueFileName(userId);
    return _synchronized(key, () async {
      final current = await _readQueueUnlocked(userId);
      final remaining = current
          .where((item) => item.status != OfflineBatchStatus.synced)
          .toList();
      final removedCount = current.length - remaining.length;
      if (removedCount > 0) {
        await _writeQueueUnlocked(userId, remaining);
      }
      return removedCount;
    });
  }

  Future<void> deleteBatch(int userId, String clientBatchUuid) {
    final key = _queueFileName(userId);
    return _synchronized(key, () async {
      final current = await _readQueueUnlocked(userId);
      final remaining = current
          .where((item) => item.clientBatchUuid != clientBatchUuid)
          .toList();
      if (remaining.length != current.length) {
        await _writeQueueUnlocked(userId, remaining);
      }
    });
  }

  Future<int> resetStuckSyncingToPending(int userId) {
    final key = _queueFileName(userId);
    return _synchronized(key, () async {
      final current = await _readQueueUnlocked(userId);
      var resetCount = 0;
      final now = DateTime.now().toUtc();
      final updated = current.map((item) {
        if (item.status == OfflineBatchStatus.syncing) {
          resetCount++;
          return item.copyWith(
            status: OfflineBatchStatus.pending,
            updatedAtUtc: now,
          );
        }
        return item;
      }).toList();
      if (resetCount > 0) {
        await _writeQueueUnlocked(userId, updated);
      }
      return resetCount;
    });
  }

  String _prefsFileName(int userId) => 'user_ui_prefs_u$userId.json';

  Future<Map<String, dynamic>> _readPrefsUnlocked(int userId) async {
    final raw = await _readRawText(_prefsFileName(userId));
    if (raw == null || raw.trim().isEmpty) return <String, dynamic>{};
    try {
      final decoded = jsonDecode(raw);
      if (decoded is Map) {
        return Map<String, dynamic>.from(decoded);
      }
    } catch (_) {}
    return <String, dynamic>{};
  }

  Future<void> saveSelectedZoneId(int userId, int? zoneId) {
    final key = _prefsFileName(userId);
    return _synchronized(key, () async {
      final prefs = await _readPrefsUnlocked(userId);
      prefs['selected_zone_id'] = zoneId;
      await _atomicWriteJson(key, prefs);
    });
  }

  Future<int?> loadSelectedZoneId(int userId) {
    final key = _prefsFileName(userId);
    return _synchronized(key, () async {
      final prefs = await _readPrefsUnlocked(userId);
      if (prefs['selected_zone_id'] is num) {
        return (prefs['selected_zone_id'] as num).toInt();
      }
      return null;
    });
  }

  Future<void> saveAiProviderMode(int userId, AiProviderMode mode) {
    final key = _prefsFileName(userId);
    return _synchronized(key, () async {
      final prefs = await _readPrefsUnlocked(userId);
      prefs['ai_provider_mode'] = mode.wireValue;
      await _atomicWriteJson(key, prefs);
    });
  }

  Future<AiProviderMode> loadAiProviderMode(int userId) {
    final key = _prefsFileName(userId);
    return _synchronized(key, () async {
      final prefs = await _readPrefsUnlocked(userId);
      return AiProviderMode.fromWireValue(prefs['ai_provider_mode']?.toString());
    });
  }
}
