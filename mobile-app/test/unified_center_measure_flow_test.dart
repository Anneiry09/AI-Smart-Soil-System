import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/services/ble_soil_service.dart';
import 'package:smart_soil_app/services/gps_session_collector.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/widgets/active_measure_mini_bar.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';
import 'package:smart_soil_app/widgets/offline_ble_sheet.dart';
import 'package:smart_soil_app/widgets/unified_measure_dock.dart';

class _IdleBleTransport implements BleTransport {
  final StreamController<List<int>> _notifyCtrl =
      StreamController<List<int>>.broadcast();
  final StreamController<bool> _connCtrl = StreamController<bool>.broadcast();
  int scanStarts = 0;

  @override
  Future<bool> isSupported() async => true;

  @override
  Future<bool> isBluetoothOn() async => true;

  @override
  Stream<List<BleRawScanResult>> startScan({
    required String serviceUuid,
    required Duration timeout,
  }) {
    scanStarts++;
    return const Stream.empty();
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
  }) async {}

  @override
  Stream<List<int>> get notifications => _notifyCtrl.stream;

  @override
  Stream<bool> get connectionState => _connCtrl.stream;

  @override
  Future<void> writeCommand(List<int> bytes) async {}

  @override
  Future<void> disconnect() async {}

  @override
  void dispose() {
    _notifyCtrl.close();
    _connCtrl.close();
  }
}

class _NoGpsCollector extends GpsSessionCollector {
  @override
  Future<GpsPreflightResult> checkGpsCapability({
    bool requestPermission = true,
  }) async =>
      const GpsPreflightResult(
        hasPreciseGps: false,
        isReducedAccuracy: false,
      );

  @override
  Future<void> stop() async {}
}

void main() {
  setUp(() {
    ApiService.configureAuth(storage: AuthStorage.inMemory());
    AppToast.resetForTest();
  });

  tearDown(() {
    ApiService.clientOverride = null;
    AppToast.resetForTest();
  });

  const testUser = AuthUser(
    id: 7,
    email: 'farmer@smartsoil.vn',
    fullName: 'Nông dân B',
    role: 'USER',
    isActive: true,
  );

  OwnedDevice makeDevice({required bool isOnline}) => OwnedDevice(
        id: 1,
        deviceId: 'ESP32_SOIL_01',
        name: 'Máy đo vườn 1',
        isActive: true,
        isOnline: isOnline,
        isMeasuring: false,
      );

  testWidgets('AppShellScreen renders 4 tabs around center FAB cleanly on 360x640', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: testUser,
          initialOwnedDevices: [makeDevice(isOnline: true)],
          initialZones: const [
            FarmZoneItem(
              id: 1,
              farmId: 1,
              farmName: 'Vườn chính',
              name: 'Lô A',
              cropType: 'durian',
            ),
          ],
          initialControl: DeviceControlState.fromJson({
            'device_id': 'ESP32_SOIL_01',
            'is_measuring': false,
            'mode': 'OFF',
            'is_online': true,
          }),
          gpsCollector: _NoGpsCollector(),
          offlineStore: OfflineLocalStore(
            directoryProvider: () async => Directory.systemTemp,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byType(UnifiedBottomBar), findsOneWidget);
    expect(find.byKey(const Key('center-measure-fab')), findsOneWidget);
    expect(find.text('Tổng quan'), findsOneWidget);
    expect(find.text('Thiết bị'), findsOneWidget);
    expect(find.text('Bản đồ'), findsOneWidget);
    expect(find.text('Lịch sử'), findsOneWidget);
    expect(find.text('Đo'), findsOneWidget);
    expect(tester.takeException(), isNull);

    // Switch through all tabs — center FAB stays visible everywhere
    for (int idx = 1; idx <= 3; idx++) {
      await tester.tap(find.byKey(Key('nav-tab-$idx')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('center-measure-fab')), findsOneWidget);
      expect(tester.takeException(), isNull);
    }
  });

  testWidgets('Phone online + ESP32 offline routes center button tap to OfflineBleMeasureSheet', (tester) async {
    int controlApiCalls = 0;
    ApiService.clientOverride = MockClient((req) async {
      if (req.url.path.contains('/control')) controlApiCalls++;
      return http.Response('{}', 200);
    });

    final transport = _IdleBleTransport();
    final ble = BleSoilService(transport: transport);
    addTearDown(ble.dispose);

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: testUser,
          initialOwnedDevices: [makeDevice(isOnline: false)],
          initialZones: const [
            FarmZoneItem(
              id: 1,
              farmId: 1,
              farmName: 'Vườn chính',
              name: 'Lô A',
              cropType: 'durian',
            ),
          ],
          initialControl: DeviceControlState.fromJson({
            'device_id': 'ESP32_SOIL_01',
            'is_measuring': false,
            'mode': 'OFF',
            'is_online': false,
          }),
          bleService: ble,
          gpsCollector: _NoGpsCollector(),
          offlineStore: OfflineLocalStore(
            directoryProvider: () async => Directory.systemTemp,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Đo BLE'), findsOneWidget);

    await tester.tap(find.byKey(const Key('center-measure-fab')));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 350));

    expect(find.byType(OfflineBleMeasureSheet), findsOneWidget);
    expect(controlApiCalls, 0);
  });

  testWidgets('Online + ESP32 online: 1-tap center measure fires start_batch once and displays global ActiveMeasureMiniBar across tabs', (tester) async {
    final controlActions = <String>[];
    ApiService.clientOverride = MockClient((req) async {
      if (req.method == 'POST' && req.url.path.endsWith('/control')) {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        controlActions.add(body['action'].toString());
        return http.Response(
          jsonEncode({
            'device_id': 'ESP32_SOIL_01',
            'is_measuring': true,
            'mode': 'SINGLE_BATCH',
            'is_online': true,
            'control_epoch': 5,
            'active_batch_id': 99,
            'collected_in_batch': 2,
            'target_sample_count': 10,
            'batch_size': 10,
            'sample_interval_ms': 5000,
          }),
          200,
        );
      }
      return http.Response('{}', 200);
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: testUser,
          initialOwnedDevices: [makeDevice(isOnline: true)],
          initialZones: const [
            FarmZoneItem(
              id: 1,
              farmId: 1,
              farmName: 'Vườn chính',
              name: 'Lô A',
              cropType: 'durian',
            ),
          ],
          initialControl: DeviceControlState.fromJson({
            'device_id': 'ESP32_SOIL_01',
            'is_measuring': false,
            'mode': 'OFF',
            'is_online': true,
          }),
          gpsCollector: _NoGpsCollector(),
          offlineStore: OfflineLocalStore(
            directoryProvider: () async => Directory.systemTemp,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Rapid double-tap must fire start_batch only once
    await tester.tap(find.byKey(const Key('center-measure-fab')));
    await tester.tap(find.byKey(const Key('center-measure-fab')));
    await tester.pumpAndSettle();
    addTearDown(AppToast.resetForTest);

    expect(controlActions, ['start_batch']);
    expect(find.byType(ActiveMeasureMiniBar), findsOneWidget);
    expect(find.text('Đang đo'), findsOneWidget);

    // Mini-bar persists when switching to Lịch sử tab
    await tester.tap(find.byKey(const Key('nav-tab-3')));
    await tester.pumpAndSettle();
    expect(find.byType(ActiveMeasureMiniBar), findsOneWidget);
    AppToast.resetForTest();
  });

  testWidgets('Tapping center FAB while measuring online opens stop confirmation dialog before sending stop', (tester) async {
    final controlActions = <String>[];
    ApiService.clientOverride = MockClient((req) async {
      if (req.method == 'POST' && req.url.path.endsWith('/control')) {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        controlActions.add(body['action'].toString());
        return http.Response(
          jsonEncode({
            'device_id': 'ESP32_SOIL_01',
            'is_measuring': false,
            'mode': 'OFF',
            'is_online': true,
          }),
          200,
        );
      }
      return http.Response('{}', 200);
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: testUser,
          initialOwnedDevices: [makeDevice(isOnline: true)],
          initialZones: const [
            FarmZoneItem(
              id: 1,
              farmId: 1,
              farmName: 'Vườn chính',
              name: 'Lô A',
              cropType: 'durian',
            ),
          ],
          initialControl: DeviceControlState.fromJson({
            'device_id': 'ESP32_SOIL_01',
            'is_measuring': true,
            'mode': 'SINGLE_BATCH',
            'is_online': true,
            'collected_in_batch': 5,
            'target_sample_count': 10,
            'batch_size': 10,
          }),
          gpsCollector: _NoGpsCollector(),
          offlineStore: OfflineLocalStore(
            directoryProvider: () async => Directory.systemTemp,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // First tap -> dialog appears; choosing "Tiếp tục đo" must NOT send stop
    await tester.tap(find.byKey(const Key('center-measure-fab')));
    await tester.pumpAndSettle();
    expect(find.text('Dừng đo đất?'), findsOneWidget);
    await tester.tap(find.text('Tiếp tục đo'));
    await tester.pumpAndSettle();
    expect(controlActions, isEmpty);

    // Wait past debounce cooldown, tap again -> confirm "Dừng đo"
    await tester.pump(const Duration(milliseconds: 600));
    await tester.tap(find.byKey(const Key('center-measure-fab')));
    await tester.pumpAndSettle();
    await tester.tap(
      find.descendant(
        of: find.byType(AlertDialog),
        matching: find.text('Dừng đo'),
      ),
    );
    await tester.pumpAndSettle();
    expect(controlActions, ['stop']);
  });

  testWidgets('Unbound user sees Ghép máy on center button', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: testUser,
          initialOwnedDevices: const [],
          gpsCollector: _NoGpsCollector(),
          offlineStore: OfflineLocalStore(
            directoryProvider: () async => Directory.systemTemp,
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Ghép máy'), findsOneWidget);
    expect(find.byIcon(Icons.qr_code_scanner_rounded), findsWidgets);
  });
}
