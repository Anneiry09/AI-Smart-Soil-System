import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/offline_models.dart';
import 'package:smart_soil_app/services/ble_soil_service.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/services/offline_sync_manager.dart';

class _FakeBleTransport implements BleTransport {
  bool supported;
  bool bluetoothOn;
  final List<List<int>> writtenCommands = [];
  String? lastConnectedRemoteId;
  int? lastRequestedMtu;

  final StreamController<List<BleRawScanResult>> scanController =
      StreamController<List<BleRawScanResult>>.broadcast();
  final StreamController<List<int>> notificationController =
      StreamController<List<int>>.broadcast();
  final StreamController<bool> connectionController =
      StreamController<bool>.broadcast();

  _FakeBleTransport({this.supported = true, this.bluetoothOn = true});

  @override
  Future<bool> isSupported() async => supported;

  @override
  Future<bool> isBluetoothOn() async => bluetoothOn;

  @override
  Stream<List<BleRawScanResult>> startScan({
    required String serviceUuid,
    required Duration timeout,
  }) {
    return scanController.stream;
  }

  @override
  Future<void> stopScan() async {}

  @override
  Future<void> connect(
    String remoteId, {
    required String serviceUuid,
    required String cmdCharUuid,
    required String dataCharUuid,
    int requestedMtu = 256,
  }) async {
    lastConnectedRemoteId = remoteId;
    lastRequestedMtu = requestedMtu;
    connectionController.add(true);
  }

  @override
  Stream<List<int>> get notifications => notificationController.stream;

  @override
  Stream<bool> get connectionState => connectionController.stream;

  @override
  Future<void> writeCommand(List<int> bytes) async {
    writtenCommands.add(bytes);
  }

  @override
  Future<void> disconnect() async {
    connectionController.add(false);
  }

  @override
  void dispose() {
    scanController.close();
    notificationController.close();
    connectionController.close();
  }

  void pushJsonNotification(Map<String, dynamic> payload) {
    notificationController.add(utf8.encode(jsonEncode(payload)));
  }
}

OfflineBatchRecord _buildBatch({
  required String uuid,
  int userId = 7,
  String deviceId = 'ESP32_SOIL_01',
  OfflineBatchStatus status = OfflineBatchStatus.pending,
  int retryCount = 0,
}) {
  final now = DateTime.utc(2026, 12, 20, 9, 0, 0);
  return OfflineBatchRecord(
    clientBatchUuid: uuid,
    userId: userId,
    deviceId: deviceId,
    farmId: 1,
    zoneId: 2,
    measuredAtUtc: now,
    lat: 10.762622,
    lon: 106.660172,
    accuracyM: 5.5,
    coordSource: 'gps_filtered',
    pointLabel: 'Điểm đo mẫu',
    environmentLabel: 'Đất trồng thực tế',
    rawSamples: [
      OfflineRawSample(
        moisture: 46.5,
        temperature: 27.8,
        ec: 650,
        ph: 6.4,
        nitrogen: 35,
        phosphorus: 22,
        potassium: 90,
        capturedAtUtc: now,
      ),
    ],
    calibratedPreview: const {
      'moisture': 46.5,
      'temperature': 27.8,
      'ec': 650.0,
      'ph': 6.4,
    },
    status: status,
    retryCount: retryCount,
    createdAtUtc: now,
    updatedAtUtc: now,
  );
}

void main() {
  group('BleSoilService', () {
    test(
      'BleSoilService throws BleUnavailableException with clear Vietnamese guidance when Bluetooth adapter is off',
      () async {
        final transport = _FakeBleTransport(supported: true, bluetoothOn: false);
        final service = BleSoilService(transport: transport);
        addTearDown(service.dispose);

        await expectLater(
          service.ensureBluetoothReady(),
          throwsA(
            isA<BleUnavailableException>().having(
              (e) => e.message,
              'message',
              allOf(
                contains('Bluetooth đang tắt'),
                contains('bật Bluetooth'),
              ),
            ),
          ),
        );

        await expectLater(
          service
              .scanOwnedDevices(ownedDeviceIds: const {'ESP32_01'})
              .first,
          throwsA(isA<BleUnavailableException>()),
        );
      },
    );

    test(
      'BleSoilService scan strictly excludes devices not in ownedDeviceIds',
      () async {
        final transport = _FakeBleTransport(supported: true, bluetoothOn: true);
        final service = BleSoilService(transport: transport);
        addTearDown(service.dispose);

        final emissions = <List<BleDiscoveredSoilDevice>>[];
        final sub = service
            .scanOwnedDevices(ownedDeviceIds: const {'ESP32_01', 'ESP32_02'})
            .listen(emissions.add);
        addTearDown(sub.cancel);

        await Future<void>.delayed(Duration.zero);

        transport.scanController.add(const [
          BleRawScanResult(
            advertisedName: 'SmartSoil_ESP32_OTHER',
            remoteId: 'AA:BB:CC:00:00:01',
            rssi: -48,
          ),
          BleRawScanResult(
            advertisedName: 'SmartSoil_ESP32_01',
            remoteId: 'AA:BB:CC:00:00:02',
            rssi: -62,
          ),
          BleRawScanResult(
            advertisedName: 'RandomSpeaker',
            remoteId: 'AA:BB:CC:00:00:03',
            rssi: -40,
          ),
          BleRawScanResult(
            advertisedName: 'SmartSoil_esp32_01',
            remoteId: 'AA:BB:CC:00:00:04',
            rssi: -50,
          ),
          BleRawScanResult(
            advertisedName: 'SmartSoil_ESP32_02',
            remoteId: 'AA:BB:CC:00:00:05',
            rssi: -55,
          ),
        ]);

        await Future<void>.delayed(Duration.zero);

        expect(emissions, hasLength(1));
        final devices = emissions.single;
        expect(devices.map((d) => d.deviceId).toList(), ['ESP32_02', 'ESP32_01']);
        expect(
          devices.any((d) => d.deviceId == 'ESP32_OTHER'),
          isFalse,
        );
      },
    );

    test(
      'BleSoilService parses 10 sample Notify JSON frames and emits completed event; mid-batch disconnect emits disconnected event without crashing',
      () async {
        final transport = _FakeBleTransport(supported: true, bluetoothOn: true);
        final service = BleSoilService(transport: transport);
        addTearDown(service.dispose);

        const targetDevice = BleDiscoveredSoilDevice(
          deviceId: 'ESP32_01',
          advertisedName: 'SmartSoil_ESP32_01',
          remoteId: 'AA:BB:CC:00:00:02',
          rssi: -58,
        );

        await service.connect(targetDevice);
        expect(transport.lastRequestedMtu, BleSoilService.requestedMtu);

        // Part 1: Full 10-sample measurement + completed event
        final eventsFuture = service
            .startMeasurement(count: 10, intervalMs: 5000)
            .toList();
        await Future<void>.delayed(Duration.zero);

        expect(transport.writtenCommands, hasLength(1));
        final sentCmd = jsonDecode(utf8.decode(transport.writtenCommands.single))
            as Map<String, dynamic>;
        expect(sentCmd, {'cmd': 'start', 'count': 10, 'interval_ms': 5000});

        for (var i = 1; i <= 10; i++) {
          transport.pushJsonNotification({
            't': 'sample',
            'seq': i,
            'total': 10,
            'm': 40.0 + i,
            'tc': 27.5,
            'ec': 500 + i * 10,
            'ph': 6.5,
            'n': 30,
            'p': 20,
            'k': 80,
          });
        }
        transport.pushJsonNotification({
          't': 'done',
          'sent': 10,
          'total': 10,
        });

        final events = await eventsFuture;
        final sampleEvents = events
            .where((e) => e.type == BleMeasurementEventType.sample)
            .toList();
        expect(sampleEvents, hasLength(10));
        expect(sampleEvents.first.seq, 1);
        expect(sampleEvents.first.sample?.moisture, 41.0);
        expect(sampleEvents.last.seq, 10);
        expect(sampleEvents.last.sample?.moisture, 50.0);
        expect(sampleEvents.last.sample?.capturedAtUtc.isUtc, isTrue);

        expect(events.last.type, BleMeasurementEventType.completed);
        expect(events.last.sent, 10);
        expect(events.last.total, 10);

        // Part 2: Mid-batch disconnect at sample 4/10 emits disconnected cleanly
        final midEventsFuture = service
            .startMeasurement(count: 10, intervalMs: 5000)
            .toList();
        await Future<void>.delayed(Duration.zero);

        for (var i = 1; i <= 4; i++) {
          transport.pushJsonNotification({
            't': 'sample',
            'seq': i,
            'total': 10,
            'm': 42.0,
            'tc': 28.0,
            'ec': 480,
            'ph': 6.3,
            'n': 25,
            'p': 18,
            'k': 70,
          });
        }
        await Future<void>.delayed(Duration.zero);
        transport.connectionController.add(false);

        final midEvents = await midEventsFuture;
        expect(
          midEvents.where((e) => e.type == BleMeasurementEventType.sample).length,
          4,
        );
        expect(midEvents.last.type, BleMeasurementEventType.disconnected);
      },
    );
  });

  group('OfflineSyncManager', () {
    test(
      'OfflineSyncManager chunks 25 pending items into 20 + 5 requests and prevents overlapping concurrent syncNow calls (single-flight)',
      () async {
        final store = OfflineLocalStore.inMemory();
        const userId = 11;

        for (var i = 0; i < 25; i++) {
          final suffix = i.toString().padLeft(12, '0');
          await store.upsertBatch(
            _buildBatch(
              uuid: '11111111-1111-4111-8111-$suffix',
              userId: userId,
            ),
          );
        }

        final requestChunkSizes = <int>[];
        final firstChunkGate = Completer<void>();
        final connectivityController =
            StreamController<List<ConnectivityResult>>.broadcast();
        addTearDown(connectivityController.close);

        var newDataCallbacks = 0;
        final manager = OfflineSyncManager(
          store: store,
          connectivityStream: connectivityController.stream,
          checkConnectivityFn: () async => const [ConnectivityResult.wifi],
          refreshSessionFn: () async => true,
          syncBatchesFn: (batches) async {
            requestChunkSizes.add(batches.length);
            if (requestChunkSizes.length == 1) {
              await firstChunkGate.future;
            }
            return {
              'total': batches.length,
              'synced': batches.length,
              'duplicates': 0,
              'rejected': 0,
              'failed': 0,
              'results': batches
                  .map(
                    (b) => {
                      'client_batch_uuid': b['client_batch_uuid'],
                      'status': 'SYNCED',
                      'batch_id': 100,
                      'telemetry_record_id': 200,
                    },
                  )
                  .toList(),
            };
          },
          onSyncCompletedWithNewData: () => newDataCallbacks++,
        );
        addTearDown(manager.dispose);

        await manager.initialize(userId);
        expect(manager.state.value.pendingCount, 25);

        final firstSync = manager.syncNow(manual: true);
        await Future<void>.delayed(Duration.zero);

        // Concurrent second syncNow must be rejected by single-flight guard
        final overlappingSync = await manager.syncNow(manual: true);
        expect(overlappingSync.skippedBecauseBusy, isTrue);

        firstChunkGate.complete();
        final summary = await firstSync;

        expect(requestChunkSizes, [20, 5]);
        expect(summary.synced, 25);
        expect(summary.skippedBecauseBusy, isFalse);
        expect(newDataCallbacks, 1);
        expect(manager.state.value.pendingCount, 0);
        expect(manager.state.value.syncedCount, 25);
        expect(manager.state.value.isSyncing, isFalse);
      },
    );

    test(
      'OfflineSyncManager maps SYNCED, DUPLICATE_IGNORED, REJECTED_OWNERSHIP, FAILED accurately and retains REJECTED_OWNERSHIP items',
      () async {
        final store = OfflineLocalStore.inMemory();
        const userId = 12;

        const uuidSynced = '22222222-2222-4222-8222-000000000001';
        const uuidDuplicate = '22222222-2222-4222-8222-000000000002';
        const uuidRejected = '22222222-2222-4222-8222-000000000003';
        const uuidFailed = '22222222-2222-4222-8222-000000000004';

        await store.upsertBatch(_buildBatch(uuid: uuidSynced, userId: userId));
        await store.upsertBatch(
          _buildBatch(uuid: uuidDuplicate, userId: userId),
        );
        await store.upsertBatch(
          _buildBatch(uuid: uuidRejected, userId: userId, deviceId: 'UNBOUND'),
        );
        await store.upsertBatch(_buildBatch(uuid: uuidFailed, userId: userId));

        final connectivityController =
            StreamController<List<ConnectivityResult>>.broadcast();
        addTearDown(connectivityController.close);

        final uploadedUuidsPerCall = <List<String>>[];
        final manager = OfflineSyncManager(
          store: store,
          connectivityStream: connectivityController.stream,
          checkConnectivityFn: () async => const [ConnectivityResult.mobile],
          refreshSessionFn: () async => true,
          syncBatchesFn: (batches) async {
            uploadedUuidsPerCall.add(
              batches.map((b) => b['client_batch_uuid'] as String).toList(),
            );
            return {
              'results': [
                {
                  'client_batch_uuid': uuidSynced,
                  'status': 'SYNCED',
                  'batch_id': 501,
                  'telemetry_record_id': 901,
                },
                {
                  'client_batch_uuid': uuidDuplicate,
                  'status': 'DUPLICATE_IGNORED',
                  'batch_id': 502,
                  'telemetry_record_id': 902,
                  'message': 'Lô đo đã được đồng bộ trước đó.',
                },
                {
                  'client_batch_uuid': uuidRejected,
                  'status': 'REJECTED_OWNERSHIP',
                  'message': 'Thiết bị không thuộc quyền sở hữu của bạn.',
                },
                {
                  'client_batch_uuid': uuidFailed,
                  'status': 'FAILED',
                  'message': 'Lỗi xử lý dữ liệu tạm thời.',
                },
              ],
            };
          },
        );
        addTearDown(manager.dispose);

        await manager.initialize(userId);
        final summary = await manager.syncNow();

        expect(summary.synced, 1);
        expect(summary.duplicates, 1);
        expect(summary.rejected, 1);
        expect(summary.failed, 1);

        final queue = await store.loadQueue(userId);
        final byUuid = {for (final b in queue) b.clientBatchUuid: b};

        expect(byUuid[uuidSynced]!.status, OfflineBatchStatus.synced);
        expect(byUuid[uuidSynced]!.serverBatchId, 501);
        expect(byUuid[uuidSynced]!.serverTelemetryId, 901);
        expect(byUuid[uuidSynced]!.lastError, isNull);

        expect(byUuid[uuidDuplicate]!.status, OfflineBatchStatus.synced);
        expect(byUuid[uuidDuplicate]!.serverBatchId, 502);
        expect(byUuid[uuidDuplicate]!.serverTelemetryId, 902);
        expect(byUuid[uuidDuplicate]!.lastError, isNull);

        expect(
          byUuid[uuidRejected]!.status,
          OfflineBatchStatus.rejectedOwnership,
        );
        expect(
          byUuid[uuidRejected]!.lastError,
          'Thiết bị không thuộc quyền sở hữu của bạn.',
        );

        expect(byUuid[uuidFailed]!.status, OfflineBatchStatus.failed);
        expect(byUuid[uuidFailed]!.retryCount, 1);
        expect(byUuid[uuidFailed]!.lastError, 'Lỗi xử lý dữ liệu tạm thời.');

        expect(manager.state.value.syncedCount, 2);
        expect(manager.state.value.rejectedCount, 1);
        expect(manager.state.value.failedCount, 1);
        expect(manager.state.value.pendingCount, 0);

        // Next sync retries ONLY failed item, NEVER re-uploads rejectedOwnership or synced
        await manager.syncNow();
        expect(uploadedUuidsPerCall.last, [uuidFailed]);
      },
    );

    test(
      'OfflineSyncManager reverts SYNCING back to PENDING when upload throws SocketException',
      () async {
        final store = OfflineLocalStore.inMemory();
        const userId = 13;
        const uuid1 = '33333333-3333-4333-8333-000000000001';
        const uuid2 = '33333333-3333-4333-8333-000000000002';

        await store.upsertBatch(_buildBatch(uuid: uuid1, userId: userId));
        await store.upsertBatch(_buildBatch(uuid: uuid2, userId: userId));

        final connectivityController =
            StreamController<List<ConnectivityResult>>.broadcast();
        addTearDown(connectivityController.close);

        var sawSyncingStatusDuringUpload = false;
        final manager = OfflineSyncManager(
          store: store,
          connectivityStream: connectivityController.stream,
          checkConnectivityFn: () async => const [ConnectivityResult.wifi],
          refreshSessionFn: () async => true,
          syncBatchesFn: (batches) async {
            final inFlight = await store.loadQueue(userId);
            sawSyncingStatusDuringUpload = inFlight.every(
              (b) => b.status == OfflineBatchStatus.syncing,
            );
            throw const SocketException('Failed host lookup: smartsoil.duckdns.org');
          },
        );
        addTearDown(manager.dispose);

        await manager.initialize(userId);
        final summary = await manager.syncNow();

        expect(sawSyncingStatusDuringUpload, isTrue);
        expect(summary.skippedBecauseOffline, isTrue);
        expect(manager.state.value.isOnline, isFalse);
        expect(manager.state.value.isSyncing, isFalse);
        expect(manager.state.value.pendingCount, 2);

        final queueAfter = await store.loadQueue(userId);
        expect(
          queueAfter.every((b) => b.status == OfflineBatchStatus.pending),
          isTrue,
        );
      },
    );

    test(
      'OfflineSyncManager refreshes session and auto-syncs when transitioning from offline to online',
      () async {
        final store = OfflineLocalStore.inMemory();
        const userId = 14;
        const uuid = '44444444-4444-4444-8444-000000000001';

        await store.upsertBatch(
          _buildBatch(
            uuid: uuid,
            userId: userId,
            status: OfflineBatchStatus.syncing, // simulates crash mid-sync
          ),
        );

        final connectivityController =
            StreamController<List<ConnectivityResult>>.broadcast();
        addTearDown(connectivityController.close);

        var refreshCalls = 0;
        final syncDone = Completer<void>();

        final manager = OfflineSyncManager(
          store: store,
          connectivityStream: connectivityController.stream,
          checkConnectivityFn: () async => const [ConnectivityResult.none],
          refreshSessionFn: () async {
            refreshCalls++;
            return true;
          },
          syncBatchesFn: (batches) async {
            return {
              'results': batches
                  .map(
                    (b) => {
                      'client_batch_uuid': b['client_batch_uuid'],
                      'status': 'SYNCED',
                      'batch_id': 77,
                      'telemetry_record_id': 88,
                    },
                  )
                  .toList(),
            };
          },
          onSyncCompletedWithNewData: () {
            if (!syncDone.isCompleted) syncDone.complete();
          },
        );
        addTearDown(manager.dispose);

        await manager.initialize(userId);
        // Stuck SYNCING was reset to PENDING on initialize
        final afterInit = await store.loadQueue(userId);
        expect(afterInit.single.status, OfflineBatchStatus.pending);
        expect(manager.state.value.isOnline, isFalse);

        // Transition offline -> online triggers refreshSessionFn then syncNow
        connectivityController.add(const [ConnectivityResult.wifi]);
        await syncDone.future.timeout(const Duration(seconds: 3));

        expect(refreshCalls, 1);
        expect(manager.state.value.isOnline, isTrue);
        expect(manager.state.value.pendingCount, 0);
        expect(manager.state.value.syncedCount, 1);
      },
    );
  });
}
