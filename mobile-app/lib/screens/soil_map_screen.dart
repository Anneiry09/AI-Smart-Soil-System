import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';

class SoilMapScreen extends StatefulWidget {
  final String deviceId;

  const SoilMapScreen({
    super.key,
    this.deviceId = 'ESP32_SOIL_01',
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

  // Vị trí tâm ghim (Draggable Pin bằng cách di chuyển bản đồ dưới tâm ghim cố định)
  LatLng _pinCenter = const LatLng(10.8231, 106.6297);
  bool _isPinManuallyRefined = false;

  // Luồng lọc GPS độ chính xác cao
  StreamSubscription<Position>? _gpsSub;
  Timer? _gpsTimeoutTimer;
  bool _isSamplingGps = false;
  final List<GpsSample> _gpsSamples = [];
  double? _latestAccuracyM;
  double? _lockedAccuracyM;
  String _gpsStatusText = 'Bấm "Định vị GPS" ngoài vườn hoặc kéo bản đồ vệ tinh để chỉnh ghim.';

  @override
  void initState() {
    super.initState();
    _loadZonesAndMap();
  }

  @override
  void dispose() {
    _stopGpsStream();
    _labelController.dispose();
    super.dispose();
  }

  void _stopGpsStream() {
    _gpsSub?.cancel();
    _gpsSub = null;
    _gpsTimeoutTimer?.cancel();
    _gpsTimeoutTimer = null;
    if (mounted) {
      setState(() => _isSamplingGps = false);
    }
  }

  Future<void> _loadZonesAndMap() async {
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
        setState(() {
          _zones = zones;
          _selectedZoneId = zoneId;
          _mapSummary = summary;
          _isLoadingMap = false;
        });
        if (summary != null && summary.points.isNotEmpty) {
          final first = summary.points.first;
          _pinCenter = LatLng(first.latitude, first.longitude);
          _mapController.move(_pinCenter, 18.0);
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
    if (_selectedZoneId == null) return;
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
      _gpsStatusText = 'Đang thu tín hiệu vệ tinh GPS (yêu cầu <= 10.0 m)...';
    });

    const settings = LocationSettings(
      accuracy: LocationAccuracy.bestForNavigation,
      distanceFilter: 0,
    );

    _gpsSub = Geolocator.getPositionStream(locationSettings: settings).listen(
      (Position pos) {
        if (!mounted) return;
        final sample = GpsSample(
          latitude: pos.latitude,
          longitude: pos.longitude,
          accuracyM: pos.accuracy,
        );
        _gpsSamples.add(sample);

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
                'Độ chính xác: ±${median.medianAccuracyM.toStringAsFixed(1)} m (${median.usedSamples}/$_targetGpsSamples mẫu ổn định)';
            _mapController.move(_pinCenter, 19.0);
          } else {
            _pinCenter = LatLng(pos.latitude, pos.longitude);
            _gpsStatusText =
                'Sai số hiện tại ±${pos.accuracy.toStringAsFixed(1)} m (> 10m) — đang chờ vệ tinh ổn định...';
            _mapController.move(_pinCenter, 18.0);
          }
        });

        if (median != null && median.usedSamples >= _targetGpsSamples) {
          _stopGpsStream();
          setState(() {
            _gpsStatusText =
                'Đã khóa GPS trung vị 10 mẫu (±${median.medianAccuracyM.toStringAsFixed(1)} m). Có thể kéo bản đồ tinh chỉnh ghim trước khi chốt!';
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
                'Đã chốt trung vị ${median.usedSamples} mẫu (±${median.medianAccuracyM.toStringAsFixed(1)} m). Kéo bản đồ để tinh chỉnh thêm nếu cần.';
          } else {
            _gpsStatusText =
                'GPS chưa đạt <= 10m (±${_latestAccuracyM?.toStringAsFixed(1) ?? "?"} m). Hãy di chuyển ra chỗ thoáng hoặc kéo bản đồ vệ tinh để chỉnh ghim thủ công.';
          }
        });
      }
    });
  }

  Future<void> _confirmPinLocation() async {
    // Chặn nếu GPS > 10m và người dùng chưa tự kéo ghim tinh chỉnh trên ảnh vệ tinh
    if (!_isPinManuallyRefined &&
        (_lockedAccuracyM == null || _lockedAccuracyM! > _maxAllowedAccuracyM)) {
      _showSnack(
        'Sai số GPS đang > 10m (hoặc chưa khóa GPS). Hãy bấm "Định vị GPS" ngoài trời hoặc kéo bản đồ vệ tinh để đặt ghim thủ công!',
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
        _showSnack('Đã cập nhật vị trí cố định (FIXED) cho ${widget.deviceId}');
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
        _showSnack(
          'Đã chốt điểm #${res['id']} (trung vị ${res['sample_count']} mẫu VALID)',
        );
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
      _showSnack('Hãy chọn hoặc tạo một lô/khu vực trồng trước khi dựng diện tích.', isError: true);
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
      _showSnack('Đã dựng đa giác ($_boundaryMode): ${areaM2.toStringAsFixed(1)} m² ($areaHa ha)');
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
        title: const Text('Tạo lô / khu vực mới'),
        content: TextField(
          controller: ctrl,
          autofocus: true,
          decoration: const InputDecoration(
            labelText: 'Tên khu vực (vd: Vườn Sầu Riêng Lô A)',
            border: OutlineInputBorder(),
          ),
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx),
            child: const Text('Hủy'),
          ),
          ElevatedButton(
            onPressed: () => Navigator.pop(ctx, ctrl.text.trim()),
            child: const Text('Tạo'),
          ),
        ],
      ),
    );
    ctrl.dispose();
    if (name == null || name.isEmpty) return;

    setState(() => _isSubmitting = true);
    try {
      final created = await ApiService.createQuickZone(name);
      setState(() => _selectedZoneId = created.id);
      await _loadZonesAndMap();
      _showSnack('Đã tạo khu vực "${created.name}"');
    } catch (e) {
      _showSnack(e.toString().replaceAll('Exception: ', ''), isError: true);
    } finally {
      if (mounted) setState(() => _isSubmitting = false);
    }
  }

  Color _markerColor(ZoneMapPoint p) {
    if (_colorMetric == 'health_score') {
      final s = p.healthScore;
      if (s == null) return Colors.blueGrey;
      if (s >= 75) return Colors.green;
      if (s >= 45) return Colors.orange;
      return Colors.red;
    }
    if (_colorMetric == 'ph') {
      if (p.ph < 5.5) return Colors.red;
      if (p.ph <= 7.2) return Colors.green;
      return Colors.purple;
    }
    if (_colorMetric == 'ec') {
      if (p.ec < 400) return Colors.orange;
      if (p.ec <= 1500) return Colors.green;
      return Colors.red;
    }
    // moisture
    if (p.moisture < 35) return Colors.red;
    if (p.moisture <= 75) return Colors.green;
    return Colors.lightBlue;
  }

  void _showPointDetailSheet(ZoneMapPoint p) {
    final df = DateFormat('HH:mm:ss dd/MM/yyyy');
    showModalBottomSheet(
      context: context,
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
                  Icon(Icons.location_on, color: _markerColor(p)),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      '${p.pointLabel ?? "Điểm đo"} (#${p.recordId})',
                      style: const TextStyle(fontSize: 17, fontWeight: FontWeight.bold),
                    ),
                  ),
                  Chip(
                    label: Text(p.mode, style: const TextStyle(fontSize: 11)),
                    visualDensity: VisualDensity.compact,
                  ),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                'Tọa độ: ${p.latitude.toStringAsFixed(6)}, ${p.longitude.toStringAsFixed(6)}'
                '${p.gpsAccuracyM != null ? " (±${p.gpsAccuracyM!.toStringAsFixed(1)} m)" : ""}',
                style: TextStyle(fontSize: 12, color: Colors.grey.shade700),
              ),
              if (p.measuredAt != null)
                Text(
                  'Thời gian: ${df.format(p.measuredAt!)} • Trung vị ${p.sampleCount} mẫu',
                  style: TextStyle(fontSize: 12, color: Colors.grey.shade700),
                ),
              const Divider(height: 20),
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
                    color: Colors.green.shade50,
                    borderRadius: BorderRadius.circular(12),
                    border: Border.all(color: Colors.green.shade200),
                  ),
                  child: Text(
                    'Chẩn đoán AI: ${p.healthScore!.round()}/100'
                    '${p.soilProfile != null ? " • ${p.soilProfile}" : ""}'
                    '${p.riskLevel != null ? " (${p.riskLevel})" : ""}',
                    style: TextStyle(
                      fontWeight: FontWeight.w600,
                      color: Colors.green.shade900,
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
        color: Colors.grey.shade100,
        borderRadius: BorderRadius.circular(8),
        border: Border.all(color: Colors.grey.shade300),
      ),
      child: Text('$label: $value', style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600)),
    );
  }

  void _showSnack(String msg, {bool isError = false}) {
    if (!mounted) return;
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(msg),
        backgroundColor: isError ? Colors.red.shade700 : const Color(0xFF1B5E20),
      ),
    );
  }

  String _formatArea(double? areaM2) {
    if (areaM2 == null || areaM2 <= 0) return 'Chưa dựng đa giác';
    final ha = (areaM2 / 10000).toStringAsFixed(4);
    return '${areaM2.toStringAsFixed(1)} m² ($ha ha)';
  }

  @override
  Widget build(BuildContext context) {
    final boundary = _mapSummary?.boundaryPoints ?? const <LatLng>[];
    final points = _mapSummary?.points ?? const <ZoneMapPoint>[];
    final accuracyGood =
        (_lockedAccuracyM != null && _lockedAccuracyM! <= _maxAllowedAccuracyM) ||
        _isPinManuallyRefined;

    return Scaffold(
      appBar: AppBar(
        title: const Text('Bản Đồ Đất & Chốt Điểm GPS'),
        backgroundColor: const Color(0xFF1B5E20),
        foregroundColor: Colors.white,
        actions: [
          IconButton(
            tooltip: _isSatellite ? 'Chuyển sang bản đồ đường (OSM)' : 'Chuyển sang ảnh Vệ tinh (Esri)',
            icon: Icon(_isSatellite ? Icons.map_outlined : Icons.satellite_alt),
            onPressed: () => setState(() => _isSatellite = !_isSatellite),
          ),
          IconButton(
            tooltip: 'Tạo lô/khu vực mới',
            icon: const Icon(Icons.add_location_alt),
            onPressed: _showCreateZoneDialog,
          ),
          IconButton(
            tooltip: 'Làm mới bản đồ',
            icon: const Icon(Icons.refresh),
            onPressed: _loadZonesAndMap,
          ),
        ],
      ),
      body: Column(
        children: [
          // Thanh chọn Vùng + Chế độ tô màu + Diện tích
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            color: Colors.white,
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
                          labelText: 'Lô / Khu vực trồng',
                          isDense: true,
                          border: OutlineInputBorder(),
                        ),
                        items: _zones
                            .map((z) => DropdownMenuItem<int>(
                                  value: z.id,
                                  child: Text(z.displayLabel, overflow: TextOverflow.ellipsis),
                                ))
                            .toList(),
                        onChanged: (val) {
                          setState(() => _selectedZoneId = val);
                          _refreshZoneSummary();
                        },
                      ),
                    ),
                    const SizedBox(width: 8),
                    SizedBox(
                      width: 125,
                      child: DropdownButtonFormField<String>(
                        key: ValueKey<String>(_colorMetric),
                        initialValue: _colorMetric,
                        isDense: true,
                        decoration: const InputDecoration(
                          labelText: 'Tô màu',
                          isDense: true,
                          border: OutlineInputBorder(),
                        ),
                        items: const [
                          DropdownMenuItem(value: 'moisture', child: Text('Độ ẩm')),
                          DropdownMenuItem(value: 'ph', child: Text('Độ pH')),
                          DropdownMenuItem(value: 'ec', child: Text('EC')),
                          DropdownMenuItem(value: 'health_score', child: Text('Điểm AI')),
                        ],
                        onChanged: (v) {
                          if (v != null) setState(() => _colorMetric = v);
                        },
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(
                      'Diện tích: ${_formatArea(_mapSummary?.areaM2)}',
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600),
                    ),
                    Text(
                      '${points.length} điểm đo • ${_isSatellite ? "Vệ tinh Esri" : "OSM"}',
                      style: TextStyle(fontSize: 12, color: Colors.grey.shade700),
                    ),
                  ],
                ),
              ],
            ),
          ),

          // Banner trạng thái độ chính xác GPS
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
            color: accuracyGood ? Colors.green.shade50 : Colors.amber.shade50,
            child: Row(
              children: [
                Icon(
                  accuracyGood ? Icons.gps_fixed : Icons.gps_not_fixed,
                  size: 16,
                  color: accuracyGood ? Colors.green.shade800 : Colors.amber.shade900,
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    _gpsStatusText,
                    style: TextStyle(
                      fontSize: 12,
                      color: accuracyGood ? Colors.green.shade900 : Colors.amber.shade900,
                    ),
                  ),
                ),
              ],
            ),
          ),

          // Khung bản đồ FlutterMap (Esri World Imagery + Overzoom + Centered Crosshair Draggable Pin)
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
                    TileLayer(
                      urlTemplate: _isSatellite ? _esriSatelliteUrl : _osmStreetUrl,
                      userAgentPackageName: _userAgent,
                      maxNativeZoom: _isSatellite ? 17 : 19,
                      maxZoom: 22,
                    ),
                    // Layer 1: Đa giác diện tích khu đất
                    if (boundary.length >= 3)
                      PolygonLayer(
                        polygons: [
                          Polygon(
                            points: boundary,
                            color: Colors.lightBlue.withValues(alpha: 0.22),
                            borderColor: Colors.lightBlueAccent,
                            borderStrokeWidth: 2.5,
                          ),
                        ],
                      ),
                    // Layer 2: Các điểm đo tô màu theo chỉ số đất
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
                                boxShadow: const [
                                  BoxShadow(color: Colors.black38, blurRadius: 4),
                                ],
                              ),
                              child: const Icon(Icons.grass, size: 16, color: Colors.white),
                            ),
                          ),
                        );
                      }).toList(),
                    ),
                  ],
                ),

                // Tâm ghim cố định ở giữa bản đồ (kéo bản đồ vệ tinh để đặt ghim chuẩn từng gốc cây)
                IgnorePointer(
                  child: Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                          decoration: BoxDecoration(
                            color: Colors.black87,
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: Text(
                            '${_pinCenter.latitude.toStringAsFixed(6)}, ${_pinCenter.longitude.toStringAsFixed(6)}',
                            style: const TextStyle(color: Colors.amberAccent, fontSize: 11),
                          ),
                        ),
                        const Icon(
                          Icons.location_pin,
                          size: 42,
                          color: Colors.amber,
                          shadows: [Shadow(color: Colors.black87, blurRadius: 6)],
                        ),
                        const SizedBox(height: 24),
                      ],
                    ),
                  ),
                ),

                if (_isLoadingMap)
                  const Positioned(
                    top: 10,
                    right: 10,
                    child: CircularProgressIndicator(),
                  ),
              ],
            ),
          ),

          // Bảng điều khiển thao tác thực địa (PORTABLE / FIXED + Dựng diện tích)
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: Colors.white,
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withValues(alpha: 0.08),
                  blurRadius: 8,
                  offset: const Offset(0, -2),
                ),
              ],
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                Row(
                  children: [
                    SegmentedButton<String>(
                      segments: const [
                        ButtonSegment(value: 'PORTABLE', label: Text('Di động')),
                        ButtonSegment(value: 'FIXED', label: Text('Cố định')),
                      ],
                      selected: {_deployMode},
                      onSelectionChanged: (s) => setState(() => _deployMode = s.first),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: TextField(
                        controller: _labelController,
                        decoration: const InputDecoration(
                          hintText: 'Nhãn điểm (vd: Góc A)',
                          isDense: true,
                          border: OutlineInputBorder(),
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 8),
                Row(
                  children: [
                    Expanded(
                      child: OutlinedButton.icon(
                        onPressed: _startHighAccuracyGps,
                        icon: Icon(_isSamplingGps ? Icons.stop : Icons.my_location),
                        label: Text(_isSamplingGps ? 'Dừng GPS' : 'Định vị GPS'),
                      ),
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      flex: 2,
                      child: ElevatedButton.icon(
                        style: ElevatedButton.styleFrom(
                          backgroundColor: const Color(0xFF1B5E20),
                          foregroundColor: Colors.white,
                        ),
                        onPressed: _isSubmitting ? null : _confirmPinLocation,
                        icon: const Icon(Icons.push_pin),
                        label: Text(
                          _deployMode == 'FIXED'
                              ? 'Cập nhật vị trí thiết bị'
                              : 'Xác nhận chốt điểm',
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 6),
                Row(
                  children: [
                    DropdownButton<String>(
                      value: _boundaryMode,
                      isDense: true,
                      items: const [
                        DropdownMenuItem(value: 'convex_hull', child: Text('Bao lồi')),
                        DropdownMenuItem(value: 'ordered', child: Text('Theo thứ tự')),
                      ],
                      onChanged: (v) {
                        if (v != null) setState(() => _boundaryMode = v);
                      },
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: TextButton.icon(
                        onPressed: _isSubmitting ? null : _rebuildBoundary,
                        icon: const Icon(Icons.polyline),
                        label: const Text('Tạo / Cập nhật bản đồ diện tích'),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
