import 'dart:async';
import 'package:flutter/material.dart';
import '../models/ai_recommendation.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import 'control_tab.dart';
import 'history_tab.dart';
import 'overview_tab.dart';
import 'soil_map_screen.dart';

class AppShellScreen extends StatefulWidget {
  final bool enableAutoFetch;
  final SoilData? initialLatest;
  final AiRecommendation? initialAi;
  final DeviceControlState? initialControl;
  final MeasurementSession? initialSession;
  final List<SoilData>? initialHistory;
  final List<RawSoilData>? initialRawHistory;

  const AppShellScreen({
    super.key,
    this.enableAutoFetch = true,
    this.initialLatest,
    this.initialAi,
    this.initialControl,
    this.initialSession,
    this.initialHistory,
    this.initialRawHistory,
  });

  @override
  State<AppShellScreen> createState() => _AppShellScreenState();
}

class _AppShellScreenState extends State<AppShellScreen> {
  int _selectedTabIndex = 0;
  bool _hasOpenedMapTab = false;
  int _mapRefreshToken = 0;
  SoilData? _latestData;
  List<SoilData> _history = [];
  List<RawSoilData> _rawHistory = [];
  DeviceControlState? _controlState;
  bool _isControlBusy = false;
  AiRecommendation? _aiRecommendation;
  MeasurementSession? _activeSession;
  bool _isSessionBusy = false;
  bool _isLoading = false;
  bool _isFetching = false;
  String? _errorMessage;
  Timer? _autoRefreshTimer;
  bool _isAutoRefresh = true;
  final Set<String> _completedActionKeys = {};

  @override
  void initState() {
    super.initState();
    _latestData = widget.initialLatest;
    _aiRecommendation = widget.initialAi;
    _controlState = widget.initialControl;
    _activeSession = widget.initialSession;
    _history = List<SoilData>.from(widget.initialHistory ?? const []);
    _rawHistory = List<RawSoilData>.from(widget.initialRawHistory ?? const []);
    _isLoading = widget.enableAutoFetch && _latestData == null;

    if (widget.enableAutoFetch) {
      _loadData();
      _startTimer();
    }
  }

  @override
  void dispose() {
    _autoRefreshTimer?.cancel();
    super.dispose();
  }

  void _startTimer() {
    _autoRefreshTimer?.cancel();
    if (_isAutoRefresh && widget.enableAutoFetch) {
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
        content: Text(_isAutoRefresh ? 'Đã bật tự làm mới mỗi 5 giây' : 'Đã tắt tự làm mới'),
        duration: const Duration(seconds: 1),
      ),
    );
  }

  Future<void> _loadData({bool silent = false}) async {
    if (_isFetching) return;
    _isFetching = true;

    if (!silent && mounted) {
      setState(() {
        _isLoading = true;
        _errorMessage = null;
      });
    }

    try {
      final SoilData? latest = await ApiService.fetchLatestTelemetry();
      final history = await ApiService.fetchTelemetryHistory(limit: 12);
      final aiRec = await ApiService.fetchAiRecommendation();
      MeasurementSession? activeSess = _activeSession;
      DeviceControlState? ctrlState = _controlState;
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
    } finally {
      _isFetching = false;
    }
  }

  Future<void> _handleDeviceCommand(
    String action,
    int? targetCount,
    bool isFieldSoil,
    String envLabel,
  ) async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _isControlBusy = true);
    try {
      final next = await ApiService.sendDeviceControl(
        deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
        action: action,
        targetSampleCount: targetCount,
        environmentType: isFieldSoil ? 'field_production' : 'other_test',
        environmentLabel: envLabel,
        isFieldSoil: isFieldSoil,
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
            backgroundColor: AppColors.dangerDot,
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _isControlBusy = false);
    }
  }

  Future<bool> _handleStartSession(String name, bool isFieldSoil) async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _isSessionBusy = true);
    try {
      final s = await ApiService.startSession(
        deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
        sessionName: name,
        isFieldSoil: isFieldSoil,
      );
      if (mounted) setState(() => _activeSession = s);
      return true;
    } catch (e) {
      if (mounted) {
        messenger.showSnackBar(
          SnackBar(
            content: Text(e.toString().replaceAll('Exception: ', '')),
            backgroundColor: AppColors.dangerDot,
          ),
        );
      }
      return false;
    } finally {
      if (mounted) setState(() => _isSessionBusy = false);
    }
  }

  Future<void> _handleStopSession(int sid) async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _isSessionBusy = true);
    try {
      await ApiService.stopSession(sid);
      if (mounted) setState(() => _activeSession = null);
    } catch (e) {
      if (mounted) {
        messenger.showSnackBar(
          SnackBar(
            content: Text(e.toString().replaceAll('Exception: ', '')),
            backgroundColor: AppColors.dangerDot,
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _isSessionBusy = false);
    }
  }

  Future<void> _confirmDeleteSingleRaw(int rawId) async {
    final messenger = ScaffoldMessenger.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Xóa mẫu thô #$rawId?'),
        content: const Text('Bản ghi trung vị đã chốt (nếu có) vẫn được giữ nguyên.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Hủy')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: AppColors.dangerDot, foregroundColor: Colors.white),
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
          SnackBar(
            content: Text(e.toString().replaceAll('Exception: ', '')),
            backgroundColor: AppColors.dangerDot,
          ),
        );
      }
    }
  }

  Future<void> _confirmDeleteBulkRaw(String scope) async {
    final messenger = ScaffoldMessenger.of(context);
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(scope == 'all' ? 'Xóa toàn bộ dữ liệu thô?' : 'Xóa các mẫu đang gom dở?'),
        content: Text(
          scope == 'all'
              ? 'Toàn bộ bản ghi ở tab Dữ liệu đo thô sẽ bị xóa. Tab Trung vị vẫn được giữ nguyên.'
              : 'Chỉ xóa các mẫu thô chưa chốt trung vị và đặt lại bộ đếm lô về 0.',
        ),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Hủy')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(backgroundColor: AppColors.dangerDot, foregroundColor: Colors.white),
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
          SnackBar(
            content: Text(e.toString().replaceAll('Exception: ', '')),
            backgroundColor: AppColors.dangerDot,
          ),
        );
      }
    }
  }

  void _toggleActionStep(String key) {
    setState(() {
      if (_completedActionKeys.contains(key)) {
        _completedActionKeys.remove(key);
      } else {
        _completedActionKeys.add(key);
      }
    });
  }

  @override
  Widget build(BuildContext context) {
    final isOnline = _latestData?.isOnline ?? false;
    final hasData = _latestData != null;

    return Scaffold(
      appBar: PreferredSize(
        preferredSize: const Size.fromHeight(60),
        child: Container(
          decoration: const BoxDecoration(
            color: AppColors.surface,
            border: Border(bottom: BorderSide(color: AppColors.border)),
          ),
          child: AppBar(
            titleSpacing: 16,
            title: Row(
              children: [
                Container(
                  width: 34,
                  height: 34,
                  decoration: BoxDecoration(
                    color: AppColors.botanical,
                    borderRadius: BorderRadius.circular(9),
                  ),
                  child: const Icon(Icons.eco_rounded, color: Colors.white, size: 19),
                ),
                const SizedBox(width: 10),
                const Flexible(
                  child: Text(
                    'Smart Soil',
                    overflow: TextOverflow.ellipsis,
                    style: TextStyle(
                      fontSize: 17,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                      letterSpacing: -0.2,
                    ),
                  ),
                ),
              ],
            ),
            actions: [
              StatusPill(
                label: !hasData ? 'Chờ dữ liệu' : (isOnline ? 'Trực tuyến' : 'Ngoại tuyến'),
                tone: !hasData
                    ? StatusTone.neutral
                    : (isOnline ? StatusTone.optimal : StatusTone.danger),
                showDot: true,
              ),
              IconButton(
                tooltip: _isAutoRefresh ? 'Đang tự làm mới (5s)' : 'Tự làm mới đang tắt',
                icon: Icon(
                  _isAutoRefresh ? Icons.sync_rounded : Icons.sync_disabled_rounded,
                  color: _isAutoRefresh ? AppColors.botanical : AppColors.inkMuted,
                  size: 21,
                ),
                onPressed: _toggleAutoRefresh,
              ),
              IconButton(
                tooltip: 'Làm mới ngay',
                icon: const Icon(Icons.refresh_rounded, color: AppColors.inkPrimary, size: 21),
                onPressed: () {
                  _loadData();
                  if (_hasOpenedMapTab) {
                    setState(() => _mapRefreshToken++);
                  }
                },
              ),
              const SizedBox(width: 4),
            ],
          ),
        ),
      ),
      body: IndexedStack(
        index: _selectedTabIndex,
        children: [
          OverviewTab(
            latestData: _latestData,
            aiRecommendation: _aiRecommendation,
            isLoading: _isLoading,
            errorMessage: _errorMessage,
            isAutoRefresh: _isAutoRefresh,
            completedActionKeys: _completedActionKeys,
            onToggleActionStep: _toggleActionStep,
            onRefresh: () => _loadData(),
          ),
          ControlTab(
            controlState: _controlState,
            isControlBusy: _isControlBusy,
            activeSession: _activeSession,
            isSessionBusy: _isSessionBusy,
            onDeviceCommand: _handleDeviceCommand,
            onStartSession: _handleStartSession,
            onStopSession: _handleStopSession,
            onRefresh: () => _loadData(),
          ),
          _hasOpenedMapTab
              ? SoilMapScreen(
                  deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
                  embeddedInTab: true,
                  autoLoadOnInit: widget.enableAutoFetch,
                  refreshToken: _mapRefreshToken,
                )
              : const SizedBox.shrink(),
          HistoryTab(
            medianHistory: _history,
            rawHistory: _rawHistory,
            onRefresh: () => _loadData(),
            onDeleteSingleRaw: _confirmDeleteSingleRaw,
            onDeleteBulkRaw: _confirmDeleteBulkRaw,
          ),
        ],
      ),
      bottomNavigationBar: Container(
        decoration: const BoxDecoration(
          color: AppColors.surface,
          border: Border(top: BorderSide(color: AppColors.border)),
        ),
        child: NavigationBar(
          selectedIndex: _selectedTabIndex,
          onDestinationSelected: (idx) => setState(() {
            _selectedTabIndex = idx;
            if (idx == 2) _hasOpenedMapTab = true;
          }),
          destinations: const [
            NavigationDestination(
              icon: Icon(Icons.dashboard_outlined),
              selectedIcon: Icon(Icons.dashboard_rounded),
              label: 'Tổng quan',
            ),
            NavigationDestination(
              icon: Icon(Icons.tune_outlined),
              selectedIcon: Icon(Icons.tune_rounded),
              label: 'Đo & ESP32',
            ),
            NavigationDestination(
              icon: Icon(Icons.map_outlined),
              selectedIcon: Icon(Icons.map_rounded),
              label: 'Bản đồ',
            ),
            NavigationDestination(
              icon: Icon(Icons.history_outlined),
              selectedIcon: Icon(Icons.history_rounded),
              label: 'Lịch sử',
            ),
          ],
        ),
      ),
    );
  }
}
