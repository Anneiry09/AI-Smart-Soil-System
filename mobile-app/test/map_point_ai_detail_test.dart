import 'package:flutter/material.dart';
import 'package:flutter_map/flutter_map.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/offline_models.dart';
import 'package:smart_soil_app/models/survey_map.dart';
import 'package:smart_soil_app/screens/soil_map_screen.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/offline_soil_preview.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';

void main() {
  testWidgets(
    'tapping danger-scored map point on 360x640 shows color-coded AI card with score, soil condition, summary, actions and crops',
    (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final point = SurveyPointData(
        batchId: 401,
        telemetryRecordId: 901,
        lat: 10.8231,
        lon: 106.6297,
        accuracyM: 4.0,
        coordSource: 'gps_filtered',
        measuredAt: DateTime(2026, 12, 22, 9, 15),
        pointLabel: 'Góc Tây Lô B',
        dataQuality: 'VALID',
        metrics: const {
          'moisture': 28.0,
          'temperature': 29.0,
          'ec': 2100.0,
          'ph': 4.6,
          'nitrogen': 22.0,
          'phosphorus': 12.0,
          'potassium': 45.0,
        },
        aiSummary: const {
          'evaluation_id': 77,
          'health_code': 'KEM',
          'health_score': 38.0,
          'health_label_vi': 'Đất kém dinh dưỡng – Cần cải tạo',
          'soil_profile_code': 'ACID_SALINE',
          'profile_name': 'Đất phèn nhẹ',
          'risk_level': 'HIGH',
          'overall_title': 'Đất chua nặng & nghèo đạm',
          'overall_summary': 'pH thấp dưới 5.0 làm giảm hấp thu lân và gây nghẹt rễ.',
          'action_plan': [
            {
              'title': 'Bón vôi nông nghiệp',
              'detail': 'Rải 500 kg/ha vôi bột và tưới ẩm sau 48 giờ.',
            },
            {
              'title': 'Bổ sung phân hữu cơ hoai',
              'detail': 'Kết hợp phân lân dễ tiêu để phục hồi rễ.',
            },
          ],
          'recommended_crops': [
            {'crop_vi': 'Khóm (Dứa)', 'confidence_percent': 82.0},
            {'crop_vi': 'Khoai mì', 'confidence_percent': 68.5},
          ],
        },
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: false,
              isOfflineMode: true,
              cachedSurveyPoints: [point],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      final markerGesture = find.descendant(
        of: find.byType(MarkerLayer),
        matching: find.byType(GestureDetector),
      );
      await tester.tap(markerGesture.first);
      await tester.pumpAndSettle();

      final aiCardFinder = find.byKey(const Key('point-ai-diagnosis-card'));
      expect(aiCardFinder, findsOneWidget);
      final aiCard = tester.widget<Container>(aiCardFinder);
      expect((aiCard.decoration as BoxDecoration).color, AppColors.dangerBg);

      expect(find.textContaining('38/100'), findsOneWidget);
      expect(find.text('Cần xử lý sớm'), findsOneWidget);
      expect(find.text('Đất chua nặng & nghèo đạm'), findsOneWidget);
      expect(find.textContaining('Đất phèn nhẹ'), findsOneWidget);
      expect(
        find.text('pH thấp dưới 5.0 làm giảm hấp thu lân và gây nghẹt rễ.'),
        findsOneWidget,
      );
      expect(find.textContaining('Bón vôi nông nghiệp'), findsOneWidget);
      expect(find.textContaining('Khóm (Dứa)'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'tapping AIR_IDLE map point without AI evaluation explains dry/uninserted probe reason explicitly',
    (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final airPoint = SurveyPointData(
        batchId: 402,
        telemetryRecordId: 902,
        lat: 10.8231,
        lon: 106.6297,
        accuracyM: 5.0,
        coordSource: 'gps_filtered',
        measuredAt: DateTime(2026, 12, 22, 9, 20),
        pointLabel: 'Điểm đo khô',
        dataQuality: 'AIR_IDLE',
        metrics: const {
          'moisture': 2.8,
          'temperature': 29.0,
          'ec': 0.0,
          'ph': 6.8,
        },
        aiSummary: null,
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: false,
              isOfflineMode: true,
              cachedSurveyPoints: [airPoint],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      final markerGesture = find.descendant(
        of: find.byType(MarkerLayer),
        matching: find.byType(GestureDetector),
      );
      await tester.tap(markerGesture.first);
      await tester.pumpAndSettle();

      final aiCardFinder = find.byKey(const Key('point-ai-diagnosis-card'));
      expect(aiCardFinder, findsOneWidget);
      final aiCard = tester.widget<Container>(aiCardFinder);
      expect((aiCard.decoration as BoxDecoration).color, AppColors.warningBg);
      expect(find.textContaining('Chưa có điểm AI'), findsOneWidget);
      expect(find.textContaining('< 5%'), findsOneWidget);
      expect(tester.takeException(), isNull);
    },
  );

  testWidgets(
    'tapping offline pending marker shows temporary estimated score card and offline AI disclaimer',
    (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        AppToast.resetForTest();
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      final now = DateTime.utc(2026, 12, 22, 10, 0);
      final pending = OfflineBatchRecord(
        clientBatchUuid: 'pending-ai-card-01',
        userId: 7,
        deviceId: 'ESP32_SOIL_01',
        measuredAtUtc: now,
        lat: 10.8231,
        lon: 106.6297,
        accuracyM: 4.0,
        coordSource: 'gps_filtered',
        pointLabel: 'Điểm rẫy chưa sync',
        rawSamples: [
          OfflineRawSample(
            moisture: 56.0,
            temperature: 27.0,
            ec: 780.0,
            ph: 6.5,
            nitrogen: 75.0,
            phosphorus: 38.0,
            potassium: 120.0,
            capturedAtUtc: now,
          ),
        ],
        calibratedPreview: const {
          'moisture': 56.0,
          'temperature': 27.0,
          'ec': 780.0,
          'ph': 6.5,
          'nitrogen': 75.0,
          'phosphorus': 38.0,
          'potassium': 120.0,
        },
        status: OfflineBatchStatus.pending,
        createdAtUtc: now,
        updatedAtUtc: now,
      );

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: Scaffold(
            body: SoilMapScreen(
              deviceId: 'ESP32_SOIL_01',
              embeddedInTab: true,
              autoLoadOnInit: false,
              enableTileLayer: false,
              isOfflineMode: true,
              pendingOfflineBatches: [pending],
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      await tester.tap(
        find.byKey(const Key('offline-pending-marker-pending-ai-card-01')),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('offline-point-preview-card')), findsOneWidget);
      expect(find.textContaining('80/100'), findsOneWidget);
      expect(find.text(kOfflineAgronomicDisclaimer), findsWidgets);
      expect(tester.takeException(), isNull);
    },
  );
}
