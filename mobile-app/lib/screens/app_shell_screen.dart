import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:latlong2/latlong.dart';
import '../models/ai_recommendation.dart';
import '../models/auth_models.dart';
import '../models/device_control.dart';
import '../models/offline_models.dart';
import '../models/soil_data.dart';
import '../models/survey_map.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../services/ble_soil_service.dart';
import '../services/gps_session_collector.dart';
import '../services/offline_local_store.dart';
import '../services/offline_sync_manager.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';
import '../widgets/active_measure_mini_bar.dart';
import '../widgets/app_toast.dart';
import '../widgets/offline_ble_sheet.dart';
import '../widgets/offline_queue_sheet.dart';
import '../widgets/pin_confirmation_sheet.dart';
import '../widgets/season_manager_sheet.dart';
import '../widgets/unified_measure_dock.dart';
import '../widgets/zone_picker_sheet.dart';
import 'control_tab.dart';
import 'device_claim_screen.dart';
import 'history_tab.dart';
import 'overview_tab.dart';
import 'profile_privacy_screen.dart';
import 'soil_map_screen.dart';

class AppShellScreen extends StatefulWidget {
  final bool enableAutoFetch;
  final AuthUser? currentUser;
  final ValueChanged<AuthUser>? onUserUpdated;
  final List<OwnedDevice>? initialOwnedDevices;
  final bool initialHasHistoricalData;
  final VoidCallback? onLogout;
  final SoilData? initialLatest;
  final AiRecommendation? initialAi;
  final DeviceControlState? initialControl;
  final WifiOverview? initialWifiOverview;
  final List<SoilData>? initialHistory;
  final List<RawSoilData>? initialRawHistory;
  final List<FarmZoneItem>? initialZones;
  final OfflineLocalStore? offlineStore;
  final OfflineSyncManager? syncManager;
  final BleSoilService? bleService;
  final GpsSessionCollector? gpsCollector;

  const AppShellScreen({
    super.key,
    this.enableAutoFetch = true,
    this.currentUser,
    this.onUserUpdated,
    this.initialOwnedDevices,
    this.initialHasHistoricalData = false,
    this.onLogout,
    this.initialLatest,
    this.initialAi,
    this.initialControl,
    this.initialWifiOverview,
    this.initialHistory,
    this.initialRawHistory,
    this.initialZones,
    this.offlineStore,
    this.syncManager,
    this.bleService,
    this.gpsCollector,
  });

  @override
  State<AppShellScreen> createState() => _AppShellScreenState();
}

class _AppShellScreenState extends State<AppShellScreen> with WidgetsBindingObserver {
  int _selectedTabIndex = 0;
  bool _hasOpenedMapTab = false;
  int _mapRefreshToken = 0;
  int? _lastMedianRecordId;
  AuthUser? _currentUser;
  List<OwnedDevice> _ownedDevices = [];
  bool _hasHistoricalData = false;
  String? _activeDeviceId;
  List<FarmZoneItem> _zones = [];
  int? _selectedZoneId;
  bool _hasUserSelectedZone = false;
  SoilData? _latestData;
  List<SoilData> _history = [];
  List<RawSoilData> _rawHistory = [];
  static const int _historyPageSize = 10;
  int _medianPage = 1;
  int? _medianTotalCount;
  bool _isLoadingMedianPage = false;
  int _rawPage = 1;
  int? _rawTotalCount;
  bool _isLoadingRawPage = false;
  bool _hasLoadedRawOnce = false;
  DeviceControlState? _controlState;
  bool _isControlBusy = false;
  bool _isStopDialogOpen = false;
  String _defaultEnvironmentLabel = 'Đất trồng thực tế';
  AiRecommendation? _aiRecommendation;
  AiProviderMode _aiProviderMode = AiProviderMode.internal;
  bool _isRetryingGemini = false;
  Timer? _geminiPollTimer;
  int _geminiPollAttempts = 0;
  static const int _maxGeminiPollAttempts = 8;
  WifiOverview? _wifiOverview;
  bool _isWifiBusy = false;
  bool _isLoading = false;
  bool _isFetching = false;
  bool _isAppForeground = true;
  String? _errorMessage;
  Timer? _autoRefreshTimer;
  late final GpsSessionCollector _gpsCollector;
  late final bool _ownsGpsCollector;
  Timer? _draftFallbackTimer;
  int? _trackingEpoch;
  int? _trackingBatchId;
  String? _trackingMode;
  bool _draftSentForEpoch = false;
  bool _isSendingDraft = false;
  double? _lastDraftAccuracyM;
  FilteredGpsEstimate? _lastSavedDraft;
  bool _updatedDraftAtNine = false;
  bool _movedWarningHandledForBatch = false;
  bool _isPinSheetOpen = false;
  String? _gpsStatusText;
  bool _gpsLowConfidence = false;
  String? _gpsWarningText;
  double? _gpsAccuracyM;
  bool _gpsReducedAccuracy = false;
  bool _gpsAvailable = true;
  bool _isAutoRefresh = true;
  final Set<String> _completedActionKeys = {};
  late final OfflineLocalStore _offlineStore;
  late final BleSoilService _bleService;
  late final bool _ownsBleService;
  String? _connectedBleDeviceId;
  OfflineSyncManager? _syncManager;
  bool _ownsSyncManager = false;
  bool _isOfflineMode = false;
  List<OfflineBatchRecord> _offlineQueue = [];
  List<SurveyPointData> _cachedSurveyPoints = [];

  List<OfflineBatchRecord> get _unsyncedOfflineBatches => _offlineQueue
      .where((b) => b.status != OfflineBatchStatus.synced)
      .toList(growable: false);

  int get _offlinePendingCount => _offlineQueue
      .where(
        (b) =>
            b.status == OfflineBatchStatus.pending ||
            b.status == OfflineBatchStatus.syncing ||
            b.status == OfflineBatchStatus.failed,
      )
      .length;

  int get _offlineRejectedCount => _offlineQueue
      .where((b) => b.status == OfflineBatchStatus.rejectedOwnership)
      .length;

  int get _offlineAttentionCount =>
      _offlinePendingCount + _offlineRejectedCount;

  OfflineBatchRecord? get _latestUnsyncedOfflineBatch {
    final unsynced = _offlineQueue
        .where((b) => b.status != OfflineBatchStatus.synced)
        .toList();
    if (unsynced.isEmpty) return null;
    unsynced.sort((a, b) => b.measuredAtUtc.compareTo(a.measuredAtUtc));
    return unsynced.first;
  }

  bool get _hasActiveDevice =>
      _activeDeviceId != null && _activeDeviceId!.isNotEmpty;

  OwnedDevice? get _activeDevice {
    if (!_hasActiveDevice) return null;
    for (final dev in _ownedDevices) {
      if (dev.deviceId == _activeDeviceId) return dev;
    }
    return _ownedDevices.isNotEmpty ? _ownedDevices.first : null;
  }

  bool get _isActiveDeviceOnline =>
      _controlState?.isOnline ??
      _activeDevice?.isOnline ??
      (_latestData?.isOnline ?? false);

  CenterMeasureMode _resolveCurrentCenterMode() => resolveCenterMeasureMode(
        hasActiveDevice: _hasActiveDevice,
        isPhoneOffline: _isOfflineMode,
        isDeviceOnline: _isActiveDeviceOnline,
        isBleConnected:
            _connectedBleDeviceId != null && _connectedBleDeviceId!.isNotEmpty,
        isMeasuringOnline: _controlState?.isMeasuring == true,
      );

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _offlineStore = widget.offlineStore ?? OfflineLocalStore();
    _ownsGpsCollector = widget.gpsCollector == null;
    _gpsCollector = widget.gpsCollector ?? GpsSessionCollector();
    _ownsBleService = widget.bleService == null;
    _bleService = widget.bleService ?? BleSoilService();
    _connectedBleDeviceId =
        _bleService.isConnected ? _bleService.connectedDevice?.deviceId : null;
    _bleService.connectedDeviceListenable.addListener(_onBleConnectionChanged);
    _ownedDevices = List<OwnedDevice>.from(widget.initialOwnedDevices ?? const []);
    _currentUser = widget.currentUser;
    if (widget.initialZones != null && widget.initialZones!.isNotEmpty) {
      _zones = List<FarmZoneItem>.from(widget.initialZones!);
      _selectedZoneId = _zones.first.id;
      _hasUserSelectedZone = true;
    }
    _hasHistoricalData = widget.initialHasHistoricalData ||
        widget.initialLatest != null ||
        (widget.initialHistory?.isNotEmpty ?? false);
    _activeDeviceId =
        _ownedDevices.isNotEmpty ? _ownedDevices.first.deviceId : null;
    _latestData = widget.initialLatest;
    _lastMedianRecordId = widget.initialLatest?.id;
    _aiRecommendation = widget.initialAi;
    _controlState = widget.initialControl;
    final initialLabel = widget.initialControl?.currentEnvironmentLabel?.trim();
    if (initialLabel != null && initialLabel.isNotEmpty) {
      _defaultEnvironmentLabel = initialLabel;
    }
    _wifiOverview = widget.initialWifiOverview;
    _history = List<SoilData>.from(widget.initialHistory ?? const []);
    _rawHistory = List<RawSoilData>.from(widget.initialRawHistory ?? const []);
    _isLoading = widget.enableAutoFetch && _latestData == null;

    if (widget.syncManager != null) {
      _syncManager = widget.syncManager;
      _ownsSyncManager = false;
      _syncManager!.state.addListener(_onSyncStateChanged);
    } else if (widget.enableAutoFetch && widget.currentUser != null) {
      _syncManager = OfflineSyncManager(
        store: _offlineStore,
        onSyncCompletedWithNewData: _handleSyncCompletedWithNewData,
      );
      _ownsSyncManager = true;
      _syncManager!.state.addListener(_onSyncStateChanged);
    }

    if (widget.currentUser != null) {
      unawaited(_bootstrapOfflineAndFetch());
    } else if (widget.enableAutoFetch) {
      _loadData();
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _bleService.connectedDeviceListenable.removeListener(_onBleConnectionChanged);
    if (_ownsBleService) {
      _bleService.dispose();
    }
    _syncManager?.state.removeListener(_onSyncStateChanged);
    if (_ownsSyncManager) {
      _syncManager?.dispose();
    }
    _draftFallbackTimer?.cancel();
    _draftFallbackTimer = null;
    if (_ownsGpsCollector) {
      _gpsCollector.dispose();
    }
    _autoRefreshTimer?.cancel();
    _autoRefreshTimer = null;
    _cancelGeminiPolling();
    super.dispose();
  }

  void _cancelGeminiPolling() {
    _geminiPollTimer?.cancel();
    _geminiPollTimer = null;
    _geminiPollAttempts = 0;
  }

  void _syncGeminiPollingFor(AiRecommendation? rec) {
    if (!widget.enableAutoFetch || _isOfflineMode) {
      _cancelGeminiPolling();
      return;
    }
    if (rec?.geminiMeta?.isPending != true) {
      _cancelGeminiPolling();
      return;
    }
    if (_geminiPollTimer != null) return;
    _geminiPollAttempts = 0;
    _geminiPollTimer = Timer.periodic(const Duration(milliseconds: 2500), (timer) {
      if (!mounted) {
        _cancelGeminiPolling();
        return;
      }
      _geminiPollAttempts++;
      if (_geminiPollAttempts > _maxGeminiPollAttempts) {
        _cancelGeminiPolling();
        return;
      }
      unawaited(_pollGeminiRecommendationOnce());
    });
  }

  Future<void> _pollGeminiRecommendationOnce() async {
    final devId = _activeDeviceId;
    if (devId == null || devId.isEmpty || !mounted) {
      _cancelGeminiPolling();
      return;
    }
    try {
      final refreshed = await ApiService.fetchAiRecommendation(
        deviceId: devId,
        zoneId: _selectedZoneId,
      );
      if (!mounted || refreshed == null) return;
      setState(() {
        _aiRecommendation = refreshed;
      });
      if (refreshed.geminiMeta?.isPending != true) {
        _cancelGeminiPolling();
      }
    } catch (_) {
      // Giữ lịch poll tới hết số lượt tối đa
    }
  }

  void _handleAiProviderModeChanged(AiProviderMode mode) {
    if (_aiProviderMode == mode) return;
    setState(() {
      _aiProviderMode = mode;
    });
    final user = widget.currentUser;
    if (user != null) {
      unawaited(_offlineStore.saveAiProviderMode(user.id, mode));
    }
  }

  Future<void> _handleRetryGeminiAnalysis() async {
    final evalId = _aiRecommendation?.evaluationId;
    if (evalId == null || _isRetryingGemini) return;
    setState(() {
      _isRetryingGemini = true;
    });
    try {
      final meta = await ApiService.triggerGeminiAnalysis(evalId);
      if (!mounted) return;
      setState(() {
        _isRetryingGemini = false;
        if (_aiRecommendation != null) {
          _aiRecommendation = _aiRecommendation!.copyWithGemini(
            geminiMeta: meta ?? const GeminiMeta(status: 'PENDING'),
          );
        }
      });
      _cancelGeminiPolling();
      _syncGeminiPollingFor(_aiRecommendation);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _isRetryingGemini = false;
      });
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  void _onSyncStateChanged() {
    if (!mounted) return;
    unawaited(_reloadOfflineQueue());
  }

  void _handleSyncCompletedWithNewData() {
    if (!mounted) return;
    setState(() {
      _isOfflineMode = false;
      _mapRefreshToken++;
    });
    unawaited(_reloadOfflineQueue());
    if (widget.enableAutoFetch) {
      unawaited(_loadData(silent: true));
    }
  }

  Future<void> _bootstrapOfflineAndFetch() async {
    final user = widget.currentUser;
    if (user != null) {
      await _hydrateOfflineState(user.id);
      if (_syncManager != null) {
        unawaited(_syncManager!.initialize(user.id));
      }
    }
    if (widget.enableAutoFetch && mounted) {
      await _loadData();
    }
  }

  Future<void> _hydrateOfflineState(int userId) async {
    try {
      final cache = await _offlineStore.loadCache(userId);
      final queue = await _offlineStore.loadQueue(userId);
      final savedZoneId = await _offlineStore.loadSelectedZoneId(userId);
      final savedAiMode = await _offlineStore.loadAiProviderMode(userId);
      if (!mounted) return;
      setState(() {
        _offlineQueue = queue;
        _aiProviderMode = savedAiMode;
        if (cache != null) {
          if (_ownedDevices.isEmpty && cache.ownedDevices.isNotEmpty) {
            _ownedDevices = List<OwnedDevice>.from(cache.ownedDevices);
            _activeDeviceId ??= _ownedDevices.first.deviceId;
          }
          if (_zones.isEmpty && cache.zones.isNotEmpty) {
            _zones = List<FarmZoneItem>.from(cache.zones);
            if (!_hasUserSelectedZone && _selectedZoneId == null) {
              if (savedZoneId != null &&
                  _zones.any((z) => z.id == savedZoneId)) {
                _selectedZoneId = savedZoneId;
                _hasUserSelectedZone = true;
              } else {
                _selectedZoneId = _zones.first.id;
              }
            }
          }
          if (_cachedSurveyPoints.isEmpty &&
              cache.cachedSurveyPoints.isNotEmpty) {
            _cachedSurveyPoints = List<SurveyPointData>.from(
              cache.cachedSurveyPoints,
            );
          }
          if (_latestData == null && cache.latestSoilData != null) {
            _latestData = cache.latestSoilData;
            _lastMedianRecordId ??= cache.latestSoilData?.id;
            _hasHistoricalData = true;
          }
          if (_latestData != null ||
              _ownedDevices.isNotEmpty ||
              _offlineQueue.isNotEmpty ||
              _cachedSurveyPoints.isNotEmpty) {
            _isLoading = false;
          }
        }
      });
    } catch (_) {}
  }

  Future<void> _reloadOfflineQueue() async {
    final user = widget.currentUser;
    if (user == null) return;
    try {
      final queue = await _offlineStore.loadQueue(user.id);
      if (!mounted) return;
      setState(() {
        _offlineQueue = queue;
      });
    } catch (_) {}
  }

  Future<void> _persistOfflineCache({
    required List<OwnedDevice> ownedDevices,
    required List<FarmZoneItem> zones,
    required SoilData? latestData,
    List<SurveyPointData>? cachedSurveyPoints,
  }) async {
    final user = widget.currentUser;
    if (user == null) return;
    try {
      final existing = await _offlineStore.loadCache(user.id);
      final pointsToSave = cachedSurveyPoints ??
          (_cachedSurveyPoints.isNotEmpty
              ? _cachedSurveyPoints
              : (existing?.cachedSurveyPoints ?? const <SurveyPointData>[]));
      await _offlineStore.saveCache(
        OfflineUserCache(
          userId: user.id,
          ownedDevices: ownedDevices,
          zones: zones,
          cachedSurveyPoints: pointsToSave,
          latestSoilData: latestData ?? existing?.latestSoilData,
          cachedAtUtc: DateTime.now().toUtc(),
        ),
      );
    } catch (_) {}
  }

  void _handleSurveyPointsLoaded(List<SurveyPointData> points) {
    if (!mounted) return;
    setState(() {
      _cachedSurveyPoints = List<SurveyPointData>.from(points);
    });
    unawaited(
      _persistOfflineCache(
        ownedDevices: _ownedDevices,
        zones: _zones,
        latestData: _latestData,
        cachedSurveyPoints: points,
      ),
    );
  }

  OfflineSyncManager _ensureSyncManager() {
    final existing = _syncManager;
    if (existing != null) return existing;
    final created = OfflineSyncManager(
      store: _offlineStore,
      onSyncCompletedWithNewData: _handleSyncCompletedWithNewData,
    );
    _syncManager = created;
    _ownsSyncManager = true;
    created.state.addListener(_onSyncStateChanged);
    final user = widget.currentUser;
    if (user != null) {
      unawaited(created.initialize(user.id));
    }
    return created;
  }

  void _onBleConnectionChanged() {
    if (!mounted) return;
    final nextId =
        _bleService.isConnected ? _bleService.connectedDevice?.deviceId : null;
    if (nextId != _connectedBleDeviceId) {
      setState(() {
        _connectedBleDeviceId = nextId;
      });
    }
  }

  Future<void> _disconnectBle() async {
    await _bleService.disconnect();
    if (!mounted) return;
    AppToast.show(
      context,
      'Đã ngắt kết nối Bluetooth với máy đo.',
      tone: AppToastTone.info,
    );
  }

  List<OfflineReferencePoint> _buildOfflineReferencePoints() {
    final refs = <OfflineReferencePoint>[];
    for (final pt in _cachedSurveyPoints) {
      if (_selectedZoneId != null &&
          _zones.any((z) => z.id == _selectedZoneId) &&
          pt.lat.isFinite &&
          pt.lon.isFinite) {
        refs.add(
          OfflineReferencePoint(
            point: LatLng(pt.lat, pt.lon),
            label: pt.pointLabel,
            isPending: false,
          ),
        );
      } else if (_selectedZoneId == null &&
          pt.lat.isFinite &&
          pt.lon.isFinite) {
        refs.add(
          OfflineReferencePoint(
            point: LatLng(pt.lat, pt.lon),
            label: pt.pointLabel,
            isPending: false,
          ),
        );
      }
    }
    for (final batch in _unsyncedOfflineBatches) {
      final lat = batch.lat;
      final lon = batch.lon;
      if (lat == null || lon == null || !lat.isFinite || !lon.isFinite) {
        continue;
      }
      if (_selectedZoneId != null && batch.zoneId != _selectedZoneId) {
        continue;
      }
      refs.add(
        OfflineReferencePoint(
          point: LatLng(lat, lon),
          label: batch.pointLabel ?? batch.environmentLabel,
          isPending: true,
        ),
      );
    }
    return refs;
  }

  FarmZoneItem? get _activeZone {
    final zid = _selectedZoneId;
    if (zid == null) return null;
    for (final z in _zones) {
      if (z.id == zid) return z;
    }
    return null;
  }

  void _selectZone(int? zoneId, {bool refreshAfter = true}) {
    setState(() {
      _hasUserSelectedZone = true;
      _selectedZoneId = zoneId;
      if (_hasOpenedMapTab) {
        _mapRefreshToken++;
      }
    });
    final userId = widget.currentUser?.id;
    if (userId != null) {
      unawaited(_offlineStore.saveSelectedZoneId(userId, zoneId));
    }
    if (refreshAfter && widget.enableAutoFetch && !_isOfflineMode) {
      unawaited(_loadData(silent: true));
    }
  }

  void _upsertZoneInState(FarmZoneItem zone) {
    setState(() {
      final idx = _zones.indexWhere((z) => z.id == zone.id);
      if (idx >= 0) {
        _zones = List<FarmZoneItem>.from(_zones)..[idx] = zone;
      } else {
        _zones = [..._zones, zone];
      }
      _hasUserSelectedZone = true;
      _selectedZoneId = zone.id;
      if (_hasOpenedMapTab) {
        _mapRefreshToken++;
      }
    });
    final userId = widget.currentUser?.id;
    if (userId != null) {
      unawaited(_offlineStore.saveSelectedZoneId(userId, zone.id));
    }
    if (widget.enableAutoFetch && !_isOfflineMode) {
      unawaited(_loadData(silent: true));
    }
  }

  Future<FarmZoneItem?> _openZonePicker({bool requireForMeasure = false}) async {
    final picked = await showZonePickerSheet(
      context,
      zones: _zones,
      selectedZoneId: _selectedZoneId,
      requireForMeasure: requireForMeasure,
      isOfflineMode: _isOfflineMode,
      onCreateZone: (name, cropType, soilType) async {
        return ApiService.createQuickZone(
          name,
          cropType: cropType,
          soilType: soilType,
        );
      },
      onUpdateZone: (zoneId, name, cropType, soilType) async {
        final existing = _zones.where((z) => z.id == zoneId).firstOrNull;
        return ApiService.updateZone(
          zoneId: zoneId,
          name: name,
          cropType: cropType,
          soilType: soilType,
          updateSoilType: true,
          farmName: existing?.farmName ?? 'Vườn của tôi',
        );
      },
    );
    if (picked != null && mounted) {
      _upsertZoneInState(picked);
      if (!requireForMeasure) {
        AppToast.show(
          context,
          'Đang làm việc trên ${picked.pillLabel}',
          tone: AppToastTone.success,
        );
      }
    }
    return picked;
  }

  Future<void> _openOfflineBleMeasure({bool autoStartWhenConnected = false}) async {
    final userId = widget.currentUser?.id ?? 0;
    final saved = await showOfflineBleMeasureSheet(
      context,
      userId: userId,
      ownedDevices: _ownedDevices,
      zones: _zones,
      initialZoneId: _selectedZoneId,
      existingMapPoints: _buildOfflineReferencePoints(),
      store: _offlineStore,
      bleService: _bleService,
      autoStartWhenConnected: autoStartWhenConnected,
      onBatchSaved: (_) {
        unawaited(_reloadOfflineQueue());
        unawaited(_syncManager?.refreshCounts());
        if (_hasOpenedMapTab && mounted) {
          setState(() => _mapRefreshToken++);
        }
      },
    );
    await _reloadOfflineQueue();
    await _syncManager?.refreshCounts();
    if (saved != null && mounted) {
      final zName = _activeZone?.name ?? 'lô đã chọn';
      AppToast.show(
        context,
        'Đã lưu điểm đo ngoại tuyến vào $zName.',
        tone: AppToastTone.success,
      );
    }
  }

  Future<void> _confirmStopActiveMeasurement() async {
    if (_isStopDialogOpen || !mounted) return;
    _isStopDialogOpen = true;
    try {
      final ok = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Dừng đo đất?'),
          content: const Text(
            'Quá trình gom mẫu hiện tại sẽ dừng lại và không chốt lô trung vị cho lượt này.',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Tiếp tục đo'),
            ),
            ElevatedButton(
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.dangerDot,
                foregroundColor: Colors.white,
              ),
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Dừng đo'),
            ),
          ],
        ),
      );
      if (ok == true && mounted) {
        await _handleDeviceCommand('stop', null, true, _defaultEnvironmentLabel);
      }
    } finally {
      _isStopDialogOpen = false;
    }
  }

  Future<void> _handleCenterMeasureTap() async {
    if (_isControlBusy) return;

    final mode = _resolveCurrentCenterMode();
    if (mode == CenterMeasureMode.measuringOnline) {
      await _confirmStopActiveMeasurement();
      return;
    }

    if (!AppToast.allowAction(
      'center_measure_cta',
      cooldown: const Duration(milliseconds: 500),
    )) {
      return;
    }

    switch (mode) {
      case CenterMeasureMode.noDevice:
        if (_isOfflineMode) {
          AppToast.show(
            context,
            'Chưa có máy đo được ghép nối. Cần có mạng để quét mã QR ghép máy.',
            tone: AppToastTone.warning,
          );
          return;
        }
        await _openClaimScreen();
        return;
      case CenterMeasureMode.measuringOnline:
        await _confirmStopActiveMeasurement();
        return;
      case CenterMeasureMode.offlineBle:
      case CenterMeasureMode.offlineBleConnected:
        if (_activeZone == null) {
          final picked = await _openZonePicker(requireForMeasure: true);
          if (picked == null || !mounted) return;
        }
        await _openOfflineBleMeasure(
          autoStartWhenConnected: mode == CenterMeasureMode.offlineBleConnected,
        );
        return;
      case CenterMeasureMode.onlineWifi:
        if (_activeZone == null) {
          final picked = await _openZonePicker(requireForMeasure: true);
          if (picked == null || !mounted) return;
        }
        await _handleDeviceCommand(
          'start_batch',
          10,
          true,
          _defaultEnvironmentLabel,
        );
        return;
    }
  }

  Future<void> _openOfflineQueue() async {
    final userId = widget.currentUser?.id ?? 0;
    final manager = _ensureSyncManager();
    await showOfflineQueueSheet(
      context,
      userId: userId,
      store: _offlineStore,
      syncManager: manager,
      onQueueChanged: () {
        unawaited(_reloadOfflineQueue());
      },
    );
    await _reloadOfflineQueue();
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

  void _stopParallelGpsTracking({bool clearStatus = false}) {
    _draftFallbackTimer?.cancel();
    _draftFallbackTimer = null;
    unawaited(_gpsCollector.stop());
    _trackingEpoch = null;
    _trackingBatchId = null;
    _trackingMode = null;
    _draftSentForEpoch = false;
    _lastDraftAccuracyM = null;
    _lastSavedDraft = null;
    _updatedDraftAtNine = false;
    _movedWarningHandledForBatch = false;
    if (clearStatus && mounted) {
      setState(() {
        _gpsStatusText = null;
        _gpsLowConfidence = false;
        _gpsWarningText = null;
        _gpsAccuracyM = null;
        _gpsReducedAccuracy = false;
        _gpsAvailable = true;
      });
    }
  }

  Future<SoilBatchItem?> _sendLocationDraft(
    FilteredGpsEstimate estimate, {
    int? epochOverride,
  }) async {
    final int? targetEpoch = epochOverride ?? _trackingEpoch;
    final String? deviceId = _activeDeviceId;
    if (deviceId == null ||
        deviceId.isEmpty ||
        targetEpoch == null ||
        _isSendingDraft ||
        estimate.accuracyM > 25.0) {
      return null;
    }
    _isSendingDraft = true;
    try {
      final batch = await ApiService.putBatchLocationDraft(
        deviceId: deviceId,
        controlEpoch: targetEpoch,
        lat: estimate.lat,
        lon: estimate.lon,
        accuracyM: estimate.accuracyM,
        coordSource: 'gps_filtered',
        zoneId: _selectedZoneId,
      );
      if (targetEpoch == _trackingEpoch) {
        _draftSentForEpoch = true;
        _lastDraftAccuracyM = estimate.accuracyM;
        if (_lastSavedDraft == null || estimate.accuracyM < _lastSavedDraft!.accuracyM) {
          _lastSavedDraft = estimate;
        }
        _trackingBatchId ??= batch.id;
      }
      return batch;
    } catch (_) {
      return null;
    } finally {
      _isSendingDraft = false;
    }
  }

  void _onGpsCollectorUpdate(GpsCollectorSnapshot snap) {
    if (!mounted) return;
    final est = snap.estimate;
    setState(() {
      _gpsStatusText = snap.formattedStatus;
      _gpsLowConfidence = est?.lowConfidence == true;
      _gpsAccuracyM = est?.accuracyM ?? snap.latestAccuracyM;
      _gpsReducedAccuracy = snap.isReducedAccuracy;
      _gpsAvailable = !snap.isReducedAccuracy;
      if (snap.isReducedAccuracy) {
        _gpsWarningText = FarmerLabels.gpsSignal(
          null,
          isReducedAccuracy: true,
        ).hint;
      } else if (!_movedWarningHandledForBatch) {
        _gpsWarningText = null;
      }
    });

    if (_trackingMode == 'CONTINUOUS' && snap.movedTooFar && !_movedWarningHandledForBatch) {
      _movedWarningHandledForBatch = true;
      const warningMsg =
          'Bạn vừa di chuyển khỏi vị trí đo nên mẫu này chưa tự gắn vị trí. Hãy chấm tay trong mục «Chưa có vị trí».';
      setState(() {
        _gpsWarningText = warningMsg;
      });
      AppToast.show(context, warningMsg, tone: AppToastTone.warning);
      final int? batchIdToClear = _trackingBatchId ?? _controlState?.activeBatchId;
      if (batchIdToClear != null) {
        unawaited(
          ApiService.patchBatchLocation(
            batchId: batchIdToClear,
            locationStatus: 'UNLOCATED',
          ).catchError((_) => SoilBatchItem(
                id: batchIdToClear,
                deviceId: _activeDeviceId ?? '',
                controlEpoch: _trackingEpoch ?? 0,
                batchSeq: 0,
                mode: 'CONTINUOUS',
                sampleStatus: 'COLLECTING',
                locationStatus: 'UNLOCATED',
              )),
        );
      }
      return;
    }

    if (!_movedWarningHandledForBatch &&
        !_draftSentForEpoch &&
        est != null &&
        est.accuracyM <= 25.0 &&
        snap.highPrecisionCount >= 25) {
      unawaited(_sendLocationDraft(est));
    }
  }

  Future<void> _openPinConfirmationAfterBatch({
    required int batchId,
    required FilteredGpsEstimate? estimate,
  }) async {
    if (!mounted || _isPinSheetOpen) return;
    _isPinSheetOpen = true;
    try {
      // GPS đủ chuẩn (<= 12 m): tự động xác nhận lưu luôn không làm phiền người dùng.
      if (estimate != null && shouldAutoSaveGpsLocation(estimate.accuracyM)) {
        try {
          await ApiService.patchBatchLocation(
            batchId: batchId,
            locationStatus: 'CONFIRMED',
            lat: estimate.lat,
            lon: estimate.lon,
            accuracyM: estimate.accuracyM,
            coordSource: 'gps_filtered',
            zoneId: _selectedZoneId,
          );
          if (mounted) {
            setState(() {
              if (_hasOpenedMapTab) {
                _mapRefreshToken++;
              }
            });
            final zName = _activeZone?.name;
            AppToast.show(
              context,
              zName != null
                  ? 'Đã tự lưu điểm đo vào $zName (GPS ±${estimate.accuracyM.round()} m).'
                  : 'Đã tự lưu điểm đo lên bản đồ (GPS ±${estimate.accuracyM.round()} m).',
              tone: AppToastTone.success,
            );
          }
          return;
        } catch (_) {
          // Nếu auto-save gặp lỗi mạng thì mở bảng xác nhận thủ công như bình thường.
        }
      }

      if (!mounted) return;
      final confirmed = await showPinConfirmationSheet(
        context,
        batchId: batchId,
        title: FarmerLabels.pinSheetTitle,
        initialLat: estimate?.lat,
        initialLon: estimate?.lon,
        initialAccuracyM: estimate?.accuracyM,
        initialCoordSource: estimate != null ? 'gps_filtered' : null,
        zoneId: _selectedZoneId,
      );
      if (confirmed != null && mounted) {
        setState(() {
          if (_hasOpenedMapTab) {
            _mapRefreshToken++;
          }
        });
        AppToast.show(
          context,
          confirmed.coordSource == 'manual_pin'
              ? 'Đã lưu vị trí chấm tay trên bản đồ.'
              : 'Đã lưu vị trí đo trên bản đồ.',
          tone: AppToastTone.success,
        );
      }
    } finally {
      _isPinSheetOpen = false;
    }
  }

  Future<void> _openClaimScreen() async {
    final claimed = await Navigator.of(context).push<OwnedDevice>(
      MaterialPageRoute<OwnedDevice>(
        builder: (_) => const DeviceClaimScreen(),
      ),
    );
    if (claimed != null && mounted) {
      await ApiService.storage.saveActiveDeviceId(claimed.deviceId);
      setState(() {
        final next = List<OwnedDevice>.from(_ownedDevices)
          ..removeWhere((d) => d.deviceId == claimed.deviceId)
          ..insert(0, claimed);
        _ownedDevices = next;
        _activeDeviceId = claimed.deviceId;
      });
      await _loadData();
      if (_hasOpenedMapTab && mounted) {
        setState(() => _mapRefreshToken++);
      }
    }
  }

  Future<void> _selectActiveDevice(String deviceId) async {
    if (deviceId == _activeDeviceId) return;
    await ApiService.storage.saveActiveDeviceId(deviceId);
    if (!mounted) return;
    setState(() {
      _activeDeviceId = deviceId;
      _controlState = null;
      _wifiOverview = null;
    });
    await _loadData();
    if (_hasOpenedMapTab && mounted) {
      setState(() => _mapRefreshToken++);
    }
  }

  Future<void> _confirmUnbindActiveDevice() async {
    final active = _activeDevice;
    if (active == null) return;
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Hủy kết nối thiết bị?'),
        content: Text(
          'Hủy kết nối máy "${active.displayLabel}" khỏi tài khoản của bạn? '
          'Toàn bộ lịch sử đo, bản đồ và chẩn đoán AI cũ của bạn vẫn được giữ nguyên.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Giữ lại'),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: AppColors.dangerDot,
              foregroundColor: Colors.white,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Hủy kết nối'),
          ),
        ],
      ),
    );
    if (ok != true || !mounted) return;

    try {
      _stopParallelGpsTracking(clearStatus: true);
      await ApiService.unbindDevice(active.deviceId);
      await ApiService.storage.saveActiveDeviceId(null);
      if (!mounted) return;
      AppToast.show(
        context,
        'Đã hủy kết nối máy ${active.deviceId}.',
        tone: AppToastTone.info,
      );
      setState(() {
        _ownedDevices = _ownedDevices
            .where((d) => d.deviceId != active.deviceId)
            .toList();
        _activeDeviceId =
            _ownedDevices.isNotEmpty ? _ownedDevices.first.deviceId : null;
        _controlState = null;
        _wifiOverview = null;
      });
      await _loadData();
      if (_hasOpenedMapTab && mounted) {
        setState(() => _mapRefreshToken++);
      }
    } catch (e) {
      if (!mounted) return;
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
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
    if (!AppToast.allowAction(
      'toggle_auto_refresh',
      cooldown: const Duration(milliseconds: 350),
    )) {
      return;
    }
    setState(() {
      _isAutoRefresh = !_isAutoRefresh;
      if (_isAutoRefresh) {
        _scheduleNextRefresh();
      } else {
        _autoRefreshTimer?.cancel();
        _autoRefreshTimer = null;
      }
    });
    AppToast.show(
      context,
      _isAutoRefresh
          ? 'Đã bật tự cập nhật dữ liệu'
          : 'Đã tắt tự cập nhật dữ liệu',
      tone: AppToastTone.info,
      duration: const Duration(milliseconds: 1600),
    );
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

    final bool isFullLoad = !silent || _latestData == null;
    bool sawOfflineError = false;
    bool anyNetworkSuccess = false;

    Future<T?> safeFetch<T>(Future<T> Function() fn, T? fallback) async {
      try {
        final value = await fn();
        anyNetworkSuccess = true;
        return value;
      } catch (e) {
        if (ApiService.isNetworkOfflineError(e)) {
          sawOfflineError = true;
        }
        return fallback;
      }
    }

    try {
      List<OwnedDevice> ownedDevices = _ownedDevices;
      bool hasHistorical = _hasHistoricalData;
      String? activeId = _activeDeviceId;

      if (isFullLoad || _ownedDevices.isEmpty) {
        final summary = await safeFetch(() => ApiService.fetchMyDevices(), null);
        if (summary != null) {
          ownedDevices = summary.devices;
          hasHistorical = summary.hasHistoricalData;
          final savedId = await ApiService.storage.readActiveDeviceId();
          final ids = ownedDevices.map((d) => d.deviceId).toList();
          if (activeId != null && ids.contains(activeId)) {
            // giữ nguyên lựa chọn hiện tại
          } else if (savedId != null && ids.contains(savedId)) {
            activeId = savedId;
          } else {
            activeId = ids.isNotEmpty ? ids.first : null;
          }
          await ApiService.storage.saveActiveDeviceId(activeId);
        }
      }

      SoilData? latest = _latestData;
      List<SoilData> history = _history;
      int? medianTotal = _medianTotalCount;
      List<RawSoilData> rawList = _rawHistory;
      int? rawTotal = _rawTotalCount;
      AiRecommendation? aiRec = _aiRecommendation;
      DeviceControlState? ctrlState = activeId != null ? _controlState : null;
      WifiOverview? wifiOver = activeId != null ? _wifiOverview : null;
      List<FarmZoneItem> zones = _zones;

      if (isFullLoad) {
        final results = await Future.wait<dynamic>([
          ApiService.fetchLatestTelemetry(deviceId: activeId).then((v) {
            anyNetworkSuccess = true;
            return v;
          }),
          safeFetch<PagedResult<SoilData>?>(
            () => ApiService.fetchTelemetryHistoryPage(
              deviceId: activeId,
              page: _medianPage,
              pageSize: _historyPageSize,
            ),
            null,
          ),
          if (activeId != null)
            safeFetch(
              () => ApiService.fetchDeviceControl(deviceId: activeId!),
              _controlState,
            )
          else
            Future<DeviceControlState?>.value(null),
          if (_hasLoadedRawOnce)
            safeFetch<PagedResult<RawSoilData>?>(
              () => ApiService.fetchRawTelemetryHistoryPage(
                deviceId: activeId,
                page: _rawPage,
                pageSize: _historyPageSize,
              ),
              null,
            )
          else
            Future<PagedResult<RawSoilData>?>.value(null),
          if (activeId != null)
            safeFetch(
              () => ApiService.fetchDeviceWifiOverview(deviceId: activeId!),
              _wifiOverview,
            )
          else
            Future<WifiOverview?>.value(null),
          safeFetch(() => ApiService.fetchAllZones(), _zones),
        ]);
        latest = results[0] as SoilData?;
        final pagedMedian = results[1] as PagedResult<SoilData>?;
        if (pagedMedian != null) {
          history = pagedMedian.items;
          medianTotal = pagedMedian.totalCount;
        }
        ctrlState = results[2] as DeviceControlState?;
        final pagedRaw = results[3] as PagedResult<RawSoilData>?;
        if (pagedRaw != null) {
          rawList = pagedRaw.items;
          rawTotal = pagedRaw.totalCount;
        }
        wifiOver = results[4] as WifiOverview?;
        zones = (results[5] as List<FarmZoneItem>?) ?? _zones;

        final aiTargetDevice = activeId ?? latest?.deviceId;
        if (aiTargetDevice != null && aiTargetDevice.isNotEmpty) {
          aiRec = await safeFetch<AiRecommendation?>(
            () => ApiService.fetchAiRecommendation(
              deviceId: aiTargetDevice,
              zoneId: _selectedZoneId,
            ),
            _aiRecommendation,
          );
        } else {
          aiRec = null;
        }
      } else {
        final wasMeasuring = _controlState?.isMeasuring == true;
        final futures = <Future<void>>[];
        if (activeId != null) {
          futures.add(
            safeFetch(
              () => ApiService.fetchDeviceControl(deviceId: activeId!),
              _controlState,
            ).then((v) => ctrlState = v),
          );
        }

        final shouldFetchLatest =
            _selectedTabIndex == 0 || _selectedTabIndex == 2 || wasMeasuring;

        if (_selectedTabIndex == 0) {
          futures.add(
            ApiService.fetchLatestTelemetry(deviceId: activeId).then((v) {
              anyNetworkSuccess = true;
              latest = v;
            }),
          );
        } else {
          if (shouldFetchLatest) {
            futures.add(
              safeFetch<SoilData?>(
                () => ApiService.fetchLatestTelemetry(deviceId: activeId),
                _latestData,
              ).then((v) => latest = v),
            );
          }
          if (_selectedTabIndex == 1 && activeId != null) {
            futures.add(
              safeFetch(
                () => ApiService.fetchDeviceWifiOverview(deviceId: activeId!),
                _wifiOverview,
              ).then((v) => wifiOver = v),
            );
          } else if (_selectedTabIndex == 3) {
            futures.add(
              safeFetch<PagedResult<SoilData>?>(
                () => ApiService.fetchTelemetryHistoryPage(
                  deviceId: activeId,
                  page: _medianPage,
                  pageSize: _historyPageSize,
                ),
                null,
              ).then((v) {
                if (v != null) {
                  history = v.items;
                  medianTotal = v.totalCount;
                }
              }),
            );
            if (_hasLoadedRawOnce) {
              futures.add(
                safeFetch<PagedResult<RawSoilData>?>(
                  () => ApiService.fetchRawTelemetryHistoryPage(
                    deviceId: activeId,
                    page: _rawPage,
                    pageSize: _historyPageSize,
                  ),
                  null,
                ).then((v) {
                  if (v != null) {
                    rawList = v.items;
                    rawTotal = v.totalCount;
                  }
                }),
              );
            }
          }
        }

        await Future.wait(futures);

        if (wasMeasuring && ctrlState?.isMeasuring == false) {
          latest = await safeFetch<SoilData?>(
            () => ApiService.fetchLatestTelemetry(deviceId: activeId),
            latest,
          );
        }

        if (_selectedTabIndex == 0) {
          final aiTargetDevice = activeId ?? latest?.deviceId;
          if (aiTargetDevice != null && aiTargetDevice.isNotEmpty) {
            aiRec = await safeFetch<AiRecommendation?>(
              () => ApiService.fetchAiRecommendation(
                deviceId: aiTargetDevice,
                zoneId: _selectedZoneId,
              ),
              _aiRecommendation,
            );
          }
        }
      }

      if (mounted) {
        final prevControl = _controlState;
        final wasMeasuring = prevControl?.isMeasuring == true;

        int? nextZoneId = _selectedZoneId;
        if (nextZoneId != null && !zones.any((z) => z.id == nextZoneId)) {
          nextZoneId = zones.isNotEmpty ? zones.first.id : null;
        } else if (!_hasUserSelectedZone && nextZoneId == null && zones.isNotEmpty) {
          nextZoneId = zones.first.id;
        }

        final latestId = latest?.id;
        final historyId = history.firstOrNull?.id;
        final int? candidateMedianId;
        if (latestId != null && historyId != null) {
          candidateMedianId = latestId >= historyId ? latestId : historyId;
        } else {
          candidateMedianId = latestId ?? historyId;
        }
        final hasNewMedian = candidateMedianId != null &&
            _lastMedianRecordId != null &&
            candidateMedianId > _lastMedianRecordId!;
        if (candidateMedianId != null) {
          _lastMedianRecordId = candidateMedianId;
        }

        final DeviceControlState? resolvedControl = ctrlState;
        if (resolvedControl != null &&
            _trackingEpoch != null &&
            resolvedControl.controlEpoch == _trackingEpoch &&
            resolvedControl.activeBatchId != null) {
          _trackingBatchId = resolvedControl.activeBatchId;
        }

        if (resolvedControl != null &&
            resolvedControl.isMeasuring &&
            resolvedControl.controlEpoch == _trackingEpoch &&
            resolvedControl.collectedInBatch >= 9 &&
            !_updatedDraftAtNine &&
            !_movedWarningHandledForBatch) {
          final est = _gpsCollector.latestEstimate;
          if (est != null &&
              est.accuracyM <= 25.0 &&
              (_lastDraftAccuracyM == null || est.accuracyM < _lastDraftAccuracyM!)) {
            _updatedDraftAtNine = true;
            unawaited(_sendLocationDraft(est));
          }
        }

        if (wasMeasuring &&
            resolvedControl?.isMeasuring == false &&
            (_trackingMode == 'SINGLE_BATCH' || prevControl?.mode == 'SINGLE_BATCH')) {
          unawaited(HapticFeedback.heavyImpact());
        }

        int? batchToConfirm;
        FilteredGpsEstimate? estimateToConfirm;
        if (wasMeasuring &&
            resolvedControl?.isMeasuring == false &&
            _trackingMode == 'SINGLE_BATCH') {
          final int? finishedEpoch = _trackingEpoch ?? prevControl?.controlEpoch;
          int? finishedBatchId = _trackingBatchId ??
              prevControl?.activeBatchId ??
              resolvedControl?.activeBatchId;
          final FilteredGpsEstimate? finalEst = _gpsCollector.latestEstimate;
          FilteredGpsEstimate? bestDraft = _lastSavedDraft;
          final bool hadDraft = _draftSentForEpoch && bestDraft != null;
          final double? prevDraftAcc = bestDraft?.accuracyM ?? _lastDraftAccuracyM;

          _stopParallelGpsTracking();

          if (finishedEpoch != null &&
              finalEst != null &&
              finalEst.accuracyM <= 25.0 &&
              (!hadDraft || (prevDraftAcc != null && finalEst.accuracyM < prevDraftAcc))) {
            final saved = await _sendLocationDraft(finalEst, epochOverride: finishedEpoch);
            if (saved != null) {
              finishedBatchId ??= saved.id;
              bestDraft = finalEst;
            }
          }

          final FilteredGpsEstimate? validDraft =
              (bestDraft != null && bestDraft.accuracyM <= 25.0)
                  ? bestDraft
                  : null;
          if (finishedBatchId != null && validDraft != null) {
            batchToConfirm = finishedBatchId;
            estimateToConfirm = validDraft;
          }
        } else if (resolvedControl?.isMeasuring == false && _gpsCollector.isRunning) {
          _stopParallelGpsTracking();
        }

        if (!mounted) return;
        setState(() {
          _ownedDevices = ownedDevices;
          _hasHistoricalData = hasHistorical || latest != null || history.isNotEmpty;
          _activeDeviceId = activeId;
          _zones = zones;
          _selectedZoneId = nextZoneId;
          _latestData = latest;
          _history = history;
          _medianTotalCount = medianTotal;
          _rawHistory = rawList;
          _rawTotalCount = rawTotal;
          _controlState = ctrlState;
          _aiRecommendation = aiRec;
          _wifiOverview = wifiOver;
          _isOfflineMode = !anyNetworkSuccess && sawOfflineError;
          if (hasNewMedian && _hasOpenedMapTab) {
            _mapRefreshToken++;
          }
          _isLoading = false;
          _errorMessage = null;
        });
        _syncGeminiPollingFor(_aiRecommendation);

        if (anyNetworkSuccess) {
          unawaited(
            _persistOfflineCache(
              ownedDevices: ownedDevices,
              zones: zones,
              latestData: latest,
            ),
          );
        }

        if (batchToConfirm != null) {
          final int confirmId = batchToConfirm;
          final FilteredGpsEstimate? confirmEst = estimateToConfirm;
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) {
              unawaited(
                _openPinConfirmationAfterBatch(
                  batchId: confirmId,
                  estimate: confirmEst,
                ),
              );
            }
          });
        }
      }
    } catch (e) {
      if (mounted) {
        final isOfflineErr = ApiService.isNetworkOfflineError(e);
        final hasCachedUi = _latestData != null ||
            _ownedDevices.isNotEmpty ||
            _zones.isNotEmpty ||
            _offlineQueue.isNotEmpty ||
            _cachedSurveyPoints.isNotEmpty;
        setState(() {
          if (isOfflineErr) {
            _isOfflineMode = true;
          }
          if (_latestData == null && !(isOfflineErr && hasCachedUi)) {
            _errorMessage = ApiService.friendlyErrorMessage(e);
          } else if (isOfflineErr && hasCachedUi) {
            _errorMessage = null;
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
    if (_isOfflineMode) {
      AppToast.show(
        context,
        'Đang ngoại tuyến — không thể gửi lệnh qua mạng. Hãy dùng nút «Đo BLE» ở giữa màn hình.',
        tone: AppToastTone.warning,
      );
      return;
    }
    final activeId = _activeDeviceId;
    if (activeId == null || activeId.isEmpty) {
      AppToast.show(
        context,
        'Chưa có máy đo được kết nối. Hãy quét mã QR để ghép nối máy đo.',
        tone: AppToastTone.warning,
      );
      return;
    }

    final isStartAction = action == 'start_batch' || action == 'start_continuous';

    if (action == 'start_continuous') {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Đo tự động tại chỗ'),
          content: const Text(
            '${FarmerLabels.continuousDescription}.\n\n'
            'Nếu bạn di chuyển khỏi vị trí đo, mẫu sẽ chưa tự gắn vị trí và cần chấm tay trong mục «Chưa có vị trí».',
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child: const Text('Hủy'),
            ),
            ElevatedButton(
              onPressed: () => Navigator.pop(ctx, true),
              child: const Text('Bắt đầu đo tại chỗ'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }

    if (action == 'stop') {
      _stopParallelGpsTracking(clearStatus: true);
    }

    setState(() => _isControlBusy = true);
    try {
      GpsPreflightResult? cap;
      if (isStartAction) {
        cap = await _gpsCollector.checkGpsCapability(requestPermission: true);
      }

      final next = await ApiService.sendDeviceControl(
        deviceId: activeId,
        action: action,
        targetSampleCount: targetCount,
        environmentLabel: envLabel,
        zoneId: isStartAction ? _selectedZoneId : null,
        clientHasGps: isStartAction && (cap?.hasPreciseGps == true),
      );

      if (mounted) {
        setState(() => _controlState = next);

        if (isStartAction) {
          _stopParallelGpsTracking();
          _trackingEpoch = next.controlEpoch;
          _trackingBatchId = next.activeBatchId;
          _trackingMode = next.mode;

          if (cap != null && cap.hasPreciseGps) {
            setState(() {
              _gpsAccuracyM = null;
              _gpsReducedAccuracy = false;
              _gpsAvailable = true;
              _gpsWarningText = null;
            });
            final started = await _gpsCollector.start(
              requestPermission: false,
              onUpdate: _onGpsCollectorUpdate,
            );
            if (!mounted) return;
            if (started) {
              _draftFallbackTimer = Timer(const Duration(seconds: 38), () {
                if (!mounted ||
                    _draftSentForEpoch ||
                    _movedWarningHandledForBatch ||
                    _trackingEpoch == null) {
                  return;
                }
                final est = _gpsCollector.latestEstimate;
                if (est != null && est.accuracyM <= 25.0) {
                  unawaited(_sendLocationDraft(est));
                }
              });
              AppToast.show(
                context,
                action == 'start_continuous'
                    ? 'Đã bật đo tự động tại chỗ. Giữ yên máy cạnh que đo.'
                    : 'Đang đo đất… Giữ yên máy cạnh que đo khoảng 45 giây.',
                tone: AppToastTone.success,
              );
            } else {
              final reduced = _gpsCollector.isReducedAccuracy;
              final signal = FarmerLabels.gpsSignal(
                null,
                isReducedAccuracy: reduced,
                hasGpsCapability: false,
              );
              setState(() {
                _gpsStatusText = null;
                _gpsLowConfidence = false;
                _gpsAccuracyM = null;
                _gpsReducedAccuracy = reduced;
                _gpsAvailable = false;
                _gpsWarningText = signal.hint;
              });
              AppToast.show(
                context,
                signal.hint,
                tone: AppToastTone.warning,
              );
            }
          } else {
            final reduced = cap?.isReducedAccuracy ?? false;
            final signal = FarmerLabels.gpsSignal(
              null,
              isReducedAccuracy: reduced,
              hasGpsCapability: false,
            );
            setState(() {
              _gpsStatusText = null;
              _gpsLowConfidence = false;
              _gpsAccuracyM = null;
              _gpsReducedAccuracy = reduced;
              _gpsAvailable = false;
              _gpsWarningText = signal.hint;
            });
            AppToast.show(
              context,
              signal.hint,
              tone: AppToastTone.warning,
            );
          }
        }
        if (widget.enableAutoFetch) {
          _loadData(silent: true);
        }
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          ApiService.friendlyErrorMessage(e),
          tone: AppToastTone.error,
        );
      }
    } finally {
      if (mounted) setState(() => _isControlBusy = false);
    }
  }

  Future<bool> _handleWifiCommand(
    String action,
    String ssid,
    String? password,
    bool confirmDisconnect,
  ) async {
    if (_isOfflineMode) {
      AppToast.show(
        context,
        'Đang ngoại tuyến — không thể đổi Wi-Fi từ xa. Hãy dùng nút cài đặt Wi-Fi qua mã QR.',
        tone: AppToastTone.warning,
      );
      return false;
    }
    final activeId = _activeDeviceId;
    if (activeId == null || activeId.isEmpty) {
      AppToast.show(
        context,
        'Chưa có máy đo được kết nối để cấu hình Wi-Fi.',
        tone: AppToastTone.warning,
      );
      return false;
    }

    setState(() => _isWifiBusy = true);
    try {
      final cmd = await ApiService.sendDeviceWifiCommand(
        deviceId: activeId,
        action: action,
        ssid: ssid,
        password: password,
        confirmDisconnect: confirmDisconnect,
      );
      if (mounted) {
        AppToast.show(
          context,
          'Đã gửi lệnh ${cmd.actionLabelVi} "${cmd.ssid}" (#${cmd.id})',
          tone: AppToastTone.success,
        );
        _loadData(silent: true);
      }
      return true;
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          ApiService.friendlyErrorMessage(e),
          tone: AppToastTone.error,
        );
      }
      return false;
    } finally {
      if (mounted) setState(() => _isWifiBusy = false);
    }
  }

  Future<void> _loadMedianHistoryPage(int page) async {
    if (_isLoadingMedianPage) return;
    final targetPage = page < 1 ? 1 : page;
    setState(() => _isLoadingMedianPage = true);
    try {
      var res = await ApiService.fetchTelemetryHistoryPage(
        deviceId: _activeDeviceId,
        page: targetPage,
        pageSize: _historyPageSize,
      );
      if (res.items.isEmpty && res.totalCount > 0 && targetPage > res.totalPages) {
        res = await ApiService.fetchTelemetryHistoryPage(
          deviceId: _activeDeviceId,
          page: res.totalPages,
          pageSize: _historyPageSize,
        );
      }
      if (!mounted) return;
      setState(() {
        _history = res.items;
        _medianPage = res.page;
        _medianTotalCount = res.totalCount;
        _isLoadingMedianPage = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _isLoadingMedianPage = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Future<void> _loadRawHistoryPage(int page) async {
    if (_isLoadingRawPage) return;
    final targetPage = page < 1 ? 1 : page;
    setState(() {
      _hasLoadedRawOnce = true;
      _isLoadingRawPage = true;
    });
    try {
      var res = await ApiService.fetchRawTelemetryHistoryPage(
        deviceId: _activeDeviceId,
        page: targetPage,
        pageSize: _historyPageSize,
      );
      if (res.items.isEmpty && res.totalCount > 0 && targetPage > res.totalPages) {
        res = await ApiService.fetchRawTelemetryHistoryPage(
          deviceId: _activeDeviceId,
          page: res.totalPages,
          pageSize: _historyPageSize,
        );
      }
      if (!mounted) return;
      setState(() {
        _rawHistory = res.items;
        _rawPage = res.page;
        _rawTotalCount = res.totalCount;
        _isLoadingRawPage = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() => _isLoadingRawPage = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Future<void> _confirmDeleteSingleRaw(int rawId) async {
    final ok = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text('Xóa mẫu thô #$rawId?'),
        content: const Text('Bản ghi trung vị đã chốt (nếu có) vẫn được giữ nguyên.'),
        actions: [
          TextButton(onPressed: () => Navigator.pop(ctx, false), child: const Text('Hủy')),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: AppColors.dangerDot,
              foregroundColor: Colors.white,
            ),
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
        AppToast.show(context, 'Đã xóa mẫu thô #$rawId', tone: AppToastTone.success);
        await _loadRawHistoryPage(_rawPage);
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          ApiService.friendlyErrorMessage(e),
          tone: AppToastTone.error,
        );
      }
    }
  }

  Future<void> _confirmDeleteBulkRaw(String scope) async {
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
            style: ElevatedButton.styleFrom(
              backgroundColor: AppColors.dangerDot,
              foregroundColor: Colors.white,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Xác nhận xóa'),
          ),
        ],
      ),
    );
    if (ok != true) return;
    try {
      final count = await ApiService.deleteRawBulk(
        deviceId: _activeDeviceId,
        scope: scope,
      );
      if (mounted) {
        AppToast.show(context, 'Đã xóa $count mẫu đo thô', tone: AppToastTone.success);
        await _loadRawHistoryPage(_rawPage);
      }
    } catch (e) {
      if (mounted) {
        AppToast.show(
          context,
          ApiService.friendlyErrorMessage(e),
          tone: AppToastTone.error,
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

  Future<void> _handleAccountDeleted() async {
    _autoRefreshTimer?.cancel();
    _autoRefreshTimer = null;
    _stopParallelGpsTracking(clearStatus: true);
    await ApiService.storage.clearSession();
    widget.onLogout?.call();
  }

  void _openProfilePrivacyScreen() {
    final user = _currentUser ?? widget.currentUser;
    if (user == null) {
      AppToast.show(
        context,
        'Chưa có thông tin tài khoản để mở cài đặt.',
        tone: AppToastTone.info,
      );
      return;
    }
    Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => ProfilePrivacyScreen(
          user: user,
          ownedDeviceCount: _ownedDevices.length,
          zoneCount: _zones.length,
          isAutoRefresh: _isAutoRefresh,
          onToggleAutoRefresh: (enabled) {
            if (enabled != _isAutoRefresh) {
              _toggleAutoRefresh();
            }
          },
          onUserUpdated: (updated) {
            if (mounted) {
              setState(() => _currentUser = updated);
            }
            widget.onUserUpdated?.call(updated);
          },
          onLogout: widget.onLogout,
          onAccountDeleted: () {
            unawaited(_handleAccountDeleted());
          },
        ),
      ),
    );
  }

  Widget _buildOfflineStatusBanner() {
    final attentionCount = _offlineAttentionCount;
    final hasRejected = _offlineRejectedCount > 0;
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 7),
      decoration: BoxDecoration(
        color: _isOfflineMode
            ? AppColors.warningBg
            : (hasRejected ? AppColors.dangerBg : AppColors.infoBg),
        border: Border(
          bottom: BorderSide(
            color: _isOfflineMode
                ? AppColors.warningBorder
                : (hasRejected ? AppColors.dangerBorder : AppColors.infoBorder),
          ),
        ),
      ),
      child: Row(
        children: [
          Icon(
            _isOfflineMode
                ? Icons.cloud_off_rounded
                : (hasRejected
                    ? Icons.warning_amber_rounded
                    : Icons.cloud_sync_rounded),
            size: 16,
            color: _isOfflineMode
                ? AppColors.warningDot
                : (hasRejected ? AppColors.dangerDot : AppColors.water),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              _isOfflineMode
                  ? 'Chế độ Ngoại tuyến (Offline)'
                  : 'Còn $attentionCount điểm đo ngoại tuyến chờ đồng bộ',
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12.5,
                fontWeight: FontWeight.w700,
                color: _isOfflineMode
                    ? AppColors.warningInk
                    : (hasRejected ? AppColors.dangerInk : AppColors.infoInk),
              ),
            ),
          ),
          if (attentionCount > 0 || widget.currentUser != null) ...[
            const SizedBox(width: 8),
            InkWell(
              onTap: _openOfflineQueue,
              borderRadius: BorderRadius.circular(999),
              child: Container(
                padding: const EdgeInsets.symmetric(horizontal: 9, vertical: 4),
                decoration: BoxDecoration(
                  color: AppColors.surface,
                  borderRadius: BorderRadius.circular(999),
                  border: Border.all(
                    color: hasRejected
                        ? AppColors.dangerBorder
                        : AppColors.warningBorder,
                  ),
                ),
                child: Text(
                  attentionCount > 0 ? 'Hàng đợi ($attentionCount)' : 'Hàng đợi',
                  style: TextStyle(
                    fontSize: 11.5,
                    fontWeight: FontWeight.w700,
                    color: hasRejected
                        ? AppColors.dangerInk
                        : AppColors.inkPrimary,
                  ),
                ),
              ),
            ),
          ],
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final isOnline = _isActiveDeviceOnline;
    final hasDevice = _hasActiveDevice;
    final centerMode = _resolveCurrentCenterMode();
    final keyboardOpen = MediaQuery.viewInsetsOf(context).bottom > 0;
    final int targetSamples = (_controlState?.targetSampleCount != null &&
            _controlState!.targetSampleCount! > 0)
        ? _controlState!.targetSampleCount!
        : ((_controlState?.batchSize ?? 10) > 0
            ? (_controlState?.batchSize ?? 10)
            : 10);

    return Scaffold(
      appBar: PreferredSize(
        preferredSize: const Size.fromHeight(60),
        child: Container(
          decoration: const BoxDecoration(
            color: AppColors.surface,
            border: Border(bottom: BorderSide(color: AppColors.border)),
          ),
          child: AppBar(
            titleSpacing: 12,
            title: Builder(
              builder: (_) {
                final activeZ = _activeZone;
                final hasZone = activeZ != null;
                final accent =
                    hasZone ? zoneAccentColor(activeZ.id) : AppColors.warningDot;
                return Align(
                  alignment: Alignment.centerLeft,
                  child: Material(
                    color: hasZone ? AppColors.optimalBg : AppColors.warningBg,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(999),
                      side: BorderSide(
                        color: hasZone
                            ? AppColors.optimalBorder
                            : AppColors.warningBorder,
                      ),
                    ),
                    child: InkWell(
                      key: const Key('top-zone-pill'),
                      borderRadius: BorderRadius.circular(999),
                      onTap: () => _openZonePicker(requireForMeasure: false),
                      child: Padding(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 11,
                          vertical: 7,
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: 9,
                              height: 9,
                              decoration: BoxDecoration(
                                color: accent,
                                shape: BoxShape.circle,
                              ),
                            ),
                            const SizedBox(width: 7),
                            Flexible(
                              child: Text(
                                hasZone
                                    ? activeZ.pillLabel
                                    : 'Chọn lô vườn',
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: TextStyle(
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w700,
                                  color: hasZone
                                      ? AppColors.optimalInk
                                      : AppColors.warningInk,
                                ),
                              ),
                            ),
                            const SizedBox(width: 3),
                            Icon(
                              Icons.keyboard_arrow_down_rounded,
                              size: 18,
                              color: hasZone
                                  ? AppColors.optimalInk
                                  : AppColors.warningInk,
                            ),
                          ],
                        ),
                      ),
                    ),
                  ),
                );
              },
            ),
            actions: [
              StatusPill(
                label: !hasDevice
                    ? 'Chưa có máy'
                    : (_connectedBleDeviceId != null &&
                            _connectedBleDeviceId!.isNotEmpty
                        ? 'BLE'
                        : (isOnline ? 'Trực tuyến' : 'Ngoại tuyến')),
                tone: !hasDevice
                    ? StatusTone.neutral
                    : (_connectedBleDeviceId != null &&
                            _connectedBleDeviceId!.isNotEmpty
                        ? StatusTone.info
                        : (isOnline ? StatusTone.optimal : StatusTone.danger)),
                showDot: true,
              ),
              const SizedBox(width: 4),
              IconButton(
                key: const Key('appbar-settings-btn'),
                visualDensity: VisualDensity.compact,
                constraints: const BoxConstraints(minWidth: 40, minHeight: 40),
                padding: EdgeInsets.zero,
                tooltip: 'Cài đặt & Hồ sơ',
                icon: const Icon(
                  Icons.settings_outlined,
                  color: AppColors.inkPrimary,
                  size: 22,
                ),
                onPressed: _openProfilePrivacyScreen,
              ),
              const SizedBox(width: 6),
            ],
          ),
        ),
      ),
      body: Column(
        children: [
          if (_isOfflineMode || _offlineAttentionCount > 0)
            _buildOfflineStatusBanner(),
          Expanded(
            child: IndexedStack(
              index: _selectedTabIndex,
              children: [
                OverviewTab(
                  latestData: _latestData,
                  aiRecommendation: _aiRecommendation,
                  isLoading: _isLoading,
                  errorMessage: _errorMessage,
                  isAutoRefresh: _isAutoRefresh,
                  hasActiveDevice: hasDevice,
                  hasHistoricalData: _hasHistoricalData,
                  onPairDevice: _openClaimScreen,
                  completedActionKeys: _completedActionKeys,
                  onToggleActionStep: _toggleActionStep,
                  onRefresh: () => _loadData(),
                  latestOfflineBatch: _latestUnsyncedOfflineBatch,
                  isOfflineMode: _isOfflineMode,
                  onOpenOfflineQueue: _openOfflineQueue,
                  activeZone: _activeZone,
                  aiProviderMode: _aiProviderMode,
                  onAiProviderModeChanged: _handleAiProviderModeChanged,
                  onRetryGeminiAnalysis: _aiRecommendation?.evaluationId != null
                      ? _handleRetryGeminiAnalysis
                      : null,
                  isRetryingGemini: _isRetryingGemini,
                  onManageSeasons: _activeZone == null || _isOfflineMode
                      ? null
                      : () async {
                          final z = _activeZone;
                          if (z == null) return;
                          final changed = await showSeasonManagerSheet(
                            context,
                            zone: z,
                          );
                          if (changed == true && mounted) {
                            await _loadData();
                          }
                        },
                  onQuickTransitionStage:
                      _activeZone == null ||
                              _activeZone!.activeSeason == null ||
                              _isOfflineMode
                          ? null
                          : (newStage) async {
                              final z = _activeZone;
                              final season = z?.activeSeason;
                              if (z == null || season == null) return;
                              try {
                                await ApiService.transitionSeasonStage(
                                  zoneId: z.id,
                                  seasonId: season.id,
                                  stage: newStage,
                                );
                                if (context.mounted) {
                                  AppToast.show(
                                    context,
                                    'Đã chuyển giai đoạn và cập nhật phân tích AI.',
                                    tone: AppToastTone.success,
                                  );
                                  await _loadData();
                                }
                              } catch (e) {
                                if (context.mounted) {
                                  AppToast.show(
                                    context,
                                    ApiService.friendlyErrorMessage(e),
                                    tone: AppToastTone.error,
                                  );
                                }
                              }
                            },
                  onEditZoneCrop: _activeZone == null || _isOfflineMode
                      ? null
                      : () async {
                          final z = _activeZone;
                          if (z == null) return;
                          final updated = await showEditZoneCropSheet(
                            context,
                            zone: z,
                          );
                          if (updated != null && context.mounted) {
                            _upsertZoneInState(updated);
                            AppToast.show(
                              context,
                              'Đã cập nhật: ${updated.pillLabel}',
                              tone: AppToastTone.success,
                            );
                          }
                        },
                ),
                ControlTab(
                  hasActiveDevice: hasDevice,
                  hasHistoricalData: _hasHistoricalData,
                  ownedDevices: _ownedDevices,
                  activeDevice: _activeDevice,
                  onSelectDevice: _selectActiveDevice,
                  onPairDevice: _openClaimScreen,
                  onUnbindDevice: hasDevice ? _confirmUnbindActiveDevice : null,
                  controlState: _controlState,
                  isControlBusy: _isControlBusy,
                  zones: _zones,
                  selectedZoneId: _selectedZoneId,
                  onZoneChanged: (val) => _selectZone(val),
                  onManageZones: () => _openZonePicker(requireForMeasure: false),
                  initialEnvironmentLabel: _defaultEnvironmentLabel,
                  onEnvironmentLabelChanged: (val) {
                    _defaultEnvironmentLabel = val;
                  },
                  gpsStatusText: _gpsStatusText,
                  gpsLowConfidence: _gpsLowConfidence,
                  gpsWarningText: _gpsWarningText,
                  gpsAccuracyM: _gpsAccuracyM,
                  gpsReducedAccuracy: _gpsReducedAccuracy,
                  gpsAvailable: _gpsAvailable,
                  wifiOverview: _wifiOverview,
                  isWifiBusy: _isWifiBusy,
                  onDeviceCommand: _handleDeviceCommand,
                  onWifiCommand: _handleWifiCommand,
                  onRefresh: () => _loadData(),
                  isOfflineMode: _isOfflineMode,
                  offlinePendingCount: _offlinePendingCount,
                  offlineRejectedCount: _offlineRejectedCount,
                  connectedBleDeviceId: _connectedBleDeviceId,
                  onDisconnectBle:
                      _connectedBleDeviceId != null ? _disconnectBle : null,
                  onOpenOfflineQueue: _openOfflineQueue,
                ),
                _hasOpenedMapTab
                    ? SoilMapScreen(
                        deviceId: _activeDeviceId,
                        embeddedInTab: true,
                        autoLoadOnInit: widget.enableAutoFetch,
                        refreshToken: _mapRefreshToken,
                        selectedZoneId: _selectedZoneId,
                        isTabVisible: _selectedTabIndex == 2,
                        isOfflineMode: _isOfflineMode,
                        cachedZones: _zones,
                        cachedSurveyPoints: _cachedSurveyPoints,
                        pendingOfflineBatches: _unsyncedOfflineBatches,
                        onSurveyPointsLoaded: _handleSurveyPointsLoaded,
                        onZoneChanged: (val) => _selectZone(val),
                      )
                    : const SizedBox.shrink(),
                HistoryTab(
                  medianHistory: _history,
                  rawHistory: _rawHistory,
                  zonesById: {for (final z in _zones) z.id: z},
                  pageSize: _historyPageSize,
                  currentMedianPage: _medianPage,
                  totalMedianCount: _medianTotalCount,
                  isLoadingMedianPage: _isLoadingMedianPage,
                  onLoadMedianPage: widget.enableAutoFetch
                      ? _loadMedianHistoryPage
                      : null,
                  currentRawPage: _rawPage,
                  totalRawCount: _rawTotalCount,
                  isLoadingRawPage: _isLoadingRawPage,
                  onLoadRawPage: widget.enableAutoFetch
                      ? _loadRawHistoryPage
                      : null,
                  onRefresh: () => _loadMedianHistoryPage(_medianPage),
                  onDeleteSingleRaw: _confirmDeleteSingleRaw,
                  onDeleteBulkRaw: _confirmDeleteBulkRaw,
                ),
              ],
            ),
          ),
          if (_controlState?.isMeasuring == true)
            ActiveMeasureMiniBar(
              controlState: _controlState!,
              isBusy: _isControlBusy,
              gpsAccuracyM: _gpsAccuracyM,
              gpsReducedAccuracy: _gpsReducedAccuracy,
              gpsAvailable: _gpsAvailable,
              onStop: () => _handleDeviceCommand(
                'stop',
                null,
                true,
                _defaultEnvironmentLabel,
              ),
            ),
        ],
      ),
      floatingActionButtonLocation: FloatingActionButtonLocation.centerDocked,
      floatingActionButton: keyboardOpen
          ? null
          : CenterMeasureFab(
              mode: centerMode,
              collectedSamples: _controlState?.collectedInBatch ?? 0,
              targetSamples: targetSamples,
              isBusy: _isControlBusy,
              onPressed: _handleCenterMeasureTap,
            ),
      bottomNavigationBar: UnifiedBottomBar(
        selectedIndex: _selectedTabIndex,
        centerCaption: centerMeasureCaption(centerMode),
        centerCaptionColor: centerMeasureCaptionColor(centerMode),
        onDestinationSelected: (idx) {
          setState(() {
            _selectedTabIndex = idx;
            if (idx == 2) _hasOpenedMapTab = true;
          });
          if (widget.enableAutoFetch) {
            _loadData(silent: true);
          }
        },
      ),
    );
  }
}
