import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';
import '../models/device_control.dart';
import '../models/soil_data.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';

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
  static const double _maxAllowedAccuracyM = 10.0;
  static const int _targetGpsSamples = 10;

  final MapController _mapController = MapController();
  final TextEditingController _labelController = TextEditingController();
  final TextEditingController _envLabelController = TextEditingController();

  bool _isSatellite = true;
  String _deployMode = 'PORTABLE'; // PORTABLE | FIXED
  String _colorMetric = 'moisture'; // moisture | ph | ec | health_score
  String _boundaryMode = 'convex_hull'; // convex_hull | ordered

  List<FarmZoneItem> _zones = [];
  int? _selectedZoneId;
  ZoneMapSummary? _mapSummary;
  List<SoilData> _unpinnedMedians = [];
  int? _selectedMedianId;
  DeviceControlState? _esp32Control;
  Timer? _batchPollTimer;
  bool _isBatchPolling = false;
  bool _isLoadingMap = false;
  bool _isSubmitting = false;

  LatLng _pinCenter = const LatLng(10.8231, 106.6297);
  bool _isPinManuallyRefined = false;

  StreamSubscription<Position>? _gpsSub;
  Timer? _gpsTimeoutTimer;
  bool _isSamplingGps = false;
  final List<GpsSample> _gpsSamples = [];
  double? _latestAccuracyM;
  double? _lockedAccuracyM;
  String _gpsStatusText = 'Bấm Định vị GPS hoặc kéo bản đồ để đặt ghim.';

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
      _refreshZoneSummary();
    }
  }

  @override
  void dispose() {
    _batchPollTimer?.cancel();
    _batchPollTimer = null;
    _stopGpsStream(updateUi: false);
    _labelController.dispose();
    _envLabelController.dispose();
    super.dispose();
  }

  void _stopGpsStream({bool updateUi = true}) {
    _gpsSub?.cancel();
    _gpsSub = null;
    _gpsTimeoutTimer?.cancel();
    _gpsTimeoutTimer = null;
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
      if (zoneId == null && zones.isNotEmpty) {
        zoneId = zones.first.id;
      } else if (zoneId != null && !zones.any((z) => z.id == zoneId)) {
        zoneId = zones.isNotEmpty ? zones.first.id : null;
      }

      ZoneMapSummary? summary;
      if (zoneId != null) {
        summary = await ApiService.fetchZoneMapSummary(zoneId);
      }
      await _loadUnpinnedAndControl();

      if (mounted) {
        LatLng? moveTarget;
        setState(() {
          _zones = zones;
          _selectedZoneId = zoneId;
          _mapSummary = summary;
          _isLoadingMap = false;
          if (summary != null && summary.points.isNotEmpty) {
            final first = summary.points.first;
            _pinCenter = LatLng(first.latitude, first.longitude);
            moveTarget = _pinCenter;
          }
        });
        if (moveTarget != null) {
          _mapController.move(moveTarget!, 18.0);
        }
      }
    } catch (e) {
      if (mounted) {
        setState(() => _isLoadingMap = false);
        _showSnack('Lỗi tải bản đồ: ${e.toString().replaceAll('Exception: ', '')}', isError: true);
      }
    }
  }

  Future<void> _loadUnpinnedAndControl() async {
    try {
      final unpinned = await ApiService.fetchUnpinnedMedians(
        deviceId: widget.deviceId,
        limit: 20,
      );
      DeviceControlState? ctrl;
      try {
        ctrl = await ApiService.fetchDeviceControl(deviceId: widget.deviceId);
      } catch (_) {}

      if (!mounted) return;
      setState(() {
        _unpinnedMedians = unpinned;
        if (_selectedMedianId == null ||
            !unpinned.any((r) => r.id == _selectedMedianId)) {
          _selectedMedianId = unpinned.isNotEmpty ? unpinned.first.id : null;
        }
        if (ctrl != null) {
          _esp32Control = ctrl;
        }
      });
    } catch (_) {
      // Giữ trạng thái hiện tại nếu mạng chập chờn
    }
  }

  Future<({double lat, double lon, double? accuracy})?> _tryAcquireQuickGps() async {
    try {
      final serviceEnabled = await Geolocator.isLocationServiceEnabled();
      if (!serviceEnabled) return null;

      LocationPermission permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.denied) {
        permission = await Geolocator.requestPermission();
      }
      if (permission == LocationPermission.denied ||
          permission == LocationPermission.deniedForever) {
        return null;
      }

      try {
        final pos = await Geolocator.getCurrentPosition(
          locationSettings: const LocationSettings(
            accuracy: LocationAccuracy.high,
            timeLimit: Duration(seconds: 5),
          ),
        );
        return (
          lat: pos.latitude,
          lon: pos.longitude,
          accuracy: pos.accuracy.isFinite && pos.accuracy >= 0 ? pos.accuracy : null,
        );
      } catch (_) {
        final last = await Geolocator.getLastKnownPosition();
        if (last != null && DateTime.now().difference(last.timestamp).inSeconds.abs() <= 60) {
          return (
            lat: last.latitude,
            lon: last.longitude,
            accuracy: last.accuracy.isFinite && last.accuracy >= 0 ? last.accuracy : null,
          );
        }
        return null;
      }
    } catch (_) {
      return null;
    }
  }

  Future<void> _triggerQuickBatchMeasure() async {
    if (_isSubmitting) return;
    setState(() => _isSubmitting = true);
    try {
      double? lat;
      double? lon;
      double? acc;
      String? source;

      if (_isPinManuallyRefined) {
        lat = _pinCenter.latitude;
        lon = _pinCenter.longitude;
        source = 'manual_pin';
      } else if (_lockedAccuracyM != null) {
        lat = _pinCenter.latitude;
        lon = _pinCenter.longitude;
        acc = _lockedAccuracyM;
        source = 'mobile_gps';
      } else {
        final quickGps = await _tryAcquireQuickGps();
        if (quickGps != null) {
          lat = quickGps.lat;
          lon = quickGps.lon;
          acc = quickGps.accuracy;
          source = 'mobile_gps';
          if (mounted) {
            setState(() {
              _pinCenter = LatLng(quickGps.lat, quickGps.lon);
              _latestAccuracyM = quickGps.accuracy;
              _gpsStatusText = quickGps.accuracy != null
                  ? 'Đã tự lấy GPS ±${quickGps.accuracy!.toStringAsFixed(1)} m'
                  : 'Đã tự lấy GPS';
            });
          }
        }
      }

      final next = await ApiService.sendDeviceControl(
        deviceId: widget.deviceId,
        action: 'start_batch',
        targetSampleCount: 10,
        latitude: lat,
        longitude: lon,
        locationAccuracyM: acc,
        locationSource: source,
        zoneId: _selectedZoneId,
      );
      if (mounted) {
        setState(() => _esp32Control = next);
        if (lat != null && lon != null) {
          _showSnack('Đã bật đo 1 lô 10 mẫu (5s/mẫu, ~45 giây) và tự gắn vị trí!');
        } else {
          _showSnack(
            'Chưa lấy được GPS — đã bật đo 1 lô 10 mẫu (5s/mẫu, ~45 giây), có thể ghim tay sau!',
          );
        }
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
          _showSnack(
            'Quá thời gian chờ lô 10 mẫu — kiểm tra kết nối ESP32',
            isError: true,
          );
          return;
        }
        _isBatchPolling = true;
        try {
          final ctrl = await ApiService.fetchDeviceControl(deviceId: widget.deviceId);
          if (!mounted) return;
          setState(() => _esp32Control = ctrl);
          if (!ctrl.isMeasuring) {
            timer.cancel();
            await _refreshZoneSummary();
            if (mounted) {
              if (_selectedMedianId != null) {
                _showSnack('Đã đo xong lô 10 mẫu (TV #$_selectedMedianId) — sẵn sàng chốt điểm!');
              } else {
                _showSnack('Đã đo xong lô 10 mẫu và tự cập nhật bản đồ!');
              }
            }
          }
        } catch (_) {
          // Bỏ qua lỗi mạng tạm thời, tiếp tục thử đến hết maxTicks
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

  Future<void> _refreshZoneSummary() async {
    if (!mounted) return;
    setState(() => _isLoadingMap = true);
    try {
      ZoneMapSummary? summary;
      if (_selectedZoneId != null) {
        summary = await ApiService.fetchZoneMapSummary(_selectedZoneId!);
      }
      await _loadUnpinnedAndControl();
      if (mounted) {
        setState(() {
          _mapSummary = _selectedZoneId == null ? null : (summary ?? _mapSummary);
          _isLoadingMap = false;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() => _isLoadingMap = false);
        _showSnack('Lỗi tải dữ liệu vùng: ${e.toString().replaceAll('Exception: ', '')}', isError: true);
      }
    }
  }

  Future<void> _startHighAccuracyGps() async {
    if (_isSamplingGps) {
      _stopGpsStream();
      return;
    }

    final serviceEnabled = await Geolocator.isLocationServiceEnabled();
    if (!serviceEnabled) {
      _showSnack('Vui lòng bật GPS (Location) trên điện thoại.', isError: true);
      return;
    }

    LocationPermission permission = await Geolocator.checkPermission();
    if (permission == LocationPermission.denied) {
      permission = await Geolocator.requestPermission();
    }
    if (!mounted) return;
    if (permission == LocationPermission.denied ||
        permission == LocationPermission.deniedForever) {
      _showSnack('Ứng dụng chưa được cấp quyền truy cập vị trí GPS chính xác.', isError: true);
      return;
    }

    setState(() {
      _isSamplingGps = true;
      _gpsSamples.clear();
      _latestAccuracyM = null;
      _lockedAccuracyM = null;
      _isPinManuallyRefined = false;
      _gpsStatusText = 'Đang thu tín hiệu GPS (yêu cầu <= 10.0 m)...';
    });

    const settings = LocationSettings(
      accuracy: LocationAccuracy.bestForNavigation,
      distanceFilter: 0,
    );

    _gpsSub = Geolocator.getPositionStream(locationSettings: settings).listen(
      (Position pos) {
        if (!mounted) return;
        _gpsSamples.add(
          GpsSample(latitude: pos.latitude, longitude: pos.longitude, accuracyM: pos.accuracy),
        );

        final median = computeMedianGps(
          _gpsSamples,
          maxAccuracyM: _maxAllowedAccuracyM,
          maxSamples: _targetGpsSamples,
        );

        setState(() {
          _latestAccuracyM = pos.accuracy;
          if (median != null) {
            _pinCenter = LatLng(median.latitude, median.longitude);
            _lockedAccuracyM = median.medianAccuracyM;
            _gpsStatusText =
                'GPS ±${median.medianAccuracyM.toStringAsFixed(1)} m (${median.usedSamples}/$_targetGpsSamples mẫu)';
            _mapController.move(_pinCenter, 19.0);
          } else {
            _pinCenter = LatLng(pos.latitude, pos.longitude);
            _gpsStatusText =
                'Sai số ±${pos.accuracy.toStringAsFixed(1)} m (> 10m), đang chờ ổn định...';
            _mapController.move(_pinCenter, 18.0);
          }
        });

        if (median != null && median.usedSamples >= _targetGpsSamples) {
          _stopGpsStream();
          setState(() {
            _gpsStatusText =
                'Đã khóa GPS ±${median.medianAccuracyM.toStringAsFixed(1)} m (10 mẫu).';
          });
        }
      },
      onError: (Object err) {
        _stopGpsStream();
        _showSnack('Lỗi đọc GPS: $err', isError: true);
      },
    );

    _gpsTimeoutTimer = Timer(const Duration(seconds: 15), () {
      if (!_isSamplingGps) return;
      _stopGpsStream();
      final median = computeMedianGps(_gpsSamples, maxAccuracyM: _maxAllowedAccuracyM);
      if (mounted) {
        setState(() {
          if (median != null) {
            _pinCenter = LatLng(median.latitude, median.longitude);
            _lockedAccuracyM = median.medianAccuracyM;
            _gpsStatusText =
                'Đã khóa trung vị ${median.usedSamples} mẫu (±${median.medianAccuracyM.toStringAsFixed(1)} m).';
          } else {
            _gpsStatusText =
                'GPS chưa đạt <= 10m (±${_latestAccuracyM?.toStringAsFixed(1) ?? "?"} m). Hãy kéo bản đồ để đặt ghim thủ công.';
          }
        });
      }
    });
  }

  Future<void> _confirmPinLocation() async {
    if (_isSubmitting) return;
    if (!_isPinManuallyRefined &&
        (_lockedAccuracyM == null || _lockedAccuracyM! > _maxAllowedAccuracyM)) {
      _showSnack(
        'Sai số GPS đang > 10m hoặc chưa khóa GPS. Bấm Định vị GPS hoặc kéo bản đồ đặt ghim thủ công.',
        isError: true,
      );
      return;
    }

    if (_deployMode == 'PORTABLE' && _selectedMedianId == null) {
      _showSnack(
        'Chưa có bản ghi Trung vị mới chưa chốt — hãy bấm "Đo 1 lô" để đo 10 mẫu trước khi chốt điểm.',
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
        final envLabel = _envLabelController.text.trim();
        final res = await ApiService.pinMeasurementPoint(
          deviceId: widget.deviceId,
          telemetryRecordId: _selectedMedianId,
          zoneId: _selectedZoneId,
          latitude: _pinCenter.latitude,
          longitude: _pinCenter.longitude,
          gpsAccuracyM: _lockedAccuracyM ?? _latestAccuracyM,
          pointLabel: label.isEmpty ? null : label,
          environmentLabel: envLabel.isEmpty ? null : envLabel,
        );
        _labelController.clear();
        _envLabelController.clear();
        _showSnack('Đã chốt 1-1 cho TV #${res['id']} (${res['sample_count']} mẫu)');
      }
      await _refreshZoneSummary();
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
    if (_mapSummary?.boundaryLocked == true) {
      _showSnack(
        'Ranh giới đang bị khóa. Hãy tắt "Khóa ranh giới" trong Tùy chọn trước khi dựng lại.',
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
      final areaHa = (areaM2 / 10000).toStringAsFixed(4);
      _showSnack('Đã dựng ranh giới: ${areaM2.toStringAsFixed(1)} m² ($areaHa ha)');
      await _refreshZoneSummary();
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
      final res = await ApiService.setZoneBoundaryLock(
        zoneId: _selectedZoneId!,
        locked: locked,
      );
      final current = _mapSummary;
      if (mounted && current != null) {
        setState(() {
          _mapSummary = ZoneMapSummary(
            zoneId: current.zoneId,
            zoneName: current.zoneName,
            areaM2: current.areaM2,
            pointCount: current.pointCount,
            boundarySource: (res['boundary_source'] ?? current.boundarySource).toString(),
            boundaryLocked: res['boundary_locked'] == true,
            boundaryPoints: current.boundaryPoints,
            points: current.points,
          );
        });
      }
      await _refreshZoneSummary();
      _showSnack(
        locked
            ? 'Đã khóa ranh giới vùng (chống ghi đè khi dựng tự động).'
            : 'Đã mở khóa ranh giới vùng.',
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
                      'Tùy chọn chốt điểm và ranh giới',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 14),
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
                      decoration: const InputDecoration(
                        labelText: 'Nhãn điểm đo',
                        hintText: 'Ví dụ: Góc Tây Bắc',
                      ),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: _envLabelController,
                      maxLength: 120,
                      decoration: const InputDecoration(
                        labelText: 'Nhãn môi trường đo (tùy chọn)',
                        hintText: 'Để trống giữ nguyên nhãn của lô',
                        counterText: '',
                      ),
                    ),
                    const SizedBox(height: 16),
                    const Divider(),
                    const SizedBox(height: 12),
                    const Text(
                      'Dựng đa giác diện tích vùng',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkSecondary,
                      ),
                    ),
                    const SizedBox(height: 8),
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
                        (_mapSummary?.boundarySource == 'manual')
                            ? 'Nguồn: Vẽ thủ công'
                            : 'Nguồn: Dựng tự động',
                        style: const TextStyle(
                          fontSize: 11.5,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                      value: _mapSummary?.boundaryLocked == true,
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
                    if (_mapSummary?.boundaryLocked == true) ...[
                      const SizedBox(height: 6),
                      const Text(
                        'Ranh giới đang bị khóa — mở khóa trước khi dựng lại tự động.',
                        style: TextStyle(
                          fontSize: 11.5,
                          color: AppColors.warningInk,
                          fontWeight: FontWeight.w500,
                        ),
                      ),
                    ],
                    const SizedBox(height: 10),
                    OutlinedButton.icon(
                      onPressed: (_isSubmitting || _mapSummary?.boundaryLocked == true)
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

  Color _markerColor(ZoneMapPoint p) {
    if (_colorMetric == 'health_score') {
      final s = p.healthScore;
      if (s == null) return AppColors.inkMuted;
      if (s >= 75) return AppColors.optimalDot;
      if (s >= 45) return AppColors.warningDot;
      return AppColors.dangerDot;
    }
    if (_colorMetric == 'ph') {
      if (p.ph < 5.5) return AppColors.dangerDot;
      if (p.ph <= 7.2) return AppColors.optimalDot;
      return AppColors.ecAccent;
    }
    if (_colorMetric == 'ec') {
      if (p.ec < 400) return AppColors.warningDot;
      if (p.ec <= 1500) return AppColors.optimalDot;
      return AppColors.dangerDot;
    }
    if (p.moisture < 35) return AppColors.dangerDot;
    if (p.moisture <= 75) return AppColors.optimalDot;
    return AppColors.water;
  }

  void _showPointDetailSheet(ZoneMapPoint p) {
    final df = DateFormat('HH:mm:ss dd/MM/yyyy');
    showModalBottomSheet<void>(
      context: context,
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
                  Icon(Icons.location_on_rounded, color: _markerColor(p)),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      '${p.pointLabel ?? "Điểm đo"} (#${p.recordId})',
                      style: const TextStyle(
                        fontSize: 16.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  StatusPill(label: p.mode, tone: StatusTone.info),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                'Tọa độ: ${p.latitude.toStringAsFixed(6)}, ${p.longitude.toStringAsFixed(6)}'
                '${p.gpsAccuracyM != null ? " (±${p.gpsAccuracyM!.toStringAsFixed(1)} m)" : ""}',
                style: const TextStyle(
                  fontSize: 12.5,
                  color: AppColors.inkSecondary,
                  fontFeatures: AppTheme.tabularFigures,
                ),
              ),
              if (p.measuredAt != null) ...[
                const SizedBox(height: 2),
                Text(
                  'Thời gian: ${df.format(p.measuredAt!)} (Trung vị ${p.sampleCount} mẫu)',
                  style: const TextStyle(
                    fontSize: 12.5,
                    color: AppColors.inkSecondary,
                    fontFeatures: AppTheme.tabularFigures,
                  ),
                ),
              ],
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 14),
                child: Divider(),
              ),
              Wrap(
                spacing: 8,
                runSpacing: 8,
                children: [
                  _metricChip('Độ ẩm', '${p.moisture.toStringAsFixed(1)}%'),
                  _metricChip('Nhiệt độ', '${p.temperature.toStringAsFixed(1)}°C'),
                  _metricChip('pH', p.ph.toStringAsFixed(1)),
                  _metricChip('EC', '${p.ec.round()} µS/cm'),
                  _metricChip('N', '${p.nitrogen.round()} mg/kg'),
                  _metricChip('P', '${p.phosphorus.round()} mg/kg'),
                  _metricChip('K', '${p.potassium.round()} mg/kg'),
                ],
              ),
              if (p.healthScore != null) ...[
                const SizedBox(height: 14),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(12),
                  decoration: BoxDecoration(
                    color: AppColors.optimalBg,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: AppColors.optimalBorder),
                  ),
                  child: Text(
                    'Chẩn đoán AI: ${p.healthScore!.round()}/100'
                    '${p.soilProfile != null ? " — ${p.soilProfile}" : ""}'
                    '${p.riskLevel != null ? " (${p.riskLevel})" : ""}',
                    style: const TextStyle(
                      fontWeight: FontWeight.w600,
                      color: AppColors.optimalInk,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ),
              ],
              const SizedBox(height: 14),
              SizedBox(
                width: double.infinity,
                child: OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.dangerInk,
                    side: const BorderSide(color: AppColors.dangerBorder),
                  ),
                  icon: const Icon(Icons.location_off_outlined, size: 18),
                  label: const Text('Gỡ điểm này khỏi bản đồ (trả về chưa chốt)'),
                  onPressed: () async {
                    Navigator.of(ctx).pop();
                    try {
                      await ApiService.removeSingleMapPoint(p.recordId);
                      _showSnack('Đã gỡ điểm #${p.recordId} — bạn có thể chốt lại vị trí mới.');
                      await _refreshZoneSummary();
                    } catch (e) {
                      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
                    }
                  },
                ),
              ),
            ],
          ),
        ),
      ),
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

  String _formatArea(double? areaM2) {
    if (areaM2 == null || areaM2 <= 0) return 'Chưa dựng đa giác';
    final ha = (areaM2 / 10000).toStringAsFixed(4);
    return '${areaM2.toStringAsFixed(1)} m² ($ha ha)';
  }

  Widget _buildBody() {
    final boundary = _mapSummary?.boundaryPoints ?? const <LatLng>[];
    final points = _mapSummary?.points ?? const <ZoneMapPoint>[];
    final accuracyGood =
        (_lockedAccuracyM != null && _lockedAccuracyM! <= _maxAllowedAccuracyM) ||
        _isPinManuallyRefined;

    final effectiveZoneId =
        _zones.any((z) => z.id == _selectedZoneId) ? _selectedZoneId : null;

    return Column(
      children: [
        // Thanh nổi gọn trên cùng: Chọn vùng + Tô màu + Đổi lớp + Tạo lô
        Container(
          padding: const EdgeInsets.fromLTRB(12, 8, 8, 8),
          decoration: const BoxDecoration(
            color: AppColors.surface,
            border: Border(bottom: BorderSide(color: AppColors.border)),
          ),
          child: Column(
            children: [
              Row(
                children: [
                  Expanded(
                    child: DropdownButtonFormField<int>(
                      key: ValueKey<String>(
                        '${effectiveZoneId ?? "none"}_${_zones.length}',
                      ),
                      initialValue: effectiveZoneId,
                      isExpanded: true,
                      decoration: const InputDecoration(
                        labelText: 'Lô trồng',
                        contentPadding: EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      ),
                      items: _zones
                          .map((z) => DropdownMenuItem<int>(
                                value: z.id,
                                child: Text(
                                  z.displayLabel,
                                  maxLines: 1,
                                  overflow: TextOverflow.ellipsis,
                                ),
                              ))
                          .toList(),
                      onChanged: (val) {
                        setState(() => _selectedZoneId = val);
                        widget.onZoneChanged?.call(val);
                        _refreshZoneSummary();
                      },
                    ),
                  ),
                  const SizedBox(width: 6),
                  SizedBox(
                    width: 108,
                    child: DropdownButtonFormField<String>(
                      key: ValueKey<String>(_colorMetric),
                      initialValue: _colorMetric,
                      isExpanded: true,
                      decoration: const InputDecoration(
                        labelText: 'Chỉ số',
                        contentPadding: EdgeInsets.symmetric(horizontal: 8, vertical: 8),
                      ),
                      items: const [
                        DropdownMenuItem(value: 'moisture', child: Text('Độ ẩm', maxLines: 1, overflow: TextOverflow.ellipsis)),
                        DropdownMenuItem(value: 'ph', child: Text('pH', maxLines: 1, overflow: TextOverflow.ellipsis)),
                        DropdownMenuItem(value: 'ec', child: Text('EC', maxLines: 1, overflow: TextOverflow.ellipsis)),
                        DropdownMenuItem(value: 'health_score', child: Text('Điểm AI', maxLines: 1, overflow: TextOverflow.ellipsis)),
                      ],
                      onChanged: (v) {
                        if (v != null) setState(() => _colorMetric = v);
                      },
                    ),
                  ),
                  IconButton(
                    tooltip: _isSatellite ? 'Chuyển bản đồ đường (OSM)' : 'Chuyển ảnh vệ tinh (Esri)',
                    icon: Icon(
                      _isSatellite ? Icons.map_outlined : Icons.satellite_alt_rounded,
                      color: AppColors.inkPrimary,
                      size: 20,
                    ),
                    onPressed: () => setState(() => _isSatellite = !_isSatellite),
                  ),
                  IconButton(
                    tooltip: 'Tạo lô mới',
                    icon: const Icon(Icons.add_location_alt_outlined, color: AppColors.botanical, size: 20),
                    onPressed: _showCreateZoneDialog,
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Expanded(
                    child: Row(
                      children: [
                        if (_mapSummary?.boundaryLocked == true) ...[
                          const Icon(
                            Icons.lock_outline_rounded,
                            size: 14,
                            color: AppColors.warningInk,
                          ),
                          const SizedBox(width: 4),
                        ],
                        Flexible(
                          child: Text(
                            'Diện tích: ${_formatArea(_mapSummary?.areaM2)}'
                            '${_mapSummary?.boundaryLocked == true ? " (Đã khóa)" : ""}',
                            overflow: TextOverflow.ellipsis,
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
                  ),
                  const SizedBox(width: 8),
                  Text(
                    '${points.length} điểm (${_isSatellite ? "Vệ tinh" : "OSM"})',
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.inkSecondary,
                      fontFeatures: AppTheme.tabularFigures,
                    ),
                  ),
                ],
              ),
            ],
          ),
        ),

        // Vùng bản đồ rộng (~75% màn hình)
        Expanded(
          child: Stack(
            children: [
              FlutterMap(
                mapController: _mapController,
                options: MapOptions(
                  initialCenter: _pinCenter,
                  initialZoom: 17.0,
                  minZoom: 4.0,
                  maxZoom: 22.0,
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
                  if (boundary.length >= 3)
                    PolygonLayer(
                      polygons: [
                        Polygon(
                          points: boundary,
                          color: AppColors.water.withValues(alpha: 0.18),
                          borderColor: AppColors.water,
                          borderStrokeWidth: 2.5,
                        ),
                      ],
                    ),
                  MarkerLayer(
                    markers: points.map((p) {
                      final color = _markerColor(p);
                      return Marker(
                        point: LatLng(p.latitude, p.longitude),
                        width: 34,
                        height: 34,
                        child: GestureDetector(
                          onTap: () => _showPointDetailSheet(p),
                          child: Container(
                            decoration: BoxDecoration(
                              color: color,
                              shape: BoxShape.circle,
                              border: Border.all(color: Colors.white, width: 2.5),
                            ),
                            child: const Icon(Icons.grass_rounded, size: 16, color: Colors.white),
                          ),
                        ),
                      );
                    }).toList(),
                  ),
                ],
              ),

              // Tâm ghim cố định ở giữa bản đồ
              IgnorePointer(
                child: Center(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: AppColors.surface.withValues(alpha: 0.94),
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(color: AppColors.borderStrong),
                        ),
                        child: Text(
                          '${_pinCenter.latitude.toStringAsFixed(6)}, ${_pinCenter.longitude.toStringAsFixed(6)}',
                          style: const TextStyle(
                            color: AppColors.inkPrimary,
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            fontFeatures: AppTheme.tabularFigures,
                          ),
                        ),
                      ),
                      const Icon(
                        Icons.location_pin,
                        size: 40,
                        color: AppColors.warningDot,
                        shadows: [Shadow(color: Colors.black54, blurRadius: 5)],
                      ),
                      const SizedBox(height: 22),
                    ],
                  ),
                ),
              ),

              if (_isLoadingMap)
                const Positioned(
                  top: 12,
                  right: 12,
                  child: SizedBox(
                    width: 24,
                    height: 24,
                    child: CircularProgressIndicator(strokeWidth: 2.5, color: AppColors.botanical),
                  ),
                ),
            ],
          ),
        ),

        // Khay thao tác 1 chạm ở đáy
        Container(
          padding: const EdgeInsets.fromLTRB(12, 10, 12, 10),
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
                    size: 16,
                    color: accuracyGood ? AppColors.optimalDot : AppColors.warningDot,
                  ),
                  const SizedBox(width: 6),
                  Expanded(
                    child: Text(
                      _gpsStatusText,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: TextStyle(
                        fontSize: 12,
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
              const SizedBox(height: 8),
              if (_deployMode == 'PORTABLE') ...[
                _buildUnpinnedPickerRow(),
                const SizedBox(height: 8),
              ],
              Row(
                children: [
                  Expanded(
                    flex: 4,
                    child: OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 12),
                      ),
                      onPressed: _startHighAccuracyGps,
                      icon: Icon(_isSamplingGps ? Icons.stop_rounded : Icons.my_location_rounded, size: 17),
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
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 12),
                      ),
                      onPressed: (_isSubmitting ||
                              (_deployMode == 'PORTABLE' && _selectedMedianId == null))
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

  String _formatAgeShort(DateTime createdAt) {
    final diff = DateTime.now().difference(createdAt);
    if (diff.inSeconds < 60) return 'vừa đo';
    if (diff.inMinutes < 60) return '${diff.inMinutes}p trước';
    if (diff.inHours < 24) return '${diff.inHours}g trước';
    return '${diff.inDays}ng trước';
  }

  Widget _buildUnpinnedPickerRow() {
    final isMeasuring = _esp32Control?.isMeasuring == true;
    final collected = _esp32Control?.collectedInBatch ?? 0;
    final target = _esp32Control?.targetSampleCount ?? _esp32Control?.batchSize ?? 10;

    SoilData? selected;
    for (final r in _unpinnedMedians) {
      if (r.id == _selectedMedianId) {
        selected = r;
        break;
      }
    }
    final isStale = selected != null &&
        DateTime.now().difference(selected.createdAt).inMinutes >= 15;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: DropdownButtonFormField<int>(
                key: ValueKey<String>(
                  '${_selectedMedianId ?? "none"}_${_unpinnedMedians.length}',
                ),
                initialValue: _selectedMedianId,
                isExpanded: true,
                decoration: InputDecoration(
                  isDense: true,
                  contentPadding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                  hintText: 'Chưa có lô mới — bấm Đo 1 lô',
                  hintStyle: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
                  filled: true,
                  fillColor: AppColors.subtle,
                  border: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(10),
                    borderSide: const BorderSide(color: AppColors.border),
                  ),
                ),
                items: _unpinnedMedians.map((r) {
                  final env = (r.environmentLabel != null && r.environmentLabel!.isNotEmpty)
                      ? '${r.environmentLabel} • '
                      : '';
                  final label =
                      'TV #${r.id} • ${env}pH ${r.ph.toStringAsFixed(1)} (${_formatAgeShort(r.createdAt)})';
                  return DropdownMenuItem<int>(
                    value: r.id,
                    child: Text(
                      label,
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(fontSize: 12, color: AppColors.inkPrimary),
                    ),
                  );
                }).toList(),
                onChanged: (val) => setState(() => _selectedMedianId = val),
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
        ),
        if (isStale)
          Padding(
            padding: const EdgeInsets.only(top: 4),
            child: Text(
              'Lưu ý: TV #${selected.id} đo ${_formatAgeShort(selected.createdAt)} (cũ hơn 15 phút) — kiểm tra trước khi chốt.',
              style: const TextStyle(
                fontSize: 11,
                fontWeight: FontWeight.w500,
                color: AppColors.warningInk,
              ),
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
        title: const Text('Bản đồ khu đất', style: TextStyle(fontWeight: FontWeight.w700)),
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
