import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/widgets/unified_measure_dock.dart';

void main() {
  group('resolveCenterMeasureMode', () {
    test('returns noDevice when no active device is bound', () {
      expect(
        resolveCenterMeasureMode(
          hasActiveDevice: false,
          isPhoneOffline: false,
          isDeviceOnline: true,
          isBleConnected: false,
          isMeasuringOnline: false,
        ),
        CenterMeasureMode.noDevice,
      );
    });

    test('prioritizes measuringOnline when an online measurement is active', () {
      expect(
        resolveCenterMeasureMode(
          hasActiveDevice: true,
          isPhoneOffline: false,
          isDeviceOnline: true,
          isBleConnected: true,
          isMeasuringOnline: true,
        ),
        CenterMeasureMode.measuringOnline,
      );
    });

    test('returns offlineBleConnected when BLE session is active even if phone & device are online', () {
      expect(
        resolveCenterMeasureMode(
          hasActiveDevice: true,
          isPhoneOffline: false,
          isDeviceOnline: true,
          isBleConnected: true,
          isMeasuringOnline: false,
        ),
        CenterMeasureMode.offlineBleConnected,
      );
    });

    test('returns onlineWifi only when phone is online, ESP32 is online, and BLE is not connected', () {
      expect(
        resolveCenterMeasureMode(
          hasActiveDevice: true,
          isPhoneOffline: false,
          isDeviceOnline: true,
          isBleConnected: false,
          isMeasuringOnline: false,
        ),
        CenterMeasureMode.onlineWifi,
      );
    });

    test('routes to offlineBle when phone has 4G/5G but ESP32 is offline', () {
      expect(
        resolveCenterMeasureMode(
          hasActiveDevice: true,
          isPhoneOffline: false,
          isDeviceOnline: false,
          isBleConnected: false,
          isMeasuringOnline: false,
        ),
        CenterMeasureMode.offlineBle,
      );
    });

    test('routes to offlineBle when phone is offline regardless of cached device online flag', () {
      expect(
        resolveCenterMeasureMode(
          hasActiveDevice: true,
          isPhoneOffline: true,
          isDeviceOnline: true,
          isBleConnected: false,
          isMeasuringOnline: false,
        ),
        CenterMeasureMode.offlineBle,
      );
    });
  });

  group('UnifiedBottomBar & CenterMeasureFab widgets', () {
    testWidgets('renders 4 tabs around center FAB cleanly on 360x640 and handles taps', (tester) async {
      tester.view.physicalSize = const Size(360, 640);
      tester.view.devicePixelRatio = 1.0;
      addTearDown(() {
        tester.view.resetPhysicalSize();
        tester.view.resetDevicePixelRatio();
      });

      int selectedIndex = 0;
      int centerTaps = 0;

      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: StatefulBuilder(
            builder: (context, setState) => Scaffold(
              body: const Center(child: Text('Body')),
              floatingActionButtonLocation:
                  FloatingActionButtonLocation.centerDocked,
              floatingActionButton: CenterMeasureFab(
                mode: CenterMeasureMode.onlineWifi,
                onPressed: () => centerTaps++,
              ),
              bottomNavigationBar: UnifiedBottomBar(
                selectedIndex: selectedIndex,
                onDestinationSelected: (idx) => setState(() => selectedIndex = idx),
                centerCaption: centerMeasureCaption(CenterMeasureMode.onlineWifi),
              ),
            ),
          ),
        ),
      );
      await tester.pumpAndSettle();

      expect(find.byKey(const Key('unified-bottom-nav')), findsOneWidget);
      expect(find.byKey(const Key('center-measure-fab')), findsOneWidget);
      expect(find.text('Tổng quan'), findsOneWidget);
      expect(find.text('Thiết bị'), findsOneWidget);
      expect(find.text('Bản đồ'), findsOneWidget);
      expect(find.text('Lịch sử'), findsOneWidget);
      expect(find.text('Đo'), findsOneWidget);
      expect(tester.takeException(), isNull);

      for (int idx = 0; idx < 4; idx++) {
        await tester.tap(find.byKey(Key('nav-tab-$idx')));
        await tester.pumpAndSettle();
        expect(selectedIndex, idx);
      }

      // Tap center FAB including upper protruding area
      final fabRect = tester.getRect(find.byKey(const Key('center-measure-fab')));
      await tester.tapAt(Offset(fabRect.center.dx, fabRect.top + 8));
      await tester.pumpAndSettle();
      expect(centerTaps, 1);
    });

    testWidgets('CenterMeasureFab renders progress, BLE badges, and QR no-device states', (tester) async {
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: const Scaffold(
            body: Column(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                CenterMeasureFab(
                  mode: CenterMeasureMode.measuringOnline,
                  collectedSamples: 4,
                  targetSamples: 10,
                ),
                SizedBox(height: 12),
                CenterMeasureFab(mode: CenterMeasureMode.offlineBle),
                SizedBox(height: 12),
                CenterMeasureFab(mode: CenterMeasureMode.offlineBleConnected),
                SizedBox(height: 12),
                CenterMeasureFab(mode: CenterMeasureMode.noDevice),
              ],
            ),
          ),
        ),
      );
      await tester.pump();

      expect(find.text('4/10'), findsOneWidget);
      expect(find.byType(CircularProgressIndicator), findsOneWidget);
      expect(find.byIcon(Icons.bluetooth_searching_rounded), findsOneWidget);
      expect(find.byIcon(Icons.bluetooth_connected_rounded), findsOneWidget);
      expect(find.byIcon(Icons.qr_code_scanner_rounded), findsOneWidget);
    });
  });
}
