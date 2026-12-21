import 'dart:async';
import 'dart:math' as math;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:latlong2/latlong.dart';
import '../models/device_control.dart';
import '../models/offline_models.dart';
import '../models/survey_map.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../services/gps_session_collector.dart';
import '../services/offline_tile_cache.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';
import '../utils/offline_geo_utils.dart';
import '../utils/offline_soil_preview.dart';
import '../widgets/app_toast.dart';
import '../widgets/offline_grid_layer.dart';
import '../widgets/pin_confirmation_sheet.dart';

/// Vẽ chấm tròn mờ kèm viền nét đứt cam cho các điểm đo lúc sóng yếu.
class _DashedCirclePainter extends CustomPainter {
  final Color fillColor;
  final Color strokeColor;

  const _DashedCirclePainter({
    required this.fillColor,
    required this.strokeColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    final center = Offset(size.width / 2, size.height / 2);
    final radius = (math.min(size.width, size.height) / 2) - 1.5;
    if (radius <= 0) return;

    final fillPaint = Paint()
      ..color = fillColor
      ..style = PaintingStyle.fill;
    canvas.drawCircle(center, radius, fillPaint);

    final strokePaint = Paint()
      ..color = strokeColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = 2.0
      ..strokeCap = StrokeCap.round;

    const int dashCount = 10;
    const double sweepPerSegment = (2 * math.pi) / dashCount;
    const double dashSweep = sweepPerSegment * 0.56;
    final rect = Rect.fromCircle(center: center, radius: radius);

    for (int i = 0; i < dashCount; i++) {
      final startAngle = i * sweepPerSegment;
      canvas.drawArc(rect, startAngle, dashSweep, false, strokePaint);
    }
  }

  @override
  bool shouldRepaint(covariant _DashedCirclePainter oldDelegate) {
    return oldDelegate.fillColor != fillColor ||
        oldDelegate.strokeColor != strokeColor;
  }
}

class SoilMapScreen extends StatefulWidget {
  final String? deviceId;
  final bool embeddedInTab;
  final bool autoLoadOnInit;
  final bool enableTileLayer;
  final int refreshToken;
  final int? selectedZoneId;
  final ValueChanged<int?>? onZoneChanged;
  final bool isTabVisible;
  final LatLng? initialUserLocation;
  final double? initialUserAccuracyM;
  final bool isOfflineMode;
  final List<FarmZoneItem> cachedZones;
  final List<SurveyPointData> cachedSurveyPoints;
  final List<OfflineBatchRecord> pendingOfflineBatches;
  final VoidCallback? onMeasureOfflineBle;
  final ValueChanged<List<SurveyPointData>>? onSurveyPointsLoaded;

  const SoilMapScreen({
    super.key,
    this.deviceId,
    this.embeddedInTab = false,
    this.autoLoadOnInit = true,
    this.enableTileLayer = true,
    this.refreshToken = 0,
    this.selectedZoneId,
    this.onZoneChanged,
    this.isTabVisible = true,
    this.initialUserLocation,
    this.initialUserAccuracyM,
    this.isOfflineMode = false,
    this.cachedZones = const [],
    this.cachedSurveyPoints = const [],
    this.pendingOfflineBatches = const [],
    this.onMeasureOfflineBle,
    this.onSurveyPointsLoaded,
  });

  @override
  State<SoilMapScreen> createState() => _SoilMapScreenState();
}

class _SoilMapScreenState extends State<SoilMapScreen> {
  static const String _esriSatelliteUrl =
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
  static const String _osmStreetUrl =
      'https://tile.openstreetmap.org/{z}/{x}/{y}.png';
  static const String _userAgent = 'com.smartsoil.app';

  final MapController _mapController = MapController();
  final GpsSessionCollector _gpsCollector = GpsSessionCollector();

  bool _isSatellite = true;
  bool _showUnlocatedView = false;
  String _deployMode = 'PORTABLE'; // PORTABLE | FIXED
  String _selectedMetric = 'moisture';
  String _boundaryMode = 'convex_hull';
  double _bufferM = 1.5;
  bool _useConcave = false;
  bool _excludeOutliers = false;

  List<FarmZoneItem> _zones = [];
  int? _selectedZoneId;
  SurveyAreaData? _surveyArea;
  ZoneMapSummary? _zoneSummary;
  List<SoilBatchItem> _unlocatedBatches = [];
  DeviceControlState? _esp32Control;

  Timer? _batchPollTimer;
  Timer? _gpsDraftTimer;
  bool _isBatchPolling = false;
  bool _isLoadingMap = false;
  bool _isSubmitting = false;
  bool _isLocatingCamera = false;
  bool _detectedNetworkOffline = false;

  bool get _effectiveOfflineMode =>
      widget.isOfflineMode || _detectedNetworkOffline;

  List<FarmZoneItem> get _activeZones =>
      _zones.isNotEmpty ? _zones : widget.cachedZones;

  List<List<LatLng>> _cachedZoneBoundaryRings() {
    final rings = <List<LatLng>>[];
    final source = _activeZones;
    for (final zone in source) {
      if (_selectedZoneId != null && zone.id != _selectedZoneId) continue;
      final polygons = parseGeoJsonPolygons(zone.boundaryGeojson);
      for (final ring in polygons) {
        if (ring.length >= 3) {
          rings.add(ring);
        }
      }
    }
    return rings;
  }

  List<OfflineBatchRecord> _visiblePendingOfflineBatches() {
    return widget.pendingOfflineBatches.where((batch) {
      if (batch.status == OfflineBatchStatus.synced) return false;
      final lat = batch.lat;
      final lon = batch.lon;
      if (lat == null || lon == null || !lat.isFinite || !lon.isFinite) {
        return false;
      }
      if (_selectedZoneId != null && batch.zoneId != _selectedZoneId) {
        return false;
      }
      return true;
    }).toList(growable: false);
  }

  List<LatLng> _collectOfflineFocusPoints({bool includeUserLocation = true}) {
    final coords = <LatLng>[];
    for (final ring in _cachedZoneBoundaryRings()) {
      coords.addAll(ring);
    }
    for (final batch in _visiblePendingOfflineBatches()) {
      coords.add(LatLng(batch.lat!, batch.lon!));
    }
    for (final pt in widget.cachedSurveyPoints) {
      coords.add(LatLng(pt.lat, pt.lon));
    }
    if (includeUserLocation && _userLocation != null) {
      coords.add(_userLocation!);
    }
    return coords;
  }

  LatLng? _computeInitialOfflineCenter() {
    final coords = _collectOfflineFocusPoints(includeUserLocation: false);
    if (coords.isEmpty) return null;
    double sumLat = 0;
    double sumLon = 0;
    for (final c in coords) {
      sumLat += c.latitude;
      sumLon += c.longitude;
    }
    return LatLng(sumLat / coords.length, sumLon / coords.length);
  }

  void _recenterOnOfflineData() {
    final coords = _collectOfflineFocusPoints(includeUserLocation: true);
    if (coords.isEmpty) return;
    final first = coords.first;
    final hasSpread = coords.any(
      (c) =>
          (c.latitude - first.latitude).abs() > 1e-6 ||
          (c.longitude - first.longitude).abs() > 1e-6,
    );
    if (!hasSpread) {
      _mapCenter = first;
      try {
        _mapController.move(first, 18.5);
      } catch (_) {}
      return;
    }
    final bounds = LatLngBounds.fromPoints(coords);
    _mapCenter = bounds.center;
    try {
      _mapController.fitCamera(
        CameraFit.bounds(
          bounds: bounds,
          padding: const EdgeInsets.fromLTRB(40, 88, 72, 92),
          maxZoom: 19.0,
        ),
      );
    } catch (_) {}
  }

  LatLng _mapCenter = const LatLng(10.8231, 106.6297);
  LatLng? _userLocation;
  double? _userLocationAccuracyM;
  bool _isTrackingUserLocation = false;
  bool _followUserLocation = false;
  StreamSubscription<Position>? _userLocationSub;

  FilteredGpsEstimate? _lastSavedDraft;
  double? _gpsAccuracyM;
  bool _gpsReducedAccuracy = false;
  bool _gpsAvailable = true;
  bool _continuousMovedHandled = false;

  OfflineAwareTileProvider? _onlineSatProvider;
  OfflineAwareTileProvider? _onlineStreetProvider;
  OfflineAwareTileProvider? _offlineSatProvider;
  bool _isPrecachingTiles = false;
  bool _precacheCancelled = false;
  int _precacheDone = 0;
  int _precacheTotal = 0;
  OfflineTileCacheStats? _tileCacheStats;

  @override
  void initState() {
    super.initState();
    _selectedZoneId = widget.selectedZoneId;
    if (widget.cachedZones.isNotEmpty) {
      _zones = List<FarmZoneItem>.from(widget.cachedZones);
    }
    if (widget.initialUserLocation != null) {
      _userLocation = widget.initialUserLocation;
      _userLocationAccuracyM = widget.initialUserAccuracyM;
      _mapCenter = widget.initialUserLocation!;
    } else {
      final offlineCenter = _computeInitialOfflineCenter();
      if (offlineCenter != null) {
        _mapCenter = offlineCenter;
      }
    }
    unawaited(_initOfflineTileCache());
    if (widget.autoLoadOnInit) {
      _loadZonesAndMap();
    }
  }

  Future<void> _initOfflineTileCache() async {
    final dir = await OfflineTileCache.instance.ensureInitialized();
    if (dir == null || !mounted) return;
    final stats = await OfflineTileCache.instance.getStats();
    if (!mounted) return;
    setState(() {
      _onlineSatProvider ??= OfflineAwareTileProvider(
        cache: OfflineTileCache.instance,
        layerId: OfflineTileCache.esriSatelliteLayerId,
        offlineOnly: false,
      );
      _onlineStreetProvider ??= OfflineAwareTileProvider(
        cache: OfflineTileCache.instance,
        layerId: OfflineTileCache.osmStreetLayerId,
        offlineOnly: false,
      );
      _offlineSatProvider ??= OfflineAwareTileProvider(
        cache: OfflineTileCache.instance,
        layerId: OfflineTileCache.esriSatelliteLayerId,
        offlineOnly: true,
      );
      _tileCacheStats = stats;
    });
  }

  Future<void> _precacheOfflineSatelliteTiles({
    void Function(VoidCallback)? updateSheetState,
  }) async {
    if (_effectiveOfflineMode) {
      _showSnack(
        'Cần có kết nối Wi-Fi/4G để tải trước ảnh vệ tinh ngoại tuyến.',
        backgroundColor: AppColors.warningDot,
      );
      return;
    }
    if (_isPrecachingTiles) return;
    final center = _userLocation ?? _mapCenter;
    setState(() {
      _isPrecachingTiles = true;
      _precacheCancelled = false;
      _precacheDone = 0;
      _precacheTotal = 0;
    });
    updateSheetState?.call(() {});

    try {
      final result = await OfflineTileCache.instance.precacheRegion(
        center: center,
        radiusMeters: 350.0,
        minZoom: 15,
        maxZoom: 17,
        layerId: OfflineTileCache.esriSatelliteLayerId,
        urlTemplate: _esriSatelliteUrl,
        maxTiles: 240,
        onProgress: (done, total) {
          if (!mounted) return;
          setState(() {
            _precacheDone = done;
            _precacheTotal = total;
          });
          updateSheetState?.call(() {});
        },
        isCancelled: () => _precacheCancelled || !mounted,
      );
      final stats = await OfflineTileCache.instance.getStats();
      if (!mounted) return;
      setState(() {
        _isPrecachingTiles = false;
        _tileCacheStats = stats;
        _offlineSatProvider ??= OfflineAwareTileProvider(
          cache: OfflineTileCache.instance,
          layerId: OfflineTileCache.esriSatelliteLayerId,
          offlineOnly: true,
        );
      });
      updateSheetState?.call(() {});

      if (result.cancelled) {
        _showSnack('Đã hủy tải ảnh vệ tinh ngoại tuyến.');
      } else if (result.availableTiles > 0) {
        _showSnack(
          'Đã tải sẵn ${result.availableTiles}/${result.totalTiles} ô ảnh vệ tinh (${stats.formattedSize}) để xem ngoại tuyến.',
          backgroundColor: AppColors.botanical,
        );
      } else {
        _showSnack(
          'Không tải được ảnh vệ tinh. Hãy kiểm tra kết nối mạng và thử lại.',
          isError: true,
        );
      }
    } catch (e) {
      if (!mounted) return;
      setState(() => _isPrecachingTiles = false);
      updateSheetState?.call(() {});
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    }
  }

  Future<void> _clearOfflineSatelliteCache({
    void Function(VoidCallback)? updateSheetState,
  }) async {
    await OfflineTileCache.instance.clearCache();
    final stats = await OfflineTileCache.instance.getStats();
    if (!mounted) return;
    setState(() => _tileCacheStats = stats);
    updateSheetState?.call(() {});
    _showSnack('Đã xóa bộ nhớ đệm ảnh vệ tinh ngoại tuyến.');
  }

  @override
  void didUpdateWidget(covariant SoilMapScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.isTabVisible != oldWidget.isTabVisible) {
      if (widget.isTabVisible) {
        _userLocationSub?.resume();
      } else {
        _userLocationSub?.pause();
      }
    }
    if (widget.isOfflineMode != oldWidget.isOfflineMode &&
        !widget.isOfflineMode) {
      _detectedNetworkOffline = false;
    }
    if (widget.cachedZones.isNotEmpty &&
        (_zones.isEmpty || _effectiveOfflineMode)) {
      _zones = List<FarmZoneItem>.from(widget.cachedZones);
    }
    final zoneChangedFromParent =
        widget.selectedZoneId != oldWidget.selectedZoneId &&
            widget.selectedZoneId != _selectedZoneId;
    if (zoneChangedFromParent) {
      _selectedZoneId = widget.selectedZoneId;
    }
    if (widget.refreshToken != oldWidget.refreshToken) {
      _loadZonesAndMap();
    } else if (zoneChangedFromParent && _activeZones.isNotEmpty) {
      _refreshSurveyAndBatches(recenterIfAvailable: _effectiveOfflineMode);
    }
  }

  @override
  void dispose() {
    _userLocationSub?.cancel();
    _userLocationSub = null;
    _batchPollTimer?.cancel();
    _batchPollTimer = null;
    _gpsDraftTimer?.cancel();
    _gpsDraftTimer = null;
    _gpsCollector.dispose();
    super.dispose();
  }

  Future<void> _stopGpsCollector({bool resetSignal = false}) async {
    _gpsDraftTimer?.cancel();
    _gpsDraftTimer = null;
    _continuousMovedHandled = false;
    await _gpsCollector.stop();
    if (resetSignal && mounted) {
      setState(() {
        _gpsAccuracyM = null;
        _gpsReducedAccuracy = false;
        _gpsAvailable = true;
      });
    }
  }

  Future<void> _loadZonesAndMap() async {
    if (!mounted) return;
    if (widget.isOfflineMode) {
      setState(() {
        if (_zones.isEmpty && widget.cachedZones.isNotEmpty) {
          _zones = List<FarmZoneItem>.from(widget.cachedZones);
        }
        _isLoadingMap = false;
      });
      _recenterOnOfflineData();
      return;
    }
    setState(() => _isLoadingMap = true);
    try {
      final zones = await ApiService.fetchAllZones();
      int? zoneId = _selectedZoneId;
      if (zoneId != null && !zones.any((z) => z.id == zoneId)) {
        zoneId = zones.isNotEmpty ? zones.first.id : null;
      }

      if (mounted) {
        setState(() {
          _detectedNetworkOffline = false;
          _zones = zones;
          _selectedZoneId = zoneId;
        });
      }
      await _refreshSurveyAndBatches(recenterIfAvailable: true);
    } catch (e) {
      if (!mounted) return;
      if (ApiService.isNetworkOfflineError(e)) {
        setState(() {
          _detectedNetworkOffline = true;
          if (_zones.isEmpty && widget.cachedZones.isNotEmpty) {
            _zones = List<FarmZoneItem>.from(widget.cachedZones);
          }
          _isLoadingMap = false;
        });
        _recenterOnOfflineData();
        return;
      }
      setState(() => _isLoadingMap = false);
      _showSnack(
        ApiService.friendlyErrorMessage(e, fallback: 'Không tải được bản đồ.'),
        isError: true,
      );
    }
  }

  Future<void> _refreshSurveyAndBatches({bool recenterIfAvailable = false}) async {
    if (!mounted) return;
    if (widget.isOfflineMode) {
      setState(() => _isLoadingMap = false);
      if (recenterIfAvailable) {
        _recenterOnOfflineData();
      }
      return;
    }
    setState(() => _isLoadingMap = true);
    try {
      final activeDeviceId = widget.deviceId;
      final results = await Future.wait<dynamic>([
        ApiService.fetchSurveyArea(
          zoneId: _selectedZoneId,
          deviceId: activeDeviceId,
          bufferM: _bufferM,
          useConcave: _useConcave,
          excludeOutliers: _excludeOutliers,
          metric: _selectedMetric,
        ),
        ApiService.fetchUnlocatedBatches(
          deviceId: activeDeviceId,
          zoneId: _selectedZoneId,
          limit: 50,
        ).catchError((_) => <SoilBatchItem>[]),
        if (activeDeviceId != null && activeDeviceId.isNotEmpty)
          ApiService.fetchDeviceControl(deviceId: activeDeviceId)
              .then<DeviceControlState?>((v) => v)
              .catchError((_) => _esp32Control)
        else
          Future<DeviceControlState?>.value(null),
        if (_selectedZoneId != null)
          ApiService.fetchZoneMapSummary(_selectedZoneId!)
              .then<ZoneMapSummary?>((v) => v)
              .catchError((_) => _zoneSummary),
      ]);

      final survey = results[0] as SurveyAreaData;
      final unlocated = results[1] as List<SoilBatchItem>;
      final ctrl = results[2] as DeviceControlState?;
      final summary = results.length > 3 ? results[3] as ZoneMapSummary? : null;

      if (!mounted) return;
      LatLng? moveTarget;
      setState(() {
        _detectedNetworkOffline = false;
        _surveyArea = survey;
        _unlocatedBatches = unlocated;
        if (ctrl != null) {
          _esp32Control = ctrl;
        }
        _zoneSummary = _selectedZoneId == null ? null : summary;
        if (survey.sampleCount < 8 && _useConcave) {
          _useConcave = false;
        }
        if (recenterIfAvailable && survey.points.isNotEmpty) {
          final first = survey.points.first;
          _mapCenter = LatLng(first.lat, first.lon);
          moveTarget = _mapCenter;
        }
        _isLoadingMap = false;
      });
      widget.onSurveyPointsLoaded?.call(survey.points);

      if (moveTarget != null) {
        try {
          _mapController.move(moveTarget!, 18.5);
        } catch (_) {}
      }
    } catch (e) {
      if (!mounted) return;
      if (ApiService.isNetworkOfflineError(e)) {
        setState(() {
          _detectedNetworkOffline = true;
          _isLoadingMap = false;
        });
        if (recenterIfAvailable) {
          _recenterOnOfflineData();
        }
        return;
      }
      setState(() => _isLoadingMap = false);
      _showSnack(
        ApiService.friendlyErrorMessage(e, fallback: 'Không tải được bản đồ đất.'),
        isError: true,
      );
    }
  }

  void _startUserLocationStream() {
    if (_userLocationSub != null) {
      _userLocationSub?.resume();
      return;
    }
    _isTrackingUserLocation = true;
    _userLocationSub = Geolocator.getPositionStream(
      locationSettings: const LocationSettings(
        accuracy: LocationAccuracy.best,
        distanceFilter: 1,
      ),
    ).listen(
      (Position pos) {
        if (!mounted) return;
        final nextPoint = LatLng(pos.latitude, pos.longitude);
        final double? acc =
            (pos.accuracy.isFinite && pos.accuracy > 0) ? pos.accuracy : null;
        setState(() {
          _userLocation = nextPoint;
          _userLocationAccuracyM = acc;
          _isTrackingUserLocation = true;
          if (_followUserLocation) {
            _mapCenter = nextPoint;
          }
        });
        if (_followUserLocation) {
          try {
            final currentZoom = _mapController.camera.zoom;
            _mapController.move(nextPoint, currentZoom < 17.5 ? 18.5 : currentZoom);
          } catch (_) {}
        }
      },
      onError: (_) {
        if (!mounted) return;
        setState(() {
          _isTrackingUserLocation = false;
          _followUserLocation = false;
        });
      },
    );
  }

  /// Di chuyển camera bản đồ về chỗ người dùng đứng, hiển thị chấm xanh + vòng sai số
  /// và tự cập nhật liên tục khi di chuyển (KHÔNG gắn vào mẫu đất).
  Future<void> _centerMapToMyLocation() async {
    if (_isLocatingCamera) return;
    if (!AppToast.allowAction('map_locate', cooldown: const Duration(milliseconds: 500))) {
      return;
    }

    // Nếu đã có luồng GPS đang chạy và đã có tọa độ, đưa camera về ngay tức thì.
    if (_isTrackingUserLocation && _userLocation != null) {
      setState(() {
        _followUserLocation = true;
        _mapCenter = _userLocation!;
      });
      try {
        final currentZoom = _mapController.camera.zoom;
        _mapController.move(_userLocation!, currentZoom < 18.0 ? 18.5 : currentZoom);
      } catch (_) {}
      return;
    }

    setState(() => _isLocatingCamera = true);
    try {
      final bool serviceEnabled = await Geolocator.isLocationServiceEnabled();
      if (!serviceEnabled) {
        _showSnack(
          'Hãy bật Vị trí chính xác trên điện thoại để về chỗ bạn đang đứng.',
          isError: true,
        );
        return;
      }

      LocationPermission permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.denied) {
        permission = await Geolocator.requestPermission();
      }
      if (permission == LocationPermission.denied ||
          permission == LocationPermission.deniedForever) {
        _showSnack(
          'Chưa có quyền Vị trí chính xác. Hãy bật trong cài đặt điện thoại rồi thử lại.',
          isError: true,
        );
        return;
      }

      // Hiện nhanh vị trí gần nhất (nếu có) trong lúc chờ vệ tinh khóa tọa độ mới.
      try {
        final lastKnown = await Geolocator.getLastKnownPosition();
        if (lastKnown != null && mounted) {
          final quickTarget = LatLng(lastKnown.latitude, lastKnown.longitude);
          setState(() {
            _userLocation = quickTarget;
            _userLocationAccuracyM =
                (lastKnown.accuracy.isFinite && lastKnown.accuracy > 0)
                    ? lastKnown.accuracy
                    : null;
            _mapCenter = quickTarget;
            _followUserLocation = true;
          });
          try {
            _mapController.move(quickTarget, 18.5);
          } catch (_) {}
        }
      } catch (_) {}

      final pos = await Geolocator.getCurrentPosition(
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.best,
          timeLimit: Duration(seconds: 10),
        ),
      );
      if (!mounted) return;
      final target = LatLng(pos.latitude, pos.longitude);
      final double? acc =
          (pos.accuracy.isFinite && pos.accuracy > 0) ? pos.accuracy : null;
      setState(() {
        _userLocation = target;
        _userLocationAccuracyM = acc;
        _mapCenter = target;
        _followUserLocation = true;
        _isTrackingUserLocation = true;
      });
      try {
        _mapController.move(target, 18.5);
      } catch (_) {}
      _startUserLocationStream();
    } catch (_) {
      _showSnack(
        'Chưa dò được vị trí hiện tại. Hãy bật Vị trí chính xác và đứng chỗ thoáng rồi thử lại.',
        isError: true,
      );
    } finally {
      if (mounted) setState(() => _isLocatingCamera = false);
    }
  }

  /// Phóng bản đồ bao trọn toàn bộ các điểm đã đo hiện có.
  void _fitMapToAllPoints() {
    if (!AppToast.allowAction('map_fit_points', cooldown: const Duration(milliseconds: 600))) {
      return;
    }
    final area = _surveyArea;
    final points = area != null
        ? area.points
        : (_effectiveOfflineMode
            ? widget.cachedSurveyPoints
            : const <SurveyPointData>[]);
    final pendingBatches = _visiblePendingOfflineBatches();
    final cachedRings =
        _effectiveOfflineMode ? _cachedZoneBoundaryRings() : const <List<LatLng>>[];

    final coords = <LatLng>[
      for (final pt in points) LatLng(pt.lat, pt.lon),
      for (final batch in pendingBatches) LatLng(batch.lat!, batch.lon!),
      if (area != null)
        for (final ring in area.boundaryPolygons) ...ring,
      for (final ring in cachedRings) ...ring,
    ];
    if (coords.isEmpty) {
      _showSnack('Chưa có điểm đo nào trên bản đồ để xem toàn bộ vườn.');
      return;
    }

    if (_followUserLocation) {
      setState(() => _followUserLocation = false);
    }

    final first = coords.first;
    final hasSpread = coords.any(
      (c) =>
          (c.latitude - first.latitude).abs() > 1e-6 ||
          (c.longitude - first.longitude).abs() > 1e-6,
    );
    if (!hasSpread) {
      try {
        _mapController.move(first, 18.5);
      } catch (_) {}
      return;
    }

    final bounds = LatLngBounds.fromPoints(coords);
    try {
      _mapController.fitCamera(
        CameraFit.bounds(
          bounds: bounds,
          padding: const EdgeInsets.fromLTRB(40, 88, 72, 92),
          maxZoom: 19.5,
        ),
      );
    } catch (_) {}
  }

  Future<void> _triggerQuickBatchMeasure() async {
    if (_isSubmitting) return;
    if (_effectiveOfflineMode && widget.onMeasureOfflineBle != null) {
      widget.onMeasureOfflineBle!();
      return;
    }
    final activeDeviceId = widget.deviceId;
    if (activeDeviceId == null || activeDeviceId.isEmpty) {
      _showSnack('Chưa kết nối máy đo. Hãy ghép nối máy bằng mã QR trước khi đo.', isError: true);
      return;
    }
    setState(() => _isSubmitting = true);
    try {
      final cap = await _gpsCollector.checkGpsCapability(requestPermission: true);
      final next = await ApiService.sendDeviceControl(
        deviceId: activeDeviceId,
        action: 'start_batch',
        targetSampleCount: 10,
        zoneId: _selectedZoneId,
        clientHasGps: cap.hasPreciseGps,
      );
      if (!mounted) return;
      _batchPollTimer?.cancel();
      _batchPollTimer = null;
      await _stopGpsCollector();
      if (!mounted) return;
      setState(() {
        _esp32Control = next;
        _gpsAccuracyM = null;
        _gpsReducedAccuracy = cap.isReducedAccuracy;
        _gpsAvailable = cap.hasPreciseGps;
      });

      final int activeEpoch = next.controlEpoch;
      int? activeBatchId = next.activeBatchId;
      bool draftSent = false;
      bool updatedDraftAtNine = false;
      bool isSendingDraft = false;
      _lastSavedDraft = null;

      Future<SoilBatchItem?> sendDraft(FilteredGpsEstimate est) async {
        if (isSendingDraft || est.accuracyM > 25.0) return null;
        isSendingDraft = true;
        try {
          final b = await ApiService.putBatchLocationDraft(
            deviceId: activeDeviceId,
            controlEpoch: activeEpoch,
            lat: est.lat,
            lon: est.lon,
            accuracyM: est.accuracyM,
            zoneId: _selectedZoneId,
          );
          activeBatchId ??= b.id;
          draftSent = true;
          if (_lastSavedDraft == null ||
              est.accuracyM < _lastSavedDraft!.accuracyM) {
            _lastSavedDraft = est;
          }
          return b;
        } catch (_) {
          return null;
        } finally {
          isSendingDraft = false;
        }
      }

      if (cap.hasPreciseGps) {
        final started = await _gpsCollector.start(
          requestPermission: false,
          onUpdate: (snap) {
            if (!mounted) return;
            final est = snap.estimate;
            setState(() {
              _gpsAccuracyM = est?.accuracyM ?? snap.latestAccuracyM;
              _gpsReducedAccuracy = snap.isReducedAccuracy;
              _gpsAvailable = !snap.isReducedAccuracy;
              if (est != null) {
                final livePt = LatLng(est.lat, est.lon);
                _mapCenter = livePt;
                _userLocation = livePt;
                _userLocationAccuracyM = est.accuracyM;
              }
            });
            if (!draftSent &&
                est != null &&
                est.accuracyM <= 25.0 &&
                snap.highPrecisionCount >= 25) {
              unawaited(sendDraft(est));
            }
          },
        );
        if (!mounted) return;
        if (started) {
          _gpsDraftTimer?.cancel();
          _gpsDraftTimer = Timer(const Duration(seconds: 38), () {
            if (!mounted || draftSent) return;
            final est = _gpsCollector.latestEstimate;
            if (est != null && est.accuracyM <= 25.0) {
              unawaited(sendDraft(est));
            }
          });
          _showSnack('Đang đo đất… Giữ yên máy cạnh que đo khoảng 45 giây.');
        } else {
          final reduced = _gpsCollector.isReducedAccuracy;
          final signal = FarmerLabels.gpsSignal(
            null,
            isReducedAccuracy: reduced,
            hasGpsCapability: false,
          );
          setState(() {
            _gpsAccuracyM = null;
            _gpsReducedAccuracy = reduced;
            _gpsAvailable = false;
          });
          _showSnack(signal.hint, isError: true);
        }
      } else {
        final signal = FarmerLabels.gpsSignal(
          null,
          isReducedAccuracy: cap.isReducedAccuracy,
          hasGpsCapability: false,
        );
        _showSnack(signal.hint);
      }

      _batchPollTimer?.cancel();
      _isBatchPolling = false;
      int ticks = 0;
      const int maxTicks = 45;
      _batchPollTimer = Timer.periodic(const Duration(seconds: 2), (timer) async {
        if (!mounted) {
          timer.cancel();
          return;
        }
        if (_isBatchPolling) return;
        ticks++;
        if (ticks >= maxTicks) {
          timer.cancel();
          await _stopGpsCollector(resetSignal: true);
          _showSnack(
            'Chờ máy đo quá lâu. Hãy kiểm tra nguồn điện hoặc Wi-Fi của máy đo.',
            isError: true,
          );
          return;
        }
        _isBatchPolling = true;
        try {
          final ctrl =
              await ApiService.fetchDeviceControl(deviceId: activeDeviceId);
          if (!mounted) return;
          setState(() => _esp32Control = ctrl);
          activeBatchId ??= ctrl.activeBatchId;

          // Cập nhật nháp 1 lần khi tiến độ chạm 9/10 nếu sóng định vị tốt hơn
          if (ctrl.isMeasuring &&
              ctrl.controlEpoch == activeEpoch &&
              ctrl.collectedInBatch >= 9 &&
              !updatedDraftAtNine) {
            final est = _gpsCollector.latestEstimate;
            final prevAcc = _lastSavedDraft?.accuracyM;
            if (est != null &&
                est.accuracyM <= 25.0 &&
                (prevAcc == null || est.accuracyM < prevAcc)) {
              updatedDraftAtNine = true;
              unawaited(sendDraft(est));
            }
          }

          if (!ctrl.isMeasuring) {
            timer.cancel();
            unawaited(HapticFeedback.heavyImpact());
            final est = _gpsCollector.latestEstimate;
            await _stopGpsCollector(resetSignal: true);
            final double? prevAcc = _lastSavedDraft?.accuracyM;
            if (est != null &&
                est.accuracyM <= 25.0 &&
                (!draftSent || (prevAcc != null && est.accuracyM < prevAcc))) {
              await sendDraft(est);
            }
            final FilteredGpsEstimate? validDraft =
                (_lastSavedDraft != null && _lastSavedDraft!.accuracyM <= 25.0)
                    ? _lastSavedDraft
                    : null;
            await _refreshSurveyAndBatches();
            if (mounted && activeBatchId != null && validDraft != null) {
              final confirmed = await showPinConfirmationSheet(
                context,
                batchId: activeBatchId!,
                title: FarmerLabels.pinSheetTitle,
                initialLat: validDraft.lat,
                initialLon: validDraft.lon,
                initialAccuracyM: validDraft.accuracyM,
                initialCoordSource: 'gps_filtered',
                zoneId: _selectedZoneId,
                enableTileLayer: widget.enableTileLayer,
              );
              if (confirmed != null) {
                await _refreshSurveyAndBatches();
                _showSnack(
                  confirmed.coordSource == 'manual_pin'
                      ? 'Đã lưu vị trí chấm tay trên bản đồ.'
                      : 'Đã lưu vị trí đo trên bản đồ.',
                );
              }
            } else if (mounted && activeBatchId != null) {
              _showSnack(
                'Đã đo xong. Vào mục «${FarmerLabels.unlocatedTabTitle}» để chọn vị trí trên ảnh vườn.',
              );
            }
          }
        } catch (_) {
          // Tiếp tục kiểm tra tiến độ tới hết maxTicks
        } finally {
          _isBatchPolling = false;
        }
      });
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _triggerContinuousMeasure() async {
    if (_effectiveOfflineMode) {
      _showSnack(
        'Chức năng đo tự động qua mạng cần kết nối Wi-Fi/4G. Hãy dùng «Đo Offline (BLE)».',
        backgroundColor: AppColors.warningDot,
      );
      return;
    }
    if (_isSubmitting) return;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Đo tự động tại chỗ'),
        content: const Text(
          '${FarmerLabels.continuousDescription}.\n\n'
          'Nếu bạn di chuyển khỏi vị trí đo, mẫu sẽ chưa tự gắn vị trí và cần chấm tay trong mục «${FarmerLabels.unlocatedTabTitle}».',
          style: TextStyle(fontSize: 15, height: 1.4),
        ),
        actions: [
          TextButton(
            style: TextButton.styleFrom(minimumSize: const Size(48, 48)),
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Hủy', style: TextStyle(fontSize: 15)),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(minimumSize: const Size(48, 48)),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text(
              'Bắt đầu đo tại chỗ',
              style: TextStyle(fontSize: 15),
            ),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    final activeDeviceId = widget.deviceId;
    if (activeDeviceId == null || activeDeviceId.isEmpty) {
      _showSnack('Chưa kết nối máy đo. Hãy ghép nối máy bằng mã QR trước khi đo.', isError: true);
      return;
    }

    setState(() => _isSubmitting = true);
    try {
      final cap = await _gpsCollector.checkGpsCapability(requestPermission: true);
      final next = await ApiService.sendDeviceControl(
        deviceId: activeDeviceId,
        action: 'start_continuous',
        zoneId: _selectedZoneId,
        clientHasGps: cap.hasPreciseGps,
      );
      if (!mounted) return;
      _batchPollTimer?.cancel();
      _batchPollTimer = null;
      await _stopGpsCollector();
      if (!mounted) return;
      setState(() {
        _esp32Control = next;
        _gpsAccuracyM = null;
        _gpsReducedAccuracy = cap.isReducedAccuracy;
        _gpsAvailable = cap.hasPreciseGps;
      });

      final int activeEpoch = next.controlEpoch;
      int? activeBatchId = next.activeBatchId;
      bool draftSent = false;
      bool isSendingDraft = false;
      _lastSavedDraft = null;
      _continuousMovedHandled = false;

      Future<SoilBatchItem?> sendDraft(FilteredGpsEstimate est) async {
        if (isSendingDraft || _continuousMovedHandled || est.accuracyM > 25.0) {
          return null;
        }
        isSendingDraft = true;
        try {
          final b = await ApiService.putBatchLocationDraft(
            deviceId: activeDeviceId,
            controlEpoch: activeEpoch,
            lat: est.lat,
            lon: est.lon,
            accuracyM: est.accuracyM,
            zoneId: _selectedZoneId,
          );
          activeBatchId ??= b.id;
          draftSent = true;
          if (_lastSavedDraft == null ||
              est.accuracyM < _lastSavedDraft!.accuracyM) {
            _lastSavedDraft = est;
          }
          return b;
        } catch (_) {
          return null;
        } finally {
          isSendingDraft = false;
        }
      }

      if (cap.hasPreciseGps) {
        final started = await _gpsCollector.start(
          requestPermission: false,
          onUpdate: (snap) {
            if (!mounted) return;
            final est = snap.estimate;
            setState(() {
              _gpsAccuracyM = est?.accuracyM ?? snap.latestAccuracyM;
              _gpsReducedAccuracy = snap.isReducedAccuracy;
              _gpsAvailable = !snap.isReducedAccuracy;
              if (est != null) {
                final livePt = LatLng(est.lat, est.lon);
                _mapCenter = livePt;
                _userLocation = livePt;
                _userLocationAccuracyM = est.accuracyM;
              }
            });

            if (snap.movedTooFar && !_continuousMovedHandled) {
              _continuousMovedHandled = true;
              _gpsDraftTimer?.cancel();
              _gpsDraftTimer = null;
              unawaited(_gpsCollector.stop());
              final int? batchIdToClear =
                  activeBatchId ?? _esp32Control?.activeBatchId;
              if (batchIdToClear != null) {
                unawaited(
                  ApiService.patchBatchLocation(
                    batchId: batchIdToClear,
                    locationStatus: 'UNLOCATED',
                  ).then<void>((_) {}, onError: (_) {}),
                );
              }
              _showSnack(
                'Bạn vừa di chuyển khỏi vị trí đo nên mẫu này chưa tự gắn vị trí. Hãy chấm tay trong mục «Chưa có vị trí».',
                backgroundColor: AppColors.warningDot,
              );
              return;
            }

            if (!_continuousMovedHandled &&
                !draftSent &&
                est != null &&
                est.accuracyM <= 25.0 &&
                snap.highPrecisionCount >= 25) {
              unawaited(sendDraft(est));
            }
          },
        );
        if (!mounted) return;
        if (started) {
          _gpsDraftTimer?.cancel();
          _gpsDraftTimer = Timer(const Duration(seconds: 38), () {
            if (!mounted || draftSent || _continuousMovedHandled) return;
            final est = _gpsCollector.latestEstimate;
            if (est != null && est.accuracyM <= 25.0) {
              unawaited(sendDraft(est));
            }
          });
          _showSnack('Đã bật đo tự động tại chỗ. Giữ yên máy cạnh que đo.');
        } else {
          final reduced = _gpsCollector.isReducedAccuracy;
          final signal = FarmerLabels.gpsSignal(
            null,
            isReducedAccuracy: reduced,
            hasGpsCapability: false,
          );
          setState(() {
            _gpsAccuracyM = null;
            _gpsReducedAccuracy = reduced;
            _gpsAvailable = false;
          });
          _showSnack(signal.hint, isError: true);
        }
      } else {
        final signal = FarmerLabels.gpsSignal(
          null,
          isReducedAccuracy: cap.isReducedAccuracy,
          hasGpsCapability: false,
        );
        _showSnack(signal.hint);
      }

      _batchPollTimer?.cancel();
      _isBatchPolling = false;
      _batchPollTimer = Timer.periodic(const Duration(seconds: 3), (timer) async {
        if (!mounted) {
          timer.cancel();
          return;
        }
        if (_isBatchPolling) return;
        _isBatchPolling = true;
        try {
          final ctrl =
              await ApiService.fetchDeviceControl(deviceId: activeDeviceId);
          if (!mounted) return;
          setState(() => _esp32Control = ctrl);
          activeBatchId ??= ctrl.activeBatchId;
          if (!ctrl.isMeasuring) {
            timer.cancel();
            await _stopGpsCollector(resetSignal: true);
            await _refreshSurveyAndBatches();
          }
        } catch (_) {
        } finally {
          _isBatchPolling = false;
        }
      });
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _stopActiveMeasure() async {
    if (_isSubmitting) return;
    final activeDeviceId = widget.deviceId;
    if (activeDeviceId == null || activeDeviceId.isEmpty) return;
    setState(() => _isSubmitting = true);
    _batchPollTimer?.cancel();
    _batchPollTimer = null;
    await _stopGpsCollector(resetSignal: true);
    try {
      final next = await ApiService.sendDeviceControl(
        deviceId: activeDeviceId,
        action: 'stop',
      );
      if (mounted) {
        setState(() => _esp32Control = next);
        _showSnack('Đã dừng máy đo.');
        await _refreshSurveyAndBatches();
      }
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _saveFixedDeviceLocation() async {
    if (_effectiveOfflineMode) {
      _showSnack(
        'Chức năng lưu vị trí cắm cố định cần kết nối mạng.',
        backgroundColor: AppColors.warningDot,
      );
      return;
    }
    if (_isSubmitting) return;
    final activeDeviceId = widget.deviceId;
    if (activeDeviceId == null || activeDeviceId.isEmpty) {
      _showSnack('Chưa kết nối máy đo để lưu vị trí cắm cố định.', isError: true);
      return;
    }
    setState(() => _isSubmitting = true);
    try {
      await ApiService.updateDeviceLocation(
        deviceId: activeDeviceId,
        deploymentMode: 'FIXED',
        latitude: _mapCenter.latitude,
        longitude: _mapCenter.longitude,
        zoneId: _selectedZoneId,
      );
      _showSnack('Đã lưu vị trí đặt máy cố định tại tâm bản đồ.');
      await _refreshSurveyAndBatches();
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _rebuildBoundary() async {
    if (_effectiveOfflineMode) {
      _showSnack(
        'Cập nhật viền khu đất lên máy chủ cần kết nối mạng.',
        backgroundColor: AppColors.warningDot,
      );
      return;
    }
    if (_isSubmitting) return;
    if (_selectedZoneId == null) {
      _showSnack(
        'Hãy chọn hoặc tạo một lô trồng trước khi cập nhật viền khu đất.',
        isError: true,
      );
      return;
    }
    if (_zoneSummary?.boundaryLocked == true) {
      _showSnack(
        'Viền khu đất đang được khóa. Hãy tắt «Khóa viền khu đất» trước khi cập nhật.',
        isError: true,
      );
      return;
    }
    setState(() => _isSubmitting = true);
    try {
      final res = await ApiService.rebuildZoneBoundary(
        zoneId: _selectedZoneId!,
        mode: _boundaryMode,
      );
      final areaM2 = (res['area_m2'] as num?)?.toDouble() ?? 0.0;
      _showSnack(
        'Đã cập nhật viền khu đất: khoảng ${areaM2.toStringAsFixed(1).replaceAll('.', ',')} m².',
      );
      await _refreshSurveyAndBatches();
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<bool> _setBoundaryLock(bool locked) async {
    if (_effectiveOfflineMode) {
      _showSnack(
        'Khóa/mở khóa viền khu đất cần kết nối mạng.',
        backgroundColor: AppColors.warningDot,
      );
      return false;
    }
    if (_selectedZoneId == null || _isSubmitting) return false;
    setState(() => _isSubmitting = true);
    try {
      await ApiService.setZoneBoundaryLock(
        zoneId: _selectedZoneId!,
        locked: locked,
      );
      await _refreshSurveyAndBatches();
      _showSnack(
        locked ? 'Đã khóa viền khu đất.' : 'Đã mở khóa viền khu đất.',
      );
      return true;
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
      return false;
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _showCreateZoneDialog() async {
    if (_effectiveOfflineMode) {
      _showSnack(
        'Tạo khu vực / lô mới cần kết nối mạng.',
        backgroundColor: AppColors.warningDot,
      );
      return;
    }
    final ctrl = TextEditingController();
    final name = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Tạo lô mới'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          style: const TextStyle(fontSize: 15),
          decoration: const InputDecoration(
            labelText: 'Tên khu vực (ví dụ: Vườn Sầu Riêng Lô A)',
            labelStyle: TextStyle(fontSize: 15),
          ),
        ),
        actions: [
          TextButton(
            style: TextButton.styleFrom(minimumSize: const Size(48, 48)),
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Hủy', style: TextStyle(fontSize: 15)),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(minimumSize: const Size(48, 48)),
            onPressed: () => Navigator.pop(ctx, ctrl.text.trim()),
            child: const Text('Tạo', style: TextStyle(fontSize: 15)),
          ),
        ],
      ),
    );
    ctrl.dispose();
    if (name == null || name.isEmpty || !mounted) return;

    setState(() => _isSubmitting = true);
    try {
      final created = await ApiService.createQuickZone(name);
      if (!mounted) return;
      setState(() => _selectedZoneId = created.id);
      widget.onZoneChanged?.call(created.id);
      await _loadZonesAndMap();
      _showSnack('Đã tạo khu vực «${created.name}».');
    } catch (e) {
      _showSnack(ApiService.friendlyErrorMessage(e), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Color _colorForMetricValue(String metric, double? val) {
    if (val == null || !val.isFinite) return AppColors.inkMuted;
    switch (metric) {
      case 'moisture':
        if (val >= 40 && val <= 75) return AppColors.optimalDot;
        if ((val >= 25 && val < 40) || (val > 75 && val <= 85)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      case 'ph':
        if (val >= 5.5 && val <= 7.2) return AppColors.optimalDot;
        if ((val >= 5.0 && val < 5.5) || (val > 7.2 && val <= 7.8)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      case 'ec':
        if (val >= 400 && val <= 1500) return AppColors.optimalDot;
        if ((val >= 200 && val < 400) || (val > 1500 && val <= 2200)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      case 'nitrogen':
        if (val >= 40 && val <= 120) return AppColors.optimalDot;
        if ((val >= 20 && val < 40) || (val > 120 && val <= 180)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      case 'phosphorus':
        if (val >= 20 && val <= 80) return AppColors.optimalDot;
        if ((val >= 10 && val < 20) || (val > 80 && val <= 120)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      case 'potassium':
        if (val >= 60 && val <= 180) return AppColors.optimalDot;
        if ((val >= 30 && val < 60) || (val > 180 && val <= 260)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      case 'temperature':
        if (val >= 20 && val <= 32) return AppColors.optimalDot;
        if ((val >= 15 && val < 20) || (val > 32 && val <= 36)) {
          return AppColors.warningDot;
        }
        return AppColors.dangerDot;
      default:
        return AppColors.optimalDot;
    }
  }

  String _formatMetricValue(String key, double? val) {
    if (val == null || !val.isFinite) return '—';
    final info = FarmerLabels.metricInfo(key);
    final String numStr;
    switch (key) {
      case 'moisture':
      case 'temperature':
      case 'ph':
        numStr = val.toStringAsFixed(1).replaceAll('.', ',');
        break;
      default:
        numStr = val.round().toString();
        break;
    }
    if (info.unit.isEmpty) return numStr;
    if (info.unit == '%' || info.unit == '°C') return '$numStr${info.unit}';
    return '$numStr ${info.unit}';
  }

  IconData _gpsSignalIcon(StatusTone tone) {
    switch (tone) {
      case StatusTone.optimal:
        return Icons.gps_fixed_rounded;
      case StatusTone.warning:
        return Icons.gps_not_fixed_rounded;
      case StatusTone.danger:
        return Icons.location_off_rounded;
      case StatusTone.info:
        return Icons.my_location_rounded;
      case StatusTone.neutral:
        return Icons.location_disabled_rounded;
    }
  }

  String? _friendlyRiskLabel(String? riskLevel) {
    switch (riskLevel?.trim().toUpperCase()) {
      case 'LOW':
        return 'Mức tốt';
      case 'MEDIUM':
      case 'MODERATE':
        return 'Cần theo dõi';
      case 'HIGH':
      case 'CRITICAL':
        return 'Cần xử lý sớm';
      default:
        return null;
    }
  }

  /// Vẽ đường nét đứt màu trắng cho khung nối các điểm đo.
  List<Polyline> _buildDashedRawHullLines(List<List<LatLng>> rings) {
    final lines = <Polyline>[];
    for (final ring in rings) {
      if (ring.length < 2) continue;
      final closedPoints = List<LatLng>.from(ring);
      if (closedPoints.first != closedPoints.last) {
        closedPoints.add(closedPoints.first);
      }
      lines.add(
        Polyline(
          points: closedPoints,
          color: Colors.white.withValues(alpha: 0.92),
          strokeWidth: 1.8,
          pattern: StrokePattern.dashed(segments: const [8, 6]),
        ),
      );
    }
    return lines;
  }

  void _handleMapTap(LatLng tapPoint) {
    final area = _surveyArea;
    if (area == null) return;
    for (final cell in area.voronoiCells) {
      if (cell.containsPoint(tapPoint)) {
        final pt = area.findPointByBatchId(cell.batchId);
        if (pt != null) {
          _showSurveyPointDetailSheet(pt);
          return;
        }
      }
    }
  }

  void _showSurveyPointDetailSheet(SurveyPointData pt) {
    final ai = pt.aiSummary;
    final double? healthScore = (ai?['health_score'] as num?)?.toDouble();
    final String? riskText = _friendlyRiskLabel(ai?['risk_level']?.toString());
    final String? aiTitle =
        ai?['overall_title']?.toString() ?? ai?['profile_name']?.toString();
    final Color metricColor = pt.excludedLowAccuracy
        ? AppColors.warningDot
        : _colorForMetricValue(_selectedMetric, pt.metricValue(_selectedMetric));
    final bool isManual = pt.coordSource == 'manual_pin';
    final GpsSignalInfo signalInfo = FarmerLabels.gpsSignal(pt.accuracyM);
    final StatusPalette signalPalette = StatusPalette.of(signalInfo.tone);

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => SafeArea(
        top: false,
        child: Padding(
          padding: EdgeInsets.fromLTRB(
            18,
            12,
            18,
            MediaQuery.of(ctx).viewInsets.bottom + 20,
          ),
          child: SingleChildScrollView(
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
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Padding(
                    padding: const EdgeInsets.only(top: 2),
                    child: Icon(
                      Icons.location_on_rounded,
                      color: metricColor,
                      size: 24,
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      (pt.pointLabel != null && pt.pointLabel!.trim().isNotEmpty)
                          ? pt.pointLabel!.trim()
                          : 'Điểm đo #${pt.batchId}',
                      style: const TextStyle(
                        fontSize: 17,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: 'Đóng',
                    onPressed: () => Navigator.of(ctx).pop(),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  StatusPill(
                    label: FarmerLabels.coordSourceLabel(pt.coordSource),
                    tone: pt.excludedLowAccuracy
                        ? StatusTone.warning
                        : (isManual ? StatusTone.info : StatusTone.optimal),
                    showDot: true,
                  ),
                  Text(
                    FarmerLabels.formatFriendlyTime(pt.measuredAt),
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w500,
                      color: AppColors.inkSecondary,
                    ),
                  ),
                ],
              ),
              if (!isManual && pt.accuracyM != null) ...[
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 8,
                  ),
                  decoration: BoxDecoration(
                    color: signalPalette.bg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: signalPalette.border),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        _gpsSignalIcon(signalInfo.tone),
                        size: 18,
                        color: signalPalette.dot,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          signalInfo.label,
                          style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                            color: signalPalette.ink,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
              if (pt.environmentLabel != null &&
                  pt.environmentLabel!.trim().isNotEmpty) ...[
                const SizedBox(height: 8),
                Text(
                  'Ghi chú: ${pt.environmentLabel!.trim()}',
                  style: const TextStyle(
                    fontSize: 15,
                    color: AppColors.inkSecondary,
                  ),
                ),
              ],
              if (pt.excludedLowAccuracy) ...[
                const SizedBox(height: 12),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: AppColors.warningBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.warningDot, width: 1.5),
                  ),
                  child: const Row(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Icon(
                        Icons.warning_amber_rounded,
                        color: AppColors.warningDot,
                        size: 22,
                      ),
                      SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          FarmerLabels.lowAccuracyTapHint,
                          style: TextStyle(
                            fontSize: 15,
                            height: 1.35,
                            fontWeight: FontWeight.w600,
                            color: AppColors.warningInk,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: Divider(),
              ),
              ...FarmerLabels.metricKeys.map((key) {
                final info = FarmerLabels.metricInfo(key);
                final val = pt.metricValue(key);
                final dotColor = _colorForMetricValue(key, val);
                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Row(
                        children: [
                          Container(
                            width: 10,
                            height: 10,
                            decoration: BoxDecoration(
                              color: dotColor,
                              shape: BoxShape.circle,
                            ),
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              info.label,
                              style: const TextStyle(
                                fontSize: 15,
                                fontWeight: FontWeight.w600,
                                color: AppColors.inkPrimary,
                              ),
                            ),
                          ),
                          const SizedBox(width: 8),
                          Text(
                            _formatMetricValue(key, val),
                            style: const TextStyle(
                              fontSize: 15.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                              fontFeatures: AppTheme.tabularFigures,
                            ),
                          ),
                        ],
                      ),
                      if (info.extraNote != null) ...[
                        const SizedBox(height: 2),
                        Padding(
                          padding: const EdgeInsets.only(left: 18),
                          child: Text(
                            info.extraNote!,
                            style: const TextStyle(
                              fontSize: 15,
                              color: AppColors.inkSecondary,
                            ),
                          ),
                        ),
                      ],
                    ],
                  ),
                );
              }),
              if (healthScore != null) ...[
                const SizedBox(height: 6),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: AppColors.optimalBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.optimalBorder),
                  ),
                  child: Text(
                    'Đánh giá AI: ${healthScore.round()}/100'
                    '${aiTitle != null && aiTitle.isNotEmpty ? " — $aiTitle" : ""}'
                    '${riskText != null ? " ($riskText)" : ""}',
                    style: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                      color: AppColors.optimalInk,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 14),
              ElevatedButton.icon(
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppColors.botanical,
                  foregroundColor: Colors.white,
                  minimumSize: const Size(double.infinity, 48),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                  textStyle: const TextStyle(
                    fontSize: 15.5,
                    fontWeight: FontWeight.w700,
                  ),
                ),
                icon: const Icon(Icons.edit_location_alt_rounded, size: 20),
                label: const Text('Sửa vị trí'),
                onPressed: () async {
                  Navigator.of(ctx).pop();
                  final updated = await showPinConfirmationSheet(
                    context,
                    batchId: pt.batchId,
                    title: FarmerLabels.pinSheetTitle,
                    initialLat: pt.lat,
                    initialLon: pt.lon,
                    initialAccuracyM: pt.accuracyM,
                    initialCoordSource: 'manual_pin',
                    initialPointLabel: pt.pointLabel,
                    zoneId: _selectedZoneId,
                    enableTileLayer: widget.enableTileLayer,
                  );
                  if (updated != null) {
                    _showSnack('Đã cập nhật vị trí điểm đo trên bản đồ.');
                    await _refreshSurveyAndBatches();
                  }
                },
              ),
              const SizedBox(height: 8),
              OutlinedButton.icon(
                style: OutlinedButton.styleFrom(
                  minimumSize: const Size(double.infinity, 48),
                  foregroundColor: AppColors.dangerInk,
                  side: const BorderSide(color: AppColors.dangerBorder),
                  textStyle: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w600,
                  ),
                ),
                icon: const Icon(Icons.location_off_outlined, size: 20),
                label: const Text('Gỡ vị trí'),
                onPressed: _effectiveOfflineMode
                    ? null
                    : () async {
                        Navigator.of(ctx).pop();
                        try {
                          await ApiService.patchBatchLocation(
                            batchId: pt.batchId,
                            locationStatus: 'UNLOCATED',
                          );
                          _showSnack(
                            'Đã chuyển điểm đo sang mục «${FarmerLabels.unlocatedTabTitle}».',
                          );
                          await _refreshSurveyAndBatches();
                        } catch (e) {
                          _showSnack(
                            ApiService.friendlyErrorMessage(e),
                            isError: true,
                          );
                        }
                      },
              ),
            ],
          ),
        ),
      ),
      ),
    );
  }

  void _showOfflinePendingBatchSheet(OfflineBatchRecord batch) {
    final preview = evaluateBasicAgronomicPreview(batch.calibratedPreview);
    final ({String label, StatusTone tone}) statusInfo = switch (batch.status) {
      OfflineBatchStatus.pending => (
        label: 'Chờ đồng bộ',
        tone: StatusTone.warning,
      ),
      OfflineBatchStatus.syncing => (
        label: 'Đang đồng bộ',
        tone: StatusTone.info,
      ),
      OfflineBatchStatus.synced => (
        label: 'Đã đồng bộ',
        tone: StatusTone.optimal,
      ),
      OfflineBatchStatus.rejectedOwnership => (
        label: 'Bị từ chối sở hữu',
        tone: StatusTone.danger,
      ),
      OfflineBatchStatus.failed => (
        label: 'Đồng bộ lỗi',
        tone: StatusTone.danger,
      ),
    };
    final bool isManual = batch.coordSource == 'manual_pin';
    final GpsSignalInfo? signalInfo = (!isManual && batch.accuracyM != null)
        ? FarmerLabels.gpsSignal(batch.accuracyM)
        : null;
    final StatusPalette? signalPalette =
        signalInfo != null ? StatusPalette.of(signalInfo.tone) : null;
    final String title =
        (batch.pointLabel != null && batch.pointLabel!.trim().isNotEmpty)
            ? batch.pointLabel!.trim()
            : 'Điểm đo ngoại tuyến';

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => SafeArea(
        top: false,
        child: Padding(
          padding: EdgeInsets.fromLTRB(
            18,
            12,
            18,
            MediaQuery.of(ctx).viewInsets.bottom + 20,
          ),
          child: SingleChildScrollView(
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
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Padding(
                    padding: EdgeInsets.only(top: 2),
                    child: Icon(
                      Icons.cloud_upload_outlined,
                      color: AppColors.warningDot,
                      size: 24,
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      title,
                      style: const TextStyle(
                        fontSize: 17,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  IconButton(
                    tooltip: 'Đóng',
                    onPressed: () => Navigator.of(ctx).pop(),
                    icon: const Icon(Icons.close_rounded),
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Wrap(
                spacing: 8,
                runSpacing: 6,
                crossAxisAlignment: WrapCrossAlignment.center,
                children: [
                  StatusPill(
                    label: statusInfo.label,
                    tone: statusInfo.tone,
                    showDot: true,
                  ),
                  Text(
                    '${batch.deviceId} · ${FarmerLabels.formatFriendlyTime(batch.measuredAtUtc.toLocal())} · ${batch.rawSamples.length} mẫu',
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w500,
                      color: AppColors.inkSecondary,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ],
              ),
              if (signalInfo != null && signalPalette != null) ...[
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 8,
                  ),
                  decoration: BoxDecoration(
                    color: signalPalette.bg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: signalPalette.border),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        _gpsSignalIcon(signalInfo.tone),
                        size: 18,
                        color: signalPalette.dot,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          signalInfo.label,
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w600,
                            color: signalPalette.ink,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ],
              if (batch.lastError != null &&
                  batch.lastError!.trim().isNotEmpty) ...[
                const SizedBox(height: 8),
                Container(
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: AppColors.dangerBg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AppColors.dangerBorder),
                  ),
                  child: Text(
                    batch.lastError!.trim(),
                    style: const TextStyle(
                      fontSize: 13.5,
                      color: AppColors.dangerInk,
                      fontWeight: FontWeight.w500,
                    ),
                  ),
                ),
              ],
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: Divider(),
              ),
              ...FarmerLabels.metricKeys.map((key) {
                final info = FarmerLabels.metricInfo(key);
                final val = batch.calibratedPreview[key];
                final dotColor = _colorForMetricValue(key, val);
                return Padding(
                  padding: const EdgeInsets.only(bottom: 10),
                  child: Row(
                    children: [
                      Container(
                        width: 10,
                        height: 10,
                        decoration: BoxDecoration(
                          color: dotColor,
                          shape: BoxShape.circle,
                        ),
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          info.label,
                          style: const TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                            color: AppColors.inkPrimary,
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      Text(
                        _formatMetricValue(key, val),
                        style: const TextStyle(
                          fontSize: 15.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                          fontFeatures: AppTheme.tabularFigures,
                        ),
                      ),
                    ],
                  ),
                );
              }),
              const SizedBox(height: 4),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: preview.items
                    .map(
                      (item) => StatusPill(
                        label: '${item.label}: ${item.status}',
                        tone: item.tone,
                      ),
                    )
                    .toList(),
              ),
              const SizedBox(height: 12),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 10,
                ),
                decoration: BoxDecoration(
                  color: AppColors.infoBg,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.infoBorder),
                ),
                child: const Row(
                  children: [
                    Icon(
                      Icons.auto_awesome_outlined,
                      size: 18,
                      color: AppColors.water,
                    ),
                    SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        kOfflineAgronomicDisclaimer,
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.infoInk,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
      ),
    );
  }

  void _showMapOptionsSheet() {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      useSafeArea: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) {
        return SafeArea(
          top: false,
          child: StatefulBuilder(
            builder: (sheetCtx, setSheetState) {
              final bool isOffline = _effectiveOfflineMode;
              final int sampleCount = _surveyArea?.sampleCount ?? 0;
              final bool canUseConcave = sampleCount >= 8;
              final effectiveZoneId =
                  _zones.any((z) => z.id == _selectedZoneId)
                      ? _selectedZoneId
                      : null;

              return Padding(
                padding: EdgeInsets.fromLTRB(
                  18,
                  12,
                  18,
                  MediaQuery.of(sheetCtx).viewInsets.bottom + 20,
                ),
                child: SingleChildScrollView(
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
                            Icons.tune_rounded,
                            color: AppColors.botanical,
                            size: 22,
                          ),
                          const SizedBox(width: 8),
                          const Expanded(
                            child: Text(
                              'Tùy chỉnh bản đồ',
                              style: TextStyle(
                                fontSize: 17,
                                fontWeight: FontWeight.w700,
                                color: AppColors.inkPrimary,
                              ),
                            ),
                          ),
                          IconButton(
                            tooltip: 'Đóng',
                            onPressed: () => Navigator.of(sheetCtx).pop(),
                            icon: const Icon(Icons.close_rounded),
                          ),
                        ],
                      ),
                      if (isOffline) ...[
                        const SizedBox(height: 8),
                        Container(
                          padding: const EdgeInsets.all(10),
                          decoration: BoxDecoration(
                            color: AppColors.warningBg,
                            borderRadius: BorderRadius.circular(10),
                            border: Border.all(color: AppColors.warningBorder),
                          ),
                          child: const Row(
                            children: [
                              Icon(
                                Icons.cloud_off_rounded,
                                size: 18,
                                color: AppColors.warningDot,
                              ),
                              SizedBox(width: 8),
                              Expanded(
                                child: Text(
                                  'Đang ngoại tuyến — các thao tác cần kết nối máy chủ tạm khóa.',
                                  style: TextStyle(
                                    fontSize: 13,
                                    fontWeight: FontWeight.w600,
                                    color: AppColors.warningInk,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ],
                      const SizedBox(height: 12),

                    // 1. Chọn khu vực / Tạo lô mới & Ảnh vệ tinh
                    DropdownButtonFormField<int?>(
                      key: ValueKey<String>(
                        '${effectiveZoneId ?? "all"}_${_zones.length}',
                      ),
                      initialValue: effectiveZoneId,
                      isExpanded: true,
                      style: const TextStyle(
                        fontSize: 15,
                        color: AppColors.inkPrimary,
                        fontWeight: FontWeight.w500,
                      ),
                      decoration: const InputDecoration(
                        labelText: 'Khu vực / lô vườn',
                        labelStyle: TextStyle(fontSize: 15),
                        contentPadding: EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 14,
                        ),
                      ),
                      items: [
                        const DropdownMenuItem<int?>(
                          value: null,
                          child: Text(
                            'Tất cả khu vực đã đo',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(fontSize: 15),
                          ),
                        ),
                        ..._zones.map(
                          (z) => DropdownMenuItem<int?>(
                            value: z.id,
                            child: Text(
                              z.displayLabel,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                              style: const TextStyle(fontSize: 15),
                            ),
                          ),
                        ),
                      ],
                      onChanged: (val) {
                        setState(() => _selectedZoneId = val);
                        setSheetState(() {});
                        widget.onZoneChanged?.call(val);
                        _refreshSurveyAndBatches(recenterIfAvailable: true);
                      },
                    ),
                    const SizedBox(height: 10),
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        textStyle: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      onPressed: isOffline
                          ? null
                          : () {
                              Navigator.of(sheetCtx).pop();
                              _showCreateZoneDialog();
                            },
                      icon: const Icon(Icons.add_location_alt_outlined, size: 20),
                      label: Text(
                        isOffline ? 'Tạo lô mới (Cần có mạng)' : 'Tạo lô mới',
                      ),
                    ),
                    const SizedBox(height: 6),
                    SwitchListTile.adaptive(
                      contentPadding: EdgeInsets.zero,
                      activeTrackColor: AppColors.botanical,
                      title: const Text(
                        'Hiển thị ảnh vệ tinh',
                        style: TextStyle(
                          fontSize: 15.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      subtitle: Text(
                        _isSatellite
                            ? 'Đang xem ảnh chụp vườn từ trên cao'
                            : 'Đang xem nền bản đồ đường',
                        style: const TextStyle(
                          fontSize: 15,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                      value: _isSatellite,
                      onChanged: (val) {
                        setState(() => _isSatellite = val);
                        setSheetState(() {});
                      },
                    ),
                    const SizedBox(height: 6),
                    Container(
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: AppColors.canvas,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(color: AppColors.border),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Row(
                            children: [
                              const Icon(
                                Icons.download_for_offline_outlined,
                                size: 20,
                                color: AppColors.botanical,
                              ),
                              const SizedBox(width: 8),
                              const Expanded(
                                child: Text(
                                  'Ảnh vệ tinh ngoại tuyến',
                                  style: TextStyle(
                                    fontSize: 15,
                                    fontWeight: FontWeight.w700,
                                    color: AppColors.inkPrimary,
                                  ),
                                ),
                              ),
                              if (_tileCacheStats != null &&
                                  _tileCacheStats!.tileCount > 0)
                                StatusPill(
                                  label: _tileCacheStats!.formattedSize,
                                  tone: StatusTone.optimal,
                                ),
                            ],
                          ),
                          const SizedBox(height: 4),
                          Text(
                            _tileCacheStats != null &&
                                    _tileCacheStats!.tileCount > 0
                                ? 'Đã lưu ${_tileCacheStats!.tileCount} ô ảnh vệ tinh quanh vườn để xem khi mất sóng.'
                                : 'Tải trước ảnh vệ tinh bán kính 350 m quanh vị trí hiện tại để thấy ảnh thật khi ra rẫy mất mạng.',
                            style: const TextStyle(
                              fontSize: 13.5,
                              height: 1.35,
                              color: AppColors.inkSecondary,
                            ),
                          ),
                          if (_isPrecachingTiles) ...[
                            const SizedBox(height: 10),
                            LinearProgressIndicator(
                              value: _precacheTotal > 0
                                  ? (_precacheDone / _precacheTotal).clamp(0.0, 1.0)
                                  : null,
                              minHeight: 6,
                              backgroundColor: AppColors.subtle,
                              color: AppColors.botanical,
                            ),
                            const SizedBox(height: 6),
                            Row(
                              children: [
                                Expanded(
                                  child: Text(
                                    _precacheTotal > 0
                                        ? 'Đang tải $_precacheDone/$_precacheTotal ô ảnh...'
                                        : 'Đang chuẩn bị tải ảnh...',
                                    style: const TextStyle(
                                      fontSize: 12.5,
                                      fontWeight: FontWeight.w600,
                                      color: AppColors.inkSecondary,
                                    ),
                                  ),
                                ),
                                TextButton(
                                  onPressed: () {
                                    _precacheCancelled = true;
                                  },
                                  child: const Text('Hủy'),
                                ),
                              ],
                            ),
                          ] else ...[
                            const SizedBox(height: 10),
                            ElevatedButton.icon(
                              key: const Key('map-precache-tiles-btn'),
                              style: ElevatedButton.styleFrom(
                                minimumSize: const Size(double.infinity, 46),
                                backgroundColor: AppColors.botanical,
                                foregroundColor: Colors.white,
                              ),
                              onPressed: isOffline
                                  ? null
                                  : () => _precacheOfflineSatelliteTiles(
                                        updateSheetState: setSheetState,
                                      ),
                              icon: const Icon(Icons.satellite_alt_rounded, size: 19),
                              label: Text(
                                isOffline
                                    ? 'Tải ảnh vệ tinh (Cần có mạng)'
                                    : 'Tải trước ảnh vệ tinh vùng này',
                              ),
                            ),
                            if (_tileCacheStats != null &&
                                _tileCacheStats!.tileCount > 0) ...[
                              const SizedBox(height: 4),
                              TextButton.icon(
                                style: TextButton.styleFrom(
                                  foregroundColor: AppColors.dangerInk,
                                ),
                                onPressed: () => _clearOfflineSatelliteCache(
                                  updateSheetState: setSheetState,
                                ),
                                icon: const Icon(Icons.delete_outline_rounded, size: 17),
                                label: const Text('Xóa ảnh vệ tinh đã tải'),
                              ),
                            ],
                          ],
                        ],
                      ),
                    ),
                    const Divider(height: 24),

                    // 2. Đo tự động tại chỗ
                    Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: AppColors.canvas,
                        borderRadius: BorderRadius.circular(14),
                        border: Border.all(color: AppColors.border),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          const Text(
                            'Đo tự động tại chỗ',
                            style: TextStyle(
                              fontSize: 15.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                          const SizedBox(height: 4),
                          const Text(
                            FarmerLabels.continuousDescription,
                            style: TextStyle(
                              fontSize: 15,
                              height: 1.35,
                              color: AppColors.inkSecondary,
                            ),
                          ),
                          const SizedBox(height: 12),
                          OutlinedButton.icon(
                            style: OutlinedButton.styleFrom(
                              minimumSize: const Size(double.infinity, 48),
                              textStyle: const TextStyle(
                                fontSize: 15.5,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                            onPressed: (_isSubmitting || isOffline)
                                ? null
                                : () {
                                    Navigator.of(sheetCtx).pop();
                                    _triggerContinuousMeasure();
                                  },
                            icon: const Icon(Icons.play_arrow_rounded, size: 22),
                            label: Text(
                              isOffline
                                  ? 'Đo tự động tại chỗ (Cần mạng)'
                                  : 'Bắt đầu đo tự động tại chỗ',
                            ),
                          ),
                        ],
                      ),
                    ),
                    const Divider(height: 24),

                    // 3. Thanh trượt Độ phủ quanh mỗi điểm đo
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            FarmerLabels.bufferSliderLabel,
                            style: TextStyle(
                              fontSize: 15.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          FarmerLabels.bufferPresetLabel(_bufferM),
                          style: const TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w700,
                            color: AppColors.botanical,
                            fontFeatures: AppTheme.tabularFigures,
                          ),
                        ),
                      ],
                    ),
                    Slider(
                      value: _bufferM.clamp(1.5, 3.0),
                      min: 1.5,
                      max: 3.0,
                      divisions: 15,
                      activeColor: AppColors.botanical,
                      label: FarmerLabels.bufferPresetLabel(_bufferM),
                      onChanged: (val) {
                        setState(
                          () => _bufferM = double.parse(val.toStringAsFixed(1)),
                        );
                        setSheetState(() {});
                      },
                      onChangeEnd: (_) => _refreshSurveyAndBatches(),
                    ),
                    const Wrap(
                      alignment: WrapAlignment.spaceBetween,
                      spacing: 10,
                      runSpacing: 4,
                      children: [
                        Text(
                          '1,5 m Gọn',
                          style: TextStyle(
                            fontSize: 15,
                            color: AppColors.inkSecondary,
                          ),
                        ),
                        Text(
                          '2,0 m Vừa',
                          style: TextStyle(
                            fontSize: 15,
                            color: AppColors.inkSecondary,
                          ),
                        ),
                        Text(
                          '3,0 m Rộng',
                          style: TextStyle(
                            fontSize: 15,
                            color: AppColors.inkSecondary,
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),

                    // 4. Công tắc Ôm sát hình dáng vườn
                    SwitchListTile.adaptive(
                      contentPadding: EdgeInsets.zero,
                      activeTrackColor: AppColors.botanical,
                      title: const Text(
                        FarmerLabels.concaveToggleLabel,
                        style: TextStyle(
                          fontSize: 15.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      subtitle: Text(
                        canUseConcave
                            ? FarmerLabels.concaveToggleHint
                            : '${FarmerLabels.concaveToggleHint} (cần ít nhất 8 điểm, hiện có $sampleCount)',
                        style: const TextStyle(
                          fontSize: 15,
                          height: 1.3,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                      value: _useConcave && canUseConcave,
                      onChanged: canUseConcave
                          ? (val) {
                              setState(() => _useConcave = val);
                              setSheetState(() {});
                              _refreshSurveyAndBatches();
                            }
                          : null,
                    ),
                    const Divider(height: 24),

                    // 5. Quản lý viền khu đất & cách đặt máy
                    const Text(
                      'Cách đặt máy đo',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 8),
                    SegmentedButton<String>(
                      segments: const [
                        ButtonSegment(
                          value: 'PORTABLE',
                          label: Text(
                            'Cầm đi vườn',
                            style: TextStyle(fontSize: 15),
                          ),
                        ),
                        ButtonSegment(
                          value: 'FIXED',
                          label: Text(
                            'Cắm cố định',
                            style: TextStyle(fontSize: 15),
                          ),
                        ),
                      ],
                      selected: {_deployMode},
                      onSelectionChanged: (s) {
                        setState(() => _deployMode = s.first);
                        setSheetState(() {});
                      },
                    ),
                    if (_deployMode == 'FIXED') ...[
                      const SizedBox(height: 10),
                      ElevatedButton.icon(
                        style: ElevatedButton.styleFrom(
                          minimumSize: const Size(double.infinity, 48),
                          textStyle: const TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                        onPressed: (_isSubmitting || isOffline)
                            ? null
                            : () {
                                Navigator.of(sheetCtx).pop();
                                _saveFixedDeviceLocation();
                              },
                        icon: const Icon(Icons.push_pin_rounded, size: 20),
                        label: Text(
                          isOffline
                              ? 'Lưu vị trí cắm cố định (Cần mạng)'
                              : 'Lưu vị trí cắm cố định',
                        ),
                      ),
                    ],
                    const SizedBox(height: 12),
                    SwitchListTile.adaptive(
                      contentPadding: EdgeInsets.zero,
                      activeTrackColor: AppColors.botanical,
                      title: const Text(
                        'Khóa viền khu đất',
                        style: TextStyle(
                          fontSize: 15.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      subtitle: Text(
                        (_zoneSummary?.boundarySource == 'manual')
                            ? 'Đang dùng viền vẽ tay'
                            : 'Đang dùng viền tự tạo theo các điểm đo',
                        style: const TextStyle(
                          fontSize: 15,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                      value: _zoneSummary?.boundaryLocked == true,
                      onChanged: (_selectedZoneId == null || _isSubmitting || isOffline)
                          ? null
                          : (val) async {
                              final future = _setBoundaryLock(val);
                              setSheetState(() {});
                              await future;
                              if (sheetCtx.mounted) {
                                setSheetState(() {});
                              }
                            },
                    ),
                    const SizedBox(height: 8),
                    DropdownButtonFormField<String>(
                      key: ValueKey<String>(_boundaryMode),
                      initialValue: _boundaryMode,
                      isExpanded: true,
                      style: const TextStyle(
                        fontSize: 15,
                        color: AppColors.inkPrimary,
                      ),
                      decoration: const InputDecoration(
                        labelText: 'Cách nối viền khu đất',
                        labelStyle: TextStyle(fontSize: 15),
                        contentPadding: EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 14,
                        ),
                      ),
                      items: const [
                        DropdownMenuItem(
                          value: 'convex_hull',
                          child: Text(
                            'Nối gọn vòng ngoài',
                            style: TextStyle(fontSize: 15),
                          ),
                        ),
                        DropdownMenuItem(
                          value: 'ordered',
                          child: Text(
                            'Nối theo thứ tự đo',
                            style: TextStyle(fontSize: 15),
                          ),
                        ),
                      ],
                      onChanged: (v) {
                        if (v != null) {
                          setState(() => _boundaryMode = v);
                          setSheetState(() {});
                        }
                      },
                    ),
                    const SizedBox(height: 12),
                    OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        textStyle: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      onPressed: (_isSubmitting ||
                              isOffline ||
                              _zoneSummary?.boundaryLocked == true)
                          ? null
                          : () {
                              Navigator.pop(sheetCtx);
                              _rebuildBoundary();
                            },
                      icon: const Icon(Icons.pentagon_outlined, size: 20),
                      label: Text(
                        isOffline
                            ? 'Cập nhật viền khu đất (Cần mạng)'
                            : 'Cập nhật viền khu đất',
                      ),
                    ),
                  ],
                ),
              ),
            );
            },
          ),
        );
      },
    );
  }

  void _showSnack(String msg, {bool isError = false, Color? backgroundColor}) {
    if (!mounted) return;
    final AppToastTone tone;
    if (isError || backgroundColor == AppColors.dangerDot) {
      tone = AppToastTone.error;
    } else if (backgroundColor == AppColors.warningDot) {
      tone = AppToastTone.warning;
    } else if (backgroundColor == AppColors.botanical) {
      tone = AppToastTone.success;
    } else {
      tone = AppToastTone.info;
    }
    AppToast.show(context, msg, tone: tone);
  }

  Color _accuracyToneColor(double accuracyM) {
    if (accuracyM <= 8.0) return AppColors.optimalDot;
    if (accuracyM <= 20.0) return AppColors.warningDot;
    return AppColors.dangerDot;
  }

  String _formatAccuracyShort(double accuracyM) {
    if (accuracyM < 10.0) {
      return '±${accuracyM.toStringAsFixed(1).replaceAll('.', ',')} m';
    }
    return '±${accuracyM.round()} m';
  }

  String _compactAreaChipText(int sampleCount, double areaM2) {
    if (sampleCount <= 0) return 'Chưa có điểm đo';
    return FarmerLabels.surveyAreaSubtitle(sampleCount, areaM2);
  }

  Widget _buildFloatingSurface({
    required Widget child,
    double radius = 14,
    Color? color,
    Color? borderColor,
  }) {
    return Container(
      decoration: BoxDecoration(
        color: color ?? const Color(0xF5FAFCFB),
        borderRadius: BorderRadius.circular(radius),
        border: Border.all(
          color: borderColor ?? AppColors.borderStrong,
          width: 1.1,
        ),
        boxShadow: const [
          BoxShadow(
            color: Color(0x2813221C),
            blurRadius: 12,
            offset: Offset(0, 3),
          ),
        ],
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(radius - 1),
        child: child,
      ),
    );
  }

  Widget _buildFloatingIconButton({
    required Key key,
    required IconData icon,
    required String tooltip,
    required VoidCallback? onPressed,
    Color? iconColor,
    int badgeCount = 0,
    bool isLoading = false,
  }) {
    return Semantics(
      label: tooltip,
      button: true,
      child: Tooltip(
        message: tooltip,
        child: Stack(
          clipBehavior: Clip.none,
          children: [
            _buildFloatingSurface(
              radius: 13,
              child: Material(
                color: Colors.transparent,
                child: InkWell(
                  key: key,
                  onTap: onPressed,
                  child: SizedBox(
                    width: 44,
                    height: 44,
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
                          : Icon(
                              icon,
                              size: 21,
                              color: iconColor ?? AppColors.inkPrimary,
                            ),
                    ),
                  ),
                ),
              ),
            ),
            if (badgeCount > 0)
              Positioned(
                top: -5,
                right: -5,
                child: IgnorePointer(
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 5.5,
                      vertical: 1.5,
                    ),
                    constraints: const BoxConstraints(minWidth: 19, minHeight: 19),
                    decoration: BoxDecoration(
                      color: AppColors.warningDot,
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(color: Colors.white, width: 1.5),
                    ),
                    child: Center(
                      child: Text(
                        badgeCount > 99 ? '99+' : '$badgeCount',
                        style: const TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w800,
                          color: Colors.white,
                          fontFeatures: AppTheme.tabularFigures,
                        ),
                      ),
                    ),
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }

  Widget _buildCapsuleToolButton({
    required Key key,
    required IconData icon,
    required String tooltip,
    required VoidCallback? onPressed,
    Color? iconColor,
    bool isLoading = false,
  }) {
    return Semantics(
      label: tooltip,
      button: true,
      child: Tooltip(
        message: tooltip,
        child: Material(
          color: Colors.transparent,
          child: InkWell(
            key: key,
            onTap: onPressed,
            child: SizedBox(
              width: 44,
              height: 44,
              child: Center(
                child: isLoading
                    ? const SizedBox(
                        width: 18,
                        height: 18,
                        child: CircularProgressIndicator(
                          strokeWidth: 2.2,
                          color: Color(0xFF2563EB),
                        ),
                      )
                    : Icon(
                        icon,
                        size: 21,
                        color: iconColor ?? AppColors.inkPrimary,
                      ),
              ),
            ),
          ),
        ),
      ),
    );
  }

  void _showMetricPickerSheet() {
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
            final area = _surveyArea;
            final pendingBatches = _visiblePendingOfflineBatches();
            final localPoints = <LatLng>[
              ...(area != null ? area.points : widget.cachedSurveyPoints)
                  .map((p) => LatLng(p.lat, p.lon)),
              ...pendingBatches.map((b) => LatLng(b.lat!, b.lon!)),
            ];
            final localHull = computeOfflineSurveyHull(localPoints);
            final int sampleCount =
                area?.sampleCount ?? localPoints.length;
            final double areaM2 = (area != null && area.areaM2 > 0)
                ? area.areaM2
                : localHull.areaM2;
            final metricInfo = FarmerLabels.metricInfo(_selectedMetric);
            final legend = metricInfo.legend;

            return SafeArea(
              top: false,
              child: SingleChildScrollView(
                padding: const EdgeInsets.fromLTRB(16, 12, 16, 20),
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
                    const SizedBox(height: 12),
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            'Chỉ số hiển thị trên bản đồ',
                            style: TextStyle(
                              fontSize: 16.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                        ),
                        IconButton(
                          tooltip: 'Đóng',
                          onPressed: () => Navigator.of(sheetCtx).pop(),
                          icon: const Icon(Icons.close_rounded, size: 20),
                        ),
                      ],
                    ),
                    Text(
                      FarmerLabels.surveyAreaSubtitle(sampleCount, areaM2),
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w600,
                        color: AppColors.botanical,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                    const SizedBox(height: 12),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      children: FarmerLabels.metricKeys.map((key) {
                        final info = FarmerLabels.metricInfo(key);
                        final selected = key == _selectedMetric;
                        return Material(
                          color: selected ? AppColors.optimalBg : AppColors.canvas,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(12),
                            side: BorderSide(
                              color: selected
                                  ? AppColors.botanical
                                  : AppColors.borderStrong,
                              width: selected ? 1.8 : 1.0,
                            ),
                          ),
                          child: InkWell(
                            borderRadius: BorderRadius.circular(12),
                            onTap: () {
                              if (_selectedMetric != key) {
                                setState(() => _selectedMetric = key);
                                setSheetState(() {});
                                _refreshSurveyAndBatches();
                              }
                            },
                            child: Padding(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 14,
                                vertical: 11,
                              ),
                              child: Text(
                                info.label,
                                style: TextStyle(
                                  fontSize: 14.5,
                                  fontWeight:
                                      selected ? FontWeight.w700 : FontWeight.w600,
                                  color: selected
                                      ? AppColors.optimalInk
                                      : AppColors.inkPrimary,
                                ),
                              ),
                            ),
                          ),
                        );
                      }).toList(),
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
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Mức đánh giá ${metricInfo.label.toLowerCase()}',
                            style: const TextStyle(
                              fontSize: 13.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                          const SizedBox(height: 8),
                          Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              _buildLegendChip(AppColors.optimalInk, legend.goodText),
                              const SizedBox(height: 6),
                              _buildLegendChip(AppColors.warningInk, legend.watchText),
                              const SizedBox(height: 6),
                              _buildLegendChip(AppColors.dangerInk, legend.actionText),
                            ],
                          ),
                          if (metricInfo.extraNote != null &&
                              metricInfo.extraNote!.isNotEmpty) ...[
                            const SizedBox(height: 8),
                            Text(
                              metricInfo.extraNote!,
                              style: const TextStyle(
                                fontSize: 13.5,
                                height: 1.3,
                                color: AppColors.inkSecondary,
                              ),
                            ),
                          ],
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                    const Text(
                      FarmerLabels.mapEstimateCaption,
                      style: TextStyle(
                        fontSize: 13,
                        height: 1.35,
                        color: AppColors.inkMuted,
                      ),
                    ),
                  ],
                ),
              ),
            );
          },
        );
      },
    );
  }

  Widget _buildUnlocatedTabList() {
    if (_unlocatedBatches.isEmpty) {
      return Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(20),
          child: SurfaceCard(
            padding: const EdgeInsets.all(20),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(
                  Icons.check_circle_outline_rounded,
                  size: 48,
                  color: AppColors.botanical,
                ),
                const SizedBox(height: 12),
                const Text(
                  'Tất cả điểm đo đã có vị trí trên bản đồ.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
                const SizedBox(height: 14),
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(160, 48),
                    textStyle: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w600,
                    ),
                  ),
                  onPressed: _refreshSurveyAndBatches,
                  icon: const Icon(Icons.refresh_rounded, size: 20),
                  label: const Text('Tải lại danh sách'),
                ),
              ],
            ),
          ),
        ),
      );
    }

    return RefreshIndicator(
      onRefresh: _refreshSurveyAndBatches,
      color: AppColors.botanical,
      child: ListView.separated(
        padding: const EdgeInsets.all(12),
        itemCount: _unlocatedBatches.length,
        separatorBuilder: (_, _) => const SizedBox(height: 10),
        itemBuilder: (context, index) {
          final b = _unlocatedBatches[index];
          final double? moisture = b.metricValue('moisture');
          final double? ph = b.metricValue('ph');
          final String timeLabel =
              FarmerLabels.formatFriendlyTime(b.completedAt ?? b.startedAt);
          final String statusLabel =
              FarmerLabels.locationStatusLabel(b.locationStatus);
          final StatusTone statusTone =
              FarmerLabels.locationStatusTone(b.locationStatus);

          final metricParts = <String>[];
          if (moisture != null && moisture.isFinite) {
            metricParts.add(
              'Độ ẩm ${moisture.toStringAsFixed(1).replaceAll('.', ',')}%',
            );
          }
          if (ph != null && ph.isFinite) {
            metricParts.add(
              'Độ chua (pH) ${ph.toStringAsFixed(1).replaceAll('.', ',')}',
            );
          }
          final String summaryText = metricParts.isNotEmpty
              ? metricParts.join(' · ')
              : 'Đang chờ đủ số liệu đo';

          Future<void> openPin({required bool liveGps}) async {
            final updated = await showPinConfirmationSheet(
              context,
              batchId: b.id,
              title: FarmerLabels.pinSheetTitle,
              initialLat: b.lat ?? _mapCenter.latitude,
              initialLon: b.lon ?? _mapCenter.longitude,
              initialAccuracyM: b.accuracyM,
              initialCoordSource:
                  liveGps ? b.coordSource : (b.locationStatus == 'DRAFT' ? b.coordSource : 'manual_pin'),
              initialPointLabel: b.pointLabel,
              zoneId: b.zoneId ?? _selectedZoneId,
              startLiveGps: liveGps,
              enableTileLayer: widget.enableTileLayer,
            );
            if (updated != null) {
              _showSnack('Đã lưu vị trí điểm đo lên bản đồ.');
              await _refreshSurveyAndBatches();
            }
          }

          return SurfaceCard(
            padding: const EdgeInsets.all(14),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Wrap(
                  spacing: 8,
                  runSpacing: 6,
                  alignment: WrapAlignment.spaceBetween,
                  crossAxisAlignment: WrapCrossAlignment.center,
                  children: [
                    Text(
                      timeLabel,
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    StatusPill(
                      label: statusLabel,
                      tone: statusTone,
                      showDot: true,
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Text(
                  summaryText,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w500,
                    color: AppColors.inkSecondary,
                    fontFeatures: AppTheme.tabularFigures,
                  ),
                ),
                if (b.environmentLabel != null &&
                    b.environmentLabel!.trim().isNotEmpty) ...[
                  const SizedBox(height: 4),
                  Text(
                    b.environmentLabel!.trim(),
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 15,
                      color: AppColors.inkMuted,
                    ),
                  ),
                ],
                const SizedBox(height: 12),
                LayoutBuilder(
                  builder: (context, constraints) {
                    final pinBtn = OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        padding: const EdgeInsets.symmetric(horizontal: 12),
                        textStyle: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                      onPressed: () => openPin(liveGps: false),
                      icon: const Icon(Icons.touch_app_rounded, size: 20),
                      label: const Text(
                        'Chấm trên bản đồ',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    );
                    final gpsBtn = ElevatedButton.icon(
                      style: ElevatedButton.styleFrom(
                        backgroundColor: AppColors.botanical,
                        foregroundColor: Colors.white,
                        minimumSize: const Size(double.infinity, 48),
                        padding: const EdgeInsets.symmetric(horizontal: 12),
                        textStyle: const TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                      onPressed: () => openPin(liveGps: true),
                      icon: const Icon(Icons.my_location_rounded, size: 20),
                      label: const Text(
                        'Lấy chỗ đang đứng',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    );
                    if (constraints.maxWidth >= 380) {
                      return Row(
                        children: [
                          Expanded(child: pinBtn),
                          const SizedBox(width: 10),
                          Expanded(child: gpsBtn),
                        ],
                      );
                    }
                    return Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        pinBtn,
                        const SizedBox(height: 8),
                        gpsBtn,
                      ],
                    );
                  },
                ),
              ],
            ),
          );
        },
      ),
    );
  }

  Widget _buildMapCanvas() {
    final area = _surveyArea;
    final bool isOfflineCanvas = _effectiveOfflineMode;
    final voronoiCells = area?.voronoiCells ?? const <VoronoiCellData>[];
    final boundaryPolys = area?.boundaryPolygons ?? const <List<LatLng>>[];
    final rawHullPolys = area?.rawHullPolygons ?? const <List<LatLng>>[];
    final List<SurveyPointData> points = area != null
        ? area.points
        : (isOfflineCanvas
            ? widget.cachedSurveyPoints
            : const <SurveyPointData>[]);
    final List<OfflineBatchRecord> pendingBatches =
        _visiblePendingOfflineBatches();
    final outlierIds = area?.outlierBatchIds ?? const <int>[];
    final localSurveyCoords = <LatLng>[
      for (final pt in points) LatLng(pt.lat, pt.lon),
      for (final b in pendingBatches) LatLng(b.lat!, b.lon!),
    ];
    final OfflineSurveyHull offlineHull =
        (isOfflineCanvas || (pendingBatches.isNotEmpty && boundaryPolys.isEmpty))
            ? computeOfflineSurveyHull(localSurveyCoords)
            : const OfflineSurveyHull();
    final int sampleCount =
        area?.sampleCount ?? (points.length + pendingBatches.length);
    final double areaM2 = (area != null && area.areaM2 > 0)
        ? area.areaM2
        : offlineHull.areaM2;
    final MetricDisplayInfo metricInfo =
        FarmerLabels.metricInfo(_selectedMetric);
    final bool isMeasuring = _esp32Control?.isMeasuring == true;

    final cachedZonePolygons = (isOfflineCanvas && _zoneSummary == null)
        ? _cachedZoneBoundaryRings()
            .map(
              (ring) => Polygon(
                points: ring,
                color: AppColors.botanical.withValues(alpha: 0.14),
                borderColor: AppColors.botanical,
                borderStrokeWidth: 2.2,
              ),
            )
            .toList(growable: false)
        : const <Polygon>[];

    final offlineHullPolygons = offlineHull.hasPolygon
        ? <Polygon>[
            Polygon(
              points: offlineHull.polygonRing,
              color: AppColors.warningDot.withValues(alpha: 0.16),
              borderColor: AppColors.warningDot,
              borderStrokeWidth: 2.4,
            ),
          ]
        : const <Polygon>[];

    final offlineHullPolylines = offlineHull.hasPolyline
        ? <Polyline>[
            Polyline(
              points: offlineHull.polyline,
              color: AppColors.warningDot,
              strokeWidth: 2.6,
            ),
          ]
        : const <Polyline>[];

    final voronoiPolygons = <Polygon>[];
    for (final cell in voronoiCells) {
      final cellColor = _colorForMetricValue(_selectedMetric, cell.value);
      for (final ring in cell.polygons) {
        if (ring.length >= 3) {
          voronoiPolygons.add(
            Polygon(
              points: ring,
              color: cellColor.withValues(alpha: 0.48),
              borderColor: Colors.white.withValues(alpha: 0.45),
              borderStrokeWidth: 1.0,
            ),
          );
        }
      }
    }

    final boundaryOverlayPolygons = <Polygon>[
      for (final ring in boundaryPolys)
        if (ring.length >= 3)
          Polygon(
            points: ring,
            color: voronoiPolygons.isEmpty
                ? AppColors.botanical.withValues(alpha: 0.16)
                : Colors.transparent,
            borderColor: const Color(0xFF10B981),
            borderStrokeWidth: 2.5,
          ),
    ];

    final rawHullDashes = _buildDashedRawHullLines(rawHullPolys);

    return Stack(
      children: [
        FlutterMap(
          mapController: _mapController,
          options: MapOptions(
            backgroundColor: isOfflineCanvas
                ? const Color(0xFFF4F7F5)
                : const Color(0xFFE0E0E0),
            initialCenter: _mapCenter,
            initialZoom: 18.0,
            minZoom: 4.0,
            maxZoom: 22.0,
            onTap: (_, point) => _handleMapTap(point),
            onPositionChanged: (camera, hasGesture) {
              if (hasGesture) {
                _mapCenter = camera.center;
                if (_followUserLocation && mounted) {
                  setState(() => _followUserLocation = false);
                }
              }
            },
          ),
          children: [
            if (isOfflineCanvas) ...[
              const OfflineGridLayer(),
              if (_offlineSatProvider != null && widget.enableTileLayer)
                TileLayer(
                  urlTemplate: _esriSatelliteUrl,
                  userAgentPackageName: _userAgent,
                  tileProvider: _offlineSatProvider,
                  maxNativeZoom: 17,
                  maxZoom: 22,
                ),
            ] else if (widget.enableTileLayer)
              TileLayer(
                urlTemplate: _isSatellite ? _esriSatelliteUrl : _osmStreetUrl,
                userAgentPackageName: _userAgent,
                tileProvider: _isSatellite
                    ? _onlineSatProvider
                    : _onlineStreetProvider,
                maxNativeZoom: _isSatellite ? 17 : 19,
                maxZoom: 22,
              ),
            if (cachedZonePolygons.isNotEmpty)
              PolygonLayer(polygons: cachedZonePolygons),
            if (offlineHullPolygons.isNotEmpty)
              PolygonLayer(polygons: offlineHullPolygons),
            if (offlineHullPolylines.isNotEmpty)
              PolylineLayer(polylines: offlineHullPolylines),
            if (voronoiPolygons.isNotEmpty)
              PolygonLayer(polygons: voronoiPolygons),
            if (boundaryOverlayPolygons.isNotEmpty)
              PolygonLayer(polygons: boundaryOverlayPolygons),
            if (rawHullDashes.isNotEmpty) PolylineLayer(polylines: rawHullDashes),
            if (_userLocation != null &&
                _userLocationAccuracyM != null &&
                _userLocationAccuracyM!.isFinite &&
                _userLocationAccuracyM! > 0)
              CircleLayer(
                circles: [
                  CircleMarker(
                    point: _userLocation!,
                    radius: _userLocationAccuracyM!.clamp(1.5, 120.0),
                    useRadiusInMeter: true,
                    color: const Color(0x282563EB),
                    borderColor: const Color(0x992563EB),
                    borderStrokeWidth: 1.5,
                  ),
                ],
              ),
            if (points.isNotEmpty)
              MarkerLayer(
                markers: points.map((pt) {
                  final color = pt.excludedLowAccuracy
                      ? AppColors.warningDot
                      : _colorForMetricValue(
                          _selectedMetric,
                          pt.metricValue(_selectedMetric),
                        );
                  return Marker(
                    point: LatLng(pt.lat, pt.lon),
                    width: 38,
                    height: 38,
                    child: GestureDetector(
                      behavior: HitTestBehavior.opaque,
                      onTap: () => _showSurveyPointDetailSheet(pt),
                      child: Center(
                        child: pt.excludedLowAccuracy
                            ? CustomPaint(
                                size: const Size(22, 22),
                                painter: _DashedCirclePainter(
                                  fillColor: AppColors.warningDot
                                      .withValues(alpha: 0.35),
                                  strokeColor: const Color(0xFFB45309),
                                ),
                              )
                            : Container(
                                width: 18,
                                height: 18,
                                decoration: BoxDecoration(
                                  color: color,
                                  shape: BoxShape.circle,
                                  border: Border.all(
                                    color: Colors.white,
                                    width: 2.5,
                                  ),
                                  boxShadow: const [
                                    BoxShadow(
                                      color: Colors.black45,
                                      blurRadius: 4,
                                    ),
                                  ],
                                ),
                              ),
                      ),
                    ),
                  );
                }).toList(),
              ),
            if (pendingBatches.isNotEmpty)
              MarkerLayer(
                markers: pendingBatches.map((batch) {
                  final bool isRejected =
                      batch.status == OfflineBatchStatus.rejectedOwnership ||
                          batch.status == OfflineBatchStatus.failed;
                  final Color markerColor =
                      isRejected ? AppColors.dangerDot : AppColors.warningDot;
                  return Marker(
                    point: LatLng(batch.lat!, batch.lon!),
                    width: 42,
                    height: 42,
                    child: GestureDetector(
                      key: Key(
                        'offline-pending-marker-${batch.clientBatchUuid}',
                      ),
                      behavior: HitTestBehavior.opaque,
                      onTap: () => _showOfflinePendingBatchSheet(batch),
                      child: Center(
                        child: Container(
                          width: 26,
                          height: 26,
                          decoration: BoxDecoration(
                            color: markerColor,
                            shape: BoxShape.circle,
                            border: Border.all(
                              color: Colors.white,
                              width: 2.5,
                            ),
                            boxShadow: const [
                              BoxShadow(
                                color: Color(0x55000000),
                                blurRadius: 5,
                                offset: Offset(0, 1),
                              ),
                            ],
                          ),
                          child: const Icon(
                            Icons.cloud_upload_outlined,
                            size: 13,
                            color: Colors.white,
                          ),
                        ),
                      ),
                    ),
                  );
                }).toList(growable: false),
              ),
            if (_userLocation != null)
              MarkerLayer(
                markers: [
                  Marker(
                    key: const Key('user-location-marker'),
                    point: _userLocation!,
                    width: 36,
                    height: 36,
                    child: IgnorePointer(
                      child: Center(
                        child: Container(
                          width: 28,
                          height: 28,
                          decoration: const BoxDecoration(
                            color: Color(0x382563EB),
                            shape: BoxShape.circle,
                          ),
                          child: Center(
                            child: Container(
                              width: 15,
                              height: 15,
                              decoration: BoxDecoration(
                                color: const Color(0xFF2563EB),
                                shape: BoxShape.circle,
                                border: Border.all(
                                  color: Colors.white,
                                  width: 2.8,
                                ),
                                boxShadow: const [
                                  BoxShadow(
                                    color: Color(0x55000000),
                                    blurRadius: 5,
                                    offset: Offset(0, 1),
                                  ),
                                ],
                              ),
                            ),
                          ),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
          ],
        ),

        // Tâm đỏ chỉ hiện khi người dùng bật chế độ cắm máy cố định
        if (_deployMode == 'FIXED')
          IgnorePointer(
            child: Center(
              child: Container(
                width: 24,
                height: 24,
                decoration: BoxDecoration(
                  color: AppColors.dangerDot,
                  shape: BoxShape.circle,
                  border: Border.all(color: Colors.white, width: 3),
                  boxShadow: const [
                    BoxShadow(color: Colors.black45, blurRadius: 6),
                  ],
                ),
              ),
            ),
          ),

        // 1 thanh nổi gọn duy nhất ở mép trên: Chọn chỉ số + Chưa có vị trí + Tùy chỉnh
        Positioned(
          top: 10,
          left: 10,
          right: 10,
          child: Row(
            children: [
              Flexible(
                child: _buildFloatingSurface(
                  radius: 999,
                  child: Material(
                    color: Colors.transparent,
                    child: InkWell(
                      key: const Key('map-metric-pill'),
                      onTap: _showMetricPickerSheet,
                      child: SizedBox(
                        height: 44,
                        child: Padding(
                          padding: const EdgeInsets.symmetric(horizontal: 13),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Container(
                                width: 9,
                                height: 9,
                                decoration: const BoxDecoration(
                                  color: AppColors.botanical,
                                  shape: BoxShape.circle,
                                ),
                              ),
                              const SizedBox(width: 8),
                              Flexible(
                                child: Text(
                                  metricInfo.label,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: const TextStyle(
                                    fontSize: 14.5,
                                    fontWeight: FontWeight.w700,
                                    color: AppColors.inkPrimary,
                                    letterSpacing: -0.1,
                                  ),
                                ),
                              ),
                              const SizedBox(width: 4),
                              const Icon(
                                Icons.keyboard_arrow_down_rounded,
                                size: 20,
                                color: AppColors.inkSecondary,
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 8),
              _buildFloatingIconButton(
                key: const Key('map-unlocated-btn'),
                icon: Icons.pin_drop_outlined,
                tooltip: FarmerLabels.unlocatedTabTitle,
                badgeCount: _unlocatedBatches.length,
                iconColor: _unlocatedBatches.isNotEmpty
                    ? AppColors.warningInk
                    : AppColors.inkPrimary,
                onPressed: () => setState(() => _showUnlocatedView = true),
              ),
              const SizedBox(width: 8),
              _buildFloatingIconButton(
                key: const Key('map-options-btn'),
                icon: Icons.tune_rounded,
                tooltip: 'Tùy chỉnh',
                onPressed: _showMapOptionsSheet,
              ),
            ],
          ),
        ),

        // Cảnh báo gọn chỉ hiện khi phát hiện điểm đo quá xa vùng vườn
        if (outlierIds.isNotEmpty)
          Positioned(
            top: 62,
            left: 10,
            right: 64,
            child: _buildOutlierBanner(outlierIds.length),
          ),

        // Cụm 3 nút công cụ gọn dọc mép phải (Lớp nền, Toàn vườn, Vị trí tôi)
        Positioned(
          right: 10,
          bottom: isMeasuring ? 168 : 72,
          child: _buildFloatingSurface(
            radius: 14,
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                _buildCapsuleToolButton(
                  key: const Key('map-layer-btn'),
                  icon: Icons.layers_rounded,
                  tooltip:
                      _isSatellite ? 'Chuyển bản đồ đường' : 'Chuyển ảnh vệ tinh',
                  iconColor:
                      _isSatellite ? AppColors.botanical : AppColors.inkPrimary,
                  onPressed: () {
                    setState(() => _isSatellite = !_isSatellite);
                  },
                ),
                const SizedBox(
                  width: 28,
                  child: Divider(height: 1, thickness: 1, color: AppColors.border),
                ),
                _buildCapsuleToolButton(
                  key: const Key('map-fit-btn'),
                  icon: Icons.fit_screen_rounded,
                  tooltip: 'Xem toàn bộ vườn',
                  onPressed: _fitMapToAllPoints,
                ),
                const SizedBox(
                  width: 28,
                  child: Divider(height: 1, thickness: 1, color: AppColors.border),
                ),
                _buildCapsuleToolButton(
                  key: const Key('map-locate-btn'),
                  icon: _followUserLocation
                      ? Icons.my_location_rounded
                      : (_isTrackingUserLocation
                          ? Icons.gps_fixed_rounded
                          : Icons.my_location_rounded),
                  tooltip: 'Về chỗ tôi đứng',
                  iconColor: _followUserLocation
                      ? const Color(0xFF2563EB)
                      : (_isTrackingUserLocation
                          ? AppColors.botanical
                          : AppColors.inkPrimary),
                  isLoading: _isLocatingCamera,
                  onPressed: _isLocatingCamera ? null : _centerMapToMyLocation,
                ),
              ],
            ),
          ),
        ),

        // Mép dưới nổi gọn: chip thông số/sai số GPS + nút "Đo điểm này" (hoặc thẻ tiến trình khi đang đo)
        if (!isMeasuring)
          Positioned(
            bottom: 12,
            left: 10,
            right: 10,
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.center,
              children: [
                Flexible(
                  child: _buildFloatingSurface(
                    radius: 999,
                    child: Material(
                      color: Colors.transparent,
                      child: InkWell(
                        key: const Key('map-summary-chip'),
                        onTap: _showMetricPickerSheet,
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 11,
                            vertical: 10,
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              if (_isLoadingMap) ...[
                                const SizedBox(
                                  width: 14,
                                  height: 14,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2,
                                    color: AppColors.botanical,
                                  ),
                                ),
                                const SizedBox(width: 7),
                              ] else if (_userLocation != null &&
                                  _userLocationAccuracyM != null) ...[
                                Container(
                                  width: 8,
                                  height: 8,
                                  decoration: BoxDecoration(
                                    color: _accuracyToneColor(
                                      _userLocationAccuracyM!,
                                    ),
                                    shape: BoxShape.circle,
                                  ),
                                ),
                                const SizedBox(width: 6),
                              ],
                              Flexible(
                                child: Text(
                                  (_userLocation != null &&
                                          _userLocationAccuracyM != null)
                                      ? (sampleCount > 0
                                          ? '${_formatAccuracyShort(_userLocationAccuracyM!)} · $sampleCount điểm'
                                          : _formatAccuracyShort(
                                              _userLocationAccuracyM!,
                                            ))
                                      : _compactAreaChipText(
                                          sampleCount,
                                          areaM2,
                                        ),
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                  style: TextStyle(
                                    fontSize: 13,
                                    fontWeight: (_userLocation != null &&
                                            _userLocationAccuracyM != null)
                                        ? FontWeight.w700
                                        : FontWeight.w600,
                                    color: (_userLocation != null &&
                                            _userLocationAccuracyM != null)
                                        ? AppColors.inkPrimary
                                        : AppColors.inkSecondary,
                                    fontFeatures: AppTheme.tabularFigures,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),
                ),
                const SizedBox(width: 10),
                ElevatedButton.icon(
                  key: const Key('map-measure-cta'),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: AppColors.botanical,
                    foregroundColor: Colors.white,
                    elevation: 4,
                    shadowColor: const Color(0x4413221C),
                    minimumSize: const Size(48, 48),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 16,
                      vertical: 12,
                    ),
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(999),
                    ),
                    textStyle: const TextStyle(
                      fontSize: 15,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  onPressed: _isSubmitting ? null : _triggerQuickBatchMeasure,
                  icon: _isSubmitting
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(
                            strokeWidth: 2.2,
                            color: Colors.white,
                          ),
                        )
                      : const Icon(Icons.sensors_rounded, size: 20),
                  label: const Text(FarmerLabels.measurePrimaryCta),
                ),
              ],
            ),
          )
        else
          Positioned(
            bottom: 10,
            left: 10,
            right: 10,
            child: _buildFloatingMeasuringCard(),
          ),
      ],
    );
  }

  Widget _buildLegendChip(Color color, String text) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Padding(
          padding: const EdgeInsets.only(top: 5),
          child: Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(color: color, shape: BoxShape.circle),
          ),
        ),
        const SizedBox(width: 7),
        Flexible(
          child: Text(
            text,
            style: TextStyle(
              fontSize: 13.5,
              height: 1.3,
              fontWeight: FontWeight.w600,
              color: color,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
        ),
      ],
    );
  }

  Widget _buildOutlierBanner(int outlierCount) {
    return _buildFloatingSurface(
      radius: 12,
      color: const Color(0xFAFEF6E4),
      borderColor: AppColors.warningDot,
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
        child: Row(
          children: [
            const Icon(
              Icons.warning_amber_rounded,
              size: 18,
              color: AppColors.warningDot,
            ),
            const SizedBox(width: 7),
            Expanded(
              child: Text(
                FarmerLabels.outlierBannerText(outlierCount),
                maxLines: 2,
                overflow: TextOverflow.ellipsis,
                style: const TextStyle(
                  fontSize: 13,
                  height: 1.25,
                  fontWeight: FontWeight.w600,
                  color: AppColors.warningInk,
                ),
              ),
            ),
            const SizedBox(width: 6),
            TextButton(
              style: TextButton.styleFrom(
                foregroundColor: AppColors.warningInk,
                backgroundColor: Colors.white.withValues(alpha: 0.78),
                minimumSize: const Size(44, 34),
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(8),
                  side: const BorderSide(color: AppColors.warningBorder),
                ),
                textStyle: const TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                ),
              ),
              onPressed: () {
                setState(() => _excludeOutliers = !_excludeOutliers);
                _refreshSurveyAndBatches();
              },
              child: Text(_excludeOutliers ? 'Hiện lại' : 'Tạm ẩn'),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildFloatingMeasuringCard() {
    final ctrl = _esp32Control;
    final int batchSize = (ctrl != null && ctrl.batchSize > 0) ? ctrl.batchSize : 10;
    final int target =
        (ctrl?.targetSampleCount != null && ctrl!.targetSampleCount! > 0)
            ? ctrl.targetSampleCount!
            : batchSize;
    final int collected = ctrl?.collectedInBatch ?? 0;
    final bool isContinuous = ctrl?.mode == 'CONTINUOUS';
    final int denom = isContinuous ? batchSize : target;
    final double progress =
        denom > 0 ? (collected / denom).clamp(0.0, 1.0) : 0.0;
    final String mainLine = isContinuous
        ? 'Đang đo tự động tại chỗ… ($collected/$batchSize)'
        : FarmerLabels.formatRemainingCountdown(
            collected,
            target,
            ctrl?.sampleIntervalMs ?? 5000,
          );
    final gpsInfo = FarmerLabels.gpsSignal(
      _gpsAccuracyM,
      isReducedAccuracy: _gpsReducedAccuracy,
      hasGpsCapability: _gpsAvailable,
    );
    final gpsPalette = StatusPalette.of(gpsInfo.tone);

    return _buildFloatingSurface(
      radius: 16,
      color: const Color(0xFCFFFFFF),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    mainLine,
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 14.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ),
                if (!isContinuous) ...[
                  const SizedBox(width: 8),
                  Text(
                    '($collected/$target)',
                    style: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.botanical,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ],
              ],
            ),
            const SizedBox(height: 6),
            ClipRRect(
              borderRadius: BorderRadius.circular(999),
              child: LinearProgressIndicator(
                value: progress,
                minHeight: 7,
                backgroundColor: AppColors.subtle,
                valueColor: const AlwaysStoppedAnimation<Color>(
                  AppColors.botanical,
                ),
              ),
            ),
            const SizedBox(height: 8),
            Row(
              children: [
                Expanded(
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                      horizontal: 9,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: gpsPalette.bg,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: gpsPalette.border),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          _gpsSignalIcon(gpsInfo.tone),
                          size: 16,
                          color: gpsPalette.dot,
                        ),
                        const SizedBox(width: 6),
                        Expanded(
                          child: Text(
                            gpsInfo.label,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 13.5,
                              fontWeight: FontWeight.w600,
                              color: gpsPalette.ink,
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(width: 8),
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    minimumSize: const Size(44, 42),
                    foregroundColor: AppColors.dangerInk,
                    backgroundColor: AppColors.dangerBg,
                    side: const BorderSide(color: AppColors.dangerDot),
                    padding: const EdgeInsets.symmetric(horizontal: 11),
                    textStyle: const TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  onPressed: _isSubmitting ? null : _stopActiveMeasure,
                  icon: const Icon(Icons.stop_rounded, size: 18),
                  label: const Text('Dừng đo'),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildBody() {
    if (_showUnlocatedView) {
      return Column(
        children: [
          Container(
            padding: const EdgeInsets.fromLTRB(8, 6, 8, 6),
            decoration: const BoxDecoration(
              color: AppColors.surface,
              border: Border(bottom: BorderSide(color: AppColors.border)),
            ),
            child: Row(
              children: [
                TextButton.icon(
                  key: const Key('unlocated-back-btn'),
                  style: TextButton.styleFrom(
                    foregroundColor: AppColors.botanical,
                    minimumSize: const Size(44, 44),
                    padding: const EdgeInsets.symmetric(horizontal: 10),
                    textStyle: const TextStyle(
                      fontSize: 14.5,
                      fontWeight: FontWeight.w700,
                    ),
                  ),
                  onPressed: () => setState(() => _showUnlocatedView = false),
                  icon: const Icon(Icons.arrow_back_rounded, size: 20),
                  label: const Text('Bản đồ'),
                ),
                const SizedBox(width: 4),
                Expanded(
                  child: Text(
                    '${FarmerLabels.unlocatedTabTitle} (${_unlocatedBatches.length})',
                    maxLines: 1,
                    overflow: TextOverflow.ellipsis,
                    style: const TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ),
                IconButton(
                  tooltip: 'Tải lại danh sách',
                  onPressed: _refreshSurveyAndBatches,
                  icon: const Icon(Icons.refresh_rounded, size: 21),
                ),
              ],
            ),
          ),
          Expanded(child: _buildUnlocatedTabList()),
        ],
      );
    }

    return _buildMapCanvas();
  }

  @override
  Widget build(BuildContext context) {
    if (widget.embeddedInTab) {
      return _buildBody();
    }
    return Scaffold(
      appBar: AppBar(
        title: const Text(
          FarmerLabels.mapTitle,
          style: TextStyle(fontWeight: FontWeight.w700),
        ),
        actions: [
          IconButton(
            tooltip: 'Tải lại bản đồ',
            icon: const Icon(Icons.refresh_rounded),
            onPressed: _loadZonesAndMap,
          ),
        ],
      ),
      body: _buildBody(),
    );
  }
}
