import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';

import 'package:smart_soil_app/models/auth_models.dart';
import 'package:smart_soil_app/screens/edit_profile_screen.dart';
import 'package:smart_soil_app/screens/profile_privacy_screen.dart';
import 'package:smart_soil_app/services/api_service.dart';
import 'package:smart_soil_app/services/auth_storage.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/widgets/app_toast.dart';

const _sampleUser = AuthUser(
  id: 10,
  email: 'an@smartsoil.vn',
  fullName: 'Nguyễn Văn An',
  phone: '0912345845',
  role: 'USER',
  isActive: true,
  emailVerified: true,
  hasPassword: true,
);

void main() {
  setUp(() async {
    ApiService.configureAuth(storage: AuthStorage.inMemory());
    await ApiService.storage.saveTokens(
      accessToken: 'tok-1',
      refreshToken: 'ref-1',
    );
  });

  tearDown(() {
    ApiService.clientOverride = null;
    AppToast.resetForTest();
  });

  test('ApiService.updateProfile and changePassword persist updated user and rotated tokens', () async {
    ApiService.clientOverride = MockClient((req) async {
      if (req.method == 'PATCH' && req.url.path.endsWith('/auth/me')) {
        final body = jsonDecode(req.body) as Map<String, dynamic>;
        return http.Response(
          jsonEncode({
            'id': 10,
            'email': 'an@smartsoil.vn',
            'full_name': body['full_name'] ?? 'Nguyễn Văn An',
            'avatar_data': body['avatar_data'],
            'role': 'USER',
            'is_active': true,
            'email_verified': true,
            'phone_verified': false,
            'preferred_otp_channel': 'email',
            'has_password': true,
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      if (req.method == 'POST' && req.url.path.endsWith('/auth/me/change-password')) {
        return http.Response(
          jsonEncode({
            'access_token': 'tok-rotated',
            'refresh_token': 'ref-rotated',
            'token_type': 'bearer',
            'expires_in': 3600,
            'user': {
              'id': 10,
              'email': 'an@smartsoil.vn',
              'full_name': 'Nguyễn Văn Bình',
              'avatar_data': 'preset:#0F766E',
              'role': 'USER',
              'is_active': true,
              'email_verified': true,
              'phone_verified': false,
              'preferred_otp_channel': 'email',
              'has_password': true,
            },
          }),
          200,
          headers: {'content-type': 'application/json'},
        );
      }
      return http.Response('{}', 404);
    });

    final updated = await ApiService.updateProfile(
      fullName: 'Nguyễn Văn Bình',
      avatarData: 'preset:#0F766E',
    );
    expect(updated.fullName, 'Nguyễn Văn Bình');
    expect(updated.avatarData, 'preset:#0F766E');

    final afterPw = await ApiService.changePassword(
      currentPassword: 'OldPassword123!',
      newPassword: 'NewPassword456!',
    );
    expect(afterPw.hasPassword, isTrue);
    expect(await ApiService.storage.readAccessToken(), 'tok-rotated');
    expect(await ApiService.storage.readRefreshToken(), 'ref-rotated');
  });

  testWidgets('Tapping profile card in ProfilePrivacyScreen opens EditProfileScreen', (tester) async {
    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: ProfilePrivacyScreen(
          user: _sampleUser,
          ownedDeviceCount: 1,
          zoneCount: 2,
          onAccountDeleted: () {},
        ),
      ),
    );
    await tester.pumpAndSettle();

    expect(find.byKey(const Key('profile-card-edit-trigger')), findsOneWidget);
    expect(find.text('1 máy đo đang kết nối · 2 lô vườn'), findsOneWidget);

    await tester.tap(find.byKey(const Key('profile-card-edit-trigger')));
    await tester.pumpAndSettle();

    expect(find.byType(EditProfileScreen), findsOneWidget);
    expect(find.text('Thông tin & Avatar'), findsOneWidget);
    expect(find.text('Đổi / Quên mật khẩu'), findsOneWidget);
  });

  testWidgets('EditProfileScreen saves name + avatar preset and supports change & forgot password OTP', (tester) async {
    tester.view.physicalSize = const Size(390, 844);
    tester.view.devicePixelRatio = 1.0;
    addTearDown(() {
      tester.view.resetPhysicalSize();
      tester.view.resetDevicePixelRatio();
    });

    AuthUser? updatedFromCallback;
    String? savedName;
    String? savedAvatar;
    String? changedNewPw;
    String? forgotIdentifier;
    String? resetCode;

    await tester.pumpWidget(
      MaterialApp(
        theme: AppTheme.lightTheme(),
        home: EditProfileScreen(
          user: _sampleUser,
          onUserUpdated: (u) => updatedFromCallback = u,
          onUpdateProfile: ({fullName, avatarData, clearAvatar = false}) async {
            savedName = fullName;
            savedAvatar = avatarData;
            return _sampleUser.copyWith(
              fullName: fullName,
              avatarData: avatarData,
              clearAvatar: clearAvatar,
            );
          },
          onChangePassword: ({currentPassword, required newPassword}) async {
            changedNewPw = newPassword;
            return _sampleUser;
          },
          onForgotPassword: ({required identifier, channel = 'email'}) async {
            forgotIdentifier = identifier;
            return 'Đã gửi OTP 6 số tới $identifier';
          },
          onResetPassword: ({
            required identifier,
            required channel,
            required code,
            required newPassword,
          }) async {
            resetCode = code;
            return 'Đặt lại mật khẩu thành công.';
          },
        ),
      ),
    );
    await tester.pumpAndSettle();

    // Tab 1: pick preset color + update full name + save
    await tester.tap(find.byKey(const Key('avatar-preset-#0F766E')));
    await tester.pumpAndSettle();
    await tester.enterText(
      find.byKey(const Key('edit-profile-fullname-input')),
      'Trần Minh Khoa',
    );
    final saveBtn = find.byKey(const Key('edit-profile-save-btn'));
    await tester.ensureVisible(saveBtn);
    await tester.tap(saveBtn);
    await tester.pumpAndSettle();

    expect(savedName, 'Trần Minh Khoa');
    expect(savedAvatar, 'preset:#0F766E');
    expect(updatedFromCallback?.fullName, 'Trần Minh Khoa');
    AppToast.resetForTest();
    await tester.pump();

    // Tab 2: Đổi / Quên mật khẩu
    await tester.tap(find.byKey(const Key('edit-profile-tab-password')));
    await tester.pumpAndSettle();

    await tester.enterText(find.byKey(const Key('change-pw-current')), 'OldPassword123!');
    await tester.enterText(find.byKey(const Key('change-pw-new')), 'NewPassword456!');
    await tester.enterText(find.byKey(const Key('change-pw-confirm')), 'NewPassword456!');
    await tester.tap(find.byKey(const Key('change-pw-submit')));
    await tester.pumpAndSettle();
    expect(changedNewPw, 'NewPassword456!');
    AppToast.resetForTest();
    await tester.pump();

    // Forgot password OTP flow
    final sendOtpBtn = find.byKey(const Key('forgot-pw-send-otp'));
    await tester.scrollUntilVisible(
      sendOtpBtn,
      200,
      scrollable: find.byType(Scrollable).last,
    );
    await tester.ensureVisible(sendOtpBtn);
    await tester.tap(sendOtpBtn);
    await tester.pumpAndSettle();
    expect(forgotIdentifier, 'an@smartsoil.vn');
    expect(find.byKey(const Key('forgot-pw-otp')), findsOneWidget);

    await tester.enterText(find.byKey(const Key('forgot-pw-otp')), '123456');
    await tester.enterText(find.byKey(const Key('forgot-pw-new')), 'ResetPass789!');
    final confirmResetBtn = find.byKey(const Key('forgot-pw-confirm'));
    await tester.ensureVisible(confirmResetBtn);
    await tester.tap(confirmResetBtn);
    await tester.pumpAndSettle();
    expect(resetCode, '123456');
    AppToast.resetForTest();
  });
}
