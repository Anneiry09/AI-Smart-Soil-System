import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/screens/history_tab.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/theme/app_theme.dart';

SoilData _makeMedian(int id) => SoilData(
      id: id,
      deviceId: 'ESP32_PAGE_01',
      moisture: 55.0 + (id % 5),
      temperature: 27.0,
      ec: 820,
      ph: 6.4,
      nitrogen: 45,
      phosphorus: 25,
      potassium: 85,
      sampleCount: 10,
      environmentLabel: 'Lô mẫu #$id',
      createdAt: DateTime(2026, 12, 24, 8, id % 60),
    );

RawSoilData _makeRaw(int id) => RawSoilData(
      id: id,
      deviceId: 'ESP32_PAGE_01',
      controlEpoch: 1,
      moisture: 54.0,
      temperature: 27.2,
      ec: 810,
      ph: 6.5,
      nitrogen: 42,
      phosphorus: 24,
      potassium: 80,
      dataQuality: 'VALID',
      createdAt: DateTime(2026, 12, 24, 9, id % 60),
    );

void main() {
  tearDown(() {
    ApiService.clientOverride = null;
  });

  test('ApiService.fetchTelemetryHistoryPage & fetchRawTelemetryHistoryPage send offset/limit and parse X-Total-Count', () async {
    final requestedUrls = <Uri>[];
    ApiService.clientOverride = MockClient((req) async {
      requestedUrls.add(req.url);
      if (req.url.path.endsWith('/telemetry/history')) {
        return http.Response(
          jsonEncode([
            {
              'id': 25,
              'device_id': 'ESP32_PAGE_01',
              'moisture': 60.0,
              'temperature': 27.0,
              'ec': 800.0,
              'ph': 6.4,
              'nitrogen': 40.0,
              'phosphorus': 20.0,
              'potassium': 80.0,
              'created_at': '2026-12-24T08:00:00Z',
            },
          ]),
          200,
          headers: {'x-total-count': '25', 'content-type': 'application/json'},
        );
      }
      if (req.url.path.endsWith('/telemetry/raw/history')) {
        return http.Response(
          jsonEncode([
            {
              'id': 125,
              'device_id': 'ESP32_PAGE_01',
              'control_epoch': 2,
              'moisture': 59.0,
              'temperature': 27.1,
              'ec': 790.0,
              'ph': 6.5,
              'nitrogen': 39.0,
              'phosphorus': 19.0,
              'potassium': 79.0,
              'data_quality': 'VALID',
              'created_at': '2026-12-24T08:00:05Z',
            },
          ]),
          200,
          headers: {'x-total-count': '32', 'content-type': 'application/json'},
        );
      }
      return http.Response('[]', 200);
    });

    final medianPage2 = await ApiService.fetchTelemetryHistoryPage(
      deviceId: 'ESP32_PAGE_01',
      page: 2,
      pageSize: 10,
      zoneId: 7,
    );
    expect(medianPage2.page, 2);
    expect(medianPage2.totalCount, 25);
    expect(medianPage2.totalPages, 3);
    expect(medianPage2.items.length, 1);
    expect(requestedUrls.first.queryParameters['offset'], '10');
    expect(requestedUrls.first.queryParameters['limit'], '10');
    expect(requestedUrls.first.queryParameters['zone_id'], '7');

    final rawPage3 = await ApiService.fetchRawTelemetryHistoryPage(
      deviceId: 'ESP32_PAGE_01',
      page: 3,
      pageSize: 10,
    );
    expect(rawPage3.page, 3);
    expect(rawPage3.totalCount, 32);
    expect(rawPage3.totalPages, 4);
    expect(rawPage3.items.length, 1);
    expect(requestedUrls.last.queryParameters['offset'], '20');
    expect(requestedUrls.last.queryParameters['limit'], '10');
  });

  testWidgets('HistoryTab paginates 10 items per page for both median and raw sheet', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    final allMedian = List.generate(25, (i) => _makeMedian(25 - i));
    final allRaw = List.generate(23, (i) => _makeRaw(200 - i));

    int medianPage = 1;
    int rawPage = 1;
    final loadedMedianPages = <int>[];
    final loadedRawPages = <int>[];

    List<SoilData> sliceMedian(int page) {
      final start = (page - 1) * 10;
      return allMedian.sublist(start, (start + 10).clamp(0, allMedian.length));
    }

    List<RawSoilData> sliceRaw(int page) {
      final start = (page - 1) * 10;
      return allRaw.sublist(start, (start + 10).clamp(0, allRaw.length));
    }

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: StatefulBuilder(
            builder: (context, setState) => HistoryTab(
              medianHistory: sliceMedian(medianPage),
              rawHistory: sliceRaw(rawPage),
              pageSize: 10,
              currentMedianPage: medianPage,
              totalMedianCount: allMedian.length,
              onLoadMedianPage: (p) async {
                loadedMedianPages.add(p);
                setState(() => medianPage = p);
              },
              currentRawPage: rawPage,
              totalRawCount: allRaw.length,
              onLoadRawPage: (p) async {
                loadedRawPages.add(p);
                setState(() => rawPage = p);
              },
              onRefresh: () async {},
              onDeleteSingleRaw: (_) async {},
              onDeleteBulkRaw: (_) async {},
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Median page 1/3 shows items 25..16
    expect(find.text('Lô mẫu #25'), findsOneWidget);
    expect(find.text('Lô mẫu #15'), findsNothing);

    // Scroll to pager bar at bottom of ListView
    final nextBtn = find.byKey(const Key('median-pager-next'));
    await tester.scrollUntilVisible(
      nextBtn,
      250,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.ensureVisible(nextBtn);
    await tester.pumpAndSettle();
    expect(find.text('Trang 1 / 3'), findsOneWidget);

    // Go to median page 2/3
    await tester.tap(nextBtn);
    await tester.pumpAndSettle();
    expect(loadedMedianPages, [2]);
    expect(find.text('Lô mẫu #15'), findsOneWidget);
    await tester.scrollUntilVisible(
      nextBtn,
      250,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.ensureVisible(nextBtn);
    await tester.pumpAndSettle();
    expect(find.text('Trang 2 / 3'), findsOneWidget);

    // Scroll back up to open Raw History sheet
    final rawBtn = find.byKey(const Key('history-open-raw-btn'));
    await tester.scrollUntilVisible(
      rawBtn,
      -250,
      scrollable: find.byType(Scrollable).first,
    );
    await tester.ensureVisible(rawBtn);
    await tester.pumpAndSettle();
    await tester.tap(rawBtn);
    await tester.pumpAndSettle();
    expect(find.text('Thô #200'), findsOneWidget);
    expect(find.text('Trang 1 / 3'), findsOneWidget);

    final rawNext = find.byKey(const Key('raw-pager-next'));
    await tester.ensureVisible(rawNext);
    await tester.pumpAndSettle();
    await tester.tap(rawNext);
    await tester.pumpAndSettle();
    expect(loadedRawPages, [2]);
    expect(find.text('Thô #190'), findsOneWidget);
    expect(find.text('Trang 2 / 3'), findsOneWidget);
  });
}
