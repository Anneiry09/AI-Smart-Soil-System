import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';
import '../models/survey_map.dart';
import '../services/api_service.dart';
import '../services/gps_session_collector.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';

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
}) {
  return showModalBottomSheet<SoilBatchItem>(
    context: context,
    isScrollControlled: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => _PinConfirmationSheetBody(
      batchId: batchId,
      title: title.trim().isEmpty ? FarmerLabels.pinSheetTitle : title,
      initialLat: initialLat,
      initialLon: initialLon,
      initialAccuracyM: initialAccuracyM,
      initialCoordSource: initialCoordSource,
      initialPointLabel: initialPointLabel,
      zoneId: zoneId,
      startLiveGps: startLiveGps,
      enableTileLayer: enableTileLayer,
    ),
  );
}

class _PinConfirmationSheetBody extends StatefulWidget {
  final int batchId;
  final String title;
  final double? initialLat;
  final double? initialLon;
  final double? initialAccuracyM;
  final String? initialCoordSource;
  final String? initialPointLabel;
  final int? zoneId;
  final bool startLiveGps;
  final bool enableTileLayer;

  const _PinConfirmationSheetBody({
    required this.batchId,
    required this.title,
    this.initialLat,
    this.initialLon,
    this.initialAccuracyM,
    this.initialCoordSource,
    this.initialPointLabel,
    this.zoneId,
    this.startLiveGps = false,
    this.enableTileLayer = true,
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
  LatLng? _gpsAnchorCenter;
  double? _accuracyM;
  bool _hasGpsPosition = false;
  bool _hasGpsCapability = true;
  bool _isReducedAccuracy = false;
  bool _isManuallyMoved = false;
  bool _isCollectingGps = false;
  bool _isSaving = false;
  String? _gpsStatusText;
  String? _gpsWarningText;
  String? _errorText;
  Timer? _autoStopTimer;

  @override
  void initState() {
    super.initState();
    _labelCtrl = TextEditingController(text: widget.initialPointLabel ?? '');
    if (widget.initialLat != null && widget.initialLon != null) {
      _pinCenter = LatLng(widget.initialLat!, widget.initialLon!);
      _gpsAnchorCenter = _pinCenter;
      _accuracyM = widget.initialAccuracyM;
      _hasGpsPosition = widget.initialCoordSource != 'manual_pin' &&
          widget.initialAccuracyM != null &&
          widget.initialAccuracyM! <= 25.0;
    } else {
      _pinCenter = const LatLng(10.8231, 106.6297);
      _isManuallyMoved = !widget.startLiveGps;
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

  Future<void> _submit({required bool asManualPin}) async {
    if (_isSaving) return;
    setState(() {
      _isSaving = true;
      _isCollectingGps = false;
      _errorText = null;
    });
    _autoStopTimer?.cancel();
    await _gpsCollector.stop();

    try {
      final label = _labelCtrl.text.trim();
      final updated = await ApiService.patchBatchLocation(
        batchId: widget.batchId,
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
          _errorText = e.toString().replaceAll('Exception: ', '');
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
                    FlutterMap(
                      mapController: _mapController,
                      options: MapOptions(
                        initialCenter: _pinCenter,
                        initialZoom: 19.0,
                        minZoom: 5.0,
                        maxZoom: 22.0,
                        onPositionChanged: (camera, hasGesture) {
                          if (hasGesture) {
                            setState(() {
                              _pinCenter = camera.center;
                              _isManuallyMoved = true;
                            });
                          }
                        },
                      ),
                      children: [
                        if (widget.enableTileLayer)
                          TileLayer(
                            urlTemplate: _esriSatelliteUrl,
                            userAgentPackageName: _userAgent,
                            maxNativeZoom: 17,
                            maxZoom: 22,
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
            TextField(
              controller: _labelCtrl,
              maxLength: 60,
              style: const TextStyle(
                fontSize: 15,
                color: AppColors.inkPrimary,
              ),
              decoration: const InputDecoration(
                labelText: 'Tên điểm đo (không bắt buộc)',
                hintText: 'Ví dụ: Gốc sầu riêng số 3',
                labelStyle: TextStyle(
                  fontSize: 15,
                  color: AppColors.inkSecondary,
                ),
                hintStyle: TextStyle(
                  fontSize: 15,
                  color: AppColors.inkMuted,
                ),
                counterText: '',
                contentPadding: EdgeInsets.symmetric(
                  horizontal: 12,
                  vertical: 14,
                ),
              ),
            ),
            if (_errorText != null) ...[
              const SizedBox(height: 8),
              Text(
                _errorText!,
                style: const TextStyle(
                  fontSize: 15,
                  color: AppColors.dangerInk,
                ),
              ),
            ],
            const SizedBox(height: 14),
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
