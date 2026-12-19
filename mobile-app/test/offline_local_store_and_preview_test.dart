import 'dart:io';
import 'dart:math';

import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/offline_models.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/models/survey_map.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/offline_soil_preview.dart';

OfflineRawSample _makeSample({
  double moisture = 48.0,
  double temperature = 27.5,
  double ec = 780.0,
  double ph = 6.5,
  double? nitrogen = 42.0,
  double? phosphorus = 28.0,
  double? potassium = 110.0,
  DateTime? capturedAtUtc,
}) {
  return OfflineRawSample(
    moisture: moisture,
    temperature: temperature,
    ec: ec,
    ph: ph,
    nitrogen: nitrogen,
    phosphorus: phosphorus,
    potassium: potassium,
    capturedAtUtc: capturedAtUtc ?? DateTime.utc(2026, 12, 20, 8, 30, 0),
  );
}

OfflineBatchRecord _makeBatch({
  required String uuid,
  required int userId,
  String deviceId = 'ESP32_SOIL_01',
  OfflineBatchStatus status = OfflineBatchStatus.pending,
  String? lastError,
  int? serverBatchId,
  int? serverTelemetryId,
}) {
  final now = DateTime.utc(2026, 12, 20, 8, 35, 0);
  return OfflineBatchRecord(
    clientBatchUuid: uuid,
    userId: userId,
    deviceId: deviceId,
    farmId: 10,
    zoneId: 20,
    measuredAtUtc: now,
    lat: 10.762622,
    lon: 106.660172,
    accuracyM: 6.4,
    coordSource: 'gps_filtered',
    pointLabel: 'Gốc sầu riêng #1',
    environmentLabel: 'Đất trồng thực tế',
    rawSamples: [_makeSample()],
    calibratedPreview: const {
      'moisture': 48.0,
      'temperature': 27.5,
      'ec': 780.0,
      'ph': 6.5,
      'nitrogen': 42.0,
      'phosphorus': 28.0,
      'potassium': 110.0,
    },
    status: status,
    retryCount: 0,
    lastError: lastError,
    serverBatchId: serverBatchId,
    serverTelemetryId: serverTelemetryId,
    createdAtUtc: now,
    updatedAtUtc: now,
  );
}

void main() {
  late Directory tempDir;
  late OfflineLocalStore store;

  setUp(() {
    tempDir = Directory.systemTemp.createTempSync('smart_soil_offline_');
    store = OfflineLocalStore(directoryProvider: () async => tempDir);
  });

  tearDown(() {
    if (tempDir.existsSync()) {
      tempDir.deleteSync(recursive: true);
    }
  });

  group('OfflineLocalStore & OfflineModels', () {
    test(
      'atomic write persists queue across reloads and isolates user_id',
      () async {
        final b1 = _makeBatch(
          uuid: '11111111-1111-4111-8111-111111111111',
          userId: 1,
          deviceId: 'ESP32_U1',
        );
        final b2 = _makeBatch(
          uuid: '22222222-2222-4222-8222-222222222222',
          userId: 2,
          deviceId: 'ESP32_U2',
        );

        await store.upsertBatch(b1);
        await store.upsertBatch(b2);

        // Upsert existing UUID for user 1 should update in place without duplicating
        await store.upsertBatch(b1.copyWith(pointLabel: 'Điểm cập nhật'));

        // Save user cache for user 1 and verify round-trip + isolation
        final cacheU1 = OfflineUserCache(
          userId: 1,
          ownedDevices: [
            OwnedDevice(
              id: 5,
              deviceId: 'ESP32_U1',
              name: 'Máy đo vườn 1',
              zoneId: 20,
              isMeasuring: false,
              isActive: true,
              isOnline: true,
              calibrationConfig: const {'ph_offset': 0.2, 'ec_scale': 1.05},
            ),
          ],
          zones: const [
            FarmZoneItem(
              id: 20,
              farmId: 10,
              farmName: 'Vườn A',
              name: 'Lô 1',
              areaM2: 1200.5,
            ),
          ],
          cachedSurveyPoints: [
            SurveyPointData(
              batchId: 99,
              telemetryRecordId: 199,
              lat: 10.76,
              lon: 106.66,
              accuracyM: 5.0,
              coordSource: 'gps_filtered',
              measuredAt: DateTime.utc(2026, 12, 20, 7, 0, 0),
              environmentLabel: 'Đất trồng thực tế',
              pointLabel: 'Điểm cũ',
              metrics: const {'moisture': 50.0, 'ph': 6.4},
            ),
          ],
          latestSoilData: SoilData(
            id: 199,
            deviceId: 'ESP32_U1',
            moisture: 50.0,
            temperature: 28.0,
            ec: 700.0,
            ph: 6.4,
            nitrogen: 35.0,
            phosphorus: 22.0,
            potassium: 98.0,
            createdAt: DateTime.utc(2026, 12, 20, 7, 0, 0),
          ),
          cachedAtUtc: DateTime.utc(2026, 12, 20, 8, 0, 0),
        );
        await store.saveCache(cacheU1);

        // Reload via fresh store instance pointing to the same directory
        final reloadedStore = OfflineLocalStore(
          directoryProvider: () async => tempDir,
        );
        final q1 = await reloadedStore.loadQueue(1);
        final q2 = await reloadedStore.loadQueue(2);
        final reloadedCacheU1 = await reloadedStore.loadCache(1);
        final reloadedCacheU2 = await reloadedStore.loadCache(2);

        expect(q1, hasLength(1));
        expect(q1.first.clientBatchUuid, b1.clientBatchUuid);
        expect(q1.first.pointLabel, 'Điểm cập nhật');
        expect(q1.first.status, OfflineBatchStatus.pending);

        expect(q2, hasLength(1));
        expect(q2.first.clientBatchUuid, b2.clientBatchUuid);
        expect(q2.first.deviceId, 'ESP32_U2');

        expect(reloadedCacheU1, isNotNull);
        expect(reloadedCacheU1!.ownedDevices.single.deviceId, 'ESP32_U1');
        expect(
          reloadedCacheU1.ownedDevices.single.calibrationConfig['ph_offset'],
          0.2,
        );
        expect(reloadedCacheU1.zones.single.name, 'Lô 1');
        expect(reloadedCacheU1.cachedSurveyPoints.single.batchId, 99);
        expect(reloadedCacheU1.latestSoilData?.ph, 6.4);
        expect(reloadedCacheU2, isNull);

        // Verify partitioned filenames and no lingering .tmp files
        final files = tempDir
            .listSync()
            .map((e) => e.uri.pathSegments.last)
            .toSet();
        expect(files, contains('offline_queue_u1.json'));
        expect(files, contains('offline_queue_u2.json'));
        expect(files, contains('offline_cache_u1.json'));
        expect(files.where((f) => f.endsWith('.tmp')), isEmpty);

        // Verify exact sync payload keys matching Backend OfflineBatchSyncItem
        final syncPayload = q1.first.toSyncPayloadJson();
        expect(
          syncPayload.keys.toSet(),
          equals({
            'client_batch_uuid',
            'device_id',
            'farm_id',
            'zone_id',
            'measured_at',
            'latitude',
            'longitude',
            'accuracy_m',
            'coord_source',
            'point_label',
            'environment_label',
            'raw_samples',
          }),
        );
        expect(syncPayload['latitude'], 10.762622);
        expect(syncPayload['longitude'], 106.660172);
        expect((syncPayload['measured_at'] as String).endsWith('Z'), isTrue);
        expect((syncPayload['raw_samples'] as List).length, 1);
      },
    );

    test('corrupt json file recovers cleanly without throwing', () async {
      final corruptQueue = File(
        '${tempDir.path}${Platform.pathSeparator}offline_queue_u7.json',
      );
      corruptQueue.writeAsStringSync('{"truncated": [1, 2, ');

      final corruptCache = File(
        '${tempDir.path}${Platform.pathSeparator}offline_cache_u7.json',
      );
      corruptCache.writeAsStringSync('not valid json at all!!!');

      final queue = await store.loadQueue(7);
      final cache = await store.loadCache(7);

      expect(queue, isEmpty);
      expect(cache, isNull);
    });

    test(
      'resetStuckSyncingToPending moves syncing batches back to pending while keeping rejectedOwnership and synced untouched',
      () async {
        await store.upsertBatch(
          _makeBatch(
            uuid: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1',
            userId: 3,
            status: OfflineBatchStatus.syncing,
          ),
        );
        await store.upsertBatch(
          _makeBatch(
            uuid: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2',
            userId: 3,
            status: OfflineBatchStatus.rejectedOwnership,
            lastError: 'Không thuộc quyền sở hữu',
          ),
        );
        await store.upsertBatch(
          _makeBatch(
            uuid: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3',
            userId: 3,
            status: OfflineBatchStatus.synced,
            serverBatchId: 501,
          ),
        );
        await store.upsertBatch(
          _makeBatch(
            uuid: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4',
            userId: 3,
            status: OfflineBatchStatus.failed,
            lastError: 'Server 500',
          ),
        );
        await store.upsertBatch(
          _makeBatch(
            uuid: 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa5',
            userId: 3,
            status: OfflineBatchStatus.pending,
          ),
        );

        final resetCount = await store.resetStuckSyncingToPending(3);
        expect(resetCount, 1);

        final queue = await store.loadQueue(3);
        final byId = {for (final b in queue) b.clientBatchUuid: b};

        expect(
          byId['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1']!.status,
          OfflineBatchStatus.pending,
        );
        expect(
          byId['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa2']!.status,
          OfflineBatchStatus.rejectedOwnership,
        );
        expect(
          byId['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa3']!.status,
          OfflineBatchStatus.synced,
        );
        expect(
          byId['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4']!.status,
          OfflineBatchStatus.failed,
        );
        expect(
          byId['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa5']!.status,
          OfflineBatchStatus.pending,
        );

        final removed = await store.removeSyncedBatches(3);
        expect(removed, 1);
        final afterRemove = await store.loadQueue(3);
        expect(afterRemove.length, 4);

        await store.deleteBatch(3, 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa4');
        final afterDelete = await store.loadQueue(3);
        expect(afterDelete.length, 3);

        // Verify updateBatchStatuses & inMemory store work identically
        final updated = await store.updateBatchStatuses(3, (current) {
          return current
              .map(
                (b) => b.clientBatchUuid == 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1'
                    ? b.copyWith(
                        status: OfflineBatchStatus.syncing,
                        retryCount: b.retryCount + 1,
                      )
                    : b,
              )
              .toList();
        });
        expect(
          updated
              .firstWhere(
                (b) => b.clientBatchUuid == 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaa1',
              )
              .retryCount,
          1,
        );

        final memStore = OfflineLocalStore.inMemory();
        await Future.wait([
          memStore.upsertBatch(
            _makeBatch(uuid: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb1', userId: 9),
          ),
          memStore.upsertBatch(
            _makeBatch(uuid: 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbb2', userId: 9),
          ),
        ]);
        expect((await memStore.loadQueue(9)).length, 2);
        expect(await memStore.loadQueue(10), isEmpty);
      },
    );
  });

  group('OfflineSoilPreview utilities', () {
    test(
      'generateUuidV4 matches RFC 4122 regex and generates unique values',
      () {
        final rfc4122v4 = RegExp(
          r'^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$',
        );
        final generated = <String>{};
        for (var i = 0; i < 50; i++) {
          final id = generateUuidV4();
          expect(id.length, 36);
          expect(rfc4122v4.hasMatch(id), isTrue, reason: 'Invalid UUID v4: $id');
          generated.add(id);
        }
        expect(generated.length, 50);

        // Deterministic Random injection works too
        final seeded = generateUuidV4(random: Random(42));
        expect(rfc4122v4.hasMatch(seeded), isTrue);
      },
    );

    test(
      'computeMedianRawSample filters out HARDWARE_ERROR spikes before computing median',
      () {
        final validSamples = <OfflineRawSample>[
          _makeSample(moisture: 40, temperature: 26, ec: 600, ph: 6.1, nitrogen: 30, phosphorus: 20, potassium: 90),
          _makeSample(moisture: 42, temperature: 27, ec: 620, ph: 6.2, nitrogen: 32, phosphorus: 21, potassium: 92),
          _makeSample(moisture: 44, temperature: 27, ec: 640, ph: 6.3, nitrogen: 34, phosphorus: 22, potassium: 94),
          _makeSample(moisture: 46, temperature: 28, ec: 660, ph: 6.4, nitrogen: 36, phosphorus: 23, potassium: 96),
          _makeSample(moisture: 48, temperature: 28, ec: 680, ph: 6.6, nitrogen: 38, phosphorus: 25, potassium: 100),
          _makeSample(moisture: 50, temperature: 29, ec: 700, ph: 6.7, nitrogen: 40, phosphorus: 26, potassium: 102),
          _makeSample(moisture: 52, temperature: 29, ec: 720, ph: 6.8, nitrogen: 42, phosphorus: 27, potassium: 104),
          _makeSample(moisture: 54, temperature: 30, ec: 740, ph: 6.9, nitrogen: 44, phosphorus: 28, potassium: 106),
        ];
        final corruptedSpikes = <OfflineRawSample>[
          _makeSample(moisture: 95, temperature: 79, ec: 25000, ph: 99.9, nitrogen: 999, phosphorus: 999, potassium: 999),
          _makeSample(moisture: 99, temperature: 79, ec: 25000, ph: 99.9, nitrogen: 999, phosphorus: 999, potassium: 999),
        ];

        final mixedResult = computeMedianRawSample([
          ...validSamples,
          ...corruptedSpikes,
        ]);

        // Median of the 8 valid samples ONLY (average of index 3 and 4):
        // moisture: (46 + 48) / 2 = 47.0
        // temperature: (28 + 28) / 2 = 28.0
        // ec: (660 + 680) / 2 = 670.0
        // ph: (6.4 + 6.6) / 2 = 6.5
        expect(mixedResult.isHardwareError, isFalse);
        expect(mixedResult.validCount, 8);
        expect(mixedResult.sample.moisture, 47.0);
        expect(mixedResult.sample.temperature, 28.0);
        expect(mixedResult.sample.ec, 670.0);
        expect(mixedResult.sample.ph, 6.5);
        expect(mixedResult.sample.nitrogen, 37.0);
        expect(mixedResult.sample.phosphorus, 24.0);
        expect(mixedResult.sample.potassium, 98.0);

        // Boundary check: exact quality.py boundaries
        expect(isHardwareErrorRawSample(_makeSample(ec: 19000.0)), isTrue);
        expect(isHardwareErrorRawSample(_makeSample(ph: 13.5)), isTrue);
        expect(isHardwareErrorRawSample(_makeSample(temperature: -30.0)), isTrue);
        expect(isHardwareErrorRawSample(_makeSample(moisture: 100.1)), isTrue);
        expect(isHardwareErrorRawSample(_makeSample(moisture: 100.0, temperature: 80.0, ec: 18999.9, ph: 13.49)), isFalse);

        // All hardware-error samples -> fallback median with isHardwareError == true
        final allErrorResult = computeMedianRawSample(corruptedSpikes);
        expect(allErrorResult.isHardwareError, isTrue);
        expect(allErrorResult.validCount, 0);
        expect(allErrorResult.sample.ph, 99.9);
        expect(allErrorResult.sample.ec, 25000.0);
      },
    );

    test(
      'applyLocalCalibration matches backend quality.py math and evaluateBasicAgronomicPreview flags acid pH, dry moisture, high EC with disclaimer',
      () {
        final raw = _makeSample(
          moisture: 98.5,
          temperature: 25.125,
          ec: 1200.0,
          ph: 13.4,
          nitrogen: 12.346,
          phosphorus: null,
          potassium: 88.9,
        );
        final calibrated = applyLocalCalibration(raw, const {
          'moisture_offset': 5.0,
          'temp_offset': -1.1,
          'ph_scale': 1.1,
          'ph_offset': 0.5,
          'ec_scale': -2.0,
        });

        expect(calibrated['moisture'], 100.0); // clamped 0..100
        expect(calibrated['temperature'], 24.03); // 25.125 - 1.1 = 24.025 -> 24.03
        expect(calibrated['ph'], 14.0); // clamped 0..14
        expect(calibrated['ec'], 0.0); // max(0, ec * ec_scale)
        expect(calibrated['nitrogen'], 12.35);
        expect(calibrated['phosphorus'], isNull);
        expect(calibrated['potassium'], 88.9);

        final badPreview = evaluateBasicAgronomicPreview(const {
          'ph': 4.8,
          'moisture': 24.0,
          'ec': 2100.0,
        });
        expect(
          badPreview.disclaimer,
          'Chờ có mạng để phân tích AI chuyên sâu',
        );
        final byKey = {for (final item in badPreview.items) item.key: item};
        expect(byKey['ph']!.tone, isNot(StatusTone.optimal));
        expect(byKey['ph']!.status.toLowerCase(), contains('chua'));
        expect(byKey['moisture']!.tone, isNot(StatusTone.optimal));
        expect(byKey['moisture']!.status.toLowerCase(), contains('khô'));
        expect(byKey['ec']!.tone, isNot(StatusTone.optimal));
        expect(byKey['ec']!.status.toLowerCase(), contains('ec'));
        expect(badPreview.overallTone, StatusTone.danger);

        final goodPreview = evaluateBasicAgronomicPreview(const {
          'ph': 6.5,
          'moisture': 55.0,
          'ec': 850.0,
        });
        expect(
          goodPreview.disclaimer,
          'Chờ có mạng để phân tích AI chuyên sâu',
        );
        expect(goodPreview.overallTone, StatusTone.optimal);
        for (final item in goodPreview.items) {
          expect(item.tone, StatusTone.optimal);
        }
      },
    );
  });
}
