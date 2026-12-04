import 'dart:async';
import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/ai_recommendation.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../services/api_service.dart';
import '../widgets/ai_diagnosis_card.dart';
import '../widgets/esp32_control_card.dart';
import '../widgets/session_control_card.dart';
import 'soil_map_screen.dart';

class DashboardScreen extends StatefulWidget {
  const DashboardScreen({super.key});

  @override
  State<DashboardScreen> createState() => _DashboardScreenState();
}

class _DashboardScreenState extends State<DashboardScreen> {
  SoilData? _latestData;
  List<SoilData> _history = [];
  List<RawSoilData> _rawHistory = [];
  DeviceControlState? _controlState;
  bool _isControlBusy = false;
  int _historyTabIndex = 0; // 0: Đã tính trung vị, 1: Dữ liệu thô
  AiRecommendation? _aiRecommendation;
  MeasurementSession? _activeSession;
  bool _isSessionBusy = false;
  bool _isLoading = true;
  String? _errorMessage;
  Timer? _autoRefreshTimer;
  bool _isAutoRefresh = true;

  @override
  void initState() {
    super.initState();
    _loadData();
    _startTimer();
  }

  @override
  void dispose() {
    _autoRefreshTimer?.cancel();
    super.dispose();
  }

  void _startTimer() {
    _autoRefreshTimer?.cancel();
    if (_isAutoRefresh) {
      _autoRefreshTimer = Timer.periodic(const Duration(seconds: 5), (_) {
        _loadData(silent: true);
      });
    }
  }

  void _toggleAutoRefresh() {
    setState(() {
      _isAutoRefresh = !_isAutoRefresh;
      _startTimer();
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(_isAutoRefresh ? 'Đã bật tự động làm mới mỗi 5s' : 'Đã tắt tự động làm mới'),
        duration: const Duration(seconds: 1),
      ),
    );
  }

  Future<void> _loadData({bool silent = false}) async {
    if (!silent) {
      setState(() {
        _isLoading = true;
        _errorMessage = null;
      });
    }

    try {
      final latest = await ApiService.fetchLatestTelemetry();
      final history = await ApiService.fetchTelemetryHistory(limit: 12);
      final aiRec = await ApiService.fetchAiRecommendation();
      MeasurementSession? activeSess;
      DeviceControlState? ctrlState;
      List<RawSoilData> rawList = _rawHistory;
      try {
        final sessions = await ApiService.fetchSessions();
        activeSess = sessions.where((s) => s.isActive).firstOrNull;
      } catch (_) {}
      try {
        ctrlState = await ApiService.fetchDeviceControl();
      } catch (_) {}
      try {
        rawList = await ApiService.fetchRawTelemetryHistory(limit: 25);
      } catch (_) {}

      if (mounted) {
        setState(() {
          _latestData = latest;
          _history = history;
          _rawHistory = rawList;
          _controlState = ctrlState;
          _aiRecommendation = aiRec;
          _activeSession = activeSess;
          _isLoading = false;
          _errorMessage = null;
        });
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          if (_latestData == null) {
            _errorMessage = e.toString().replaceAll('Exception: ', '');
          }
          _isLoading = false;
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final timeFormat = DateFormat('HH:mm:ss - dd/MM/yyyy');

    return Scaffold(
      backgroundColor: const Color(0xFFF4F7F5),
      appBar: AppBar(
        title: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Text(
              'AI Smart Soil System',
              style: TextStyle(fontWeight: FontWeight.bold, fontSize: 18),
            ),
            Text(
              'Hệ Thống Giám Sát Nông Nghiệp Thời Gian Thực',
              style: TextStyle(fontSize: 12, color: Colors.green.shade100),
            ),
          ],
        ),
        backgroundColor: const Color(0xFF1B5E20),
        foregroundColor: Colors.white,
        elevation: 2,
        actions: [
          IconButton(
            tooltip: 'Bản đồ khu đất & Chốt điểm GPS',
            icon: const Icon(Icons.map_outlined),
            onPressed: () {
              Navigator.of(context).push(
                MaterialPageRoute(
                  builder: (_) => const SoilMapScreen(),
                ),
              );
            },
          ),
          IconButton(
            tooltip: _isAutoRefresh ? 'Đang tự làm mới (5s)' : 'Tự làm mới đang tắt',
            icon: Icon(
              _isAutoRefresh ? Icons.sync : Icons.sync_disabled,
              color: _isAutoRefresh ? Colors.lightGreenAccent : Colors.white60,
            ),
            onPressed: _toggleAutoRefresh,
          ),
          IconButton(
            tooltip: 'Làm mới ngay',
            icon: const Icon(Icons.refresh),
            onPressed: () => _loadData(),
          ),
        ],
      ),
      body: RefreshIndicator(
        onRefresh: () => _loadData(),
        color: const Color(0xFF1B5E20),
        child: _isLoading && _latestData == null
            ? const Center(
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    CircularProgressIndicator(color: Color(0xFF1B5E20)),
                    SizedBox(height: 16),
                    Text('Đang kết nối tới máy chủ VPS...'),
                  ],
                ),
              )
            : _errorMessage != null && _latestData == null
                ? Center(
                    child: Padding(
                      padding: const EdgeInsets.all(24.0),
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          const Icon(Icons.cloud_off, size: 64, color: Colors.redAccent),
                          const SizedBox(height: 16),
                          Text(
                            _errorMessage!,
                            textAlign: TextAlign.center,
                            style: const TextStyle(color: Colors.redAccent, fontSize: 15),
                          ),
                          const SizedBox(height: 20),
                          ElevatedButton.icon(
                            style: ElevatedButton.styleFrom(
                              backgroundColor: const Color(0xFF1B5E20),
                              foregroundColor: Colors.white,
                            ),
                            icon: const Icon(Icons.refresh),
                            label: const Text('Thử kết nối lại'),
                            onPressed: () => _loadData(),
                          ),
                        ],
                      ),
                    ),
                  )
                : ListView(
                    padding: const EdgeInsets.all(16.0),
                    children: [
                      // Card trạng thái thiết bị & Thời gian
                      _buildHeaderCard(_latestData!, timeFormat),
                      const SizedBox(height: 12),

                      // Thẻ điều khiển ESP32 (Môi trường đo + Bật liên tục / Đo 1 lô 10 mẫu / Tắt)
                      Esp32ControlCard(
                        state: _controlState,
                        isBusy: _isControlBusy,
                        onCommand: (action, targetCount, envType, envLabel) async {
                          final messenger = ScaffoldMessenger.of(context);
                          setState(() => _isControlBusy = true);
                          try {
                            final next = await ApiService.sendDeviceControl(
                              deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
                              action: action,
                              targetSampleCount: targetCount,
                              environmentType: envType,
                              environmentLabel: envLabel,
                            );
                            if (mounted) {
                              setState(() => _controlState = next);
                              _loadData(silent: true);
                            }
                          } catch (e) {
                            if (mounted) {
                              messenger.showSnackBar(
                                SnackBar(
                                  content: Text(e.toString().replaceAll('Exception: ', '')),
                                  backgroundColor: Colors.red.shade700,
                                ),
                              );
                            }
                          } finally {
                            if (mounted) setState(() => _isControlBusy = false);
                          }
                        },
                      ),
                      const SizedBox(height: 16),

                      // Tiêu đề nhóm thông số
                      Row(
                        mainAxisAlignment: MainAxisAlignment.spaceBetween,
                        children: [
                          Text(
                            'Chỉ số Môi trường Đất',
                            style: theme.textTheme.titleMedium?.copyWith(
                              fontWeight: FontWeight.bold,
                              color: const Color(0xFF2E3E33),
                            ),
                          ),
                          if (_isAutoRefresh)
                            Row(
                              children: [
                                Container(
                                  width: 8,
                                  height: 8,
                                  decoration: const BoxDecoration(
                                    color: Colors.green,
                                    shape: BoxShape.circle,
                                  ),
                                ),
                                const SizedBox(width: 6),
                                const Text(
                                  'Live 5s',
                                  style: TextStyle(fontSize: 12, color: Colors.green, fontWeight: FontWeight.w600),
                                ),
                              ],
                            ),
                        ],
                      ),
                      const SizedBox(height: 10),

                      // Grid 4 chỉ số chính: Độ ẩm, Nhiệt độ, EC, pH
                      GridView.count(
                        crossAxisCount: 2,
                        crossAxisSpacing: 12,
                        mainAxisSpacing: 12,
                        shrinkWrap: true,
                        physics: const NeverScrollableScrollPhysics(),
                        childAspectRatio: 1.15,
                        children: [
                          _buildMetricCard(
                            title: 'Độ ẩm đất',
                            value: '${_latestData!.moisture.toStringAsFixed(1)}%',
                            status: _latestData!.moistureStatus,
                            statusColor: _latestData!.moistureColor,
                            icon: Icons.water_drop,
                            iconColor: Colors.blue,
                          ),
                          _buildMetricCard(
                            title: 'Nhiệt độ đất',
                            value: '${_latestData!.temperature.toStringAsFixed(1)}°C',
                            status: _latestData!.tempStatus,
                            statusColor: _latestData!.tempColor,
                            icon: Icons.thermostat,
                            iconColor: Colors.orange,
                          ),
                          _buildMetricCard(
                            title: 'Độ dẫn điện EC',
                            value: '${_latestData!.ec.toStringAsFixed(0)} µS/cm',
                            status: _latestData!.ecStatus,
                            statusColor: _latestData!.ecColor,
                            icon: Icons.bolt,
                            iconColor: Colors.amber.shade700,
                          ),
                          _buildMetricCard(
                            title: 'Độ chua pH',
                            value: _latestData!.ph.toStringAsFixed(1),
                            status: _latestData!.phStatus,
                            statusColor: _latestData!.phColor,
                            icon: Icons.science,
                            iconColor: Colors.purple,
                          ),
                        ],
                      ),
                      const SizedBox(height: 16),

                      // Nhóm chỉ số dinh dưỡng NPK
                      _buildNpkSection(_latestData!),
                      const SizedBox(height: 16),

                      // Chẩn đoán AI & Gợi ý chăm sóc
                      if (_aiRecommendation != null) ...[
                        AiDiagnosisCard(recommendation: _aiRecommendation!),
                        const SizedBox(height: 16),
                      ],

                      // Quản lý Phiên Đo Thực Tế
                      SessionControlCard(
                        activeSession: _activeSession,
                        isBusy: _isSessionBusy,
                        onStart: (name, envType) async {
                          setState(() => _isSessionBusy = true);
                          try {
                            final s = await ApiService.startSession(
                              deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
                              sessionName: name,
                              environmentType: envType,
                            );
                            if (mounted) setState(() => _activeSession = s);
                          } finally {
                            if (mounted) setState(() => _isSessionBusy = false);
                          }
                        },
                        onStop: (sid) async {
                          setState(() => _isSessionBusy = true);
                          try {
                            await ApiService.stopSession(sid);
                            if (mounted) setState(() => _activeSession = null);
                          } finally {
                            if (mounted) setState(() => _isSessionBusy = false);
                          }
                        },
                      ),
                      const SizedBox(height: 16),

                      // Danh sách lịch sử đo đạc gần đây
                      _buildHistorySection(_history, timeFormat),
                    ],
                  ),
      ),
    );
  }

  // Widget Header: Thông tin thiết bị & Thời gian đo
  Widget _buildHeaderCard(SoilData data, DateFormat formatter) {
    final isOnline = data.isOnline;
    final isFault = data.isFault;

    return Card(
      elevation: 1.5,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Row(
                  children: [
                    Icon(Icons.sensors, color: isOnline ? const Color(0xFF1B5E20) : Colors.red, size: 26),
                    const SizedBox(width: 8),
                    Text(
                      data.deviceId,
                      style: const TextStyle(fontSize: 16, fontWeight: FontWeight.bold),
                    ),
                  ],
                ),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                  decoration: BoxDecoration(
                    color: isOnline ? Colors.green.shade50 : Colors.red.shade50,
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: isOnline ? Colors.green.shade400 : Colors.red.shade400),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Container(
                        width: 7,
                        height: 7,
                        decoration: BoxDecoration(
                          color: isOnline ? Colors.green : Colors.red,
                          shape: BoxShape.circle,
                        ),
                      ),
                      const SizedBox(width: 5),
                      Text(
                        isOnline ? 'TRỰC TUYẾN' : 'NGOẠI TUYẾN',
                        style: TextStyle(
                          fontSize: 11,
                          color: isOnline ? Colors.green.shade800 : Colors.red.shade800,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
            const Divider(height: 18),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Row(
                  children: [
                    const Icon(Icons.access_time, size: 15, color: Colors.grey),
                    const SizedBox(width: 6),
                    Text(
                      'Bản ghi #${data.id ?? '---'} (${formatter.format(data.createdAt)})',
                      style: const TextStyle(color: Colors.grey, fontSize: 12),
                    ),
                  ],
                ),
              ],
            ),
            if (!isOnline) ...[
              const SizedBox(height: 10),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.amber.shade50,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.amber.shade300),
                ),
                child: Row(
                  children: [
                    Icon(Icons.info_outline, size: 18, color: Colors.amber.shade900),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'ESP32 đang tắt hoặc mất sóng. Đang hiển thị bản ghi lưu trữ cuối cùng.',
                        style: TextStyle(fontSize: 11, color: Colors.amber.shade900, fontWeight: FontWeight.w500),
                      ),
                    ),
                  ],
                ),
              ),
            ],
            if (isFault) ...[
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: Colors.red.shade50,
                  borderRadius: BorderRadius.circular(8),
                  border: Border.all(color: Colors.red.shade300),
                ),
                child: Row(
                  children: [
                    Icon(Icons.warning_amber_rounded, size: 18, color: Colors.red.shade900),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'Cảnh báo: Tín hiệu cảm biến bất thường (-40°C, 20.000 µS/cm). Hãy kiểm tra dây RS485 và nguồn 12V.',
                        style: TextStyle(fontSize: 11, color: Colors.red.shade900, fontWeight: FontWeight.w500),
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  // Widget hiển thị thẻ chỉ số từng ô
  Widget _buildMetricCard({
    required String title,
    required String value,
    required String status,
    required Color statusColor,
    required IconData icon,
    required Color iconColor,
  }) {
    return Card(
      elevation: 1,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(12.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  title,
                  style: const TextStyle(fontSize: 13, color: Colors.black87, fontWeight: FontWeight.w500),
                ),
                Icon(icon, color: iconColor, size: 22),
              ],
            ),
            Text(
              value,
              style: const TextStyle(fontSize: 22, fontWeight: FontWeight.bold, color: Color(0xFF1B2E23)),
            ),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 3),
              decoration: BoxDecoration(
                color: statusColor.withAlpha(30),
                borderRadius: BorderRadius.circular(6),
              ),
              child: Text(
                status,
                maxLines: 1,
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 11, color: statusColor, fontWeight: FontWeight.w600),
              ),
            ),
          ],
        ),
      ),
    );
  }

  // Widget Khối Dinh Dưỡng Đa Lượng N-P-K
  Widget _buildNpkSection(SoilData data) {
    return Card(
      elevation: 1,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            const Row(
              children: [
                Icon(Icons.grass, color: Colors.green, size: 20),
                SizedBox(width: 8),
                Text(
                  'Dinh dưỡng đa lượng N - P - K',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                ),
              ],
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: _buildNpkItem('Nitơ (N)', '${data.nitrogen.toStringAsFixed(0)} mg/kg', Colors.blue.shade700),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _buildNpkItem('Photpho (P)', '${data.phosphorus.toStringAsFixed(0)} mg/kg', Colors.amber.shade800),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: _buildNpkItem('Kali (K)', '${data.potassium.toStringAsFixed(0)} mg/kg', Colors.purple.shade700),
                ),
              ],
            ),
            const SizedBox(height: 8),
            const Text(
              '* Chỉ số NPK được nội suy dựa trên độ dẫn điện EC và độ ẩm của mẫu đất.',
              style: TextStyle(fontSize: 11, color: Colors.grey, fontStyle: FontStyle.italic),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildNpkItem(String label, String value, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 8),
      decoration: BoxDecoration(
        color: color.withAlpha(20),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: color.withAlpha(60)),
      ),
      child: Column(
        children: [
          Text(label, style: TextStyle(fontSize: 12, color: color, fontWeight: FontWeight.bold)),
          const SizedBox(height: 4),
          Text(
            value,
            style: TextStyle(fontSize: 14, fontWeight: FontWeight.bold, color: color),
          ),
        ],
      ),
    );
  }

  Future<void> _confirmDeleteSingleRaw(int rawId) async {
    final messenger = ScaffoldMessenger.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Xóa mẫu thô #$rawId?'),
        content: const Text('Bản ghi Trung vị đã chốt (nếu có) vẫn được giữ nguyên.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Hủy')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: Colors.red, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Xóa'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      await ApiService.deleteRawRecord(rawId);
      if (mounted) {
        messenger.showSnackBar(SnackBar(content: Text('Đã xóa mẫu thô #$rawId')));
        _loadData(silent: true);
      }
    } catch (e) {
      if (mounted) {
        messenger.showSnackBar(
          SnackBar(content: Text(e.toString().replaceAll('Exception: ', '')), backgroundColor: Colors.red.shade700),
        );
      }
    }
  }

  Future<void> _confirmDeleteBulkRaw(String scope) async {
    final messenger = ScaffoldMessenger.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(scope == 'all' ? 'Xóa toàn bộ cột thô?' : 'Xóa các mẫu đang gom dở?'),
        content: Text(
          scope == 'all'
              ? 'Toàn bộ bản ghi ở tab Dữ liệu thô sẽ bị xóa. Tab Trung vị vẫn được giữ nguyên.'
              : 'Chỉ xóa các mẫu thô chưa chốt trung vị và đặt lại bộ đếm lô về 0.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Hủy')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: Colors.red, foregroundColor: Colors.white),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Xác nhận xóa'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final count = await ApiService.deleteRawBulk(
        deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
        scope: scope,
      );
      if (mounted) {
        messenger.showSnackBar(SnackBar(content: Text('Đã xóa $count mẫu đo thô')));
        _loadData(silent: true);
      }
    } catch (e) {
      if (mounted) {
        messenger.showSnackBar(
          SnackBar(content: Text(e.toString().replaceAll('Exception: ', '')), backgroundColor: Colors.red.shade700),
        );
      }
    }
  }

  // Widget hiển thị 2 Tab Lịch sử: Đã tính trung vị (#từ -> #đến) & Dữ liệu đo thô
  Widget _buildHistorySection(List<SoilData> list, DateFormat formatter) {
    final timeOnlyFmt = DateFormat('HH:mm:ss');
    return Card(
      elevation: 1,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(16.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                const Text(
                  'Đối chiếu Thô & Trung vị',
                  style: TextStyle(fontSize: 15, fontWeight: FontWeight.bold),
                ),
                Text(
                  _historyTabIndex == 0
                      ? '${list.length} bản trung vị'
                      : '${_rawHistory.length} mẫu thô',
                  style: const TextStyle(fontSize: 12, color: Colors.grey),
                ),
              ],
            ),
            const SizedBox(height: 10),
            SizedBox(
              width: double.infinity,
              child: SegmentedButton<int>(
                segments: const [
                  ButtonSegment(value: 0, label: Text('Đã tính trung vị')),
                  ButtonSegment(value: 1, label: Text('Dữ liệu đo thô')),
                ],
                selected: {_historyTabIndex},
                onSelectionChanged: (sel) => setState(() => _historyTabIndex = sel.first),
              ),
            ),
            if (_historyTabIndex == 1) ...[
              const SizedBox(height: 8),
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton.icon(
                      onPressed: _rawHistory.isEmpty ? null : () => _confirmDeleteBulkRaw('unconsumed'),
                      icon: const Icon(Icons.cleaning_services, size: 15),
                      label: const Text('Xóa đang gom', style: TextStyle(fontSize: 12)),
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: Colors.red.shade700,
                        side: BorderSide(color: Colors.red.shade300),
                      ),
                      onPressed: _rawHistory.isEmpty ? null : () => _confirmDeleteBulkRaw('all'),
                      icon: const Icon(Icons.delete_sweep, size: 15),
                      label: const Text('Xóa hết thô', style: TextStyle(fontSize: 12)),
                    ),
                  ),
                ],
              ),
            ],
            const Divider(height: 18),
            if (_historyTabIndex == 0) ...[
              if (list.isEmpty)
                const Center(
                  child: Padding(
                    padding: EdgeInsets.all(12.0),
                    child: Text('Chưa có bản ghi trung vị', style: TextStyle(color: Colors.grey)),
                  ),
                )
              else
                ListView.separated(
                  shrinkWrap: true,
                  physics: const NeverScrollableScrollPhysics(),
                  itemCount: list.length,
                  separatorBuilder: (context, index) => const Divider(height: 12),
                  itemBuilder: (context, index) {
                    final item = list[index];
                    final rangeText = (item.rawStartId != null && item.rawEndId != null)
                        ? 'Từ #${item.rawStartId} → #${item.rawEndId} (${item.sampleCount} mẫu)'
                        : '${item.sampleCount} mẫu';
                    return Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Wrap(
                                spacing: 6,
                                runSpacing: 4,
                                crossAxisAlignment: WrapCrossAlignment.center,
                                children: [
                                  Text(
                                    'TV #${item.id ?? "-"}',
                                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold),
                                  ),
                                  _buildMiniBadge(rangeText, Colors.blue.shade700),
                                  if (item.environmentLabel != null && item.environmentLabel!.isNotEmpty)
                                    _buildMiniBadge(item.environmentLabel!, Colors.teal.shade700),
                                ],
                              ),
                              const SizedBox(height: 2),
                              Text(
                                '${formatter.format(item.createdAt)} • Ẩm ${item.moisture.toStringAsFixed(1)}% • ${item.temperature.toStringAsFixed(1)}°C',
                                style: const TextStyle(fontSize: 11, color: Colors.black54),
                              ),
                            ],
                          ),
                        ),
                        Row(
                          children: [
                            _buildMiniBadge('pH ${item.ph.toStringAsFixed(1)}', item.phColor),
                            const SizedBox(width: 4),
                            _buildMiniBadge('${item.ec.toStringAsFixed(0)} µS', item.ecColor),
                          ],
                        ),
                      ],
                    );
                  },
                ),
            ] else ...[
              if (_rawHistory.isEmpty)
                const Center(
                  child: Padding(
                    padding: EdgeInsets.all(12.0),
                    child: Text(
                      'Chưa có mẫu đo thô. Hãy chọn môi trường rồi bấm "Đo 1 lô (10 mẫu)" ở thẻ điều khiển ESP32.',
                      textAlign: TextAlign.center,
                      style: TextStyle(color: Colors.grey),
                    ),
                  ),
                )
              else
                ListView.separated(
                  shrinkWrap: true,
                  physics: const NeverScrollableScrollPhysics(),
                  itemCount: _rawHistory.length,
                  separatorBuilder: (context, index) => const Divider(height: 10),
                  itemBuilder: (context, index) {
                    final raw = _rawHistory[index];
                    final groupLabel = raw.medianRecordId != null
                        ? '→ TV #${raw.medianRecordId}'
                        : 'Đang gom';
                    final qColor = raw.dataQuality == 'VALID'
                        ? Colors.green
                        : (raw.dataQuality == 'HARDWARE_ERROR' ? Colors.red : Colors.orange);
                    return Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Wrap(
                                spacing: 6,
                                runSpacing: 4,
                                crossAxisAlignment: WrapCrossAlignment.center,
                                children: [
                                  Text(
                                    'Thô #${raw.id}',
                                    style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold),
                                  ),
                                  Text(
                                    timeOnlyFmt.format(raw.createdAt),
                                    style: const TextStyle(fontSize: 11, color: Colors.black54),
                                  ),
                                  if (raw.environmentLabel != null && raw.environmentLabel!.isNotEmpty)
                                    _buildMiniBadge(raw.environmentLabel!, Colors.teal.shade700),
                                ],
                              ),
                              const SizedBox(height: 2),
                              Text(
                                'Ẩm ${raw.moisture.toStringAsFixed(1)}% | ${raw.temperature.toStringAsFixed(1)}°C | pH ${raw.ph.toStringAsFixed(1)} | EC ${raw.ec.round()}',
                                style: const TextStyle(fontSize: 11, color: Colors.black87),
                              ),
                              const SizedBox(height: 2),
                              Wrap(
                                spacing: 4,
                                children: [
                                  _buildMiniBadge(raw.dataQuality, qColor),
                                  _buildMiniBadge(groupLabel, Colors.blueGrey),
                                ],
                              ),
                            ],
                          ),
                        ),
                        IconButton(
                          tooltip: 'Xóa mẫu thô #${raw.id}',
                          icon: Icon(Icons.delete_outline, color: Colors.red.shade600, size: 20),
                          onPressed: () => _confirmDeleteSingleRaw(raw.id),
                        ),
                      ],
                    );
                  },
                ),
            ],
          ],
        ),
      ),
    );
  }

  Widget _buildMiniBadge(String text, Color color) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
      decoration: BoxDecoration(
        color: color.withAlpha(25),
        borderRadius: BorderRadius.circular(4),
        border: Border.all(color: color.withAlpha(80)),
      ),
      child: Text(
        text,
        style: TextStyle(fontSize: 11, color: color, fontWeight: FontWeight.bold),
      ),
    );
  }
}
