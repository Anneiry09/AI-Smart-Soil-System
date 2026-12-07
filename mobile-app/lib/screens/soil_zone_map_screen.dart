import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:geolocator/geolocator.dart';
import 'package:intl/intl.dart';
import 'package:latlong2/latlong.dart';

import '../models/soil_data.dart';
import '../models/soil_zone_map.dart';
import '../services/api_service.dart';

class SoilZoneMapScreen extends StatefulWidget {
  final SoilData? latestData;
  final String selectedNode;

  const SoilZoneMapScreen({
    super.key,
    required this.latestData,
    required this.selectedNode,
  });

  @override
  State<SoilZoneMapScreen> createState() => _SoilZoneMapScreenState();
}

class _SoilZoneMapScreenState extends State<SoilZoneMapScreen> {
  final MapController _mapController = MapController();
  List<SoilZoneMapData> _zones = [];
  String _selectedZoneName = '';
  String _metricLayer = 'severity'; // severity | ph | ec | moisture
  bool _isSatellite = true;
  bool _isPickMode = false;
  bool _isLoading = true;
  bool _isLocating = false;
  LatLng? _currentGps;

  @override
  void initState() {
    super.initState();
    _loadZones();
  }

  Future<void> _loadZones({bool moveCamera = true}) async {
    if (!mounted) return;
    setState(() => _isLoading = true);
    final zones = await ApiService.fetchZonesMap();
    if (!mounted) return;
    setState(() {
      _zones = zones;
      if (_selectedZoneName.isNotEmpty &&
          !zones.any((z) => z.zoneName == _selectedZoneName)) {
        _selectedZoneName = '';
      }
      _isLoading = false;
    });

    if (moveCamera && zones.isNotEmpty) {
      final focus = _visibleZones.first;
      WidgetsBinding.instance.addPostFrameCallback((_) {
        if (mounted) {
          _mapController.move(focus.centroid, 18.0);
        }
      });
    }
  }

  List<SoilZoneMapData> get _visibleZones {
    if (_selectedZoneName.isEmpty) return _zones;
    return _zones.where((z) => z.zoneName == _selectedZoneName).toList();
  }

  Future<Position?> _acquirePhoneGps({bool showFeedback = true}) async {
    setState(() => _isLocating = true);
    try {
      final serviceEnabled = await Geolocator.isLocationServiceEnabled();
      if (!serviceEnabled) {
        if (showFeedback && mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Vui lòng bật Định vị (GPS) trên điện thoại để lấy vị trí cắm đo!'),
            ),
          );
        }
        return null;
      }

      var permission = await Geolocator.checkPermission();
      if (permission == LocationPermission.denied) {
        permission = await Geolocator.requestPermission();
      }
      if (permission == LocationPermission.denied ||
          permission == LocationPermission.deniedForever) {
        if (showFeedback && mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(
              content: Text('Chưa cấp quyền vị trí. Bạn vẫn có thể bật chế độ chấm điểm thủ công trên bản đồ!'),
            ),
          );
        }
        return null;
      }

      final pos = await Geolocator.getCurrentPosition(
        locationSettings: const LocationSettings(
          accuracy: LocationAccuracy.high,
          timeLimit: Duration(seconds: 8),
        ),
      );
      if (mounted) {
        setState(() {
          _currentGps = LatLng(pos.latitude, pos.longitude);
        });
      }
      return pos;
    } catch (_) {
      if (showFeedback && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Không bắt được sóng GPS trong nhà. Hãy dùng chế độ "Chấm điểm" trên bản đồ!'),
          ),
        );
      }
      return null;
    } finally {
      if (mounted) setState(() => _isLocating = false);
    }
  }

  Color _pointColor(GeoSoilPoint pt) {
    switch (_metricLayer) {
      case 'ph':
        if (pt.ph < 5.0 || pt.ph > 8.0) return const Color(0xFFDC2626);
        if (pt.ph < 5.8 || pt.ph > 7.2) return const Color(0xFFF59E0B);
        return const Color(0xFF16A34A);
      case 'ec':
        if (pt.ec >= 1500) return const Color(0xFFDC2626);
        if (pt.ec >= 1000) return const Color(0xFFF59E0B);
        return const Color(0xFF16A34A);
      case 'moisture':
        if (pt.moisture < 28 || pt.moisture > 78) return const Color(0xFFDC2626);
        if (pt.moisture < 38 || pt.moisture > 68) return const Color(0xFFF59E0B);
        return const Color(0xFF2563EB);
      default:
        if (pt.severityLevel == 'critical') return const Color(0xFFDC2626);
        if (pt.severityLevel == 'warning') return const Color(0xFFF59E0B);
        return const Color(0xFF16A34A);
    }
  }

  String _pointBadgeText(GeoSoilPoint pt) {
    switch (_metricLayer) {
      case 'ph':
        return 'pH ${pt.ph.toStringAsFixed(1)}';
      case 'ec':
        return '${pt.ec.toInt()}';
      case 'moisture':
        return '${pt.moisture.toStringAsFixed(0)}%';
      default:
        return 'pH ${pt.ph.toStringAsFixed(1)}';
    }
  }

  Color _zonePolygonColor(SoilZoneMapData zone) {
    if (zone.healthStatus.contains('cục bộ')) return const Color(0xFFEF4444);
    if (zone.healthStatus.contains('theo dõi')) return const Color(0xFFF59E0B);
    return const Color(0xFF10B981);
  }

  @override
  Widget build(BuildContext context) {
    final visible = _visibleZones;
    final focusZone = visible.isNotEmpty ? visible.first : null;

    final polygons = <Polygon>[];
    final polylines = <Polyline>[];
    final heatCircles = <CircleMarker>[];
    final markers = <Marker>[];

    for (final z in visible) {
      final polyColor = _zonePolygonColor(z);
      if (z.boundaryPolygon.length >= 3) {
        polygons.add(
          Polygon(
            points: z.boundaryPolygon,
            color: polyColor.withAlpha(42),
            borderColor: polyColor,
            borderStrokeWidth: 2.5,
          ),
        );
      } else if (z.boundaryPolygon.length == 2) {
        polylines.add(
          Polyline(
            points: z.boundaryPolygon,
            color: polyColor,
            strokeWidth: 3.0,
          ),
        );
      }

      for (int i = 0; i < z.points.length; i++) {
        final pt = z.points[i];
        final c = _pointColor(pt);
        heatCircles.add(
          CircleMarker(
            point: pt.latLng,
            radius: 10,
            useRadiusInMeter: true,
            color: c.withAlpha(72),
            borderStrokeWidth: 0,
          ),
        );
        markers.add(
          Marker(
            point: pt.latLng,
            width: 78,
            height: 48,
            child: GestureDetector(
              onTap: () => _showPointDetailSheet(pt),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Container(
                    padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                    decoration: BoxDecoration(
                      color: Colors.white.withAlpha(235),
                      borderRadius: BorderRadius.circular(8),
                      border: Border.all(color: c, width: 1.2),
                      boxShadow: const [BoxShadow(color: Colors.black26, blurRadius: 3)],
                    ),
                    child: Text(
                      '#${i + 1} ${_pointBadgeText(pt)}',
                      style: TextStyle(
                        fontSize: 9.5,
                        fontWeight: FontWeight.w800,
                        color: c,
                      ),
                    ),
                  ),
                  const SizedBox(height: 2),
                  Container(
                    width: 16,
                    height: 16,
                    decoration: BoxDecoration(
                      color: c,
                      shape: BoxShape.circle,
                      border: Border.all(color: Colors.white, width: 2.2),
                      boxShadow: const [BoxShadow(color: Colors.black38, blurRadius: 4)],
                    ),
                  ),
                ],
              ),
            ),
          ),
        );
      }
    }

    if (_currentGps != null) {
      markers.add(
        Marker(
          point: _currentGps!,
          width: 30,
          height: 30,
          child: Container(
            decoration: BoxDecoration(
              color: const Color(0xFF2563EB).withAlpha(60),
              shape: BoxShape.circle,
            ),
            child: Center(
              child: Container(
                width: 14,
                height: 14,
                decoration: BoxDecoration(
                  color: const Color(0xFF2563EB),
                  shape: BoxShape.circle,
                  border: Border.all(color: Colors.white, width: 2.5),
                ),
              ),
            ),
          ),
        ),
      );
    }

    return Scaffold(
      backgroundColor: const Color(0xFFF3F6F4),
      appBar: AppBar(
        backgroundColor: const Color(0xFF1B5E20),
        foregroundColor: Colors.white,
        elevation: 0,
        title: const Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text(
              'Bản Đồ Khu Vực Đo (GPS)',
              style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
            ),
            Text(
              'Tự động vẽ ranh giới & phân vùng thổ nhưỡng',
              style: TextStyle(fontSize: 11, color: Colors.white70),
            ),
          ],
        ),
        actions: [
          IconButton(
            icon: Icon(_isSatellite ? Icons.map_outlined : Icons.satellite_alt),
            tooltip: _isSatellite ? 'Chuyển bản đồ đường phố' : 'Chuyển ảnh vệ tinh',
            onPressed: () => setState(() => _isSatellite = !_isSatellite),
          ),
          IconButton(
            icon: const Icon(Icons.refresh),
            tooltip: 'Tải lại bản đồ',
            onPressed: () => _loadZones(moveCamera: true),
          ),
        ],
      ),
      body: Column(
        children: [
          // 1. THANH CHỌN LỚP CHỈ SỐ & KHU VỰC
          Container(
            color: Colors.white,
            padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  child: Row(
                    children: [
                      _buildLayerChip('severity', 'Tình trạng'),
                      const SizedBox(width: 6),
                      _buildLayerChip('ph', 'Độ chua pH'),
                      const SizedBox(width: 6),
                      _buildLayerChip('ec', 'Độ mặn EC'),
                      const SizedBox(width: 6),
                      _buildLayerChip('moisture', 'Độ ẩm %'),
                      const SizedBox(width: 8),
                      ActionChip(
                        avatar: Icon(
                          Icons.add_location_alt_outlined,
                          size: 16,
                          color: _isPickMode ? Colors.white : const Color(0xFF2E7D32),
                        ),
                        label: Text(
                          _isPickMode ? 'Đang chấm điểm' : 'Chấm điểm',
                          style: TextStyle(
                            fontSize: 11.5,
                            fontWeight: FontWeight.bold,
                            color: _isPickMode ? Colors.white : const Color(0xFF2E7D32),
                          ),
                        ),
                        backgroundColor:
                            _isPickMode ? const Color(0xFF2E7D32) : const Color(0xFFE8F5E9),
                        onPressed: () {
                          setState(() => _isPickMode = !_isPickMode);
                          if (_isPickMode) {
                            ScaffoldMessenger.of(context).showSnackBar(
                              const SnackBar(
                                duration: Duration(seconds: 2),
                                content: Text('Chạm vào vị trí bất kỳ trên bản đồ để ghim điểm đo mới!'),
                              ),
                            );
                          }
                        },
                      ),
                    ],
                  ),
                ),
                if (_zones.isNotEmpty) ...[
                  const SizedBox(height: 6),
                  SingleChildScrollView(
                    scrollDirection: Axis.horizontal,
                    child: Row(
                      children: [
                        _buildZoneFilterPill('', 'Tất cả (${_zones.length} vùng)'),
                        ..._zones.map(
                          (z) => Padding(
                            padding: const EdgeInsets.only(left: 6),
                            child: _buildZoneFilterPill(
                              z.zoneName,
                              '${z.zoneName} (${z.pointCount} điểm)',
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),

          // 2. BẢN ĐỒ TƯƠNG TÁC FLUTTER_MAP
          Expanded(
            child: Stack(
              children: [
                FlutterMap(
                  mapController: _mapController,
                  options: MapOptions(
                    initialCenter: focusZone?.centroid ?? const LatLng(10.9465, 107.0185),
                    initialZoom: 18.0,
                    maxZoom: 20.0,
                    onTap: (tapPosition, latLng) {
                      if (_isPickMode) {
                        _showAddGeoSampleSheet(latLng, accuracyM: null);
                      }
                    },
                  ),
                  children: [
                    TileLayer(
                      urlTemplate: _isSatellite
                          ? 'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}'
                          : 'https://tile.openstreetmap.org/{z}/{x}/{y}.png',
                      userAgentPackageName: 'com.example.smart_soil_app',
                      maxNativeZoom: 19,
                    ),
                    if (polygons.isNotEmpty) PolygonLayer(polygons: polygons),
                    if (polylines.isNotEmpty) PolylineLayer(polylines: polylines),
                    if (heatCircles.isNotEmpty) CircleLayer(circles: heatCircles),
                    if (markers.isNotEmpty) MarkerLayer(markers: markers),
                  ],
                ),

                if (_isLoading)
                  const Positioned(
                    top: 12,
                    left: 0,
                    right: 0,
                    child: Center(
                      child: Card(
                        child: Padding(
                          padding: EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              SizedBox(
                                width: 16,
                                height: 16,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              ),
                              SizedBox(width: 8),
                              Text('Đang tải bản đồ khu vực...', style: TextStyle(fontSize: 12)),
                            ],
                          ),
                        ),
                      ),
                    ),
                  ),

                // Nút tạo bộ điểm Demo khi chưa có dữ liệu GPS
                if (!_isLoading && _zones.isEmpty)
                  Positioned(
                    top: 14,
                    left: 16,
                    right: 16,
                    child: Card(
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                      child: Padding(
                        padding: const EdgeInsets.all(14),
                        child: Column(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            const Text(
                              'Chưa có điểm đo GPS nào trên bản đồ',
                              style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13.5),
                            ),
                            const SizedBox(height: 6),
                            const Text(
                              'Bạn có thể bấm "GPS của tôi" để cắm đo ngoài vườn, bật "Chấm điểm" trên bản đồ, hoặc tạo nhanh 6 điểm demo Lô A2.',
                              textAlign: TextAlign.center,
                              style: TextStyle(fontSize: 12, color: Colors.black54),
                            ),
                            const SizedBox(height: 10),
                            ElevatedButton.icon(
                              onPressed: () async {
                                final ok = await ApiService.seedDemoZonePoints();
                                if (ok) {
                                  await _loadZones(moveCamera: true);
                                }
                              },
                              style: ElevatedButton.styleFrom(
                                backgroundColor: const Color(0xFF2E7D32),
                                foregroundColor: Colors.white,
                              ),
                              icon: const Icon(Icons.auto_awesome, size: 17),
                              label: const Text('Tạo 6 điểm demo Lô A2'),
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),

                // Nút nổi lấy GPS thật + cắm điểm ngay vị trí đang đứng
                Positioned(
                  right: 14,
                  bottom: 14,
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      FloatingActionButton.small(
                        heroTag: 'btn-my-gps',
                        backgroundColor: Colors.white,
                        foregroundColor: const Color(0xFF2563EB),
                        onPressed: _isLocating
                            ? null
                            : () async {
                                final pos = await _acquirePhoneGps();
                                if (pos != null && mounted) {
                                  _mapController.move(
                                    LatLng(pos.latitude, pos.longitude),
                                    18.5,
                                  );
                                }
                              },
                        child: _isLocating
                            ? const SizedBox(
                                width: 18,
                                height: 18,
                                child: CircularProgressIndicator(strokeWidth: 2),
                              )
                            : const Icon(Icons.my_location),
                      ),
                      const SizedBox(height: 8),
                      FloatingActionButton.extended(
                        heroTag: 'btn-pin-here',
                        backgroundColor: const Color(0xFF2E7D32),
                        foregroundColor: Colors.white,
                        icon: const Icon(Icons.pin_drop_outlined, size: 19),
                        label: const Text(
                          'Cắm đo tại đây',
                          style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.bold),
                        ),
                        onPressed: () async {
                          final pos = await _acquirePhoneGps(showFeedback: false);
                          if (!mounted) return;
                          final target = pos != null
                              ? LatLng(pos.latitude, pos.longitude)
                              : _mapController.camera.center;
                          _showAddGeoSampleSheet(
                            target,
                            accuracyM: pos?.accuracy,
                          );
                        },
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),

          // 3. THẺ TỔNG HỢP KHU VỰC & ĐIỂM BẤT ỔN NHẤT (HOTSPOT)
          if (focusZone != null)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.fromLTRB(14, 10, 14, 10),
              decoration: const BoxDecoration(
                color: Colors.white,
                border: Border(top: BorderSide(color: Color(0xFFE2E8F0))),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          focusZone.zoneName,
                          style: const TextStyle(
                            fontWeight: FontWeight.bold,
                            fontSize: 13.5,
                            color: Color(0xFF0F172A),
                          ),
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      Container(
                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                        decoration: BoxDecoration(
                          color: _zonePolygonColor(focusZone).withAlpha(25),
                          borderRadius: BorderRadius.circular(99),
                        ),
                        child: Text(
                          '${focusZone.pointCount} điểm • ~${focusZone.areaM2.toStringAsFixed(0)} m²',
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.bold,
                            color: _zonePolygonColor(focusZone),
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    'TB khu vực: pH ${focusZone.avgPh?.toStringAsFixed(1) ?? "--"} • EC ${focusZone.avgEc?.toInt() ?? 0} µS • Ẩm ${focusZone.avgMoisture?.toStringAsFixed(1) ?? "--"}% • ${focusZone.healthStatus}',
                    style: TextStyle(fontSize: 11.5, color: Colors.grey.shade700),
                  ),
                  if (focusZone.hotspotPoint != null) ...[
                    const SizedBox(height: 6),
                    InkWell(
                      onTap: () {
                        final hp = focusZone.hotspotPoint!;
                        _mapController.move(hp.latLng, 19.0);
                        _showPointDetailSheet(hp);
                      },
                      borderRadius: BorderRadius.circular(8),
                      child: Container(
                        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                        decoration: BoxDecoration(
                          color: const Color(0xFFFEF2F2),
                          borderRadius: BorderRadius.circular(8),
                          border: Border.all(color: const Color(0xFFFECACA)),
                        ),
                        child: Row(
                          children: [
                            const Icon(Icons.warning_amber_rounded,
                                color: Color(0xFFDC2626), size: 17),
                            const SizedBox(width: 6),
                            Expanded(
                              child: Text(
                                'Cần chú ý nhất: ${focusZone.hotspotPoint!.pointLabel} (pH ${focusZone.hotspotPoint!.ph.toStringAsFixed(1)}, EC ${focusZone.hotspotPoint!.ec.toInt()})',
                                style: const TextStyle(
                                  fontSize: 11.5,
                                  fontWeight: FontWeight.w600,
                                  color: Color(0xFF991B1B),
                                ),
                                overflow: TextOverflow.ellipsis,
                              ),
                            ),
                            const Icon(Icons.chevron_right, size: 16, color: Color(0xFFDC2626)),
                          ],
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
        ],
      ),
    );
  }

  Widget _buildLayerChip(String code, String label) {
    final active = _metricLayer == code;
    return ChoiceChip(
      label: Text(
        label,
        style: TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.bold,
          color: active ? Colors.white : const Color(0xFF334155),
        ),
      ),
      selected: active,
      selectedColor: const Color(0xFF1B5E20),
      backgroundColor: const Color(0xFFF1F5F9),
      showCheckmark: false,
      materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
      onSelected: (_) => setState(() => _metricLayer = code),
    );
  }

  Widget _buildZoneFilterPill(String zoneKey, String label) {
    final active = _selectedZoneName == zoneKey;
    return FilterChip(
      label: Text(
        label,
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.w600,
          color: active ? Colors.white : const Color(0xFF1E293B),
        ),
      ),
      selected: active,
      selectedColor: const Color(0xFF2563EB),
      backgroundColor: const Color(0xFFF8FAFC),
      showCheckmark: false,
      materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
      onSelected: (_) {
        setState(() => _selectedZoneName = zoneKey);
        if (_visibleZones.isNotEmpty) {
          _mapController.move(_visibleZones.first.centroid, 18.0);
        }
      },
    );
  }

  void _showPointDetailSheet(GeoSoilPoint pt) {
    final timeFmt = DateFormat('dd/MM/yyyy HH:mm');
    final c = _pointColor(pt);
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) {
        return Padding(
          padding: const EdgeInsets.fromLTRB(18, 14, 18, 22),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  Container(
                    width: 12,
                    height: 12,
                    decoration: BoxDecoration(color: c, shape: BoxShape.circle),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      pt.pointLabel,
                      style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
                    ),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close),
                    onPressed: () => Navigator.pop(ctx),
                  ),
                ],
              ),
              Text(
                '${pt.zoneName} • GPS: ${pt.latitude.toStringAsFixed(5)}, ${pt.longitude.toStringAsFixed(5)}',
                style: TextStyle(fontSize: 12, color: Colors.grey.shade600),
              ),
              if (pt.createdAt != null)
                Text(
                  'Đo lúc: ${timeFmt.format(pt.createdAt!)} • ${pt.sampleTypeLabel}',
                  style: TextStyle(fontSize: 11.5, color: Colors.grey.shade600),
                ),
              const Divider(height: 18),
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  _metricTile('pH', pt.ph.toStringAsFixed(1)),
                  _metricTile('EC', '${pt.ec.toInt()} µS'),
                  _metricTile('Độ ẩm', '${pt.moisture.toStringAsFixed(1)}%'),
                  _metricTile('Nhiệt', '${pt.temperature.toStringAsFixed(1)}°C'),
                ],
              ),
              const SizedBox(height: 10),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: pt.tags
                    .map(
                      (t) => Chip(
                        label: Text(t, style: const TextStyle(fontSize: 11, fontWeight: FontWeight.bold)),
                        backgroundColor: c.withAlpha(22),
                        side: BorderSide(color: c.withAlpha(80)),
                        materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                      ),
                    )
                    .toList(),
              ),
              if (pt.note != null && pt.note!.isNotEmpty) ...[
                const SizedBox(height: 10),
                Text('Ghi chú: ${pt.note!}', style: const TextStyle(fontSize: 12.5)),
              ],
            ],
          ),
        );
      },
    );
  }

  Widget _metricTile(String lbl, String val) {
    return Column(
      children: [
        Text(lbl, style: TextStyle(fontSize: 11, color: Colors.grey.shade600)),
        const SizedBox(height: 2),
        Text(val, style: const TextStyle(fontSize: 14, fontWeight: FontWeight.bold)),
      ],
    );
  }

  void _showAddGeoSampleSheet(LatLng coord, {double? accuracyM}) {
    final defaultZone = _selectedZoneName.isNotEmpty
        ? _selectedZoneName
        : (_zones.isNotEmpty ? _zones.first.zoneName : 'Lô A2 - Vườn Sầu Riêng Đồng Nai');
    final zoneCtrl = TextEditingController(text: defaultZone);
    final pointCtrl = TextEditingController(
      text: 'Điểm #${(_zones.isNotEmpty ? _zones.first.pointCount : 0) + 1}',
    );
    final noteCtrl = TextEditingController();
    bool saving = false;

    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (sheetCtx) {
        return StatefulBuilder(
          builder: (ctx, setModalState) {
            final inset = MediaQuery.of(ctx).viewInsets.bottom;
            final d = widget.latestData;
            return Padding(
              padding: EdgeInsets.fromLTRB(18, 14, 18, inset + 18),
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        const Text(
                          'Ghim Điểm Đo Vào Bản Đồ',
                          style: TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
                        ),
                        IconButton(
                          icon: const Icon(Icons.close),
                          onPressed: () => Navigator.pop(sheetCtx),
                        ),
                      ],
                    ),
                    Container(
                      width: double.infinity,
                      padding: const EdgeInsets.all(10),
                      decoration: BoxDecoration(
                        color: const Color(0xFFEFF6FF),
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(color: const Color(0xFFBFDBFE)),
                      ),
                      child: Text(
                        'Tọa độ: ${coord.latitude.toStringAsFixed(6)}, ${coord.longitude.toStringAsFixed(6)}'
                        '${accuracyM != null ? " (±${accuracyM.toStringAsFixed(1)}m)" : " (Chấm trên bản đồ)"}',
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.bold,
                          color: Color(0xFF1E40AF),
                        ),
                      ),
                    ),
                    if (d != null) ...[
                      const SizedBox(height: 8),
                      Text(
                        'Chỉ số cảm biến: pH ${d.ph.toStringAsFixed(1)} • EC ${d.ec.toInt()} µS • Ẩm ${d.moisture.toStringAsFixed(1)}% • ${d.temperature.toStringAsFixed(1)}°C',
                        style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFF166534)),
                      ),
                    ],
                    const SizedBox(height: 12),
                    TextField(
                      controller: zoneCtrl,
                      decoration: InputDecoration(
                        labelText: 'Tên khu vực / Lô vườn (gom thành bản đồ) *',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: pointCtrl,
                      decoration: InputDecoration(
                        labelText: 'Tên điểm cắm cảm biến *',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: noteCtrl,
                      maxLines: 2,
                      decoration: InputDecoration(
                        labelText: 'Ghi chú tại điểm đo',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 14),
                    SizedBox(
                      width: double.infinity,
                      height: 45,
                      child: ElevatedButton.icon(
                        onPressed: saving
                            ? null
                            : () async {
                                final zName = zoneCtrl.text.trim();
                                if (zName.isEmpty) return;
                                setModalState(() => saving = true);
                                try {
                                  final saved = await ApiService.recordMeasurementSample(
                                    farmOwner: zName,
                                    zoneName: zName,
                                    pointLabel: pointCtrl.text.trim(),
                                    latitude: coord.latitude,
                                    longitude: coord.longitude,
                                    gpsAccuracyM: accuracyM,
                                    sampleType: 'field_soil',
                                    deviceId: d?.deviceId ?? widget.selectedNode,
                                    environmentDetail: 'Đo định vị GPS trên bản đồ khu vực',
                                    note: noteCtrl.text.trim(),
                                    liveData: d,
                                  );
                                  if (sheetCtx.mounted) Navigator.pop(sheetCtx);
                                  if (!mounted) return;
                                  setState(() {
                                    _isPickMode = false;
                                    _selectedZoneName = zName;
                                  });
                                  await _loadZones(moveCamera: true);
                                  if (!mounted) return;
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(
                                      backgroundColor: const Color(0xFF2E7D32),
                                      content: Text(
                                        'Đã ghim điểm #${saved.id} vào "$zName" • Bản đồ khu vực đã tự động cập nhật!',
                                      ),
                                    ),
                                  );
                                } catch (e) {
                                  setModalState(() => saving = false);
                                  if (!mounted) return;
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(
                                      backgroundColor: Colors.red.shade700,
                                      content: Text('Lỗi lưu điểm GPS: $e'),
                                    ),
                                  );
                                }
                              },
                        style: ElevatedButton.styleFrom(
                          backgroundColor: const Color(0xFF2E7D32),
                          foregroundColor: Colors.white,
                          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                        ),
                        icon: const Icon(Icons.save_outlined),
                        label: Text(
                          saving ? 'Đang lưu lên Dual-DB...' : 'Lưu Điểm & Vẽ Bản Đồ Khu Vực',
                          style: const TextStyle(fontWeight: FontWeight.bold),
                        ),
                      ),
                    ),
                  ],
                ),
              ),
            );
          },
        );
      },
    ).whenComplete(() {
      zoneCtrl.dispose();
      pointCtrl.dispose();
      noteCtrl.dispose();
    });
  }
}

