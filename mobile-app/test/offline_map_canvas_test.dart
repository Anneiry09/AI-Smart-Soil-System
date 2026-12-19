import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/offline_models.dart';
import 'package:smart_soil_app/models/survey_map.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/soil_map_screen.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/offline_soil_preview.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';
import 'package:smart_soil_app/widgets/offline_grid_layer.dart';

FarmZoneItem _sampleZoneWithPolygon() {
  return const FarmZoneItem(
    id: 10,
    farmId: 1,
    farmName: 'Vườn Sầu Riêng',
    name: 'Lô A',
    areaM2: 420.0,
    boundaryGeojson: {
      'type': 'Polygon',
      'coordinates': [
        [
          [106.6295, 10.8229],
          [106.6299, 10.8229],
          [106.6299, 10.8233],
          [106.6295, 10.8233],
          [106.6295, 10.8229],
        ],
      ],
    },
  );
}

OfflineBatchRecord _samplePendingBatch({
  String uuid = 'batch-offline-001',
  int? zoneId = 10,
}) {
  final measuredAt = DateTime.utc(2026, 12, 19, 8, 30);
  return OfflineBatchRecord(
    clientBatchUuid: uuid,
    userId: 7,
    deviceId: 'ESP32_SOIL_01',
    farmId: 1,
    zoneId: zoneId,
    measuredAtUtc: measuredAt,
    lat: 10.8231,
    lon: 106.6297,
    accuracyM: 4.5,
    coordSource: 'gps_filtered',
    pointLabel: 'Gốc Sầu Riêng #3',
    rawSamples: [
      OfflineRawSample(
        moisture: 54.2,
        temperature: 27.4,
        ec: 820.0,
        ph: 6.4,
        nitrogen: 58.0,
        phosphorus: 34.0,
        potassium: 95.0,
        capturedAtUtc: measuredAt,
      ),
    ],
    calibratedPreview: const {
      'moisture': 54.2,
      'temperature': 27.4,
      'ec': 820.0,
      'ph': 6.4,
      'nitrogen': 58.0,
      'phosphorus': 34.0,
      'potassium': 95.0,
    },
    status: OfflineBatchStatus.pending,
    createdAtUtc: measuredAt,
    updatedAtUtc: measuredAt,
  );
}

SurveyPointData _sampleCachedSurveyPoint() {
  return SurveyPointData(
    batchId: 91,
    telemetryRecordId: 501,
    lat: 10.8231,
    lon: 106.6297,
    accuracyM: 3.8,
    coordSource: 'gps_filtered',
    measuredAt: DateTime.utc(2026, 12, 18, 9, 0).toLocal(),
    pointLabel: 'Điểm cũ Lô A',
    metrics: const {
      'moisture': 61.5,
      'temperature': 26.8,
      'ec': 760.0,
      'ph': 6.5,
      'nitrogen': 62.0,
      'phosphorus': 30.0,
      'potassium': 102.0,
    },
  );
}

void main() {
  testWidgets(
    'renders OfflineGridLayer, cached zone polygon, and pending offline marker in offline mode; tapping pending marker shows calibrated metrics and Chờ đồng bộ',
    (tester) async {
      tester.view.physicalSize = const Size(400, 760);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final zone = _sampleZoneWithPolygon();
      final pending = _samplePendingBatch();

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: true,
              isOfflineMode: true,
              selectedZoneId: 10,
              cachedZones: [zone],
              pendingOfflineBatches: [pending],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      // Offline backdrop renders with badge and remote TileLayer is skipped.
      expect(find.byType(OfflineGridLayer), findsOneWidget);
      expect(find.text('Bản đồ ngoại tuyến'), findsOneWidget);
      expect(find.byType(TileLayer), findsNothing);

      // Cached zone polygon renders in a PolygonLayer.
      final polygonLayers = tester.widgetList<PolygonLayer>(
        find.byType(PolygonLayer),
      );
      expect(polygonLayers, isNotEmpty);
      expect(
        polygonLayers.any((layer) => layer.polygons.isNotEmpty),
        isTrue,
      );

      // Pending offline marker renders and opens detail sheet on tap.
      final pendingMarker = find.byKey(
        const Key('offline-pending-marker-batch-offline-001'),
      );
      expect(pendingMarker, findsOneWidget);

      await tester.tap(pendingMarker);
      await tester.pumpAndSettle();

      expect(find.text('Gốc Sầu Riêng #3'), findsOneWidget);
      expect(find.text('Chờ đồng bộ'), findsOneWidget);
      expect(find.text('54,2%'), findsOneWidget);
      expect(find.text('6,4'), findsOneWidget);
      expect(find.text('820 µS/cm'), findsOneWidget);
      expect(find.text(kOfflineAgronomicDisclaimer), findsOneWidget);
    },
  );

  testWidgets(
    'renders cached historical survey points in offline mode without remote tiles',
    (tester) async {
      tester.view.physicalSize = const Size(400, 760);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final cachedPt = _sampleCachedSurveyPoint();

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: true,
              isOfflineMode: true,
              cachedSurveyPoints: [cachedPt],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byType(OfflineGridLayer), findsOneWidget);
      expect(find.byType(TileLayer), findsNothing);

      final markerLayers = tester.widgetList<MarkerLayer>(
        find.byType(MarkerLayer),
      );
      expect(
        markerLayers.any((layer) => layer.markers.length == 1),
        isTrue,
      );

      // Tapping the cached historical point opens its detail sheet.
      final markerGesture = find.descendant(
        of: find.byType(MarkerLayer),
        matching: find.byType(GestureDetector),
      );
      expect(markerGesture, findsOneWidget);
      await tester.tap(markerGesture);
      await tester.pumpAndSettle();

      expect(find.text('Điểm cũ Lô A'), findsOneWidget);
      expect(find.text('61,5%'), findsOneWidget);
    },
  );

  testWidgets(
    'tapping quick measure in offline mode invokes onMeasureOfflineBle instead of online API',
    (tester) async {
      tester.view.physicalSize = const Size(400, 760);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      int offlineMeasureCalls = 0;

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: false,
              isOfflineMode: true,
              onMeasureOfflineBle: () {
                offlineMeasureCalls++;
              },
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      final cta = find.byKey(const Key('map-measure-cta'));
      expect(cta, findsOneWidget);
      await tester.tap(cta);
      await tester.pumpAndSettle();

      expect(offlineMeasureCalls, 1);
    },
  );
}
