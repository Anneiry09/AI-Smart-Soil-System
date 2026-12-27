import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/services/offline_local_store.dart';
import 'package:smart_soil_app/utils/crop_catalog.dart';

void main() {
  group('AiRecommendation Dual-AI parsing', () {
    test('parses legacy payload without Gemini fields cleanly', () {
      final legacy = {
        'evaluation_id': 42,
        'device_id': 'ESP32_SOIL_01',
        'ai_evaluation': {
          'is_hardware_error': false,
          'overall_title': 'Đất cân bằng tốt',
          'overall_summary': 'Thổ nhưỡng ổn định.',
          'risk_level': 'LOW',
          'soil_health': {'health_score': 86.0, 'code': 'GOOD'},
          'pillars': [],
          'crop_recommendations': [
            {'crop_vi': 'Cà phê Robusta', 'confidence_percent': 88.0},
          ],
          'action_plan': [],
        },
      };

      final rec = AiRecommendation.fromJson(legacy);
      expect(rec.evaluationId, 42);
      expect(rec.healthScore, 86.0);
      expect(rec.geminiMeta, isNull);
      expect(rec.geminiRecommendation, isNull);
    });

    test('parses Dual-AI payload with Gemini metadata and evaluation', () {
      final dual = {
        'evaluation_id': 99,
        'device_id': 'ESP32_SOIL_01',
        'ai_evaluation': {
          'is_hardware_error': false,
          'overall_title': 'AI Nội bộ ổn định',
          'risk_level': 'LOW',
          'soil_health': {'health_score': 84.0, 'code': 'GOOD'},
          'pillars': [],
          'crop_recommendations': [],
          'action_plan': [],
        },
        'gemini_meta': {
          'status': 'COMPLETED',
          'model': 'gemini-3-flash-preview',
          'updated_at': '2026-12-27T05:00:00Z',
          'latency_ms': 1420,
          'error': null,
        },
        'gemini_evaluation': {
          'provider': 'gemini',
          'is_hardware_error': false,
          'overall_title': 'Đất đỏ bazan chua nhẹ (Gemini)',
          'overall_summary': 'Điều kiện thuận lợi cho cây công nghiệp.',
          'risk_level': 'MEDIUM',
          'primary_risk': 'pH hơi chua',
          'soil_health': {'health_score': 78.5, 'code': 'GOOD'},
          'soil_profile': {
            'profile_code': 'DAT_CHUA_NHE',
            'profile_name': 'Đất đỏ bazan chua nhẹ',
            'tags': ['Chua nhẹ'],
            'measurement_warnings': ['NPK cảm biến chỉ là nội suy theo EC.'],
          },
          'pillars': [
            {
              'key': 'chemical_ph',
              'title': 'Độ chua pH',
              'value_text': '5.3',
              'status': 'CANH_BAO',
              'status_vi': 'Hơi chua',
              'short_note': 'Theo dõi pH định kỳ.',
            },
          ],
          'crop_recommendations': [
            {
              'crop_vi': 'Cà phê Robusta',
              'crop_en': 'Robusta Coffee',
              'confidence_percent': 92.0,
            },
          ],
          'action_plan': [
            {
              'step': 1,
              'priority': 'CHAM_SOC',
              'priority_vi': 'Chăm sóc',
              'title': 'Bổ sung hữu cơ hoai mục',
              'detail': 'Tăng khả năng đệm pH cho đất.',
            },
          ],
        },
      };

      final rec = AiRecommendation.fromJson(dual);
      expect(rec.geminiMeta, isNotNull);
      expect(rec.geminiMeta!.isCompleted, isTrue);
      expect(rec.geminiMeta!.model, 'gemini-3-flash-preview');
      expect(rec.geminiMeta!.latencyMs, 1420);

      final gem = rec.geminiRecommendation;
      expect(gem, isNotNull);
      expect(gem!.healthScore, 78.5);
      expect(gem.riskLevel, 'MEDIUM');
      expect(gem.soilProfile?.profileName, 'Đất đỏ bazan chua nhẹ');
      expect(gem.topCrops.first.cropNameVi, 'Cà phê Robusta');
      expect(gem.actionPlan.first.title, 'Bổ sung hữu cơ hoai mục');
    });
  });

  group('OfflineLocalStore AI provider preference persistence', () {
    test('saves ai_provider_mode without clobbering selected_zone_id', () async {
      final store = OfflineLocalStore.inMemory();
      await store.saveSelectedZoneId(7, 15);
      await store.saveAiProviderMode(7, AiProviderMode.compare);

      expect(await store.loadSelectedZoneId(7), 15);
      expect(await store.loadAiProviderMode(7), AiProviderMode.compare);

      // Saving selected_zone_id again must preserve ai_provider_mode
      await store.saveSelectedZoneId(7, 22);
      expect(await store.loadSelectedZoneId(7), 22);
      expect(await store.loadAiProviderMode(7), AiProviderMode.compare);
    });
  });

  group('SoilTypeCatalog & FarmZoneItem soilType', () {
    test('parses and round-trips soil_type presets matching backend', () {
      expect(SoilTypeCatalog.allOptions.length, 8); // null + 7 presets
      expect(SoilTypeCatalog.normalizeKnownSoilType('loamy_sand'), 'loamy_sand');
      expect(SoilTypeCatalog.labelVi('acid_sulfate'), 'Đất phèn / Phèn trũng');
      expect(SoilTypeCatalog.labelVi(null), 'Tự động theo GPS');

      final zone = FarmZoneItem.fromJson({
        'id': 3,
        'farm_id': 1,
        'farm_name': 'Vườn Hòa Thắng',
        'name': 'Lô cát biển',
        'crop_type': 'watermelon',
        'soil_type': 'loamy_sand',
      });
      expect(zone.soilType, 'loamy_sand');
      expect(zone.toJson()['soil_type'], 'loamy_sand');
    });
  });
}
