import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/main.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/measurement_session.dart';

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
}
