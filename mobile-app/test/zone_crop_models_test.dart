import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/survey_map.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/utils/crop_catalog.dart';

void main() {
  test('CropCatalog exposes 29 official crops plus Đất trống option', () {
    expect(CropCatalog.allOptions.length, 30);
    expect(CropCatalog.allOptions.first.cropId, isNull);
    expect(CropCatalog.shortLabel(null), 'Đất trống');
    expect(CropCatalog.shortLabel(''), 'Đất trống');
    expect(CropCatalog.shortLabel('durian'), 'Sầu riêng');
    expect(CropCatalog.normalizeKnownCropId('Sầu riêng'), 'durian');
    expect(CropCatalog.normalizeKnownCropId('unknown_crop'), isNull);
  });

  test('FarmZoneItem parses and round-trips crop_type cleanly', () {
    final zone = FarmZoneItem.fromJson({
      'id': 7,
      'farm_id': 2,
      'farm_name': 'Vườn Đắk Lắk',
      'name': 'Lô A',
      'crop_type': 'durian',
      'area_m2': 420.5,
    });
    expect(zone.cropType, 'durian');
    expect(zone.cropLabelVi, 'Sầu riêng');
    expect(zone.pillLabel, 'Lô A · Sầu riêng');

    final roundTrip = FarmZoneItem.fromJson(zone.toJson());
    expect(roundTrip.cropType, 'durian');

    final emptyZone = FarmZoneItem.fromJson({
      'id': 8,
      'farm_id': 2,
      'farm_name': 'Vườn Đắk Lắk',
      'name': 'Lô B',
      'crop_type': '',
    });
    expect(emptyZone.cropType, isNull);
    expect(emptyZone.cropLabelVi, 'Đất trống');
  });

  test('SurveyAreaData parses multi-zone zone_areas independently', () {
    final area = SurveyAreaData.fromJson({
      'area_m2': 320.0,
      'sample_count': 2,
      'buffer_m': 1.5,
      'hull_type': 'multi_zone',
      'metric': 'moisture',
      'zone_areas': [
        {
          'zone_id': 1,
          'zone_name': 'Lô A',
          'crop_type': 'durian',
          'sample_count': 1,
          'area_m2': 160.0,
          'hull_type': 'point',
          'points': [
            {'batch_id': 11, 'lat': 10.82, 'lon': 106.62, 'coord_source': 'gps_filtered'},
          ],
        },
        {
          'zone_id': 2,
          'zone_name': 'Lô B',
          'crop_type': null,
          'sample_count': 1,
          'area_m2': 160.0,
          'hull_type': 'point',
          'points': [
            {'batch_id': 12, 'lat': 10.83, 'lon': 106.63, 'coord_source': 'gps_filtered'},
          ],
        },
      ],
    });

    expect(area.zoneAreas.length, 2);
    expect(area.zoneAreas[0].zoneName, 'Lô A');
    expect(area.zoneAreas[0].cropType, 'durian');
    expect(area.zoneAreas[0].labelAnchor?.latitude, closeTo(10.82, 1e-6));
    expect(area.zoneAreas[1].cropType, isNull);
  });

  test('AiRecommendation parses target_crop_evaluation when present', () {
    final rec = AiRecommendation.fromJson({
      'evaluation_id': 9,
      'device_id': 'ESP32_SOIL_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'overall_title': 'Đất tốt',
        'risk_level': 'LOW',
        'soil_health': {'code': 'TOT', 'health_score': 84.0},
        'target_crop_evaluation': {
          'crop_id': 'durian',
          'crop_vi': 'Sầu riêng',
          'suitability_score': 0.84,
          'confidence_percent': 84.0,
          'recommended': true,
          'recommendation_tier': 'HIGH_SUITABILITY',
          'tier_label_vi': 'Phù hợp rất tốt',
          'advisory_vi': 'Điều kiện thổ nhưỡng thuận lợi cho Sầu riêng.',
        },
      },
    });

    expect(rec.targetCropEvaluation, isNotNull);
    expect(rec.targetCropEvaluation!.cropId, 'durian');
    expect(rec.targetCropEvaluation!.cropVi, 'Sầu riêng');
    expect(rec.targetCropEvaluation!.confidencePercent, 84.0);
  });

  test('OfflineLocalStore persists and reloads selectedZoneId cleanly', () async {
    final store = OfflineLocalStore.inMemory();
    expect(await store.loadSelectedZoneId(42), isNull);
    await store.saveSelectedZoneId(42, 7);
    expect(await store.loadSelectedZoneId(42), 7);
    await store.saveSelectedZoneId(42, null);
    expect(await store.loadSelectedZoneId(42), isNull);
  });
}
