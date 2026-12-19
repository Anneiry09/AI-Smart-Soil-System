import 'dart:async';
import 'dart:convert';
import 'dart:io';

import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:latlong2/latlong.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';

void main() {
  late AuthStorage storage;
  late bool onUnauthorizedCalled;

  AuthUser sampleUser() => const AuthUser(
        id: 7,
        email: 'farmer@example.com',
        fullName: 'Nông dân A',
        role: 'USER',
        isActive: true,
      );

  setUp(() async {
    onUnauthorizedCalled = false;
    storage = AuthStorage.inMemory();
    await storage.saveSession(
      accessToken: 'expired_access_token',
      refreshToken: 'valid_refresh_token',
      user: sampleUser(),
    );
    ApiService.configureAuth(
      storage: storage,
      onUnauthorized: () {
        onUnauthorizedCalled = true;
      },
    );
  });

  tearDown(() {
    ApiService.clientOverride = null;
    ApiService.configureAuth(
      storage: AuthStorage.inMemory(),
      onUnauthorized: null,
    );
  });

  test('refresh network failure does not wipe session or call onUnauthorized', () async {
    ApiService.clientOverride = MockClient((request) async {
      if (request.url.path.endsWith('/auth/refresh')) {
        throw const SocketException('No route to host');
      }
      return http.Response(json.encode({'detail': 'Token expired'}), 401);
    });

    Object? caught;
    try {
      await ApiService.fetchCurrentUser();
    } catch (e) {
      caught = e;
    }

    expect(caught, isA<SocketException>());
    expect(ApiService.isNetworkOfflineError(caught!), isTrue);
    expect(await storage.readRefreshToken(), 'valid_refresh_token');
    expect(await storage.readAccessToken(), 'expired_access_token');
    expect((await storage.readUser())?.email, 'farmer@example.com');
    expect(onUnauthorizedCalled, isFalse);
  });

  test('refresh timeout failure does not wipe session or call onUnauthorized', () async {
    ApiService.clientOverride = MockClient((request) async {
      if (request.url.path.endsWith('/auth/refresh')) {
        throw TimeoutException('Refresh timed out');
      }
      return http.Response(json.encode({'detail': 'Token expired'}), 401);
    });

    Object? caught;
    try {
      await ApiService.fetchCurrentUser();
    } catch (e) {
      caught = e;
    }

    expect(caught, isA<SocketException>());
    expect(ApiService.isNetworkOfflineError(caught!), isTrue);
    expect(await storage.readRefreshToken(), 'valid_refresh_token');
    expect(await storage.readAccessToken(), 'expired_access_token');
    expect(onUnauthorizedCalled, isFalse);
  });

  test('refresh real 401 wipes session and triggers onUnauthorized', () async {
    ApiService.clientOverride = MockClient((request) async {
      if (request.url.path.endsWith('/auth/refresh')) {
        return http.Response(
          json.encode({'detail': 'Refresh token revoked'}),
          401,
        );
      }
      return http.Response(json.encode({'detail': 'Token expired'}), 401);
    });

    await expectLater(
      ApiService.fetchCurrentUser(),
      throwsA(isA<Exception>()),
    );

    expect(await storage.readAccessToken(), isNull);
    expect(await storage.readRefreshToken(), isNull);
    expect(await storage.readUser(), isNull);
    expect(onUnauthorizedCalled, isTrue);
  });

  test('refresh 500 preserves session while retry 401 wipes session', () async {
    // 500 on /auth/refresh -> treated as networkError, session stays intact
    ApiService.clientOverride = MockClient((request) async {
      if (request.url.path.endsWith('/auth/refresh')) {
        return http.Response('Internal Server Error', 500);
      }
      return http.Response(json.encode({'detail': 'Token expired'}), 401);
    });

    await expectLater(
      ApiService.fetchCurrentUser(),
      throwsA(isA<SocketException>()),
    );
    expect(await storage.readRefreshToken(), 'valid_refresh_token');
    expect(onUnauthorizedCalled, isFalse);

    // Refresh succeeds, but retried request still returns 401 -> clears session
    ApiService.clientOverride = MockClient((request) async {
      if (request.url.path.endsWith('/auth/refresh')) {
        return http.Response(
          json.encode({
            'access_token': 'new_access_token',
            'refresh_token': 'new_refresh_token',
          }),
          200,
        );
      }
      return http.Response(json.encode({'detail': 'Account disabled'}), 401);
    });

    await expectLater(
      ApiService.fetchCurrentUser(),
      throwsA(isA<Exception>()),
    );
    expect(await storage.readAccessToken(), isNull);
    expect(await storage.readRefreshToken(), isNull);
    expect(onUnauthorizedCalled, isTrue);
  });

  test('tryRefreshSessionForSync handles networkError vs unauthorized vs success', () async {
    // 1. Network error -> returns false, session stays intact
    ApiService.clientOverride = MockClient((request) async {
      throw const SocketException('Offline');
    });
    expect(await ApiService.tryRefreshSessionForSync(), isFalse);
    expect(await storage.readRefreshToken(), 'valid_refresh_token');
    expect(onUnauthorizedCalled, isFalse);

    // 2. Success -> returns true and updates tokens
    ApiService.clientOverride = MockClient((request) async {
      expect(request.url.path, endsWith('/auth/refresh'));
      return http.Response(
        json.encode({
          'access_token': 'fresh_access_token',
          'refresh_token': 'fresh_refresh_token',
        }),
        200,
      );
    });
    expect(await ApiService.tryRefreshSessionForSync(), isTrue);
    expect(await storage.readAccessToken(), 'fresh_access_token');
    expect(await storage.readRefreshToken(), 'fresh_refresh_token');
    expect(onUnauthorizedCalled, isFalse);

    // 3. Unauthorized 401 -> returns false, clears session and notifies
    ApiService.clientOverride = MockClient((request) async {
      return http.Response(json.encode({'detail': 'Invalid token'}), 401);
    });
    expect(await ApiService.tryRefreshSessionForSync(), isFalse);
    expect(await storage.readAccessToken(), isNull);
    expect(await storage.readRefreshToken(), isNull);
    expect(onUnauthorizedCalled, isTrue);
  });

  test('syncOfflineBatches posts payload and parses response', () async {
    Map<String, dynamic>? capturedBody;
    String? capturedAuthHeader;

    ApiService.clientOverride = MockClient((request) async {
      expect(request.method, 'POST');
      expect(request.url.path, endsWith('/telemetry/offline-sync'));
      capturedAuthHeader = request.headers['Authorization'];
      capturedBody = Map<String, dynamic>.from(
        json.decode(request.body) as Map,
      );
      return http.Response(
        json.encode({
          'total': 1,
          'synced': 1,
          'duplicates': 0,
          'rejected': 0,
          'failed': 0,
          'results': [
            {
              'client_batch_uuid': '11111111-1111-4111-8111-111111111111',
              'status': 'SYNCED',
              'batch_id': 42,
              'telemetry_record_id': 99,
            },
          ],
        }),
        200,
      );
    });

    final batches = [
      {
        'client_batch_uuid': '11111111-1111-4111-8111-111111111111',
        'device_id': 'ESP32_FIELD_01',
        'measured_at': '2026-12-19T12:00:00Z',
        'raw_samples': [
          {
            'moisture': 45.2,
            'temperature': 27.5,
            'ec': 320.0,
            'ph': 6.4,
            'nitrogen': 40.0,
            'phosphorus': 22.0,
            'potassium': 55.0,
          },
        ],
      },
    ];

    final res = await ApiService.syncOfflineBatches(batches);
    expect(capturedAuthHeader, 'Bearer expired_access_token');
    expect(capturedBody?['batches'], isA<List>());
    expect((capturedBody?['batches'] as List).length, 1);
    expect(res['synced'], 1);
    expect((res['results'] as List).first['status'], 'SYNCED');
  });

  test('fetchAllZones preserves boundary_geojson from server response', () async {
    final polygon = {
      'type': 'Polygon',
      'coordinates': [
        [
          [105.80, 21.02],
          [105.81, 21.02],
          [105.81, 21.03],
          [105.80, 21.02],
        ],
      ],
    };

    ApiService.clientOverride = MockClient((request) async {
      expect(request.url.path, endsWith('/farms/zones'));
      return http.Response.bytes(
        utf8.encode(
          json.encode([
            {
              'id': 12,
              'farm_id': 3,
              'farm_name': 'Vườn Sầu Riêng',
              'name': 'Lô A1',
              'area_m2': 1250.5,
              'boundary_geojson': polygon,
            },
          ]),
        ),
        200,
        headers: {'content-type': 'application/json; charset=utf-8'},
      );
    });

    final zones = await ApiService.fetchAllZones();
    expect(zones, hasLength(1));
    expect(zones.first.id, 12);
    expect(zones.first.boundaryGeojson, equals(polygon));
    expect(zones.first.boundaryPoints, hasLength(4));
    expect(zones.first.boundaryPoints.first, const LatLng(21.02, 105.80));
  });

  test('OwnedDevice and FarmZoneItem preserve calibrationConfig and boundaryGeojson through JSON round-trip', () {
    final device = OwnedDevice.fromJson({
      'id': 5,
      'device_id': 'ESP32_FIELD_01',
      'name': 'Máy đo lô A',
      'zone_id': 12,
      'firmware_version': '2.1.0',
      'deployment_mode': 'PORTABLE',
      'latitude': 21.0285,
      'longitude': 105.8542,
      'is_measuring': false,
      'is_active': true,
      'is_online': true,
      'last_seen_at': '2026-12-19T10:00:00Z',
      'claimed_at': '2026-12-01T08:30:00Z',
      'calibration_config': {
        'ph_offset': 0.25,
        'ph_scale': 1.0,
        'ec_scale': 1.05,
        'moisture_offset': -1.2,
      },
    });

    final summary = MyDevicesSummary(
      devices: [device],
      hasHistoricalData: true,
      historicalFarmCount: 2,
      historicalRecordCount: 48,
    );
    final summaryRoundTrip = MyDevicesSummary.fromJson(
      json.decode(json.encode(summary.toJson())) as Map<String, dynamic>,
    );
    expect(summaryRoundTrip.hasHistoricalData, isTrue);
    expect(summaryRoundTrip.historicalFarmCount, 2);
    expect(summaryRoundTrip.historicalRecordCount, 48);
    expect(summaryRoundTrip.devices, hasLength(1));

    final devRoundTrip = summaryRoundTrip.devices.first;
    expect(devRoundTrip.deviceId, 'ESP32_FIELD_01');
    expect(devRoundTrip.calibrationConfig, {
      'ph_offset': 0.25,
      'ph_scale': 1.0,
      'ec_scale': 1.05,
      'moisture_offset': -1.2,
    });

    final zone = FarmZoneItem.fromJson({
      'id': 12,
      'farm_id': 3,
      'farm_name': 'Vườn Sầu Riêng',
      'name': 'Lô A1',
      'area_m2': 1500.0,
      'boundary_geojson': {
        'type': 'Polygon',
        'coordinates': [
          [
            [105.80, 21.02],
            [105.81, 21.02],
            [105.81, 21.03],
            [105.80, 21.02],
          ],
        ],
      },
    });

    final zoneRoundTrip = FarmZoneItem.fromJson(
      json.decode(json.encode(zone.toJson())) as Map<String, dynamic>,
    );
    expect(zoneRoundTrip.id, 12);
    expect(zoneRoundTrip.farmId, 3);
    expect(zoneRoundTrip.farmName, 'Vườn Sầu Riêng');
    expect(zoneRoundTrip.name, 'Lô A1');
    expect(zoneRoundTrip.areaM2, 1500.0);
    expect(zoneRoundTrip.boundaryGeojson?['type'], 'Polygon');
    expect(zoneRoundTrip.boundaryPoints, hasLength(4));
    expect(zoneRoundTrip.boundaryPoints[2], const LatLng(21.03, 105.81));

    final multiPolyZone = FarmZoneItem.fromJson({
      'id': 13,
      'farm_id': 3,
      'farm_name': 'Vườn Cà Phê',
      'name': 'Lô B2',
      'boundary_geojson': {
        'type': 'MultiPolygon',
        'coordinates': [
          [
            [
              [108.01, 12.68],
              [108.02, 12.68],
              [108.02, 12.69],
              [108.01, 12.68],
            ],
          ],
        ],
      },
    });
    expect(multiPolyZone.boundaryPoints, hasLength(4));
    expect(multiPolyZone.boundaryPoints.first, const LatLng(12.68, 108.01));
  });
}
