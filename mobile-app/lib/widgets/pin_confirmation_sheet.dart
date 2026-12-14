import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:latlong2/latlong.dart';
import '../models/survey_map.dart';
import '../services/api_service.dart';
import '../services/gps_session_collector.dart';
import '../theme/app_theme.dart';

/// Bottom sheet xác nhận ghim GPS hoặc kéo chỉnh vị trí thủ công trên ảnh vệ tinh.
Future<SoilBatchItem?> showPinConfirmationSheet(
  BuildContext context, {
  required int batchId,
  required String title,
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
      title: title,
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
  State<_PinConfirmationSheetBody> createState() => _PinConfirmationSheetBodyState();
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

  Future<void> _toggleLiveGps() async {
    if (_isCollectingGps) {
      _autoStopTimer?.cancel();
      await _gpsCollector.stop();
      if (mounted) setState(() => _isCollectingGps = false);
      return;
    }

    setState(() {
      _isCollectingGps = true;
      _gpsWarningText = null;
      _gpsStatusText = 'Đang thu cụm GNSS...';
      _errorText = null;
    });

    final ok = await _gpsCollector.start(
      requestPermission: true,
      onUpdate: (snap) {
        if (!mounted) return;
        setState(() {
          _gpsStatusText = snap.formattedStatus;
          _gpsWarningText = snap.warning ??
              (snap.estimate?.lowConfidence == true
                  ? 'Tín hiệu yếu (tán cây rậm / ít vệ tinh) — cân nhắc kéo ghim chỉnh tay.'
                  : null);
          final est = snap.estimate;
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
              _gpsStatusText = 'Đã khóa cụm GPS (${snap.formattedStatus})';
            });
          }
        }
      },
    );

    if (!mounted) return;
    if (!ok) {
      setState(() {
        _isCollectingGps = false;
        _gpsWarningText = _gpsCollector.snapshot.warning;
      });
      return;
    }

    _autoStopTimer?.cancel();
    _autoStopTimer = Timer(const Duration(seconds: 38), () {
      if (_isCollectingGps && mounted) {
        unawaited(_gpsCollector.stop());
        setState(() => _isCollectingGps = false);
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
    final bool canConfirmGps =
        !_isManuallyMoved && _hasGpsPosition && _accuracyM != null && _accuracyM! <= 25.0;

    return Padding(
      padding: EdgeInsets.fromLTRB(
        16,
        12,
        16,
        MediaQuery.of(context).viewInsets.bottom + 16,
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
                const Icon(Icons.pin_drop_rounded, color: AppColors.botanical, size: 22),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    widget.title,
                    style: const TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                ),
                if (_accuracyM != null && !_isManuallyMoved)
                  StatusPill(
                    label: '±${_accuracyM!.toStringAsFixed(1)} m',
                    tone: _accuracyM! <= 8.0
                        ? StatusTone.optimal
                        : (_accuracyM! <= 15.0 ? StatusTone.warning : StatusTone.danger),
                  ),
              ],
            ),
            const SizedBox(height: 6),
            Text(
              _isManuallyMoved
                  ? 'Đang dùng vị trí kéo tay (manual_pin) — bấm Lưu vị trí đã chỉnh.'
                  : 'Kéo ảnh vệ tinh nếu muốn đặt lại ghim chính xác tại hố đo.',
              style: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
            ),
            if (isMidAccuracyWarning) ...[
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppColors.warningBg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.warningBorder),
                ),
                child: const Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Icon(Icons.warning_amber_rounded, color: AppColors.warningDot, size: 18),
                    SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'Sai số GPS 15–25 m: điểm sẽ hiển thị mờ và không tính vào diện tích vùng khảo sát, hãy kéo ghim chỉnh tay để đưa vào bản đồ',
                        style: TextStyle(
                          fontSize: 12,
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
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppColors.dangerBg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.dangerBorder),
                ),
                child: Text(
                  _gpsWarningText!,
                  style: const TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w500,
                    color: AppColors.dangerInk,
                  ),
                ),
              ),
            ],
            if (_gpsStatusText != null) ...[
              const SizedBox(height: 6),
              Row(
                children: [
                  if (_isCollectingGps)
                    const SizedBox(
                      width: 14,
                      height: 14,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: AppColors.botanical,
                      ),
                    )
                  else
                    const Icon(Icons.satellite_alt_rounded, size: 15, color: AppColors.botanical),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      _gpsStatusText!,
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkPrimary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                  ),
                ],
              ),
            ],
            const SizedBox(height: 10),
            SizedBox(
              height: 230,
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
                                borderColor: AppColors.water.withValues(alpha: 0.7),
                                borderStrokeWidth: 1.5,
                              ),
                            ],
                          ),
                      ],
                    ),
                    IgnorePointer(
                      child: Center(
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: AppColors.surface.withValues(alpha: 0.92),
                                borderRadius: BorderRadius.circular(999),
                                border: Border.all(color: AppColors.borderStrong),
                              ),
                              child: Text(
                                '${_pinCenter.latitude.toStringAsFixed(6)}, ${_pinCenter.longitude.toStringAsFixed(6)}',
                                style: const TextStyle(
                                  fontSize: 11,
                                  fontWeight: FontWeight.w600,
                                  color: AppColors.inkPrimary,
                                  fontFeatures: AppTheme.tabularFigures,
                                ),
                              ),
                            ),
                            Icon(
                              Icons.location_pin,
                              size: 38,
                              color: _isManuallyMoved
                                  ? AppColors.botanical
                                  : AppColors.warningDot,
                              shadows: const [Shadow(color: Colors.black54, blurRadius: 4)],
                            ),
                            const SizedBox(height: 18),
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _labelCtrl,
              maxLength: 60,
              decoration: const InputDecoration(
                labelText: 'Nhãn điểm đo (tùy chọn)',
                hintText: 'Ví dụ: Gốc sầu riêng #3',
                counterText: '',
              ),
            ),
            if (_errorText != null) ...[
              const SizedBox(height: 8),
              Text(
                _errorText!,
                style: const TextStyle(fontSize: 12, color: AppColors.dangerInk),
              ),
            ],
            const SizedBox(height: 12),
            Row(
              children: [
                OutlinedButton.icon(
                  onPressed: _isSaving ? null : _toggleLiveGps,
                  icon: Icon(
                    _isCollectingGps ? Icons.stop_rounded : Icons.my_location_rounded,
                    size: 17,
                  ),
                  label: Text(_isCollectingGps ? 'Dừng GPS' : 'Thu GPS'),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: ElevatedButton.icon(
                    onPressed: _isSaving
                        ? null
                        : () => _submit(asManualPin: _isManuallyMoved || !canConfirmGps),
                    icon: _isSaving
                        ? const SizedBox(
                            width: 16,
                            height: 16,
                            child: CircularProgressIndicator(strokeWidth: 2, color: Colors.white),
                          )
                        : Icon(
                            _isManuallyMoved || !canConfirmGps
                                ? Icons.push_pin_rounded
                                : Icons.check_circle_outline_rounded,
                            size: 18,
                          ),
                    label: Text(
                      _isManuallyMoved || !canConfirmGps
                          ? 'Lưu vị trí đã chỉnh'
                          : 'Xác nhận GPS',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 6),
            TextButton(
              onPressed: _isSaving ? null : () => Navigator.of(context).pop(null),
              child: const Text('Để sau (giữ ở mục Chờ gắn vị trí)'),
            ),
          ],
        ),
      ),
    );
  }
}
