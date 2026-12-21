import 'dart:async';
import 'dart:io';
import 'dart:math' as math;
import 'dart:ui' as ui;

import 'package:flutter/foundation.dart';
import 'package:flutter/painting.dart';
import 'package:flutter/services.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:http/http.dart' as http;
import 'package:latlong2/latlong.dart';
import 'package:path_provider/path_provider.dart';

class TileCoordKey {
  final int z;
  final int x;
  final int y;

  const TileCoordKey(this.z, this.x, this.y);

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      (other is TileCoordKey && z == other.z && x == other.x && y == other.y);

  @override
  int get hashCode => Object.hash(z, x, y);
}

class TilePrecacheResult {
  final int totalTiles;
  final int downloaded;
  final int alreadyCached;
  final int failed;
  final int downloadedBytes;
  final bool cancelled;

  const TilePrecacheResult({
    required this.totalTiles,
    required this.downloaded,
    required this.alreadyCached,
    required this.failed,
    required this.downloadedBytes,
    this.cancelled = false,
  });

  int get availableTiles => downloaded + alreadyCached;
}

class OfflineTileCacheStats {
  final int tileCount;
  final int totalBytes;

  const OfflineTileCacheStats({
    required this.tileCount,
    required this.totalBytes,
  });

  String get formattedSize {
    if (totalBytes < 1024) return '$totalBytes B';
    if (totalBytes < 1024 * 1024) {
      return '${(totalBytes / 1024).toStringAsFixed(0)} KB';
    }
    return '${(totalBytes / (1024 * 1024)).toStringAsFixed(1)} MB';
  }
}

/// Bộ đệm ảnh bản đồ vệ tinh/đường thuần Dart lưu cục bộ dưới dạng file tile,
/// không phụ thuộc thư viện native hay SQLite.
class OfflineTileCache {
  static const String esriSatelliteLayerId = 'esri_sat';
  static const String osmStreetLayerId = 'osm_street';
  static const String esriSatelliteTemplate =
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
  static const String osmStreetTemplate =
      'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  static const String userAgent = 'com.smartsoil.app';

  static final OfflineTileCache instance = OfflineTileCache();

  final Directory? _rootDirOverride;
  final http.Client _httpClient;
  final bool _ownsClient;

  String? _cachedRootPath;
  bool _initAttempted = false;

  OfflineTileCache({
    Directory? rootDirOverride,
    http.Client? httpClient,
  })  : _rootDirOverride = rootDirOverride,
        _httpClient = httpClient ?? http.Client(),
        _ownsClient = httpClient == null {
    if (rootDirOverride != null) {
      _cachedRootPath = rootDirOverride.path;
      _initAttempted = true;
    }
  }

  String? get cachedRootPath => _cachedRootPath;

  static (int x, int y) latLonToTile(double lat, double lon, int zoom) {
    final clampedLat = lat.clamp(-85.05112878, 85.05112878);
    final latRad = clampedLat * math.pi / 180.0;
    final n = 1 << zoom;
    final x = (((lon + 180.0) / 360.0) * n).floor().clamp(0, n - 1);
    final y = ((1.0 -
                math.log(math.tan(latRad) + 1.0 / math.cos(latRad)) / math.pi) /
            2.0 *
            n)
        .floor()
        .clamp(0, n - 1);
    return (x, y);
  }

  static List<TileCoordKey> tilesInRadius({
    required LatLng center,
    double radiusMeters = 350.0,
    int minZoom = 15,
    int maxZoom = 17,
    int maxTiles = 260,
  }) {
    final clampedLat = center.latitude.clamp(-85.0, 85.0);
    const metersPerDegLat = 111320.0;
    final dLat = radiusMeters / metersPerDegLat;
    final cosLat = math.cos(clampedLat * math.pi / 180.0).clamp(0.05, 1.0);
    final dLon = radiusMeters / (metersPerDegLat * cosLat);

    final minLat = (clampedLat - dLat).clamp(-85.05, 85.05);
    final maxLat = (clampedLat + dLat).clamp(-85.05, 85.05);
    final minLon = (center.longitude - dLon).clamp(-180.0, 180.0);
    final maxLon = (center.longitude + dLon).clamp(-180.0, 180.0);

    final result = <TileCoordKey>[];
    for (int z = minZoom; z <= maxZoom; z++) {
      final (xMin, yTop) = latLonToTile(maxLat, minLon, z);
      final (xMax, yBottom) = latLonToTile(minLat, maxLon, z);
      for (int x = xMin; x <= xMax; x++) {
        for (int y = yTop; y <= yBottom; y++) {
          result.add(TileCoordKey(z, x, y));
          if (result.length >= maxTiles) {
            return result;
          }
        }
      }
    }
    return result;
  }

  static String resolveTileUrl(String template, TileCoordKey key) {
    return template
        .replaceAll('{z}', '${key.z}')
        .replaceAll('{x}', '${key.x}')
        .replaceAll('{y}', '${key.y}');
  }

  Future<Directory?> ensureInitialized() async {
    if (kIsWeb) return null;
    if (_cachedRootPath != null) {
      final dir = Directory(_cachedRootPath!);
      if (!await dir.exists()) {
        await dir.create(recursive: true);
      }
      return dir;
    }
    if (_initAttempted) return null;
    _initAttempted = true;
    try {
      final base = _rootDirOverride ?? await getApplicationSupportDirectory();
      final root = Directory('${base.path}${Platform.pathSeparator}offline_map_tiles');
      if (!await root.exists()) {
        await root.create(recursive: true);
      }
      _cachedRootPath = root.path;
      return root;
    } on MissingPluginException {
      return null;
    } catch (_) {
      return null;
    }
  }

  File? syncTileFile(String layerId, int z, int x, int y) {
    final root = _cachedRootPath;
    if (root == null || kIsWeb) return null;
    final sep = Platform.pathSeparator;
    return File('$root$sep$layerId$sep$z$sep$x$sep$y.tile');
  }

  Future<void> writeTileBytesAtomic(File target, Uint8List bytes) async {
    if (bytes.isEmpty) return;
    try {
      final parent = target.parent;
      if (!await parent.exists()) {
        await parent.create(recursive: true);
      }
      final tmp = File('${target.path}.tmp');
      await tmp.writeAsBytes(bytes, flush: true);
      await tmp.rename(target.path);
    } catch (_) {
      // Bỏ qua lỗi ghi bộ nhớ đệm cục bộ để không ảnh hưởng hiển thị bản đồ.
    }
  }

  Future<TilePrecacheResult> precacheRegion({
    required LatLng center,
    double radiusMeters = 350.0,
    int minZoom = 15,
    int maxZoom = 17,
    String layerId = esriSatelliteLayerId,
    String urlTemplate = esriSatelliteTemplate,
    int maxTiles = 260,
    int concurrency = 4,
    void Function(int completed, int total)? onProgress,
    bool Function()? isCancelled,
  }) async {
    final root = await ensureInitialized();
    final tiles = tilesInRadius(
      center: center,
      radiusMeters: radiusMeters,
      minZoom: minZoom,
      maxZoom: maxZoom,
      maxTiles: maxTiles,
    );
    if (root == null || tiles.isEmpty) {
      return TilePrecacheResult(
        totalTiles: tiles.length,
        downloaded: 0,
        alreadyCached: 0,
        failed: tiles.length,
        downloadedBytes: 0,
      );
    }

    int completed = 0;
    int downloaded = 0;
    int alreadyCached = 0;
    int failed = 0;
    int downloadedBytes = 0;
    bool cancelled = false;
    int nextIndex = 0;

    Future<void> worker() async {
      while (true) {
        if (isCancelled?.call() == true) {
          cancelled = true;
          return;
        }
        if (nextIndex >= tiles.length) return;
        final key = tiles[nextIndex++];
        final file = syncTileFile(layerId, key.z, key.x, key.y);
        if (file == null) {
          failed++;
        } else if (await file.exists() && await file.length() > 0) {
          alreadyCached++;
        } else {
          final url = resolveTileUrl(urlTemplate, key);
          try {
            final res = await _httpClient
                .get(
                  Uri.parse(url),
                  headers: const {'User-Agent': userAgent},
                )
                .timeout(const Duration(seconds: 8));
            if (res.statusCode == 200 && res.bodyBytes.isNotEmpty) {
              await writeTileBytesAtomic(file, res.bodyBytes);
              downloaded++;
              downloadedBytes += res.bodyBytes.length;
            } else {
              failed++;
            }
          } catch (_) {
            failed++;
          }
        }
        completed++;
        onProgress?.call(completed, tiles.length);
      }
    }

    final workerCount = math.min(math.max(1, concurrency), tiles.length);
    await Future.wait(List.generate(workerCount, (_) => worker()));

    return TilePrecacheResult(
      totalTiles: tiles.length,
      downloaded: downloaded,
      alreadyCached: alreadyCached,
      failed: failed,
      downloadedBytes: downloadedBytes,
      cancelled: cancelled,
    );
  }

  Future<OfflineTileCacheStats> getStats() async {
    final root = await ensureInitialized();
    if (root == null || !await root.exists()) {
      return const OfflineTileCacheStats(tileCount: 0, totalBytes: 0);
    }
    int count = 0;
    int bytes = 0;
    try {
      await for (final entity in root.list(recursive: true, followLinks: false)) {
        if (entity is File && entity.path.endsWith('.tile')) {
          count++;
          bytes += await entity.length();
        }
      }
    } catch (_) {}
    return OfflineTileCacheStats(tileCount: count, totalBytes: bytes);
  }

  Future<void> clearCache() async {
    final root = await ensureInitialized();
    if (root == null || !await root.exists()) return;
    try {
      await root.delete(recursive: true);
      await root.create(recursive: true);
    } catch (_) {}
  }

  void dispose() {
    if (_ownsClient) {
      _httpClient.close();
    }
  }
}

/// TileProvider ưu tiên đọc tile ảnh đã lưu cục bộ trên máy:
/// - Khi `offlineOnly = true`: trả ảnh file nếu đã tải trước, nếu chưa có trả ảnh trong suốt
///   để nền lưới tọa độ `OfflineGridLayer` hiển thị mượt phía dưới mà không phát sinh lỗi mạng.
/// - Khi `offlineOnly = false`: đọc từ bộ nhớ đệm nếu có, chưa có thì tải mạng và tự lưu đệm.
class OfflineAwareTileProvider extends TileProvider {
  final OfflineTileCache cache;
  final String layerId;
  final bool offlineOnly;
  final http.Client _client;

  OfflineAwareTileProvider({
    required this.cache,
    required this.layerId,
    required this.offlineOnly,
    http.Client? httpClient,
    super.headers,
  }) : _client = httpClient ?? http.Client();

  @override
  ImageProvider getImage(TileCoordinates coordinates, TileLayer options) {
    final z = coordinates.z;
    final x = coordinates.x;
    final y = options.tms ? ((1 << z) - 1) - coordinates.y : coordinates.y;
    final file = cache.syncTileFile(layerId, z, x, y);

    if (file != null) {
      try {
        if (file.existsSync() && file.lengthSync() > 0) {
          return FileImage(file);
        }
      } catch (_) {}
    }

    if (offlineOnly) {
      return MemoryImage(TileProvider.transparentImage);
    }

    final url = getTileUrl(coordinates, options);
    return _CachingNetworkTileImageProvider(
      url: url,
      headers: headers,
      httpClient: _client,
      cache: cache,
      targetFile: file,
    );
  }
}

@immutable
class _CachingNetworkTileImageProvider
    extends ImageProvider<_CachingNetworkTileImageProvider> {
  final String url;
  final Map<String, String> headers;
  final http.Client httpClient;
  final OfflineTileCache cache;
  final File? targetFile;

  const _CachingNetworkTileImageProvider({
    required this.url,
    required this.headers,
    required this.httpClient,
    required this.cache,
    required this.targetFile,
  });

  @override
  ImageStreamCompleter loadImage(
    _CachingNetworkTileImageProvider key,
    ImageDecoderCallback decode,
  ) {
    return MultiFrameImageStreamCompleter(
      codec: _load(key, decode),
      scale: 1.0,
      debugLabel: url,
    );
  }

  Future<ui.Codec> _load(
    _CachingNetworkTileImageProvider key,
    ImageDecoderCallback decode,
  ) async {
    try {
      final res = await httpClient
          .get(Uri.parse(url), headers: headers)
          .timeout(const Duration(seconds: 8));
      if (res.statusCode == 200 && res.bodyBytes.isNotEmpty) {
        final file = targetFile;
        if (file != null) {
          unawaited(cache.writeTileBytesAtomic(file, res.bodyBytes));
        }
        final buffer = await ui.ImmutableBuffer.fromUint8List(res.bodyBytes);
        return decode(buffer);
      }
    } catch (_) {
      scheduleMicrotask(() => PaintingBinding.instance.imageCache.evict(key));
    }
    final fallback =
        await ui.ImmutableBuffer.fromUint8List(TileProvider.transparentImage);
    return decode(fallback);
  }

  @override
  SynchronousFuture<_CachingNetworkTileImageProvider> obtainKey(
    ImageConfiguration configuration,
  ) =>
      SynchronousFuture(this);

  @override
  bool operator ==(Object other) =>
      identical(this, other) ||
      (other is _CachingNetworkTileImageProvider && url == other.url);

  @override
  int get hashCode => url.hashCode;
}
