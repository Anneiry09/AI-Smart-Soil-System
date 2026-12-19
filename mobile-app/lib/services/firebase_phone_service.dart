import 'dart:async';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_core/firebase_core.dart';
import 'package:flutter/foundation.dart';
import '../models/auth_models.dart';

class FirebasePhoneSendResult {
  final String? verificationId;
  final int? resendToken;
  final String? autoVerifiedIdToken;

  const FirebasePhoneSendResult({
    this.verificationId,
    this.resendToken,
    this.autoVerifiedIdToken,
  });

  bool get isAutoVerified =>
      autoVerifiedIdToken != null && autoVerifiedIdToken!.isNotEmpty;
}

class FirebasePhoneService {
  static final RegExp _vnPhoneRegex = RegExp(r'^(?:\+84|84|0)([35789]\d{8})$');

  /// Normalizes Vietnamese mobile numbers (0x, 84x, +84x) to E.164 (`+84...`).
  /// Returns `null` if the input is not a valid VN mobile number.
  static String? normalizeVnPhoneToE164(String raw) {
    final cleaned = raw.replaceAll(RegExp(r'[\s\.\-\(\)]+'), '').trim();
    if (cleaned.isEmpty) return null;
    final match = _vnPhoneRegex.firstMatch(cleaned);
    if (match == null) return null;
    return '+84${match.group(1)}';
  }

  /// Dynamically builds [FirebaseOptions] from backend `/api/v1/auth/config`
  /// without requiring checked-in `google-services.json` or `GoogleService-Info.plist`.
  static FirebaseOptions? buildFirebaseOptions(
    AuthConfig config, {
    bool? isWebOverride,
    TargetPlatform? platformOverride,
  }) {
    final isWeb = isWebOverride ?? kIsWeb;
    if (isWeb) {
      final web = config.firebaseWebConfig;
      if (web == null || !web.isComplete) return null;
      return FirebaseOptions(
        apiKey: web.apiKey,
        appId: web.appId,
        messagingSenderId: web.messagingSenderId,
        projectId: web.projectId,
        authDomain: web.authDomain,
      );
    }

    final platform = platformOverride ?? defaultTargetPlatform;
    final mobile = config.firebaseMobileConfig;
    if (mobile == null) return null;

    if (platform == TargetPlatform.android) {
      if (!mobile.hasAndroidConfig) return null;
      return FirebaseOptions(
        apiKey: mobile.androidApiKey!,
        appId: mobile.androidAppId!,
        messagingSenderId: mobile.messagingSenderId,
        projectId: mobile.projectId,
      );
    }

    if (platform == TargetPlatform.iOS) {
      if (!mobile.hasIosConfig) return null;
      return FirebaseOptions(
        apiKey: mobile.iosApiKey!,
        appId: mobile.iosAppId!,
        messagingSenderId: mobile.messagingSenderId,
        projectId: mobile.projectId,
        iosBundleId: mobile.iosBundleId,
      );
    }

    return null;
  }

  static String mapFirebaseError(FirebaseAuthException e) {
    switch (e.code) {
      case 'invalid-phone-number':
        return 'Số điện thoại không hợp lệ. Vui lòng nhập số di động Việt Nam (VD: 09xx xxx xxx).';
      case 'too-many-requests':
        return 'Bạn đã yêu cầu gửi mã SMS quá nhiều lần. Vui lòng thử lại sau ít phút.';
      case 'quota-exceeded':
        return 'Hệ thống tạm vượt hạn mức gửi SMS Firebase. Vui lòng thử lại sau hoặc dùng Gmail.';
      case 'app-not-authorized':
        return 'Ứng dụng chưa được cấp quyền xác thực SMS trên dự án Firebase.';
      case 'captcha-check-failed':
        return 'Xác minh bảo mật thất bại. Vui lòng thử lại.';
      case 'billing-not-enabled':
        return 'Firebase Phone Auth chưa bật thanh toán cho khu vực này. Vui lòng liên hệ quản trị viên hoặc dùng Gmail.';
      case 'invalid-verification-code':
        return 'Mã OTP SMS không chính xác. Vui lòng kiểm tra và thử lại.';
      case 'session-expired':
        return 'Mã OTP SMS đã hết hạn. Vui lòng bấm "Gửi lại mã".';
      case 'invalid-verification-id':
        return 'Phiên xác thực SMS không hợp lệ. Vui lòng gửi lại mã.';
      case 'network-request-failed':
        return 'Không thể kết nối máy chủ Firebase. Vui lòng kiểm tra kết nối mạng.';
      default:
        final msg = e.message?.trim();
        if (msg != null && msg.isNotEmpty) return msg;
        return 'Xác thực SMS (Firebase) thất bại (${e.code}).';
    }
  }

  Future<void> _ensureInitialized(AuthConfig config) async {
    final options = buildFirebaseOptions(config);
    if (options == null) {
      throw Exception(
        'Xác thực SMS (Firebase) chưa được cấu hình cho nền tảng này.',
      );
    }
    if (Firebase.apps.isEmpty) {
      await Firebase.initializeApp(options: options);
    } else {
      Firebase.app();
    }
    await FirebaseAuth.instance.setLanguageCode('vi');
  }

  Future<FirebasePhoneSendResult> sendSmsCode({
    required AuthConfig config,
    required String phoneE164,
    int? forceResendingToken,
  }) async {
    await _ensureInitialized(config);

    final completer = Completer<FirebasePhoneSendResult>();
    String? latestVerificationId;

    await FirebaseAuth.instance.verifyPhoneNumber(
      phoneNumber: phoneE164,
      forceResendingToken: forceResendingToken,
      timeout: const Duration(seconds: 60),
      verificationCompleted: (PhoneAuthCredential credential) async {
        try {
          final userCred =
              await FirebaseAuth.instance.signInWithCredential(credential);
          final idToken = await userCred.user?.getIdToken(true);
          await FirebaseAuth.instance.signOut();
          if (!completer.isCompleted) {
            if (idToken != null && idToken.trim().isNotEmpty) {
              completer.complete(
                FirebasePhoneSendResult(autoVerifiedIdToken: idToken.trim()),
              );
            } else {
              completer.completeError(
                Exception('Không lấy được mã xác thực từ Firebase.'),
              );
            }
          }
        } on FirebaseAuthException catch (e) {
          try {
            await FirebaseAuth.instance.signOut();
          } catch (_) {}
          if (!completer.isCompleted) {
            completer.completeError(Exception(mapFirebaseError(e)));
          }
        } catch (e) {
          if (!completer.isCompleted) {
            completer.completeError(e);
          }
        }
      },
      verificationFailed: (FirebaseAuthException e) {
        if (!completer.isCompleted) {
          completer.completeError(Exception(mapFirebaseError(e)));
        }
      },
      codeSent: (String verificationId, int? resendToken) {
        latestVerificationId = verificationId;
        if (!completer.isCompleted) {
          completer.complete(
            FirebasePhoneSendResult(
              verificationId: verificationId,
              resendToken: resendToken,
            ),
          );
        }
      },
      codeAutoRetrievalTimeout: (String verificationId) {
        latestVerificationId = verificationId;
        if (!completer.isCompleted &&
            latestVerificationId != null &&
            latestVerificationId!.isNotEmpty) {
          completer.complete(
            FirebasePhoneSendResult(verificationId: latestVerificationId),
          );
        }
      },
    );

    return completer.future;
  }

  Future<String> confirmSmsCode({
    required String verificationId,
    required String smsCode,
  }) async {
    try {
      final credential = PhoneAuthProvider.credential(
        verificationId: verificationId,
        smsCode: smsCode.trim(),
      );
      final userCred =
          await FirebaseAuth.instance.signInWithCredential(credential);
      final idToken = await userCred.user?.getIdToken(true);
      await FirebaseAuth.instance.signOut();
      if (idToken == null || idToken.trim().isEmpty) {
        throw Exception('Không lấy được mã xác thực từ Firebase.');
      }
      return idToken.trim();
    } on FirebaseAuthException catch (e) {
      try {
        await FirebaseAuth.instance.signOut();
      } catch (_) {}
      throw Exception(mapFirebaseError(e));
    }
  }
}
