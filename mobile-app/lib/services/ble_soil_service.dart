import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/foundation.dart';
import 'package:flutter_blue_plus/flutter_blue_plus.dart';

import '../models/offline_models.dart';

class BleUnavailableException implements Exception {
  final String message;

  const BleUnavailableException(this.message);

  @override
  String toString() => message;
}

class BleRawScanResult {
  final String advertisedName;
  final String remoteId;
  final int rssi;

  const BleRawScanResult({
    required this.advertisedName,
    required this.remoteId,
    required this.rssi,
  });
}

class BleDiscoveredSoilDevice {
  final String deviceId;
  final String advertisedName;
  final String remoteId;
  final int rssi;

  const BleDiscoveredSoilDevice({
    required this.deviceId,
    required this.advertisedName,
    required this.remoteId,
    required this.rssi,
  });
}

enum BleMeasurementEventType {
  pong,
  sample,
  sensorError,
  completed,
  aborted,
  disconnected,
}

class BleMeasurementEvent {
  final BleMeasurementEventType type;
  final int? seq;
  final int? total;
  final int? sent;
  final String? reason;
  final String? errorCode;
  final OfflineRawSample? sample;
  final String? firmwareVersion;

  const BleMeasurementEvent({
    required this.type,
    this.seq,
    this.total,
    this.sent,
    this.reason,
    this.errorCode,
    this.sample,
    this.firmwareVersion,
  });
}

abstract class BleTransport {
  Future<bool> isSupported();

  Future<bool> isBluetoothOn();

  Stream<List<BleRawScanResult>> startScan({
    required String serviceUuid,
    required Duration timeout,
  });

  Future<void> stopScan();

  Future<void> connect(
    String remoteId, {
    required String serviceUuid,
    required String cmdCharUuid,
    required String dataCharUuid,
    int requestedMtu = 256,
  });

  Stream<List<int>> get notifications;

  Stream<bool> get connectionState;

  Future<void> writeCommand(List<int> bytes);

  Future<void> disconnect();

  void dispose();
}

class FlutterBluePlusTransport implements BleTransport {
  final StreamController<List<int>> _notificationController =
      StreamController<List<int>>.broadcast();
  final StreamController<bool> _connectionController =
      StreamController<bool>.broadcast();

  BluetoothDevice? _device;
  BluetoothCharacteristic? _cmdChar;
  BluetoothCharacteristic? _dataChar;
  StreamSubscription<List<int>>? _notifySub;
  StreamSubscription<BluetoothConnectionState>? _connSub;
  bool _disposed = false;

  static bool _uuidMatches(Guid guid, String targetUuid) {
    final target = targetUuid.trim().toLowerCase();
    return guid.str128.toLowerCase() == target ||
        guid.str.toLowerCase() == target;
  }

  static BleUnavailableException _mapBleError(Object error) {
    if (error is BleUnavailableException) return error;
    final lower = error.toString().toLowerCase();
    if (lower.contains('permission') ||
        lower.contains('unauthorized') ||
        lower.contains('denied')) {
      return const BleUnavailableException(
        'Ứng dụng chưa được cấp quyền Bluetooth. Vui lòng cấp quyền Quét & Kết nối thiết bị lân cận trong Cài đặt.',
      );
    }
    if (lower.contains('adapter') && lower.contains('off')) {
      return const BleUnavailableException(
        'Bluetooth đang tắt. Vui lòng bật Bluetooth trên điện thoại để kết nối máy đo.',
      );
    }
    return BleUnavailableException('Lỗi kết nối Bluetooth BLE: $error');
  }

  @override
  Future<bool> isSupported() async {
    try {
      return await FlutterBluePlus.isSupported;
    } catch (_) {
      return false;
    }
  }

  @override
  Future<bool> isBluetoothOn() async {
    var state = FlutterBluePlus.adapterStateNow;
    if (state == BluetoothAdapterState.unknown) {
      try {
        state = await FlutterBluePlus.adapterState
            .firstWhere((s) => s != BluetoothAdapterState.unknown)
            .timeout(const Duration(seconds: 3));
      } catch (_) {
        state = FlutterBluePlus.adapterStateNow;
      }
    }
    if (state == BluetoothAdapterState.unauthorized) {
      throw const BleUnavailableException(
        'Ứng dụng chưa được cấp quyền Bluetooth. Vui lòng cấp quyền Quét & Kết nối thiết bị lân cận trong Cài đặt.',
      );
    }
    return state == BluetoothAdapterState.on;
  }

  @override
  Stream<List<BleRawScanResult>> startScan({
    required String serviceUuid,
    required Duration timeout,
  }) {
    late final StreamController<List<BleRawScanResult>> controller;
    StreamSubscription<List<ScanResult>>? scanSub;

    controller = StreamController<List<BleRawScanResult>>(
      onListen: () async {
        scanSub = FlutterBluePlus.scanResults.listen(
          (results) {
            if (controller.isClosed) return;
            final mapped = results.map((r) {
              final advName = r.advertisementData.advName.trim();
              final fallbackName = r.device.platformName.trim();
              return BleRawScanResult(
                advertisedName: advName.isNotEmpty ? advName : fallbackName,
                remoteId: r.device.remoteId.str,
                rssi: r.rssi,
              );
            }).toList();
            controller.add(mapped);
          },
          onError: (Object err, StackTrace st) {
            if (!controller.isClosed) {
              controller.addError(_mapBleError(err), st);
            }
          },
        );
        try {
          await FlutterBluePlus.startScan(
            withServices: [Guid(serviceUuid)],
            timeout: timeout,
          );
        } catch (err, st) {
          if (!controller.isClosed) {
            controller.addError(_mapBleError(err), st);
            await controller.close();
          }
        }
      },
      onCancel: () async {
        await scanSub?.cancel();
        scanSub = null;
        await stopScan();
      },
    );

    return controller.stream;
  }

  @override
  Future<void> stopScan() async {
    try {
      await FlutterBluePlus.stopScan();
    } catch (_) {}
  }

  @override
  Future<void> connect(
    String remoteId, {
    required String serviceUuid,
    required String cmdCharUuid,
    required String dataCharUuid,
    int requestedMtu = 256,
  }) async {
    await disconnect();
    final device = BluetoothDevice.fromId(remoteId);
    try {
      await device.connect(
        timeout: const Duration(seconds: 12),
        autoConnect: false,
      );

      if (!kIsWeb && Platform.isAndroid) {
        try {
          await device.requestMtu(requestedMtu);
        } catch (_) {
          // Giữ kết nối hoạt động ngay cả khi thiết bị không thương lượng được MTU.
        }
      }

      final services = await device.discoverServices();
      BluetoothService? targetService;
      for (final s in services) {
        if (_uuidMatches(s.uuid, serviceUuid)) {
          targetService = s;
          break;
        }
      }
      if (targetService == null) {
        await device.disconnect();
        throw const BleUnavailableException(
          'Không tìm thấy dịch vụ BLE của máy đo đất trên thiết bị này.',
        );
      }

      BluetoothCharacteristic? cmdChar;
      BluetoothCharacteristic? dataChar;
      for (final c in targetService.characteristics) {
        if (_uuidMatches(c.uuid, cmdCharUuid)) {
          cmdChar = c;
        } else if (_uuidMatches(c.uuid, dataCharUuid)) {
          dataChar = c;
        }
      }
      if (cmdChar == null || dataChar == null) {
        await device.disconnect();
        throw const BleUnavailableException(
          'Thiết bị không có đủ đặc tính CMD/DATA của máy đo đất.',
        );
      }

      _device = device;
      _cmdChar = cmdChar;
      _dataChar = dataChar;

      _connSub = device.connectionState.listen((state) {
        if (!_disposed && !_connectionController.isClosed) {
          _connectionController.add(
            state == BluetoothConnectionState.connected,
          );
        }
      });

      _notifySub = dataChar.onValueReceived.listen((bytes) {
        if (!_disposed && !_notificationController.isClosed) {
          _notificationController.add(bytes);
        }
      });

      await dataChar.setNotifyValue(true);
    } catch (err) {
      await disconnect();
      throw _mapBleError(err);
    }
  }

  @override
  Stream<List<int>> get notifications => _notificationController.stream;

  @override
  Stream<bool> get connectionState => _connectionController.stream;

  @override
  Future<void> writeCommand(List<int> bytes) async {
    final cmdChar = _cmdChar;
    if (cmdChar == null) {
      throw const BleUnavailableException(
        'Chưa kết nối tới máy đo đất qua Bluetooth.',
      );
    }
    try {
      final useWithoutResponse =
          !cmdChar.properties.write && cmdChar.properties.writeWithoutResponse;
      await cmdChar.write(bytes, withoutResponse: useWithoutResponse);
    } catch (err) {
      throw _mapBleError(err);
    }
  }

  @override
  Future<void> disconnect() async {
    await _notifySub?.cancel();
    _notifySub = null;
    await _connSub?.cancel();
    _connSub = null;

    final dataChar = _dataChar;
    _dataChar = null;
    _cmdChar = null;
    final device = _device;
    _device = null;

    if (dataChar != null) {
      try {
        await dataChar.setNotifyValue(false);
      } catch (_) {}
    }
    if (device != null) {
      try {
        await device.disconnect();
      } catch (_) {}
    }
  }

  @override
  void dispose() {
    if (_disposed) return;
    _disposed = true;
    unawaited(disconnect());
    if (!_notificationController.isClosed) {
      _notificationController.close();
    }
    if (!_connectionController.isClosed) {
      _connectionController.close();
    }
  }
}

class BleSoilService {
  static const String serviceUuid = '9a4c0001-7e2b-4c5a-9b3e-8f1d2e3a4b5c';
  static const String cmdCharUuid = '9a4c0002-7e2b-4c5a-9b3e-8f1d2e3a4b5c';
  static const String dataCharUuid = '9a4c0003-7e2b-4c5a-9b3e-8f1d2e3a4b5c';
  static const String deviceNamePrefix = 'SmartSoil_';
  static const int minRequiredSamples = 6;
  static const int requestedMtu = 256;

  final BleTransport _transport;

  StreamSubscription<List<int>>? _notificationSub;
  StreamSubscription<bool>? _connectionSub;
  StreamController<BleMeasurementEvent>? _measurementController;
  BleDiscoveredSoilDevice? _connectedDevice;
  final ValueNotifier<BleDiscoveredSoilDevice?> _connectedDeviceNotifier =
      ValueNotifier<BleDiscoveredSoilDevice?>(null);
  bool _isConnected = false;
  bool _disposed = false;

  BleSoilService({BleTransport? transport})
    : _transport = transport ?? FlutterBluePlusTransport();

  bool get isConnected => _isConnected;

  BleDiscoveredSoilDevice? get connectedDevice => _connectedDevice;

  ValueListenable<BleDiscoveredSoilDevice?> get connectedDeviceListenable =>
      _connectedDeviceNotifier;

  static String? extractDeviceId(String advertisedName) {
    final trimmed = advertisedName.trim();
    if (!trimmed.startsWith(deviceNamePrefix)) return null;
    final id = trimmed.substring(deviceNamePrefix.length).trim();
    return id.isEmpty ? null : id;
  }

  Future<void> ensureBluetoothReady() async {
    final supported = await _transport.isSupported();
    if (!supported) {
      throw const BleUnavailableException(
        'Thiết bị này không hỗ trợ Bluetooth Low Energy (BLE).',
      );
    }
    final isOn = await _transport.isBluetoothOn();
    if (!isOn) {
      throw const BleUnavailableException(
        'Bluetooth đang tắt. Vui lòng bật Bluetooth trên điện thoại để kết nối máy đo.',
      );
    }
  }

  Stream<List<BleDiscoveredSoilDevice>> scanOwnedDevices({
    required Set<String> ownedDeviceIds,
    Duration timeout = const Duration(seconds: 10),
  }) {
    final allowedIds = ownedDeviceIds
        .map((id) => id.trim())
        .where((id) => id.isNotEmpty)
        .toSet();

    late final StreamController<List<BleDiscoveredSoilDevice>> controller;
    StreamSubscription<List<BleRawScanResult>>? scanSub;
    var cancelled = false;

    controller = StreamController<List<BleDiscoveredSoilDevice>>(
      onListen: () async {
        try {
          await ensureBluetoothReady();
          if (cancelled || controller.isClosed) return;
          scanSub = _transport
              .startScan(serviceUuid: serviceUuid, timeout: timeout)
              .listen(
                (rawResults) {
                  if (controller.isClosed) return;
                  final deduped = <String, BleDiscoveredSoilDevice>{};
                  for (final raw in rawResults) {
                    final deviceId = extractDeviceId(raw.advertisedName);
                    if (deviceId == null || !allowedIds.contains(deviceId)) {
                      continue;
                    }
                    final candidate = BleDiscoveredSoilDevice(
                      deviceId: deviceId,
                      advertisedName: raw.advertisedName.trim(),
                      remoteId: raw.remoteId,
                      rssi: raw.rssi,
                    );
                    final existing = deduped[deviceId];
                    if (existing == null || candidate.rssi > existing.rssi) {
                      deduped[deviceId] = candidate;
                    }
                  }
                  final sorted = deduped.values.toList()
                    ..sort((a, b) => b.rssi.compareTo(a.rssi));
                  controller.add(sorted);
                },
                onError: (Object err, StackTrace st) {
                  if (!controller.isClosed) {
                    controller.addError(err, st);
                  }
                },
                onDone: () {
                  if (!controller.isClosed) {
                    unawaited(controller.close());
                  }
                },
              );
        } catch (err, st) {
          if (!controller.isClosed) {
            controller.addError(err, st);
            await controller.close();
          }
        }
      },
      onCancel: () async {
        cancelled = true;
        await scanSub?.cancel();
        scanSub = null;
        await _transport.stopScan();
      },
    );

    return controller.stream;
  }

  Future<void> connect(BleDiscoveredSoilDevice device) async {
    await ensureBluetoothReady();
    await _cancelTransportSubscriptions();
    _closeActiveMeasurementController();

    await _transport.connect(
      device.remoteId,
      serviceUuid: serviceUuid,
      cmdCharUuid: cmdCharUuid,
      dataCharUuid: dataCharUuid,
      requestedMtu: requestedMtu,
    );

    _connectedDevice = device;
    _isConnected = true;
    if (!_disposed) {
      _connectedDeviceNotifier.value = device;
    }

    _notificationSub = _transport.notifications.listen(
      _handleNotificationBytes,
      onError: (_) {},
    );
    _connectionSub = _transport.connectionState.listen(
      _handleConnectionState,
      onError: (_) {},
    );
  }

  Stream<BleMeasurementEvent> startMeasurement({
    int count = 10,
    int intervalMs = 5000,
  }) {
    _closeActiveMeasurementController();

    final controller = StreamController<BleMeasurementEvent>();
    _measurementController = controller;
    controller.onCancel = () {
      if (identical(_measurementController, controller)) {
        _measurementController = null;
      }
    };

    if (!_isConnected) {
      controller.add(
        const BleMeasurementEvent(
          type: BleMeasurementEventType.disconnected,
          reason: 'not_connected',
        ),
      );
      unawaited(controller.close());
      return controller.stream;
    }

    final payload = utf8.encode(
      jsonEncode({'cmd': 'start', 'count': count, 'interval_ms': intervalMs}),
    );
    unawaited(
      _transport.writeCommand(payload).catchError((Object err, StackTrace st) {
        if (!controller.isClosed) {
          controller.addError(err, st);
          unawaited(controller.close());
        }
      }),
    );

    return controller.stream;
  }

  Future<void> stopMeasurement() async {
    if (!_isConnected) return;
    final payload = utf8.encode(jsonEncode({'cmd': 'stop'}));
    await _transport.writeCommand(payload);
  }

  Future<void> stopScan() => _transport.stopScan();

  Future<void> disconnect() async {
    _isConnected = false;
    _connectedDevice = null;
    if (!_disposed) {
      _connectedDeviceNotifier.value = null;
    }
    await _cancelTransportSubscriptions();
    _closeActiveMeasurementController();
    await _transport.disconnect();
  }

  void dispose() {
    if (_disposed) return;
    _disposed = true;
    _isConnected = false;
    _connectedDevice = null;
    _connectedDeviceNotifier.dispose();
    unawaited(_cancelTransportSubscriptions());
    _closeActiveMeasurementController();
    _transport.dispose();
  }

  void _handleConnectionState(bool connected) {
    _isConnected = connected;
    if (!connected) {
      _connectedDevice = null;
      if (!_disposed) {
        _connectedDeviceNotifier.value = null;
      }
      final controller = _measurementController;
      if (controller != null && !controller.isClosed) {
        controller.add(
          const BleMeasurementEvent(
            type: BleMeasurementEventType.disconnected,
            reason: 'ble_disconnected',
          ),
        );
        unawaited(controller.close());
      }
      _measurementController = null;
    }
  }

  void _handleNotificationBytes(List<int> bytes) {
    if (bytes.isEmpty) return;
    final text = utf8.decode(bytes, allowMalformed: true).trim();
    if (text.isEmpty) return;

    final frames = text.split(RegExp(r'[\r\n]+'));
    for (final frame in frames) {
      final trimmed = frame.trim();
      if (trimmed.isEmpty) continue;
      final event = _parseFrame(trimmed);
      if (event == null) continue;

      final controller = _measurementController;
      if (controller != null && !controller.isClosed) {
        controller.add(event);
        if (event.type == BleMeasurementEventType.completed ||
            event.type == BleMeasurementEventType.aborted) {
          unawaited(controller.close());
          _measurementController = null;
        }
      }
    }
  }

  BleMeasurementEvent? _parseFrame(String rawJson) {
    try {
      final decoded = jsonDecode(rawJson);
      if (decoded is! Map) return null;
      final map = Map<String, dynamic>.from(decoded);
      final type = (map['t'] ?? '').toString().trim().toLowerCase();

      switch (type) {
        case 'pong':
          return BleMeasurementEvent(
            type: BleMeasurementEventType.pong,
            firmwareVersion: map['fw']?.toString(),
          );
        case 'sample':
          final moisture = (map['m'] as num?)?.toDouble();
          final temp = (map['tc'] as num?)?.toDouble();
          final ec = (map['ec'] as num?)?.toDouble();
          final ph = (map['ph'] as num?)?.toDouble();
          if (moisture == null || temp == null || ec == null || ph == null) {
            return null;
          }
          final sample = OfflineRawSample(
            moisture: moisture,
            temperature: temp,
            ec: ec,
            ph: ph,
            nitrogen: (map['n'] as num?)?.toDouble(),
            phosphorus: (map['p'] as num?)?.toDouble(),
            potassium: (map['k'] as num?)?.toDouble(),
            capturedAtUtc: DateTime.now().toUtc(),
          );
          return BleMeasurementEvent(
            type: BleMeasurementEventType.sample,
            seq: (map['seq'] as num?)?.toInt(),
            total: (map['total'] as num?)?.toInt(),
            sample: sample,
          );
        case 'err':
          return BleMeasurementEvent(
            type: BleMeasurementEventType.sensorError,
            seq: (map['seq'] as num?)?.toInt(),
            errorCode: map['code']?.toString(),
          );
        case 'done':
          return BleMeasurementEvent(
            type: BleMeasurementEventType.completed,
            sent: (map['sent'] as num?)?.toInt(),
            total: (map['total'] as num?)?.toInt(),
            reason: map['reason']?.toString(),
          );
        case 'aborted':
          return BleMeasurementEvent(
            type: BleMeasurementEventType.aborted,
            sent: (map['sent'] as num?)?.toInt(),
          );
        default:
          return null;
      }
    } catch (_) {
      return null;
    }
  }

  Future<void> _cancelTransportSubscriptions() async {
    await _notificationSub?.cancel();
    _notificationSub = null;
    await _connectionSub?.cancel();
    _connectionSub = null;
  }

  void _closeActiveMeasurementController() {
    final controller = _measurementController;
    _measurementController = null;
    if (controller != null && !controller.isClosed) {
      unawaited(controller.close());
    }
  }
}
