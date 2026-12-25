import 'dart:async';
import 'dart:convert';

import 'package:flutter/material.dart';
import 'package:image_picker/image_picker.dart';

import '../models/auth_models.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import '../widgets/app_toast.dart';
import '../widgets/user_avatar_view.dart';

class EditProfileScreen extends StatefulWidget {
  final AuthUser user;
  final ValueChanged<AuthUser>? onUserUpdated;
  final Future<AuthUser> Function({
    String? fullName,
    String? avatarData,
    bool clearAvatar,
  })? onUpdateProfile;
  final Future<AuthUser> Function({
    String? currentPassword,
    required String newPassword,
  })? onChangePassword;
  final Future<String> Function({
    required String identifier,
    String channel,
  })? onForgotPassword;
  final Future<String> Function({
    required String identifier,
    required String channel,
    required String code,
    required String newPassword,
  })? onResetPassword;
  final Future<String?> Function()? onPickAvatarDataUri;

  const EditProfileScreen({
    super.key,
    required this.user,
    this.onUserUpdated,
    this.onUpdateProfile,
    this.onChangePassword,
    this.onForgotPassword,
    this.onResetPassword,
    this.onPickAvatarDataUri,
  });

  @override
  State<EditProfileScreen> createState() => _EditProfileScreenState();
}

class _EditProfileScreenState extends State<EditProfileScreen>
    with SingleTickerProviderStateMixin {
  static const int _maxAvatarBytes = 200 * 1024;

  late final TabController _tabController;
  late AuthUser _user;
  late final TextEditingController _fullNameCtrl;

  String? _draftAvatarData;
  bool _clearAvatar = false;
  bool _savingProfile = false;

  // Đổi mật khẩu
  final TextEditingController _currentPwCtrl = TextEditingController();
  final TextEditingController _newPwCtrl = TextEditingController();
  final TextEditingController _confirmPwCtrl = TextEditingController();
  bool _obscureCurrent = true;
  bool _obscureNew = true;
  bool _obscureConfirm = true;
  bool _savingPassword = false;

  // Quên mật khẩu (OTP)
  final TextEditingController _otpCtrl = TextEditingController();
  final TextEditingController _resetNewPwCtrl = TextEditingController();
  bool _obscureResetPw = true;
  bool _sendingOtp = false;
  bool _resettingPw = false;
  bool _otpSent = false;
  String? _otpStatusNotice;
  int _otpCooldown = 0;
  Timer? _cooldownTimer;

  @override
  void initState() {
    super.initState();
    _tabController = TabController(length: 2, vsync: this);
    _user = widget.user;
    _fullNameCtrl = TextEditingController(text: widget.user.fullName);
    _draftAvatarData = widget.user.avatarData;
  }

  @override
  void dispose() {
    _cooldownTimer?.cancel();
    _tabController.dispose();
    _fullNameCtrl.dispose();
    _currentPwCtrl.dispose();
    _newPwCtrl.dispose();
    _confirmPwCtrl.dispose();
    _otpCtrl.dispose();
    _resetNewPwCtrl.dispose();
    super.dispose();
  }

  void _startCooldown(int seconds) {
    _cooldownTimer?.cancel();
    setState(() => _otpCooldown = seconds > 0 ? seconds : 60);
    _cooldownTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      if (_otpCooldown <= 1) {
        timer.cancel();
        setState(() => _otpCooldown = 0);
      } else {
        setState(() => _otpCooldown--);
      }
    });
  }

  Future<void> _pickPhotoFromGallery() async {
    try {
      String? dataUri;
      if (widget.onPickAvatarDataUri != null) {
        dataUri = await widget.onPickAvatarDataUri!();
      } else {
        final picker = ImagePicker();
        final file = await picker.pickImage(
          source: ImageSource.gallery,
          maxWidth: 320,
          maxHeight: 320,
          imageQuality: 78,
        );
        if (file == null) return;
        final bytes = await file.readAsBytes();
        if (bytes.length > _maxAvatarBytes) {
          if (!mounted) return;
          AppToast.show(
            context,
            'Ảnh quá lớn (${(bytes.length / 1024).round()} KB). Vui lòng chọn ảnh nhẹ hơn (tối đa 200 KB).',
            tone: AppToastTone.warning,
          );
          return;
        }
        final lowerName = file.name.toLowerCase();
        final mime = lowerName.endsWith('.png')
            ? 'image/png'
            : (lowerName.endsWith('.webp') ? 'image/webp' : 'image/jpeg');
        dataUri = 'data:$mime;base64,${base64Encode(bytes)}';
      }
      if (dataUri == null || dataUri.isEmpty || !mounted) return;
      setState(() {
        _draftAvatarData = dataUri;
        _clearAvatar = false;
      });
    } catch (e) {
      if (!mounted) return;
      AppToast.show(
        context,
        'Không thể mở thư viện ảnh: ${ApiService.friendlyErrorMessage(e)}',
        tone: AppToastTone.error,
      );
    }
  }

  Future<void> _saveProfile() async {
    final name = _fullNameCtrl.text.trim();
    if (name.isEmpty) {
      AppToast.show(
        context,
        'Vui lòng nhập họ và tên hiển thị.',
        tone: AppToastTone.warning,
      );
      return;
    }
    if (_savingProfile) return;
    setState(() => _savingProfile = true);
    try {
      final updateFn = widget.onUpdateProfile ?? ApiService.updateProfile;
      final updated = await updateFn(
        fullName: name,
        avatarData: _clearAvatar ? null : _draftAvatarData,
        clearAvatar: _clearAvatar,
      );
      if (!mounted) return;
      setState(() {
        _user = updated;
        _draftAvatarData = updated.avatarData;
        _clearAvatar = false;
        _savingProfile = false;
      });
      widget.onUserUpdated?.call(updated);
      AppToast.show(
        context,
        'Đã lưu thay đổi hồ sơ cá nhân.',
        tone: AppToastTone.success,
      );
    } catch (e) {
      if (!mounted) return;
      setState(() => _savingProfile = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Future<void> _submitChangePassword() async {
    if (_savingPassword) return;
    final currentPw = _currentPwCtrl.text;
    final newPw = _newPwCtrl.text;
    final confirmPw = _confirmPwCtrl.text;

    if (_user.hasPassword && currentPw.isEmpty) {
      AppToast.show(
        context,
        'Vui lòng nhập mật khẩu hiện tại.',
        tone: AppToastTone.warning,
      );
      return;
    }
    if (newPw.length < 8) {
      AppToast.show(
        context,
        'Mật khẩu mới cần ít nhất 8 ký tự.',
        tone: AppToastTone.warning,
      );
      return;
    }
    if (newPw != confirmPw) {
      AppToast.show(
        context,
        'Mật khẩu xác nhận không khớp.',
        tone: AppToastTone.warning,
      );
      return;
    }

    setState(() => _savingPassword = true);
    try {
      final fn = widget.onChangePassword ?? ApiService.changePassword;
      final updated = await fn(
        currentPassword: _user.hasPassword ? currentPw : null,
        newPassword: newPw,
      );
      if (!mounted) return;
      setState(() {
        _user = updated;
        _savingPassword = false;
        _currentPwCtrl.clear();
        _newPwCtrl.clear();
        _confirmPwCtrl.clear();
      });
      widget.onUserUpdated?.call(updated);
      AppToast.show(
        context,
        'Đổi mật khẩu thành công.',
        tone: AppToastTone.success,
      );
    } catch (e) {
      if (!mounted) return;
      setState(() => _savingPassword = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Future<void> _sendForgotOtp() async {
    if (_sendingOtp || _otpCooldown > 0) return;
    setState(() => _sendingOtp = true);
    try {
      final fn = widget.onForgotPassword ?? ApiService.forgotPassword;
      final msg = await fn(identifier: _user.email, channel: 'email');
      if (!mounted) return;
      setState(() {
        _sendingOtp = false;
        _otpSent = true;
        _otpStatusNotice = msg;
      });
      _startCooldown(60);
      AppToast.show(context, msg, tone: AppToastTone.success);
    } catch (e) {
      if (!mounted) return;
      setState(() => _sendingOtp = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Future<void> _confirmResetPassword() async {
    if (_resettingPw) return;
    final code = _otpCtrl.text.trim();
    final newPw = _resetNewPwCtrl.text;
    if (!RegExp(r'^\d{6}$').hasMatch(code)) {
      AppToast.show(
        context,
        'Vui lòng nhập đúng mã OTP 6 chữ số.',
        tone: AppToastTone.warning,
      );
      return;
    }
    if (newPw.length < 8) {
      AppToast.show(
        context,
        'Mật khẩu mới cần ít nhất 8 ký tự.',
        tone: AppToastTone.warning,
      );
      return;
    }

    setState(() => _resettingPw = true);
    try {
      final fn = widget.onResetPassword ?? ApiService.resetPassword;
      final msg = await fn(
        identifier: _user.email,
        channel: 'email',
        code: code,
        newPassword: newPw,
      );
      if (!mounted) return;
      setState(() {
        _resettingPw = false;
        _otpCtrl.clear();
        _resetNewPwCtrl.clear();
      });
      AppToast.show(context, msg, tone: AppToastTone.success);
    } catch (e) {
      if (!mounted) return;
      setState(() => _resettingPw = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Widget _buildProfileTab() {
    final previewAvatar = _clearAvatar ? null : _draftAvatarData;
    final previewName =
        _fullNameCtrl.text.trim().isNotEmpty ? _fullNameCtrl.text.trim() : _user.fullName;

    return SingleChildScrollView(
      padding: const EdgeInsets.all(16),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SurfaceCard(
                padding: const EdgeInsets.all(16),
                child: Column(
                  children: [
                    Stack(
                      alignment: Alignment.bottomRight,
                      children: [
                        UserAvatarView(
                          fullName: previewName,
                          avatarData: previewAvatar,
                          size: 86,
                        ),
                        Material(
                          color: AppColors.botanical,
                          shape: const CircleBorder(),
                          child: InkWell(
                            key: const Key('edit-avatar-camera-btn'),
                            customBorder: const CircleBorder(),
                            onTap: _pickPhotoFromGallery,
                            child: const Padding(
                              padding: EdgeInsets.all(7),
                              child: Icon(
                                Icons.camera_alt_rounded,
                                size: 18,
                                color: Colors.white,
                              ),
                            ),
                          ),
                        ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    Wrap(
                      spacing: 8,
                      runSpacing: 8,
                      alignment: WrapAlignment.center,
                      children: [
                        OutlinedButton.icon(
                          key: const Key('edit-avatar-pick-btn'),
                          onPressed: _pickPhotoFromGallery,
                          icon: const Icon(Icons.photo_library_outlined, size: 17),
                          label: const Text('Chọn ảnh từ máy'),
                        ),
                        if (previewAvatar != null)
                          TextButton.icon(
                            key: const Key('edit-avatar-clear-btn'),
                            onPressed: () {
                              setState(() {
                                _draftAvatarData = null;
                                _clearAvatar = true;
                              });
                            },
                            icon: const Icon(Icons.delete_outline_rounded, size: 17),
                            label: const Text('Xóa ảnh'),
                          ),
                      ],
                    ),
                    const SizedBox(height: 12),
                    const Text(
                      'Hoặc chọn màu nền chữ viết tắt',
                      style: TextStyle(
                        fontSize: 12.5,
                        color: AppColors.inkSecondary,
                        fontWeight: FontWeight.w600,
                      ),
                    ),
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 10,
                      runSpacing: 10,
                      alignment: WrapAlignment.center,
                      children: kAvatarPresetHexColors.map((hex) {
                        final presetVal = 'preset:$hex';
                        final selected = previewAvatar?.toUpperCase() == presetVal.toUpperCase();
                        final color = parseAvatarPresetColor(presetVal) ?? AppColors.botanical;
                        return InkWell(
                          key: Key('avatar-preset-$hex'),
                          borderRadius: BorderRadius.circular(99),
                          onTap: () {
                            setState(() {
                              _draftAvatarData = presetVal;
                              _clearAvatar = false;
                            });
                          },
                          child: Container(
                            width: 34,
                            height: 34,
                            decoration: BoxDecoration(
                              shape: BoxShape.circle,
                              color: color,
                              border: Border.all(
                                color: selected ? AppColors.inkPrimary : Colors.white,
                                width: selected ? 2.5 : 1.5,
                              ),
                            ),
                            child: selected
                                ? const Icon(Icons.check_rounded, size: 18, color: Colors.white)
                                : null,
                          ),
                        );
                      }).toList(),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),
              SurfaceCard(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    TextField(
                      key: const Key('edit-profile-fullname-input'),
                      controller: _fullNameCtrl,
                      textCapitalization: TextCapitalization.words,
                      onChanged: (_) => setState(() {}),
                      decoration: const InputDecoration(
                        labelText: 'Họ và tên',
                        prefixIcon: Icon(Icons.person_outline_rounded),
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextFormField(
                      initialValue: _user.email,
                      readOnly: true,
                      decoration: const InputDecoration(
                        labelText: 'Email tài khoản',
                        prefixIcon: Icon(Icons.email_outlined),
                        helperText: 'Email dùng để đăng nhập và nhận mã xác thực OTP.',
                      ),
                    ),
                    if (_user.phone != null && _user.phone!.trim().isNotEmpty) ...[
                      const SizedBox(height: 12),
                      TextFormField(
                        initialValue: _user.phone,
                        readOnly: true,
                        decoration: const InputDecoration(
                          labelText: 'Số điện thoại',
                          prefixIcon: Icon(Icons.phone_outlined),
                        ),
                      ),
                    ],
                    const SizedBox(height: 16),
                    ElevatedButton.icon(
                      key: const Key('edit-profile-save-btn'),
                      style: ElevatedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        backgroundColor: AppColors.botanical,
                        foregroundColor: Colors.white,
                      ),
                      onPressed: _savingProfile ? null : _saveProfile,
                      icon: _savingProfile
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                strokeWidth: 2.2,
                                color: Colors.white,
                              ),
                            )
                          : const Icon(Icons.check_rounded, size: 20),
                      label: const Text('Lưu thay đổi'),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildPasswordTab() {
    return SingleChildScrollView(
      padding: const EdgeInsets.all(16),
      child: Center(
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 560),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.stretch,
            children: [
              SurfaceCard(
                padding: const EdgeInsets.all(16),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Text(
                      _user.hasPassword
                          ? 'Đổi mật khẩu đăng nhập'
                          : 'Đặt mật khẩu cho tài khoản Google',
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      _user.hasPassword
                          ? 'Sau khi đổi mật khẩu, các thiết bị khác sẽ cần đăng nhập lại.'
                          : 'Tài khoản của bạn đang đăng nhập bằng Google. Bạn có thể đặt thêm mật khẩu để đăng nhập bằng email.',
                      style: const TextStyle(
                        fontSize: 13,
                        color: AppColors.inkSecondary,
                        height: 1.4,
                      ),
                    ),
                    const SizedBox(height: 14),
                    if (_user.hasPassword) ...[
                      TextField(
                        key: const Key('change-pw-current'),
                        controller: _currentPwCtrl,
                        obscureText: _obscureCurrent,
                        decoration: InputDecoration(
                          labelText: 'Mật khẩu hiện tại',
                          prefixIcon: const Icon(Icons.lock_outline_rounded),
                          suffixIcon: IconButton(
                            onPressed: () =>
                                setState(() => _obscureCurrent = !_obscureCurrent),
                            icon: Icon(
                              _obscureCurrent
                                  ? Icons.visibility_outlined
                                  : Icons.visibility_off_outlined,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(height: 12),
                    ],
                    TextField(
                      key: const Key('change-pw-new'),
                      controller: _newPwCtrl,
                      obscureText: _obscureNew,
                      decoration: InputDecoration(
                        labelText: 'Mật khẩu mới (tối thiểu 8 ký tự)',
                        prefixIcon: const Icon(Icons.vpn_key_outlined),
                        suffixIcon: IconButton(
                          onPressed: () => setState(() => _obscureNew = !_obscureNew),
                          icon: Icon(
                            _obscureNew
                                ? Icons.visibility_outlined
                                : Icons.visibility_off_outlined,
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      key: const Key('change-pw-confirm'),
                      controller: _confirmPwCtrl,
                      obscureText: _obscureConfirm,
                      decoration: InputDecoration(
                        labelText: 'Nhập lại mật khẩu mới',
                        prefixIcon: const Icon(Icons.check_circle_outline_rounded),
                        suffixIcon: IconButton(
                          onPressed: () =>
                              setState(() => _obscureConfirm = !_obscureConfirm),
                          icon: Icon(
                            _obscureConfirm
                                ? Icons.visibility_outlined
                                : Icons.visibility_off_outlined,
                          ),
                        ),
                      ),
                    ),
                    const SizedBox(height: 16),
                    ElevatedButton.icon(
                      key: const Key('change-pw-submit'),
                      style: ElevatedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        backgroundColor: AppColors.botanical,
                        foregroundColor: Colors.white,
                      ),
                      onPressed: _savingPassword ? null : _submitChangePassword,
                      icon: _savingPassword
                          ? const SizedBox(
                              width: 18,
                              height: 18,
                              child: CircularProgressIndicator(
                                strokeWidth: 2.2,
                                color: Colors.white,
                              ),
                            )
                          : const Icon(Icons.lock_reset_rounded, size: 20),
                      label: Text(
                        _user.hasPassword ? 'Cập nhật mật khẩu' : 'Đặt mật khẩu',
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),
              SurfaceCard(
                padding: const EdgeInsets.all(16),
                accentBorderLeft: AppColors.water,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    const Text(
                      'Quên mật khẩu hiện tại?',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      'Nhận mã OTP 6 số qua email ${_user.email} để đặt lại mật khẩu mới.',
                      style: const TextStyle(
                        fontSize: 13,
                        color: AppColors.inkSecondary,
                        height: 1.4,
                      ),
                    ),
                    const SizedBox(height: 12),
                    OutlinedButton.icon(
                      key: const Key('forgot-pw-send-otp'),
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 44),
                      ),
                      onPressed:
                          (_sendingOtp || _otpCooldown > 0) ? null : _sendForgotOtp,
                      icon: const Icon(Icons.mark_email_read_outlined, size: 18),
                      label: Text(
                        _otpCooldown > 0
                            ? 'Gửi lại mã sau ${_otpCooldown}s'
                            : 'Gửi mã OTP về email',
                      ),
                    ),
                    if (_otpStatusNotice != null) ...[
                      const SizedBox(height: 8),
                      Text(
                        _otpStatusNotice!,
                        style: const TextStyle(
                          fontSize: 12.5,
                          color: AppColors.infoInk,
                          fontWeight: FontWeight.w600,
                        ),
                      ),
                    ],
                    if (_otpSent) ...[
                      const SizedBox(height: 12),
                      TextField(
                        key: const Key('forgot-pw-otp'),
                        controller: _otpCtrl,
                        keyboardType: TextInputType.number,
                        maxLength: 6,
                        decoration: const InputDecoration(
                          labelText: 'Mã OTP 6 số',
                          counterText: '',
                          prefixIcon: Icon(Icons.pin_outlined),
                        ),
                      ),
                      const SizedBox(height: 10),
                      TextField(
                        key: const Key('forgot-pw-new'),
                        controller: _resetNewPwCtrl,
                        obscureText: _obscureResetPw,
                        decoration: InputDecoration(
                          labelText: 'Mật khẩu mới (tối thiểu 8 ký tự)',
                          prefixIcon: const Icon(Icons.vpn_key_outlined),
                          suffixIcon: IconButton(
                            onPressed: () =>
                                setState(() => _obscureResetPw = !_obscureResetPw),
                            icon: Icon(
                              _obscureResetPw
                                  ? Icons.visibility_outlined
                                  : Icons.visibility_off_outlined,
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(height: 12),
                      ElevatedButton(
                        key: const Key('forgot-pw-confirm'),
                        style: ElevatedButton.styleFrom(
                          minimumSize: const Size(double.infinity, 46),
                          backgroundColor: AppColors.water,
                          foregroundColor: Colors.white,
                        ),
                        onPressed: _resettingPw ? null : _confirmResetPassword,
                        child: const Text('Xác nhận đặt lại mật khẩu'),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.canvas,
      appBar: AppBar(
        backgroundColor: AppColors.surface,
        title: const Text(
          'Hồ sơ & Bảo mật',
          style: TextStyle(
            fontSize: 17,
            fontWeight: FontWeight.w700,
            color: AppColors.inkPrimary,
          ),
        ),
        bottom: TabBar(
          controller: _tabController,
          labelColor: AppColors.botanical,
          unselectedLabelColor: AppColors.inkSecondary,
          indicatorColor: AppColors.botanical,
          tabs: const [
            Tab(
              key: Key('edit-profile-tab-info'),
              text: 'Thông tin & Avatar',
            ),
            Tab(
              key: Key('edit-profile-tab-password'),
              text: 'Đổi / Quên mật khẩu',
            ),
          ],
        ),
      ),
      body: SafeArea(
        child: TabBarView(
          controller: _tabController,
          children: [
            _buildProfileTab(),
            _buildPasswordTab(),
          ],
        ),
      ),
    );
  }
}
