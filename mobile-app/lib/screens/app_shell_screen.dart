import 'dart:async';
import 'package:flutter/material.dart';
import '../models/ai_recommendation.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../models/wifi_management.dart';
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
  final WifiOverview? initialWifiOverview;
  final List<SoilData>? initialHistory;
  final List<RawSoilData>? initialRawHistory;

  const AppShellScreen({
    super.key,
    this.enableAutoFetch = true,
    this.initialLatest,
    this.initialAi,
    this.initialControl,
    this.initialSession,
    this.initialWifiOverview,
    this.initialHistory,
    this.initialRawHistory,
  });

  @override
  State<AppShellScreen> createState() => _AppShellScreenState();
}

class _AppShellScreenState extends State<AppShellScreen> with WidgetsBindingObserver {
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
  WifiOverview? _wifiOverview;
  bool _isWifiBusy = false;
  bool _isLoading = false;
  bool _isFetching = false;
  bool _isAppForeground = true;
  String? _errorMessage;
  Timer? _autoRefreshTimer;
  bool _isAutoRefresh = true;
  final Set<String> _completedActionKeys = {};

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _latestData = widget.initialLatest;
    _aiRecommendation = widget.initialAi;
    _controlState = widget.initialControl;
    _activeSession = widget.initialSession;
    _wifiOverview = widget.initialWifiOverview;
    _history = List<SoilData>.from(widget.initialHistory ?? const []);
    _rawHistory = List<RawSoilData>.from(widget.initialRawHistory ?? const []);
    _isLoading = widget.enableAutoFetch && _latestData == null;

    if (widget.enableAutoFetch) {
      _loadData();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _autoRefreshTimer?.cancel();
    _autoRefreshTimer = null;
    super.dispose();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.paused ||
        state == AppLifecycleState.inactive ||
        state == AppLifecycleState.detached ||
        state == AppLifecycleState.hidden) {
      _isAppForeground = false;
      _autoRefreshTimer?.cancel();
      _autoRefreshTimer = null;
    } else if (state == AppLifecycleState.resumed) {
      _isAppForeground = true;
      if (_isAutoRefresh && widget.enableAutoFetch) {
        _loadData(silent: true);
      }
    }
  }

  Duration get _currentPollInterval => (_controlState?.isMeasuring == true)
      ? const Duration(seconds: 5)
      : const Duration(seconds: 15);

  void _scheduleNextRefresh() {
    _autoRefreshTimer?.cancel();
    _autoRefreshTimer = null;
    if (_isAutoRefresh && widget.enableAutoFetch && _isAppForeground && mounted) {
      _autoRefreshTimer = Timer(_currentPollInterval, () {
        _loadData(silent: true);
      });
    }
  }

  void _toggleAutoRefresh() {
    setState(() {
      _isAutoRefresh = !_isAutoRefresh;
      if (_isAutoRefresh) {
        _scheduleNextRefresh();
      } else {
        _autoRefreshTimer?.cancel();
        _autoRefreshTimer = null;
      }
    });
    ScaffoldMessenger.of(context).showSnackBar(
      SnackBar(
        content: Text(
          _isAutoRefresh
              ? 'Đã bật tự làm mới (5s khi đo / 15s khi chờ)'
              : 'Đã tắt tự làm mới',
        ),
        duration: const Duration(seconds: 1),
      ),
    );
  }

  Future<T?> _safeFetch<T>(Future<T> Function() fn, T? fallback) async {
    try {
      return await fn();
    } catch (_) {
      return fallback;
    }
  }

  Future<void> _loadData({bool silent = false}) async {
    if (_isFetching) return;
    _isFetching = true;
    _autoRefreshTimer?.cancel();
    _autoRefreshTimer = null;

    if (!silent && mounted) {
      setState(() {
        _isLoading = true;
        _errorMessage = null;
      });
    }

    final deviceId = _latestData?.deviceId ?? 'ESP32_SOIL_01';
    final bool isFullLoad = !silent || _latestData == null;

    try {
      SoilData? latest = _latestData;
      List<SoilData> history = _history;
      List<RawSoilData> rawList = _rawHistory;
      AiRecommendation? aiRec = _aiRecommendation;
      MeasurementSession? activeSess = _activeSession;
      DeviceControlState? ctrlState = _controlState;
      WifiOverview? wifiOver = _wifiOverview;

      if (isFullLoad) {
        final results = await Future.wait<dynamic>([
          ApiService.fetchLatestTelemetry(deviceId: deviceId),
          _safeFetch(() => ApiService.fetchTelemetryHistory(deviceId: deviceId, limit: 12), _history),
          _safeFetch(() => ApiService.fetchAiRecommendation(deviceId: deviceId), _aiRecommendation),
          _safeFetch(() async {
            final sessions = await ApiService.fetchSessions(deviceId: deviceId);
            return sessions.where((s) => s.isActive).firstOrNull;
          }, _activeSession),
          _safeFetch(() => ApiService.fetchDeviceControl(deviceId: deviceId), _controlState),
          _safeFetch(() => ApiService.fetchRawTelemetryHistory(deviceId: deviceId, limit: 25), _rawHistory),
          _safeFetch(() => ApiService.fetchDeviceWifiOverview(deviceId: deviceId), _wifiOverview),
        ]);
        latest = results[0] as SoilData?;
        history = (results[1] as List<SoilData>?) ?? _history;
        aiRec = results[2] as AiRecommendation?;
        activeSess = results[3] as MeasurementSession?;
        ctrlState = results[4] as DeviceControlState?;
        rawList = (results[5] as List<RawSoilData>?) ?? _rawHistory;
        wifiOver = results[6] as WifiOverview?;
      } else {
        final futures = <Future<void>>[
          _safeFetch(() => ApiService.fetchDeviceControl(deviceId: deviceId), _controlState)
              .then((v) => ctrlState = v),
        ];

        if (_selectedTabIndex == 0) {
          futures.addAll([
            ApiService.fetchLatestTelemetry(deviceId: deviceId).then((v) => latest = v),
            _safeFetch(() => ApiService.fetchAiRecommendation(deviceId: deviceId), _aiRecommendation)
                .then((v) => aiRec = v),
          ]);
        } else if (_selectedTabIndex == 1) {
          futures.addAll([
            _safeFetch(() async {
              final sessions = await ApiService.fetchSessions(deviceId: deviceId);
              return sessions.where((s) => s.isActive).firstOrNull;
            }, _activeSession).then((v) => activeSess = v),
            _safeFetch(() => ApiService.fetchDeviceWifiOverview(deviceId: deviceId), _wifiOverview)
                .then((v) => wifiOver = v),
          ]);
        } else if (_selectedTabIndex == 3) {
          futures.addAll([
            _safeFetch(() => ApiService.fetchTelemetryHistory(deviceId: deviceId, limit: 12), _history)
                .then((v) => history = v ?? _history),
            _safeFetch(() => ApiService.fetchRawTelemetryHistory(deviceId: deviceId, limit: 25), _rawHistory)
                .then((v) => rawList = v ?? _rawHistory),
          ]);
        }

        await Future.wait(futures);
      }

      if (mounted) {
        setState(() {
          _latestData = latest;
          _history = history;
          _rawHistory = rawList;
          _controlState = ctrlState;
          _aiRecommendation = aiRec;
          _activeSession = activeSess;
          _wifiOverview = wifiOver;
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
      _scheduleNextRefresh();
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

  Future<bool> _handleWifiCommand(
    String action,
    String ssid,
    String? password,
    bool confirmDisconnect,
  ) async {
    final messenger = ScaffoldMessenger.of(context);
    setState(() => _isWifiBusy = true);
    try {
      final cmd = await ApiService.sendDeviceWifiCommand(
        deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
        action: action,
        ssid: ssid,
        password: password,
        confirmDisconnect: confirmDisconnect,
      );
      if (mounted) {
        messenger.showSnackBar(
          SnackBar(
            content: Text('Đã gửi lệnh ${cmd.actionLabelVi} "${cmd.ssid}" (#${cmd.id})'),
          ),
        );
        _loadData(silent: true);
      }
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
      if (mounted) setState(() => _isWifiBusy = false);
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
                tooltip: _isAutoRefresh
                    ? 'Đang tự làm mới (${_currentPollInterval.inSeconds}s)'
                    : 'Tự làm mới đang tắt',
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
            wifiOverview: _wifiOverview,
            isWifiBusy: _isWifiBusy,
            onDeviceCommand: _handleDeviceCommand,
            onStartSession: _handleStartSession,
            onStopSession: _handleStopSession,
            onWifiCommand: _handleWifiCommand,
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
          onDestinationSelected: (idx) {
            setState(() {
              _selectedTabIndex = idx;
              if (idx == 2) _hasOpenedMapTab = true;
            });
            if (widget.enableAutoFetch) {
              _loadData(silent: true);
            }
          },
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
