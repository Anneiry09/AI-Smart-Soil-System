import 'package:flutter/material.dart';
import 'package:geolocator/geolocator.dart';
import 'package:intl/intl.dart';
import '../models/labeled_sample.dart';
import '../models/soil_data.dart';
import '../services/api_service.dart';
import '../widgets/arc_gauge.dart';
import 'metric_detail_screen.dart';

class MeasurementScreen extends StatefulWidget {
  final SoilData? latestData;
  final List<SoilData> history;
  final bool isLoading;
  final VoidCallback onRefresh;
  final String selectedNode;
  final Function(String) onNodeChanged;

  const MeasurementScreen({
    super.key,
    required this.latestData,
    required this.history,
    required this.isLoading,
    required this.onRefresh,
    required this.selectedNode,
    required this.onNodeChanged,
  });

  @override
  State<MeasurementScreen> createState() => _MeasurementScreenState();
}

class _MeasurementScreenState extends State<MeasurementScreen> with SingleTickerProviderStateMixin {
  int _selectedTab = 0; // 0: Giá trị tức thời, 1: Quá trình
  int _historySubTab = 0; // 0: Mẫu đã gắn nhãn, 1: Nhật ký liên tục
  String _sampleTypeFilter = '';
  List<LabeledSample> _labeledSamples = [];
  bool _loadingSamples = false;
  late final AnimationController _pulseController;

  @override
  void initState() {
    super.initState();
    _pulseController = AnimationController(
      vsync: this,
      duration: const Duration(milliseconds: 1400),
    )..repeat(reverse: true);
    _loadLabeledSamples();
  }

  Future<void> _loadLabeledSamples() async {
    if (!mounted) return;
    setState(() => _loadingSamples = true);
    try {
      final list = await ApiService.fetchLabeledSamples(
        sampleType: _sampleTypeFilter.isEmpty ? null : _sampleTypeFilter,
        limit: 50,
      );
      if (mounted) {
        setState(() => _labeledSamples = list);
      }
    } finally {
      if (mounted) {
        setState(() => _loadingSamples = false);
      }
    }
  }

  @override
  void dispose() {
    _pulseController.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    final d = widget.latestData;
    final timeFormat = DateFormat('dd/MM/yyyy - HH:mm');

    return Scaffold(
      backgroundColor: const Color(0xFFF3F6F4),
      body: SafeArea(
        top: false,
        child: RefreshIndicator(
          onRefresh: () async {
            widget.onRefresh();
            await _loadLabeledSamples();
          },
          color: const Color(0xFF2E7D32),
          child: CustomScrollView(
            physics: const AlwaysScrollableScrollPhysics(),
            slivers: [
              // 1. TOP GREEN APP BAR (Sóng cong + 3 chip mini)
              SliverToBoxAdapter(
                child: _buildTopHeader(d, timeFormat),
              ),

              // 2. THANH CHỌN ĐIỂM ĐO NẰM NGOÀI KHUNG XANH
              SliverToBoxAdapter(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 12, 16, 4),
                  child: _buildNodeSelectorBar(),
                ),
              ),

              // 2.5. NÚT CHỐT MẪU ĐO ĐA MÔI TRƯỜNG & GHI CHÚ
              SliverToBoxAdapter(
                child: Padding(
                  padding: const EdgeInsets.fromLTRB(16, 6, 16, 2),
                  child: _buildSaveSampleActionBar(d),
                ),
              ),

              // 3. SEGMENTED TABS (Giá trị tức thời / Quá trình)
              SliverToBoxAdapter(
                child: Padding(
                  padding: const EdgeInsets.symmetric(horizontal: 16.0, vertical: 10.0),
                  child: _buildSegmentedSwitcher(),
                ),
              ),

              // 3. TAB CONTENT
              if (_selectedTab == 0) ...[
                if (widget.isLoading && d == null)
                  const SliverFillRemaining(
                    child: Center(
                      child: CircularProgressIndicator(color: Color(0xFF2E7D32)),
                    ),
                  )
                else if (d == null)
                  SliverFillRemaining(
                    child: Center(
                      child: Column(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          const Icon(Icons.cloud_off, size: 54, color: Colors.grey),
                          const SizedBox(height: 12),
                          const Text('Không có dữ liệu cảm biến!', style: TextStyle(color: Colors.grey)),
                          const SizedBox(height: 12),
                          ElevatedButton.icon(
                            onPressed: widget.onRefresh,
                            icon: const Icon(Icons.refresh),
                            label: const Text('Thử lại'),
                          ),
                        ],
                      ),
                    ),
                  )
                else
                  SliverPadding(
                    padding: const EdgeInsets.symmetric(horizontal: 16.0),
                    sliver: SliverList(
                      delegate: SliverChildListDelegate([
                        // Card 1: Tổng đạm dễ tiêu
                        _buildArcMetricCard(
                          title: 'Tổng đạm dễ tiêu',
                          icon: Icons.eco,
                          value: d.nitrogen,
                          min: 0,
                          max: 300,
                          optimalMin: 40,
                          optimalMax: 90,
                          unit: 'mg/kg',
                          statusText: _getNStatus(d.nitrogen),
                          statusColor: _getNColor(d.nitrogen),
                          valueExtractor: (s) => s.nitrogen,
                          decimalPlaces: 0,
                        ),

                        // Card 2: Lân P2O5 dễ tiêu
                        _buildArcMetricCard(
                          title: 'Lân P2O5 dễ tiêu',
                          icon: Icons.grass,
                          value: d.phosphorus,
                          min: 0,
                          max: 100,
                          optimalMin: 20,
                          optimalMax: 55,
                          unit: 'mg/kg',
                          statusText: _getPStatus(d.phosphorus),
                          statusColor: _getPColor(d.phosphorus),
                          valueExtractor: (s) => s.phosphorus,
                          decimalPlaces: 0,
                        ),

                        // Card 3: Kali K2O dễ tiêu
                        _buildArcMetricCard(
                          title: 'Kali K2O dễ tiêu',
                          icon: Icons.diamond_outlined,
                          value: d.potassium,
                          min: 0,
                          max: 300,
                          optimalMin: 75,
                          optimalMax: 140,
                          unit: 'mg/kg',
                          statusText: _getKStatus(d.potassium),
                          statusColor: _getKColor(d.potassium),
                          valueExtractor: (s) => s.potassium,
                          decimalPlaces: 0,
                        ),

                        // Card 4: Độ dẫn điện EC
                        _buildArcMetricCard(
                          title: 'Độ dẫn điện EC',
                          icon: Icons.bolt,
                          value: d.ec,
                          min: 0,
                          max: 1600,
                          optimalMin: 300,
                          optimalMax: 1000,
                          unit: 'µS/cm',
                          statusText: d.ecStatus,
                          statusColor: d.ecColor,
                          valueExtractor: (s) => s.ec,
                          decimalPlaces: 0,
                        ),

                        // Card 5: Độ chua pH
                        _buildArcMetricCard(
                          title: 'Độ chua của đất (pH)',
                          icon: Icons.science_outlined,
                          value: d.ph,
                          min: 3.0,
                          max: 9.0,
                          optimalMin: 5.8,
                          optimalMax: 6.8,
                          unit: 'pH',
                          statusText: d.phStatus,
                          statusColor: d.phColor,
                          valueExtractor: (s) => s.ph,
                          decimalPlaces: 1,
                        ),

                        // Card 6: Độ ẩm đất
                        _buildArcMetricCard(
                          title: 'Độ ẩm tầng rễ mặt',
                          icon: Icons.water_drop_outlined,
                          value: d.moisture,
                          min: 0,
                          max: 100,
                          optimalMin: 40,
                          optimalMax: 65,
                          unit: '%',
                          statusText: d.moistureStatus,
                          statusColor: d.moistureColor,
                          valueExtractor: (s) => s.moisture,
                          decimalPlaces: 1,
                        ),

                        // Card 7: Nhiệt độ đất
                        _buildArcMetricCard(
                          title: 'Nhiệt độ đất vùng rễ',
                          icon: Icons.thermostat_outlined,
                          value: d.temperature,
                          min: 15,
                          max: 45,
                          optimalMin: 22,
                          optimalMax: 32,
                          unit: '°C',
                          statusText: d.tempStatus,
                          statusColor: d.tempColor,
                          valueExtractor: (s) => s.temperature,
                          decimalPlaces: 1,
                        ),

                        const SizedBox(height: 80), // Padding cho BottomBar
                      ]),
                    ),
                  ),
              ] else ...[
                // QUÁ TRÌNH: CHUYỂN GIỮA MẪU ĐÃ GẮN NHÃN & NHẬT KÝ ĐO LIÊN TỤC
                SliverToBoxAdapter(
                  child: Padding(
                    padding: const EdgeInsets.fromLTRB(16, 0, 16, 10),
                    child: _buildHistorySubFilter(),
                  ),
                ),

                if (_historySubTab == 0) ...[
                  if (_loadingSamples && _labeledSamples.isEmpty)
                    const SliverToBoxAdapter(
                      child: Padding(
                        padding: EdgeInsets.all(32.0),
                        child: Center(
                          child: CircularProgressIndicator(color: Color(0xFF2E7D32)),
                        ),
                      ),
                    )
                  else if (_labeledSamples.isEmpty)
                    SliverToBoxAdapter(
                      child: Padding(
                        padding: const EdgeInsets.all(24.0),
                        child: Column(
                          children: [
                            const Icon(Icons.science_outlined, size: 46, color: Colors.grey),
                            const SizedBox(height: 10),
                            const Text(
                              'Chưa có mẫu đo đa môi trường nào được lưu.',
                              textAlign: TextAlign.center,
                              style: TextStyle(color: Colors.grey, fontSize: 13),
                            ),
                            const SizedBox(height: 12),
                            ElevatedButton.icon(
                              onPressed: () => _showSaveSampleBottomSheet(d),
                              style: ElevatedButton.styleFrom(
                                backgroundColor: const Color(0xFF2E7D32),
                                foregroundColor: Colors.white,
                              ),
                              icon: const Icon(Icons.add_circle_outline, size: 18),
                              label: const Text('Chốt mẫu đo đầu tiên'),
                            ),
                          ],
                        ),
                      ),
                    )
                  else
                    SliverPadding(
                      padding: const EdgeInsets.symmetric(horizontal: 16.0),
                      sliver: SliverList(
                        delegate: SliverChildBuilderDelegate(
                          (context, index) => _buildLabeledSampleCard(
                            _labeledSamples[index],
                            timeFormat,
                          ),
                          childCount: _labeledSamples.length,
                        ),
                      ),
                    ),
                ] else ...[
                  // NHẬT KÝ TELEMETRY LIÊN TỤC
                  SliverPadding(
                    padding: const EdgeInsets.symmetric(horizontal: 16.0),
                    sliver: SliverList(
                      delegate: SliverChildBuilderDelegate(
                        (context, index) {
                          if (widget.history.isEmpty) {
                            return const Center(
                              child: Padding(
                                padding: EdgeInsets.all(32.0),
                                child: Text('Chưa có dữ liệu chuỗi thời gian', style: TextStyle(color: Colors.grey)),
                              ),
                            );
                          }
                          final item = widget.history[index];
                          return Card(
                            margin: const EdgeInsets.only(bottom: 10),
                            elevation: 0.5,
                            shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(12)),
                            child: Padding(
                              padding: const EdgeInsets.all(14.0),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                    children: [
                                      Text(
                                        timeFormat.format(item.createdAt),
                                        style: const TextStyle(fontWeight: FontWeight.bold, fontSize: 13),
                                      ),
                                      Container(
                                        padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                        decoration: BoxDecoration(
                                          color: item.phColor.withAlpha(25),
                                          borderRadius: BorderRadius.circular(6),
                                        ),
                                        child: Text(
                                          'pH ${item.ph.toStringAsFixed(1)}',
                                          style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: item.phColor),
                                        ),
                                      ),
                                    ],
                                  ),
                                  const Divider(height: 16),
                                  Row(
                                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                                    children: [
                                      _buildMiniStat('Độ ẩm', '${item.moisture.toStringAsFixed(1)}%'),
                                      _buildMiniStat('Nhiệt độ', '${item.temperature.toStringAsFixed(1)}°C'),
                                      _buildMiniStat('EC', '${item.ec.toInt()} µS'),
                                      _buildMiniStat('NPK', '${item.nitrogen.toInt()}-${item.phosphorus.toInt()}-${item.potassium.toInt()}'),
                                    ],
                                  ),
                                ],
                              ),
                            ),
                          );
                        },
                        childCount: widget.history.isEmpty ? 1 : widget.history.length,
                      ),
                    ),
                  ),
                ],
                const SliverToBoxAdapter(child: SizedBox(height: 80)),
              ],
            ],
          ),
        ),
      ),
    );
  }

  // HEADER PHONG CÁCH XANH LÁ SÓNG CONG + 3 CHIP MINI
  Widget _buildTopHeader(SoilData? d, DateFormat timeFormat) {
    final isOnline = d != null;
    final statusColor = isOnline ? Colors.lightGreenAccent : Colors.orangeAccent;

    return ClipPath(
      clipper: _HeaderWaveClipper(),
      child: Container(
        padding: EdgeInsets.only(
          top: MediaQuery.of(context).padding.top + 14,
          left: 20,
          right: 20,
          bottom: 34,
        ),
        decoration: const BoxDecoration(
          gradient: LinearGradient(
            colors: [Color(0xFF2E7D32), Color(0xFF1B5E20)],
            begin: Alignment.topLeft,
            end: Alignment.bottomRight,
          ),
        ),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                AnimatedBuilder(
                  animation: _pulseController,
                  builder: (context, child) {
                    final scale = 1.0 + (_pulseController.value * 0.14);
                    final opacity = 0.65 + (_pulseController.value * 0.35);
                    return Transform.scale(
                      scale: scale,
                      child: Container(
                        padding: const EdgeInsets.all(8),
                        decoration: BoxDecoration(
                          color: Colors.white.withAlpha(35),
                          shape: BoxShape.circle,
                        ),
                        child: Icon(
                          isOnline ? Icons.wifi_tethering : Icons.portable_wifi_off,
                          color: statusColor.withValues(alpha: opacity),
                          size: 20,
                        ),
                      ),
                    );
                  },
                ),
                const SizedBox(width: 10),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Điểm đo: ${widget.selectedNode}',
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 18,
                          fontWeight: FontWeight.bold,
                        ),
                        overflow: TextOverflow.ellipsis,
                        maxLines: 1,
                      ),
                      const SizedBox(height: 2),
                      Text(
                        d != null
                            ? 'Cập nhật: ${timeFormat.format(d.createdAt)}'
                            : 'Đang đợi tín hiệu cảm biến...',
                        style: TextStyle(
                          color: Colors.white.withAlpha(220),
                          fontSize: 12,
                        ),
                        overflow: TextOverflow.ellipsis,
                        maxLines: 1,
                      ),
                    ],
                  ),
                ),
                const SizedBox(width: 8),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                  decoration: BoxDecoration(
                    color: Colors.white.withAlpha(32),
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(color: Colors.white24),
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      FadeTransition(
                        opacity: Tween<double>(begin: 0.45, end: 1.0).animate(_pulseController),
                        child: Icon(Icons.circle, size: 8, color: statusColor),
                      ),
                      const SizedBox(width: 5),
                      Text(
                        isOnline ? 'Trực tuyến' : 'Ngoại tuyến',
                        style: const TextStyle(
                          color: Colors.white,
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                        ),
                      ),
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 16),
            // 3 CHIP MINI REALTIME (pH / Độ ẩm / Nhiệt độ)
            Row(
              children: [
                _buildHeaderMiniChip(
                  icon: Icons.science_outlined,
                  label: 'pH đất',
                  value: d != null ? d.ph.toStringAsFixed(1) : '--',
                ),
                const SizedBox(width: 8),
                _buildHeaderMiniChip(
                  icon: Icons.water_drop_outlined,
                  label: 'Độ ẩm',
                  value: d != null ? '${d.moisture.toStringAsFixed(1)}%' : '--%',
                ),
                const SizedBox(width: 8),
                _buildHeaderMiniChip(
                  icon: Icons.thermostat_outlined,
                  label: 'Nhiệt độ',
                  value: d != null ? '${d.temperature.toStringAsFixed(1)}°C' : '--°C',
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildHeaderMiniChip({
    required IconData icon,
    required String label,
    required String value,
  }) {
    return Expanded(
      child: Container(
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
        decoration: BoxDecoration(
          color: Colors.white.withAlpha(32),
          borderRadius: BorderRadius.circular(14),
          border: Border.all(color: Colors.white.withAlpha(55)),
        ),
        child: Row(
          children: [
            Icon(icon, color: Colors.white, size: 16),
            const SizedBox(width: 6),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    label,
                    style: TextStyle(fontSize: 10, color: Colors.white.withAlpha(200)),
                    overflow: TextOverflow.ellipsis,
                    maxLines: 1,
                  ),
                  Text(
                    value,
                    style: const TextStyle(
                      fontSize: 13,
                      fontWeight: FontWeight.bold,
                      color: Colors.white,
                    ),
                    overflow: TextOverflow.ellipsis,
                    maxLines: 1,
                  ),
                ],
              ),
            ),
          ],
        ),
      ),
    );
  }

  // THANH CHỌN ĐIỂM ĐO NẰM NGOÀI KHUNG XANH
  Widget _buildNodeSelectorBar() {
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(16),
      elevation: 1.5,
      shadowColor: Colors.black12,
      child: InkWell(
        onTap: _showSelectNodeBottomSheet,
        borderRadius: BorderRadius.circular(16),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFE2E8E4)),
          ),
          child: Row(
            children: [
              Container(
                padding: const EdgeInsets.all(7),
                decoration: BoxDecoration(
                  color: const Color(0xFFFFF3E0),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: const Icon(Icons.location_on_outlined, color: Color(0xFFF57C00), size: 18),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Điểm đo đang chọn',
                      style: TextStyle(fontSize: 11, color: Colors.grey.shade600),
                    ),
                    Text(
                      widget.selectedNode,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF0F172A),
                      ),
                      overflow: TextOverflow.ellipsis,
                      maxLines: 1,
                    ),
                  ],
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 6),
                decoration: BoxDecoration(
                  color: const Color(0xFFF57C00),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: const Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Text(
                      'Chọn điểm đo',
                      style: TextStyle(
                        color: Colors.white,
                        fontSize: 12,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                    SizedBox(width: 2),
                    Icon(Icons.arrow_drop_down, color: Colors.white, size: 18),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  // THANH CHUYỂN TAB DẠNG VIÊN THUỐC
  Widget _buildSegmentedSwitcher() {
    return Container(
      height: 44,
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: const Color(0xFFE2E8E4),
        borderRadius: BorderRadius.circular(24),
      ),
      child: Row(
        children: [
          Expanded(
            child: GestureDetector(
              onTap: () => setState(() => _selectedTab = 0),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 200),
                decoration: BoxDecoration(
                  color: _selectedTab == 0 ? Colors.white : Colors.transparent,
                  borderRadius: BorderRadius.circular(20),
                  boxShadow: _selectedTab == 0
                      ? const [BoxShadow(color: Colors.black12, blurRadius: 4, offset: Offset(0, 2))]
                      : null,
                ),
                alignment: Alignment.center,
                child: Text(
                  'Giá trị tức thời',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: _selectedTab == 0 ? FontWeight.bold : FontWeight.w500,
                    color: _selectedTab == 0 ? const Color(0xFF2E7D32) : Colors.black54,
                  ),
                ),
              ),
            ),
          ),
          Expanded(
            child: GestureDetector(
              onTap: () => setState(() => _selectedTab = 1),
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 200),
                decoration: BoxDecoration(
                  color: _selectedTab == 1 ? Colors.white : Colors.transparent,
                  borderRadius: BorderRadius.circular(20),
                  boxShadow: _selectedTab == 1
                      ? const [BoxShadow(color: Colors.black12, blurRadius: 4, offset: Offset(0, 2))]
                      : null,
                ),
                alignment: Alignment.center,
                child: Text(
                  'Quá trình',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: _selectedTab == 1 ? FontWeight.bold : FontWeight.w500,
                    color: _selectedTab == 1 ? const Color(0xFF2E7D32) : Colors.black54,
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  // THẺ ĐO ĐẠC VỚI ĐỒNG HỒ VÒNG CUNG (ARC GAUGE)
  Widget _buildArcMetricCard({
    required String title,
    required IconData icon,
    required double value,
    required double min,
    required double max,
    required double optimalMin,
    required double optimalMax,
    required String unit,
    required String statusText,
    required Color statusColor,
    required double Function(SoilData) valueExtractor,
    int decimalPlaces = 1,
  }) {
    return Card(
      margin: const EdgeInsets.only(bottom: 16),
      elevation: 0.8,
      color: Colors.white,
      clipBehavior: Clip.antiAlias,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(18)),
      child: InkWell(
        onTap: () {
          Navigator.of(context).push(
            MaterialPageRoute(
              builder: (_) => MetricDetailScreen(
                title: title,
                icon: icon,
                unit: unit,
                currentValue: value,
                minRange: min,
                maxRange: max,
                optimalMin: optimalMin,
                optimalMax: optimalMax,
                statusText: statusText,
                statusColor: statusColor,
                selectedNode: widget.selectedNode,
                history: widget.history,
                valueExtractor: valueExtractor,
                decimalPlaces: decimalPlaces,
              ),
            ),
          );
        },
        child: Padding(
          padding: const EdgeInsets.all(18.0),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              // Tiêu đề thẻ & Icon
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Expanded(
                    child: Row(
                      children: [
                        Flexible(
                          child: Text(
                            title,
                            style: const TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.w800,
                              color: Color(0xFF1E293B),
                            ),
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        const SizedBox(width: 4),
                        Icon(icon, size: 16, color: const Color(0xFF2E7D32)),
                      ],
                    ),
                  ),
                  Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Text(
                        '${value % 1 == 0 ? value.toInt() : value.toStringAsFixed(1)} $unit',
                        style: const TextStyle(
                          fontSize: 17,
                          fontWeight: FontWeight.w900,
                          color: Color(0xFF0F172A),
                        ),
                      ),
                      const SizedBox(width: 4),
                      Icon(Icons.chevron_right, size: 20, color: Colors.grey.shade500),
                    ],
                  ),
                ],
              ),
            const SizedBox(height: 14),

            // Đồng hồ vòng cung Arc Gauge nằm ở giữa
            Center(
              child: ArcGauge(
                value: value,
                min: min,
                max: max,
                unit: unit,
                size: 175,
              ),
            ),
            const SizedBox(height: 14),

            // Hộp trạng thái màu kem (giống mẫu ảnh Enfarm)
            Container(
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 10),
              decoration: BoxDecoration(
                color: const Color(0xFFFFF3E0), // Nền kem đào dịu mắt
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFFFFE0B2)),
              ),
              child: Row(
                children: [
                  Container(
                    width: 8,
                    height: 8,
                    decoration: BoxDecoration(color: statusColor, shape: BoxShape.circle),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      statusText,
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.bold,
                        color: statusColor.withAlpha(230),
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
    );
  }

  Widget _buildMiniStat(String label, String value) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(label, style: const TextStyle(fontSize: 11, color: Colors.grey)),
        Text(value, style: const TextStyle(fontSize: 12, fontWeight: FontWeight.bold)),
      ],
    );
  }

  // ĐÁNH GIÁ CHỈ SỐ NPK
  String _getNStatus(double n) {
    if (n < 40) return 'Nghèo đạm • Cần bón thúc đạm hòa tan';
    if (n <= 80) return 'Trung bình / Đủ đạm phát triển đọt non';
    return 'Dư thừa đạm • Giảm phân để chống vóng lá';
  }

  Color _getNColor(double n) {
    if (n < 40) return Colors.deepOrange;
    if (n <= 80) return const Color(0xFF2E7D32);
    return Colors.amber.shade800;
  }

  String _getPStatus(double p) {
    if (p < 20) return 'Thiếu hụt lân • Rễ non phát triển chậm';
    if (p <= 55) return 'Trung bình • Kích rễ & phân hóa mầm hoa tốt';
    return 'Dư thừa lân trong đất';
  }

  Color _getPColor(double p) {
    if (p < 20) return Colors.deepOrange;
    if (p <= 55) return const Color(0xFF2E7D32);
    return Colors.amber.shade800;
  }

  String _getKStatus(double k) {
    if (k < 75) return 'Nghèo • Cần bổ sung phân bón Kali';
    if (k <= 140) return 'Đầy đủ • Giúp cứng cây & nuôi quả ngọt';
    return 'Dư thừa Kali';
  }

  Color _getKColor(double k) {
    if (k < 75) return Colors.deepOrange;
    if (k <= 140) return const Color(0xFF2E7D32);
    return Colors.amber.shade800;
  }

  // BOTTOM SHEET CHỌN ĐIỂM ĐO
  void _showSelectNodeBottomSheet() {
    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(borderRadius: BorderRadius.vertical(top: Radius.circular(24))),
      builder: (context) {
        return Padding(
          padding: const EdgeInsets.all(22.0),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  const Text('Chọn Điểm Cảm Biến', style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
                  IconButton(icon: const Icon(Icons.close), onPressed: () => Navigator.pop(context)),
                ],
              ),
              const SizedBox(height: 12),
              _buildNodeOption('ESP32_SOIL_01', 'Lô A2 - Vườn Sầu Riêng Monthong', true),
              _buildNodeOption('ESP32_SOIL_02', 'Lô B1 - Vườn Sầu Riêng Ri6', false),
              _buildNodeOption('ESP32_SOIL_03', 'Lô C - Vườn Ươm Cây Giống', false),
              const SizedBox(height: 16),
            ],
          ),
        );
      },
    );
  }

  Widget _buildNodeOption(String nodeId, String desc, bool isLive) {
    final isSelected = widget.selectedNode.contains(nodeId);
    return ListTile(
      contentPadding: EdgeInsets.zero,
      leading: Container(
        width: 40,
        height: 40,
        decoration: BoxDecoration(
          color: isSelected ? const Color(0xFF2E7D32).withAlpha(30) : Colors.grey.shade100,
          borderRadius: BorderRadius.circular(10),
        ),
        child: Icon(Icons.sensors, color: isSelected ? const Color(0xFF2E7D32) : Colors.grey),
      ),
      title: Text(nodeId, style: TextStyle(fontWeight: isSelected ? FontWeight.bold : FontWeight.w500)),
      subtitle: Text(desc, style: const TextStyle(fontSize: 12, color: Colors.grey)),
      trailing: isSelected
          ? const Icon(Icons.check_circle, color: Color(0xFF2E7D32))
          : const Icon(Icons.radio_button_unchecked, color: Colors.grey),
      onTap: () {
        widget.onNodeChanged(nodeId);
        Navigator.pop(context);
      },
    );
  }

  // =========================================================================
  // CẢM BIẾN ĐA MÔI TRƯỜNG: CHỐT MẪU ĐO & GHI CHÚ (ĐỒNG BỘ MYSQL + SQL SERVER)
  // =========================================================================

  Widget _buildSaveSampleActionBar(SoilData? d) {
    return Material(
      color: Colors.white,
      borderRadius: BorderRadius.circular(16),
      elevation: 1.5,
      shadowColor: Colors.black12,
      child: InkWell(
        onTap: () => _showSaveSampleBottomSheet(d),
        borderRadius: BorderRadius.circular(16),
        child: Container(
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
          decoration: BoxDecoration(
            borderRadius: BorderRadius.circular(16),
            border: Border.all(color: const Color(0xFFD1E7D5)),
            gradient: const LinearGradient(
              colors: [Color(0xFFF3FBF4), Color(0xFFFFFFFF)],
              begin: Alignment.centerLeft,
              end: Alignment.centerRight,
            ),
          ),
          child: Row(
            children: [
              Container(
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: const Color(0xFF2E7D32).withAlpha(25),
                  borderRadius: BorderRadius.circular(10),
                ),
                child: const Icon(Icons.science_outlined, color: Color(0xFF2E7D32), size: 19),
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Cảm biến đa môi trường',
                      style: TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF14532D),
                      ),
                    ),
                    Text(
                      'Đất vườn thật • Đất test • Dung dịch (${_labeledSamples.length} mẫu)',
                      style: TextStyle(fontSize: 11, color: Colors.grey.shade600),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ],
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
                decoration: BoxDecoration(
                  color: const Color(0xFF2E7D32),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: const Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(Icons.bookmark_add_outlined, color: Colors.white, size: 15),
                    SizedBox(width: 4),
                    Text(
                      'Lưu mẫu',
                      style: TextStyle(
                        color: Colors.white,
                        fontSize: 12,
                        fontWeight: FontWeight.bold,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildHistorySubFilter() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          children: [
            Expanded(
              child: ChoiceChip(
                label: Center(
                  child: Text(
                    'Mẫu đã gắn nhãn (${_labeledSamples.length})',
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.bold,
                      color: _historySubTab == 0 ? Colors.white : const Color(0xFF2E7D32),
                    ),
                  ),
                ),
                selected: _historySubTab == 0,
                selectedColor: const Color(0xFF2E7D32),
                backgroundColor: Colors.white,
                showCheckmark: false,
                onSelected: (_) {
                  setState(() => _historySubTab = 0);
                  _loadLabeledSamples();
                },
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: ChoiceChip(
                label: Center(
                  child: Text(
                    'Nhật ký 5s (${widget.history.length})',
                    style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.bold,
                      color: _historySubTab == 1 ? Colors.white : const Color(0xFF334155),
                    ),
                  ),
                ),
                selected: _historySubTab == 1,
                selectedColor: const Color(0xFF334155),
                backgroundColor: Colors.white,
                showCheckmark: false,
                onSelected: (_) => setState(() => _historySubTab = 1),
              ),
            ),
          ],
        ),
        if (_historySubTab == 0) ...[
          const SizedBox(height: 8),
          SingleChildScrollView(
            scrollDirection: Axis.horizontal,
            child: Row(
              children: [
                _buildSampleTypeFilterChip('', 'Tất cả'),
                const SizedBox(width: 6),
                _buildSampleTypeFilterChip('field_soil', 'Đất vườn thật'),
                const SizedBox(width: 6),
                _buildSampleTypeFilterChip('test_soil', 'Đất test'),
                const SizedBox(width: 6),
                _buildSampleTypeFilterChip('test_solution', 'Dung dịch test'),
              ],
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildSampleTypeFilterChip(String code, String label) {
    final active = _sampleTypeFilter == code;
    return FilterChip(
      label: Text(
        label,
        style: TextStyle(
          fontSize: 11.5,
          fontWeight: FontWeight.w600,
          color: active ? Colors.white : const Color(0xFF334155),
        ),
      ),
      selected: active,
      selectedColor: const Color(0xFF2E7D32),
      backgroundColor: Colors.white,
      showCheckmark: false,
      materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
      onSelected: (_) {
        setState(() => _sampleTypeFilter = code);
        _loadLabeledSamples();
      },
    );
  }

  Color _getConditionTagColor(String tag) {
    final t = tag.toLowerCase();
    if (t.contains('mặn') || t.contains('chua nặng') || t.contains('axit') || t.contains('úng') || t.contains('rất cao')) {
      return const Color(0xFFDC2626);
    }
    if (t.contains('chua') || t.contains('kiềm') || t.contains('khô') || t.contains('nghèo') || t.contains('naoh')) {
      return const Color(0xFFD97706);
    }
    if (t.contains('tốt') || t.contains('cân bằng') || t.contains('trung tính')) {
      return const Color(0xFF16A34A);
    }
    return const Color(0xFF2563EB);
  }

  Color _getSampleTypeColor(String sampleType) {
    switch (sampleType) {
      case 'field_soil':
        return const Color(0xFF16A34A);
      case 'test_soil':
        return const Color(0xFFD97706);
      default:
        return const Color(0xFF2563EB);
    }
  }

  Widget _buildLabeledSampleCard(LabeledSample sample, DateFormat timeFormat) {
    final typeColor = _getSampleTypeColor(sample.sampleType);
    return Card(
      margin: const EdgeInsets.only(bottom: 10),
      elevation: 0.8,
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
      child: Padding(
        padding: const EdgeInsets.all(14.0),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Expanded(
                  child: Text(
                    sample.farmOwner,
                    style: const TextStyle(
                      fontWeight: FontWeight.bold,
                      fontSize: 14,
                      color: Color(0xFF0F172A),
                    ),
                  ),
                ),
                Container(
                  padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                  decoration: BoxDecoration(
                    color: typeColor.withAlpha(24),
                    borderRadius: BorderRadius.circular(8),
                  ),
                  child: Text(
                    sample.sampleTypeLabel,
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.bold,
                      color: typeColor,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Row(
              children: [
                Icon(Icons.access_time, size: 13, color: Colors.grey.shade600),
                const SizedBox(width: 4),
                Text(
                  '#${sample.id} • ${timeFormat.format(sample.createdAt)}',
                  style: TextStyle(fontSize: 11.5, color: Colors.grey.shade600),
                ),
                if (sample.environmentDetail != null && sample.environmentDetail!.isNotEmpty) ...[
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      '• ${sample.environmentDetail!}',
                      style: const TextStyle(
                        fontSize: 11.5,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFF334155),
                      ),
                      overflow: TextOverflow.ellipsis,
                    ),
                  ),
                ],
              ],
            ),
            const Divider(height: 16),
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                _buildMiniStat('pH', sample.ph.toStringAsFixed(1)),
                _buildMiniStat('EC', '${sample.ec.toInt()} µS'),
                _buildMiniStat('Độ ẩm', '${sample.moisture.toStringAsFixed(1)}%'),
                _buildMiniStat('Nhiệt', '${sample.temperature.toStringAsFixed(1)}°C'),
              ],
            ),
            if (sample.displayTags.isNotEmpty) ...[
              const SizedBox(height: 10),
              Wrap(
                spacing: 6,
                runSpacing: 6,
                children: sample.displayTags.map((tag) {
                  final c = _getConditionTagColor(tag);
                  return Container(
                    padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 4),
                    decoration: BoxDecoration(
                      color: c.withAlpha(22),
                      borderRadius: BorderRadius.circular(999),
                      border: Border.all(color: c.withAlpha(80)),
                    ),
                    child: Text(
                      tag,
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.bold,
                        color: c,
                      ),
                    ),
                  );
                }).toList(),
              ),
            ],
            if (sample.note != null && sample.note!.trim().isNotEmpty) ...[
              const SizedBox(height: 8),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
                decoration: BoxDecoration(
                  color: const Color(0xFFF8FAFC),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: Text(
                  'Ghi chú: ${sample.note!}',
                  style: TextStyle(fontSize: 12, color: Colors.grey.shade800),
                ),
              ),
            ],
          ],
        ),
      ),
    );
  }

  List<String> _previewLocalTags(String sampleType, SoilData? d) {
    if (d == null) return [];
    final tags = <String>[];
    if (sampleType == 'test_solution') {
      if (d.ph < 5.5) {
        tags.add('Dung dịch chua (axit)');
      } else if (d.ph > 7.8) {
        tags.add('Dung dịch kiềm (NaOH/bazơ)');
      } else {
        tags.add('Dung dịch trung tính');
      }
      if (d.ec >= 1500) {
        tags.add('Dung dịch muối/EC rất cao');
      } else if (d.ec >= 200 && d.ec <= 700) {
        tags.add('EC khoáng nền (nước khoáng)');
      }
    } else {
      if (d.ec >= 1500) {
        tags.add('Đất mặn');
      } else if (d.ec >= 1000) {
        tags.add('Đất hơi mặn / EC cao');
      }
      if (d.ph < 4.5) {
        tags.add('Đất chua nặng (phèn)');
      } else if (d.ph < 5.5) {
        tags.add('Đất chua');
      } else if (d.ph > 7.5) {
        tags.add('Đất kiềm');
      }
      if (d.moisture < 30) {
        tags.add('Đất khô');
      } else if (d.moisture > 75) {
        tags.add('Đất úng / rất ướt');
      }
      if (tags.isEmpty) {
        tags.add('Đất tốt / Cân bằng');
      }
    }
    return tags;
  }

  void _showSaveSampleBottomSheet(SoilData? d) {
    final farmOwnerController = TextEditingController(
      text: widget.selectedNode.contains('ESP32_SOIL_01')
          ? 'Lô A2 - Vườn Sầu Riêng Đồng Nai'
          : widget.selectedNode,
    );
    final pointLabelController = TextEditingController(
      text: 'Điểm #${_labeledSamples.length + 1}',
    );
    final envDetailController = TextEditingController();
    final noteController = TextEditingController();

    String selectedType = 'field_soil';
    bool isSaving = false;
    bool fetchingGps = false;
    bool gpsAutoStarted = false;
    double? capturedLat;
    double? capturedLng;
    double? capturedAcc;
    String gpsStatusText = 'Đang lấy tọa độ GPS điện thoại...';

    Future<void> fetchGpsIntoModal(void Function(void Function()) setModalState) async {
      setModalState(() {
        fetchingGps = true;
        gpsStatusText = 'Đang định vị GPS...';
      });
      try {
        final enabled = await Geolocator.isLocationServiceEnabled();
        if (!enabled) {
          setModalState(() {
            fetchingGps = false;
            gpsStatusText = 'GPS đang tắt (vẫn lưu được không cần GPS)';
          });
          return;
        }
        var perm = await Geolocator.checkPermission();
        if (perm == LocationPermission.denied) {
          perm = await Geolocator.requestPermission();
        }
        if (perm == LocationPermission.denied || perm == LocationPermission.deniedForever) {
          setModalState(() {
            fetchingGps = false;
            gpsStatusText = 'Chưa cấp quyền GPS (có thể chấm trên tab Bản đồ)';
          });
          return;
        }
        final pos = await Geolocator.getCurrentPosition(
          locationSettings: const LocationSettings(
            accuracy: LocationAccuracy.high,
            timeLimit: Duration(seconds: 6),
          ),
        );
        setModalState(() {
          capturedLat = pos.latitude;
          capturedLng = pos.longitude;
          capturedAcc = pos.accuracy;
          fetchingGps = false;
          gpsStatusText =
              'GPS: ${pos.latitude.toStringAsFixed(5)}, ${pos.longitude.toStringAsFixed(5)} (±${pos.accuracy.toStringAsFixed(1)}m)';
        });
      } catch (_) {
        setModalState(() {
          fetchingGps = false;
          gpsStatusText = 'Chưa bắt được GPS trong nhà (vẫn lưu bình thường)';
        });
      }
    }

    const presetsByType = <String, List<String>>{
      'field_soil': [
        'Đất vườn sầu riêng',
        'Đất vườn rau cải',
        'Đất tầng rễ mặt',
      ],
      'test_soil': [
        'Đất pha muối (test mặn)',
        'Đất pha phèn (test chua)',
        'Đất pha vôi (test kiềm)',
        'Đất sấy khô',
      ],
      'test_solution': [
        'Nước khoáng Lavie',
        'Dung dịch NaOH loãng',
        'Giấm / Axit nhẹ',
        'Nước cất chuẩn',
      ],
    };

    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.white,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(22)),
      ),
      builder: (sheetCtx) {
        return StatefulBuilder(
          builder: (ctx, setModalState) {
            if (!gpsAutoStarted) {
              gpsAutoStarted = true;
              Future.microtask(() => fetchGpsIntoModal(setModalState));
            }
            final presets = presetsByType[selectedType] ?? [];
            final previewTags = _previewLocalTags(selectedType, d);
            final bottomInset = MediaQuery.of(ctx).viewInsets.bottom;

            return Padding(
              padding: EdgeInsets.fromLTRB(18, 14, 18, bottomInset + 18),
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Center(
                      child: Container(
                        width: 40,
                        height: 4,
                        decoration: BoxDecoration(
                          color: Colors.grey.shade300,
                          borderRadius: BorderRadius.circular(10),
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        const Text(
                          'Chốt Mẫu Đo & Ghi Chú',
                          style: TextStyle(fontSize: 17, fontWeight: FontWeight.bold),
                        ),
                        IconButton(
                          icon: const Icon(Icons.close),
                          onPressed: () => Navigator.pop(sheetCtx),
                        ),
                      ],
                    ),
                    if (d != null) ...[
                      Container(
                        width: double.infinity,
                        padding: const EdgeInsets.all(10),
                        decoration: BoxDecoration(
                          color: const Color(0xFFF1F8F2),
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(color: const Color(0xFFC8E6C9)),
                        ),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              'Chỉ số live: pH ${d.ph.toStringAsFixed(1)} • EC ${d.ec.toInt()} µS • Ẩm ${d.moisture.toStringAsFixed(1)}% • ${d.temperature.toStringAsFixed(1)}°C',
                              style: const TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.bold,
                                color: Color(0xFF1B5E20),
                              ),
                            ),
                            if (previewTags.isNotEmpty) ...[
                              const SizedBox(height: 6),
                              Wrap(
                                spacing: 6,
                                runSpacing: 4,
                                children: previewTags.map((tag) {
                                  final c = _getConditionTagColor(tag);
                                  return Container(
                                    padding: const EdgeInsets.symmetric(horizontal: 7, vertical: 3),
                                    decoration: BoxDecoration(
                                      color: c.withAlpha(22),
                                      borderRadius: BorderRadius.circular(999),
                                    ),
                                    child: Text(
                                      'Dự kiến: $tag',
                                      style: TextStyle(
                                        fontSize: 10.5,
                                        fontWeight: FontWeight.bold,
                                        color: c,
                                      ),
                                    ),
                                  );
                                }).toList(),
                              ),
                            ],
                          ],
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                    const Text(
                      'Loại môi trường đo',
                      style: TextStyle(fontSize: 12.5, fontWeight: FontWeight.bold),
                    ),
                    const SizedBox(height: 6),
                    Wrap(
                      spacing: 8,
                      children: [
                        ChoiceChip(
                          label: const Text('Đất vườn thật'),
                          selected: selectedType == 'field_soil',
                          selectedColor: const Color(0xFF2E7D32),
                          labelStyle: TextStyle(
                            fontSize: 12,
                            color: selectedType == 'field_soil' ? Colors.white : Colors.black87,
                            fontWeight: FontWeight.w600,
                          ),
                          onSelected: (_) => setModalState(() => selectedType = 'field_soil'),
                        ),
                        ChoiceChip(
                          label: const Text('Đất test'),
                          selected: selectedType == 'test_soil',
                          selectedColor: const Color(0xFFD97706),
                          labelStyle: TextStyle(
                            fontSize: 12,
                            color: selectedType == 'test_soil' ? Colors.white : Colors.black87,
                            fontWeight: FontWeight.w600,
                          ),
                          onSelected: (_) => setModalState(() => selectedType = 'test_soil'),
                        ),
                        ChoiceChip(
                          label: const Text('Dung dịch test'),
                          selected: selectedType == 'test_solution',
                          selectedColor: const Color(0xFF2563EB),
                          labelStyle: TextStyle(
                            fontSize: 12,
                            color: selectedType == 'test_solution' ? Colors.white : Colors.black87,
                            fontWeight: FontWeight.w600,
                          ),
                          onSelected: (_) => setModalState(() => selectedType = 'test_solution'),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: farmOwnerController,
                      decoration: InputDecoration(
                        labelText: 'Khu vực / Vườn của ai (gom nhóm vẽ bản đồ) *',
                        hintText: 'VD: Lô A2 - Vườn Sầu Riêng Đồng Nai',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: pointLabelController,
                      decoration: InputDecoration(
                        labelText: 'Tên điểm cắm cảm biến',
                        hintText: 'VD: Điểm #1 - Góc Đông Bắc',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 10),
                    Container(
                      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
                      decoration: BoxDecoration(
                        color: capturedLat != null ? const Color(0xFFEFF6FF) : const Color(0xFFF8FAFC),
                        borderRadius: BorderRadius.circular(10),
                        border: Border.all(
                          color: capturedLat != null ? const Color(0xFF93C5FD) : const Color(0xFFE2E8F0),
                        ),
                      ),
                      child: Row(
                        children: [
                          Icon(
                            capturedLat != null ? Icons.gps_fixed : Icons.gps_not_fixed,
                            size: 17,
                            color: capturedLat != null ? const Color(0xFF2563EB) : Colors.grey,
                          ),
                          const SizedBox(width: 8),
                          Expanded(
                            child: Text(
                              gpsStatusText,
                              style: TextStyle(
                                fontSize: 11.5,
                                fontWeight: FontWeight.w600,
                                color: capturedLat != null ? const Color(0xFF1E40AF) : Colors.grey.shade700,
                              ),
                            ),
                          ),
                          TextButton(
                            onPressed: fetchingGps ? null : () => fetchGpsIntoModal(setModalState),
                            style: TextButton.styleFrom(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                              minimumSize: Size.zero,
                              tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                            ),
                            child: Text(
                              fetchingGps ? 'Đang lấy...' : 'Lấy GPS',
                              style: const TextStyle(fontSize: 11.5, fontWeight: FontWeight.bold),
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: envDetailController,
                      decoration: InputDecoration(
                        labelText: 'Chi tiết môi trường / Dung dịch',
                        hintText: 'VD: Nước khoáng Lavie, Dung dịch NaOH loãng...',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 6,
                      runSpacing: 4,
                      children: presets.map((p) {
                        return ActionChip(
                          label: Text(p, style: const TextStyle(fontSize: 11)),
                          backgroundColor: const Color(0xFFF1F5F9),
                          materialTapTargetSize: MaterialTapTargetSize.shrinkWrap,
                          onPressed: () {
                            envDetailController.text = p;
                          },
                        );
                      }).toList(),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: noteController,
                      maxLines: 2,
                      decoration: InputDecoration(
                        labelText: 'Ghi chú bổ sung',
                        hintText: 'VD: Đất hơi mặn sau đợt nắng, test cảm biến sau hiệu chuẩn...',
                        border: OutlineInputBorder(borderRadius: BorderRadius.circular(12)),
                        isDense: true,
                      ),
                    ),
                    const SizedBox(height: 14),
                    SizedBox(
                      width: double.infinity,
                      height: 46,
                      child: ElevatedButton.icon(
                        onPressed: isSaving
                            ? null
                            : () async {
                                final owner = farmOwnerController.text.trim();
                                if (owner.isEmpty) {
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    const SnackBar(
                                      content: Text('Vui lòng nhập tên vườn hoặc địa điểm đo!'),
                                    ),
                                  );
                                  return;
                                }
                                setModalState(() => isSaving = true);
                                try {
                                  final saved = await ApiService.recordMeasurementSample(
                                    farmOwner: owner,
                                    zoneName: owner,
                                    pointLabel: pointLabelController.text.trim(),
                                    latitude: capturedLat,
                                    longitude: capturedLng,
                                    gpsAccuracyM: capturedAcc,
                                    sampleType: selectedType,
                                    deviceId: d?.deviceId ?? 'ESP32_SOIL_01',
                                    environmentDetail: envDetailController.text.trim(),
                                    note: noteController.text.trim(),
                                    liveData: d,
                                  );
                                  if (sheetCtx.mounted) {
                                    Navigator.pop(sheetCtx);
                                  }
                                  if (!mounted) return;
                                  setState(() {
                                    _selectedTab = 1;
                                    _historySubTab = 0;
                                  });
                                  await _loadLabeledSamples();
                                  if (!mounted) return;
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(
                                      backgroundColor: const Color(0xFF2E7D32),
                                      content: Text(
                                        'Đã lưu mẫu #${saved.id} (${saved.sampleTypeLabel}) • Nhãn: ${saved.displayTags.join(", ")}',
                                      ),
                                    ),
                                  );
                                } catch (e) {
                                  setModalState(() => isSaving = false);
                                  if (!mounted) return;
                                  ScaffoldMessenger.of(context).showSnackBar(
                                    SnackBar(
                                      backgroundColor: Colors.red.shade700,
                                      content: Text('Lỗi lưu mẫu: $e'),
                                    ),
                                  );
                                }
                              },
                        style: ElevatedButton.styleFrom(
                          backgroundColor: const Color(0xFF2E7D32),
                          foregroundColor: Colors.white,
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(12),
                          ),
                        ),
                        icon: isSaving
                            ? const SizedBox(
                                width: 18,
                                height: 18,
                                child: CircularProgressIndicator(
                                  strokeWidth: 2,
                                  color: Colors.white,
                                ),
                              )
                            : const Icon(Icons.save_outlined),
                        label: Text(
                          isSaving
                              ? 'Đang lưu lên MySQL & SQL Server...'
                              : 'Chốt & Lưu Mẫu (MySQL + SQL Server)',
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
      farmOwnerController.dispose();
      pointLabelController.dispose();
      envDetailController.dispose();
      noteController.dispose();
    });
  }
}

class _HeaderWaveClipper extends CustomClipper<Path> {
  @override
  Path getClip(Size size) {
    final path = Path();
    path.lineTo(0, size.height - 20);
    path.quadraticBezierTo(
      size.width * 0.25,
      size.height,
      size.width * 0.5,
      size.height - 14,
    );
    path.quadraticBezierTo(
      size.width * 0.75,
      size.height - 28,
      size.width,
      size.height - 10,
    );
    path.lineTo(size.width, 0);
    path.close();
    return path;
  }

  @override
  bool shouldReclip(covariant CustomClipper<Path> oldClipper) => false;
}
