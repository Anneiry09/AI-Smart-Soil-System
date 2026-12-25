import 'dart:async';

import 'package:flutter/material.dart';
import 'package:latlong2/latlong.dart';

import '../models/auth_models.dart';
import '../models/offline_models.dart';
import '../models/survey_map.dart';
import '../models/zone_map_summary.dart';
import '../services/ble_soil_service.dart';
import '../services/gps_session_collector.dart';
import '../services/offline_local_store.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';
import '../utils/farmer_labels.dart';
import '../utils/offline_soil_preview.dart';
import 'pin_confirmation_sheet.dart';
import 'zone_picker_sheet.dart';

typedef OfflinePinConfirmCallback = Future<OfflinePinResult?> Function({
  required String title,
  double? initialLat,
  double? initialLon,
  double? initialAccuracyM,
  String? initialCoordSource,
  String? initialPointLabel,
  required List<List<LatLng>> cachedZonePolygons,
});

/// Mở bottom sheet đo đất ngoại tuyến trực tiếp qua Bluetooth (BLE) với ESP32.
Future<OfflineBatchRecord?> showOfflineBleMeasureSheet(
  BuildContext context, {
  required int userId,
  required List<OwnedDevice> ownedDevices,
  List<FarmZoneItem> zones = const [],
  int? initialZoneId,
  List<OfflineReferencePoint> existingMapPoints = const [],
  required OfflineLocalStore store,
  BleSoilService? bleService,
  GpsSessionCollector? gpsCollector,
  OfflinePinConfirmCallback? pinConfirmOverride,
  bool autoStartWhenConnected = false,
  ValueChanged<OfflineBatchRecord>? onBatchSaved,
}) {
  return showModalBottomSheet<OfflineBatchRecord>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.of(ctx).size.height * 0.9,
        ),
        child: OfflineBleMeasureSheet(
          userId: userId,
          ownedDevices: ownedDevices,
          zones: zones,
          initialZoneId: initialZoneId,
          existingMapPoints: existingMapPoints,
          store: store,
          bleService: bleService,
          gpsCollector: gpsCollector,
          pinConfirmOverride: pinConfirmOverride,
          autoStartWhenConnected: autoStartWhenConnected,
          onBatchSaved: onBatchSaved,
        ),
      ),
    ),
  );
}

class OfflineBleMeasureSheet extends StatefulWidget {
  final int userId;
  final List<OwnedDevice> ownedDevices;
  final List<FarmZoneItem> zones;
  final int? initialZoneId;
  final List<OfflineReferencePoint> existingMapPoints;
  final OfflineLocalStore store;
  final BleSoilService? bleService;
  final GpsSessionCollector? gpsCollector;
  final OfflinePinConfirmCallback? pinConfirmOverride;
  final bool autoStartWhenConnected;
  final ValueChanged<OfflineBatchRecord>? onBatchSaved;

  const OfflineBleMeasureSheet({
    super.key,
    required this.userId,
    required this.ownedDevices,
    this.zones = const [],
    this.initialZoneId,
    this.existingMapPoints = const [],
    required this.store,
    this.bleService,
    this.gpsCollector,
    this.pinConfirmOverride,
    this.autoStartWhenConnected = false,
    this.onBatchSaved,
  });

  @override
  State<OfflineBleMeasureSheet> createState() => _OfflineBleMeasureSheetState();
}

class _OfflineBleMeasureSheetState extends State<OfflineBleMeasureSheet> {
  static const int _targetSamples = 10;
  static const int _sampleIntervalMs = 5000;

  late final BleSoilService _bleService;
  late final bool _ownsBleService;
  late final GpsSessionCollector _gpsCollector;
  late final bool _ownsGpsCollector;
  late final TextEditingController _envCtrl;

  StreamSubscription<List<BleDiscoveredSoilDevice>>? _scanSub;
  StreamSubscription<BleMeasurementEvent>? _measureSub;

  bool _checkingBluetooth = true;
  String? _bluetoothError;
  bool _isScanning = false;
  bool _isConnecting = false;
  List<BleDiscoveredSoilDevice> _discovered = const [];
  BleDiscoveredSoilDevice? _connectedDevice;

  int? _selectedZoneId;
  bool _isMeasuring = false;
  bool _isFinalizing = false;
  final List<OfflineRawSample> _samples = [];
  String? _measureError;
  String? _sensorWarning;

  double? _gpsAccuracyM;
  bool _gpsReducedAccuracy = false;
  bool _gpsAvailable = true;

  OfflineBatchRecord? _savedRecord;
  OfflineAgronomicPreview? _savedPreview;
  late final List<OfflineReferencePoint> _sessionMapPoints;

  @override
  void initState() {
    super.initState();
    _ownsBleService = widget.bleService == null;
    _bleService = widget.bleService ?? BleSoilService();
    _ownsGpsCollector = widget.gpsCollector == null;
    _gpsCollector = widget.gpsCollector ?? GpsSessionCollector();
    _envCtrl = TextEditingController();
    _sessionMapPoints = List<OfflineReferencePoint>.from(
      widget.existingMapPoints,
    );

    if (widget.initialZoneId != null &&
        widget.zones.any((z) => z.id == widget.initialZoneId)) {
      _selectedZoneId = widget.initialZoneId;
    } else if (widget.zones.isNotEmpty) {
      _selectedZoneId = widget.zones.first.id;
    }

    _bleService.connectedDeviceListenable.addListener(_onBleConnectionChanged);

    // Tái sử dụng kết nối BLE đang sống xuyên suốt phiên mà không cần quét/kết nối lại.
    final activeConnected =
        _bleService.isConnected ? _bleService.connectedDevice : null;
    if (activeConnected != null) {
      _connectedDevice = activeConnected;
      _checkingBluetooth = false;
      _isScanning = false;
      if (widget.autoStartWhenConnected) {
        WidgetsBinding.instance.addPostFrameCallback((_) {
          if (mounted && !_isMeasuring && !_isFinalizing) {
            unawaited(_startMeasurement());
          }
        });
      }
    } else {
      _checkBluetoothAndScan();
    }
  }

  void _onBleConnectionChanged() {
    if (!mounted) return;
    final current = _bleService.isConnected ? _bleService.connectedDevice : null;
    if (current == null && _connectedDevice != null && !_isMeasuring && !_isFinalizing) {
      setState(() {
        _connectedDevice = null;
      });
    } else if (current != null && _connectedDevice == null) {
      setState(() {
        _connectedDevice = current;
        _checkingBluetooth = false;
        _isScanning = false;
      });
    }
  }

  @override
  void dispose() {
    _bleService.connectedDeviceListenable.removeListener(_onBleConnectionChanged);
    if (_isMeasuring) {
      unawaited(_bleService.stopMeasurement().catchError((_) {}));
    }
    unawaited(_scanSub?.cancel());
    unawaited(_measureSub?.cancel());
    unawaited(_gpsCollector.stop());
    if (_ownsGpsCollector) {
      _gpsCollector.dispose();
    }
    if (_ownsBleService) {
      _bleService.dispose();
    }
    _envCtrl.dispose();
    super.dispose();
  }

  OwnedDevice? _findOwnedDevice(String deviceId) {
    for (final d in widget.ownedDevices) {
      if (d.deviceId == deviceId) return d;
    }
    return null;
  }

  FarmZoneItem? _findSelectedZone() {
    if (_selectedZoneId == null) return null;
    for (final z in widget.zones) {
      if (z.id == _selectedZoneId) return z;
    }
    return null;
  }

  List<List<LatLng>> _resolveCachedZonePolygons() {
    final polygons = <List<LatLng>>[];
    final selected = _findSelectedZone();
    if (selected != null && selected.boundaryGeojson != null) {
      polygons.addAll(parseGeoJsonPolygons(selected.boundaryGeojson));
    }
    if (polygons.isEmpty) {
      for (final zone in widget.zones) {
        if (zone.boundaryGeojson != null) {
          polygons.addAll(parseGeoJsonPolygons(zone.boundaryGeojson));
        }
      }
    }
    return polygons.where((p) => p.length >= 3).toList();
  }

  Future<void> _checkBluetoothAndScan({bool preserveError = false}) async {
    await _scanSub?.cancel();
    _scanSub = null;
    if (!mounted) return;
    setState(() {
      _checkingBluetooth = true;
      _bluetoothError = null;
      if (!preserveError) {
        _measureError = null;
      }
    });

    try {
      await _bleService.ensureBluetoothReady();
    } on BleUnavailableException catch (e) {
      if (!mounted) return;
      setState(() {
        _checkingBluetooth = false;
        _isScanning = false;
        _bluetoothError = e.message;
      });
      return;
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _checkingBluetooth = false;
        _isScanning = false;
        _bluetoothError = e.toString().replaceFirst(RegExp(r'^Exception:\s*'), '');
      });
      return;
    }

    if (!mounted) return;
    setState(() {
      _checkingBluetooth = false;
      _isScanning = true;
    });

    final ownedIds = widget.ownedDevices.map((d) => d.deviceId).toSet();
    _scanSub = _bleService
        .scanOwnedDevices(ownedDeviceIds: ownedIds)
        .listen(
          (devices) {
            if (!mounted) return;
            setState(() {
              _discovered = devices;
            });
          },
          onError: (Object err) {
            if (!mounted) return;
            setState(() {
              _isScanning = false;
              if (err is BleUnavailableException) {
                _bluetoothError = err.message;
              } else {
                _measureError = err.toString().replaceFirst(
                  RegExp(r'^Exception:\s*'),
                  '',
                );
              }
            });
          },
          onDone: () {
            if (!mounted) return;
            setState(() {
              _isScanning = false;
            });
          },
        );
  }

  Future<void> _connectDevice(BleDiscoveredSoilDevice device) async {
    if (_isConnecting) return;
    setState(() {
      _isScanning = false;
      _isConnecting = true;
      _measureError = null;
    });
    final scanSub = _scanSub;
    _scanSub = null;
    await scanSub?.cancel();
    if (!mounted) return;

    try {
      await _bleService.connect(device);
      if (!mounted) return;
      setState(() {
        _connectedDevice = device;
        _isConnecting = false;
      });
    } on BleUnavailableException catch (e) {
      if (!mounted) return;
      setState(() {
        _isConnecting = false;
        _bluetoothError = e.message;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _isConnecting = false;
        _measureError =
            'Không kết nối được máy ${device.deviceId}: ${e.toString().replaceFirst(RegExp(r'^Exception:\s*'), '')}';
      });
    }
  }

  Future<void> _disconnectDevice() async {
    await _measureSub?.cancel();
    _measureSub = null;
    await _gpsCollector.stop();
    await _bleService.disconnect();
    if (!mounted) return;
    setState(() {
      _isMeasuring = false;
      _connectedDevice = null;
    });
    unawaited(_checkBluetoothAndScan());
  }

  Future<void> _startMeasurement() async {
    if (_isMeasuring || _isFinalizing || _connectedDevice == null) return;
    await _measureSub?.cancel();
    _measureSub = null;

    setState(() {
      _isMeasuring = true;
      _isFinalizing = false;
      _samples.clear();
      _measureError = null;
      _sensorWarning = null;
      _gpsAccuracyM = null;
      _gpsReducedAccuracy = false;
      _gpsAvailable = true;
    });

    unawaited(_startGpsSafely());

    _measureSub = _bleService
        .startMeasurement(count: _targetSamples, intervalMs: _sampleIntervalMs)
        .listen(
          _handleMeasurementEvent,
          onError: (Object err) {
            unawaited(
              _handleUnexpectedDisconnect(
                customMessage:
                    'Lỗi truyền dữ liệu Bluetooth: ${err.toString().replaceFirst(RegExp(r'^Exception:\s*'), '')}',
              ),
            );
          },
          onDone: () {
            if (_isMeasuring && !_isFinalizing) {
              unawaited(_handleUnexpectedDisconnect());
            }
          },
        );
  }

  Future<void> _startGpsSafely() async {
    try {
      final ok = await _gpsCollector.start(
        requestPermission: true,
        onUpdate: (snap) {
          if (!mounted) return;
          setState(() {
            _gpsAccuracyM = snap.estimate?.accuracyM ?? snap.latestAccuracyM;
            _gpsReducedAccuracy = snap.isReducedAccuracy;
            _gpsAvailable = !snap.isReducedAccuracy;
          });
        },
      );
      if (!ok && mounted) {
        setState(() {
          _gpsReducedAccuracy = _gpsCollector.isReducedAccuracy;
          _gpsAvailable = false;
        });
      }
    } catch (_) {
      if (mounted) {
        setState(() {
          _gpsAvailable = false;
        });
      }
    }
  }

  void _handleMeasurementEvent(BleMeasurementEvent event) {
    if (!mounted || _isFinalizing) return;
    switch (event.type) {
      case BleMeasurementEventType.pong:
        break;
      case BleMeasurementEventType.sample:
        if (event.sample != null) {
          setState(() {
            _samples.add(event.sample!);
          });
        }
        break;
      case BleMeasurementEventType.sensorError:
        setState(() {
          _sensorWarning =
              'Cảm biến báo lỗi tạm thời ở mẫu #${event.seq ?? (_samples.length + 1)} (${event.errorCode ?? 'RS485'}). Đang tiếp tục đọc...';
        });
        break;
      case BleMeasurementEventType.completed:
        if (_samples.length < BleSoilService.minRequiredSamples) {
          unawaited(
            _handleUnexpectedDisconnect(
              customMessage:
                  'Đo kết thúc nhưng mới thu được ${_samples.length}/$_targetSamples mẫu hợp lệ (cần tối thiểu ${BleSoilService.minRequiredSamples} mẫu). Dữ liệu chưa đủ nên không lưu — hãy kiểm tra đầu đo và đo lại.',
              disconnectDevice: false,
            ),
          );
        } else {
          unawaited(_finalizeAndSave());
        }
        break;
      case BleMeasurementEventType.aborted:
        if (_samples.length < BleSoilService.minRequiredSamples) {
          unawaited(
            _handleUnexpectedDisconnect(
              customMessage:
                  'Đã dừng đo khi mới thu được ${_samples.length}/$_targetSamples mẫu (cần tối thiểu ${BleSoilService.minRequiredSamples} mẫu). Dữ liệu chưa đủ nên không lưu.',
              disconnectDevice: false,
            ),
          );
        } else {
          unawaited(_finalizeAndSave());
        }
        break;
      case BleMeasurementEventType.disconnected:
        if (_samples.length < BleSoilService.minRequiredSamples) {
          unawaited(_handleUnexpectedDisconnect());
        } else {
          unawaited(_finalizeAndSave());
        }
        break;
    }
  }

  Future<void> _handleUnexpectedDisconnect({
    String? customMessage,
    bool disconnectDevice = true,
  }) async {
    if (_isFinalizing) return;
    _isFinalizing = true;
    final sub = _measureSub;
    _measureSub = null;
    unawaited(sub?.cancel());
    await _gpsCollector.stop();

    final collected = _samples.length;
    final msg = customMessage ??
        'Mất kết nối Bluetooth giữa chừng (mới thu được $collected/$_targetSamples mẫu, cần tối thiểu ${BleSoilService.minRequiredSamples} mẫu). Dữ liệu chưa đủ nên không lưu — hãy đứng gần máy và đo lại.';

    if (!mounted) return;
    setState(() {
      _isMeasuring = false;
      _isFinalizing = false;
      _measureError = msg;
      if (disconnectDevice) {
        _connectedDevice = null;
      }
    });

    if (disconnectDevice) {
      unawaited(_checkBluetoothAndScan(preserveError: true));
    }
  }

  Future<void> _stopMeasurement() async {
    try {
      await _bleService.stopMeasurement();
    } catch (_) {}
    if (_samples.length < BleSoilService.minRequiredSamples) {
      await _handleUnexpectedDisconnect(
        customMessage:
            'Đã dừng đo khi mới thu được ${_samples.length}/$_targetSamples mẫu (cần tối thiểu ${BleSoilService.minRequiredSamples} mẫu). Dữ liệu chưa đủ nên không lưu.',
        disconnectDevice: false,
      );
    } else {
      await _finalizeAndSave();
    }
  }

  Future<void> _finalizeAndSave() async {
    if (_isFinalizing) return;
    _isFinalizing = true;
    await _measureSub?.cancel();
    _measureSub = null;

    final deviceId = _connectedDevice?.deviceId ??
        _bleService.connectedDevice?.deviceId ??
        (widget.ownedDevices.isNotEmpty
            ? widget.ownedDevices.first.deviceId
            : '');
    final finalEst = _gpsCollector.latestEstimate;
    await _gpsCollector.stop();

    if (!mounted) return;
    setState(() {
      _isMeasuring = false;
    });

    final polygons = _resolveCachedZonePolygons();
    OfflinePinResult? pinResult;
    if (widget.pinConfirmOverride != null) {
      pinResult = await widget.pinConfirmOverride!(
        title: FarmerLabels.pinSheetTitle,
        initialLat: finalEst?.lat,
        initialLon: finalEst?.lon,
        initialAccuracyM: finalEst?.accuracyM,
        initialCoordSource: finalEst != null ? 'gps_filtered' : null,
        cachedZonePolygons: polygons,
      );
    } else if (finalEst != null &&
        shouldAutoSaveGpsLocation(finalEst.accuracyM)) {
      // GPS đủ chuẩn (<= 12 m): tự động lưu ngay không cần bật bảng ghim tay.
      pinResult = OfflinePinResult(
        lat: finalEst.lat,
        lon: finalEst.lon,
        accuracyM: finalEst.accuracyM,
        coordSource: 'gps_filtered',
      );
    } else {
      pinResult = await showOfflinePinConfirmationSheet(
        context,
        title: FarmerLabels.pinSheetTitle,
        initialLat: finalEst?.lat,
        initialLon: finalEst?.lon,
        initialAccuracyM: finalEst?.accuracyM,
        initialCoordSource: finalEst != null ? 'gps_filtered' : null,
        cachedZonePolygons: polygons,
        existingPoints: _sessionMapPoints,
      );
    }

    final ownedDevice = _findOwnedDevice(deviceId);
    final medianResult = computeMedianRawSample(_samples);
    final calibrated = applyLocalCalibration(
      medianResult.sample,
      ownedDevice?.calibrationConfig,
    );
    final preview = evaluateBasicAgronomicPreview(calibrated);

    final nowUtc = DateTime.now().toUtc();
    final selectedZone = _findSelectedZone();
    final envLabel = _envCtrl.text.trim();

    final record = OfflineBatchRecord(
      clientBatchUuid: generateUuidV4(),
      userId: widget.userId,
      deviceId: deviceId,
      farmId: selectedZone?.farmId,
      zoneId: _selectedZoneId,
      measuredAtUtc: nowUtc,
      lat: pinResult?.lat,
      lon: pinResult?.lon,
      accuracyM: pinResult?.accuracyM,
      coordSource: pinResult?.coordSource,
      pointLabel: pinResult?.pointLabel,
      environmentLabel: envLabel.isEmpty ? null : envLabel,
      rawSamples: List<OfflineRawSample>.from(_samples),
      calibratedPreview: calibrated,
      status: OfflineBatchStatus.pending,
      createdAtUtc: nowUtc,
      updatedAtUtc: nowUtc,
    );

    await widget.store.upsertBatch(record);
    if (record.lat != null && record.lon != null) {
      _sessionMapPoints.add(
        OfflineReferencePoint(
          point: LatLng(record.lat!, record.lon!),
          label: record.pointLabel ?? record.environmentLabel,
          isPending: true,
        ),
      );
    }
    widget.onBatchSaved?.call(record);

    if (!mounted) return;
    setState(() {
      _isFinalizing = false;
      _savedRecord = record;
      _savedPreview = preview;
    });
  }

  Widget _buildBluetoothOffCard() {
    return Container(
      padding: const EdgeInsets.all(14),
      decoration: BoxDecoration(
        color: AppColors.warningBg,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.warningBorder, width: 1.5),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Icon(
                Icons.bluetooth_disabled_rounded,
                color: AppColors.warningDot,
                size: 24,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  _bluetoothError!,
                  style: const TextStyle(
                    fontSize: 14,
                    height: 1.4,
                    fontWeight: FontWeight.w600,
                    color: AppColors.warningInk,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          ElevatedButton.icon(
            onPressed: _checkBluetoothAndScan,
            icon: const Icon(Icons.refresh_rounded, size: 18),
            label: const Text('Thử lại'),
          ),
        ],
      ),
    );
  }

  Widget _buildScanSection() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Row(
          children: [
            const Expanded(
              child: Text(
                'Chọn máy đo gần bạn (Bluetooth)',
                style: TextStyle(
                  fontSize: 14.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.inkPrimary,
                ),
              ),
            ),
            TextButton.icon(
              onPressed: _isScanning || _isConnecting
                  ? null
                  : () => _checkBluetoothAndScan(),
              icon: _isScanning
                  ? const SizedBox(
                      width: 14,
                      height: 14,
                      child: CircularProgressIndicator(
                        strokeWidth: 2,
                        color: AppColors.botanical,
                      ),
                    )
                  : const Icon(Icons.radar_rounded, size: 18),
              label: Text(_isScanning ? 'Đang quét...' : 'Quét lại'),
            ),
          ],
        ),
        const SizedBox(height: 6),
        if (widget.ownedDevices.isEmpty)
          const SurfaceCard(
            backgroundColor: AppColors.subtle,
            padding: EdgeInsets.all(14),
            child: Text(
              'Chưa có thiết bị thuộc sở hữu trong bộ nhớ đệm. Hãy kết nối mạng và ghép nối máy đo trước khi đo ngoại tuyến.',
              style: TextStyle(
                fontSize: 13.5,
                color: AppColors.inkSecondary,
                height: 1.4,
              ),
            ),
          )
        else if (_discovered.isEmpty)
          SurfaceCard(
            backgroundColor: AppColors.subtle,
            padding: const EdgeInsets.all(14),
            child: Row(
              children: [
                if (_isScanning)
                  const SizedBox(
                    width: 18,
                    height: 18,
                    child: CircularProgressIndicator(
                      strokeWidth: 2,
                      color: AppColors.botanical,
                    ),
                  )
                else
                  const Icon(
                    Icons.bluetooth_searching_rounded,
                    color: AppColors.inkMuted,
                    size: 20,
                  ),
                const SizedBox(width: 10),
                Expanded(
                  child: Text(
                    _isScanning
                        ? 'Đang tìm máy SmartSoil thuộc tài khoản của bạn...'
                        : 'Chưa thấy máy đo ở gần. Đưa điện thoại lại gần máy rồi bấm «Quét lại».',
                    style: const TextStyle(
                      fontSize: 13.5,
                      color: AppColors.inkSecondary,
                      height: 1.4,
                    ),
                  ),
                ),
              ],
            ),
          )
        else
          ..._discovered.map((dev) {
            final owned = _findOwnedDevice(dev.deviceId);
            final title = owned != null ? owned.displayLabel : dev.advertisedName;
            return Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: SurfaceCard(
                padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
                radius: 12,
                child: Row(
                  children: [
                    const Icon(
                      Icons.bluetooth_rounded,
                      color: AppColors.water,
                      size: 22,
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            title,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                          Text(
                            '${dev.advertisedName} · Tín hiệu ${dev.rssi} dBm',
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              fontSize: 12,
                              color: AppColors.inkSecondary,
                            ),
                          ),
                        ],
                      ),
                    ),
                    const SizedBox(width: 8),
                    ElevatedButton(
                      onPressed: _isConnecting ? null : () => _connectDevice(dev),
                      child: _isConnecting
                          ? const SizedBox(
                              width: 16,
                              height: 16,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                color: Colors.white,
                              ),
                            )
                          : const Text('Kết nối'),
                    ),
                  ],
                ),
              ),
            );
          }),
      ],
    );
  }

  Widget _buildConnectedMeasureSection() {
    final dev = _connectedDevice!;
    final owned = _findOwnedDevice(dev.deviceId);
    final gpsInfo = FarmerLabels.gpsSignal(
      _gpsAccuracyM,
      isReducedAccuracy: _gpsReducedAccuracy,
      hasGpsCapability: _gpsAvailable,
    );
    final gpsPalette = StatusPalette.of(gpsInfo.tone);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SurfaceCard(
          backgroundColor: AppColors.optimalBg,
          padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
          radius: 12,
          child: Row(
            children: [
              const Icon(
                Icons.bluetooth_connected_rounded,
                color: AppColors.botanical,
                size: 20,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Text(
                  'Đã kết nối: ${owned?.displayLabel ?? dev.deviceId}',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.optimalInk,
                  ),
                ),
              ),
              if (!_isMeasuring)
                TextButton(
                  onPressed: _disconnectDevice,
                  child: const Text('Đổi máy'),
                ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Builder(
          builder: (_) {
            final zone = _findSelectedZone();
            if (zone == null) return const SizedBox.shrink();
            return Container(
              margin: const EdgeInsets.only(bottom: 12),
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 9),
              decoration: BoxDecoration(
                color: AppColors.canvas,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AppColors.border),
              ),
              child: Row(
                children: [
                  Container(
                    width: 9,
                    height: 9,
                    decoration: BoxDecoration(
                      color: zoneAccentColor(zone.id),
                      shape: BoxShape.circle,
                    ),
                  ),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Đo cho ${zone.name} · ${CropCatalog.shortLabel(zone.cropType)}',
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                      style: const TextStyle(
                        fontSize: 13.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        ),
        if (_isMeasuring) ...[
          SurfaceCard(
            padding: const EdgeInsets.all(14),
            radius: 14,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                Row(
                  children: [
                    const SizedBox(
                      width: 18,
                      height: 18,
                      child: CircularProgressIndicator(
                        strokeWidth: 2.2,
                        color: AppColors.botanical,
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: Text(
                        'Đang đo ngoại tuyến... ${_samples.length}/$_targetSamples mẫu',
                        style: const TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                          fontFeatures: AppTheme.tabularFigures,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                ClipRRect(
                  borderRadius: BorderRadius.circular(999),
                  child: LinearProgressIndicator(
                    value: (_samples.length / _targetSamples).clamp(0.0, 1.0),
                    minHeight: 8,
                    backgroundColor: AppColors.subtle,
                    color: AppColors.botanical,
                  ),
                ),
                const SizedBox(height: 10),
                Container(
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 7,
                  ),
                  decoration: BoxDecoration(
                    color: gpsPalette.bg,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: gpsPalette.border),
                  ),
                  child: Row(
                    children: [
                      Icon(
                        Icons.my_location_rounded,
                        size: 16,
                        color: gpsPalette.dot,
                      ),
                      const SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          gpsInfo.label,
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                          style: TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            color: gpsPalette.ink,
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
                if (_sensorWarning != null) ...[
                  const SizedBox(height: 8),
                  Text(
                    _sensorWarning!,
                    style: const TextStyle(
                      fontSize: 12.5,
                      color: AppColors.warningInk,
                    ),
                  ),
                ],
                const SizedBox(height: 10),
                const Text(
                  FarmerLabels.measureActiveHint,
                  style: TextStyle(
                    fontSize: 12.5,
                    color: AppColors.inkSecondary,
                  ),
                ),
                const SizedBox(height: 12),
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: AppColors.dangerInk,
                    side: const BorderSide(color: AppColors.dangerBorder),
                  ),
                  onPressed: _stopMeasurement,
                  icon: const Icon(Icons.stop_circle_outlined, size: 18),
                  label: const Text('Dừng đo'),
                ),
              ],
            ),
          ),
        ] else ...[
          ElevatedButton.icon(
            style: ElevatedButton.styleFrom(
              minimumSize: const Size(double.infinity, 52),
              backgroundColor: AppColors.botanical,
              foregroundColor: Colors.white,
              textStyle: const TextStyle(
                fontSize: 16,
                fontWeight: FontWeight.w700,
              ),
            ),
            onPressed: _isFinalizing ? null : _startMeasurement,
            icon: const Icon(Icons.sensors_rounded, size: 22),
            label: const Text('Đo 1 điểm (Offline BLE)'),
          ),
          const SizedBox(height: 6),
          const Text(
            'Thu 10 mẫu liên tiếp qua Bluetooth (mỗi 5 giây), lọc trung vị và hiệu chuẩn ngay trên điện thoại.',
            style: TextStyle(
              fontSize: 12.5,
              color: AppColors.inkSecondary,
              height: 1.35,
            ),
          ),
        ],
      ],
    );
  }

  Widget _buildSavedPreviewSection() {
    final record = _savedRecord!;
    final preview = _savedPreview ??
        evaluateBasicAgronomicPreview(record.calibratedPreview);
    final cal = record.calibratedPreview;

    String fmt(String key, int digits) {
      final v = cal[key];
      if (v == null || !v.isFinite) return '--';
      return v.toStringAsFixed(digits);
    }

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        Container(
          padding: const EdgeInsets.all(12),
          decoration: BoxDecoration(
            color: AppColors.optimalBg,
            borderRadius: BorderRadius.circular(12),
            border: Border.all(color: AppColors.optimalBorder),
          ),
          child: Row(
            children: [
              const Icon(
                Icons.check_circle_rounded,
                color: AppColors.botanical,
                size: 22,
              ),
              const SizedBox(width: 8),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Đã lưu điểm đo ngoại tuyến',
                      style: TextStyle(
                        fontSize: 14.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.optimalInk,
                      ),
                    ),
                    Text(
                      record.lat != null && record.lon != null
                          ? 'Đã gắn vị trí · ${record.rawSamples.length} mẫu thô · Chờ đồng bộ'
                          : 'Chưa chọn vị trí · ${record.rawSamples.length} mẫu thô · Chờ đồng bộ',
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.optimalInk,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 12),
        Row(
          children: [
            const Expanded(
              child: Text(
                '7 chỉ số đã hiệu chuẩn cục bộ',
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w700,
                  color: AppColors.inkPrimary,
                ),
              ),
            ),
            StatusPill(
              label: preview.overallLabel,
              tone: preview.overallTone,
              showDot: true,
            ),
          ],
        ),
        const SizedBox(height: 10),
        Wrap(
          spacing: 8,
          runSpacing: 8,
          children: [
            _MiniMetricChip(label: 'Độ ẩm', value: '${fmt('moisture', 1)}%'),
            _MiniMetricChip(label: 'Nhiệt độ', value: '${fmt('temperature', 1)}°C'),
            _MiniMetricChip(label: 'Độ pH', value: fmt('ph', 2)),
            _MiniMetricChip(label: 'EC', value: '${fmt('ec', 0)} µS/cm'),
            _MiniMetricChip(label: 'Đạm (N)', value: '${fmt('nitrogen', 0)} mg/kg'),
            _MiniMetricChip(label: 'Lân (P)', value: '${fmt('phosphorus', 0)} mg/kg'),
            _MiniMetricChip(label: 'Kali (K)', value: '${fmt('potassium', 0)} mg/kg'),
          ],
        ),
        const SizedBox(height: 12),
        ...preview.items.map(
          (item) => Padding(
            padding: const EdgeInsets.only(bottom: 6),
            child: Row(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                StatusPill(label: '${item.label}: ${item.status}', tone: item.tone),
              ],
            ),
          ),
        ),
        const SizedBox(height: 10),
        Container(
          padding: const EdgeInsets.all(10),
          decoration: BoxDecoration(
            color: AppColors.infoBg,
            borderRadius: BorderRadius.circular(10),
            border: Border.all(color: AppColors.infoBorder),
          ),
          child: const Row(
            children: [
              Icon(
                Icons.auto_awesome_outlined,
                size: 18,
                color: AppColors.water,
              ),
              SizedBox(width: 8),
              Expanded(
                child: Text(
                  kOfflineAgronomicDisclaimer,
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AppColors.infoInk,
                  ),
                ),
              ),
            ],
          ),
        ),
        const SizedBox(height: 14),
        if (_bleService.isConnected && _connectedDevice != null) ...[
          ElevatedButton.icon(
            key: const Key('ble-measure-next-point-btn'),
            style: ElevatedButton.styleFrom(
              minimumSize: const Size(double.infinity, 50),
              backgroundColor: AppColors.botanical,
              foregroundColor: Colors.white,
              textStyle: const TextStyle(
                fontSize: 15.5,
                fontWeight: FontWeight.w700,
              ),
            ),
            onPressed: () {
              setState(() {
                _savedRecord = null;
                _savedPreview = null;
                _samples.clear();
                _measureError = null;
                _sensorWarning = null;
              });
            },
            icon: const Icon(Icons.add_location_alt_rounded, size: 20),
            label: const Text('Đo điểm tiếp theo (giữ kết nối BLE)'),
          ),
          const SizedBox(height: 8),
          OutlinedButton.icon(
            style: OutlinedButton.styleFrom(
              minimumSize: const Size(double.infinity, 46),
            ),
            onPressed: () {
              if (Navigator.of(context).canPop()) {
                Navigator.of(context).pop(record);
              }
            },
            icon: const Icon(Icons.done_rounded, size: 20),
            label: const Text('Hoàn tất'),
          ),
        ] else
          ElevatedButton.icon(
            style: ElevatedButton.styleFrom(
              minimumSize: const Size(double.infinity, 48),
            ),
            onPressed: () {
              if (Navigator.of(context).canPop()) {
                Navigator.of(context).pop(record);
              }
            },
            icon: const Icon(Icons.done_rounded, size: 20),
            label: const Text('Hoàn tất'),
          ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    return Padding(
      padding: EdgeInsets.fromLTRB(
        16,
        12,
        16,
        MediaQuery.of(context).viewInsets.bottom + 18,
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
            const SizedBox(height: 12),
            Row(
              children: [
                const Icon(
                  Icons.bluetooth_audio_rounded,
                  color: AppColors.botanical,
                  size: 22,
                ),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    'Đo ngoài rẫy không cần mạng (BLE)',
                    style: TextStyle(
                      fontSize: 16.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                ),
                if (Navigator.of(context).canPop())
                  IconButton(
                    icon: const Icon(Icons.close_rounded, size: 20),
                    onPressed: _isMeasuring
                        ? null
                        : () => Navigator.of(context).pop(_savedRecord),
                  ),
              ],
            ),
            const SizedBox(height: 10),
            if (_measureError != null) ...[
              Container(
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: AppColors.dangerBg,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.dangerBorder),
                ),
                child: Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Icon(
                      Icons.error_outline_rounded,
                      color: AppColors.dangerDot,
                      size: 20,
                    ),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        _measureError!,
                        style: const TextStyle(
                          fontSize: 13.5,
                          height: 1.4,
                          fontWeight: FontWeight.w600,
                          color: AppColors.dangerInk,
                        ),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 12),
            ],
            if (_savedRecord != null)
              _buildSavedPreviewSection()
            else if (_checkingBluetooth)
              const Padding(
                padding: EdgeInsets.symmetric(vertical: 28),
                child: Center(
                  child: CircularProgressIndicator(color: AppColors.botanical),
                ),
              )
            else if (_bluetoothError != null)
              _buildBluetoothOffCard()
            else if (_connectedDevice != null)
              _buildConnectedMeasureSection()
            else
              _buildScanSection(),
          ],
        ),
      ),
    );
  }
}

class _MiniMetricChip extends StatelessWidget {
  final String label;
  final String value;

  const _MiniMetricChip({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
      decoration: BoxDecoration(
        color: AppColors.subtle,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            label,
            style: const TextStyle(
              fontSize: 11.5,
              color: AppColors.inkSecondary,
              fontWeight: FontWeight.w500,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: const TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
        ],
      ),
    );
  }
}
