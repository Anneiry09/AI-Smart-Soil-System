import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';
import '../models/survey_map.dart';
import '../services/api_service.dart';
import '../services/gps_session_collector.dart';
import '../services/offline_tile_cache.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';
import '../utils/offline_geo_utils.dart';

/// Điểm tham chiếu hiển thị sẵn trên khung ghim vị trí ngoại tuyến
/// giúp người dùng đối chiếu vị trí tương đối với các điểm vừa đo.
class OfflineReferencePoint {
  final LatLng point;
  final String? label;
  final bool isPending;

  const OfflineReferencePoint({
    required this.point,
    this.label,
    this.isPending = true,
  });
}

/// Kết quả xác nhận vị trí cục bộ khi đo ngoại tuyến (không gọi API máy chủ).
class OfflinePinResult {
  final double lat;
  final double lon;
  final double? accuracyM;
  final String coordSource;
  final String? pointLabel;

  const OfflinePinResult({
    required this.lat,
    required this.lon,
    this.accuracyM,
    required this.coordSource,
    this.pointLabel,
  });
}

/// Bottom sheet xác nhận ghim vị trí hoặc kéo chỉnh chấm đỏ trên ảnh vệ tinh.
Future<SoilBatchItem?> showPinConfirmationSheet(
  BuildContext context, {
  required int batchId,
  String title = FarmerLabels.pinSheetTitle,
  double? initialLat,
  double? initialLon,
  double? initialAccuracyM,
  String? initialCoordSource,
  String? initialPointLabel,
  int? zoneId,
  bool startLiveGps = false,
  bool enableTileLayer = true,
  List<List<LatLng>> cachedZonePolygons = const [],
}) {
  return showModalBottomSheet<SoilBatchItem>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: _PinConfirmationSheetBody(
        batchId: batchId,
        offlineMode: false,
        title: title.trim().isEmpty ? FarmerLabels.pinSheetTitle : title,
        initialLat: initialLat,
        initialLon: initialLon,
        initialAccuracyM: initialAccuracyM,
        initialCoordSource: initialCoordSource,
        initialPointLabel: initialPointLabel,
        zoneId: zoneId,
        startLiveGps: startLiveGps,
        enableTileLayer: enableTileLayer,
        cachedZonePolygons: cachedZonePolygons,
      ),
    ),
  );
}

/// Bottom sheet xác nhận ghim vị trí cục bộ ngoại tuyến trên nền ảnh vệ tinh tải trước (nếu có)
/// hoặc lưới tọa độ + ranh giới lô + các điểm vừa đo.
Future<OfflinePinResult?> showOfflinePinConfirmationSheet(
  BuildContext context, {
  String title = FarmerLabels.pinSheetTitle,
  double? initialLat,
  double? initialLon,
  double? initialAccuracyM,
  String? initialCoordSource,
  String? initialPointLabel,
  List<List<LatLng>> cachedZonePolygons = const [],
  List<OfflineReferencePoint> existingPoints = const [],
  bool startLiveGps = false,
}) {
  return showModalBottomSheet<OfflinePinResult>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: _PinConfirmationSheetBody(
        batchId: null,
        offlineMode: true,
        title: title.trim().isEmpty ? FarmerLabels.pinSheetTitle : title,
        initialLat: initialLat,
        initialLon: initialLon,
        initialAccuracyM: initialAccuracyM,
        initialCoordSource: initialCoordSource,
        initialPointLabel: initialPointLabel,
        startLiveGps: startLiveGps,
        enableTileLayer: false,
        cachedZonePolygons: cachedZonePolygons,
        existingPoints: existingPoints,
      ),
    ),
  );
}

class _PinConfirmationSheetBody extends StatefulWidget {
  final int? batchId;
  final bool offlineMode;
  final String title;
  final double? initialLat;
  final double? initialLon;
  final double? initialAccuracyM;
  final String? initialCoordSource;
  final String? initialPointLabel;
  final int? zoneId;
  final bool startLiveGps;
  final bool enableTileLayer;
  final List<List<LatLng>> cachedZonePolygons;
  final List<OfflineReferencePoint> existingPoints;

  const _PinConfirmationSheetBody({
    this.batchId,
    this.offlineMode = false,
    required this.title,
    this.initialLat,
    this.initialLon,
    this.initialAccuracyM,
    this.initialCoordSource,
    this.initialPointLabel,
    this.zoneId,
    this.startLiveGps = false,
    this.enableTileLayer = true,
    this.cachedZonePolygons = const [],
    this.existingPoints = const [],
  });

  @override
  State<_PinConfirmationSheetBody> createState() =>
      _PinConfirmationSheetBodyState();
}

class _PinConfirmationSheetBodyState extends State<_PinConfirmationSheetBody> {
  static const String _esriSatelliteUrl =
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}';
  static const String _userAgent = 'com.smartsoil.app';

  final MapController _mapController = MapController();
  final GpsSessionCollector _gpsCollector = GpsSessionCollector();
  late final TextEditingController _labelCtrl;

  late LatLng _pinCenter;
  double _currentZoom = 19.0;
  LatLng? _gpsAnchorCenter;
  OfflineAwareTileProvider? _offlineCachedTileProvider;
  double? _accuracyM;
  bool _hasGpsPosition = false;
  bool _hasGpsCapability = true;
  bool _isReducedAccuracy = false;
  bool _isManuallyMoved = false;
  bool _isCollectingGps = false;
  bool _isSaving = false;
  bool _showOptionalNote = false;
  String? _gpsStatusText;
  String? _gpsWarningText;
  String? _errorText;
  Timer? _autoStopTimer;

  @override
  void initState() {
    super.initState();
    _labelCtrl = TextEditingController(text: widget.initialPointLabel ?? '');
    _showOptionalNote = (widget.initialPointLabel ?? '').trim().isNotEmpty;
    if (widget.initialLat != null && widget.initialLon != null) {
      _pinCenter = LatLng(widget.initialLat!, widget.initialLon!);
      _gpsAnchorCenter = _pinCenter;
      _accuracyM = widget.initialAccuracyM;
      _hasGpsPosition = widget.initialCoordSource != 'manual_pin' &&
          widget.initialAccuracyM != null &&
          widget.initialAccuracyM! <= 25.0;
    } else {
      final fallbackCenter = _centroidOfPolygons(widget.cachedZonePolygons) ??
          (widget.existingPoints.isNotEmpty
              ? widget.existingPoints.last.point
              : null);
      _pinCenter = fallbackCenter ?? const LatLng(10.8231, 106.6297);
      _isManuallyMoved = !widget.startLiveGps;
    }

    if (widget.offlineMode) {
      if (OfflineTileCache.instance.cachedRootPath != null) {
        _offlineCachedTileProvider = OfflineAwareTileProvider(
          cache: OfflineTileCache.instance,
          layerId: OfflineTileCache.esriSatelliteLayerId,
          offlineOnly: true,
        );
      } else {
        unawaited(
          OfflineTileCache.instance.ensureInitialized().then((dir) {
            if (dir != null && mounted && _offlineCachedTileProvider == null) {
              setState(() {
                _offlineCachedTileProvider = OfflineAwareTileProvider(
                  cache: OfflineTileCache.instance,
                  layerId: OfflineTileCache.esriSatelliteLayerId,
                  offlineOnly: true,
                );
              });
            }
          }),
        );
      }
    }

    if (widget.startLiveGps) {
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) _toggleLiveGps();
      });
    }
  }

  @override
  void dispose() {
    _autoStopTimer?.cancel();
    _gpsCollector.dispose();
    _labelCtrl.dispose();
    super.dispose();
  }

  IconData _signalIcon(StatusTone tone) {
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

  Future<void> _toggleLiveGps() async {
    if (_isCollectingGps) {
      _autoStopTimer?.cancel();
      await _gpsCollector.stop();
      if (mounted) {
        setState(() {
          _isCollectingGps = false;
          _gpsStatusText = null;
        });
      }
      return;
    }

    setState(() {
      _isCollectingGps = true;
      _hasGpsCapability = true;
      _isReducedAccuracy = false;
      _gpsWarningText = null;
      _gpsStatusText = 'Đang dò vị trí tại chỗ bạn đứng…';
      _errorText = null;
    });

    final ok = await _gpsCollector.start(
      requestPermission: true,
      onUpdate: (snap) {
        if (!mounted) return;
        final est = snap.estimate;
        final latestAcc = est?.accuracyM ?? snap.latestAccuracyM;
        setState(() {
          _isReducedAccuracy = snap.isReducedAccuracy;
          if (snap.isReducedAccuracy) {
            _hasGpsCapability = false;
            _gpsWarningText = FarmerLabels.gpsSignal(
              null,
              isReducedAccuracy: true,
            ).hint;
          } else if (est != null && est.accuracyM > 25.0) {
            _accuracyM = est.accuracyM;
            _gpsWarningText = FarmerLabels.gpsSignal(est.accuracyM).hint;
          } else {
            _gpsWarningText = null;
            if (latestAcc != null && latestAcc.isFinite && latestAcc > 0) {
              _accuracyM = latestAcc;
            }
          }

          if (est != null && est.accuracyM <= 25.0) {
            _pinCenter = LatLng(est.lat, est.lon);
            _gpsAnchorCenter = _pinCenter;
            _accuracyM = est.accuracyM;
            _hasGpsPosition = true;
            _isManuallyMoved = false;
            try {
              _mapController.move(_pinCenter, 19.5);
            } catch (_) {}
          }
        });
        if (snap.highPrecisionCount >= 25) {
          _autoStopTimer?.cancel();
          unawaited(_gpsCollector.stop());
          if (mounted) {
            setState(() {
              _isCollectingGps = false;
              _gpsStatusText = 'Đã dò xong vị trí tại chỗ bạn đứng.';
            });
          }
        }
      },
    );

    if (!mounted) return;
    if (!ok) {
      final reduced = _gpsCollector.isReducedAccuracy;
      final signal = FarmerLabels.gpsSignal(
        null,
        isReducedAccuracy: reduced,
        hasGpsCapability: false,
      );
      setState(() {
        _isCollectingGps = false;
        _hasGpsCapability = false;
        _isReducedAccuracy = reduced;
        _gpsStatusText = null;
        _gpsWarningText = signal.hint;
      });
      return;
    }

    _autoStopTimer?.cancel();
    _autoStopTimer = Timer(const Duration(seconds: 38), () {
      if (_isCollectingGps && mounted) {
        unawaited(_gpsCollector.stop());
        setState(() {
          _isCollectingGps = false;
          _gpsStatusText = _hasGpsPosition
              ? 'Đã dò xong vị trí tại chỗ bạn đứng.'
              : null;
        });
      }
    });
  }

  LatLng? _centroidOfPolygons(List<List<LatLng>> polygons) {
    for (final poly in polygons) {
      if (poly.isEmpty) continue;
      double sumLat = 0;
      double sumLon = 0;
      for (final p in poly) {
        sumLat += p.latitude;
        sumLon += p.longitude;
      }
      return LatLng(sumLat / poly.length, sumLon / poly.length);
    }
    return null;
  }

  Future<void> _submit({required bool asManualPin}) async {
    if (_isSaving) return;
    setState(() {
      _isSaving = true;
      _isCollectingGps = false;
      _errorText = null;
    });
    _autoStopTimer?.cancel();
    await _gpsCollector.stop();

    final label = _labelCtrl.text.trim();
    if (widget.offlineMode) {
      final result = OfflinePinResult(
        lat: _pinCenter.latitude,
        lon: _pinCenter.longitude,
        accuracyM: asManualPin ? null : _accuracyM,
        coordSource: asManualPin ? 'manual_pin' : 'gps_filtered',
        pointLabel: label.isEmpty ? null : label,
      );
      if (mounted) {
        Navigator.of(context).pop(result);
      }
      return;
    }

    try {
      final updated = await ApiService.patchBatchLocation(
        batchId: widget.batchId!,
        locationStatus: 'CONFIRMED',
        lat: _pinCenter.latitude,
        lon: _pinCenter.longitude,
        accuracyM: asManualPin ? null : _accuracyM,
        coordSource: asManualPin ? 'manual_pin' : 'gps_filtered',
        zoneId: widget.zoneId,
        pointLabel: label.isEmpty ? null : label,
      );
      if (mounted) {
        Navigator.of(context).pop(updated);
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _isSaving = false;
          _errorText = ApiService.friendlyErrorMessage(e);
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final bool isMidAccuracyWarning = !_isManuallyMoved &&
        _accuracyM != null &&
        _accuracyM! > 15.0 &&
        _accuracyM! <= 25.0;
    final bool canConfirmGps = !_isManuallyMoved &&
        _hasGpsPosition &&
        _accuracyM != null &&
        _accuracyM! <= 25.0;

    final bool showSignalBadge = !_isManuallyMoved &&
        (_accuracyM != null ||
            _isCollectingGps ||
            !_hasGpsCapability ||
            _isReducedAccuracy);
    final GpsSignalInfo gpsInfo = FarmerLabels.gpsSignal(
      _accuracyM,
      isReducedAccuracy: _isReducedAccuracy,
      hasGpsCapability: _hasGpsCapability,
    );
    final StatusPalette gpsPalette = StatusPalette.of(gpsInfo.tone);

    return Padding(
      padding: EdgeInsets.fromLTRB(
        16,
        12,
        16,
        MediaQuery.of(context).viewInsets.bottom + 18,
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
                    Icons.location_on_rounded,
                    color: AppColors.dangerDot,
                    size: 24,
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    widget.title,
                    style: const TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              _isManuallyMoved
                  ? 'Đã kéo chấm đỏ tới chỗ mới. Bấm «Đúng chỗ, lưu lại» để lưu.'
                  : FarmerLabels.pinSheetHint,
              style: const TextStyle(
                fontSize: 15,
                height: 1.35,
                color: AppColors.inkSecondary,
              ),
            ),
            if (showSignalBadge) ...[
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 8,
                ),
                decoration: BoxDecoration(
                  color: gpsPalette.bg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: gpsPalette.border),
                ),
                child: Row(
                  children: [
                    if (_isCollectingGps)
                      const SizedBox(
                        width: 16,
                        height: 16,
                        child: CircularProgressIndicator(
                          strokeWidth: 2,
                          color: AppColors.botanical,
                        ),
                      )
                    else
                      Icon(
                        _signalIcon(gpsInfo.tone),
                        size: 18,
                        color: gpsPalette.dot,
                      ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        _isCollectingGps && _gpsStatusText != null
                            ? _gpsStatusText!
                            : gpsInfo.label,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w600,
                          color: gpsPalette.ink,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ],
            if (!_isCollectingGps &&
                _gpsStatusText != null &&
                !showSignalBadge) ...[
              const SizedBox(height: 8),
              Text(
                _gpsStatusText!,
                style: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                  color: AppColors.optimalInk,
                ),
              ),
            ],
            if (isMidAccuracyWarning) ...[
              const SizedBox(height: 10),
              Container(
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
                        FarmerLabels.midAccuracySheetWarning,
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
            if (_gpsWarningText != null) ...[
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: AppColors.dangerBg,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.dangerBorder),
                ),
                child: Text(
                  _gpsWarningText!,
                  style: const TextStyle(
                    fontSize: 15,
                    height: 1.35,
                    fontWeight: FontWeight.w500,
                    color: AppColors.dangerInk,
                  ),
                ),
              ),
            ],
            const SizedBox(height: 12),
            SizedBox(
              height: 220,
              child: ClipRRect(
                borderRadius: BorderRadius.circular(14),
                child: Stack(
                  children: [
                    if (widget.offlineMode)
                      const Positioned.fill(
                        child: CustomPaint(
                          painter: _OfflineGridBackdropPainter(),
                        ),
                      ),
                    FlutterMap(
                      mapController: _mapController,
                      options: MapOptions(
                        backgroundColor: widget.offlineMode
                            ? Colors.transparent
                            : const Color(0xFFE0E0E0),
                        initialCenter: _pinCenter,
                        initialZoom: 19.0,
                        minZoom: 5.0,
                        maxZoom: 22.0,
                        onPositionChanged: (camera, hasGesture) {
                          final zoomChanged =
                              (camera.zoom - _currentZoom).abs() > 0.12;
                          if (hasGesture) {
                            setState(() {
                              _pinCenter = camera.center;
                              _currentZoom = camera.zoom;
                              _isManuallyMoved = true;
                            });
                          } else if (zoomChanged) {
                            setState(() {
                              _currentZoom = camera.zoom;
                            });
                          }
                        },
                      ),
                      children: [
                        if (widget.offlineMode &&
                            _offlineCachedTileProvider != null)
                          TileLayer(
                            urlTemplate: _esriSatelliteUrl,
                            userAgentPackageName: _userAgent,
                            tileProvider: _offlineCachedTileProvider,
                            maxNativeZoom: 17,
                            maxZoom: 22,
                          )
                        else if (!widget.offlineMode && widget.enableTileLayer)
                          TileLayer(
                            urlTemplate: _esriSatelliteUrl,
                            userAgentPackageName: _userAgent,
                            maxNativeZoom: 17,
                            maxZoom: 22,
                          ),
                        if (widget.cachedZonePolygons.isNotEmpty)
                          PolygonLayer(
                            polygons: widget.cachedZonePolygons
                                .where((pts) => pts.length >= 3)
                                .map(
                                  (pts) => Polygon(
                                    points: pts,
                                    color: AppColors.botanical
                                        .withValues(alpha: 0.14),
                                    borderColor: AppColors.botanical,
                                    borderStrokeWidth: 2.0,
                                  ),
                                )
                                .toList(),
                          ),
                        if (widget.existingPoints.isNotEmpty)
                          MarkerLayer(
                            markers: [
                              for (int i = 0; i < widget.existingPoints.length; i++)
                                Marker(
                                  point: widget.existingPoints[i].point,
                                  width: 68,
                                  height: 36,
                                  child: Column(
                                    mainAxisSize: MainAxisSize.min,
                                    children: [
                                      Container(
                                        width: 12,
                                        height: 12,
                                        decoration: BoxDecoration(
                                          color: widget.existingPoints[i].isPending
                                              ? AppColors.warningDot
                                              : AppColors.botanical,
                                          shape: BoxShape.circle,
                                          border: Border.all(
                                            color: Colors.white,
                                            width: 2,
                                          ),
                                        ),
                                      ),
                                      const SizedBox(height: 1),
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                          horizontal: 4,
                                          vertical: 1,
                                        ),
                                        decoration: BoxDecoration(
                                          color: AppColors.surface
                                              .withValues(alpha: 0.88),
                                          borderRadius: BorderRadius.circular(4),
                                          border: Border.all(
                                            color: AppColors.border,
                                          ),
                                        ),
                                        child: Text(
                                          (widget.existingPoints[i].label ?? '')
                                                  .trim()
                                                  .isNotEmpty
                                              ? widget.existingPoints[i].label!.trim()
                                              : '#${i + 1}',
                                          maxLines: 1,
                                          overflow: TextOverflow.ellipsis,
                                          style: const TextStyle(
                                            fontSize: 9.5,
                                            fontWeight: FontWeight.w700,
                                            color: AppColors.inkPrimary,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                            ],
                          ),
                        if (_gpsAnchorCenter != null &&
                            _accuracyM != null &&
                            _accuracyM! > 0)
                          CircleLayer(
                            circles: [
                              CircleMarker(
                                point: _gpsAnchorCenter!,
                                radius: _accuracyM!,
                                useRadiusInMeter: true,
                                color: AppColors.water.withValues(alpha: 0.16),
                                borderColor:
                                    AppColors.water.withValues(alpha: 0.7),
                                borderStrokeWidth: 1.5,
                              ),
                            ],
                          ),
                      ],
                    ),
                    if (widget.offlineMode)
                      Positioned(
                        top: 8,
                        left: 8,
                        child: Container(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 8,
                            vertical: 4,
                          ),
                          decoration: BoxDecoration(
                            color: AppColors.surface.withValues(alpha: 0.92),
                            borderRadius: BorderRadius.circular(8),
                            border: Border.all(color: AppColors.border),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              const Icon(
                                Icons.grid_4x4_rounded,
                                size: 14,
                                color: AppColors.botanical,
                              ),
                              const SizedBox(width: 4),
                              Text(
                                widget.existingPoints.isNotEmpty
                                    ? 'Ngoại tuyến · ${widget.existingPoints.length} điểm đã đo'
                                    : 'Lưới tọa độ ngoại tuyến',
                                style: const TextStyle(
                                  fontSize: 11.5,
                                  fontWeight: FontWeight.w600,
                                  color: AppColors.inkPrimary,
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    Positioned(
                      bottom: 8,
                      left: 8,
                      child: Builder(
                        builder: (_) {
                          final scale = computeMapScaleBar(
                            latitude: _pinCenter.latitude,
                            zoom: _currentZoom,
                          );
                          return IgnorePointer(
                            child: Container(
                              padding: const EdgeInsets.symmetric(
                                horizontal: 7,
                                vertical: 4,
                              ),
                              decoration: BoxDecoration(
                                color: AppColors.surface.withValues(alpha: 0.9),
                                borderRadius: BorderRadius.circular(6),
                                border: Border.all(color: AppColors.border),
                              ),
                              child: Column(
                                mainAxisSize: MainAxisSize.min,
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    scale.label,
                                    style: const TextStyle(
                                      fontSize: 10.5,
                                      fontWeight: FontWeight.w700,
                                      color: AppColors.inkPrimary,
                                      fontFeatures: AppTheme.tabularFigures,
                                    ),
                                  ),
                                  const SizedBox(height: 2),
                                  Container(
                                    width: scale.barWidthPx,
                                    height: 4,
                                    decoration: BoxDecoration(
                                      color: AppColors.botanical,
                                      borderRadius: BorderRadius.circular(2),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                      ),
                    ),
                    IgnorePointer(
                      child: Center(
                        child: Container(
                          width: 26,
                          height: 26,
                          decoration: BoxDecoration(
                            color: AppColors.dangerDot,
                            shape: BoxShape.circle,
                            border: Border.all(
                              color: Colors.white,
                              width: 3.5,
                            ),
                            boxShadow: const [
                              BoxShadow(
                                color: Colors.black54,
                                blurRadius: 8,
                                offset: Offset(0, 2),
                              ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 12),
            if (_errorText != null) ...[
              Text(
                _errorText!,
                style: const TextStyle(
                  fontSize: 15,
                  color: AppColors.dangerInk,
                ),
              ),
              const SizedBox(height: 10),
            ],
            ElevatedButton.icon(
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.botanical,
                foregroundColor: Colors.white,
                minimumSize: const Size(double.infinity, 52),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(14),
                ),
                textStyle: const TextStyle(
                  fontSize: 17,
                  fontWeight: FontWeight.w700,
                ),
              ),
              onPressed: _isSaving
                  ? null
                  : () =>
                      _submit(asManualPin: _isManuallyMoved || !canConfirmGps),
              icon: _isSaving
                  ? const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: Colors.white,
                      ),
                    )
                  : const Icon(Icons.check_circle_rounded, size: 22),
              label: const Text(FarmerLabels.pinConfirmCta),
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
              onPressed: _isSaving ? null : _toggleLiveGps,
              icon: Icon(
                _isCollectingGps
                    ? Icons.stop_rounded
                    : Icons.my_location_rounded,
                size: 20,
              ),
              label: Text(
                _isCollectingGps ? 'Dừng dò vị trí' : 'Lấy chỗ đang đứng',
              ),
            ),
            const SizedBox(height: 6),
            if (!_showOptionalNote)
              TextButton.icon(
                key: const Key('pin-toggle-note-btn'),
                onPressed: _isSaving
                    ? null
                    : () => setState(() => _showOptionalNote = true),
                icon: const Icon(Icons.add_rounded, size: 18),
                label: const Text('Thêm ghi chú ngắn (không bắt buộc)'),
              )
            else ...[
              const SizedBox(height: 6),
              TextField(
                key: const Key('pin-optional-note-field'),
                controller: _labelCtrl,
                maxLength: 60,
                style: const TextStyle(
                  fontSize: 15,
                  color: AppColors.inkPrimary,
                ),
                decoration: const InputDecoration(
                  labelText: 'Ghi chú điểm đo (không bắt buộc)',
                  hintText: 'Ví dụ: Gốc gần bờ mương',
                  labelStyle: TextStyle(
                    fontSize: 14.5,
                    color: AppColors.inkSecondary,
                  ),
                  hintStyle: TextStyle(
                    fontSize: 14.5,
                    color: AppColors.inkMuted,
                  ),
                  counterText: '',
                  contentPadding: EdgeInsets.symmetric(
                    horizontal: 12,
                    vertical: 12,
                  ),
                ),
              ),
            ],
            const SizedBox(height: 6),
            TextButton(
              style: TextButton.styleFrom(
                minimumSize: const Size(double.infinity, 48),
                foregroundColor: AppColors.inkSecondary,
                textStyle: const TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w600,
                ),
              ),
              onPressed:
                  _isSaving ? null : () => Navigator.of(context).pop(null),
              child: const Text(FarmerLabels.pinDeferCta),
            ),
          ],
        ),
      ),
    );
  }
}

class _OfflineGridBackdropPainter extends CustomPainter {
  const _OfflineGridBackdropPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final bgPaint = Paint()..color = AppColors.subtle;
    canvas.drawRect(Offset.zero & size, bgPaint);

    final minorPaint = Paint()
      ..color = AppColors.border
      ..strokeWidth = 1.0;
    final majorPaint = Paint()
      ..color = AppColors.borderStrong.withValues(alpha: 0.75)
      ..strokeWidth = 1.2;

    const double step = 28.0;
    int col = 0;
    for (double x = 0; x <= size.width; x += step) {
      canvas.drawLine(
        Offset(x, 0),
        Offset(x, size.height),
        col % 4 == 0 ? majorPaint : minorPaint,
      );
      col++;
    }
    int row = 0;
    for (double y = 0; y <= size.height; y += step) {
      canvas.drawLine(
        Offset(0, y),
        Offset(size.width, y),
        row % 4 == 0 ? majorPaint : minorPaint,
      );
      row++;
    }
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}
