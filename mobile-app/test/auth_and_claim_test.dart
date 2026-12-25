import 'package:flutter/foundation.dart' show debugDefaultTargetPlatformOverride;
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/main.dart';
import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/models/soil_data.dart';
import 'package:smart_soil_app/screens/app_shell_screen.dart';
import 'package:smart_soil_app/screens/auth_screen.dart';
import 'package:smart_soil_app/screens/control_tab.dart';
import 'package:smart_soil_app/screens/profile_privacy_screen.dart';
import 'package:smart_soil_app/screens/welcome_onboarding_screen.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/services/firebase_phone_service.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/claim_qr_parser.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';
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
          initialAuthConfig: const AuthConfig.fallback(),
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

    // Chuyển sang tab Thiết bị: không còn chọn phiên thử nghiệm & khóa nút đo liên tục
    await tester.tap(find.text('Thiết bị'));
    await tester.pumpAndSettle();
    expect(find.text('Quản lý phiên đo thực tế'), findsNothing);
    expect(find.text('Kết nối thiết bị (Quét QR)'), findsWidgets);

    await tester.tap(find.byKey(const Key('device-row-continuous')));
    await tester.pumpAndSettle();
    final continuousBtn = tester.widget<OutlinedButton>(
      find.byKey(const Key('continuous-measure-cta')),
    );
    expect(continuousBtn.onPressed, isNull);
  });

  testWidgets('ControlTab does not contain test-session widget or env-label input', (tester) async {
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
    expect(find.text('Đất trồng thực tế (chạy AI)'), findsNothing);
    expect(find.text('Nước cất'), findsNothing);
    expect(find.text('Nhãn vị trí hoặc loại đất mặc định'), findsNothing);
    expect(find.text('Lưu nhãn môi trường'), findsNothing);
    expect(find.byKey(const Key('device-row-continuous')), findsOneWidget);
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

  group('Auth OTP & Google OAuth models', () {
    test('AuthConfig.fromJson parses flags, Firebase configs, client id, TTL and fallback defaults', () {
      final cfg = AuthConfig.fromJson({
        'email_enabled': true,
        'sms_enabled': true,
        'sms_provider': 'firebase',
        'google_enabled': true,
        'google_web_client_id': ' 123-abc.apps.googleusercontent.com ',
        'otp_expire_seconds': 300,
        'firebase_web_config': {
          'api_key': 'web-key',
          'auth_domain': 'smart-soil.firebaseapp.com',
          'project_id': 'smart-soil-proj',
          'app_id': '1:123:web:abc',
          'messaging_sender_id': '123456',
        },
        'firebase_mobile_config': {
          'project_id': 'smart-soil-proj',
          'messaging_sender_id': '123456',
          'android_api_key': 'android-key',
          'android_app_id': '1:123:android:abc',
          'ios_api_key': 'ios-key',
          'ios_app_id': '1:123:ios:def',
          'ios_bundle_id': 'com.smartsoil.app',
        },
      });
      expect(cfg.emailEnabled, isTrue);
      expect(cfg.smsEnabled, isTrue);
      expect(cfg.smsProvider, 'firebase');
      expect(cfg.googleEnabled, isTrue);
      expect(cfg.googleWebClientId, '123-abc.apps.googleusercontent.com');
      expect(cfg.otpExpireSeconds, 300);
      expect(cfg.firebaseWebConfig, isNotNull);
      expect(cfg.firebaseWebConfig!.isComplete, isTrue);
      expect(cfg.firebaseWebConfig!.projectId, 'smart-soil-proj');
      expect(cfg.firebaseMobileConfig, isNotNull);
      expect(cfg.firebaseMobileConfig!.hasAndroidConfig, isTrue);
      expect(cfg.firebaseMobileConfig!.hasIosConfig, isTrue);
      expect(cfg.firebaseMobileConfig!.iosBundleId, 'com.smartsoil.app');

      final empty = AuthConfig.fromJson({
        'email_enabled': false,
        'sms_enabled': false,
        'google_enabled': false,
        'google_web_client_id': '   ',
      });
      expect(empty.emailEnabled, isFalse);
      expect(empty.smsEnabled, isFalse);
      expect(empty.smsProvider, 'firebase');
      expect(empty.googleEnabled, isFalse);
      expect(empty.googleWebClientId, isNull);
      expect(empty.otpExpireSeconds, 300);
      expect(empty.firebaseWebConfig, isNull);
      expect(empty.firebaseMobileConfig, isNull);

      const fallback = AuthConfig.fallback();
      expect(fallback.emailEnabled, isTrue);
      expect(fallback.smsEnabled, isFalse);
      expect(fallback.smsProvider, 'firebase');
      expect(fallback.googleEnabled, isFalse);
      expect(fallback.googleWebClientId, isNull);
      expect(fallback.otpExpireSeconds, 300);
      expect(fallback.firebaseWebConfig, isNull);
      expect(fallback.firebaseMobileConfig, isNull);
      expect(fallback.isFirebaseSmsConfiguredForCurrentPlatform, isFalse);
    });

    test('OtpChallengeResponse.fromJson parses provider, phone_e164, and safe defaults', () {
      final res = OtpChallengeResponse.fromJson({
        'requires_verification': true,
        'channel': 'sms',
        'provider': 'firebase',
        'phone_e164': '+84901234567',
        'masked_destination': '8490***567',
        'expires_in_seconds': 300,
        'resend_after_seconds': 60,
        'message': 'Đã gửi mã OTP',
      });
      expect(res.requiresVerification, isTrue);
      expect(res.channel, 'sms');
      expect(res.provider, 'firebase');
      expect(res.phoneE164, '+84901234567');
      expect(res.maskedDestination, '8490***567');
      expect(res.expiresInSeconds, 300);
      expect(res.resendAfterSeconds, 60);
      expect(res.message, 'Đã gửi mã OTP');

      final defaulted = OtpChallengeResponse.fromJson({});
      expect(defaulted.requiresVerification, isTrue);
      expect(defaulted.channel, 'email');
      expect(defaulted.provider, 'email_smtp');
      expect(defaulted.phoneE164, isNull);
      expect(defaulted.expiresInSeconds, 300);
      expect(defaulted.resendAfterSeconds, 60);
    });

    test('AuthUser parses verification fields with backward-compatible defaults', () {
      final user = AuthUser.fromJson({
        'id': 1,
        'email': 'g@example.com',
        'full_name': 'Google User',
        'role': 'USER',
        'is_active': true,
        'email_verified': true,
        'phone_verified': false,
        'preferred_otp_channel': 'sms',
        'has_password': false,
      });
      expect(user.emailVerified, isTrue);
      expect(user.phoneVerified, isFalse);
      expect(user.preferredOtpChannel, 'sms');
      expect(user.hasPassword, isFalse);
      final encoded = user.toJson();
      expect(encoded['email_verified'], isTrue);
      expect(encoded['phone_verified'], isFalse);
      expect(encoded['preferred_otp_channel'], 'sms');
      expect(encoded['has_password'], isFalse);

      final legacy = AuthUser.fromJson({
        'id': 2,
        'email': 'old@example.com',
        'full_name': 'Old User',
        'role': 'USER',
        'is_active': true,
      });
      expect(legacy.emailVerified, isFalse);
      expect(legacy.phoneVerified, isFalse);
      expect(legacy.preferredOtpChannel, 'email');
      expect(legacy.hasPassword, isTrue);
    });

    test('AuthUser parses 4-role RBAC helpers and account_status with ACTIVE default', () {
      final superAdmin = AuthUser.fromJson({
        'id': 10,
        'email': 'super@example.com',
        'full_name': 'Super Admin',
        'role': 'SUPER_ADMIN',
        'is_active': true,
        'account_status': 'ACTIVE',
      });
      expect(superAdmin.isAdmin, isTrue);
      expect(superAdmin.isStaff, isTrue);
      expect(superAdmin.accountStatus, 'ACTIVE');
      expect(superAdmin.toJson()['account_status'], 'ACTIVE');

      final admin = AuthUser.fromJson({
        'id': 11,
        'email': 'admin@example.com',
        'full_name': 'Admin User',
        'role': 'ADMIN',
        'is_active': true,
      });
      expect(admin.isAdmin, isTrue);
      expect(admin.isStaff, isTrue);
      expect(admin.accountStatus, 'ACTIVE');
      expect(admin.toJson()['account_status'], 'ACTIVE');

      final tech = AuthUser.fromJson({
        'id': 12,
        'email': 'tech@example.com',
        'full_name': 'Field Tech',
        'role': 'TECHNICIAN',
        'is_active': false,
        'account_status': 'SUSPENDED',
      });
      expect(tech.isAdmin, isFalse);
      expect(tech.isStaff, isTrue);
      expect(tech.accountStatus, 'SUSPENDED');
      expect(tech.toJson()['account_status'], 'SUSPENDED');

      final regularUser = AuthUser.fromJson({
        'id': 13,
        'email': 'banned@example.com',
        'full_name': 'Regular User',
        'role': 'USER',
        'is_active': false,
        'account_status': 'BANNED',
      });
      expect(regularUser.isAdmin, isFalse);
      expect(regularUser.isStaff, isFalse);
      expect(regularUser.accountStatus, 'BANNED');
      expect(regularUser.toJson()['account_status'], 'BANNED');
    });
  });

  group('FirebasePhoneService', () {
    test('normalizeVnPhoneToE164 normalizes valid VN mobile numbers and rejects invalid ones', () {
      expect(FirebasePhoneService.normalizeVnPhoneToE164('0901234567'), '+84901234567');
      expect(FirebasePhoneService.normalizeVnPhoneToE164('0901 234.567'), '+84901234567');
      expect(FirebasePhoneService.normalizeVnPhoneToE164('(038)-555-1234'), '+84385551234');
      expect(FirebasePhoneService.normalizeVnPhoneToE164('84771234567'), '+84771234567');
      expect(FirebasePhoneService.normalizeVnPhoneToE164('+84 85 123 4567'), '+84851234567');
      expect(FirebasePhoneService.normalizeVnPhoneToE164('0591234567'), '+84591234567');

      expect(FirebasePhoneService.normalizeVnPhoneToE164(''), isNull);
      expect(FirebasePhoneService.normalizeVnPhoneToE164('   '), isNull);
      expect(FirebasePhoneService.normalizeVnPhoneToE164('0123456789'), isNull);
      expect(FirebasePhoneService.normalizeVnPhoneToE164('090123456'), isNull);
      expect(FirebasePhoneService.normalizeVnPhoneToE164('09012345678'), isNull);
      expect(FirebasePhoneService.normalizeVnPhoneToE164('+12025550123'), isNull);
      expect(FirebasePhoneService.normalizeVnPhoneToE164('farmer@nongthinh.vn'), isNull);
    });

    test('buildFirebaseOptions builds dynamic options for Android, iOS, Web and returns null when incomplete', () {
      const fullConfig = AuthConfig(
        emailEnabled: true,
        smsEnabled: true,
        googleEnabled: false,
        firebaseWebConfig: FirebaseWebConfig(
          apiKey: 'web-api-key',
          authDomain: 'soil.firebaseapp.com',
          projectId: 'soil-proj',
          appId: '1:999:web:111',
          messagingSenderId: '999',
        ),
        firebaseMobileConfig: FirebaseMobileConfig(
          projectId: 'soil-proj',
          messagingSenderId: '999',
          androidApiKey: 'android-api-key',
          androidAppId: '1:999:android:222',
          iosApiKey: 'ios-api-key',
          iosAppId: '1:999:ios:333',
          iosBundleId: 'vn.smartsoil.app',
        ),
      );

      final androidOpts = FirebasePhoneService.buildFirebaseOptions(
        fullConfig,
        isWebOverride: false,
        platformOverride: TargetPlatform.android,
      );
      expect(androidOpts, isNotNull);
      expect(androidOpts!.apiKey, 'android-api-key');
      expect(androidOpts.appId, '1:999:android:222');
      expect(androidOpts.projectId, 'soil-proj');
      expect(androidOpts.messagingSenderId, '999');

      final iosOpts = FirebasePhoneService.buildFirebaseOptions(
        fullConfig,
        isWebOverride: false,
        platformOverride: TargetPlatform.iOS,
      );
      expect(iosOpts, isNotNull);
      expect(iosOpts!.apiKey, 'ios-api-key');
      expect(iosOpts.appId, '1:999:ios:333');
      expect(iosOpts.iosBundleId, 'vn.smartsoil.app');

      final webOpts = FirebasePhoneService.buildFirebaseOptions(
        fullConfig,
        isWebOverride: true,
      );
      expect(webOpts, isNotNull);
      expect(webOpts!.apiKey, 'web-api-key');
      expect(webOpts.authDomain, 'soil.firebaseapp.com');

      final desktopOpts = FirebasePhoneService.buildFirebaseOptions(
        fullConfig,
        isWebOverride: false,
        platformOverride: TargetPlatform.windows,
      );
      expect(desktopOpts, isNull);

      const missingAndroid = AuthConfig(
        emailEnabled: true,
        smsEnabled: true,
        googleEnabled: false,
        firebaseMobileConfig: FirebaseMobileConfig(
          projectId: 'soil-proj',
          messagingSenderId: '999',
          iosApiKey: 'ios-only-key',
          iosAppId: '1:999:ios:333',
        ),
      );
      expect(
        FirebasePhoneService.buildFirebaseOptions(
          missingAndroid,
          isWebOverride: false,
          platformOverride: TargetPlatform.android,
        ),
        isNull,
      );
      expect(
        FirebasePhoneService.buildFirebaseOptions(
          const AuthConfig.fallback(),
          isWebOverride: false,
          platformOverride: TargetPlatform.android,
        ),
        isNull,
      );
    });
  });

  testWidgets(
      'AuthScreen hides SMS when disabled or Firebase platform config is missing, and shows SMS (Firebase) when configured',
      (tester) async {
    // 1. smsEnabled = false -> hides SMS channel
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          initialIsRegister: true,
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: false,
            googleEnabled: false,
          ),
          onAuthenticated: (_) {},
        ),
      ),
    );

    expect(find.byKey(const Key('auth-channel-email')), findsOneWidget);
    expect(find.byKey(const Key('auth-channel-sms')), findsNothing);
    expect(find.textContaining('Speed'), findsNothing);
    expect(find.text('Số điện thoại (không bắt buộc)'), findsOneWidget);

    // 2. smsEnabled = true but Firebase mobile config missing -> hides SMS channel
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          key: const ValueKey('sms-missing-firebase-config'),
          initialIsRegister: true,
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: true,
            googleEnabled: false,
          ),
          onAuthenticated: (_) {},
        ),
      ),
    );
    expect(find.byKey(const Key('auth-channel-sms')), findsNothing);

    // 3. smsEnabled = true + valid Android Firebase config -> shows "SMS (Firebase)" and requires valid phone
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          key: const ValueKey('sms-enabled-firebase'),
          initialIsRegister: true,
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: true,
            googleEnabled: false,
            firebaseMobileConfig: FirebaseMobileConfig(
              projectId: 'soil-proj',
              messagingSenderId: '999',
              androidApiKey: 'android-key',
              androidAppId: '1:999:android:abc',
            ),
          ),
          onAuthenticated: (_) {},
        ),
      ),
    );

    expect(find.byKey(const Key('auth-channel-sms')), findsOneWidget);
    expect(find.text('SMS (Firebase)'), findsOneWidget);
    expect(find.textContaining('Speed'), findsNothing);

    await tester.tap(find.byKey(const Key('auth-channel-sms')));
    await tester.pump();
    expect(find.text('Số điện thoại'), findsOneWidget);

    await tester.enterText(find.byKey(const Key('auth-fullname-field')), 'Nông dân B');
    await tester.enterText(find.byKey(const Key('auth-email-field')), 'b@farm.vn');
    await tester.enterText(find.byKey(const Key('auth-password-field')), 'password123');
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pump();
    expect(find.textContaining('số điện thoại'), findsWidgets);
  });

  testWidgets(
      'AuthScreen completes Firebase SMS register + verify flow with injected callbacks',
      (tester) async {
    String? sentPhone;
    String? confirmedVerId;
    String? confirmedCode;
    String? verifiedToken;
    AuthTokenResponse? authenticated;

    const fakeAuth = AuthTokenResponse(
      accessToken: 'acc_fb',
      refreshToken: 'ref_fb',
      tokenType: 'bearer',
      expiresIn: 1800,
      user: AuthUser(
        id: 21,
        email: 'smsuser@farm.vn',
        fullName: 'Nông dân SMS',
        phone: '+84901234567',
        role: 'USER',
        isActive: true,
        phoneVerified: true,
      ),
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          initialIsRegister: true,
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: true,
            googleEnabled: false,
          ),
          onRegister: ({
            required String email,
            required String password,
            required String fullName,
            String? phone,
            required String verificationChannel,
          }) async {
            expect(verificationChannel, 'sms');
            return const OtpChallengeResponse(
              channel: 'sms',
              provider: 'firebase',
              phoneE164: '+84901234567',
              maskedDestination: '8490***567',
              expiresInSeconds: 300,
              resendAfterSeconds: 60,
              message: 'Xác thực SMS qua Firebase',
            );
          },
          onFirebaseSendSms: (phoneE164, resendToken) async {
            sentPhone = phoneE164;
            return const FirebasePhoneSendResult(
              verificationId: 'ver-id-123',
              resendToken: 77,
            );
          },
          onFirebaseConfirmSms: (verificationId, smsCode) async {
            confirmedVerId = verificationId;
            confirmedCode = smsCode;
            return 'firebase-id-token-xyz';
          },
          onVerifyPhoneFirebase: ({
            String? identifier,
            required String firebaseIdToken,
          }) async {
            verifiedToken = firebaseIdToken;
            return fakeAuth;
          },
          onAuthenticated: (res) => authenticated = res,
        ),
      ),
    );

    await tester.tap(find.byKey(const Key('auth-channel-sms')));
    await tester.pump();

    await tester.enterText(find.byKey(const Key('auth-fullname-field')), 'Nông dân SMS');
    await tester.enterText(find.byKey(const Key('auth-email-field')), 'smsuser@farm.vn');
    await tester.enterText(find.byKey(const Key('auth-phone-field')), '0901 234 567');
    await tester.enterText(find.byKey(const Key('auth-password-field')), 'Secret@123');
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pumpAndSettle();

    expect(sentPhone, '+84901234567');
    expect(find.byKey(const Key('auth-otp-field')), findsOneWidget);

    await tester.enterText(find.byKey(const Key('auth-otp-field')), '654321');
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pump();

    expect(confirmedVerId, 'ver-id-123');
    expect(confirmedCode, '654321');
    expect(verifiedToken, 'firebase-id-token-xyz');
    expect(authenticated?.accessToken, 'acc_fb');

    await tester.pumpWidget(const SizedBox.shrink());
    AppToast.resetForTest();
  });

  testWidgets(
      'AuthScreen completes Firebase SMS forgot-password & reset flow with injected callbacks',
      (tester) async {
    String? sentPhone;
    String? resetToken;
    String? resetPassword;

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: true,
            googleEnabled: false,
          ),
          onFirebaseSendSms: (phoneE164, resendToken) async {
            sentPhone = phoneE164;
            return const FirebasePhoneSendResult(
              verificationId: 'reset-ver-id',
              resendToken: 9,
            );
          },
          onFirebaseConfirmSms: (verificationId, smsCode) async {
            expect(verificationId, 'reset-ver-id');
            expect(smsCode, '112233');
            return 'fb-reset-token';
          },
          onResetPasswordFirebase: ({
            required String firebaseIdToken,
            required String newPassword,
          }) async {
            resetToken = firebaseIdToken;
            resetPassword = newPassword;
            return 'Đặt lại mật khẩu thành công.';
          },
          onAuthenticated: (_) {},
        ),
      ),
    );

    await tester.tap(find.byKey(const Key('auth-forgot-btn')));
    await tester.pumpAndSettle();

    await tester.tap(find.byKey(const Key('auth-channel-sms')));
    await tester.pump();
    await tester.enterText(
      find.byKey(const Key('auth-forgot-identifier-field')),
      '0909 111 222',
    );
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pumpAndSettle();

    expect(sentPhone, '+84909111222');
    expect(find.byKey(const Key('auth-otp-field')), findsOneWidget);
    expect(find.byKey(const Key('auth-reset-password-field')), findsOneWidget);

    await tester.enterText(find.byKey(const Key('auth-otp-field')), '112233');
    await tester.enterText(
      find.byKey(const Key('auth-reset-password-field')),
      'NewPass@2026',
    );
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pump();

    expect(resetToken, 'fb-reset-token');
    expect(resetPassword, 'NewPass@2026');
    expect(find.byKey(const Key('auth-password-field')), findsOneWidget);

    await tester.pumpWidget(const SizedBox.shrink());
    AppToast.resetForTest();
  });

  testWidgets(
      'AuthScreen completes instant auto-verified Firebase SMS register without OTP entry',
      (tester) async {
    String? verifiedToken;
    AuthTokenResponse? authenticated;

    const fakeAuth = AuthTokenResponse(
      accessToken: 'acc_auto',
      refreshToken: 'ref_auto',
      tokenType: 'bearer',
      expiresIn: 1800,
      user: AuthUser(
        id: 22,
        email: 'auto@farm.vn',
        fullName: 'Auto User',
        phone: '+84912345678',
        role: 'USER',
        isActive: true,
        phoneVerified: true,
      ),
    );

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          initialIsRegister: true,
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: true,
            googleEnabled: false,
          ),
          onRegister: ({
            required String email,
            required String password,
            required String fullName,
            String? phone,
            required String verificationChannel,
          }) async =>
              const OtpChallengeResponse(
            channel: 'sms',
            provider: 'firebase',
            phoneE164: '+84912345678',
            maskedDestination: '8491***678',
            expiresInSeconds: 300,
            resendAfterSeconds: 60,
            message: 'Xác thực SMS',
          ),
          onFirebaseSendSms: (phoneE164, resendToken) async =>
              const FirebasePhoneSendResult(
            autoVerifiedIdToken: 'auto-id-token-999',
          ),
          onVerifyPhoneFirebase: ({
            String? identifier,
            required String firebaseIdToken,
          }) async {
            verifiedToken = firebaseIdToken;
            return fakeAuth;
          },
          onAuthenticated: (res) => authenticated = res,
        ),
      ),
    );

    await tester.tap(find.byKey(const Key('auth-channel-sms')));
    await tester.pump();
    await tester.enterText(find.byKey(const Key('auth-fullname-field')), 'Auto User');
    await tester.enterText(find.byKey(const Key('auth-email-field')), 'auto@farm.vn');
    await tester.enterText(find.byKey(const Key('auth-phone-field')), '0912345678');
    await tester.enterText(find.byKey(const Key('auth-password-field')), 'Secret@123');
    await tester.tap(find.byKey(const Key('auth-submit-btn')));
    await tester.pump();

    expect(verifiedToken, 'auto-id-token-999');
    expect(authenticated?.accessToken, 'acc_auto');
    expect(find.byKey(const Key('auth-otp-field')), findsNothing);

    await tester.pumpWidget(const SizedBox.shrink());
    AppToast.resetForTest();
  });

  testWidgets('AuthScreen toggles to forgot-password view and returns to login', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          initialAuthConfig: const AuthConfig.fallback(),
          onAuthenticated: (_) {},
        ),
      ),
    );

    await tester.enterText(find.byKey(const Key('auth-email-field')), 'farmer@nongthinh.vn');
    await tester.tap(find.byKey(const Key('auth-forgot-btn')));
    await tester.pumpAndSettle();

    expect(find.text('Quên mật khẩu'), findsOneWidget);
    expect(find.byKey(const Key('auth-forgot-identifier-field')), findsOneWidget);
    expect(find.text('Gửi mã khôi phục'), findsOneWidget);
    expect(find.text('farmer@nongthinh.vn'), findsOneWidget);

    await tester.tap(find.text('Quay lại đăng nhập'));
    await tester.pumpAndSettle();
    expect(find.byKey(const Key('auth-password-field')), findsOneWidget);
  });

  testWidgets('AuthScreen hides Google button when disabled and shows when configured',
      (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: false,
            googleEnabled: false,
            googleWebClientId: null,
          ),
          onAuthenticated: (_) {},
        ),
      ),
    );
    expect(find.byKey(const Key('auth-google-btn')), findsNothing);

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: AuthScreen(
          key: const ValueKey('google-enabled'),
          initialAuthConfig: const AuthConfig(
            emailEnabled: true,
            smsEnabled: false,
            googleEnabled: true,
            googleWebClientId: 'web-client-id.apps.googleusercontent.com',
          ),
          onAuthenticated: (_) {},
        ),
      ),
    );
    expect(find.byKey(const Key('auth-google-btn')), findsOneWidget);
    expect(find.text('Tiếp tục với Google'), findsOneWidget);
  });

  group('ProfilePrivacyScreen (Decree 13 export & self-delete)', () {
    testWidgets(
      'password user sees profile, Decree 13 notice, default opt-in false, and submits self-delete with password',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });

        String? capturedConfirm;
        String? capturedPassword;
        String? capturedOtp;
        bool? capturedKeepAnonymized;
        var deletedCallbackCount = 0;

        const passwordUser = AuthUser(
          id: 42,
          email: 'farmer@nongthinh.vn',
          fullName: 'Nguyễn Văn A',
          phone: '0901234567',
          role: 'USER',
          isActive: true,
          emailVerified: true,
          phoneVerified: false,
          hasPassword: true,
        );

        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.lightTheme(),
            home: ProfilePrivacyScreen(
              user: passwordUser,
              ownedDeviceCount: 2,
              onAccountDeleted: () => deletedCallbackCount++,
              onDeleteAccount: ({
                required String confirmationText,
                String? password,
                String? otpCode,
                required bool keepAnonymizedSoilData,
              }) async {
                capturedConfirm = confirmationText;
                capturedPassword = password;
                capturedOtp = otpCode;
                capturedKeepAnonymized = keepAnonymizedSoilData;
                return {'account_status': 'DELETED'};
              },
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);

        // Profile info & Decree 13 notice
        expect(find.text('Nguyễn Văn A'), findsOneWidget);
        expect(find.text('farmer@nongthinh.vn'), findsOneWidget);
        expect(find.text('0901234567'), findsOneWidget);
        expect(find.text('Người dùng'), findsWidgets);
        expect(find.text('2 máy đo'), findsOneWidget);
        expect(find.textContaining('Nghị định 13/2023/NĐ-CP'), findsWidgets);

        // Re-auth UI: password visible, OTP controls hidden
        expect(find.byKey(const Key('delete-password-field')), findsOneWidget);
        expect(find.byKey(const Key('delete-send-otp-btn')), findsNothing);
        expect(find.byKey(const Key('delete-otp-field')), findsNothing);

        // Opt-in checkbox MUST default to false
        final checkbox = tester.widget<CheckboxListTile>(
          find.byKey(const Key('delete-keep-anonymized-checkbox')),
        );
        expect(checkbox.value, isFalse);

        // Delete button starts disabled
        ElevatedButton submitBtn() => tester.widget<ElevatedButton>(
              find.byKey(const Key('delete-account-submit-btn')),
            );
        expect(submitBtn().onPressed, isNull);

        // Only confirmation text -> still disabled without password
        await tester.ensureVisible(
          find.byKey(const Key('delete-confirmation-field')),
        );
        await tester.enterText(
          find.byKey(const Key('delete-confirmation-field')),
          '  xoa tai khoan  ',
        );
        await tester.pump();
        expect(submitBtn().onPressed, isNull);

        // Enter password -> button becomes enabled
        await tester.ensureVisible(
          find.byKey(const Key('delete-password-field')),
        );
        await tester.enterText(
          find.byKey(const Key('delete-password-field')),
          'Secret@123',
        );
        await tester.pump();
        expect(submitBtn().onPressed, isNotNull);

        // Submit delete
        await tester.ensureVisible(
          find.byKey(const Key('delete-account-submit-btn')),
        );
        await tester.tap(find.byKey(const Key('delete-account-submit-btn')));
        await tester.pumpAndSettle();

        expect(capturedConfirm, 'xoa tai khoan');
        expect(capturedPassword, 'Secret@123');
        expect(capturedOtp, isNull);
        expect(capturedKeepAnonymized, isFalse);
        expect(deletedCallbackCount, 1);

        AppToast.resetForTest();
      },
    );

    testWidgets(
      'Google-only user hides password, uses OTP flow, and sends keepAnonymizedSoilData=true when ticked',
      (tester) async {
        tester.view.physicalSize = const Size(360, 640);
        tester.view.devicePixelRatio = 1.0;
        addTearDown(() {
          tester.view.resetPhysicalSize();
          tester.view.resetDevicePixelRatio();
        });

        var otpRequestedCount = 0;
        String? capturedConfirm;
        String? capturedPassword;
        String? capturedOtp;
        bool? capturedKeepAnonymized;
        var deletedCallbackCount = 0;

        const googleUser = AuthUser(
          id: 99,
          email: 'google.grower@gmail.com',
          fullName: 'Trần Thị B',
          role: 'TECHNICIAN',
          isActive: true,
          emailVerified: true,
          phoneVerified: false,
          hasPassword: false,
        );

        await tester.pumpWidget(
          MaterialApp(
            theme: AppTheme.lightTheme(),
            home: ProfilePrivacyScreen(
              user: googleUser,
              ownedDeviceCount: 1,
              onAccountDeleted: () => deletedCallbackCount++,
              onRequestDeleteOtp: () async {
                otpRequestedCount++;
                return const OtpChallengeResponse(
                  channel: 'email',
                  maskedDestination: 'go***@gmail.com',
                  expiresInSeconds: 300,
                  resendAfterSeconds: 60,
                  message: 'Đã gửi mã OTP xác nhận xóa tài khoản tới email.',
                );
              },
              onDeleteAccount: ({
                required String confirmationText,
                String? password,
                String? otpCode,
                required bool keepAnonymizedSoilData,
              }) async {
                capturedConfirm = confirmationText;
                capturedPassword = password;
                capturedOtp = otpCode;
                capturedKeepAnonymized = keepAnonymizedSoilData;
                return {'account_status': 'DELETED'};
              },
            ),
          ),
        );
        await tester.pumpAndSettle();
        expect(tester.takeException(), isNull);

        // Password hidden, OTP controls visible
        expect(find.byKey(const Key('delete-password-field')), findsNothing);
        expect(find.byKey(const Key('delete-send-otp-btn')), findsOneWidget);
        expect(find.byKey(const Key('delete-otp-field')), findsOneWidget);
        expect(find.text('Kỹ thuật viên'), findsWidgets);

        // Request OTP
        await tester.ensureVisible(find.byKey(const Key('delete-send-otp-btn')));
        await tester.tap(find.byKey(const Key('delete-send-otp-btn')));
        await tester.pump();
        expect(otpRequestedCount, 1);
        expect(find.text('Gửi lại mã OTP (60s)'), findsOneWidget);

        // Explicitly opt in to anonymized soil telemetry
        await tester.ensureVisible(
          find.byKey(const Key('delete-keep-anonymized-checkbox')),
        );
        await tester.tap(
          find.byKey(const Key('delete-keep-anonymized-checkbox')),
        );
        await tester.pump();
        final ticked = tester.widget<CheckboxListTile>(
          find.byKey(const Key('delete-keep-anonymized-checkbox')),
        );
        expect(ticked.value, isTrue);

        ElevatedButton submitBtn() => tester.widget<ElevatedButton>(
              find.byKey(const Key('delete-account-submit-btn')),
            );

        // Enter confirmation + incomplete 5-digit OTP -> still disabled
        await tester.ensureVisible(
          find.byKey(const Key('delete-confirmation-field')),
        );
        await tester.enterText(
          find.byKey(const Key('delete-confirmation-field')),
          'XOA TAI KHOAN',
        );
        await tester.ensureVisible(find.byKey(const Key('delete-otp-field')));
        await tester.enterText(
          find.byKey(const Key('delete-otp-field')),
          '12345',
        );
        await tester.pump();
        expect(submitBtn().onPressed, isNull);

        // Complete 6-digit OTP -> enabled
        await tester.enterText(
          find.byKey(const Key('delete-otp-field')),
          '123456',
        );
        await tester.pump();
        expect(submitBtn().onPressed, isNotNull);

        // Submit delete
        await tester.ensureVisible(
          find.byKey(const Key('delete-account-submit-btn')),
        );
        await tester.tap(find.byKey(const Key('delete-account-submit-btn')));
        await tester.pump();

        expect(capturedConfirm, 'XOA TAI KHOAN');
        expect(capturedPassword, isNull);
        expect(capturedOtp, '123456');
        expect(capturedKeepAnonymized, isTrue);
        expect(deletedCallbackCount, 1);

        // Dispose widget cleanly so OTP cooldown timer is cancelled
        await tester.pumpWidget(const SizedBox.shrink());
        AppToast.resetForTest();
      },
    );
  });

  testWidgets(
      'AuthScreen hides Google button on iOS when GOOGLE_IOS_CLIENT_ID is absent and shows it when configured',
      (tester) async {
    debugDefaultTargetPlatformOverride = TargetPlatform.iOS;
    try {
      const configWithGoogle = AuthConfig(
        emailEnabled: true,
        smsEnabled: false,
        googleEnabled: true,
        googleWebClientId: 'web-client.apps.googleusercontent.com',
      );

      // Without iOS Client ID -> button hidden to prevent native GIDSignIn NSException crash
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: AuthScreen(
            initialAuthConfig: configWithGoogle,
            iosGoogleClientIdOverride: '',
            onAuthenticated: (_) {},
          ),
        ),
      );
      expect(find.byKey(const Key('auth-google-btn')), findsNothing);

      // With iOS Client ID configured -> button visible
      await tester.pumpWidget(
        MaterialApp(
          theme: AppTheme.lightTheme(),
          home: AuthScreen(
            initialAuthConfig: configWithGoogle,
            iosGoogleClientIdOverride: '1234567890-ios.apps.googleusercontent.com',
            onAuthenticated: (_) {},
          ),
        ),
      );
      expect(find.byKey(const Key('auth-google-btn')), findsOneWidget);
    } finally {
      debugDefaultTargetPlatformOverride = null;
    }
  });
}
