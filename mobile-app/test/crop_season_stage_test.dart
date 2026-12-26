import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/crop_season.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/utils/crop_stage_catalog.dart';
import 'package:smart_soil_app/widgets/stage_soil_analysis_card.dart';

void main() {
  test('CropStageCatalog exposes all 7 canonical growth stages', () {
    expect(CropStageCatalog.allStages.length, 7);
    expect(CropStageCatalog.shortLabel('flowering'), 'Ra bông');
    expect(CropStageCatalog.shortLabel('seedling'), 'Cây con');
  });

  test('FarmZoneItem parses active_season and reflects stage in pillLabel', () {
    final zone = FarmZoneItem.fromJson({
      'id': 12,
      'farm_id': 3,
      'farm_name': 'Vườn Đắk Lắk',
      'name': 'Lô A',
      'crop_type': 'durian',
      'active_season': {
        'id': 99,
        'zone_id': 12,
        'crop_id': 'durian',
        'crop_vi': 'Sầu riêng',
        'season_name': 'Vụ Mùa 2026',
        'variety': 'Ri6',
        'status': 'ACTIVE',
        'current_stage': 'flowering',
        'current_stage_vi': 'Phân hóa mầm hoa / Ra bông',
        'current_stage_short_vi': 'Ra bông',
        'days_since_planting': 120,
      },
    });

    expect(zone.activeSeason, isNotNull);
    expect(zone.activeSeason!.id, 99);
    expect(zone.activeSeason!.currentStage, 'flowering');
    expect(zone.pillLabel, 'Lô A · Sầu riêng · Ra bông');
  });

  test('AiRecommendation parses stage_soil_analysis and soil_hydraulics', () {
    final rec = AiRecommendation.fromJson({
      'evaluation_id': 42,
      'device_id': 'ESP32_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'overall_title': 'Sầu riêng (Ra bông) — Cần tinh chỉnh nhẹ',
        'risk_level': 'MEDIUM',
        'soil_health': {'code': 'TOT', 'health_score': 78.5},
        'soil_hydraulics': {
          'usda_texture_vi': 'Đất thịt pha sét',
          'fc_vol_pct': 38.0,
          'wp_vol_pct': 18.0,
          'awc_vol_pct': 20.0,
          'moisture_status_vi': 'Độ ẩm tối ưu',
          'sqi_score': 76.0,
        },
        'stage_soil_analysis': {
          'crop_id': 'durian',
          'crop_vi': 'Sầu riêng',
          'growth_stage': 'flowering',
          'growth_stage_vi': 'Phân hóa mầm hoa / Ra bông',
          'growth_stage_short_vi': 'Ra bông',
          'stage_score': 74.0,
          'stage_status': 'ATTENTION',
          'stage_status_vi': 'Cần điều chỉnh nhẹ',
          'care_focus_vi': 'Giảm ẩm nhẹ và hãm Đạm.',
          'paw_pct': 110.0,
          'target_moisture_min_pct': 24.0,
          'target_moisture_max_pct': 29.0,
          'stage_warnings': ['Độ ẩm cao lúc ra bông — dễ đi đọt rụng hoa.'],
          'parameter_checks': [
            {
              'key': 'moisture_paw',
              'label_vi': 'Độ ẩm theo nền đất (FC/WP)',
              'status': 'WARNING',
              'status_vi': 'Cần lưu ý',
              'current_text': '40.0% (110% AWC)',
              'target_text': '24–29% (30–55% AWC)',
              'note_vi': 'Hơi ướt so với mục tiêu xiết nước.',
            }
          ],
          'npk_disclaimer_vi': 'Chỉ số N-P-K RS485 mang tính tham khảo xu hướng.',
        },
        'pillars': [],
        'crop_recommendations': [],
        'action_plan': [],
      },
    });

    expect(rec.soilHydraulics?.usdaTextureVi, 'Đất thịt pha sét');
    expect(rec.stageSoilAnalysis, isNotNull);
    expect(rec.stageSoilAnalysis!.growthStage, 'flowering');
    expect(rec.stageSoilAnalysis!.parameterChecks.length, 1);
  });

  testWidgets('StageSoilAnalysisCard renders warnings, hydraulics, and quick stage transition',
      (tester) async {
    String? transitionedTo;
    const analysis = StageSoilAnalysis(
      cropId: 'watermelon',
      cropVi: 'Dưa hấu',
      growthStage: 'vegetative',
      growthStageVi: 'Sinh trưởng thân lá / Kiến thiết',
      growthStageShortVi: 'Thân lá',
      stageScore: 86.0,
      stageStatus: 'OPTIMAL',
      stageStatusVi: 'Đạt chuẩn giai đoạn',
      careFocusVi: 'Giữ ẩm ổn định.',
      pawPct: 75.0,
      targetMoistureMinPct: 26.0,
      targetMoistureMaxPct: 34.0,
      targetPhMin: 5.8,
      targetPhMax: 6.8,
      targetEcWarnUs: 1080.0,
      targetEcMaxUs: 1620.0,
      daysSincePlanting: 33,
      stageSuggestion: StageSuggestion(
        suggestedStage: 'flowering',
        suggestedStageVi: 'Phân hóa mầm hoa / Ra bông',
        daysSincePlanting: 33,
        noteVi: 'Dưa hấu đã trồng 33 ngày — gợi ý chuyển sang Ra bông.',
      ),
      parameterChecks: [
        StageParameterCheck(
          key: 'moisture_paw',
          labelVi: 'Độ ẩm theo nền đất (FC/WP)',
          status: 'OPTIMAL',
          statusVi: 'Tối ưu',
          currentText: '31.0% (75% AWC)',
          targetText: '26–34%',
          noteVi: 'Độ ẩm tối ưu.',
        ),
      ],
      npkDisclaimerVi: 'Chỉ số N-P-K RS485 mang tính tham khảo.',
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: StageSoilAnalysisCard(
              analysis: analysis,
              hydraulics: const SoilHydraulicsSummary(
                usdaTextureVi: 'Đất thịt pha cát',
                fcVolPct: 35.0,
                wpVolPct: 14.0,
                awcVolPct: 21.0,
                moistureStatusVi: 'Tối ưu',
                sqiScore: 80.0,
              ),
              onQuickTransitionStage: (s) => transitionedTo = s,
            ),
          ),
        ),
      ),
    );

    expect(find.textContaining('Dưa hấu'), findsWidgets);
    expect(find.textContaining('Đất thịt pha cát'), findsOneWidget);
    expect(find.textContaining('Chuyển sang Phân hóa mầm hoa / Ra bông'), findsOneWidget);

    await tester.tap(find.textContaining('Chuyển sang Phân hóa mầm hoa / Ra bông'));
    await tester.pump();
    expect(transitionedTo, 'flowering');
  });
}
