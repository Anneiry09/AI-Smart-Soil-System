import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../models/ai_recommendation.dart';
import '../models/device_control.dart';
import '../models/measurement_session.dart';
import '../models/soil_data.dart';
import '../models/survey_map.dart';
import '../models/wifi_management.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../services/gps_session_collector.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';
import '../widgets/pin_confirmation_sheet.dart';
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
  int? _lastMedianRecordId;
  List<FarmZoneItem> _zones = [];
  int? _selectedZoneId;
  bool _hasUserSelectedZone = false;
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
  final GpsSessionCollector _gpsCollector = GpsSessionCollector();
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

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _latestData = widget.initialLatest;
    _lastMedianRecordId = widget.initialLatest?.id;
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
    _draftFallbackTimer?.cancel();
    _draftFallbackTimer = null;
    _gpsCollector.dispose();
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
    if (targetEpoch == null || _isSendingDraft || estimate.accuracyM > 25.0) {
      return null;
    }
    _isSendingDraft = true;
    try {
      final batch = await ApiService.putBatchLocationDraft(
        deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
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
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text(warningMsg),
          backgroundColor: AppColors.warningDot,
          duration: Duration(seconds: 4),
        ),
      );
      final int? batchIdToClear = _trackingBatchId ?? _controlState?.activeBatchId;
      if (batchIdToClear != null) {
        unawaited(
          ApiService.patchBatchLocation(
            batchId: batchIdToClear,
            locationStatus: 'UNLOCATED',
          ).catchError((_) => SoilBatchItem(
                id: batchIdToClear,
                deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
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
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
              confirmed.coordSource == 'manual_pin'
                  ? 'Đã lưu vị trí chấm tay trên bản đồ.'
                  : 'Đã lưu vị trí đo trên bản đồ.',
            ),
            backgroundColor: AppColors.botanical,
          ),
        );
      }
    } finally {
      _isPinSheetOpen = false;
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
              ? 'Đã bật tự cập nhật dữ liệu'
              : 'Đã tắt tự cập nhật dữ liệu',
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
      List<FarmZoneItem> zones = _zones;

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
          _safeFetch(() => ApiService.fetchAllZones(), _zones),
        ]);
        latest = results[0] as SoilData?;
        history = (results[1] as List<SoilData>?) ?? _history;
        aiRec = results[2] as AiRecommendation?;
        activeSess = results[3] as MeasurementSession?;
        ctrlState = results[4] as DeviceControlState?;
        rawList = (results[5] as List<RawSoilData>?) ?? _rawHistory;
        wifiOver = results[6] as WifiOverview?;
        zones = (results[7] as List<FarmZoneItem>?) ?? _zones;
      } else {
        final wasMeasuring = _controlState?.isMeasuring == true;
        final futures = <Future<void>>[
          _safeFetch(() => ApiService.fetchDeviceControl(deviceId: deviceId), _controlState)
              .then((v) => ctrlState = v),
        ];

        final shouldFetchLatest =
            _selectedTabIndex == 0 || _selectedTabIndex == 2 || wasMeasuring;

        if (_selectedTabIndex == 0) {
          futures.addAll([
            ApiService.fetchLatestTelemetry(deviceId: deviceId).then((v) => latest = v),
            _safeFetch(() => ApiService.fetchAiRecommendation(deviceId: deviceId), _aiRecommendation)
                .then((v) => aiRec = v),
          ]);
        } else {
          if (shouldFetchLatest) {
            futures.add(
              _safeFetch<SoilData?>(
                () => ApiService.fetchLatestTelemetry(deviceId: deviceId),
                _latestData,
              ).then((v) => latest = v),
            );
          }
          if (_selectedTabIndex == 1) {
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
        }

        await Future.wait(futures);

        if (wasMeasuring && ctrlState?.isMeasuring == false) {
          latest = await _safeFetch<SoilData?>(
            () => ApiService.fetchLatestTelemetry(deviceId: deviceId),
            latest,
          );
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

        // Cập nhật draft 1 lần khi tiến độ chạm 9/10 nếu sai số GPS tốt hơn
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

        // Rung haptic báo người dùng ngoài trời ngay khi hoàn tất lượt đo 1 điểm
        if (wasMeasuring &&
            resolvedControl?.isMeasuring == false &&
            (_trackingMode == 'SINGLE_BATCH' || prevControl?.mode == 'SINGLE_BATCH')) {
          unawaited(HapticFeedback.heavyImpact());
        }

        // Khi SINGLE_BATCH (do AppShellScreen khởi chạy) chuyển từ đang đo -> dừng:
        // chốt draft cuối và CHỈ mở sheet xác nhận ghim khi có draft hợp lệ (<= 25.0 m).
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
          _zones = zones;
          _selectedZoneId = nextZoneId;
          _latestData = latest;
          _history = history;
          _rawHistory = rawList;
          _controlState = ctrlState;
          _aiRecommendation = aiRec;
          _activeSession = activeSess;
          _wifiOverview = wifiOver;
          if (hasNewMedian && _hasOpenedMapTab) {
            _mapRefreshToken++;
          }
          _isLoading = false;
          _errorMessage = null;
        });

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
        deviceId: _latestData?.deviceId ?? 'ESP32_SOIL_01',
        action: action,
        targetSampleCount: targetCount,
        environmentType: isFieldSoil ? 'field_production' : 'other_test',
        environmentLabel: envLabel,
        isFieldSoil: isFieldSoil,
        zoneId: isStartAction ? _selectedZoneId : null,
        clientHasGps: isStartAction && (cap?.hasPreciseGps == true),
        sessionId: isStartAction ? _activeSession?.id : null,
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
              messenger.showSnackBar(
                SnackBar(
                  content: Text(
                    action == 'start_continuous'
                        ? 'Đã bật đo tự động tại chỗ. Giữ yên máy cạnh que đo.'
                        : 'Đang đo đất… Giữ yên máy cạnh que đo khoảng 45 giây.',
                  ),
                  backgroundColor: AppColors.botanical,
                ),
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
              messenger.showSnackBar(
                SnackBar(
                  content: Text(signal.hint),
                  backgroundColor: AppColors.warningDot,
                ),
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
            messenger.showSnackBar(
              SnackBar(
                content: Text(signal.hint),
                backgroundColor: AppColors.warningDot,
              ),
            );
          }
        }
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
                    ? 'Đang tự cập nhật dữ liệu'
                    : 'Tự cập nhật đang tắt',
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
            zones: _zones,
            selectedZoneId: _selectedZoneId,
            onZoneChanged: (val) {
              setState(() {
                _hasUserSelectedZone = true;
                _selectedZoneId = val;
              });
            },
            gpsStatusText: _gpsStatusText,
            gpsLowConfidence: _gpsLowConfidence,
            gpsWarningText: _gpsWarningText,
            gpsAccuracyM: _gpsAccuracyM,
            gpsReducedAccuracy: _gpsReducedAccuracy,
            gpsAvailable: _gpsAvailable,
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
                  selectedZoneId: _selectedZoneId,
                  onZoneChanged: (val) {
                    setState(() {
                      _hasUserSelectedZone = true;
                      _selectedZoneId = val;
                    });
                  },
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
