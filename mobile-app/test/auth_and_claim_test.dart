import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/main.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/screens/auth_screen.dart';
import 'package:smart_soil_app/screens/control_tab.dart';
import 'package:smart_soil_app/screens/welcome_onboarding_screen.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/claim_qr_parser.dart';
import 'package:smart_soil_app/widgets/soil_stratigraphy_painter.dart';

void main() {
  group('parseClaimQrPayload', () {
    test('parses standard smartsoil://claim URI with device_id and claim_code', () {
      final parsed = parseClaimQrPayload(
        'smartsoil://claim?device_id=ESP32_FIELD_01&claim_code=NT-8492K7',
      );
      expect(parsed, isNotNull);
      expect(parsed!.deviceId, 'ESP32_FIELD_01');
      expect(parsed.claimCode, 'NT-8492K7');
    });

    test('parses smartsoil://claim URI using legacy code query key', () {
      final parsed = parseClaimQrPayload(
        'smartsoil://claim?device_id=ESP32_FIELD_02&code=nt-ab12cd',
      );
      expect(parsed, isNotNull);
      expect(parsed!.deviceId, 'ESP32_FIELD_02');
      expect(parsed.claimCode, 'NT-AB12CD');
    });

    test('parses JSON payload with device_id and claim_code', () {
      final parsed = parseClaimQrPayload(
        '{"device_id":"ESP32_FIELD_03","claim_code":"nt-99aa11"}',
      );
      expect(parsed, isNotNull);
      expect(parsed!.deviceId, 'ESP32_FIELD_03');
      expect(parsed.claimCode, 'NT-99AA11');
    });

    test('normalizes raw manual code with whitespace and lowercase', () {
      final parsedDash = parseClaimQrPayload('  nt-8492k7  ');
      expect(parsedDash, isNotNull);
      expect(parsedDash!.deviceId, isNull);
      expect(parsedDash.claimCode, 'NT-8492K7');

      final parsedShort = parseClaimQrPayload('8492k7');
      expect(parsedShort, isNotNull);
      expect(parsedShort!.claimCode, 'NT-8492K7');
    });

    test('rejects garbage or unsupported strings', () {
      expect(parseClaimQrPayload(''), isNull);
      expect(parseClaimQrPayload('   '), isNull);
      expect(parseClaimQrPayload('https://example.com/hello'), isNull);
      expect(parseClaimQrPayload('WIFI:T:WPA;S:Test;P:12345678;;'), isNull);
      expect(parseClaimQrPayload('abc'), isNull);
    });
  });

  test('AuthStorage.inMemory stores, reads and clears tokens and active device', () async {
    final storage = AuthStorage.inMemory();
    expect(await storage.readAccessToken(), isNull);

    await storage.saveSession(
      accessToken: 'acc_123',
      refreshToken: 'ref_456',
      user: AuthUser(
        id: 7,
        email: 'farmer@example.com',
        fullName: 'Nông dân A',
        role: 'USER',
        isActive: true,
      ),
    );
    await storage.saveActiveDeviceId('ESP32_FIELD_01');

    expect(await storage.readAccessToken(), 'acc_123');
    expect(await storage.readRefreshToken(), 'ref_456');
    expect((await storage.readUser())?.email, 'farmer@example.com');
    expect(await storage.readActiveDeviceId(), 'ESP32_FIELD_01');

    await storage.clearSession();
    expect(await storage.readAccessToken(), isNull);
    expect(await storage.readRefreshToken(), isNull);
    expect(await storage.readUser(), isNull);
  });

  testWidgets('AuthScreen validates email/password and toggles between login and register',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          onAuthenticated: (_) {},
        ),
      ),
    );

    expect(find.byType(AuthTopoBanner), findsOneWidget);
    expect(find.text('Đăng nhập'), findsWidgets);
    expect(
      find.descendant(
        of: find.byKey(const Key('auth-mode-register')),
        matching: find.text('Tạo tài khoản'),
      ),
      findsOneWidget,
    );

    // Bấm submit khi đang để trống -> hiển thị lỗi validate
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pump();
    expect(find.textContaining('email'), findsWidgets);

    // Chuyển sang tab Tạo tài khoản
    await tester.tap(find.byKey(const Key('auth-mode-register')));
    await tester.pumpAndSettle();
    expect(find.text('Họ và tên'), findsOneWidget);
    expect(find.text('Tạo tài khoản'), findsWidgets);
  });

  testWidgets(
      'AppShellScreen shows history in read-only mode, locks direct measure, and offers QR pairing when user owns no devices',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    final historicalSample = SoilData(
      id: 55,
      deviceId: 'ESP32_OLD_01',
      moisture: 61.5,
      temperature: 27.2,
      ec: 780,
      ph: 6.4,
      nitrogen: 45,
      phosphorus: 28,
      potassium: 85,
      createdAt: DateTime(2026, 12, 10, 8, 30),
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AppShellScreen(
          enableAutoFetch: false,
          currentUser: const AuthUser(
            id: 2,
            email: 'a@farm.vn',
            fullName: 'Nông dân A',
            role: 'USER',
            isActive: true,
          ),
          initialOwnedDevices: const [],
          initialHasHistoricalData: true,
          initialLatest: historicalSample,
          initialHistory: [historicalSample],
        ),
      ),
    );

    // Trạng thái 3: vẫn hiển thị dữ liệu lịch sử & banner đã ngắt kết nối
    expect(find.textContaining('Thiết bị đã ngắt kết nối'), findsOneWidget);
    expect(find.text('61.5'), findsOneWidget);
    expect(find.text('Kết nối thiết bị (Quét QR)'), findsWidgets);

    // Chuyển sang tab Đo & ESP32: không còn chọn phiên thử nghiệm & khóa nút đo
    await tester.tap(find.text('Đo & ESP32'));
    await tester.pumpAndSettle();
    expect(find.text('Quản lý phiên đo thực tế'), findsNothing);
    expect(find.text('Kết nối thiết bị (Quét QR)'), findsWidgets);

    final measureBtn = tester.widget<ElevatedButton>(
      find.byKey(const Key('measure-primary-cta')),
    );
    expect(measureBtn.onPressed, isNull);
  });

  testWidgets('ControlTab does not contain test-session widget or test-mode switch', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: Scaffold(
          body: ControlTab(
            hasActiveDevice: true,
            activeDevice: const OwnedDevice(
              id: 1,
              deviceId: 'ESP32_FIELD_01',
              name: 'Máy đo vườn 1',
              isMeasuring: false,
              isActive: true,
              isOnline: true,
            ),
            ownedDevices: const [
              OwnedDevice(
                id: 1,
                deviceId: 'ESP32_FIELD_01',
                name: 'Máy đo vườn 1',
                isMeasuring: false,
                isActive: true,
                isOnline: true,
              ),
            ],
            controlState: null,
            isControlBusy: false,
            onDeviceCommand: (String _, int? _, bool _, String _) async {},
            onRefresh: () async {},
          ),
        ),
      ),
    );

    expect(find.text('Quản lý phiên đo thực tế'), findsNothing);
    await tester.tap(find.text('Tùy chỉnh'));
    await tester.pumpAndSettle();
    expect(find.text('Đất trồng thực tế (chạy AI)'), findsNothing);
    expect(find.text('Nước cất'), findsNothing);
  });

  testWidgets(
      'Unauthenticated SmartSoilApp shows Living Soil Stratigraphy onboarding, swipes, and navigates to AuthScreen modes',
      (tester) async {
    tester.view.physicalSize = const Size(360, 640);
    tester.view.devicePixelRatio = 1.0;
    tester.platformDispatcher.accessibilityFeaturesTestValue =
        const FakeAccessibilityFeatures(disableAnimations: true);
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
      tester.platformDispatcher.clearAccessibilityFeaturesTestValue();
    });

    final storage = AuthStorage.inMemory();
    await tester.pumpWidget(
      SmartSoilApp(authStorage: storage, enableAutoFetch: false),
    );
    await tester.pumpAndSettle();

    expect(find.byType(WelcomeOnboardingScreen), findsOneWidget);
    expect(find.byType(AuthScreen), findsNothing);
    expect(find.byType(BackdropFilter), findsNothing);

    // Đã gỡ hoàn toàn chủ đề 3 tỉnh và thuật ngữ kỹ thuật khô
    for (final forbidden in const [
      'Quảng Ninh',
      'Khánh Hòa',
      'Đồng Nai',
      'GNSS',
      'Voronoi',
      'Modbus',
    ]) {
      expect(find.textContaining(forbidden), findsNothing);
    }

    expect(find.text('−5 cm'), findsOneWidget);
    expect(find.text('Đo 7 chỉ số đất ngay tại chỗ'), findsOneWidget);
    expect(find.text('62%'), findsOneWidget);
    expect(find.text('pH 6.4'), findsOneWidget);

    // Trượt ngang sang trang 2 (−18 cm)
    await tester.drag(
      find.byKey(const Key('onboarding-page-view')),
      const Offset(-360, 0),
    );
    await tester.pumpAndSettle();
    expect(find.text('−18 cm'), findsOneWidget);
    expect(find.text('Chốt tọa độ & bản đồ khu vườn'), findsOneWidget);

    // Trượt ngang sang trang 3 (−30 cm)
    await tester.drag(
      find.byKey(const Key('onboarding-page-view')),
      const Offset(-360, 0),
    );
    await tester.pumpAndSettle();
    expect(find.text('−30 cm'), findsOneWidget);
    expect(find.text('Nhận phác đồ chăm sóc từ AI'), findsOneWidget);
    expect(find.text('06:40 hôm nay'), findsOneWidget);

    // Bấm "Bỏ qua" -> mở AuthScreen ở tab Đăng nhập
    await tester.tap(find.byKey(const Key('onboarding-skip-btn')));
    await tester.pumpAndSettle();
    expect(find.byType(AuthScreen), findsOneWidget);
    expect(find.byKey(const Key('auth-fullname-field')), findsNothing);
    expect(find.byKey(const Key('auth-back-btn')), findsOneWidget);

    // Quay lại màn hình chào rồi bấm "Tạo tài khoản" -> mở AuthScreen ở tab Đăng ký
    await tester.tap(find.byKey(const Key('auth-back-btn')));
    await tester.pumpAndSettle();
    expect(find.byType(WelcomeOnboardingScreen), findsOneWidget);

    await tester.tap(find.byKey(const Key('onboarding-register-btn')));
    await tester.pumpAndSettle();
    expect(find.byType(AuthScreen), findsOneWidget);
    expect(find.byKey(const Key('auth-fullname-field')), findsOneWidget);

    // Quay lại rồi bấm "Đăng nhập" -> mở AuthScreen ở tab Đăng nhập
    await tester.tap(find.byKey(const Key('auth-back-btn')));
    await tester.pumpAndSettle();
    await tester.tap(find.byKey(const Key('onboarding-login-btn')));
    await tester.pumpAndSettle();
    expect(find.byType(AuthScreen), findsOneWidget);
    expect(find.byKey(const Key('auth-fullname-field')), findsNothing);
  });

  testWidgets(
      'WelcomeOnboardingScreen pauses ambient animation on background lifecycle and respects disableAnimations',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: WelcomeOnboardingScreen(
          onSkip: () {},
          onLogin: () {},
          onRegister: () {},
        ),
      ),
    );

    await tester.pump(const Duration(milliseconds: 500));
    expect(tester.takeException(), isNull);

    // Khóa màn hình / vào background -> dừng AnimationController
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.paused);
    await tester.pump(const Duration(milliseconds: 50));
    expect(tester.binding.hasScheduledFrame, isFalse);

    // Quay lại foreground -> hoạt động lại an toàn
    tester.binding.handleAppLifecycleStateChanged(AppLifecycleState.resumed);
    await tester.pump(const Duration(milliseconds: 100));
    expect(tester.takeException(), isNull);
  });

  testWidgets(
      'Authenticated SmartSoilApp skips WelcomeOnboardingScreen and opens AppShellScreen directly',
      (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    final storage = AuthStorage.inMemory();
    await storage.saveSession(
      accessToken: 'valid_access_token',
      refreshToken: 'valid_refresh_token',
      user: const AuthUser(
        id: 9,
        email: 'grower@nongthinh.vn',
        fullName: 'Nhà vườn Đồng Nai',
        role: 'USER',
        isActive: true,
      ),
    );

    await tester.pumpWidget(
      SmartSoilApp(authStorage: storage, enableAutoFetch: false),
    );
    await tester.pumpAndSettle();

    expect(find.byType(WelcomeOnboardingScreen), findsNothing);
    expect(find.byType(AuthScreen), findsNothing);
    expect(find.byType(AppShellScreen), findsOneWidget);
  });
}
