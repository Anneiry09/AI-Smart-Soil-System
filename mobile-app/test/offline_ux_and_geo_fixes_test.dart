import 'dart:async';
import 'dart:io';
import 'dart:typed_data';

import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:latlong2/latlong.dart';

import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/offline_models.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/screens/control_tab.dart';
import 'package:smart_soil_app/screens/history_tab.dart';
import 'package:smart_soil_app/screens/soil_map_screen.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/ble_soil_service.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/services/offline_tile_cache.dart';
import 'package:smart_soil_app/utils/offline_geo_utils.dart';
import 'package:smart_soil_app/widgets/offline_ble_sheet.dart';

class _FakeConnectedBleTransport implements BleTransport {
  final StreamController<List<int>> _notifyCtrl =
      StreamController<List<int>>.broadcast();
  final StreamController<bool> _connCtrl = StreamController<bool>.broadcast();
  int scanCalls = 0;
  int disconnectCalls = 0;

  @override
  Future<bool> isSupported() async => true;

  @override
  Future<bool> isBluetoothOn() async => true;

  @override
  Stream<List<BleRawScanResult>> startScan({
    required String serviceUuid,
    required Duration timeout,
  }) {
    scanCalls++;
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
  }) async {
    _connCtrl.add(true);
  }

  @override
  Stream<List<int>> get notifications => _notifyCtrl.stream;

  @override
  Stream<bool> get connectionState => _connCtrl.stream;

  @override
  Future<void> writeCommand(List<int> bytes) async {}

  @override
  Future<void> disconnect() async {
    disconnectCalls++;
    _connCtrl.add(false);
  }

  @override
  void dispose() {
    _notifyCtrl.close();
    _connCtrl.close();
  }
}

OfflineBatchRecord _pendingBatch(String uuid, double lat, double lon) {
  final now = DateTime.now().toUtc();
  return OfflineBatchRecord(
    clientBatchUuid: uuid,
    userId: 1,
    deviceId: 'ESP32_SOIL_01',
    zoneId: 1,
    measuredAtUtc: now,
    lat: lat,
    lon: lon,
    accuracyM: 6.0,
    coordSource: 'gps_filtered',
    pointLabel: 'Điểm $uuid',
    rawSamples: [
      OfflineRawSample(
        moisture: 55.0,
        temperature: 28.0,
        ec: 600.0,
        ph: 6.5,
        capturedAtUtc: now,
      ),
    ],
    calibratedPreview: const {
      'moisture': 55.0,
      'temperature': 28.0,
      'ec': 600.0,
      'ph': 6.5,
    },
    status: OfflineBatchStatus.pending,
    createdAtUtc: now,
    updatedAtUtc: now,
  );
}

void main() {
  group('Offline Geo Utils (Convex Hull + Area + Scale Bar)', () {
    test('computes convex hull polygon and realistic area in m² for 4 points', () {
      // ~10m x 10m square around 10.823, 106.629
      const pts = [
        LatLng(10.82300, 106.62900),
        LatLng(10.82300, 106.6290915),
        LatLng(10.82309, 106.6290915),
        LatLng(10.82309, 106.62900),
        LatLng(10.823045, 106.629045), // interior point must not break hull
      ];

      final hull = computeOfflineSurveyHull(pts);
      expect(hull.hasPolygon, isTrue);
      expect(hull.polygonRing.length, 4);
      expect(hull.areaM2, greaterThan(90.0));
      expect(hull.areaM2, lessThan(110.0));
      expect(hull.pointCount, 5);
    });

    test('returns connecting polyline for 2 points and collinear points', () {
      final line2 = computeOfflineSurveyHull(const [
        LatLng(10.8230, 106.6290),
        LatLng(10.8231, 106.6290),
      ]);
      expect(line2.hasPolygon, isFalse);
      expect(line2.hasPolyline, isTrue);
      expect(line2.distanceM, greaterThan(9.0));
      expect(line2.areaM2, 0.0);

      final collinear = computeOfflineSurveyHull(const [
        LatLng(10.8230, 106.6290),
        LatLng(10.8231, 106.6290),
        LatLng(10.8232, 106.6290),
      ]);
      expect(collinear.hasPolygon, isFalse);
      expect(collinear.hasPolyline, isTrue);
      expect(collinear.distanceM, greaterThan(20.0));
    });

    test('computes clean meter scale bar at zoom 19', () {
      final spec = computeMapScaleBar(latitude: 10.823, zoom: 19.0);
      expect(spec.barWidthPx, inInclusiveRange(28.0, 96.0));
      expect(spec.label, endsWith('m'));
      expect(spec.meters, greaterThanOrEqualTo(5.0));
    });
  });

  group('OfflineTileCache & OfflineAwareTileProvider', () {
    test('precaches region, serves cached FileImage offline, and clears cleanly', () async {
      final tempDir = await Directory.systemTemp.createTemp('soil_tiles_test_');
      addTearDown(() async {
        if (await tempDir.exists()) {
          await tempDir.delete(recursive: true);
        }
      });

      int networkHits = 0;
      final mockHttp = MockClient((req) async {
        networkHits++;
        return http.Response.bytes(TileProvider.transparentImage, 200);
      });

      final cache = OfflineTileCache(
        rootDirOverride: tempDir,
        httpClient: mockHttp,
      );

      final firstRun = await cache.precacheRegion(
        center: const LatLng(10.8231, 106.6297),
        radiusMeters: 120.0,
        minZoom: 16,
        maxZoom: 16,
      );
      expect(firstRun.totalTiles, greaterThan(0));
      expect(firstRun.downloaded, firstRun.totalTiles);
      expect(firstRun.failed, 0);
      expect(networkHits, firstRun.totalTiles);

      // Second run should hit 100% disk cache with 0 extra network requests
      final secondRun = await cache.precacheRegion(
        center: const LatLng(10.8231, 106.6297),
        radiusMeters: 120.0,
        minZoom: 16,
        maxZoom: 16,
      );
      expect(secondRun.downloaded, 0);
      expect(secondRun.alreadyCached, firstRun.totalTiles);
      expect(networkHits, firstRun.totalTiles);

      final stats = await cache.getStats();
      expect(stats.tileCount, firstRun.totalTiles);
      expect(stats.totalBytes, greaterThan(0));

      // OfflineAwareTileProvider(offlineOnly: true) returns FileImage for cached tile
      final provider = OfflineAwareTileProvider(
        cache: cache,
        layerId: OfflineTileCache.esriSatelliteLayerId,
        offlineOnly: true,
        httpClient: mockHttp,
      );
      final (cx, cy) = OfflineTileCache.latLonToTile(10.8231, 106.6297, 16);
      final layerOpts = TileLayer(urlTemplate: OfflineTileCache.esriSatelliteTemplate);
      final cachedImg = provider.getImage(TileCoordinates(cx, cy, 16), layerOpts);
      expect(cachedImg, isA<FileImage>());

      // Uncached tile offline returns transparent MemoryImage (0 network calls)
      final missingImg = provider.getImage(const TileCoordinates(0, 0, 16), layerOpts);
      expect(missingImg, isA<MemoryImage>());
      expect((missingImg as MemoryImage).bytes, Uint8List.fromList(TileProvider.transparentImage));
      expect(networkHits, firstRun.totalTiles);

      await cache.clearCache();
      final afterClear = await cache.getStats();
      expect(afterClear.tileCount, 0);
    });
  });

  group('ApiService.friendlyErrorMessage middleware', () {
    test('translates raw SocketFailed / ClientException to clean Vietnamese', () {
      final raw = http.ClientException(
        "SocketFailed host lookup: 'smartsoil.duckdns.org' (OS Error: nodename nor servname provided)",
      );
      final msg = ApiService.friendlyErrorMessage(raw);
      expect(msg, contains('Không có kết nối mạng'));
      expect(msg.toLowerCase(), isNot(contains('clientexception')));
      expect(msg.toLowerCase(), isNot(contains('socketfailed')));
    });

    test('preserves clean Vietnamese backend messages', () {
      final msg = ApiService.friendlyErrorMessage(
        Exception('Viền khu đất đang được khóa.'),
      );
      expect(msg, 'Viền khu đất đang được khóa.');
    });
  });

  group('Persistent BLE session, Offline Gating & History Polish', () {
    testWidgets('OfflineBleMeasureSheet reuses active BLE connection without rescanning', (tester) async {
      final transport = _FakeConnectedBleTransport();
      final ble = BleSoilService(transport: transport);
      const dev = BleDiscoveredSoilDevice(
        deviceId: 'ESP32_SOIL_01',
        advertisedName: 'SmartSoil_ESP32_SOIL_01',
        remoteId: 'AA:BB:CC:DD',
        rssi: -65,
      );
      await ble.connect(dev);
      addTearDown(ble.dispose);

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: OfflineBleMeasureSheet(
              userId: 1,
              ownedDevices: const [
                OwnedDevice(
                  id: 1,
                  deviceId: 'ESP32_SOIL_01',
                  name: 'Máy 1',
                  isActive: true,
                  isOnline: false,
                  isMeasuring: false,
                ),
              ],
              store: OfflineLocalStore(directoryProvider: () async => Directory.systemTemp),
              bleService: ble,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Skipped scan and immediately rendered connected state
      expect(transport.scanCalls, 0);
      expect(find.textContaining('Đã kết nối:'), findsOneWidget);
      expect(find.textContaining('ESP32_SOIL_01'), findsOneWidget);
      expect(find.text('Đo 1 điểm (Offline BLE)'), findsOneWidget);

      // Closing sheet must keep shared BleSoilService connected
      await tester.pumpWidget(const MaterialApp(home: SizedBox.shrink()));
      expect(ble.isConnected, isTrue);
      expect(transport.disconnectCalls, 0);
    });

    testWidgets('ControlTab disables online buttons offline and shows connected BLE pill without duplicate single-point CTA', (tester) async {
      bool disconnectTapped = false;
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: ControlTab(
              hasActiveDevice: true,
              ownedDevices: const [
                OwnedDevice(
                  id: 1,
                  deviceId: 'ESP32_SOIL_01',
                  name: 'Máy 1',
                  isActive: true,
                  isOnline: false,
                  isMeasuring: false,
                ),
              ],
              activeDevice: const OwnedDevice(
                id: 1,
                deviceId: 'ESP32_SOIL_01',
                name: 'Máy 1',
                isActive: true,
                isOnline: false,
                isMeasuring: false,
              ),
              controlState: null,
              isControlBusy: false,
              isOfflineMode: true,
              connectedBleDeviceId: 'ESP32_SOIL_01',
              onDisconnectBle: () => disconnectTapped = true,
              onDeviceCommand: (_, _, _, _) async {},
              onRefresh: () async {},
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('BLE'), findsOneWidget);
      expect(find.text('Đo 1 điểm (Offline BLE)'), findsNothing);
      expect(find.text('Đo điểm này'), findsNothing);

      await tester.tap(find.byKey(const Key('device-row-continuous')));
      await tester.pumpAndSettle();
      final continuousBtn = tester.widget<OutlinedButton>(
        find.byKey(const Key('continuous-measure-cta')),
      );
      expect(continuousBtn.onPressed, isNull);
      Navigator.of(tester.element(find.byKey(const Key('continuous-measure-cta')))).pop();
      await tester.pumpAndSettle();

      await tester.tap(find.byKey(const Key('device-row-manage')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Ngắt Bluetooth (ESP32_SOIL_01)'));
      expect(disconnectTapped, isTrue);
    });

    testWidgets('HistoryTab renders clean data_quality badge without raw record code clutter', (tester) async {
      final now = DateTime(2026, 12, 21, 19, 31, 3);
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: HistoryTab(
              medianHistory: [
                SoilData(
                  id: 103,
                  deviceId: 'ESP32_SOIL_01',
                  moisture: 0.0,
                  temperature: 32.1,
                  ec: 0.0,
                  ph: 7.9,
                  nitrogen: 0,
                  phosphorus: 0,
                  potassium: 0,
                  sampleCount: 10,
                  rawStartId: 1025,
                  rawEndId: 1034,
                  environmentLabel: 'không khí test3',
                  dataQuality: 'AIR_IDLE',
                  createdAt: now,
                ),
              ],
              rawHistory: const [],
              onRefresh: () async {},
              onDeleteSingleRaw: (_) async {},
              onDeleteBulkRaw: (_) async {},
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('TV #103'), findsNothing);
      expect(find.textContaining('Mã #103'), findsNothing);
      expect(find.text('Ngoài không khí'), findsOneWidget);
    });

    testWidgets('SoilMapScreen offline connects 4 pending batches into hull polygon with area > 0', (tester) async {
      final batches = [
        _pendingBatch('u1', 10.82300, 106.62900),
        _pendingBatch('u2', 10.82300, 106.62910),
        _pendingBatch('u3', 10.82310, 106.62910),
        _pendingBatch('u4', 10.82310, 106.62900),
      ];

      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: false,
              isOfflineMode: true,
              selectedZoneId: 1,
              pendingOfflineBatches: batches,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // PolygonLayer connecting the 4 pending points (Voronoi cells + boundary) must exist
      expect(find.byType(PolygonLayer), findsWidgets);
      final totalPolygons = tester
          .widgetList<PolygonLayer>(find.byType(PolygonLayer))
          .fold<int>(0, (sum, layer) => sum + layer.polygons.length);
      expect(totalPolygons, greaterThanOrEqualTo(4));
      // Summary chip must NOT show "0 m²"
      expect(find.textContaining('khoảng 0 m²'), findsNothing);
    });
  });
}
