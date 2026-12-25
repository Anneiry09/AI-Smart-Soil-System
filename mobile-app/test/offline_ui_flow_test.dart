import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:connectivity_plus/connectivity_plus.dart';
import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:latlong2/latlong.dart';
import 'package:smart_soil_app/main.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/offline_models.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/screens/overview_tab.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/services/ble_soil_service.dart';
import 'package:smart_soil_app/services/gps_session_collector.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/services/offline_sync_manager.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/farmer_labels.dart';
import 'package:smart_soil_app/utils/offline_soil_preview.dart';
import 'package:smart_soil_app/widgets/offline_ble_sheet.dart';
import 'package:smart_soil_app/widgets/offline_queue_sheet.dart';
import 'package:smart_soil_app/widgets/pin_confirmation_sheet.dart';

class _FakeBleTransport implements BleTransport {
  bool bluetoothOn;
  final List<List<int>> writtenCommands = [];
  String? lastConnectedRemoteId;

  final StreamController<List<BleRawScanResult>> scanController =
      StreamController<List<BleRawScanResult>>.broadcast();
  final StreamController<List<int>> notificationController =
      StreamController<List<int>>.broadcast();
  final StreamController<bool> connectionController =
      StreamController<bool>.broadcast();

  _FakeBleTransport({this.bluetoothOn = true});

  @override
  Future<bool> isSupported() async => true;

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

class _FakeGpsSessionCollector extends GpsSessionCollector {
  bool started = false;
  int stopCount = 0;
  FilteredGpsEstimate? fakeEstimate;

  @override
  bool get isRunning => started;

  @override
  FilteredGpsEstimate? get latestEstimate => fakeEstimate;

  @override
  Future<bool> start({
    bool requestPermission = true,
    void Function(GpsCollectorSnapshot)? onUpdate,
  }) async {
    started = true;
    final est = fakeEstimate;
    onUpdate?.call(
      GpsCollectorSnapshot(
        estimate: est,
        totalSamples: est?.sampleCount ?? 0,
        highPrecisionCount: est?.highPrecisionCount ?? 0,
        latestAccuracyM: est?.accuracyM,
        isRunning: true,
      ),
    );
    return true;
  }

  @override
  Future<void> stop() async {
    started = false;
    stopCount++;
  }

  @override
  void dispose() {
    started = false;
  }
}

OfflineBatchRecord _sampleBatch({
  required String uuid,
  required OfflineBatchStatus status,
  int userId = 42,
  String deviceId = 'ESP32_SOIL_01',
  String? lastError,
  String? pointLabel,
}) {
  final now = DateTime.utc(2026, 12, 20, 8, 30, 0);
  return OfflineBatchRecord(
    clientBatchUuid: uuid,
    userId: userId,
    deviceId: deviceId,
    farmId: 1,
    zoneId: 10,
    measuredAtUtc: now,
    lat: 10.7769,
    lon: 106.7009,
    accuracyM: 6.2,
    coordSource: 'gps_filtered',
    pointLabel: pointLabel ?? 'Gốc sầu riêng 1',
    environmentLabel: 'Đất trồng thực tế',
    rawSamples: List.generate(
      6,
      (i) => OfflineRawSample(
        moisture: 54.0 + i * 0.2,
        temperature: 27.5,
        ec: 720.0,
        ph: 6.3,
        nitrogen: 45.0,
        phosphorus: 28.0,
        potassium: 95.0,
        capturedAtUtc: now.add(Duration(seconds: i * 5)),
      ),
    ),
    calibratedPreview: const {
      'moisture': 54.5,
      'temperature': 27.5,
      'ec': 720.0,
      'ph': 6.3,
      'nitrogen': 45.0,
      'phosphorus': 28.0,
      'potassium': 95.0,
    },
    status: status,
    lastError: lastError,
    createdAtUtc: now,
    updatedAtUtc: now,
  );
}

void main() {
  tearDown(() {
    ApiService.clientOverride = null;
  });

  testWidgets(
    'AppShellScreen enters Offline Mode banner instead of logging out when API throws SocketException and hydrates cached ownedDevices & zones',
    (tester) async {
      tester.view.physicalSize = const Size(412, 915);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      const user = AuthUser(
        id: 42,
        email: 'farmer@example.com',
        fullName: 'Nông dân An',
        role: 'USER',
        isActive: true,
      );

      final storage = AuthStorage.inMemory();
      await storage.saveTokens(
        accessToken: 'access-token-offline',
        refreshToken: 'refresh-token-offline',
      );
      await storage.saveUser(user);

      var logoutCalled = false;
      ApiService.configureAuth(
        storage: storage,
        onUnauthorized: () => logoutCalled = true,
      );
      ApiService.clientOverride = MockClient((request) async {
        throw const SocketException('Failed host lookup: smartsoil.duckdns.org');
      });

      final offlineStore = OfflineLocalStore.inMemory();
      await offlineStore.saveCache(
        OfflineUserCache(
          userId: user.id,
          ownedDevices: const [
            OwnedDevice(
              id: 1,
              deviceId: 'ESP32_SOIL_01',
              name: 'Máy đo Sầu Riêng A',
              isMeasuring: false,
              isActive: true,
              isOnline: false,
              calibrationConfig: {'ph_offset': 0.2},
            ),
          ],
          zones: const [
            FarmZoneItem(
              id: 10,
              farmId: 1,
              farmName: 'Vườn Đắk Lắk',
              name: 'Lô Sầu Riêng Bắc',
            ),
          ],
          cachedAtUtc: DateTime.utc(2026, 12, 20, 8, 0, 0),
        ),
      );

      final connectivityController =
          StreamController<List<ConnectivityResult>>.broadcast();
      addTearDown(connectivityController.close);
      final syncManager = OfflineSyncManager(
        store: offlineStore,
        connectivityStream: connectivityController.stream,
        checkConnectivityFn: () async => [ConnectivityResult.none],
      );
      addTearDown(syncManager.dispose);

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: AppShellScreen(
            enableAutoFetch: true,
            currentUser: user,
            onLogout: () => logoutCalled = true,
            offlineStore: offlineStore,
            syncManager: syncManager,
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(logoutCalled, isFalse);
      expect(find.text('Chế độ Ngoại tuyến (Offline)'), findsOneWidget);

      await tester.tap(find.text('Thiết bị'));
      await tester.pumpAndSettle();

      expect(find.textContaining('Máy đo Sầu Riêng A'), findsOneWidget);
      expect(find.textContaining('Lô Sầu Riêng Bắc'), findsWidgets);
      expect(find.text('Đo BLE'), findsOneWidget);
    },
  );

  testWidgets(
    'OfflineBleMeasureSheet shows clear Vietnamese notice when Bluetooth is off and refuses to enqueue when BLE disconnects below minRequiredSamples (e.g. 4/10 samples)',
    (tester) async {
      tester.view.physicalSize = const Size(412, 915);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final transport = _FakeBleTransport(bluetoothOn: false);
      final bleService = BleSoilService(transport: transport);
      addTearDown(bleService.dispose);

      final gpsCollector = _FakeGpsSessionCollector()
        ..fakeEstimate = const FilteredGpsEstimate(
          lat: 10.7769,
          lon: 106.7009,
          accuracyM: 5.5,
          sampleCount: 10,
          highPrecisionCount: 10,
          lowConfidence: false,
        );
      final store = OfflineLocalStore.inMemory();

      const ownedDevices = [
        OwnedDevice(
          id: 1,
          deviceId: 'ESP32_SOIL_01',
          name: 'Máy đo vườn 1',
          isMeasuring: false,
          isActive: true,
          isOnline: false,
          calibrationConfig: {'moisture_offset': 2.0, 'ph_offset': 0.1},
        ),
      ];
      const zones = [
        FarmZoneItem(
          id: 10,
          farmId: 1,
          farmName: 'Vườn chính',
          name: 'Lô A',
        ),
      ];

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: OfflineBleMeasureSheet(
              userId: 42,
              ownedDevices: ownedDevices,
              zones: zones,
              initialZoneId: 10,
              store: store,
              bleService: bleService,
              gpsCollector: gpsCollector,
              pinConfirmOverride: ({
                required String title,
                double? initialLat,
                double? initialLon,
                double? initialAccuracyM,
                String? initialCoordSource,
                String? initialPointLabel,
                required List<List<LatLng>> cachedZonePolygons,
              }) async {
                return const OfflinePinResult(
                  lat: 10.7769,
                  lon: 106.7009,
                  accuracyM: 5.5,
                  coordSource: 'gps_filtered',
                  pointLabel: 'Gốc cà phê 4',
                );
              },
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // 1. Bluetooth tắt -> cảnh báo tiếng Việt rõ ràng + nút Thử lại
      expect(
        find.text(
          'Bluetooth đang tắt. Vui lòng bật Bluetooth trên điện thoại để kết nối máy đo.',
        ),
        findsOneWidget,
      );
      expect(find.text('Thử lại'), findsOneWidget);

      // 2. Bật Bluetooth và nhấn Thử lại -> quét chỉ thấy máy thuộc sở hữu
      transport.bluetoothOn = true;
      await tester.tap(find.text('Thử lại'));
      await tester.pump();

      transport.scanController.add([
        const BleRawScanResult(
          advertisedName: 'SmartSoil_ESP32_SOIL_01',
          remoteId: 'AA:BB:CC:DD:EE:01',
          rssi: -54,
        ),
        const BleRawScanResult(
          advertisedName: 'SmartSoil_STRANGER_99',
          remoteId: 'AA:BB:CC:DD:EE:99',
          rssi: -40,
        ),
      ]);
      await tester.pump();
      await tester.pump();

      expect(find.textContaining('SmartSoil_ESP32_SOIL_01'), findsOneWidget);
      expect(find.textContaining('STRANGER_99'), findsNothing);

      Future<void> flushStreams() async {
        for (var i = 0; i < 3; i++) {
          await tester.runAsync(() => Future<void>.delayed(Duration.zero));
          await tester.pump();
        }
      }

      // Kết nối máy sở hữu
      await tester.tap(find.text('Kết nối'));
      await flushStreams();
      await tester.pumpAndSettle();

      // Bắt đầu đo 10 mẫu qua BLE
      await tester.tap(find.text('Đo 1 điểm (Offline BLE)'));
      await flushStreams();

      // Nhận 4 mẫu (< 6 mẫu tối thiểu) rồi rớt kết nối BLE
      for (var seq = 1; seq <= 4; seq++) {
        transport.pushJsonNotification({
          't': 'sample',
          'seq': seq,
          'total': 10,
          'm': 50.0 + seq,
          'tc': 27.0,
          'ec': 680.0,
          'ph': 6.4,
          'n': 40.0,
          'p': 20.0,
          'k': 80.0,
        });
      }
      await flushStreams();
      expect(find.textContaining('4/10'), findsOneWidget);

      transport.connectionController.add(false);
      await flushStreams();
      await flushStreams();

      // Disconnect guard: KHÔNG lưu vào OfflineLocalStore, dừng GPS và báo lỗi rõ ràng
      final queuedAfterDrop = await store.loadQueue(42);
      expect(queuedAfterDrop, isEmpty);
      expect(gpsCollector.stopCount, greaterThanOrEqualTo(1));
      expect(find.textContaining('4/10'), findsOneWidget);
      expect(find.textContaining('6 mẫu'), findsOneWidget);

      // 3. Kết nối lại và đo đủ 6 mẫu + done -> lưu thành công và hiện preview
      transport.scanController.add([
        const BleRawScanResult(
          advertisedName: 'SmartSoil_ESP32_SOIL_01',
          remoteId: 'AA:BB:CC:DD:EE:01',
          rssi: -52,
        ),
      ]);
      await flushStreams();
      await tester.tap(find.text('Kết nối'));
      await flushStreams();
      await tester.pumpAndSettle();

      await tester.tap(find.text('Đo 1 điểm (Offline BLE)'));
      await flushStreams();

      for (var seq = 1; seq <= 6; seq++) {
        transport.pushJsonNotification({
          't': 'sample',
          'seq': seq,
          'total': 10,
          'm': 50.0,
          'tc': 27.5,
          'ec': 700.0,
          'ph': 6.2,
          'n': 42.0,
          'p': 25.0,
          'k': 90.0,
        });
      }
      transport.pushJsonNotification({'t': 'done', 'sent': 6, 'total': 10});
      await flushStreams();
      await tester.pumpAndSettle();

      final queuedAfterComplete = await store.loadQueue(42);
      expect(queuedAfterComplete.length, 1);
      expect(queuedAfterComplete.first.status, OfflineBatchStatus.pending);
      expect(queuedAfterComplete.first.calibratedPreview['moisture'], 52.0);
      expect(queuedAfterComplete.first.calibratedPreview['ph'], 6.3);
      expect(find.text(kOfflineAgronomicDisclaimer), findsOneWidget);
    },
  );

  testWidgets(
    'OfflineQueueSheet displays PENDING, SYNCED, and REJECTED_OWNERSHIP items with warning text and triggers syncNow on button tap',
    (tester) async {
      tester.view.physicalSize = const Size(412, 915);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final store = OfflineLocalStore.inMemory();
      await store.upsertBatch(
        _sampleBatch(
          uuid: '11111111-1111-4111-8111-111111111111',
          status: OfflineBatchStatus.pending,
          pointLabel: 'Điểm chờ đồng bộ',
        ),
      );
      await store.upsertBatch(
        _sampleBatch(
          uuid: '22222222-2222-4222-8222-222222222222',
          status: OfflineBatchStatus.synced,
          pointLabel: 'Điểm đã đồng bộ',
        ),
      );
      await store.upsertBatch(
        _sampleBatch(
          uuid: '33333333-3333-4333-8333-333333333333',
          status: OfflineBatchStatus.rejectedOwnership,
          pointLabel: 'Điểm bị từ chối',
          lastError: 'Thiết bị ESP32_SOIL_01 đã chuyển sang chủ sở hữu khác.',
        ),
      );

      final syncedUuids = <String>[];
      final connController =
          StreamController<List<ConnectivityResult>>.broadcast();
      addTearDown(connController.close);

      final syncManager = OfflineSyncManager(
        store: store,
        connectivityStream: connController.stream,
        checkConnectivityFn: () async => [ConnectivityResult.wifi],
        syncBatchesFn: (batches) async {
          for (final b in batches) {
            syncedUuids.add(b['client_batch_uuid'].toString());
          }
          return {
            'results': batches
                .map(
                  (b) => {
                    'client_batch_uuid': b['client_batch_uuid'],
                    'status': 'SYNCED',
                    'batch_id': 901,
                    'telemetry_record_id': 5001,
                  },
                )
                .toList(),
          };
        },
      );
      addTearDown(syncManager.dispose);
      await syncManager.initialize(42);

      var queueChangedCalls = 0;
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: OfflineQueueSheet(
              userId: 42,
              store: store,
              syncManager: syncManager,
              onQueueChanged: () => queueChangedCalls++,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Chờ đồng bộ'), findsOneWidget);
      expect(find.text('Đã đồng bộ'), findsOneWidget);
      expect(find.text('Bị từ chối sở hữu'), findsOneWidget);
      expect(
        find.text('Thiết bị ESP32_SOIL_01 đã chuyển sang chủ sở hữu khác.'),
        findsOneWidget,
      );

      await tester.tap(find.text('Đồng bộ ngay'));
      await tester.pumpAndSettle();

      expect(syncedUuids, ['11111111-1111-4111-8111-111111111111']);
      expect(queueChangedCalls, greaterThanOrEqualTo(1));
      expect(find.text('Chờ đồng bộ'), findsNothing);
      expect(find.text('Đã đồng bộ'), findsNWidgets(2));
    },
  );

  testWidgets(
    'showOfflinePinConfirmationSheet returns local OfflinePinResult with cached zone polygon without hitting network',
    (tester) async {
      tester.view.physicalSize = const Size(412, 915);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      var networkRequests = 0;
      ApiService.clientOverride = MockClient((request) async {
        networkRequests++;
        return http.Response('{"detail":"should not call network"}', 500);
      });

      final zonePolygon = <LatLng>[
        const LatLng(10.7765, 106.7005),
        const LatLng(10.7775, 106.7005),
        const LatLng(10.7775, 106.7015),
        const LatLng(10.7765, 106.7015),
      ];

      OfflinePinResult? pinResult;
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => Center(
                child: ElevatedButton(
                  onPressed: () async {
                    pinResult = await showOfflinePinConfirmationSheet(
                      ctx,
                      initialLat: 10.7770,
                      initialLon: 106.7010,
                      initialAccuracyM: 6.5,
                      initialCoordSource: 'gps_filtered',
                      cachedZonePolygons: [zonePolygon],
                    );
                  },
                  child: const Text('Mở ghim ngoại tuyến'),
                ),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Mở ghim ngoại tuyến'));
      await tester.pumpAndSettle();

      expect(find.byType(PolygonLayer), findsOneWidget);
      expect(find.byType(TileLayer), findsNothing);

      final toggleNoteBtn = find.byKey(const Key('pin-toggle-note-btn'));
      await tester.ensureVisible(toggleNoteBtn);
      await tester.tap(toggleNoteBtn);
      await tester.pumpAndSettle();

      await tester.enterText(find.byType(TextField), 'Gốc sầu riêng số 7');
      await tester.tap(find.text(FarmerLabels.pinConfirmCta));
      await tester.pumpAndSettle();

      expect(networkRequests, 0);
      expect(pinResult, isNotNull);
      expect(pinResult!.lat, closeTo(10.7770, 1e-4));
      expect(pinResult!.lon, closeTo(106.7010, 1e-4));
      expect(pinResult!.accuracyM, closeTo(6.5, 1e-4));
      expect(pinResult!.coordSource, 'gps_filtered');
      expect(pinResult!.pointLabel, 'Gốc sầu riêng số 7');
    },
  );

  testWidgets(
    'SmartSoilApp stays logged in offline with refresh token only and OverviewTab renders local offline preview card',
    (tester) async {
      const user = AuthUser(
        id: 42,
        email: 'farmer@example.com',
        fullName: 'Nông dân An',
        role: 'USER',
        isActive: true,
      );
      final storage = AuthStorage.inMemory();
      await storage.saveTokens(
        accessToken: '',
        refreshToken: 'valid-offline-refresh-token',
      );
      await storage.saveUser(user);

      ApiService.clientOverride = MockClient((request) async {
        throw const SocketException('Network is unreachable');
      });

      await tester.pumpWidget(
        SmartSoilApp(authStorage: storage, enableAutoFetch: false),
      );
      await tester.pumpAndSettle();

      expect(find.byType(AppShellScreen), findsOneWidget);

      final pendingBatch = _sampleBatch(
        uuid: '44444444-4444-4444-8444-444444444444',
        status: OfflineBatchStatus.pending,
      );
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: OverviewTab(
              latestData: null,
              aiRecommendation: null,
              isLoading: false,
              errorMessage: null,
              isAutoRefresh: false,
              latestOfflineBatch: pendingBatch,
              isOfflineMode: true,
              completedActionKeys: const {},
              onToggleActionStep: (_) {},
              onRefresh: () async {},
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Kết quả đo ngoại tuyến gần nhất'), findsOneWidget);
      expect(find.text('Chờ đồng bộ'), findsOneWidget);
      expect(find.text(kOfflineAgronomicDisclaimer), findsOneWidget);
      expect(find.text('54.5%'), findsOneWidget);
      expect(find.text('6.30'), findsOneWidget);
    },
  );
}
