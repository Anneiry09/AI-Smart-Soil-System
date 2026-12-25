import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:latlong2/latlong.dart';
import 'package:smart_soil_app/main.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/measurement_session.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/models/wifi_management.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/screens/control_tab.dart';
import 'package:smart_soil_app/screens/history_tab.dart';
import 'package:smart_soil_app/screens/overview_tab.dart';
import 'package:smart_soil_app/screens/soil_map_screen.dart';
import 'package:smart_soil_app/screens/welcome_onboarding_screen.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/qr_matrix.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';
import 'package:smart_soil_app/widgets/wifi_control_card.dart';

void main() {
  testWidgets('App smoke test shows welcome onboarding when signed out', (WidgetTester tester) async {
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(disableAnimations: true);
    addTearDown(tester.platformDispatcher.clearAccessibilityFeaturesTestValue);

    await tester.pumpWidget(
      SmartSoilApp(authStorage: AuthStorage.inMemory(), enableAutoFetch: false),
    );
    await tester.pumpAndSettle();
    expect(find.byType(SmartSoilApp), findsOneWidget);
    expect(find.byType(WelcomeOnboardingScreen), findsOneWidget);
  });

  test('AiRecommendation.fromJson parses normal evaluation and hardware error', () {
    final normalJson = {
      'evaluation_id': 42,
      'device_id': 'ESP32_SOIL_01',
      'is_online': true,
      'ai_evaluation': {
        'is_hardware_error': false,
        'overall_title': 'Thổ Nhưỡng Rất Tốt',
        'risk_level': 'LOW',
        'soil_health': {'code': 'TOT', 'health_score': 82.0},
        'pillars': [
          {'title': 'Hóa tính (Độ pH)', 'value_text': 'pH 6.60', 'status': 'TOT', 'status_vi': 'Ổn định'}
        ],
        'top_crops': [
          {'crop_vi': 'Sầu riêng', 'confidence': 0.91}
        ],
        'action_plan': [
          {'step': 1, 'priority_vi': 'Duy trì', 'title': 'Theo dõi định kỳ', 'detail': 'Tiếp tục chế độ hiện tại'}
        ],
      },
    };
    final rec = AiRecommendation.fromJson(normalJson);
    expect(rec.evaluationId, 42);
    expect(rec.isHardwareError, false);
    expect(rec.healthScore, 82.0);
    expect(rec.pillars.length, 1);
    expect(rec.topCrops.first.cropNameVi, 'Sầu riêng');
    expect(rec.actionPlan.first.title, 'Theo dõi định kỳ');

    final errJson = {
      'device_id': 'ESP32_SOIL_01',
      'ai_evaluation': {
        'is_hardware_error': true,
        'message': 'Lỗi cảm biến RS485',
        'fault_reasons': ['Nhiệt độ bất thường'],
      },
    };
    final errRec = AiRecommendation.fromJson(errJson);
    expect(errRec.isHardwareError, true);
    expect(errRec.faultReasons.length, 1);
  });

  test('MeasurementSession.fromJson parses active and stopped sessions', () {
    final session = MeasurementSession.fromJson({
      'id': 5,
      'device_id': 'ESP32_SOIL_01',
      'session_name': 'Test nuoc chanh',
      'environment_type': 'water_acid',
      'is_active': true,
      'started_at': '2026-11-28T03:00:00Z',
      'ended_at': null,
    });
    expect(session.id, 5);
    expect(session.environmentType, 'water_acid');
    expect(session.isActive, true);
  });

  test('computeMedianGps filters samples > 10m and computes median', () {
    final noisyOnly = [
      const GpsSample(latitude: 10.80, longitude: 106.60, accuracyM: 25.0),
      const GpsSample(latitude: 10.81, longitude: 106.61, accuracyM: 12.5),
    ];
    expect(computeMedianGps(noisyOnly), isNull);

    final mixed = [
      const GpsSample(latitude: 10.9000, longitude: 106.9000, accuracyM: 45.0), // loại
      const GpsSample(latitude: 10.8200, longitude: 106.6200, accuracyM: 6.0),
      const GpsSample(latitude: 10.8202, longitude: 106.6202, accuracyM: 4.0),
      const GpsSample(latitude: 10.8204, longitude: 106.6204, accuracyM: 5.0),
    ];
    final res = computeMedianGps(mixed);
    expect(res, isNotNull);
    expect(res!.usedSamples, 3);
    expect(res.latitude, closeTo(10.8202, 1e-6));
    expect(res.longitude, closeTo(106.6202, 1e-6));
    expect(res.medianAccuracyM, closeTo(5.0, 1e-6));
  });

  test('ZoneMapSummary.fromJson parses polygon boundary, points, AI score, and boundary lock metadata', () {
    final summary = ZoneMapSummary.fromJson({
      'zone_id': 3,
      'zone_name': 'Lô Sầu Riêng A',
      'area_m2': 1250.5,
      'point_count': 1,
      'boundary_source': 'manual',
      'boundary_locked': true,
      'boundary_geojson': {
        'type': 'Polygon',
        'coordinates': [
          [
            [106.62, 10.82],
            [106.621, 10.82],
            [106.621, 10.821],
            [106.62, 10.82],
          ]
        ],
      },
      'points': [
        {
          'record_id': 99,
          'device_id': 'ESP32_SOIL_01',
          'mode': 'PORTABLE',
          'point_label': 'Góc 1',
          'latitude': 10.82,
          'longitude': 106.62,
          'gps_accuracy_m': 4.2,
          'sample_count': 5,
          'moisture': 62.5,
          'temperature': 27.5,
          'ec': 850.0,
          'ph': 6.4,
          'nitrogen': 45.0,
          'phosphorus': 30.0,
          'potassium': 55.0,
          'ai_evaluation': {
            'health_score': 84.0,
            'soil_profile': 'Đất trung tính tốt',
            'risk_level': 'LOW',
          },
        }
      ],
    });
    expect(summary.zoneId, 3);
    expect(summary.areaM2, 1250.5);
    expect(summary.boundarySource, 'manual');
    expect(summary.boundaryLocked, true);
    expect(summary.boundaryPoints.length, 4);
    expect(summary.points.length, 1);
    expect(summary.points.first.healthScore, 84.0);
    expect(summary.points.first.pointLabel, 'Góc 1');

    final defaultSummary = ZoneMapSummary.fromJson({
      'zone_id': 4,
      'zone_name': 'Lô mặc định',
      'point_count': 0,
      'points': const [],
    });
    expect(defaultSummary.boundarySource, 'auto');
    expect(defaultSummary.boundaryLocked, false);
  });

  test('DeviceControlState.fromJson parses OFF, CONTINUOUS, and SINGLE_BATCH', () {
    final batch = DeviceControlState.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'is_measuring': true,
      'mode': 'SINGLE_BATCH',
      'target_sample_count': 10,
      'collected_in_batch': 4,
      'batch_size': 10,
      'sample_interval_ms': 1000,
      'poll_interval_ms': 2000,
      'control_epoch': 3,
      'current_environment_type': 'water_acid',
      'current_environment_label': 'Nước chanh',
      'is_field_soil': false,
      'is_online': true,
    });
    expect(batch.isMeasuring, true);
    expect(batch.mode, 'SINGLE_BATCH');
    expect(batch.collectedInBatch, 4);
    expect(batch.targetSampleCount, 10);
    expect(batch.currentEnvironmentType, 'water_acid');
    expect(batch.currentEnvironmentLabel, 'Nước chanh');
    expect(batch.isFieldSoil, false);
    expect(batch.isOnline, true);

    final defaulted = DeviceControlState.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'is_measuring': false,
      'mode': 'OFF',
      'is_online': false,
    });
    expect(defaulted.sampleIntervalMs, 5000);
  });

  test('RawSoilData and SoilData parse raw_start_id, raw_end_id, and median_record_id', () {
    final raw = RawSoilData.fromJson({
      'id': 105,
      'device_id': 'ESP32_SOIL_01',
      'control_epoch': 2,
      'moisture': 58.2,
      'temperature': 27.1,
      'ec': 810.0,
      'ph': 6.5,
      'nitrogen': 42.0,
      'phosphorus': 25.0,
      'potassium': 61.0,
      'data_quality': 'VALID',
      'is_field_soil': false,
      'environment_label': 'Đất chậu 1',
      'median_record_id': 12,
      'created_at': '2026-12-04T09:00:00Z',
    });
    expect(raw.id, 105);
    expect(raw.medianRecordId, 12);
    expect(raw.environmentLabel, 'Đất chậu 1');
    expect(raw.isFieldSoil, false);

    final median = SoilData.fromJson({
      'id': 12,
      'device_id': 'ESP32_SOIL_01',
      'moisture': 58.0,
      'temperature': 27.0,
      'ec': 800.0,
      'ph': 6.5,
      'nitrogen': 40.0,
      'phosphorus': 24.0,
      'potassium': 60.0,
      'sample_count': 10,
      'raw_start_id': 101,
      'raw_end_id': 110,
      'environment_label': 'Đất chậu 1',
      'data_quality': 'VALID',
      'is_field_soil': false,
      'created_at': '2026-12-04T09:00:10Z',
    });
    expect(median.rawStartId, 101);
    expect(median.rawEndId, 110);
    expect(median.sampleCount, 10);
    expect(median.environmentLabel, 'Đất chậu 1');
    expect(median.isFieldSoil, false);
  });

  test('AiRecommendation.fromJson parses backend crop_recommendations and soil_profile', () {
    final backendJson = {
      'device_id': 'ESP32_SOIL_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'overall_title': 'Đất cân bằng tốt',
        'overall_summary': 'Các chỉ số nằm trong ngưỡng an toàn.',
        'primary_risk': 'Rủi ro thấp',
        'risk_level': 'LOW',
        'soil_health': {'code': 'TOT', 'health_score': 86.0},
        'soil_profile': {
          'profile_code': 'DAT_TRUNG_TINH_TOT',
          'profile_name': 'Đất trung tính giàu ẩm',
          'common_match': 'pH và độ ẩm cân đối',
          'tags': ['pH 6.5', 'EC 820'],
          'measurement_warnings': [],
        },
        'crop_recommendations': [
          {'crop_vi': 'Lúa', 'crop_en': 'rice', 'confidence_percent': 88.5},
        ],
        'pillars': [
          {
            'title': 'Hóa tính',
            'value_text': 'pH 6.5',
            'status': 'TOT',
            'status_vi': 'Tốt',
            'short_note': 'Ổn định',
          },
        ],
        'action_plan': [
          {
            'step': 1,
            'priority': 'CHAM_SOC',
            'priority_vi': 'Chăm sóc',
            'title': 'Giữ ẩm',
            'detail': 'Tưới nhẹ sáng sớm',
          },
        ],
      },
    };
    final rec = AiRecommendation.fromJson(backendJson);
    expect(rec.overallSummary, 'Các chỉ số nằm trong ngưỡng an toàn.');
    expect(rec.soilProfile?.profileName, 'Đất trung tính giàu ẩm');
    expect(rec.topCrops.first.cropNameVi, 'Lúa');
    expect(rec.topCrops.first.confidencePercent, closeTo(88.5, 0.01));
    expect(rec.pillars.first.shortNote, 'Ổn định');
    expect(rec.actionPlan.first.priority, 'CHAM_SOC');
  });

  test('ZoneMapPoint.fromJson parses backend id, located_at, and soil_profile_code', () {
    final pt = ZoneMapPoint.fromJson({
      'id': 77,
      'device_id': 'ESP32_SOIL_01',
      'is_pinned_point': true,
      'point_label': 'Góc Đông',
      'latitude': 10.821,
      'longitude': 106.621,
      'located_at': '2026-12-04T09:00:00Z',
      'sample_count': 10,
      'moisture': 60.0,
      'temperature': 27.0,
      'ec': 780.0,
      'ph': 6.4,
      'nitrogen': 40.0,
      'phosphorus': 22.0,
      'potassium': 75.0,
      'ai_evaluation': {
        'health_score': 81.0,
        'soil_profile_code': 'DAT_TRUNG_TINH_TOT',
        'risk_level': 'LOW',
      },
    });
    expect(pt.recordId, 77);
    expect(pt.mode, 'PORTABLE');
    expect(pt.measuredAt, isNotNull);
    expect(pt.soilProfile, 'DAT_TRUNG_TINH_TOT');
  });

  testWidgets('AppShellScreen renders 4 bottom navigation tabs and switches cleanly', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: const AppShellScreen(enableAutoFetch: false),
      ),
    );
    expect(find.byKey(const Key('unified-bottom-nav')), findsOneWidget);
    expect(find.byKey(const Key('center-measure-fab')), findsOneWidget);
    expect(find.text('Tổng quan'), findsOneWidget);
    expect(find.text('Thiết bị'), findsOneWidget);
    expect(find.text('Bản đồ'), findsOneWidget);
    expect(find.text('Lịch sử'), findsOneWidget);

    await tester.tap(find.text('Lịch sử'));
    await tester.pumpAndSettle();
    expect(find.text('Lịch sử đo đất'), findsOneWidget);
  });

  testWidgets(
      'OverviewTab renders cleanly on 360x640, toggles checklist, and hides AI advice on RS485 fault',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    final sampleSoil = SoilData(
      id: 12,
      deviceId: 'ESP32_SOIL_01',
      moisture: 58.4,
      temperature: 27.6,
      ec: 840,
      ph: 6.4,
      nitrogen: 48,
      phosphorus: 29,
      potassium: 92,
      createdAt: DateTime.now(),
    );
    final sampleAi = AiRecommendation.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'overall_title': 'Đất cân bằng tốt',
        'overall_summary': 'Độ ẩm và pH thuận lợi.',
        'risk_level': 'LOW',
        'soil_health': {'code': 'TOT', 'health_score': 82},
        'crop_recommendations': [
          {'crop_vi': 'Lúa', 'confidence_percent': 88.5},
        ],
        'pillars': [
          {'title': 'Hóa tính', 'value_text': 'pH 6.4', 'status': 'TOT', 'status_vi': 'Tốt'},
        ],
        'action_plan': [
          {
            'step': 1,
            'priority': 'CHAM_SOC',
            'priority_vi': 'Chăm sóc',
            'title': 'Tưới nhẹ',
            'detail': 'Giữ ẩm sáng sớm',
          },
        ],
      },
    });

    final completed = <String>{};
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: StatefulBuilder(
            builder: (context, setState) => OverviewTab(
              latestData: sampleSoil,
              aiRecommendation: sampleAi,
              isLoading: false,
              errorMessage: null,
              isAutoRefresh: true,
              completedActionKeys: completed,
              onToggleActionStep: (k) => setState(
                () => completed.contains(k) ? completed.remove(k) : completed.add(k),
              ),
              onRefresh: () async {},
            ),
          ),
        ),
      ),
    );

    expect(find.text('82'), findsOneWidget);
    expect(find.text('Độ ẩm đất'), findsOneWidget);
    expect(find.text('Dinh dưỡng đa lượng (NPK)'), findsOneWidget);

    await tester.scrollUntilVisible(find.text('Tưới nhẹ'), 120);
    await tester.pumpAndSettle();
    expect(find.text('0/1 xong'), findsOneWidget);
    await tester.tap(find.text('Tưới nhẹ'));
    await tester.pumpAndSettle();
    expect(find.text('1/1 xong'), findsOneWidget);

    await tester.scrollUntilVisible(find.text('Lúa'), 120);
    expect(find.text('Lúa'), findsOneWidget);

    final faultAi = AiRecommendation.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'ai_evaluation': {
        'is_hardware_error': true,
        'overall_title': 'Lỗi cảm biến RS485',
        'fault_reasons': ['Nhiệt độ -40°C'],
      },
    });
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: OverviewTab(
            latestData: sampleSoil,
            aiRecommendation: faultAi,
            isLoading: false,
            errorMessage: null,
            isAutoRefresh: true,
            completedActionKeys: const {},
            onToggleActionStep: (_) {},
            onRefresh: () async {},
          ),
        ),
      ),
    );
    expect(find.text('Nhiệt độ -40°C'), findsOneWidget);
    expect(find.text('Cây trồng phù hợp nhất'), findsNothing);
  });

  const forbiddenTechTerms = <String>[
    'SINGLE_BATCH',
    'CONTINUOUS',
    'UNLOCATED',
    'PENDING_GPS',
    'DRAFT',
    'Concave Hull',
    'Convex Hull',
    'Voronoi',
    'buffer_m',
    'outlier',
    'accuracy_m',
  ];

  void expectNoForbiddenTechTerms() {
    for (final term in forbiddenTechTerms) {
      expect(
        find.textContaining(term),
        findsNothing,
        reason: 'Không được hiển thị chuỗi kỹ thuật "$term" ra giao diện',
      );
    }
  }

  testWidgets('ControlTab shows farmer-friendly measure CTA, Tùy chỉnh sheet, and device ownership card on 360x640',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    const ownedDevice = OwnedDevice(
      id: 1,
      deviceId: 'ESP32_FIELD_01',
      name: 'Máy đo vườn sầu riêng',
      isMeasuring: false,
      isActive: true,
      isOnline: true,
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: ControlTab(
            hasActiveDevice: true,
            ownedDevices: const [ownedDevice],
            activeDevice: ownedDevice,
            controlState: null,
            isControlBusy: false,
            onDeviceCommand: (String _, int? _, bool _, String _) async {},
            onRefresh: () async {},
          ),
        ),
      ),
    );

    expect(find.text('Đo điểm này'), findsNothing);
    expect(find.text('Lưu nhãn môi trường'), findsNothing);
    expect(find.textContaining('Máy đo vườn sầu riêng'), findsOneWidget);
    expect(find.byKey(const Key('device-row-zones')), findsOneWidget);
    expect(find.byKey(const Key('device-row-continuous')), findsOneWidget);
    expect(find.byKey(const Key('device-row-wifi')), findsOneWidget);
    expect(find.byKey(const Key('device-row-manage')), findsOneWidget);
    expectNoForbiddenTechTerms();

    await tester.tap(find.byKey(const Key('device-row-continuous')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('continuous-measure-cta')), findsOneWidget);
    expectNoForbiddenTechTerms();
  });

  testWidgets('ControlTab renders zone row and active continuous state cleanly on 360x640',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    const ownedDevice = OwnedDevice(
      id: 1,
      deviceId: 'ESP32_FIELD_01',
      name: 'Máy đo vườn 1',
      isMeasuring: false,
      isActive: true,
      isOnline: true,
    );
    final zones = [
      const FarmZoneItem(id: 1, farmId: 1, farmName: 'Vườn chính', name: 'Lô A'),
      const FarmZoneItem(id: 2, farmId: 1, farmName: 'Vườn chính', name: 'Lô B'),
    ];
    int? chosenZoneId = 1;

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: StatefulBuilder(
            builder: (context, setState) => ControlTab(
              hasActiveDevice: true,
              ownedDevices: const [ownedDevice],
              activeDevice: ownedDevice,
              controlState: DeviceControlState.fromJson({
                'device_id': 'ESP32_FIELD_01',
                'is_measuring': false,
                'mode': 'OFF',
                'is_online': true,
              }),
              isControlBusy: false,
              zones: zones,
              selectedZoneId: chosenZoneId,
              onZoneChanged: (val) => setState(() => chosenZoneId = val),
              onDeviceCommand: (String _, int? _, bool _, String _) async {},
              onRefresh: () async {},
            ),
          ),
        ),
      ),
    );

    expect(find.text('Đo điểm này'), findsNothing);
    expect(find.text('Quản lý lô vườn & cây trồng'), findsOneWidget);
    expect(find.textContaining('Lô A'), findsWidgets);
    expectNoForbiddenTechTerms();

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: ControlTab(
            hasActiveDevice: true,
            ownedDevices: const [ownedDevice],
            activeDevice: ownedDevice,
            controlState: DeviceControlState.fromJson({
              'device_id': 'ESP32_FIELD_01',
              'is_measuring': true,
              'mode': 'CONTINUOUS',
              'is_online': true,
            }),
            isControlBusy: false,
            zones: zones,
            selectedZoneId: chosenZoneId,
            onZoneChanged: (_) {},
            onDeviceCommand: (String _, int? _, bool _, String _) async {},
            onRefresh: () async {},
          ),
        ),
      ),
    );

    await tester.tap(find.byKey(const Key('device-row-continuous')));
    await tester.pumpAndSettle();
    expect(find.textContaining('Đang đo tự động tại chỗ'), findsOneWidget);
    expect(find.text('Dừng đo'), findsOneWidget);
    expectNoForbiddenTechTerms();
  });

  testWidgets(
      'SoilMapScreen Map-First layout shows metric pill, compact tools, sheets, and unlocated list on 360x640',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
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
            embeddedInTab: true,
            autoLoadOnInit: false,
            enableTileLayer: false,
          ),
        ),
      ),
    );

    expect(find.byKey(const Key('map-metric-pill')), findsOneWidget);
    expect(find.byKey(const Key('map-unlocated-btn')), findsOneWidget);
    expect(find.byKey(const Key('map-options-btn')), findsOneWidget);
    expect(find.byKey(const Key('map-layer-btn')), findsOneWidget);
    expect(find.byKey(const Key('map-fit-btn')), findsOneWidget);
    expect(find.byKey(const Key('map-locate-btn')), findsOneWidget);
    expect(find.byKey(const Key('map-measure-cta')), findsNothing);
    expect(find.text('Đo điểm này'), findsNothing);
    expect(find.text('Sức khỏe đất (AI)'), findsOneWidget);
    expectNoForbiddenTechTerms();

    // Mở bảng chọn chỉ số & chú giải ngưỡng
    await tester.tap(find.byKey(const Key('map-metric-pill')));
    await tester.pumpAndSettle();
    expect(find.text('Chỉ số hiển thị trên bản đồ'), findsOneWidget);
    expect(find.text('Độ ẩm'), findsOneWidget);
    expect(find.text('Độ chua (pH)'), findsOneWidget);
    expectNoForbiddenTechTerms();

    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();

    // Mở bảng Tùy chỉnh
    await tester.tap(find.byKey(const Key('map-options-btn')));
    await tester.pumpAndSettle();
    expect(find.text('Độ phủ quanh mỗi điểm đo'), findsOneWidget);
    expect(find.text('Ôm sát hình dáng vườn'), findsOneWidget);
    expect(find.text('Đo tự động tại chỗ'), findsNothing);
    expectNoForbiddenTechTerms();

    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();

    // Chuyển sang danh sách Chưa có vị trí và quay lại Bản đồ
    await tester.tap(find.byKey(const Key('map-unlocated-btn')));
    await tester.pumpAndSettle();
    expect(
      find.text('Tất cả điểm đo đã có vị trí trên bản đồ.'),
      findsOneWidget,
    );
    expectNoForbiddenTechTerms();

    await tester.tap(find.byKey(const Key('unlocated-back-btn')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('map-metric-pill')), findsOneWidget);
  });

  testWidgets('SoilMapScreen renders safely when selectedZoneId is preset before zones load',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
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
            selectedZoneId: 1,
            embeddedInTab: true,
            autoLoadOnInit: false,
            enableTileLayer: false,
          ),
        ),
      ),
    );

    expect(find.byType(SoilMapScreen), findsOneWidget);
    expect(find.byKey(const Key('map-metric-pill')), findsOneWidget);
    expect(find.byKey(const Key('map-measure-cta')), findsNothing);
    expectNoForbiddenTechTerms();
  });

  testWidgets('SoilMapScreen displays live GPS blue dot, accuracy circle, and precision chip',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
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
            embeddedInTab: true,
            autoLoadOnInit: false,
            enableTileLayer: false,
            initialUserLocation: LatLng(10.8231, 106.6297),
            initialUserAccuracyM: 4.2,
          ),
        ),
      ),
    );
    await tester.pump();

    expect(find.byType(CircleLayer), findsOneWidget);
    expect(find.byType(MarkerLayer), findsOneWidget);
    expect(find.text('±4,2 m'), findsOneWidget);
    expectNoForbiddenTechTerms();
  });

  testWidgets('AppToast replaces immediately without queueing and never blocks bottom buttons',
      (tester) async {
    addTearDown(AppToast.resetForTest);
    int bottomTapCount = 0;

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => Stack(
              children: [
                Center(
                  child: ElevatedButton(
                    onPressed: () {
                      for (int i = 1; i <= 5; i++) {
                        AppToast.show(ctx, 'Thông báo số $i');
                      }
                    },
                    child: const Text('Spam toast'),
                  ),
                ),
                Positioned(
                  bottom: 12,
                  left: 12,
                  right: 12,
                  child: ElevatedButton(
                    onPressed: () => bottomTapCount++,
                    child: const Text('Nút ở đáy'),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );

    // Spam 5 thông báo liên tiếp -> chỉ hiển thị thông báo cuối cùng
    await tester.tap(find.text('Spam toast'));
    await tester.pump(const Duration(milliseconds: 200));

    expect(find.text('Thông báo số 5'), findsOneWidget);
    expect(find.text('Thông báo số 1'), findsNothing);
    expect(find.text('Thông báo số 4'), findsNothing);

    // Nút ở đáy vẫn bấm được bình thường khi toast đang hiện
    await tester.tap(find.text('Nút ở đáy'));
    await tester.pump();
    expect(bottomTapCount, 1);

    // Chờ hết thời gian tự tắt -> không có thông báo cũ nào bật lại từ hàng đợi
    await tester.pump(const Duration(milliseconds: 2500));
    expect(find.text('Thông báo số 5'), findsNothing);
    expect(find.text('Thông báo số 1'), findsNothing);
  });

  testWidgets('HistoryTab switches between median and raw logs cleanly on 360x640', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    final medianList = [
      SoilData(
        id: 12,
        deviceId: 'ESP32_SOIL_01',
        moisture: 58.0,
        temperature: 27.0,
        ec: 800,
        ph: 6.5,
        nitrogen: 40,
        phosphorus: 24,
        potassium: 60,
        sampleCount: 10,
        rawStartId: 101,
        rawEndId: 110,
        environmentLabel: 'Đất chậu sầu riêng thử nghiệm lô A phía Đông Nam',
        createdAt: DateTime(2026, 12, 4, 14, 20),
      ),
    ];
    final rawList = [
      RawSoilData(
        id: 105,
        deviceId: 'ESP32_SOIL_01',
        controlEpoch: 2,
        moisture: 58.2,
        temperature: 27.1,
        ec: 810,
        ph: 6.5,
        nitrogen: 42,
        phosphorus: 25,
        potassium: 61,
        dataQuality: 'VALID',
        environmentLabel: 'Đất chậu 1',
        medianRecordId: 12,
        createdAt: DateTime(2026, 12, 4, 14, 19),
      ),
    ];

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: HistoryTab(
            medianHistory: medianList,
            rawHistory: rawList,
            onRefresh: () async {},
            onDeleteSingleRaw: (_) async {},
            onDeleteBulkRaw: (_) async {},
          ),
        ),
      ),
    );

    expect(find.text('Lịch sử đo đất'), findsOneWidget);
    expect(find.textContaining('Mã #12'), findsNothing);
    expect(find.byKey(const Key('history-open-raw-btn')), findsOneWidget);

    await tester.tap(find.byKey(const Key('history-open-raw-btn')));
    await tester.pumpAndSettle();
    expect(find.text('Thô #105'), findsOneWidget);
    expect(find.text('Xóa đang gom'), findsOneWidget);
    expect(find.text('Xóa hết thô'), findsOneWidget);
  });

  test('ZoneMapPoint.fromJson normalizes naive UTC ISO timestamps from SQLite', () {
    final naiveUtc = ZoneMapPoint.fromJson({
      'id': 88,
      'latitude': 10.82,
      'longitude': 106.62,
      'located_at': '2026-12-04T09:00:00',
    });
    final explicitUtc = ZoneMapPoint.fromJson({
      'id': 89,
      'latitude': 10.82,
      'longitude': 106.62,
      'located_at': '2026-12-04T09:00:00Z',
    });
    expect(naiveUtc.measuredAt, explicitUtc.measuredAt);
  });

  test('SoilData, RawSoilData, and MeasurementSession parse +00:00 UTC timestamps identically to Z', () {
    final soilOffset = SoilData.fromJson({
      'id': 1,
      'device_id': 'ESP32_SOIL_01',
      'moisture': 55.0,
      'temperature': 27.0,
      'ec': 800.0,
      'ph': 6.5,
      'nitrogen': 40.0,
      'phosphorus': 20.0,
      'potassium': 60.0,
      'created_at': '2026-12-04T09:00:00+00:00',
    });
    final soilZ = SoilData.fromJson({
      'id': 2,
      'device_id': 'ESP32_SOIL_01',
      'moisture': 55.0,
      'temperature': 27.0,
      'ec': 800.0,
      'ph': 6.5,
      'nitrogen': 40.0,
      'phosphorus': 20.0,
      'potassium': 60.0,
      'created_at': '2026-12-04T09:00:00Z',
    });
    final expectedLocal = DateTime.utc(2026, 12, 4, 9, 0, 0).toLocal();
    expect(soilOffset.createdAt, expectedLocal);
    expect(soilOffset.createdAt, soilZ.createdAt);
    expect(soilOffset.isOnline, isFalse);

    final rawOffset = RawSoilData.fromJson({
      'id': 10,
      'device_id': 'ESP32_SOIL_01',
      'moisture': 55.0,
      'temperature': 27.0,
      'ec': 800.0,
      'ph': 6.5,
      'nitrogen': 40.0,
      'phosphorus': 20.0,
      'potassium': 60.0,
      'created_at': '2026-12-04T09:00:00+00:00',
    });
    final rawZ = RawSoilData.fromJson({
      'id': 11,
      'device_id': 'ESP32_SOIL_01',
      'moisture': 55.0,
      'temperature': 27.0,
      'ec': 800.0,
      'ph': 6.5,
      'nitrogen': 40.0,
      'phosphorus': 20.0,
      'potassium': 60.0,
      'created_at': '2026-12-04T09:00:00Z',
    });
    expect(rawOffset.createdAt, expectedLocal);
    expect(rawOffset.createdAt, rawZ.createdAt);

    final sessionOffset = MeasurementSession.fromJson({
      'id': 20,
      'device_id': 'ESP32_SOIL_01',
      'session_name': 'Offset test',
      'environment_type': 'field_production',
      'is_active': false,
      'started_at': '2026-12-04T09:00:00+00:00',
      'ended_at': '2026-12-04T10:00:00+00:00',
    });
    final sessionZ = MeasurementSession.fromJson({
      'id': 21,
      'device_id': 'ESP32_SOIL_01',
      'session_name': 'Z test',
      'environment_type': 'field_production',
      'is_active': false,
      'started_at': '2026-12-04T09:00:00Z',
      'ended_at': '2026-12-04T10:00:00Z',
    });
    expect(sessionOffset.startedAt, expectedLocal);
    expect(sessionOffset.startedAt, sessionZ.startedAt);
    expect(sessionOffset.endedAt, sessionZ.endedAt);
  });

  test('ApiService.parseLatestTelemetryJson returns null on NO_DATA and parses valid telemetry', () {
    expect(
      ApiService.parseLatestTelemetryJson({
        'status': 'NO_DATA',
        'data': null,
        'message': 'Chưa có dữ liệu từ thiết bị',
      }),
      isNull,
    );
    expect(
      ApiService.parseLatestTelemetryJson({'data': null}),
      isNull,
    );
    expect(
      ApiService.parseLatestTelemetryJson(<String, dynamic>{}),
      isNull,
    );
    expect(
      ApiService.parseLatestTelemetryJson({'moisture': 58.0}),
      isNull,
    );
    expect(
      ApiService.parseLatestTelemetryJson({
        'data': {'moisture': 58.0},
      }),
      isNull,
    );
    final wrapped = ApiService.parseLatestTelemetryJson({
      'status': 'OK',
      'data': {
        'id': 12,
        'device_id': 'ESP32_SOIL_01',
        'moisture': 58.0,
        'temperature': 27.0,
        'ec': 800.0,
        'ph': 6.5,
        'nitrogen': 40.0,
        'phosphorus': 24.0,
        'potassium': 60.0,
        'created_at': '2026-12-04T09:00:00+00:00',
      },
    });
    expect(wrapped, isNotNull);
    expect(wrapped!.id, 12);
    expect(wrapped.moisture, 58.0);
    final parsed = ApiService.parseLatestTelemetryJson({
      'id': 12,
      'device_id': 'ESP32_SOIL_01',
      'moisture': 58.0,
      'temperature': 27.0,
      'ec': 800.0,
      'ph': 6.5,
      'nitrogen': 40.0,
      'phosphorus': 24.0,
      'potassium': 60.0,
      'created_at': '2026-12-04T09:00:00+00:00',
    });
    expect(parsed, isNotNull);
    expect(parsed!.id, 12);
    expect(parsed.moisture, 58.0);
  });

  test('QrMatrix.encode and buildWifiQrString generate valid QR matrix with finder patterns', () {
    final payload = buildWifiQrString('SmartSoil-Setup-A1B2', 'SmartSoil2026');
    expect(payload, 'WIFI:T:WPA;S:SmartSoil-Setup-A1B2;P:SmartSoil2026;;');

    final escaped = buildWifiQrString('Farm;A:1,2\\3', 'p;a:s,s\\w');
    expect(escaped, r'WIFI:T:WPA;S:Farm\;A\:1\,2\\3;P:p\;a\:s\,s\\w;;');

    final openNet = buildWifiQrString('OpenFarm', '');
    expect(openNet, 'WIFI:T:nopass;S:OpenFarm;;');

    final qr = QrMatrix.encode(payload);
    expect(qr.size, greaterThanOrEqualTo(21));
    expect(qr.modules.length, qr.size);
    for (final row in qr.modules) {
      expect(row.length, qr.size);
    }

    // Kiểm tra 3 góc finder pattern 7x7 (viền ngoài đậm, tâm 3x3 đậm, rãnh trắng ở khoảng cách 1)
    void expectFinderAt(int top, int left) {
      for (int dr = 0; dr < 7; dr++) {
        for (int dc = 0; dc < 7; dc++) {
          final isOuter = dr == 0 || dr == 6 || dc == 0 || dc == 6;
          final isCenter = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          expect(qr.isDark(top + dr, left + dc), isOuter || isCenter);
        }
      }
    }

    expectFinderAt(0, 0);
    expectFinderAt(0, qr.size - 7);
    expectFinderAt(qr.size - 7, 0);

    // Payload tối đa 32-byte SSID + 63-byte pass (113 byte) vẫn mã hóa được qua V6-L
    final longPayload = buildWifiQrString('S' * 32, 'P' * 63);
    final longQr = QrMatrix.encode(longPayload);
    expect(longQr.size, 41);
    expect(longQr.version, 6);
  });

  test('WifiOverview.fromJson parses saved networks, RSSI, commands, and +00:00 UTC timestamps', () {
    final overview = WifiOverview.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'wifi_status': {
        'connected_ssid': 'Farm_2.4G',
        'rssi': -58,
        'ap_ssid': 'SmartSoil-Setup-A1B2',
        'updated_at': '2026-12-11T08:00:00+00:00',
        'saved_networks': [
          {'ssid': 'Farm_2.4G', 'rssi': -58, 'is_connected': true},
          {'ssid': 'Backup_WiFi', 'rssi': -72, 'is_connected': false},
        ],
      },
      'active_command': {
        'id': 14,
        'device_id': 'ESP32_SOIL_01',
        'action': 'switch',
        'ssid': 'NewFarm_2.4G',
        'confirm_disconnect': false,
        'status': 'in_progress',
        'created_at': '2026-12-11T08:01:00+00:00',
        'expires_at': '2026-12-11T08:11:00Z',
        'acked_at': null,
      },
      'recent_commands': [
        {
          'id': 13,
          'device_id': 'ESP32_SOIL_01',
          'action': 'switch',
          'ssid': 'WrongPass_Net',
          'status': 'failed',
          'error_code': 'auth_fail',
          'created_at': '2026-12-11T07:50:00+00:00',
          'expires_at': '2026-12-11T08:00:00+00:00',
          'acked_at': '2026-12-11T07:50:20+00:00',
        },
      ],
    });

    expect(overview.deviceId, 'ESP32_SOIL_01');
    expect(overview.wifiStatus?.connectedSsid, 'Farm_2.4G');
    expect(overview.wifiStatus?.rssi, -58);
    expect(overview.wifiStatus?.apSsid, 'SmartSoil-Setup-A1B2');
    expect(overview.wifiStatus?.savedNetworks.length, 2);
    expect(overview.wifiStatus?.savedNetworks.first.isConnected, isTrue);
    expect(
      overview.wifiStatus?.updatedAt,
      DateTime.utc(2026, 12, 11, 8, 0, 0).toLocal(),
    );
    expect(overview.activeCommand?.id, 14);
    expect(overview.activeCommand?.status, 'in_progress');
    expect(
      overview.activeCommand?.createdAt,
      DateTime.utc(2026, 12, 11, 8, 1, 0).toLocal(),
    );
    expect(
      overview.activeCommand?.expiresAt,
      DateTime.utc(2026, 12, 11, 8, 11, 0).toLocal(),
    );
    expect(overview.recentCommands.first.friendlyErrorVi, contains('Sai mật khẩu'));
  });

  testWidgets('ControlTab renders WifiControlCard cleanly on 360x640 without overflow',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    final wifiOverview = WifiOverview.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'wifi_status': {
        'connected_ssid': 'VuonSauRieng_2.4G',
        'rssi': -61,
        'ap_ssid': 'SmartSoil-Setup-9F2A',
        'saved_networks': [
          {'ssid': 'VuonSauRieng_2.4G', 'rssi': -61, 'is_connected': true},
        ],
      },
      'recent_commands': const [],
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: ControlTab(
            hasActiveDevice: true,
            controlState: null,
            isControlBusy: false,
            wifiOverview: wifiOverview,
            isWifiBusy: false,
            onDeviceCommand: (String _, int? _, bool _, String _) async {},
            onWifiCommand: (String _, String _, String? _, bool _) async => true,
            onRefresh: () async {},
          ),
        ),
      ),
    );

    expect(find.byKey(const Key('device-row-wifi')), findsOneWidget);
    expect(find.textContaining('VuonSauRieng_2.4G'), findsOneWidget);

    await tester.tap(find.byKey(const Key('device-row-wifi')));
    await tester.pumpAndSettle();
    expect(find.byType(WifiControlCard), findsOneWidget);

    await tester.tap(find.text('Quản lý Wi-Fi ESP32'));
    await tester.pumpAndSettle();

    final qrBtn = find.text('Cài đặt Wi-Fi khi ESP32 ngoại tuyến (QR)');
    await tester.ensureVisible(qrBtn);
    await tester.pumpAndSettle();
    expect(find.text('Thêm sẵn'), findsOneWidget);
    expect(find.text('Đổi ngay'), findsOneWidget);
    expect(find.text('Quên'), findsOneWidget);

    await tester.tap(qrBtn);
    await tester.pumpAndSettle();
    expect(find.byType(QrCodeView), findsOneWidget);
    expect(find.text('Mở Cài đặt Wi-Fi'), findsOneWidget);
  });

  testWidgets('OverviewTab shows zone target-crop evaluation card and empty-land card',
      (tester) async {
    final sampleSoil = SoilData(
      id: 21,
      deviceId: 'ESP32_SOIL_01',
      moisture: 60.0,
      temperature: 27.0,
      ec: 820,
      ph: 6.3,
      nitrogen: 50,
      phosphorus: 30,
      potassium: 95,
      createdAt: DateTime.now(),
    );
    final aiWithTarget = AiRecommendation.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'ai_evaluation': {
        'overall_title': 'Đất tốt',
        'risk_level': 'LOW',
        'soil_health': {'health_score': 82.0, 'code': 'GOOD'},
        'target_crop_evaluation': {
          'crop_id': 'durian',
          'crop_vi': 'Sầu riêng',
          'suitability_score': 0.86,
          'confidence_percent': 86.0,
          'recommended': true,
          'recommendation_tier': 'HIGH_SUITABILITY',
          'tier_label_vi': 'Phù hợp tốt',
          'advisory_vi': 'Đất rất phù hợp cho sầu riêng.',
        },
      },
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: OverviewTab(
            latestData: sampleSoil,
            aiRecommendation: aiWithTarget,
            activeZone: const FarmZoneItem(
              id: 1,
              farmId: 1,
              farmName: 'Vườn chính',
              name: 'Lô A',
              cropType: 'durian',
            ),
            isLoading: false,
            isAutoRefresh: false,
            errorMessage: null,
            completedActionKeys: const {},
            onToggleActionStep: (_) {},
            onRefresh: () async {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.textContaining('Sầu riêng · Phù hợp tốt'), findsOneWidget);
    expect(find.text('86%'), findsOneWidget);

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: OverviewTab(
            latestData: sampleSoil,
            aiRecommendation: AiRecommendation.fromJson({
              'health_score': 78.0,
              'risk_level': 'LOW',
              'summary': 'Đất ổn định.',
              'recommended_crops': const [],
            }),
            activeZone: const FarmZoneItem(
              id: 2,
              farmId: 1,
              farmName: 'Vườn chính',
              name: 'Lô B',
              cropType: null,
            ),
            isLoading: false,
            isAutoRefresh: false,
            errorMessage: null,
            completedActionKeys: const {},
            onToggleActionStep: (_) {},
            onRefresh: () async {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.text('Đất trống — AI gợi ý cây phù hợp'), findsOneWidget);
  });

  testWidgets('SoilMapScreen defaults to Tất cả các lô scope pill when zones exist',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: const Scaffold(
          body: SoilMapScreen(
            deviceId: 'ESP32_SOIL_01',
            embeddedInTab: true,
            autoLoadOnInit: false,
            enableTileLayer: false,
            cachedZones: [
              FarmZoneItem(
                id: 1,
                farmId: 1,
                farmName: 'Vườn chính',
                name: 'Lô A',
                cropType: 'durian',
              ),
              FarmZoneItem(
                id: 2,
                farmId: 1,
                farmName: 'Vườn chính',
                name: 'Lô B',
                cropType: 'coffee_robusta',
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('map-scope-pill')), findsOneWidget);
    expect(find.text('Tất cả các lô (2)'), findsOneWidget);
  });

  testWidgets('QrCodeView shows safe fallback instead of throwing on >134 byte input',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: QrCodeView(data: 'A' * 200, size: 180),
        ),
      ),
    );
    expect(find.text('Chuỗi QR quá dài'), findsOneWidget);
  });
}
