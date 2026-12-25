import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/device_control.dart';
import 'package:smart_soil_app/models/zone_map_summary.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';
import 'package:smart_soil_app/widgets/pin_confirmation_sheet.dart';
import 'package:smart_soil_app/widgets/zone_picker_sheet.dart';

void main() {
  test('shouldAutoSaveGpsLocation honors 12.0 m boundary strictly', () {
    expect(shouldAutoSaveGpsLocation(4.2), isTrue);
    expect(shouldAutoSaveGpsLocation(12.0), isTrue);
    expect(shouldAutoSaveGpsLocation(12.1), isFalse);
    expect(shouldAutoSaveGpsLocation(0.0), isFalse);
    expect(shouldAutoSaveGpsLocation(-3.0), isFalse);
    expect(shouldAutoSaveGpsLocation(null), isFalse);
    expect(shouldAutoSaveGpsLocation(double.nan), isFalse);
  });

  testWidgets('AppShellScreen shows top zone pill, settings entry, and opens zone gate when no zone selected',
      (tester) async {
    addTearDown(AppToast.resetForTest);
    final user = AuthUser(
      id: 1,
      email: 'farmer@smartsoil.vn',
      fullName: 'Nguyễn Văn An',
      role: 'USER',
      isActive: true,
      hasPassword: true,
      emailVerified: true,
      phoneVerified: true,
      preferredOtpChannel: 'email',
    );
    final dev = OwnedDevice.fromJson({
      'id': 1,
      'device_id': 'ESP32_SOIL_01',
      'name': 'Máy đo #01',
      'is_online': true,
      'is_measuring': false,
    });

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: user,
          initialOwnedDevices: [dev],
          initialControl: DeviceControlState.fromJson({
            'device_id': 'ESP32_SOIL_01',
            'mode': 'OFF',
            'is_measuring': false,
            'is_online': true,
            'collected_in_batch': 0,
            'batch_size': 10,
          }),
          onLogout: () {},
        ),
      ),
    );

    // Thanh chọn lô trên AppBar & nút Cài đặt
    expect(find.byKey(const Key('top-zone-pill')), findsOneWidget);
    expect(find.text('Chọn lô vườn'), findsOneWidget);
    expect(find.byKey(const Key('appbar-settings-btn')), findsOneWidget);

    // Bấm nút Đo tròn giữa khi chưa chọn lô -> mở bảng chọn/tạo lô bắt buộc
    await tester.tap(find.byKey(const Key('center-measure-fab')));
    await tester.pumpAndSettle();
    expect(find.text('Tạo lô vườn mới'), findsOneWidget);
    expect(find.byKey(const Key('zone-editor-crop-dropdown')), findsOneWidget);

    // Đóng sheet và bấm nút Cài đặt góc trên phải -> mở màn hình Cài đặt & Hồ sơ
    await tester.tap(find.byIcon(Icons.close_rounded));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('appbar-settings-btn')));
    await tester.pumpAndSettle();
    expect(find.text('Cài đặt & Hồ sơ'), findsOneWidget);
    expect(find.byKey(const Key('settings-auto-refresh-switch')), findsOneWidget);
    expect(find.byKey(const Key('settings-logout-btn')), findsOneWidget);
  });

  testWidgets('PinConfirmationSheet hides optional note TextField until toggle button tapped',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () {
                showOfflinePinConfirmationSheet(
                  ctx,
                  initialLat: 10.8231,
                  initialLon: 106.6297,
                  initialAccuracyM: 22.0,
                );
              },
              child: const Text('Mở ghim'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Mở ghim'));
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('pin-toggle-note-btn')), findsOneWidget);
    expect(find.byKey(const Key('pin-optional-note-field')), findsNothing);

    await tester.ensureVisible(find.byKey(const Key('pin-toggle-note-btn')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('pin-toggle-note-btn')));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('pin-optional-note-field')), findsOneWidget);
  });

  testWidgets('showZonePickerSheet lists zones with crop labels and allows selection',
      (tester) async {
    FarmZoneItem? picked;
    final zones = [
      const FarmZoneItem(
        id: 1,
        farmId: 1,
        farmName: 'Vườn chính',
        name: 'Lô A',
        cropType: 'durian',
      ),
      const FarmZoneItem(
        id: 2,
        farmId: 1,
        farmName: 'Vườn chính',
        name: 'Lô B',
        cropType: null,
      ),
    ];

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: Builder(
            builder: (ctx) => ElevatedButton(
              onPressed: () async {
                picked = await showZonePickerSheet(
                  ctx,
                  zones: zones,
                  selectedZoneId: 1,
                );
              },
              child: const Text('Chọn lô'),
            ),
          ),
        ),
      ),
    );

    await tester.tap(find.text('Chọn lô'));
    await tester.pumpAndSettle();

    expect(find.text('Lô A'), findsOneWidget);
    expect(find.text('Cây trồng: Sầu riêng'), findsOneWidget);
    expect(find.text('Cây trồng: Đất trống (chưa trồng gì)'), findsOneWidget);

    await tester.tap(find.byKey(const Key('zone-picker-item-2')));
    await tester.pumpAndSettle();
    expect(picked?.id, 2);
  });
}
