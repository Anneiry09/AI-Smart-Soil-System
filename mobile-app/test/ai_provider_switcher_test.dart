import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/ai_recommendation.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/overview_tab.dart';
import 'package:smart_soil_app/screens/soil_map_screen.dart';
import 'package:smart_soil_app/widgets/ai_comparison_card.dart';
import 'package:smart_soil_app/widgets/ai_provider_switcher.dart';

AiRecommendation _makeDualAi({
  GeminiMeta? geminiMeta,
  AiRecommendation? geminiRec,
}) {
  return AiRecommendation(
    evaluationId: 10,
    deviceId: 'ESP32_TEST',
    provider: 'internal',
    isHardwareError: false,
    overallTitle: 'Đất cân bằng tốt (Nội bộ)',
    overallSummary: 'Tóm tắt AI nội bộ.',
    primaryRisk: 'Thổ nhưỡng ổn định',
    riskLevel: 'LOW',
    healthScore: 84,
    healthCode: 'GOOD',
    soilProfile: SoilProfileSummary(
      profileCode: 'DAT_TRUNG_TINH_TOT',
      profileName: 'Đất thịt trung tính',
    ),
    faultReasons: const [],
    pillars: const [],
    topCrops: [
      CropSuggestion(cropNameVi: 'Cà phê Robusta', confidence: 0.90),
      CropSuggestion(cropNameVi: 'Hồ tiêu', confidence: 0.80),
    ],
    actionPlan: [
      ActionStep(
        step: 1,
        priority: 'CHAM_SOC',
        priorityVi: 'Chăm sóc',
        title: 'Duy trì ẩm gốc',
        detail: 'Tủ gốc giữ ẩm.',
      ),
    ],
    geminiMeta: geminiMeta,
    geminiRecommendation: geminiRec,
  );
}

void main() {
  testWidgets('AiProviderSwitcher switches between internal, gemini and compare', (
    tester,
  ) async {
    AiProviderMode selected = AiProviderMode.internal;

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: StatefulBuilder(
            builder: (context, setState) => AiProviderSwitcher(
              selectedMode: selected,
              geminiMeta: const GeminiMeta(
                status: 'COMPLETED',
                model: 'gemini-3-flash-preview',
              ),
              onChanged: (mode) => setState(() => selected = mode),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Gemini AI'));
    await tester.pumpAndSettle();
    expect(selected, AiProviderMode.gemini);

    await tester.tap(find.text('So sánh'));
    await tester.pumpAndSettle();
    expect(selected, AiProviderMode.compare);
  });

  testWidgets('AiComparisonCard renders scores, delta, crops and step 1 side-by-side', (
    tester,
  ) async {
    final gemRec = AiRecommendation(
      evaluationId: 10,
      deviceId: 'ESP32_TEST',
      provider: 'gemini',
      isHardwareError: false,
      overallTitle: 'Đất chua nhẹ (Gemini)',
      primaryRisk: 'pH hơi chua',
      riskLevel: 'MEDIUM',
      healthScore: 78,
      healthCode: 'GOOD',
      soilProfile: SoilProfileSummary(
        profileCode: 'DAT_CHUA_NHE',
        profileName: 'Đất đỏ bazan chua nhẹ',
      ),
      faultReasons: const [],
      pillars: const [],
      topCrops: [
        CropSuggestion(cropNameVi: 'Cà phê Robusta', confidence: 0.92),
        CropSuggestion(cropNameVi: 'Sầu riêng', confidence: 0.77),
      ],
      actionPlan: [
        ActionStep(
          step: 1,
          priority: 'CHAM_SOC',
          priorityVi: 'Chăm sóc',
          title: 'Bổ sung hữu cơ đệm pH',
          detail: 'Bón phân chuồng hoai.',
        ),
      ],
    );

    final internal = _makeDualAi(
      geminiMeta: const GeminiMeta(
        status: 'COMPLETED',
        model: 'gemini-3-flash-preview',
      ),
      geminiRec: gemRec,
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: SingleChildScrollView(
            child: AiComparisonCard(
              internalAi: internal,
              geminiMeta: internal.geminiMeta,
            ),
          ),
        ),
      ),
    );

    expect(find.text('84/100'), findsOneWidget);
    expect(find.text('78/100'), findsOneWidget);
    expect(find.textContaining('Δ 6'), findsOneWidget);
    expect(find.text('Đất thịt trung tính'), findsOneWidget);
    expect(find.text('Đất đỏ bazan chua nhẹ'), findsOneWidget);
    expect(find.textContaining('Duy trì ẩm gốc'), findsOneWidget);
    expect(find.textContaining('Bổ sung hữu cơ đệm pH'), findsOneWidget);
  });

  testWidgets('GeminiStatusPlaceholderCard handles PENDING and legacy retry CTA', (
    tester,
  ) async {
    var retried = false;

    // PENDING state -> shows spinner and waiting text
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: GeminiStatusPlaceholderCard(
            geminiMeta: GeminiMeta(status: 'PENDING', model: 'gemini-3-flash-preview'),
          ),
        ),
      ),
    );
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    expect(find.textContaining('Gemini AI đang phân tích'), findsOneWidget);

    // Legacy / null state -> shows trigger button
    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: GeminiStatusPlaceholderCard(
            geminiMeta: null,
            onRetryGemini: () => retried = true,
          ),
        ),
      ),
    );
    final btn = find.text('Phân tích bằng Gemini');
    expect(btn, findsOneWidget);
    await tester.tap(btn);
    expect(retried, isTrue);
  });

  testWidgets('OverviewTab respects heartbeat isDeviceOnline instead of old measurement timestamp', (
    tester,
  ) async {
    final oldMeasurement = SoilData(
      id: 1,
      deviceId: 'ESP32_SOIL_01',
      moisture: 19.1,
      temperature: 30.9,
      ec: 120,
      ph: 5.9,
      nitrogen: 10,
      phosphorus: 10,
      potassium: 30,
      createdAt: DateTime.now().subtract(const Duration(minutes: 10)),
    );

    await tester.pumpWidget(
      MaterialApp(
        home: Scaffold(
          body: OverviewTab(
            latestData: oldMeasurement,
            aiRecommendation: _makeDualAi(),
            isLoading: false,
            errorMessage: null,
            isAutoRefresh: true,
            isDeviceOnline: true,
            completedActionKeys: const {},
            onToggleActionStep: (_) {},
            onRefresh: () async {},
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.textContaining('ESP32 đang ngoại tuyến'), findsNothing);
  });

  testWidgets('SoilMapScreen switches to Zones sub-tab with zone cards and delete button', (
    tester,
  ) async {
    await tester.pumpWidget(
      const MaterialApp(
        home: Scaffold(
          body: SoilMapScreen(
            embeddedInTab: true,
            autoLoadOnInit: false,
            enableTileLayer: false,
            selectedZoneId: 1,
            cachedZones: [
              FarmZoneItem(
                id: 1,
                farmId: 1,
                farmName: 'Vườn chính',
                name: 'Lô sóng thần',
                cropType: null,
                soilType: 'loamy_sand',
              ),
            ],
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('map-subtab-map')), findsOneWidget);
    expect(find.byKey(const Key('map-subtab-zones')), findsOneWidget);

    await tester.tap(find.byKey(const Key('map-subtab-zones')));
    await tester.pumpAndSettle();

    expect(find.text('Lô sóng thần'), findsOneWidget);
    expect(find.textContaining('Đất cát pha thịt'), findsOneWidget);
    expect(find.byKey(const Key('zone-card-delete-1')), findsOneWidget);
    expect(find.byKey(const Key('zone-card-season-1')), findsOneWidget);
  });
}
