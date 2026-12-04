import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/main.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/measurement_session.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';

void main() {
  testWidgets('App smoke test', (WidgetTester tester) async {
    await tester.pumpWidget(const SmartSoilApp());
    expect(find.byType(SmartSoilApp), findsOneWidget);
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

  test('ZoneMapSummary.fromJson parses polygon boundary, points, and AI score', () {
    final summary = ZoneMapSummary.fromJson({
      'zone_id': 3,
      'zone_name': 'Lô Sầu Riêng A',
      'area_m2': 1250.5,
      'point_count': 1,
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
    expect(summary.boundaryPoints.length, 4);
    expect(summary.points.length, 1);
    expect(summary.points.first.healthScore, 84.0);
    expect(summary.points.first.pointLabel, 'Góc 1');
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
      'is_online': true,
    });
    expect(batch.isMeasuring, true);
    expect(batch.mode, 'SINGLE_BATCH');
    expect(batch.collectedInBatch, 4);
    expect(batch.targetSampleCount, 10);
    expect(batch.currentEnvironmentType, 'water_acid');
    expect(batch.currentEnvironmentLabel, 'Nước chanh');
    expect(batch.isOnline, true);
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
      'environment_label': 'Đất chậu 1',
      'median_record_id': 12,
      'created_at': '2026-12-04T09:00:00Z',
    });
    expect(raw.id, 105);
    expect(raw.medianRecordId, 12);
    expect(raw.environmentLabel, 'Đất chậu 1');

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
      'created_at': '2026-12-04T09:00:10Z',
    });
    expect(median.rawStartId, 101);
    expect(median.rawEndId, 110);
    expect(median.sampleCount, 10);
    expect(median.environmentLabel, 'Đất chậu 1');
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
}
