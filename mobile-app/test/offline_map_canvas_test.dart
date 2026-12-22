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
    'offline map screen omits duplicate map-measure-cta (consolidated into center bottom FAB)',
    (tester) async {
      tester.view.physicalSize = const Size(400, 760);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: const Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: false,
              isOfflineMode: true,
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('map-measure-cta')), findsNothing);
      expect(find.byKey(const Key('map-summary-chip')), findsOneWidget);
    },
  );

  testWidgets(
    'offline map renders per-point Voronoi polygons matching Green/Amber/Red point colors on default health_score layer',
    (tester) async {
      tester.view.physicalSize = const Size(400, 760);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final t0 = DateTime.utc(2026, 12, 22, 8, 0);
      OfflineBatchRecord makeBatch({
        required String uuid,
        required double lat,
        required double lon,
        required Map<String, double?> cal,
      }) {
        return OfflineBatchRecord(
          clientBatchUuid: uuid,
          userId: 7,
          deviceId: 'ESP32_SOIL_01',
          measuredAtUtc: t0,
          lat: lat,
          lon: lon,
          accuracyM: 4.0,
          coordSource: 'gps_filtered',
          pointLabel: uuid,
          rawSamples: [
            OfflineRawSample(
              moisture: cal['moisture']!,
              temperature: 27.0,
              ec: cal['ec']!,
              ph: cal['ph']!,
              nitrogen: cal['nitrogen'],
              phosphorus: cal['phosphorus'],
              potassium: cal['potassium'],
              capturedAtUtc: t0,
            ),
          ],
          calibratedPreview: cal,
          status: OfflineBatchStatus.pending,
          createdAtUtc: t0,
          updatedAtUtc: t0,
        );
      }

      // 1 điểm Tốt (Xanh), 1 điểm Trung bình (Vàng), 1 điểm Yếu (Đỏ)
      final bGood = makeBatch(
        uuid: 'b-good',
        lat: 10.82300,
        lon: 106.62900,
        cal: const {
          'moisture': 58.0,
          'ph': 6.5,
          'ec': 800.0,
          'nitrogen': 80.0,
          'phosphorus': 40.0,
          'potassium': 120.0,
        },
      );
      final bWarn = makeBatch(
        uuid: 'b-warn',
        lat: 10.82300,
        lon: 106.62912,
        cal: const {
          'moisture': 55.0,
          'ph': 5.1,
          'ec': 800.0,
          'nitrogen': 70.0,
          'phosphorus': 35.0,
          'potassium': 100.0,
        },
      );
      final bDanger = makeBatch(
        uuid: 'b-danger',
        lat: 10.82312,
        lon: 106.62906,
        cal: const {
          'moisture': 22.0,
          'ph': 4.6,
          'ec': 2400.0,
          'nitrogen': 15.0,
          'phosphorus': 8.0,
          'potassium': 20.0,
        },
      );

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
              pendingOfflineBatches: [bGood, bWarn, bDanger],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.text('Sức khỏe đất (AI)'), findsOneWidget);

      final allPolygons = tester
          .widgetList<PolygonLayer>(find.byType(PolygonLayer))
          .expand((layer) => layer.polygons)
          .toList();

      bool hasRgb(Color target) => allPolygons.any(
        (p) =>
            p.color != null &&
            p.color!.a > 0.3 &&
            (p.color!.r - target.r).abs() < 0.02 &&
            (p.color!.g - target.g).abs() < 0.02 &&
            (p.color!.b - target.b).abs() < 0.02,
      );

      expect(hasRgb(AppColors.optimalDot), isTrue, reason: 'Phải có ô Voronoi màu xanh lá của điểm tốt');
      expect(hasRgb(AppColors.warningDot), isTrue, reason: 'Phải có ô Voronoi màu vàng của điểm trung bình');
      expect(hasRgb(AppColors.dangerDot), isTrue, reason: 'Phải có ô Voronoi màu đỏ của điểm kém');

      // Chấm điểm chờ đồng bộ cũng tô theo màu chỉ số đất (không cứng màu cam)
      final goodBox = tester
          .widgetList<Container>(
            find.descendant(
              of: find.byKey(const Key('offline-pending-marker-b-good')),
              matching: find.byType(Container),
            ),
          )
          .first;
      expect((goodBox.decoration as BoxDecoration).color, AppColors.optimalDot);

      final dangerBox = tester
          .widgetList<Container>(
            find.descendant(
              of: find.byKey(const Key('offline-pending-marker-b-danger')),
              matching: find.byType(Container),
            ),
          )
          .first;
      expect((dangerBox.decoration as BoxDecoration).color, AppColors.dangerDot);
    },
  );
}
