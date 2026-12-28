import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';

class _InMemoryAuthStorage extends AuthStorage {
  String? _accessToken = 'test-token';
  String? _refreshToken = 'test-refresh';
  String? _activeDeviceId = 'ESP32_SOIL_01';

  @override
  Future<String?> readAccessToken() async => _accessToken;

  @override
  Future<String?> readRefreshToken() async => _refreshToken;

  @override
  Future<void> saveTokens({
    required String accessToken,
    String? refreshToken,
  }) async {
    _accessToken = accessToken;
    if (refreshToken != null) _refreshToken = refreshToken;
  }

  @override
  Future<void> clearSession() async {
    _accessToken = null;
    _refreshToken = null;
  }

  @override
  Future<String?> readActiveDeviceId() async => _activeDeviceId;

  @override
  Future<void> saveActiveDeviceId(String? deviceId) async {
    _activeDeviceId = deviceId;
  }
}

void main() {
  setUp(() {
    ApiService.configureAuth(storage: _InMemoryAuthStorage());
  });

  tearDown(() {
    ApiService.clientOverride = null;
    AppToast.resetForTest();
  });

  testWidgets(
    'Creating empty zone in Map -> Lô vườn syncs immediately to Map selection and Device tab without snapping back to lô 2',
    (tester) async {
      // Simulate server state starting with 1 zone ("lô 2", id=2) that already has 1 point.
      final serverZones = <Map<String, dynamic>>[
        {
          'id': 2,
          'farm_id': 1,
          'farm_name': 'Vườn chính',
          'name': 'lô 2',
          'crop_type': 'durian',
          'soil_type': null,
          'active_season': null,
        },
      ];
      int nextZoneId = 5;

      ApiService.clientOverride = MockClient((req) async {
          await Future<void>.delayed(const Duration(milliseconds: 30));
          final path = req.url.path;
          final method = req.method.toUpperCase();

          if (path.endsWith('/devices/my')) {
            return http.Response(
              jsonEncode({
                'devices': [
                  {
                    'id': 1,
                    'device_id': 'ESP32_SOIL_01',
                    'name': 'ESP32_SOIL_01',
                    'is_online': true,
                    'is_measuring': false,
                  },
                ],
                'has_historical_data': true,
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.endsWith('/farms/zones') && method == 'GET') {
            return http.Response(
              jsonEncode(serverZones),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.endsWith('/farms/zones/quick') && method == 'POST') {
            final body = jsonDecode(req.body) as Map<String, dynamic>;
            final created = {
              'id': nextZoneId++,
              'farm_id': 1,
              'farm_name': 'Vườn chính',
              'name': body['name'],
              'crop_type': body['crop_type'],
              'soil_type': body['soil_type'],
              'active_season': null,
            };
            serverZones.add(created);
            return http.Response(
              jsonEncode(created),
              201,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.contains('/survey-area')) {
            final zoneIdParam = req.url.queryParameters['zone_id'];
            // Only zone 2 has a point; new zone (id=5) has 0 points.
            final hasPoints = zoneIdParam == null || zoneIdParam == '2';
            return http.Response(
              jsonEncode({
                'metric': req.url.queryParameters['metric'] ?? 'health_score',
                'sample_count': hasPoints ? 1 : 0,
                'area_m2': hasPoints ? 7.1 : 0.0,
                'hull_type': hasPoints ? 'single_point_buffer' : 'empty',
                'points': hasPoints
                    ? [
                        {
                          'batch_id': 101,
                          'telemetry_record_id': 201,
                          'lat': 10.9032,
                          'lon': 106.7532,
                          'accuracy_m': 4.5,
                          'coord_source': 'gps_filtered',
                          'measured_at': '2026-12-28T06:00:00Z',
                          'metrics': {
                            'moisture': 45.0,
                            'temperature': 29.0,
                            'ec': 650.0,
                            'ph': 6.4,
                            'nitrogen': 55.0,
                            'phosphorus': 35.0,
                            'potassium': 110.0,
                          },
                          'ai_summary': {'health_score': 82},
                          'point_label': 'Điểm 1',
                        },
                      ]
                    : [],
                'voronoi_cells': [],
                'outlier_batch_ids': [],
                'zone_areas': [],
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.endsWith('/batches/unlocated')) {
            return http.Response('[]', 200);
          }
          if (path.contains('/map-summary')) {
            return http.Response(
              jsonEncode({
                'zone_id': 5,
                'zone_name': 'Lô sóng thần - Dĩ An',
                'area_m2': 0.0,
                'boundary_locked': false,
                'boundary_source': 'auto',
                'points': [],
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.endsWith('/telemetry/latest')) {
            return http.Response(
              jsonEncode({
                'id': 201,
                'device_id': 'ESP32_SOIL_01',
                'moisture': 45.0,
                'temperature': 29.0,
                'ec': 650.0,
                'ph': 6.4,
                'nitrogen': 55.0,
                'phosphorus': 35.0,
                'potassium': 110.0,
                'timestamp': '2026-12-28T06:00:00Z',
                'is_online': true,
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.endsWith('/telemetry/history')) {
            return http.Response(
              jsonEncode({'items': [], 'total': 0, 'page': 1, 'page_size': 10}),
              200,
            );
          }
          if (path.endsWith('/control')) {
            return http.Response(
              jsonEncode({
                'device_id': 'ESP32_SOIL_01',
                'mode': 'OFF',
                'is_measuring': false,
                'is_online': true,
                'collected_in_batch': 0,
                'batch_size': 10,
              }),
              200,
            );
          }
          if (path.endsWith('/wifi')) {
            return http.Response(
              jsonEncode({
                'device_id': 'ESP32_SOIL_01',
                'saved_networks': [],
                'recent_commands': [],
              }),
              200,
            );
          }
          if (path.contains('/recommendations/')) {
            return http.Response(
              jsonEncode({
                'device_id': 'ESP32_SOIL_01',
                'evaluation_id': 99,
                'health_score': 82,
                'risk_level': 'LOW',
                'overall_title': 'Đất ổn định',
                'overall_summary': 'Thông số ổn định.',
                'action_plan': [],
              }),
              200,
              headers: {'content-type': 'application/json; charset=utf-8'},
            );
          }
          if (path.endsWith('/soil-ai/stages')) {
            return http.Response(
              jsonEncode({'stages': [], 'soil_texture_presets': []}),
              200,
            );
          }
          return http.Response('{}', 200);
        });

      final user = AuthUser(
        id: 1,
        email: 'farmer@smartsoil.vn',
        fullName: 'An',
        role: 'USER',
        isActive: true,
        hasPassword: true,
        emailVerified: true,
        phoneVerified: true,
        preferredOtpChannel: 'email',
      );

      final initialLatest = SoilData.fromJson({
        'id': 201,
        'device_id': 'ESP32_SOIL_01',
        'moisture': 45.0,
        'temperature': 29.0,
        'ec': 650.0,
        'ph': 6.4,
        'nitrogen': 55.0,
        'phosphorus': 35.0,
        'potassium': 110.0,
        'timestamp': '2026-12-28T06:00:00Z',
        'is_online': true,
      });

      final initialZone2 = const FarmZoneItem(
        id: 2,
        farmId: 1,
        farmName: 'Vườn chính',
        name: 'lô 2',
        cropType: 'durian',
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: AppShellScreen(
            enableAutoFetch: true,
            currentUser: user,
            initialOwnedDevices: [
              OwnedDevice.fromJson({
                'id': 1,
                'device_id': 'ESP32_SOIL_01',
                'name': 'ESP32_SOIL_01',
                'is_online': true,
                'is_measuring': false,
              }),
            ],
            initialZones: [initialZone2],
            initialLatest: initialLatest,
            initialControl: DeviceControlState.fromJson({
              'device_id': 'ESP32_SOIL_01',
              'mode': 'OFF',
              'is_measuring': false,
              'is_online': true,
              'collected_in_batch': 0,
              'batch_size': 10,
            }),
          ),
        ),
      );
      await tester.pump(const Duration(milliseconds: 200));
      await tester.pump(const Duration(milliseconds: 200));

      // 1. Open Bản đồ tab -> Lô vườn sub-tab
      await tester.tap(find.text('Bản đồ'));
      await tester.pump(const Duration(milliseconds: 200));
      await tester.pump(const Duration(milliseconds: 200));

      await tester.tap(find.byKey(const Key('map-subtab-zones')));
      await tester.pump(const Duration(milliseconds: 200));

      // 2. Create new zone "Lô sóng thần - Dĩ An" (0 survey points)
      await tester.tap(find.byKey(const Key('zones-tab-create-btn')));
      await tester.pumpAndSettle();

      await tester.enterText(
        find.byKey(const Key('zone-editor-name-field')),
        'Lô sóng thần - Dĩ An',
      );
      await tester.ensureVisible(
        find.byKey(const Key('zone-editor-save-btn')),
      );
      await tester.tap(find.byKey(const Key('zone-editor-save-btn')));
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pump(const Duration(milliseconds: 250));

      // Verify both zones appear in Lô vườn (2) and new zone stays selected
      expect(find.text('Lô vườn (2)'), findsOneWidget);
      expect(find.text('Lô sóng thần - Dĩ An'), findsOneWidget);

      // Dismiss top toast overlay before tapping top subtab bar
      AppToast.dismiss();
      await tester.pump(const Duration(milliseconds: 200));

      // 3. Switch to Bản đồ sub-tab and select "Lô sóng thần - Dĩ An" in map scope picker
      await tester.tap(find.byKey(const Key('map-subtab-map')));
      await tester.pump(const Duration(milliseconds: 200));

      await tester.tap(find.byKey(const Key('map-scope-pill')));
      await tester.pumpAndSettle();
      await tester.tap(find.text('Lô sóng thần - Dĩ An').last);
      // Frame 1 (10ms): intermediate UI renders while silent _loadData is in-flight (30ms).
      await tester.pump(const Duration(milliseconds: 10));
      // Frame 2 (200ms): silent _loadData completes — must NOT snap back to "lô 2"!
      await tester.pump(const Duration(milliseconds: 200));
      await tester.pump(const Duration(milliseconds: 200));

      // MUST stay on "Lô sóng thần - Dĩ An" (NOT snapped back to "lô 2"!)
      expect(
        find.descendant(
          of: find.byKey(const Key('map-scope-pill')),
          matching: find.text('Lô sóng thần - Dĩ An'),
        ),
        findsOneWidget,
      );
      // MUST show empty-zone hint banner on the map
      expect(find.byKey(const Key('map-empty-zone-banner')), findsOneWidget);

      // 4. Switch to Thiết bị tab -> MUST show "Lô sóng thần - Dĩ An" and "2 lô"
      await tester.tap(find.text('Thiết bị'));
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pump(const Duration(milliseconds: 250));

      expect(find.textContaining('Lô sóng thần - Dĩ An'), findsOneWidget);
      expect(find.textContaining('2 lô'), findsOneWidget);

      // Tap "Lô đang đo" row -> ZonePickerSheet MUST list BOTH lô 2 and Lô sóng thần - Dĩ An
      await tester.tap(find.text('Lô đang đo:'));
      await tester.pumpAndSettle();
      expect(find.text('Chọn lô vườn đang làm việc'), findsOneWidget);
      expect(find.text('lô 2'), findsOneWidget);
      expect(find.text('Lô sóng thần - Dĩ An'), findsOneWidget);

      // Close sheet
      await tester.tap(find.byIcon(Icons.close_rounded));
      await tester.pumpAndSettle();

      // 5. Tap "Quản lý lô vườn & cây trồng" in Thiết bị -> jumps straight to Bản đồ -> Lô vườn
      await tester.tap(find.byKey(const Key('device-row-zones')));
      await tester.pump(const Duration(milliseconds: 250));
      await tester.pump(const Duration(milliseconds: 250));

      expect(find.byKey(const Key('zones-tab-create-btn')), findsOneWidget);
      expect(find.text('Lô vườn (2)'), findsOneWidget);

      // 6. On Map tab, choose "Tất cả các lô" -> MUST keep "Lô sóng thần - Dĩ An" as Lô đang đo
      await tester.tap(find.byKey(const Key('map-subtab-map')));
      await tester.pump(const Duration(milliseconds: 200));
      await tester.tap(find.byKey(const Key('map-scope-pill')));
      await tester.pumpAndSettle();
      await tester.tap(find.byKey(const Key('map-scope-all-zones')));
      await tester.pump(const Duration(milliseconds: 250));

      await tester.tap(find.text('Thiết bị'));
      await tester.pump(const Duration(milliseconds: 250));
      expect(find.textContaining('Lô sóng thần - Dĩ An'), findsOneWidget);

      // Cleanly unmount to cancel periodic timers before test finishes
      await tester.pumpWidget(const SizedBox.shrink());
      await tester.pump(const Duration(milliseconds: 50));
    },
  );
}
