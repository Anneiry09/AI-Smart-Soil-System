import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:google_sign_in/google_sign_in.dart';
import '../models/auth_models.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import '../widgets/app_toast.dart';
import '../widgets/soil_stratigraphy_painter.dart';

enum _AuthStep { login, register, verifyOtp, forgotPassword, resetPassword }

class AuthScreen extends StatefulWidget {
  final ValueChanged<AuthTokenResponse> onAuthenticated;
  final String? initialNotice;
  final bool initialIsRegister;
  final VoidCallback? onBack;
  final AuthConfig? initialAuthConfig;
  final Future<String?> Function(String? serverClientId)? googleIdTokenProvider;

  const AuthScreen({
    super.key,
    required this.onAuthenticated,
    this.initialNotice,
    this.initialIsRegister = false,
    this.onBack,
    this.initialAuthConfig,
    this.googleIdTokenProvider,
  });

  @override
  State<AuthScreen> createState() => _AuthScreenState();
}

class _AuthScreenState extends State<AuthScreen> {
  late _AuthStep _step;
  late AuthConfig _authConfig;
  String _selectedChannel = 'email';
  String _pendingIdentifier = '';
  String _pendingMaskedDestination = '';
  int _resendSeconds = 0;
  Timer? _resendTimer;

  bool _isSubmitting = false;
  bool _obscurePassword = true;
  bool _obscureResetPassword = true;
  String? _errorText;
  String? _successText;

  final TextEditingController _fullNameCtrl = TextEditingController();
  final TextEditingController _emailCtrl = TextEditingController();
  final TextEditingController _phoneCtrl = TextEditingController();
  final TextEditingController _passwordCtrl = TextEditingController();
  final TextEditingController _otpCtrl = TextEditingController();
  final TextEditingController _forgotIdentifierCtrl = TextEditingController();
  final TextEditingController _resetPasswordCtrl = TextEditingController();

  bool get _isRegisterMode => _step == _AuthStep.register;

  bool get _showGoogleButton =>
      _authConfig.googleEnabled &&
      _authConfig.googleWebClientId != null &&
      _authConfig.googleWebClientId!.isNotEmpty;

  @override
  void initState() {
    super.initState();
    _step = widget.initialIsRegister ? _AuthStep.register : _AuthStep.login;
    _authConfig = widget.initialAuthConfig ?? const AuthConfig.fallback();
    if (!_authConfig.smsEnabled) {
      _selectedChannel = 'email';
    }
    _errorText = widget.initialNotice;
    if (widget.initialAuthConfig == null) {
      _loadAuthConfig();
    }
  }

  @override
  void dispose() {
    _resendTimer?.cancel();
    _fullNameCtrl.dispose();
    _emailCtrl.dispose();
    _phoneCtrl.dispose();
    _passwordCtrl.dispose();
    _otpCtrl.dispose();
    _forgotIdentifierCtrl.dispose();
    _resetPasswordCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadAuthConfig() async {
    final config = await ApiService.fetchAuthConfig();
    if (!mounted) return;
    setState(() {
      _authConfig = config;
      if (!_authConfig.smsEnabled && _selectedChannel == 'sms') {
        _selectedChannel = 'email';
      }
    });
  }

  void _startResendCountdown(int seconds) {
    _resendTimer?.cancel();
    if (seconds <= 0) {
      _resendSeconds = 0;
      return;
    }
    _resendSeconds = seconds;
    _resendTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      if (_resendSeconds <= 1) {
        timer.cancel();
        setState(() => _resendSeconds = 0);
      } else {
        setState(() => _resendSeconds -= 1);
      }
    });
  }

  bool _isValidEmail(String value) {
    return RegExp(r'^[^@\s]+@[^@\s]+\.[^@\s]+$').hasMatch(value);
  }

  String _cleanError(Object error) =>
      error.toString().replaceFirst('Exception: ', '').trim();

  void _goToLogin({String? successNotice}) {
    _resendTimer?.cancel();
    setState(() {
      _step = _AuthStep.login;
      _resendSeconds = 0;
      _errorText = null;
      _successText = successNotice;
    });
  }

  Future<void> _submitPrimary() async {
    switch (_step) {
      case _AuthStep.login:
        await _submitLogin();
      case _AuthStep.register:
        await _submitRegister();
      case _AuthStep.verifyOtp:
        await _submitVerifyOtp();
      case _AuthStep.forgotPassword:
        await _submitForgotPassword();
      case _AuthStep.resetPassword:
        await _submitResetPassword();
    }
  }

  Future<void> _submitLogin() async {
    if (_isSubmitting) return;
    final email = _emailCtrl.text.trim();
    final password = _passwordCtrl.text;

    if (!_isValidEmail(email)) {
      setState(() {
        _errorText = 'Vui lòng nhập địa chỉ email hợp lệ.';
        _successText = null;
      });
      return;
    }
    if (password.isEmpty) {
      setState(() {
        _errorText = 'Vui lòng nhập mật khẩu.';
        _successText = null;
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _errorText = null;
      _successText = null;
    });

    try {
      final result = await ApiService.login(email: email, password: password);
      if (!mounted) return;
      AppToast.show(
        context,
        'Đăng nhập thành công.',
        tone: AppToastTone.success,
      );
      widget.onAuthenticated(result);
    } catch (e) {
      if (!mounted) return;
      final message = _cleanError(e);
      if (message.contains('chưa được xác thực')) {
        _otpCtrl.clear();
        _startResendCountdown(0);
        setState(() {
          _pendingIdentifier = email;
          _pendingMaskedDestination = email;
          _selectedChannel = 'email';
          _step = _AuthStep.verifyOtp;
          _errorText = message;
          _successText = null;
        });
      } else {
        setState(() => _errorText = message);
      }
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<void> _submitRegister() async {
    if (_isSubmitting) return;
    final email = _emailCtrl.text.trim();
    final password = _passwordCtrl.text;
    final fullName = _fullNameCtrl.text.trim();
    final phone = _phoneCtrl.text.trim();
    final channel =
        (_selectedChannel == 'sms' && _authConfig.smsEnabled) ? 'sms' : 'email';

    if (fullName.isEmpty) {
      setState(() {
        _errorText = 'Vui lòng nhập họ và tên.';
        _successText = null;
      });
      return;
    }
    if (!_isValidEmail(email)) {
      setState(() {
        _errorText = 'Vui lòng nhập địa chỉ email hợp lệ.';
        _successText = null;
      });
      return;
    }
    if (channel == 'sms' && phone.isEmpty) {
      setState(() {
        _errorText = 'Vui lòng nhập số điện thoại khi chọn xác thực qua SMS.';
        _successText = null;
      });
      return;
    }
    if (password.length < 8) {
      setState(() {
        _errorText = 'Mật khẩu cần tối thiểu 8 ký tự.';
        _successText = null;
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _errorText = null;
      _successText = null;
    });

    try {
      final challenge = await ApiService.register(
        email: email,
        password: password,
        fullName: fullName,
        phone: phone.isNotEmpty ? phone : null,
        verificationChannel: channel,
      );
      if (!mounted) return;
      _otpCtrl.clear();
      setState(() {
        _pendingIdentifier = email;
        _selectedChannel = challenge.channel;
        _pendingMaskedDestination = challenge.maskedDestination;
        _step = _AuthStep.verifyOtp;
        _errorText = null;
        _successText = challenge.message.isNotEmpty
            ? challenge.message
            : 'Mã xác thực OTP 6 số đã được gửi.';
      });
      _startResendCountdown(challenge.resendAfterSeconds);
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = _cleanError(e));
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<void> _submitVerifyOtp() async {
    if (_isSubmitting) return;
    final code = _otpCtrl.text.trim();
    if (code.length != 6) {
      setState(() {
        _errorText = 'Vui lòng nhập đủ 6 chữ số mã OTP.';
        _successText = null;
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _errorText = null;
    });

    try {
      final result = await ApiService.verifyOtp(
        identifier: _pendingIdentifier,
        code: code,
        channel: _selectedChannel,
      );
      if (!mounted) return;
      _resendTimer?.cancel();
      AppToast.show(
        context,
        'Xác thực tài khoản thành công.',
        tone: AppToastTone.success,
      );
      widget.onAuthenticated(result);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _errorText = _cleanError(e);
        _successText = null;
      });
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<void> _submitForgotPassword() async {
    if (_isSubmitting) return;
    final identifier = _forgotIdentifierCtrl.text.trim();
    final channel =
        (_selectedChannel == 'sms' && _authConfig.smsEnabled) ? 'sms' : 'email';

    if (identifier.isEmpty) {
      setState(() {
        _errorText = 'Vui lòng nhập email hoặc số điện thoại.';
        _successText = null;
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _errorText = null;
      _successText = null;
    });

    try {
      final message = await ApiService.forgotPassword(
        identifier: identifier,
        channel: channel,
      );
      if (!mounted) return;
      _otpCtrl.clear();
      _resetPasswordCtrl.clear();
      setState(() {
        _pendingIdentifier = identifier;
        _selectedChannel = channel;
        _step = _AuthStep.resetPassword;
        _errorText = null;
        _successText = message;
      });
      _startResendCountdown(60);
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = _cleanError(e));
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<void> _submitResetPassword() async {
    if (_isSubmitting) return;
    final code = _otpCtrl.text.trim();
    final newPassword = _resetPasswordCtrl.text;

    if (code.length != 6) {
      setState(() {
        _errorText = 'Vui lòng nhập đủ 6 chữ số mã OTP.';
        _successText = null;
      });
      return;
    }
    if (newPassword.length < 8) {
      setState(() {
        _errorText = 'Mật khẩu mới cần tối thiểu 8 ký tự.';
        _successText = null;
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _errorText = null;
    });

    try {
      final message = await ApiService.resetPassword(
        identifier: _pendingIdentifier,
        channel: _selectedChannel,
        code: code,
        newPassword: newPassword,
      );
      if (!mounted) return;
      _passwordCtrl.clear();
      _otpCtrl.clear();
      _resetPasswordCtrl.clear();
      _goToLogin(successNotice: message);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _errorText = _cleanError(e);
        _successText = null;
      });
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<void> _resendOtp() async {
    if (_isSubmitting || _resendSeconds > 0) return;
    final purpose =
        _step == _AuthStep.resetPassword ? 'RESET_PASSWORD' : 'REGISTER';

    setState(() {
      _isSubmitting = true;
      _errorText = null;
    });

    try {
      final data = await ApiService.resendOtp(
        identifier: _pendingIdentifier,
        purpose: purpose,
        channel: _selectedChannel,
      );
      if (!mounted) return;
      final wait = (data['resend_after_seconds'] as num?)?.toInt() ?? 60;
      final msg = data['message']?.toString().trim();
      final masked = data['masked_destination']?.toString().trim();
      setState(() {
        if (masked != null && masked.isNotEmpty) {
          _pendingMaskedDestination = masked;
        }
        _successText = (msg != null && msg.isNotEmpty)
            ? msg
            : 'Đã gửi lại mã OTP mới.';
        _errorText = null;
      });
      _startResendCountdown(wait);
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _errorText = _cleanError(e);
        _successText = null;
      });
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  Future<String?> _defaultGoogleIdToken(String? serverClientId) async {
    final googleSignIn = GoogleSignIn(serverClientId: serverClientId);
    final account = await googleSignIn.signIn();
    if (account == null) return null;
    final auth = await account.authentication;
    return auth.idToken;
  }

  Future<void> _signInWithGoogle() async {
    if (_isSubmitting) return;
    setState(() {
      _isSubmitting = true;
      _errorText = null;
      _successText = null;
    });

    try {
      final provider = widget.googleIdTokenProvider ?? _defaultGoogleIdToken;
      final idToken = await provider(_authConfig.googleWebClientId);
      if (idToken == null || idToken.trim().isEmpty) {
        return;
      }
      final result = await ApiService.loginWithGoogle(idToken: idToken.trim());
      if (!mounted) return;
      AppToast.show(
        context,
        'Đăng nhập bằng Google thành công.',
        tone: AppToastTone.success,
      );
      widget.onAuthenticated(result);
    } catch (e) {
      if (!mounted) return;
      setState(() => _errorText = _cleanError(e));
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  String _primaryButtonLabel() {
    switch (_step) {
      case _AuthStep.login:
        return 'Đăng nhập';
      case _AuthStep.register:
        return 'Tạo tài khoản';
      case _AuthStep.verifyOtp:
        return 'Xác thực mã OTP';
      case _AuthStep.forgotPassword:
        return 'Gửi mã khôi phục';
      case _AuthStep.resetPassword:
        return 'Đặt lại mật khẩu';
    }
  }

  Widget _buildChannelSelector() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        const Text(
          'Nhận mã OTP qua',
          style: TextStyle(
            fontSize: 13,
            fontWeight: FontWeight.w600,
            color: AppColors.inkSecondary,
          ),
        ),
        const SizedBox(height: 8),
        Row(
          children: [
            Expanded(
              child: _ChannelOptionButton(
                key: const Key('auth-channel-email'),
                label: 'Gmail',
                icon: Icons.mail_outline_rounded,
                selected: _selectedChannel == 'email',
                enabled: true,
                onTap: () => setState(() {
                  _selectedChannel = 'email';
                  _errorText = null;
                }),
              ),
            ),
            const SizedBox(width: 8),
            Expanded(
              child: _ChannelOptionButton(
                key: const Key('auth-channel-sms'),
                label: 'SMS',
                icon: Icons.sms_outlined,
                selected: _selectedChannel == 'sms',
                enabled: _authConfig.smsEnabled,
                onTap: _authConfig.smsEnabled
                    ? () => setState(() {
                          _selectedChannel = 'sms';
                          _errorText = null;
                        })
                    : null,
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildOtpField() {
    return TextField(
      key: const Key('auth-otp-field'),
      controller: _otpCtrl,
      keyboardType: TextInputType.number,
      maxLength: 6,
      textInputAction: _step == _AuthStep.resetPassword
          ? TextInputAction.next
          : TextInputAction.done,
      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
      onSubmitted: (_) {
        if (_step == _AuthStep.verifyOtp) {
          _submitVerifyOtp();
        }
      },
      decoration: const InputDecoration(
        labelText: 'Mã xác thực OTP (6 chữ số)',
        hintText: '000000',
        counterText: '',
      ),
    );
  }

  Widget _buildResendButton() {
    final waiting = _resendSeconds > 0;
    return TextButton(
      key: const Key('auth-otp-resend-btn'),
      onPressed: (_isSubmitting || waiting) ? null : _resendOtp,
      style: TextButton.styleFrom(
        foregroundColor: AppColors.botanical,
        padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
      ),
      child: Text(
        waiting ? 'Gửi lại mã (${_resendSeconds}s)' : 'Gửi lại mã',
        style: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
      ),
    );
  }

  Widget _buildGoogleSection() {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        const SizedBox(height: 16),
        const Row(
          children: [
            Expanded(child: Divider(color: AppColors.border)),
            Padding(
              padding: EdgeInsets.symmetric(horizontal: 12),
              child: Text(
                'hoặc',
                style: TextStyle(
                  fontSize: 12.5,
                  color: AppColors.inkMuted,
                  fontWeight: FontWeight.w500,
                ),
              ),
            ),
            Expanded(child: Divider(color: AppColors.border)),
          ],
        ),
        const SizedBox(height: 14),
        OutlinedButton.icon(
          key: const Key('auth-google-btn'),
          onPressed: _isSubmitting ? null : _signInWithGoogle,
          style: OutlinedButton.styleFrom(
            minimumSize: const Size(double.infinity, 48),
            backgroundColor: AppColors.surface,
            foregroundColor: AppColors.inkPrimary,
            side: const BorderSide(color: AppColors.borderStrong),
          ),
          icon: const Icon(Icons.g_mobiledata_rounded, size: 24),
          label: const Text(
            'Tiếp tục với Google',
            style: TextStyle(fontSize: 14.5, fontWeight: FontWeight.w600),
          ),
        ),
      ],
    );
  }

  List<Widget> _buildStepFields() {
    switch (_step) {
      case _AuthStep.login:
        return [
          TextField(
            key: const Key('auth-email-field'),
            controller: _emailCtrl,
            keyboardType: TextInputType.emailAddress,
            autocorrect: false,
            textInputAction: TextInputAction.next,
            decoration: const InputDecoration(
              labelText: 'Email',
              hintText: 'ten@email.com',
            ),
          ),
          const SizedBox(height: 12),
          TextField(
            key: const Key('auth-password-field'),
            controller: _passwordCtrl,
            obscureText: _obscurePassword,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => _submitLogin(),
            decoration: InputDecoration(
              labelText: 'Mật khẩu',
              suffixIcon: IconButton(
                tooltip: _obscurePassword ? 'Hiện mật khẩu' : 'Ẩn mật khẩu',
                onPressed: () =>
                    setState(() => _obscurePassword = !_obscurePassword),
                icon: Icon(
                  _obscurePassword
                      ? Icons.visibility_outlined
                      : Icons.visibility_off_outlined,
                ),
              ),
            ),
          ),
          const SizedBox(height: 4),
          Align(
            alignment: Alignment.centerRight,
            child: TextButton(
              key: const Key('auth-forgot-btn'),
              onPressed: _isSubmitting
                  ? null
                  : () {
                      final email = _emailCtrl.text.trim();
                      if (email.isNotEmpty) {
                        _forgotIdentifierCtrl.text = email;
                      }
                      setState(() {
                        _step = _AuthStep.forgotPassword;
                        _errorText = null;
                        _successText = null;
                      });
                    },
              style: TextButton.styleFrom(
                foregroundColor: AppColors.botanical,
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 2),
                minimumSize: const Size(0, 32),
                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
              ),
              child: const Text(
                'Quên mật khẩu?',
                style: TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
              ),
            ),
          ),
        ];

      case _AuthStep.register:
        return [
          TextField(
            key: const Key('auth-fullname-field'),
            controller: _fullNameCtrl,
            textInputAction: TextInputAction.next,
            decoration: const InputDecoration(
              labelText: 'Họ và tên',
              hintText: 'Nguyễn Văn A',
            ),
          ),
          const SizedBox(height: 12),
          TextField(
            key: const Key('auth-email-field'),
            controller: _emailCtrl,
            keyboardType: TextInputType.emailAddress,
            autocorrect: false,
            textInputAction: TextInputAction.next,
            decoration: const InputDecoration(
              labelText: 'Email',
              hintText: 'ten@email.com',
            ),
          ),
          const SizedBox(height: 12),
          TextField(
            key: const Key('auth-phone-field'),
            controller: _phoneCtrl,
            keyboardType: TextInputType.phone,
            textInputAction: TextInputAction.next,
            decoration: InputDecoration(
              labelText: _selectedChannel == 'sms'
                  ? 'Số điện thoại'
                  : 'Số điện thoại (không bắt buộc)',
              hintText: '09xx xxx xxx',
            ),
          ),
          const SizedBox(height: 12),
          _buildChannelSelector(),
          const SizedBox(height: 12),
          TextField(
            key: const Key('auth-password-field'),
            controller: _passwordCtrl,
            obscureText: _obscurePassword,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => _submitRegister(),
            decoration: InputDecoration(
              labelText: 'Mật khẩu (tối thiểu 8 ký tự)',
              suffixIcon: IconButton(
                tooltip: _obscurePassword ? 'Hiện mật khẩu' : 'Ẩn mật khẩu',
                onPressed: () =>
                    setState(() => _obscurePassword = !_obscurePassword),
                icon: Icon(
                  _obscurePassword
                      ? Icons.visibility_outlined
                      : Icons.visibility_off_outlined,
                ),
              ),
            ),
          ),
        ];

      case _AuthStep.verifyOtp:
        final dest = _pendingMaskedDestination.isNotEmpty
            ? _pendingMaskedDestination
            : _pendingIdentifier;
        return [
          const Text(
            'Xác thực tài khoản',
            style: TextStyle(
              fontSize: 17,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            'Nhập mã OTP 6 số đã gửi tới $dest. Mã có hiệu lực trong 5 phút.',
            style: const TextStyle(
              fontSize: 13.5,
              color: AppColors.inkSecondary,
              height: 1.4,
            ),
          ),
          const SizedBox(height: 14),
          _buildOtpField(),
        ];

      case _AuthStep.forgotPassword:
        return [
          const Text(
            'Quên mật khẩu',
            style: TextStyle(
              fontSize: 17,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          const SizedBox(height: 6),
          const Text(
            'Nhập email hoặc số điện thoại đã đăng ký để nhận mã OTP 6 số khôi phục mật khẩu.',
            style: TextStyle(
              fontSize: 13.5,
              color: AppColors.inkSecondary,
              height: 1.4,
            ),
          ),
          const SizedBox(height: 14),
          TextField(
            key: const Key('auth-forgot-identifier-field'),
            controller: _forgotIdentifierCtrl,
            keyboardType: TextInputType.emailAddress,
            autocorrect: false,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => _submitForgotPassword(),
            decoration: const InputDecoration(
              labelText: 'Email hoặc số điện thoại',
              hintText: 'ten@email.com hoặc 09xx xxx xxx',
            ),
          ),
          const SizedBox(height: 12),
          _buildChannelSelector(),
        ];

      case _AuthStep.resetPassword:
        return [
          const Text(
            'Đặt lại mật khẩu',
            style: TextStyle(
              fontSize: 17,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          const SizedBox(height: 6),
          const Text(
            'Nhập mã OTP 6 số (hiệu lực trong 5 phút) và đặt mật khẩu mới cho tài khoản.',
            style: TextStyle(
              fontSize: 13.5,
              color: AppColors.inkSecondary,
              height: 1.4,
            ),
          ),
          const SizedBox(height: 14),
          _buildOtpField(),
          const SizedBox(height: 12),
          TextField(
            key: const Key('auth-reset-password-field'),
            controller: _resetPasswordCtrl,
            obscureText: _obscureResetPassword,
            textInputAction: TextInputAction.done,
            onSubmitted: (_) => _submitResetPassword(),
            decoration: InputDecoration(
              labelText: 'Mật khẩu mới (tối thiểu 8 ký tự)',
              suffixIcon: IconButton(
                tooltip:
                    _obscureResetPassword ? 'Hiện mật khẩu' : 'Ẩn mật khẩu',
                onPressed: () => setState(
                  () => _obscureResetPassword = !_obscureResetPassword,
                ),
                icon: Icon(
                  _obscureResetPassword
                      ? Icons.visibility_outlined
                      : Icons.visibility_off_outlined,
                ),
              ),
            ),
          ),
        ];
    }
  }

  Widget? _buildStepFooter() {
    switch (_step) {
      case _AuthStep.login:
      case _AuthStep.register:
        return _showGoogleButton ? _buildGoogleSection() : null;
      case _AuthStep.verifyOtp:
        return Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              _buildResendButton(),
              TextButton(
                onPressed: _isSubmitting ? null : () => _goToLogin(),
                style: TextButton.styleFrom(
                  foregroundColor: AppColors.inkSecondary,
                ),
                child: const Text(
                  'Quay lại',
                  style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ),
        );
      case _AuthStep.forgotPassword:
        return Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Center(
            child: TextButton(
              onPressed: _isSubmitting ? null : () => _goToLogin(),
              style: TextButton.styleFrom(
                foregroundColor: AppColors.inkSecondary,
              ),
              child: const Text(
                'Quay lại đăng nhập',
                style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
              ),
            ),
          ),
        );
      case _AuthStep.resetPassword:
        return Padding(
          padding: const EdgeInsets.only(top: 10),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              _buildResendButton(),
              TextButton(
                onPressed: _isSubmitting ? null : () => _goToLogin(),
                style: TextButton.styleFrom(
                  foregroundColor: AppColors.inkSecondary,
                ),
                child: const Text(
                  'Quay lại đăng nhập',
                  style: TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
                ),
              ),
            ],
          ),
        );
    }
  }

  @override
  Widget build(BuildContext context) {
    final showModeTabs =
        _step == _AuthStep.login || _step == _AuthStep.register;
    final footer = _buildStepFooter();

    return Scaffold(
      backgroundColor: AppColors.canvas,
      body: Stack(
        children: [
          const Positioned(
            top: 0,
            left: 0,
            right: 0,
            child: IgnorePointer(child: AuthTopoBanner(height: 170)),
          ),
          SafeArea(
            child: Center(
              child: SingleChildScrollView(
                padding: const EdgeInsets.all(20),
                child: ConstrainedBox(
                  constraints: const BoxConstraints(maxWidth: 420),
                  child: SurfaceCard(
                    padding: const EdgeInsets.all(22),
                    radius: 18,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.stretch,
                      children: [
                        if (widget.onBack != null) ...[
                          Align(
                            alignment: Alignment.centerLeft,
                            child: TextButton.icon(
                              key: const Key('auth-back-btn'),
                              onPressed: widget.onBack,
                              style: TextButton.styleFrom(
                                foregroundColor: AppColors.inkSecondary,
                                padding: const EdgeInsets.symmetric(
                                  horizontal: 8,
                                  vertical: 4,
                                ),
                                minimumSize: const Size(0, 36),
                                tapTargetSize: MaterialTapTargetSize.shrinkWrap,
                              ),
                              icon: const Icon(
                                Icons.arrow_back_rounded,
                                size: 18,
                              ),
                              label: const Text(
                                'Quay lại',
                                style: TextStyle(
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w600,
                                ),
                              ),
                            ),
                          ),
                          const SizedBox(height: 8),
                        ],
                        Row(
                          children: [
                            Container(
                              width: 44,
                              height: 44,
                              decoration: BoxDecoration(
                                color: AppColors.botanical,
                                borderRadius: BorderRadius.circular(12),
                              ),
                              child: const Icon(
                                Icons.eco_rounded,
                                color: Colors.white,
                                size: 24,
                              ),
                            ),
                            const SizedBox(width: 12),
                            const Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Text(
                                    'Smart Soil',
                                    style: TextStyle(
                                      fontSize: 20,
                                      fontWeight: FontWeight.w700,
                                      color: AppColors.inkPrimary,
                                    ),
                                  ),
                                  SizedBox(height: 2),
                                  Text(
                                    'Quan trắc và chẩn đoán đất',
                                    style: TextStyle(
                                      fontSize: 13.5,
                                      color: AppColors.inkSecondary,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 20),
                        if (showModeTabs) ...[
                          Container(
                            padding: const EdgeInsets.all(4),
                            decoration: BoxDecoration(
                              color: AppColors.subtle,
                              borderRadius: BorderRadius.circular(12),
                              border: Border.all(color: AppColors.border),
                            ),
                            child: Row(
                              children: [
                                Expanded(
                                  child: _ModeTabButton(
                                    key: const Key('auth-mode-login'),
                                    label: 'Đăng nhập',
                                    selected: !_isRegisterMode,
                                    onTap: () => setState(() {
                                      _step = _AuthStep.login;
                                      _errorText = null;
                                      _successText = null;
                                    }),
                                  ),
                                ),
                                const SizedBox(width: 4),
                                Expanded(
                                  child: _ModeTabButton(
                                    key: const Key('auth-mode-register'),
                                    label: 'Tạo tài khoản',
                                    selected: _isRegisterMode,
                                    onTap: () => setState(() {
                                      _step = _AuthStep.register;
                                      _errorText = null;
                                      _successText = null;
                                    }),
                                  ),
                                ),
                              ],
                            ),
                          ),
                          const SizedBox(height: 18),
                        ],
                        ..._buildStepFields(),
                        if (_successText != null &&
                            _successText!.isNotEmpty) ...[
                          const SizedBox(height: 12),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 10,
                            ),
                            decoration: BoxDecoration(
                              color: AppColors.optimalBg,
                              borderRadius: BorderRadius.circular(10),
                              border:
                                  Border.all(color: AppColors.optimalBorder),
                            ),
                            child: Text(
                              _successText!,
                              style: const TextStyle(
                                fontSize: 13.5,
                                color: AppColors.optimalInk,
                                fontWeight: FontWeight.w500,
                              ),
                            ),
                          ),
                        ],
                        if (_errorText != null && _errorText!.isNotEmpty) ...[
                          const SizedBox(height: 12),
                          Container(
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 10,
                            ),
                            decoration: BoxDecoration(
                              color: AppColors.dangerBg,
                              borderRadius: BorderRadius.circular(10),
                              border: Border.all(color: AppColors.dangerBorder),
                            ),
                            child: Text(
                              _errorText!,
                              style: const TextStyle(
                                fontSize: 13.5,
                                color: AppColors.dangerInk,
                                fontWeight: FontWeight.w500,
                              ),
                            ),
                          ),
                        ],
                        const SizedBox(height: 18),
                        ElevatedButton(
                          key: const Key('auth-submit-btn'),
                          style: ElevatedButton.styleFrom(
                            minimumSize: const Size(double.infinity, 50),
                            backgroundColor: AppColors.botanical,
                            foregroundColor: Colors.white,
                          ),
                          onPressed: _isSubmitting ? null : _submitPrimary,
                          child: _isSubmitting
                              ? const SizedBox(
                                  width: 20,
                                  height: 20,
                                  child: CircularProgressIndicator(
                                    strokeWidth: 2.2,
                                    color: Colors.white,
                                  ),
                                )
                              : Text(
                                  _primaryButtonLabel(),
                                  style: const TextStyle(
                                    fontSize: 16,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                        ),
                        ?footer,
                      ],
                    ),
                  ),
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _ModeTabButton extends StatelessWidget {
  final String label;
  final bool selected;
  final VoidCallback onTap;

  const _ModeTabButton({
    super.key,
    required this.label,
    required this.selected,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    return Material(
      color: selected ? AppColors.surface : Colors.transparent,
      borderRadius: BorderRadius.circular(9),
      child: InkWell(
        borderRadius: BorderRadius.circular(9),
        onTap: onTap,
        child: Padding(
          padding: const EdgeInsets.symmetric(vertical: 10),
          child: Text(
            label,
            textAlign: TextAlign.center,
            style: TextStyle(
              fontSize: 14.5,
              fontWeight: selected ? FontWeight.w700 : FontWeight.w600,
              color: selected ? AppColors.inkPrimary : AppColors.inkSecondary,
            ),
          ),
        ),
      ),
    );
  }
}

class _ChannelOptionButton extends StatelessWidget {
  final String label;
  final IconData icon;
  final bool selected;
  final bool enabled;
  final VoidCallback? onTap;

  const _ChannelOptionButton({
    super.key,
    required this.label,
    required this.icon,
    required this.selected,
    required this.enabled,
    required this.onTap,
  });

  @override
  Widget build(BuildContext context) {
    final bg = !enabled
        ? AppColors.subtle
        : (selected ? AppColors.optimalBg : AppColors.surface);
    final borderColor = !enabled
        ? AppColors.border
        : (selected ? AppColors.botanical : AppColors.borderStrong);
    final inkColor = !enabled
        ? AppColors.inkMuted.withValues(alpha: 0.7)
        : (selected ? AppColors.optimalInk : AppColors.inkSecondary);

    return Semantics(
      button: true,
      enabled: enabled,
      selected: selected,
      child: Material(
        color: bg,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(10),
          side: BorderSide(color: borderColor, width: selected && enabled ? 1.4 : 1),
        ),
        child: InkWell(
          borderRadius: BorderRadius.circular(10),
          onTap: enabled ? onTap : null,
          child: Padding(
            padding: const EdgeInsets.symmetric(vertical: 10, horizontal: 12),
            child: Row(
              mainAxisAlignment: MainAxisAlignment.center,
              children: [
                Icon(icon, size: 17, color: inkColor),
                const SizedBox(width: 6),
                Text(
                  label,
                  style: TextStyle(
                    fontSize: 13.5,
                    fontWeight: selected ? FontWeight.w700 : FontWeight.w600,
                    color: inkColor,
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }
}
