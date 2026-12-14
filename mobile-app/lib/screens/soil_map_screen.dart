import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';
import '../models/device_control.dart';
import '../models/survey_map.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../services/gps_session_collector.dart';
import '../theme/app_theme.dart';
import '../widgets/pin_confirmation_sheet.dart';

class _MetricSpec {
  final String key;
  final String label;
  final String unit;
  final String goodRangeText;
  final String warnRangeText;
  final String dangerRangeText;

  const _MetricSpec({
    required this.key,
    required this.label,
    required this.unit,
    required this.goodRangeText,
    required this.warnRangeText,
    required this.dangerRangeText,
  });
}

class SoilMapScreen extends StatefulWidget {
  final String deviceId;
  final bool embeddedInTab;
  final bool autoLoadOnInit;
  final bool enableTileLayer;
  final int refreshToken;
  final int? selectedZoneId;
  final ValueChanged<int?>? onZoneChanged;

  const SoilMapScreen({
    super.key,
    this.deviceId = 'ESP32_SOIL_01',
    this.embeddedInTab = false,
    this.autoLoadOnInit = true,
    this.enableTileLayer = true,
    this.refreshToken = 0,
    this.selectedZoneId,
    this.onZoneChanged,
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

  static const List<_MetricSpec> _metricSpecs = [
    _MetricSpec(
      key: 'moisture',
      label: 'Độ ẩm',
      unit: '%',
      goodRangeText: '40–75%',
      warnRangeText: '25–40 / 75–85',
      dangerRangeText: '<25 / >85',
    ),
    _MetricSpec(
      key: 'ph',
      label: 'pH',
      unit: '',
      goodRangeText: '5.5–7.2',
      warnRangeText: '5.0–5.5 / 7.2–7.8',
      dangerRangeText: '<5.0 / >7.8',
    ),
    _MetricSpec(
      key: 'ec',
      label: 'EC',
      unit: 'µS/cm',
      goodRangeText: '400–1500',
      warnRangeText: '200–400 / 1500–2200',
      dangerRangeText: '<200 / >2200',
    ),
    _MetricSpec(
      key: 'nitrogen',
      label: 'N',
      unit: 'mg/kg',
      goodRangeText: '40–120',
      warnRangeText: '20–40 / 120–180',
      dangerRangeText: '<20 / >180',
    ),
    _MetricSpec(
      key: 'phosphorus',
      label: 'P',
      unit: 'mg/kg',
      goodRangeText: '20–80',
      warnRangeText: '10–20 / 80–120',
      dangerRangeText: '<10 / >120',
    ),
    _MetricSpec(
      key: 'potassium',
      label: 'K',
      unit: 'mg/kg',
      goodRangeText: '60–180',
      warnRangeText: '30–60 / 180–260',
      dangerRangeText: '<30 / >260',
    ),
    _MetricSpec(
      key: 'temperature',
      label: 'Nhiệt độ',
      unit: '°C',
      goodRangeText: '20–32°C',
      warnRangeText: '15–20 / 32–36',
      dangerRangeText: '<15 / >36',
    ),
  ];

  final MapController _mapController = MapController();
  final GpsSessionCollector _gpsCollector = GpsSessionCollector();
  final TextEditingController _labelController = TextEditingController();

  bool _isSatellite = true;
  bool _showUnlocatedView = false;
  bool _showGeometryControls = false;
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
  int? _selectedBatchId;
  DeviceControlState? _esp32Control;

  Timer? _batchPollTimer;
  Timer? _gpsDraftTimer;
  bool _isBatchPolling = false;
  bool _isLoadingMap = false;
  bool _isSubmitting = false;

  LatLng _pinCenter = const LatLng(10.8231, 106.6297);
  bool _isPinManuallyRefined = false;

  bool _isSamplingGps = false;
  FilteredGpsEstimate? _gpsEstimate;
  FilteredGpsEstimate? _lastSavedDraft;
  String _gpsStatusText = 'Bấm Định vị GPS hoặc kéo bản đồ để đặt ghim.';

  _MetricSpec get _currentMetricSpec => _metricSpecs.firstWhere(
        (m) => m.key == _selectedMetric,
        orElse: () => _metricSpecs.first,
      );

  @override
  void initState() {
    super.initState();
    _selectedZoneId = widget.selectedZoneId;
    if (widget.autoLoadOnInit) {
      _loadZonesAndMap();
    }
  }

  @override
  void didUpdateWidget(covariant SoilMapScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    final zoneChangedFromParent =
        widget.selectedZoneId != oldWidget.selectedZoneId &&
            widget.selectedZoneId != _selectedZoneId;
    if (zoneChangedFromParent) {
      _selectedZoneId = widget.selectedZoneId;
    }
    if (widget.refreshToken != oldWidget.refreshToken) {
      _loadZonesAndMap();
    } else if (zoneChangedFromParent && _zones.isNotEmpty) {
      _refreshSurveyAndBatches();
    }
  }

  @override
  void dispose() {
    _batchPollTimer?.cancel();
    _batchPollTimer = null;
    _gpsDraftTimer?.cancel();
    _gpsDraftTimer = null;
    _gpsCollector.dispose();
    _labelController.dispose();
    super.dispose();
  }

  Future<void> _stopGpsCollector({bool updateUi = true}) async {
    _gpsDraftTimer?.cancel();
    _gpsDraftTimer = null;
    await _gpsCollector.stop();
    if (updateUi && mounted) {
      setState(() => _isSamplingGps = false);
    } else {
      _isSamplingGps = false;
    }
  }

  Future<void> _loadZonesAndMap() async {
    if (!mounted) return;
    setState(() => _isLoadingMap = true);
    try {
      final zones = await ApiService.fetchAllZones();
      int? zoneId = _selectedZoneId;
      if (zoneId != null && !zones.any((z) => z.id == zoneId)) {
        zoneId = zones.isNotEmpty ? zones.first.id : null;
      }

      if (mounted) {
        setState(() {
          _zones = zones;
          _selectedZoneId = zoneId;
        });
      }
      await _refreshSurveyAndBatches(recenterIfAvailable: true);
    } catch (e) {
      if (mounted) {
        setState(() => _isLoadingMap = false);
        _showSnack(
          'Lỗi tải bản đồ: ${e.toString().replaceAll('Exception: ', '')}',
          isError: true,
        );
      }
    }
  }

  Future<void> _refreshSurveyAndBatches({bool recenterIfAvailable = false}) async {
    if (!mounted) return;
    setState(() => _isLoadingMap = true);
    try {
      final results = await Future.wait<dynamic>([
        ApiService.fetchSurveyArea(
          zoneId: _selectedZoneId,
          deviceId: widget.deviceId,
          bufferM: _bufferM,
          useConcave: _useConcave,
          excludeOutliers: _excludeOutliers,
          metric: _selectedMetric,
        ),
        ApiService.fetchUnlocatedBatches(
          deviceId: widget.deviceId,
          zoneId: _selectedZoneId,
          limit: 50,
        ).catchError((_) => <SoilBatchItem>[]),
        ApiService.fetchDeviceControl(deviceId: widget.deviceId)
            .then<DeviceControlState?>((v) => v)
            .catchError((_) => _esp32Control),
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
        _surveyArea = survey;
        _unlocatedBatches = unlocated;
        if (_selectedBatchId == null || !unlocated.any((b) => b.id == _selectedBatchId)) {
          _selectedBatchId = unlocated.isNotEmpty ? unlocated.first.id : null;
        }
        if (ctrl != null) {
          _esp32Control = ctrl;
        }
        _zoneSummary = _selectedZoneId == null ? null : summary;
        if (survey.sampleCount < 8 && _useConcave) {
          _useConcave = false;
        }
        if (recenterIfAvailable && survey.points.isNotEmpty) {
          final first = survey.points.first;
          _pinCenter = LatLng(first.lat, first.lon);
          moveTarget = _pinCenter;
        }
        _isLoadingMap = false;
      });

      if (moveTarget != null) {
        try {
          _mapController.move(moveTarget!, 18.5);
        } catch (_) {}
      }
    } catch (e) {
      if (mounted) {
        setState(() => _isLoadingMap = false);
        _showSnack(
          'Lỗi tải vùng khảo sát: ${e.toString().replaceAll('Exception: ', '')}',
          isError: true,
        );
      }
    }
  }

  Future<void> _triggerQuickBatchMeasure() async {
    if (_isSubmitting) return;
    setState(() => _isSubmitting = true);
    try {
      final cap = await _gpsCollector.checkGpsCapability(requestPermission: true);
      final next = await ApiService.sendDeviceControl(
        deviceId: widget.deviceId,
        action: 'start_batch',
        targetSampleCount: 10,
        zoneId: _selectedZoneId,
        clientHasGps: cap.hasPreciseGps,
      );
      if (!mounted) return;
      setState(() => _esp32Control = next);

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
            deviceId: widget.deviceId,
            controlEpoch: activeEpoch,
            lat: est.lat,
            lon: est.lon,
            accuracyM: est.accuracyM,
            zoneId: _selectedZoneId,
          );
          activeBatchId ??= b.id;
          draftSent = true;
          if (_lastSavedDraft == null || est.accuracyM < _lastSavedDraft!.accuracyM) {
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
        setState(() {
          _isSamplingGps = true;
          _gpsEstimate = null;
          _gpsStatusText = 'Đang thu cụm GNSS song song khi đo lô...';
        });
        final started = await _gpsCollector.start(
          requestPermission: false,
          onUpdate: (snap) {
            if (!mounted) return;
            setState(() {
              _gpsEstimate = snap.estimate;
              _gpsStatusText = snap.formattedStatus;
              if (snap.estimate != null) {
                _pinCenter = LatLng(snap.estimate!.lat, snap.estimate!.lon);
                _isPinManuallyRefined = false;
              }
            });
            final est = snap.estimate;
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
          _showSnack('Đã bật đo 1 lô 10 mẫu (~45s) và lọc cụm GPS song song!');
        } else {
          setState(() {
            _isSamplingGps = false;
            _gpsStatusText =
                _gpsCollector.snapshot.warning ?? 'Không thể kích hoạt GPS chính xác.';
          });
          _showSnack(_gpsStatusText, isError: true);
        }
      } else {
        _showSnack(
          cap.warning ?? 'Chưa có GPS chính xác — vẫn bật đo 1 lô, sẽ nằm ở Chờ gắn vị trí.',
        );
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
          await _stopGpsCollector();
          _showSnack('Quá thời gian chờ lô 10 mẫu — kiểm tra kết nối ESP32', isError: true);
          return;
        }
        _isBatchPolling = true;
        try {
          final ctrl = await ApiService.fetchDeviceControl(deviceId: widget.deviceId);
          if (!mounted) return;
          setState(() => _esp32Control = ctrl);
          activeBatchId ??= ctrl.activeBatchId;

          // Cập nhật draft 1 lần khi tiến độ chạm 9/10 nếu sai số GPS cải thiện hơn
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
            final est = _gpsCollector.latestEstimate;
            await _stopGpsCollector();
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
                title: 'Xác nhận vị trí lô đo #$activeBatchId',
                initialLat: validDraft.lat,
                initialLon: validDraft.lon,
                initialAccuracyM: validDraft.accuracyM,
                initialCoordSource: 'gps_filtered',
                zoneId: _selectedZoneId,
                enableTileLayer: widget.enableTileLayer,
              );
              if (confirmed != null) {
                await _refreshSurveyAndBatches();
                _showSnack('Đã xác nhận vị trí cho lô #$activeBatchId!');
              }
            }
          }
        } catch (_) {
          // Tiếp tục poll tới hết maxTicks
        } finally {
          _isBatchPolling = false;
        }
      });
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _startHighAccuracyGps() async {
    if (_isSamplingGps) {
      await _stopGpsCollector();
      return;
    }

    setState(() {
      _isSamplingGps = true;
      _gpsEstimate = null;
      _isPinManuallyRefined = false;
      _gpsStatusText = 'Đang thu cụm GNSS (bestForNavigation)...';
    });

    final ok = await _gpsCollector.start(
      requestPermission: true,
      onUpdate: (snap) {
        if (!mounted) return;
        setState(() {
          _gpsEstimate = snap.estimate;
          _gpsStatusText = snap.warning ?? snap.formattedStatus;
          if (snap.estimate != null) {
            _pinCenter = LatLng(snap.estimate!.lat, snap.estimate!.lon);
            try {
              _mapController.move(_pinCenter, 19.5);
            } catch (_) {}
          }
        });
        if (snap.highPrecisionCount >= 25) {
          unawaited(_stopGpsCollector());
          if (mounted) {
            setState(() {
              _gpsStatusText = 'Đã khóa cụm GPS (${snap.formattedStatus})';
            });
          }
        }
      },
    );

    if (!mounted) return;
    if (!ok) {
      setState(() {
        _isSamplingGps = false;
        _gpsStatusText =
            _gpsCollector.snapshot.warning ?? 'Không thể kích hoạt GPS chính xác.';
      });
      _showSnack(_gpsStatusText, isError: true);
      return;
    }

    _gpsDraftTimer?.cancel();
    _gpsDraftTimer = Timer(const Duration(seconds: 38), () {
      if (_isSamplingGps && mounted) {
        unawaited(_stopGpsCollector());
      }
    });
  }

  Future<void> _confirmPinLocation() async {
    if (_isSubmitting) return;
    if (!_isPinManuallyRefined &&
        (_gpsEstimate == null || _gpsEstimate!.accuracyM > 25.0)) {
      _showSnack(
        'Chưa khóa cụm GPS (<= 25 m). Bấm Định vị GPS hoặc kéo bản đồ đặt ghim thủ công.',
        isError: true,
      );
      return;
    }

    if (_deployMode == 'PORTABLE' && _selectedBatchId == null) {
      _showSnack(
        'Chưa có lô chờ gắn vị trí — bấm "Đo 1 lô" để đo 10 mẫu trước khi chốt điểm.',
        isError: true,
      );
      return;
    }

    setState(() => _isSubmitting = true);
    try {
      if (_deployMode == 'FIXED') {
        await ApiService.updateDeviceLocation(
          deviceId: widget.deviceId,
          deploymentMode: 'FIXED',
          latitude: _pinCenter.latitude,
          longitude: _pinCenter.longitude,
          zoneId: _selectedZoneId,
        );
        _showSnack('Đã lưu vị trí cố định cho ${widget.deviceId}');
      } else {
        final label = _labelController.text.trim();
        final bool isManual = _isPinManuallyRefined || _gpsEstimate == null;
        await ApiService.patchBatchLocation(
          batchId: _selectedBatchId!,
          locationStatus: 'CONFIRMED',
          lat: _pinCenter.latitude,
          lon: _pinCenter.longitude,
          accuracyM: isManual ? null : _gpsEstimate!.accuracyM,
          coordSource: isManual ? 'manual_pin' : 'gps_filtered',
          zoneId: _selectedZoneId,
          pointLabel: label.isEmpty ? null : label,
        );
        _labelController.clear();
        _showSnack('Đã xác nhận vị trí cho lô #$_selectedBatchId');
      }
      await _refreshSurveyAndBatches();
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _rebuildBoundary() async {
    if (_isSubmitting) return;
    if (_selectedZoneId == null) {
      _showSnack('Hãy chọn hoặc tạo một lô trồng trước khi dựng diện tích.', isError: true);
      return;
    }
    if (_zoneSummary?.boundaryLocked == true) {
      _showSnack(
        'Ranh giới đang bị khóa. Hãy tắt "Khóa ranh giới" trước khi dựng lại.',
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
      _showSnack('Đã dựng ranh giới vùng: ${areaM2.toStringAsFixed(1)} m²');
      await _refreshSurveyAndBatches();
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<bool> _setBoundaryLock(bool locked) async {
    if (_selectedZoneId == null || _isSubmitting) return false;
    setState(() => _isSubmitting = true);
    try {
      await ApiService.setZoneBoundaryLock(zoneId: _selectedZoneId!, locked: locked);
      await _refreshSurveyAndBatches();
      _showSnack(
        locked ? 'Đã khóa ranh giới vùng.' : 'Đã mở khóa ranh giới vùng.',
      );
      return true;
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
      return false;
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _showCreateZoneDialog() async {
    final ctrl = TextEditingController();
    final name = await showDialog<String>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Tạo lô trồng mới'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          decoration: const InputDecoration(
            labelText: 'Tên khu vực (ví dụ: Vườn Sầu Riêng Lô A)',
          ),
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx), child: const Text('Hủy')),
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx, ctrl.text.trim()),
            child: const Text('Tạo'),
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
      _showSnack('Đã tạo khu vực "${created.name}"');
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Color _colorForMetricValue(String metric, double? val) {
    if (val == null || !val.isFinite) return AppColors.inkMuted;
    switch (metric) {
      case 'moisture':
        if (val >= 40 && val <= 75) return AppColors.optimalDot;
        if ((val >= 25 && val < 40) || (val > 75 && val <= 85)) return AppColors.warningDot;
        return AppColors.dangerDot;
      case 'ph':
        if (val >= 5.5 && val <= 7.2) return AppColors.optimalDot;
        if ((val >= 5.0 && val < 5.5) || (val > 7.2 && val <= 7.8)) return AppColors.warningDot;
        return AppColors.dangerDot;
      case 'ec':
        if (val >= 400 && val <= 1500) return AppColors.optimalDot;
        if ((val >= 200 && val < 400) || (val > 1500 && val <= 2200)) return AppColors.warningDot;
        return AppColors.dangerDot;
      case 'nitrogen':
        if (val >= 40 && val <= 120) return AppColors.optimalDot;
        if ((val >= 20 && val < 40) || (val > 120 && val <= 180)) return AppColors.warningDot;
        return AppColors.dangerDot;
      case 'phosphorus':
        if (val >= 20 && val <= 80) return AppColors.optimalDot;
        if ((val >= 10 && val < 20) || (val > 80 && val <= 120)) return AppColors.warningDot;
        return AppColors.dangerDot;
      case 'potassium':
        if (val >= 60 && val <= 180) return AppColors.optimalDot;
        if ((val >= 30 && val < 60) || (val > 180 && val <= 260)) return AppColors.warningDot;
        return AppColors.dangerDot;
      case 'temperature':
        if (val >= 20 && val <= 32) return AppColors.optimalDot;
        if ((val >= 15 && val < 20) || (val > 32 && val <= 36)) return AppColors.warningDot;
        return AppColors.dangerDot;
      default:
        return AppColors.optimalDot;
    }
  }

  /// Vẽ đường nét đứt màu trắng cho biên `raw_hull` bằng `StrokePattern.dashed`.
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
    final df = DateFormat('HH:mm:ss dd/MM/yyyy');
    final m = pt.metrics;
    final ai = pt.aiSummary;
    final double? healthScore = (ai?['health_score'] as num?)?.toDouble();
    final String? profileCode = ai?['soil_profile_code']?.toString();
    final String? riskLevel = ai?['risk_level']?.toString();
    final Color metricColor = pt.excludedLowAccuracy
        ? AppColors.warningDot
        : _colorForMetricValue(_selectedMetric, pt.metricValue(_selectedMetric));

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) => Padding(
        padding: const EdgeInsets.all(20),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Icon(Icons.location_on_rounded, color: metricColor),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      pt.pointLabel ?? 'Lô #${pt.batchId}',
                      style: const TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  StatusPill(
                    label: pt.coordSource == 'manual_pin' ? 'Ghim tay' : 'GPS',
                    tone: pt.excludedLowAccuracy ? StatusTone.warning : StatusTone.info,
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                'Tọa độ: ${pt.lat.toStringAsFixed(6)}, ${pt.lon.toStringAsFixed(6)}'
                '${pt.accuracyM != null ? " (±${pt.accuracyM!.toStringAsFixed(1)} m)" : ""}',
                style: const TextStyle(
                  fontSize: 12.5,
                  color: AppColors.inkSecondary,
                  fontFeatures: AppTheme.tabularFigures,
                ),
              ),
              const SizedBox(height: 2),
              Text(
                'Nguồn: ${pt.coordSourceLabelVi}'
                '${pt.measuredAt != null ? " · ${df.format(pt.measuredAt!)}" : ""}',
                style: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
              ),
              if (pt.environmentLabel != null && pt.environmentLabel!.isNotEmpty) ...[
                const SizedBox(height: 2),
                Text(
                  'Môi trường: ${pt.environmentLabel}',
                  style: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
                ),
              ],
              if (pt.excludedLowAccuracy) ...[
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: AppColors.warningBg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AppColors.warningBorder),
                  ),
                  child: const Text(
                    'Sai số GPS 15–25 m: điểm đang hiển thị mờ và chưa tính vào diện tích vùng khảo sát. Bấm "Chỉnh vị trí" để kéo ghim thủ công (manual_pin).',
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w600,
                      color: AppColors.warningInk,
                    ),
                  ),
                ),
              ],
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 12),
                child: Divider(),
              ),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  _metricChip('Độ ẩm', '${(m['moisture'] ?? 0).toStringAsFixed(1)}%'),
                  _metricChip('Nhiệt độ', '${(m['temperature'] ?? 0).toStringAsFixed(1)}°C'),
                  _metricChip('pH', (m['ph'] ?? 0).toStringAsFixed(1)),
                  _metricChip('EC', '${(m['ec'] ?? 0).round()} µS/cm'),
                  _metricChip('N', '${(m['nitrogen'] ?? 0).round()} mg/kg'),
                  _metricChip('P', '${(m['phosphorus'] ?? 0).round()} mg/kg'),
                  _metricChip('K', '${(m['potassium'] ?? 0).round()} mg/kg'),
                ],
              ),
              if (healthScore != null) ...[
                const SizedBox(height: 12),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: AppColors.optimalBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.optimalBorder),
                  ),
                  child: Text(
                    'Chẩn đoán AI: ${healthScore.round()}/100'
                    '${profileCode != null ? " — $profileCode" : ""}'
                    '${riskLevel != null ? " ($riskLevel)" : ""}',
                    style: const TextStyle(
                      fontWeight: FontWeight.w600,
                      color: AppColors.optimalInk,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 14),
              Row(
                children: [
                  Expanded(
                    child: ElevatedButton.icon(
                      icon: const Icon(Icons.edit_location_alt_rounded, size: 18),
                      label: const Text('Chỉnh vị trí'),
                      onPressed: () async {
                        Navigator.of(ctx).pop();
                        final updated = await showPinConfirmationSheet(
                          context,
                          batchId: pt.batchId,
                          title: 'Chỉnh vị trí ${pt.pointLabel ?? "Lô #${pt.batchId}"}',
                          initialLat: pt.lat,
                          initialLon: pt.lon,
                          initialAccuracyM: pt.accuracyM,
                          initialCoordSource: 'manual_pin',
                          initialPointLabel: pt.pointLabel,
                          zoneId: _selectedZoneId,
                          enableTileLayer: widget.enableTileLayer,
                        );
                        if (updated != null) {
                          _showSnack('Đã cập nhật vị trí cho lô #${pt.batchId}');
                          await _refreshSurveyAndBatches();
                        }
                      },
                    ),
                  ),
                  const SizedBox(width: 8),
                  OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: AppColors.dangerInk,
                      side: const BorderSide(color: AppColors.dangerBorder),
                    ),
                    icon: const Icon(Icons.location_off_outlined, size: 18),
                    label: const Text('Gỡ vị trí'),
                    onPressed: () async {
                      Navigator.of(ctx).pop();
                      try {
                        await ApiService.patchBatchLocation(
                          batchId: pt.batchId,
                          locationStatus: 'UNLOCATED',
                        );
                        _showSnack('Đã đưa lô #${pt.batchId} về mục Chờ gắn vị trí.');
                        await _refreshSurveyAndBatches();
                      } catch (e) {
                        _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
                      }
                    },
                  ),
                ],
              ),
            ],
          ),
        ),
      ),
    );
  }

  void _showMapOptionsSheet() {
    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) {
        return StatefulBuilder(
          builder: (sheetCtx, setSheetState) {
            final int sampleCount = _surveyArea?.sampleCount ?? 0;
            final bool canUseConcave = sampleCount >= 8;
            return Padding(
              padding: EdgeInsets.fromLTRB(
                20,
                16,
                20,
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
                    const SizedBox(height: 14),
                    const Text(
                      'Tùy chọn vùng khảo sát & ghim điểm',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 14),
                    Row(
                      children: [
                        const Expanded(
                          child: Text(
                            'Bán kính đệm vùng khảo sát',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: TextStyle(
                              fontSize: 13,
                              fontWeight: FontWeight.w600,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Text(
                          '${_bufferM.toStringAsFixed(1)} m',
                          style: const TextStyle(
                            fontSize: 13,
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
                      label: '${_bufferM.toStringAsFixed(1)} m',
                      onChanged: (val) {
                        setState(() => _bufferM = double.parse(val.toStringAsFixed(1)));
                        setSheetState(() {});
                      },
                      onChangeEnd: (_) => _refreshSurveyAndBatches(),
                    ),
                    SwitchListTile.adaptive(
                      contentPadding: EdgeInsets.zero,
                      activeTrackColor: AppColors.botanical,
                      title: const Text(
                        'Bao lõm (Concave Hull)',
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      subtitle: Text(
                        canUseConcave
                            ? 'Bám sát hình chữ L / vùng uốn lượn'
                            : 'Cần tối thiểu 8 mẫu đạt chuẩn (hiện có $sampleCount)',
                        style: const TextStyle(fontSize: 11.5, color: AppColors.inkSecondary),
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
                    const Divider(),
                    const SizedBox(height: 10),
                    const Text(
                      'Chế độ thiết bị',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkSecondary,
                      ),
                    ),
                    const SizedBox(height: 6),
                    SegmentedButton<String>(
                      segments: const [
                        ButtonSegment(value: 'PORTABLE', label: Text('Di động')),
                        ButtonSegment(value: 'FIXED', label: Text('Cố định')),
                      ],
                      selected: {_deployMode},
                      onSelectionChanged: (s) {
                        setState(() => _deployMode = s.first);
                        setSheetState(() {});
                      },
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: _labelController,
                      maxLength: 60,
                      decoration: const InputDecoration(
                        labelText: 'Nhãn điểm đo',
                        hintText: 'Ví dụ: Góc Tây Bắc',
                        counterText: '',
                      ),
                    ),
                    const SizedBox(height: 14),
                    const Divider(),
                    const SizedBox(height: 10),
                    SwitchListTile.adaptive(
                      contentPadding: EdgeInsets.zero,
                      title: const Text(
                        'Khóa ranh giới (chống ghi đè)',
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      subtitle: Text(
                        (_zoneSummary?.boundarySource == 'manual')
                            ? 'Nguồn: Vẽ thủ công'
                            : 'Nguồn: Dựng tự động',
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                      value: _zoneSummary?.boundaryLocked == true,
                      onChanged: (_selectedZoneId == null || _isSubmitting)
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
                    const SizedBox(height: 6),
                    DropdownButtonFormField<String>(
                      key: ValueKey<String>(_boundaryMode),
                      initialValue: _boundaryMode,
                      isExpanded: true,
                      decoration: const InputDecoration(labelText: 'Thuật toán ranh giới'),
                      items: const [
                        DropdownMenuItem(value: 'convex_hull', child: Text('Bao lồi (Convex Hull)')),
                        DropdownMenuItem(value: 'ordered', child: Text('Theo thứ tự chốt điểm')),
                      ],
                      onChanged: (v) {
                        if (v != null) {
                          setState(() => _boundaryMode = v);
                          setSheetState(() {});
                        }
                      },
                    ),
                    const SizedBox(height: 10),
                    OutlinedButton.icon(
                      onPressed: (_isSubmitting || _zoneSummary?.boundaryLocked == true)
                          ? null
                          : () {
                              Navigator.pop(sheetCtx);
                              _rebuildBoundary();
                            },
                      icon: const Icon(Icons.pentagon_outlined, size: 18),
                      label: const Text('Dựng ranh giới vùng'),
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

  Widget _metricChip(String label, String value) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      decoration: BoxDecoration(
        color: AppColors.subtle,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: AppColors.border),
      ),
      child: Text(
        '$label: $value',
        style: const TextStyle(
          fontSize: 12,
          fontWeight: FontWeight.w600,
          color: AppColors.inkPrimary,
          fontFeatures: AppTheme.tabularFigures,
        ),
      ),
    );
  }

  void _showSnack(String msg, {bool isError = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(msg),
        backgroundColor: isError ? AppColors.dangerDot : AppColors.botanical,
      ),
    );
  }

  String _formatAgeShort(DateTime? dt) {
    if (dt == null) return 'vừa đo';
    final diff = DateTime.now().difference(dt);
    if (diff.inSeconds < 60) return 'vừa đo';
    if (diff.inMinutes < 60) return '${diff.inMinutes}p trước';
    if (diff.inHours < 24) return '${diff.inHours}g trước';
    return '${diff.inDays}ng trước';
  }

  StatusTone _batchStatusTone(String locationStatus) {
    switch (locationStatus) {
      case 'DRAFT':
        return StatusTone.warning;
      case 'PENDING_GPS':
        return StatusTone.info;
      case 'CONFIRMED':
        return StatusTone.optimal;
      case 'UNLOCATED':
      default:
        return StatusTone.neutral;
    }
  }

  Widget _buildUnlocatedTabList() {
    if (_unlocatedBatches.isEmpty) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Icon(Icons.check_circle_outline_rounded, size: 44, color: AppColors.botanical),
              const SizedBox(height: 10),
              const Text(
                'Không còn lô đo nào chờ gắn vị trí',
                style: TextStyle(
                  fontSize: 15,
                  fontWeight: FontWeight.w700,
                  color: AppColors.inkPrimary,
                ),
              ),
              const SizedBox(height: 6),
              const Text(
                'Tất cả lô đo hoàn tất đã được xác nhận trên bản đồ Vùng đã khảo sát.',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 12.5, color: AppColors.inkSecondary),
              ),
              const SizedBox(height: 14),
              OutlinedButton.icon(
                onPressed: _refreshSurveyAndBatches,
                icon: const Icon(Icons.refresh_rounded, size: 18),
                label: const Text('Tải lại danh sách'),
              ),
            ],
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
          final double? ec = b.metricValue('ec');
          return SurfaceCard(
            padding: const EdgeInsets.all(12),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        'Lô #${b.id} · Lượt #${b.controlEpoch}'
                        '${b.environmentLabel != null ? " (${b.environmentLabel})" : ""}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    StatusPill(
                      label: b.locationStatusLabelVi,
                      tone: _batchStatusTone(b.locationStatus),
                      showDot: true,
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Text(
                  '${_formatAgeShort(b.completedAt ?? b.startedAt)}'
                  '${moisture != null ? " · Ẩm ${moisture.toStringAsFixed(1)}%" : ""}'
                  '${ph != null ? " · pH ${ph.toStringAsFixed(1)}" : ""}'
                  '${ec != null ? " · EC ${ec.round()}" : ""}'
                  '${b.accuracyM != null ? " · GPS ±${b.accuracyM!.toStringAsFixed(1)} m" : ""}',
                  style: const TextStyle(
                    fontSize: 12,
                    color: AppColors.inkSecondary,
                    fontFeatures: AppTheme.tabularFigures,
                  ),
                ),
                const SizedBox(height: 10),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        style: OutlinedButton.styleFrom(
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                        ),
                        onPressed: () async {
                          final updated = await showPinConfirmationSheet(
                            context,
                            batchId: b.id,
                            title: 'Đặt ghim cho Lô #${b.id}',
                            initialLat: b.lat ?? _pinCenter.latitude,
                            initialLon: b.lon ?? _pinCenter.longitude,
                            initialAccuracyM: b.accuracyM,
                            initialCoordSource: b.locationStatus == 'DRAFT' ? b.coordSource : 'manual_pin',
                            initialPointLabel: b.pointLabel,
                            zoneId: b.zoneId ?? _selectedZoneId,
                            startLiveGps: false,
                            enableTileLayer: widget.enableTileLayer,
                          );
                          if (updated != null) {
                            _showSnack('Đã gắn vị trí cho Lô #${b.id}');
                            await _refreshSurveyAndBatches();
                          }
                        },
                        icon: const Icon(Icons.push_pin_outlined, size: 16),
                        label: Text(
                          b.locationStatus == 'DRAFT' ? 'Xác nhận / Chỉnh' : 'Đặt ghim tay',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(fontSize: 12),
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: ElevatedButton.icon(
                        style: ElevatedButton.styleFrom(
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 9),
                        ),
                        onPressed: () async {
                          final updated = await showPinConfirmationSheet(
                            context,
                            batchId: b.id,
                            title: 'Gắn GPS cho Lô #${b.id}',
                            initialLat: b.lat ?? _pinCenter.latitude,
                            initialLon: b.lon ?? _pinCenter.longitude,
                            initialAccuracyM: b.accuracyM,
                            initialCoordSource: b.coordSource,
                            initialPointLabel: b.pointLabel,
                            zoneId: b.zoneId ?? _selectedZoneId,
                            startLiveGps: true,
                            enableTileLayer: widget.enableTileLayer,
                          );
                          if (updated != null) {
                            _showSnack('Đã gắn GPS cho Lô #${b.id}');
                            await _refreshSurveyAndBatches();
                          }
                        },
                        icon: const Icon(Icons.my_location_rounded, size: 16),
                        label: const Text(
                          'Gắn GPS cho mẫu này',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(fontSize: 12),
                        ),
                      ),
                    ),
                  ],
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
    final voronoiCells = area?.voronoiCells ?? const <VoronoiCellData>[];
    final boundaryPolys = area?.boundaryPolygons ?? const <List<LatLng>>[];
    final rawHullPolys = area?.rawHullPolygons ?? const <List<LatLng>>[];
    final points = area?.points ?? const <SurveyPointData>[];
    final outlierIds = area?.outlierBatchIds ?? const <int>[];
    final int sampleCount = area?.sampleCount ?? 0;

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
            initialCenter: _pinCenter,
            initialZoom: 18.0,
            minZoom: 4.0,
            maxZoom: 22.0,
            onTap: (_, point) => _handleMapTap(point),
            onPositionChanged: (camera, hasGesture) {
              if (hasGesture) {
                setState(() {
                  _pinCenter = camera.center;
                  _isPinManuallyRefined = true;
                });
              }
            },
          ),
          children: [
            if (widget.enableTileLayer)
              TileLayer(
                urlTemplate: _isSatellite ? _esriSatelliteUrl : _osmStreetUrl,
                userAgentPackageName: _userAgent,
                maxNativeZoom: _isSatellite ? 17 : 19,
                maxZoom: 22,
              ),
            if (voronoiPolygons.isNotEmpty) PolygonLayer(polygons: voronoiPolygons),
            if (boundaryOverlayPolygons.isNotEmpty)
              PolygonLayer(polygons: boundaryOverlayPolygons),
            if (rawHullDashes.isNotEmpty) PolylineLayer(polylines: rawHullDashes),
            if (points.isNotEmpty)
              MarkerLayer(
                markers: points.map((pt) {
                  final color = pt.excludedLowAccuracy
                      ? AppColors.warningDot
                      : _colorForMetricValue(_selectedMetric, pt.metricValue(_selectedMetric));
                  return Marker(
                    point: LatLng(pt.lat, pt.lon),
                    width: 30,
                    height: 30,
                    child: GestureDetector(
                      onTap: () => _showSurveyPointDetailSheet(pt),
                      child: Center(
                        child: Opacity(
                          opacity: pt.excludedLowAccuracy ? 0.45 : 1.0,
                          child: Stack(
                            clipBehavior: Clip.none,
                            children: [
                              Container(
                                width: 16,
                                height: 16,
                                decoration: BoxDecoration(
                                  color: color,
                                  shape: BoxShape.circle,
                                  border: Border.all(color: Colors.white, width: 2.2),
                                  boxShadow: const [
                                    BoxShadow(color: Colors.black38, blurRadius: 3),
                                  ],
                                ),
                              ),
                              if (pt.excludedLowAccuracy)
                                Positioned(
                                  right: -4,
                                  top: -4,
                                  child: Container(
                                    width: 10,
                                    height: 10,
                                    decoration: const BoxDecoration(
                                      color: AppColors.dangerDot,
                                      shape: BoxShape.circle,
                                    ),
                                    child: const Center(
                                      child: Text(
                                        '!',
                                        style: TextStyle(
                                          color: Colors.white,
                                          fontSize: 7,
                                          fontWeight: FontWeight.w800,
                                        ),
                                      ),
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    ),
                  );
                }).toList(),
              ),
          ],
        ),

        // Tâm ghim cố định giữa bản đồ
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
                      color: AppColors.inkPrimary,
                      fontSize: 10.5,
                      fontWeight: FontWeight.w600,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ),
                const Icon(
                  Icons.location_pin,
                  size: 36,
                  color: AppColors.warningDot,
                  shadows: [Shadow(color: Colors.black54, blurRadius: 4)],
                ),
                const SizedBox(height: 18),
              ],
            ),
          ),
        ),

        // Banner cảnh báo điểm ngoại lai (> 25 m)
        if (outlierIds.isNotEmpty)
          Positioned(
            top: 8,
            left: 8,
            right: 8,
            child: Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: AppColors.warningBg.withValues(alpha: 0.96),
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: AppColors.warningBorder),
              ),
              child: Row(
                children: [
                  const Icon(Icons.warning_amber_rounded, size: 16, color: AppColors.warningDot),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      'Phát hiện ${outlierIds.length} điểm xa cụm (> 25 m).',
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w600,
                        color: AppColors.warningInk,
                      ),
                    ),
                  ),
                  TextButton(
                    style: TextButton.styleFrom(
                      padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                      minimumSize: Size.zero,
                      tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                    ),
                    onPressed: () {
                      setState(() => _excludeOutliers = !_excludeOutliers);
                      _refreshSurveyAndBatches();
                    },
                    child: Text(
                      _excludeOutliers ? 'Hiện lại' : 'Loại ngoại lai',
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.warningInk,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),

        // Nút mở nhanh điều khiển Đệm (buffer_m) & Bao lõm (Concave Hull)
        Positioned(
          bottom: 8,
          left: 8,
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            mainAxisSize: MainAxisSize.min,
            children: [
              if (_showGeometryControls)
                Container(
                  width: 240,
                  margin: const EdgeInsets.only(bottom: 6),
                  padding: const EdgeInsets.fromLTRB(10, 8, 10, 4),
                  decoration: BoxDecoration(
                    color: AppColors.surface.withValues(alpha: 0.96),
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.borderStrong),
                  ),
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          const Text(
                            'Đệm biên',
                            style: TextStyle(fontSize: 11.5, fontWeight: FontWeight.w600),
                          ),
                          Text(
                            '${_bufferM.toStringAsFixed(1)} m',
                            style: const TextStyle(
                              fontSize: 11.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.botanical,
                              fontFeatures: AppTheme.tabularFigures,
                            ),
                          ),
                        ],
                      ),
                      SliderTheme(
                        data: SliderTheme.of(context).copyWith(
                          trackHeight: 3,
                          thumbShape: const RoundSliderThumbShape(enabledThumbRadius: 7),
                          overlayShape: const RoundSliderOverlayShape(overlayRadius: 12),
                        ),
                        child: Slider(
                          value: _bufferM.clamp(1.5, 3.0),
                          min: 1.5,
                          max: 3.0,
                          divisions: 15,
                          activeColor: AppColors.botanical,
                          onChanged: (v) =>
                              setState(() => _bufferM = double.parse(v.toStringAsFixed(1))),
                          onChangeEnd: (_) => _refreshSurveyAndBatches(),
                        ),
                      ),
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Expanded(
                            child: Text(
                              sampleCount >= 8
                                  ? 'Bao lõm (Concave)'
                                  : 'Bao lõm (cần >=8 mẫu)',
                              style: TextStyle(
                                fontSize: 11,
                                color: sampleCount >= 8
                                    ? AppColors.inkPrimary
                                    : AppColors.inkMuted,
                              ),
                            ),
                          ),
                          Switch.adaptive(
                            value: _useConcave && sampleCount >= 8,
                            activeTrackColor: AppColors.botanical,
                            onChanged: sampleCount >= 8
                                ? (v) {
                                    setState(() => _useConcave = v);
                                    _refreshSurveyAndBatches();
                                  }
                                : null,
                          ),
                        ],
                      ),
                    ],
                  ),
                ),
              InkWell(
                borderRadius: BorderRadius.circular(999),
                onTap: () => setState(() => _showGeometryControls = !_showGeometryControls),
                child: Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                  decoration: BoxDecoration(
                    color: AppColors.surface.withValues(alpha: 0.94),
                    borderRadius: BorderRadius.circular(999),
                    border: Border.all(color: AppColors.borderStrong),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Icon(Icons.tune_rounded, size: 14, color: AppColors.botanical),
                      const SizedBox(width: 4),
                      Text(
                        'Đệm ${_bufferM.toStringAsFixed(1)}m${_useConcave ? " · Lõm" : ""}',
                        style: const TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w600,
                          color: AppColors.inkPrimary,
                          fontFeatures: AppTheme.tabularFigures,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ],
          ),
        ),

        if (_isLoadingMap)
          const Positioned(
            top: 12,
            right: 12,
            child: SizedBox(
              width: 22,
              height: 22,
              child: CircularProgressIndicator(strokeWidth: 2.5, color: AppColors.botanical),
            ),
          ),
      ],
    );
  }

  Widget _buildUnlocatedPickerRow() {
    final isMeasuring = _esp32Control?.isMeasuring == true;
    final collected = _esp32Control?.collectedInBatch ?? 0;
    final target = _esp32Control?.targetSampleCount ?? _esp32Control?.batchSize ?? 10;

    return Row(
      children: [
        Expanded(
          child: DropdownButtonFormField<int>(
            key: ValueKey<String>('${_selectedBatchId ?? "none"}_${_unlocatedBatches.length}'),
            initialValue: _selectedBatchId,
            isExpanded: true,
            decoration: InputDecoration(
              isDense: true,
              contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
              hintText: 'Chưa có lô chờ — bấm Đo 1 lô',
              hintStyle: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
              filled: true,
              fillColor: AppColors.subtle,
              border: OutlineInputBorder(
                borderRadius: BorderRadius.circular(10),
                borderSide: const BorderSide(color: AppColors.border),
              ),
            ),
            items: _unlocatedBatches.map((b) {
              final ph = b.metricValue('ph');
              final phText = ph != null ? ' · pH ${ph.toStringAsFixed(1)}' : '';
              final label =
                  'Lô #${b.id} (${b.locationStatusLabelVi}$phText)';
              return DropdownMenuItem<int>(
                value: b.id,
                child: Text(
                  label,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(fontSize: 12, color: AppColors.inkPrimary),
                ),
              );
            }).toList(),
            onChanged: (val) => setState(() => _selectedBatchId = val),
          ),
        ),
        const SizedBox(width: 8),
        OutlinedButton.icon(
          style: OutlinedButton.styleFrom(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
          ),
          onPressed: (_isSubmitting || isMeasuring) ? null : _triggerQuickBatchMeasure,
          icon: isMeasuring
              ? const SizedBox(
                  width: 14,
                  height: 14,
                  child: CircularProgressIndicator(strokeWidth: 2),
                )
              : const Icon(Icons.bolt_rounded, size: 16),
          label: Text(
            isMeasuring ? '$collected/$target' : 'Đo 1 lô',
            style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
          ),
        ),
      ],
    );
  }

  Widget _buildLegendItem(Color dot, String text) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(color: dot, shape: BoxShape.circle),
        ),
        const SizedBox(width: 4),
        Text(
          text,
          style: const TextStyle(
            fontSize: 10.5,
            color: AppColors.inkSecondary,
            fontFeatures: AppTheme.tabularFigures,
          ),
        ),
      ],
    );
  }

  Widget _buildBody() {
    final area = _surveyArea;
    final double areaM2 = area?.areaM2 ?? 0.0;
    final int sampleCount = area?.sampleCount ?? 0;
    final spec = _currentMetricSpec;

    final accuracyGood =
        (_gpsEstimate != null && _gpsEstimate!.accuracyM <= 15.0) || _isPinManuallyRefined;

    final effectiveZoneId =
        _zones.any((z) => z.id == _selectedZoneId) ? _selectedZoneId : null;

    return Column(
      children: [
        // Thanh tiêu đề "Vùng đã khảo sát" + Chọn lô + Chuyển tab Chờ gắn vị trí
        Container(
          padding: const EdgeInsets.fromLTRB(12, 8, 8, 6),
          decoration: const BoxDecoration(
            color: AppColors.surface,
            border: Border(bottom: BorderSide(color: AppColors.border)),
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Expanded(
                    child: DropdownButtonFormField<int?>(
                      key: ValueKey<String>('${effectiveZoneId ?? "all"}_${_zones.length}'),
                      initialValue: effectiveZoneId,
                      isExpanded: true,
                      decoration: const InputDecoration(
                        labelText: 'Lô trồng',
                        contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                      ),
                      items: [
                        const DropdownMenuItem<int?>(
                          value: null,
                          child: Text(
                            'Tất cả vùng khảo sát',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        ..._zones.map(
                          (z) => DropdownMenuItem<int?>(
                            value: z.id,
                            child: Text(
                              z.displayLabel,
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                        ),
                      ],
                      onChanged: (val) {
                        setState(() => _selectedZoneId = val);
                        widget.onZoneChanged?.call(val);
                        _refreshSurveyAndBatches(recenterIfAvailable: true);
                      },
                    ),
                  ),
                  IconButton(
                    tooltip: _isSatellite
                        ? 'Chuyển bản đồ đường (OSM)'
                        : 'Chuyển ảnh vệ tinh (Esri)',
                    icon: Icon(
                      _isSatellite ? Icons.map_outlined : Icons.satellite_alt_rounded,
                      color: AppColors.inkPrimary,
                      size: 20,
                    ),
                    onPressed: () => setState(() => _isSatellite = !_isSatellite),
                  ),
                  IconButton(
                    tooltip: 'Tạo lô mới',
                    icon: const Icon(
                      Icons.add_location_alt_outlined,
                      color: AppColors.botanical,
                      size: 20,
                    ),
                    onPressed: _showCreateZoneDialog,
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Row(
                children: [
                  Expanded(
                    child: Text(
                      'Vùng đã khảo sát: ${areaM2.toStringAsFixed(1)} m² · $sampleCount mẫu',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                  ),
                  const SizedBox(width: 6),
                  InkWell(
                    borderRadius: BorderRadius.circular(999),
                    onTap: () => setState(() => _showUnlocatedView = !_showUnlocatedView),
                    child: Container(
                      padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 3),
                      decoration: BoxDecoration(
                        color: _showUnlocatedView
                            ? AppColors.botanical
                            : (_unlocatedBatches.isNotEmpty
                                ? AppColors.warningBg
                                : AppColors.subtle),
                        borderRadius: BorderRadius.circular(999),
                        border: Border.all(
                          color: _showUnlocatedView
                              ? AppColors.botanical
                              : (_unlocatedBatches.isNotEmpty
                                  ? AppColors.warningBorder
                                  : AppColors.borderStrong),
                        ),
                      ),
                      child: Text(
                        _showUnlocatedView
                            ? 'Xem bản đồ'
                            : 'Chờ gắn vị trí (${_unlocatedBatches.length})',
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.w700,
                          color: _showUnlocatedView
                              ? Colors.white
                              : (_unlocatedBatches.isNotEmpty
                                  ? AppColors.warningInk
                                  : AppColors.inkSecondary),
                        ),
                      ),
                    ),
                  ),
                ],
              ),
              if (!_showUnlocatedView) ...[
                const SizedBox(height: 6),
                SizedBox(
                  height: 30,
                  child: ListView.separated(
                    scrollDirection: Axis.horizontal,
                    itemCount: _metricSpecs.length,
                    separatorBuilder: (_, _) => const SizedBox(width: 6),
                    itemBuilder: (context, idx) {
                      final m = _metricSpecs[idx];
                      final selected = m.key == _selectedMetric;
                      return ChoiceChip(
                        label: Text(
                          m.label,
                          style: TextStyle(
                            fontSize: 11.5,
                            fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
                            color: selected ? AppColors.optimalInk : AppColors.inkSecondary,
                          ),
                        ),
                        selected: selected,
                        selectedColor: AppColors.optimalBg,
                        backgroundColor: AppColors.canvas,
                        side: BorderSide(
                          color: selected ? AppColors.botanical : AppColors.border,
                        ),
                        visualDensity: const VisualDensity(horizontal: -2, vertical: -4),
                        padding: const EdgeInsets.symmetric(horizontal: 6),
                        showCheckmark: false,
                        onSelected: (isSel) {
                          if (!isSel || _selectedMetric == m.key) return;
                          setState(() => _selectedMetric = m.key);
                          _refreshSurveyAndBatches();
                        },
                      );
                    },
                  ),
                ),
                const SizedBox(height: 4),
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  child: Row(
                    children: [
                      _buildLegendItem(AppColors.optimalDot, 'Tốt ${spec.goodRangeText}'),
                      const SizedBox(width: 10),
                      _buildLegendItem(AppColors.warningDot, 'Chú ý ${spec.warnRangeText}'),
                      const SizedBox(width: 10),
                      _buildLegendItem(AppColors.dangerDot, 'Cảnh báo ${spec.dangerRangeText}'),
                    ],
                  ),
                ),
              ],
            ],
          ),
        ),

        // Vùng chính: Bản đồ Voronoi "Vùng đã khảo sát" hoặc danh sách "Chờ gắn vị trí"
        Expanded(
          child: _showUnlocatedView ? _buildUnlocatedTabList() : _buildMapCanvas(),
        ),

        // Khay thao tác 1 chạm ở đáy (khi đang ở chế độ bản đồ)
        if (!_showUnlocatedView)
          Container(
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
            decoration: const BoxDecoration(
              color: AppColors.surface,
              border: Border(top: BorderSide(color: AppColors.border)),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    Icon(
                      accuracyGood ? Icons.gps_fixed_rounded : Icons.gps_not_fixed_rounded,
                      size: 15,
                      color: accuracyGood ? AppColors.optimalDot : AppColors.warningDot,
                    ),
                    const SizedBox(width: 6),
                    Expanded(
                      child: Text(
                        _gpsStatusText,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 11.5,
                          fontWeight: FontWeight.w500,
                          color: accuracyGood ? AppColors.optimalInk : AppColors.warningInk,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    InkWell(
                      borderRadius: BorderRadius.circular(999),
                      onTap: _showMapOptionsSheet,
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: AppColors.subtle,
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(color: AppColors.borderStrong),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Text(
                              _deployMode == 'FIXED' ? 'Cố định' : 'Di động',
                              style: const TextStyle(
                                fontSize: 11.5,
                                fontWeight: FontWeight.w600,
                                color: AppColors.inkPrimary,
                              ),
                            ),
                            const SizedBox(width: 4),
                            const Text(
                              'Tùy chọn',
                              style: TextStyle(
                                fontSize: 11.5,
                                fontWeight: FontWeight.w700,
                                color: AppColors.botanical,
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                if (_deployMode == 'PORTABLE') ...[
                  _buildUnlocatedPickerRow(),
                  const SizedBox(height: 6),
                ],
                Row(
                  children: [
                    Expanded(
                      flex: 4,
                      child: OutlinedButton.icon(
                        style: OutlinedButton.styleFrom(
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                        ),
                        onPressed: _startHighAccuracyGps,
                        icon: Icon(
                          _isSamplingGps ? Icons.stop_rounded : Icons.my_location_rounded,
                          size: 17,
                        ),
                        label: Text(
                          _isSamplingGps ? 'Dừng GPS' : 'Định vị GPS',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      flex: 5,
                      child: ElevatedButton.icon(
                        style: ElevatedButton.styleFrom(
                          padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 10),
                        ),
                        onPressed: (_isSubmitting ||
                                (_deployMode == 'PORTABLE' && _selectedBatchId == null))
                            ? null
                            : _confirmPinLocation,
                        icon: const Icon(Icons.push_pin_rounded, size: 17),
                        label: Text(
                          _deployMode == 'FIXED' ? 'Lưu vị trí cố định' : 'Xác nhận chốt điểm',
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    if (widget.embeddedInTab) {
      return _buildBody();
    }
    return Scaffold(
      appBar: AppBar(
        title: const Text('Vùng đã khảo sát', style: TextStyle(fontWeight: FontWeight.w700)),
        actions: [
          IconButton(
            tooltip: 'Làm mới bản đồ',
            icon: const Icon(Icons.refresh_rounded),
            onPressed: _loadZonesAndMap,
          ),
        ],
      ),
      body: _buildBody(),
    );
  }
}
