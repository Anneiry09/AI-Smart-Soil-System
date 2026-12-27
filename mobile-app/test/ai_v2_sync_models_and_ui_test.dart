import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/crop_season.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/overview_tab.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/crop_catalog.dart';
import 'package:smart_soil_app/widgets/ai_comparison_card.dart';
import 'package:smart_soil_app/widgets/season_manager_sheet.dart';
import 'package:smart_soil_app/widgets/stage_soil_analysis_card.dart';
import 'package:smart_soil_app/widgets/zone_picker_sheet.dart';

class _InMemoryAuthStorage extends AuthStorage {
  String? _access = 'test-access-token';
  String? _refresh = 'test-refresh-token';

  @override
  Future<String?> readAccessToken() async => _access;

  @override
  Future<String?> readRefreshToken() async => _refresh;

  @override
  Future<void> saveTokens({required String accessToken, String? refreshToken}) async {
    _access = accessToken;
    if (refreshToken != null) _refresh = refreshToken;
  }

  @override
  Future<void> clearSession() async {
    _access = null;
    _refresh = null;
  }
}

SoilData _sampleSoilData() => SoilData(
      id: 101,
      deviceId: 'ESP32_TEST_01',
      moisture: 21.5,
      temperature: 30.6,
      ec: 86.0,
      ph: 5.6,
      nitrogen: 12.0,
      phosphorus: 15.0,
      potassium: 25.0,
      createdAt: DateTime.now(),
    );

Map<String, dynamic> _hw01Payload() => {
      'evaluation_id': 901,
      'device_id': 'ESP32_TEST_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'status': 'SUCCESS',
        'soil_health': {
          'code': 'TRUNG_BINH',
          'label_vi': 'Đất đang hạn dưới điểm héo – Tạm khóa bón phân NPK',
          'base_health_score': 91.7,
          'health_score': 64.0,
          'model_version': 'soil-guard-sqi-v1.2',
        },
        'risk_level': 'HIGH',
        'primary_risk': 'Khô hạn nghiêm trọng – Dưới điểm héo WP (23.3%)',
        'overall_title': 'Cần tưới cứu ẩm ngay cho đất vườn',
        'overall_summary': 'Độ ẩm 21.5% thấp hơn điểm héo vĩnh viễn.',
        'sensor_guard': {
          'status': 'VALID_SOIL',
          'is_valid_soil': true,
          'confidence': 0.999,
          'window_size': 10,
        },
        'anomaly_detection': {
          'is_anomaly': false,
          'anomaly_score': 0.001,
          'guard_status': 'VALID_SOIL',
          'note': 'Chỉ số cảm biến & chuỗi mẫu đất ổn định',
        },
        'diagnostic_facts': {
          'ec_condition': 'LOW_MINERAL_DISSOLVED',
          'moisture_condition': 'DROUGHT_BELOW_WP',
          'ph_condition': 'OPTIMAL',
          'thermal_condition': 'HEAT_WARNING',
          'npk_locked': true,
          'npk_lock_reason_codes': ['DROUGHT_BELOW_WP'],
          'soil_fertility_state': 'STRESS_DEGRADED',
          'soil_texture_source': 'soilgrids_0p05',
          'soil_texture_override': null,
        },
        'soil_hydraulics': {
          'usda_texture_vi': 'Đất thịt pha sét',
          'fc_vol_pct': 33.6,
          'wp_vol_pct': 23.3,
          'awc_vol_pct': 10.3,
          'madp_vol_pct': 28.5,
          'moisture_status_vi': 'Hạn nặng',
          'sqi_score': 91.6,
          'sqi_tier': 'HIGH',
          'env_context': {
            'source': 'env_grid_vn_sea',
            'distance_km': 2.68,
            'elev_m': 18.0,
          },
        },
        'confidence_advisory_vi':
            'Đất đang khô dưới điểm héo nên Bulk EC có thể tụt ảo và nền đất dùng tham chiếu cấp vùng.',
        'measurement_metadata': {
          'sensor_in_situ': {
            'vwc_note_vi': 'Độ ẩm thể tích đo bằng đầu dò điện môi tại chỗ.',
            'ec_scale': 'in_situ_bulk_ec_conservative_proxy',
            'ec_note_vi': 'Đầu dò đo Bulk EC tại chỗ.',
            'npk_reliability': 'rs485_ec_interpolated_low_accuracy',
            'dry_soil_ec_artifact_risk': true,
          },
          'map_priors': {
            'source': 'env_grid_vn_sea',
            'grid_resolution_deg': 0.05,
            'distance_km': 2.68,
            'texture_source': 'soilgrids_0p05',
            'soil_texture_override': null,
            'note_vi': 'Lấy từ lưới tham chiếu SoilGrids cấp vùng.',
          },
          'lab_verified': {
            'npk_is_lab_verified': false,
            'soil_texture_overridden': false,
          },
        },
        'soil_profile': {
          'profile_code': 'DAT_CHUA_NHE',
          'profile_name': 'Đất chua nhẹ',
          'common_match': 'Đất xám bạc màu / Phù sa cổ Đông Nam Bộ',
          'tags': ['Khô hạn (< WP 23%)'],
          'measurement_warnings': [],
        },
        'pillars': [],
        'crop_recommendations': [
          {'crop_vi': 'Cam', 'crop_en': 'orange', 'confidence_percent': 96.0},
        ],
        'action_plan': [
          {
            'step': 1,
            'priority': 'KHAN_CAP',
            'priority_vi': 'Khẩn cấp',
            'title': 'Tưới cứu ẩm chia nhiều đợt nhỏ',
            'detail': 'Đưa độ ẩm lên 30–33%.',
          }
        ],
      },
    };

Map<String, dynamic> _hw02Payload() => {
      'evaluation_id': 902,
      'device_id': 'ESP32_TEST_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'status': 'SUCCESS',
        'soil_health': {
          'code': 'TOT',
          'label_vi': 'Đất phì nhiêu tốt',
          'health_score': 74.0,
        },
        'risk_level': 'MEDIUM',
        'primary_risk': 'Dư ẩm vượt sức chứa đồng ruộng',
        'overall_title': 'Giãn tưới và khơi rãnh thoát nước',
        'overall_summary': 'Đất đang dư ẩm nhẹ kèm EC cảnh báo.',
        'diagnostic_facts': {'npk_locked': false, 'npk_lock_reason_codes': []},
        'target_crop_evaluation': {
          'crop_id': 'durian',
          'crop_vi': 'Sầu riêng',
          'suitability_score': 0.91,
          'confidence_percent': 91.0,
          'recommended': true,
          'recommendation_tier': 'HIGH_SUITABILITY',
          'tier_label_vi': 'Phù hợp rất tốt',
          'advisory_vi': 'Cần thoát nước trước khi bón phân tiếp.',
        },
        'pillars': [],
        'crop_recommendations': [],
        'action_plan': [
          {
            'step': 1,
            'priority': 'THEO_DOI',
            'priority_vi': 'Theo dõi',
            'title': 'Khơi rãnh thoát nước & giãn tưới',
            'detail': 'Tránh thối rễ.',
          }
        ],
      },
    };

Map<String, dynamic> _n08aPayload() => {
      'evaluation_id': 903,
      'device_id': 'ESP32_TEST_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'status': 'SUCCESS',
        'soil_health': {
          'code': 'TOT',
          'label_vi': 'Tín hiệu cảm biến bất thường – Cần kiểm tra & đo lại',
          'health_score': 85.0,
        },
        'risk_level': 'HIGH',
        'primary_risk': 'Cảnh báo cảm biến (DRIFT_OR_STUCK_SENSOR)',
        'overall_title': 'Phát hiện DRIFT_OR_STUCK_SENSOR trên chuỗi đo',
        'overall_summary': 'Tín hiệu bị treo (DRIFT_OR_STUCK_SENSOR), cần kiểm tra.',
        'sensor_guard': {
          'status': 'DRIFT_OR_STUCK_SENSOR',
          'is_valid_soil': false,
          'confidence': 0.99,
          'window_size': 10,
        },
        'anomaly_detection': {
          'is_anomaly': true,
          'anomaly_score': 0.99,
          'guard_status': 'DRIFT_OR_STUCK_SENSOR',
          'note': 'Cảnh báo Sensor Guard: tín hiệu bị đứng',
        },
        'pillars': [],
        'crop_recommendations': [],
        'action_plan': [
          {
            'step': 1,
            'priority': 'KHAN_CAP',
            'priority_vi': 'Khẩn cấp',
            'title': 'Kiểm tra kết nối cảm biến (DRIFT_OR_STUCK_SENSOR)',
            'detail': 'Rút cắm đo lại trước khi tưới.',
          }
        ],
      },
    };

Map<String, dynamic> _w3OverridePayload() => {
      'evaluation_id': 904,
      'device_id': 'ESP32_TEST_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'status': 'SUCCESS',
        'soil_health': {
          'code': 'TRUNG_BINH',
          'label_vi': 'Đất trung bình – Cần bổ sung cân đối',
          'health_score': 66.8,
        },
        'risk_level': 'MEDIUM',
        'overall_title': 'Giãn tưới nhẹ cho đất cát pha',
        'soil_hydraulics': {
          'usda_texture_vi': 'Đất cát pha thịt',
          'fc_vol_pct': 10.9,
          'wp_vol_pct': 3.4,
          'awc_vol_pct': 7.5,
          'moisture_status_vi': 'Dư ẩm',
          'sqi_score': 66.8,
          'env_context': {
            'source': 'env_grid_vn_sea',
            'texture_source': 'field_override',
            'soil_texture_override': 'loamy_sand',
          },
        },
        'stage_soil_analysis': {
          'crop_id': 'watermelon',
          'crop_vi': 'Dưa hấu',
          'growth_stage': 'fruiting',
          'growth_stage_vi': 'Đậu trái / Nuôi trái',
          'growth_stage_short_vi': 'Nuôi trái',
          'stage_score': 86.0,
          'stage_status': 'ATTENTION',
          'stage_status_vi': 'Cần điều chỉnh nhẹ',
          'care_focus_vi': 'Giữ ẩm ổn định.',
          'paw_pct': 134.0,
          'target_moisture_min_pct': 9.0,
          'target_moisture_max_pct': 11.0,
          'target_ph_min': 5.8,
          'target_ph_max': 6.8,
          'target_ec_warn_us': 1200.0,
          'target_ec_max_us': 1800.0,
          'parameter_checks': [],
          'stage_warnings': [],
        },
        'confidence_advisory_vi':
            'Đã áp dụng loại đất thực địa (loamy_sand); khuyến nghị theo dõi chuỗi đo lặp lại.',
        'pillars': [],
        'crop_recommendations': [],
        'action_plan': [],
      },
    };

Map<String, dynamic> _t11AgeConflictPayload() => {
      'evaluation_id': 905,
      'device_id': 'ESP32_TEST_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'status': 'SUCCESS',
        'soil_health': {
          'code': 'TOT',
          'label_vi': 'Đất phì nhiêu tốt',
          'health_score': 86.0,
        },
        'risk_level': 'MEDIUM',
        'overall_title': 'Lưu ý tuổi cây sầu riêng',
        'stage_soil_analysis': {
          'crop_id': 'durian',
          'crop_vi': 'Sầu riêng',
          'growth_stage': 'flowering',
          'growth_stage_vi': 'Phân hóa mầm hoa / Ra bông',
          'growth_stage_short_vi': 'Ra bông',
          'stage_score': 86.0,
          'stage_status': 'ATTENTION',
          'stage_status_vi': 'Cần điều chỉnh nhẹ',
          'care_focus_vi': 'Hạn chế siết nước cây con.',
          'paw_pct': 70.0,
          'target_moisture_min_pct': 25.0,
          'target_moisture_max_pct': 28.0,
          'target_ph_min': 5.5,
          'target_ph_max': 6.5,
          'target_ec_warn_us': 1000.0,
          'target_ec_max_us': 1500.0,
          'planting_year': 2026,
          'plant_age_years': 0,
          'stage_suggestion': {
            'suggested_stage': 'seedling',
            'suggested_stage_vi': 'Cây con / Mới gieo trồng',
            'planting_year': 2026,
            'plant_age_years': 0,
            'min_bearing_years': 4,
            'conflict_type': 'AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE',
            'note_vi': 'Sầu riêng trồng năm 2026 chưa vào tuổi kinh doanh.',
          },
          'parameter_checks': [],
          'stage_warnings': [],
        },
        'pillars': [],
        'crop_recommendations': [],
        'action_plan': [],
      },
    };

Map<String, dynamic> _legacyV12Payload() => {
      'device_id': 'ESP32_TEST_01',
      'ai_evaluation': {
        'is_hardware_error': false,
        'status': 'SUCCESS',
        'soil_health': {'code': 'TOT', 'health_score': 84.0},
        'risk_level': 'LOW',
        'primary_risk': 'Thổ nhưỡng ổn định',
        'overall_title': 'Đất canh tác ổn định (v1.2)',
        'overall_summary': 'Snapshot cũ trước khi nâng cấp v2.0.1.',
        'soil_profile': {
          'profile_code': 'DAT_CHUA_NHE',
          'profile_name': 'Đất chua nhẹ',
          'common_match': 'Đất canh tác phổ thông',
          'tags': [],
          'measurement_warnings': [],
        },
        'pillars': [],
        'crop_recommendations': [
          {'crop_vi': 'Sầu riêng', 'confidence_percent': 88.0},
        ],
        'action_plan': [],
      },
    };

void main() {
  tearDown(() {
    SoilTypeCatalog.resetToDefaults();
    ApiService.clientOverride = null;
  });

  group('v2.0.1 & Legacy v1.2 Model Parsing', () {
    test('parses HW01, HW02, N08A, W3_override, T11 and Gemini 429 rateLimited', () {
      final hw01 = AiRecommendation.fromJson(_hw01Payload());
      expect(hw01.healthLabelVi, contains('Tạm khóa bón phân NPK'));
      expect(hw01.baseHealthScore, 91.7);
      expect(hw01.isNpkLocked, isTrue);
      expect(hw01.diagnosticFacts?.npkLockReasonCodes, ['DROUGHT_BELOW_WP']);
      expect(hw01.measurementMetadata?.drySoilEcArtifactRisk, isTrue);
      expect(hw01.confidenceAdvisoryVi, isNotNull);
      expect(hw01.hasSensorGuardAnomaly, isFalse);

      final hw02 = AiRecommendation.fromJson(_hw02Payload());
      expect(hw02.riskLevel, 'MEDIUM');
      expect(hw02.isNpkLocked, isFalse);
      expect(hw02.targetCropEvaluation?.cropVi, 'Sầu riêng');

      final n08a = AiRecommendation.fromJson(_n08aPayload());
      expect(n08a.hasSensorGuardAnomaly, isTrue);
      expect(n08a.sensorGuard?.status, 'DRIFT_OR_STUCK_SENSOR');
      expect(n08a.sensorGuard?.windowSize, 10);
      expect(n08a.anomalyDetection?.isAnomaly, isTrue);

      final w3 = AiRecommendation.fromJson(_w3OverridePayload());
      expect(w3.soilHydraulics?.envContext?.isFieldOverride, isTrue);
      expect(w3.soilHydraulics?.envContext?.soilTextureOverride, 'loamy_sand');

      final t11 = AiRecommendation.fromJson(_t11AgeConflictPayload());
      final sugg = t11.stageSoilAnalysis?.stageSuggestion;
      expect(sugg, isNotNull);
      expect(sugg!.isAgeConflict, isTrue);
      expect(sugg.plantingYear, 2026);
      expect(sugg.daysSincePlanting, isNull);
      expect(sugg.toJson()['conflict_type'], 'AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE');

      final gemMeta = GeminiMeta.fromJson({
        'status': 'FAILED',
        'model': 'gemini-3-flash-preview',
        'rate_limited': true,
        'from_cache': false,
        'error': 'Tạm nghỉ 429',
      });
      expect(gemMeta.rateLimited, isTrue);
      expect(gemMeta.fromCache, isFalse);
    });

    test('parses legacy v1.2 snapshot with zero crash and null new fields', () {
      final legacy = AiRecommendation.fromJson(_legacyV12Payload());
      expect(legacy.healthScore, 84.0);
      expect(legacy.healthLabelVi, isNull);
      expect(legacy.sensorGuard, isNull);
      expect(legacy.anomalyDetection, isNull);
      expect(legacy.diagnosticFacts, isNull);
      expect(legacy.measurementMetadata, isNull);
      expect(legacy.confidenceAdvisoryVi, isNull);
      expect(legacy.hasSensorGuardAnomaly, isFalse);
      expect(legacy.isNpkLocked, isFalse);

      // CropSeasonSummary backward-compatible cache round-trip
      final oldSeason = CropSeasonSummary.fromJson({
        'id': 5,
        'zone_id': 2,
        'crop_id': 'durian',
        'crop_vi': 'Sầu riêng',
        'season_name': 'Vụ 2022',
        'status': 'ACTIVE',
        'current_stage': 'vegetative',
        'planted_at': '2022-03-10T00:00:00Z',
      });
      expect(oldSeason.effectivePlantingYear, 2022);
      expect(oldSeason.toJson()['planting_year'], 2022);
    });
  });

  group('SoilTypeCatalog Legacy Safety & ApiService 429', () {
    test('normalizes Vietnamese aliases and preserves unknown legacy soil_type safely', () {
      expect(SoilTypeCatalog.resolveForDropdown(null).value, isNull);
      expect(SoilTypeCatalog.resolveForDropdown('loamy_sand').value, 'loamy_sand');
      expect(SoilTypeCatalog.resolveForDropdown('Đất thịt').value, 'loam');
      expect(SoilTypeCatalog.resolveForDropdown('đất cát').value, 'sand');
      expect(SoilTypeCatalog.resolveForDropdown('Đất phèn').value, 'acid_sulfate');

      final legacy = SoilTypeCatalog.resolveForDropdown('Đất sỏi cơm');
      expect(legacy.value, 'Đất sỏi cơm');
      expect(legacy.options.length, 9);
      expect(legacy.options.last.labelVi, 'Đất sỏi cơm (giá trị cũ)');

      SoilTypeCatalog.updateFromMetadata(const [
        SoilTypeOption(soilTypeId: 'sand', labelVi: 'Đất cát cập nhật'),
      ]);
      expect(SoilTypeCatalog.labelVi('sand'), 'Đất cát cập nhật');
      SoilTypeCatalog.resetToDefaults();
      expect(SoilTypeCatalog.labelVi('sand'), 'Đất cát / Cát ven biển');

      expect(CropCatalog.isPerennial('durian'), isTrue);
      expect(CropCatalog.isPerennial('coffee_robusta'), isTrue);
      expect(CropCatalog.isPerennial('rice'), isFalse);
      expect(CropCatalog.isPerennial('watermelon'), isFalse);
    });

    test('ApiService parses Retry-After safely and handles HTTP 429 cleanly', () async {
      expect(ApiService.parseRetryAfterSeconds('30'), 30);
      expect(ApiService.parseRetryAfterSeconds('invalid-token'), isNull);
      expect(ApiService.parseRetryAfterSeconds(''), isNull);
      expect(ApiService.parseRetryAfterSeconds('-5'), isNull);

      ApiService.configureAuth(storage: _InMemoryAuthStorage());
      ApiService.clientOverride = MockClient((req) async {
        if (req.url.path.endsWith('/gemini-analyze')) {
          return http.Response(
            jsonEncode({'detail': 'Vui lòng chờ khoảng 25 giây.'}),
            429,
            headers: {
              'content-type': 'application/json; charset=utf-8',
              'retry-after': 'not-an-int',
            },
          );
        }
        return http.Response('{}', 200);
      });

      await expectLater(
        ApiService.triggerGeminiAnalysis(123),
        throwsA(
          predicate((e) {
            final msg = e.toString();
            return msg.contains('25 giây') && msg.contains('AI Nội bộ');
          }),
        ),
      );
    });
  });

  group('Mobile AI UI & Forms Widget Tests', () {
    testWidgets('N08A renders Sensor Guard banner in Vietnamese and red score despite 85/100', (tester) async {
      final n08a = AiRecommendation.fromJson(_n08aPayload());
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: OverviewTab(
              latestData: _sampleSoilData(),
              aiRecommendation: n08a,
              isLoading: false,
              errorMessage: null,
              isAutoRefresh: false,
              isDeviceOnline: true,
              completedActionKeys: const {},
              onToggleActionStep: (_) {},
              onRefresh: () async {},
            ),
          ),
        ),
      );

      expect(find.byKey(const Key('ai-sensor-guard-banner')), findsOneWidget);
      expect(find.textContaining('Tín hiệu đầu dò bị treo'), findsOneWidget);
      expect(find.textContaining('DRIFT_OR_STUCK_SENSOR'), findsNothing);

      final scoreText = tester.widget<Text>(find.byKey(const Key('ai-score-num-text')));
      expect(scoreText.data, '85');
      expect(scoreText.style?.color, AppColors.dangerInk);
    });

    testWidgets('HW01 renders NPK lock, advisory, and collapsed-by-default metadata ExpansionTile', (tester) async {
      final hw01 = AiRecommendation.fromJson(_hw01Payload());
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: OverviewTab(
              latestData: _sampleSoilData(),
              aiRecommendation: hw01,
              isLoading: false,
              errorMessage: null,
              isAutoRefresh: false,
              isDeviceOnline: true,
              completedActionKeys: const {},
              onToggleActionStep: (_) {},
              onRefresh: () async {},
            ),
          ),
        ),
      );

      expect(find.byKey(const Key('ai-npk-lock-banner')), findsOneWidget);
      expect(find.byKey(const Key('ai-health-label-vi')), findsOneWidget);
      expect(find.byKey(const Key('ai-confidence-advisory')), findsOneWidget);

      await tester.scrollUntilVisible(
        find.byKey(const Key('ai-measurement-metadata-card')),
        300,
      );
      expect(find.byKey(const Key('ai-measurement-metadata-card')), findsOneWidget);
      // Collapsed by default
      expect(find.textContaining('Cảnh báo đo lúc đất khô'), findsNothing);

      await tester.tap(find.text('Minh bạch nguồn đo & chuẩn cảm biến'));
      await tester.pumpAndSettle();
      expect(find.textContaining('Cảnh báo đo lúc đất khô'), findsOneWidget);
    });

    testWidgets('W3_override and T11 render texture source and age-conflict warning in StageSoilAnalysisCard', (tester) async {
      final w3 = AiRecommendation.fromJson(_w3OverridePayload());
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SingleChildScrollView(
              child: StageSoilAnalysisCard(
                analysis: w3.stageSoilAnalysis!,
                hydraulics: w3.soilHydraulics,
              ),
            ),
          ),
        ),
      );
      expect(find.textContaining('Đất thực địa: Đất cát pha thịt'), findsOneWidget);
      expect(find.textContaining('loamy_sand'), findsNothing);

      final t11 = AiRecommendation.fromJson(_t11AgeConflictPayload());
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SingleChildScrollView(
              child: StageSoilAnalysisCard(
                analysis: t11.stageSoilAnalysis!,
                onQuickTransitionStage: (_) {},
              ),
            ),
          ),
        ),
      );
      expect(find.textContaining('Cảnh báo tuổi cây:'), findsOneWidget);
      expect(find.textContaining('Chuyển sang Cây con'), findsOneWidget);
    });

    testWidgets('GeminiStatusPlaceholderCard renders 429 warning state cleanly', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: const Scaffold(
            body: GeminiStatusPlaceholderCard(
              geminiMeta: GeminiMeta(
                status: 'FAILED',
                rateLimited: true,
                error: 'Gemini tạm nghỉ 429, giữ nguyên AI Nội bộ.',
              ),
            ),
          ),
        ),
      );
      expect(
        find.text('Gemini AI đang tạm nghỉ chống quá tải (429)'),
        findsOneWidget,
      );
      expect(find.textContaining('AI Nội bộ'), findsOneWidget);
    });

    testWidgets('Legacy v1.2 snapshot hides all v2.0.1 blocks without crashing', (tester) async {
      final legacy = AiRecommendation.fromJson(_legacyV12Payload());
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: OverviewTab(
              latestData: _sampleSoilData(),
              aiRecommendation: legacy,
              isLoading: false,
              errorMessage: null,
              isAutoRefresh: false,
              isDeviceOnline: true,
              completedActionKeys: const {},
              onToggleActionStep: (_) {},
              onRefresh: () async {},
            ),
          ),
        ),
      );
      expect(find.byKey(const Key('ai-sensor-guard-banner')), findsNothing);
      expect(find.byKey(const Key('ai-npk-lock-banner')), findsNothing);
      expect(find.byKey(const Key('ai-confidence-advisory')), findsNothing);
      expect(find.byKey(const Key('ai-measurement-metadata-card')), findsNothing);
    });

    testWidgets('Zone editor preserves legacy free-text soilType without crashing dropdown', (tester) async {
      const legacyZone = FarmZoneItem(
        id: 77,
        farmId: 1,
        farmName: 'Vườn Test',
        name: 'Lô đất cũ',
        cropType: 'durian',
        soilType: 'Đất sỏi cơm',
      );
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => ElevatedButton(
                onPressed: () => showEditZoneCropSheet(ctx, zone: legacyZone),
                child: const Text('Mở sửa lô'),
              ),
            ),
          ),
        ),
      );
      await tester.tap(find.text('Mở sửa lô'));
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('zone-editor-soil-type-dropdown')), findsOneWidget);
      expect(find.text('Đất sỏi cơm (giá trị cũ)'), findsOneWidget);
    });

    testWidgets('SeasonManagerSheet shows quick planting year input ONLY for perennial crops', (tester) async {
      ApiService.configureAuth(storage: _InMemoryAuthStorage());
      ApiService.clientOverride = MockClient((req) async {
        if (req.url.path.endsWith('/seasons')) {
          return http.Response('[]', 200);
        }
        if (req.url.path.endsWith('/seasons/compare')) {
          return http.Response(
            jsonEncode({
              'zone_id': 10,
              'zone_name': 'Lô A',
              'season_count': 0,
              'seasons': [],
              'trend_notes_vi': [],
            }),
            200,
          );
        }
        return http.Response('{}', 200);
      });

      const perennialZone = FarmZoneItem(
        id: 10,
        farmId: 1,
        farmName: 'Vườn A',
        name: 'Lô Sầu riêng',
        cropType: 'durian',
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: Builder(
              builder: (ctx) => ElevatedButton(
                onPressed: () => showSeasonManagerSheet(ctx, zone: perennialZone),
                child: const Text('Mở vụ'),
              ),
            ),
          ),
        ),
      );

      await tester.tap(find.text('Mở vụ'));
      await tester.pumpAndSettle();

      // Perennial durian -> checkbox visible
      expect(find.byKey(const Key('season-use-year-only-checkbox')), findsOneWidget);
      await tester.tap(find.byKey(const Key('season-use-year-only-checkbox')));
      await tester.pumpAndSettle();
      expect(find.byKey(const Key('season-planting-year-field')), findsOneWidget);

      // Switch to annual crop 'Lúa nước' -> checkbox hidden, date picker button shown
      await tester.ensureVisible(
        find.byKey(const Key('season-new-crop-dropdown')),
      );
      await tester.tap(find.byKey(const Key('season-new-crop-dropdown')));
      await tester.pumpAndSettle();
      await tester.scrollUntilVisible(
        find.text('Lúa nước'),
        200,
        scrollable: find.byType(Scrollable).last,
      );
      await tester.pumpAndSettle();
      await tester.tap(find.text('Lúa nước').last);
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('season-use-year-only-checkbox')), findsNothing);
      expect(find.byKey(const Key('season-planting-year-field')), findsNothing);
      expect(find.byKey(const Key('season-pick-planted-date-btn')), findsOneWidget);
    });
  });
}
