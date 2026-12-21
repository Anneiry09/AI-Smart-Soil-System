import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/farmer_labels.dart';
import 'package:smart_soil_app/widgets/active_measure_mini_bar.dart';

void main() {
  testWidgets('ActiveMeasureMiniBar renders SINGLE_BATCH progress, GPS status, and Stop button on 360x640', (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    int stopCalls = 0;
    final ctrl = DeviceControlState.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'is_measuring': true,
      'mode': 'SINGLE_BATCH',
      'is_online': true,
      'collected_in_batch': 4,
      'target_sample_count': 10,
      'batch_size': 10,
      'sample_interval_ms': 5000,
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: Align(
            alignment: Alignment.bottomCenter,
            child: ActiveMeasureMiniBar(
              controlState: ctrl,
              isBusy: false,
              gpsAccuracyM: 5.5,
              onStop: () => stopCalls++,
            ),
          ),
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('active-measure-mini-bar')), findsOneWidget);
    expect(
      find.text(FarmerLabels.formatRemainingCountdown(4, 10, 5000)),
      findsOneWidget,
    );
    expect(find.text('(4/10)'), findsOneWidget);
    expect(find.text('Định vị tốt'), findsOneWidget);
    expect(find.byType(LinearProgressIndicator), findsOneWidget);
    expect(tester.takeException(), isNull);

    await tester.tap(find.byKey(const Key('mini-bar-stop-btn')));
    await tester.pumpAndSettle();
    expect(stopCalls, 1);
  });

  testWidgets('ActiveMeasureMiniBar renders CONTINUOUS mode and disables stop when busy', (tester) async {
    final ctrl = DeviceControlState.fromJson({
      'device_id': 'ESP32_SOIL_01',
      'is_measuring': true,
      'mode': 'CONTINUOUS',
      'is_online': true,
      'collected_in_batch': 3,
      'batch_size': 10,
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: ActiveMeasureMiniBar(
            controlState: ctrl,
            isBusy: true,
            gpsAvailable: false,
            onStop: () {},
          ),
        ),
      ),
    );
    await tester.pump();

    expect(find.text('Đang đo tự động tại chỗ… (3/10)'), findsOneWidget);
    final stopBtn = tester.widget<OutlinedButton>(
      find.byKey(const Key('mini-bar-stop-btn')),
    );
    expect(stopBtn.onPressed, isNull);
  });
}
