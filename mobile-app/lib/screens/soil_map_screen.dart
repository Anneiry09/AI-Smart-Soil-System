import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';

class SoilMapScreen extends StatefulWidget {
  final String deviceId;
  final bool embeddedInTab;
  final bool autoLoadOnInit;
  final bool enableTileLayer;
  final int refreshToken;

  const SoilMapScreen({
    super.key,
    this.deviceId = 'ESP32_SOIL_01',
    this.embeddedInTab = false,
    this.autoLoadOnInit = true,
    this.enableTileLayer = true,
    this.refreshToken = 0,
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

  bool _isSatellite = true;
  String _deployMode = 'PORTABLE'; // PORTABLE | FIXED
  String _colorMetric = 'moisture'; // moisture | ph | ec | health_score
  String _boundaryMode = 'convex_hull'; // convex_hull | ordered

  List<FarmZoneItem> _zones = [];
  int? _selectedZoneId;
  ZoneMapSummary? _mapSummary;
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
    if (widget.autoLoadOnInit) {
      _loadZonesAndMap();
    }
  }

  @override
  void didUpdateWidget(covariant SoilMapScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.refreshToken != oldWidget.refreshToken) {
      _loadZonesAndMap();
    }
  }

  @override
  void dispose() {
    _stopGpsStream(updateUi: false);
    _labelController.dispose();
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

  Future<void> _refreshZoneSummary() async {
    if (_selectedZoneId == null || !mounted) return;
    setState(() => _isLoadingMap = true);
    try {
      final summary = await ApiService.fetchZoneMapSummary(_selectedZoneId!);
      if (mounted) {
        setState(() {
          _mapSummary = summary;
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
    if (!_isPinManuallyRefined &&
        (_lockedAccuracyM == null || _lockedAccuracyM! > _maxAllowedAccuracyM)) {
      _showSnack(
        'Sai số GPS đang > 10m hoặc chưa khóa GPS. Bấm Định vị GPS hoặc kéo bản đồ đặt ghim thủ công.',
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
        final res = await ApiService.pinMeasurementPoint(
          deviceId: widget.deviceId,
          zoneId: _selectedZoneId,
          latitude: _pinCenter.latitude,
          longitude: _pinCenter.longitude,
          gpsAccuracyM: _lockedAccuracyM ?? _latestAccuracyM,
          pointLabel: label.isEmpty ? null : label,
        );
        _labelController.clear();
        _showSnack('Đã chốt điểm #${res['id']} (trung vị ${res['sample_count']} mẫu)');
      }
      await _refreshZoneSummary();
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Future<void> _rebuildBoundary() async {
    if (_selectedZoneId == null) {
      _showSnack('Hãy chọn hoặc tạo một lô trồng trước khi dựng diện tích.', isError: true);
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
                      onPressed: _isSubmitting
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
                      key: ValueKey<int?>(_selectedZoneId),
                      initialValue: _selectedZoneId,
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
                    child: Text(
                      'Diện tích: ${_formatArea(_mapSummary?.areaM2)}',
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkPrimary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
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
                      onPressed: _isSubmitting ? null : _confirmPinLocation,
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
