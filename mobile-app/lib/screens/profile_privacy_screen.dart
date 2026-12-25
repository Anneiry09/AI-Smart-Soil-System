import 'dart:async';
import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../models/auth_models.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import '../widgets/app_toast.dart';
import '../widgets/user_avatar_view.dart';
import 'edit_profile_screen.dart';

class ProfilePrivacyScreen extends StatefulWidget {
  final AuthUser user;
  final int ownedDeviceCount;
  final int zoneCount;
  final bool? isAutoRefresh;
  final ValueChanged<bool>? onToggleAutoRefresh;
  final ValueChanged<AuthUser>? onUserUpdated;
  final VoidCallback? onLogout;
  final VoidCallback onAccountDeleted;
  final Future<Map<String, dynamic>> Function()? onExportData;
  final Future<OtpChallengeResponse> Function()? onRequestDeleteOtp;
  final Future<Map<String, dynamic>> Function({
    required String confirmationText,
    String? password,
    String? otpCode,
    required bool keepAnonymizedSoilData,
  })? onDeleteAccount;

  const ProfilePrivacyScreen({
    super.key,
    required this.user,
    this.ownedDeviceCount = 0,
    this.zoneCount = 0,
    this.isAutoRefresh,
    this.onToggleAutoRefresh,
    this.onUserUpdated,
    this.onLogout,
    required this.onAccountDeleted,
    this.onExportData,
    this.onRequestDeleteOtp,
    this.onDeleteAccount,
  });

  @override
  State<ProfilePrivacyScreen> createState() => _ProfilePrivacyScreenState();
}

class _ProfilePrivacyScreenState extends State<ProfilePrivacyScreen> {
  final TextEditingController _passwordCtrl = TextEditingController();
  final TextEditingController _otpCtrl = TextEditingController();
  final TextEditingController _confirmCtrl = TextEditingController();

  bool _keepAnonymizedSoilData = false;
  bool _obscurePassword = true;
  bool _isExporting = false;
  bool _isSendingOtp = false;
  bool _isDeleting = false;
  late AuthUser _user;
  late bool _autoRefreshLocal;
  int _otpCooldownSeconds = 0;
  String? _otpNotice;
  Timer? _otpCooldownTimer;

  @override
  void initState() {
    super.initState();
    _user = widget.user;
    _autoRefreshLocal = widget.isAutoRefresh ?? true;
  }

  @override
  void didUpdateWidget(covariant ProfilePrivacyScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.user != widget.user) {
      _user = widget.user;
    }
  }

  bool get _canSubmitDelete {
    final confirmOk =
        _confirmCtrl.text.trim().toUpperCase() == 'XOA TAI KHOAN';
    if (!confirmOk) return false;
    if (_user.hasPassword) {
      return _passwordCtrl.text.isNotEmpty;
    }
    return RegExp(r'^\d{6}$').hasMatch(_otpCtrl.text.trim());
  }

  Future<void> _openEditProfileScreen() async {
    await Navigator.of(context).push(
      MaterialPageRoute<void>(
        builder: (_) => EditProfileScreen(
          user: _user,
          onUserUpdated: (updated) {
            if (!mounted) return;
            setState(() => _user = updated);
            widget.onUserUpdated?.call(updated);
          },
        ),
      ),
    );
  }

  @override
  void dispose() {
    _otpCooldownTimer?.cancel();
    _otpCooldownTimer = null;
    _passwordCtrl.dispose();
    _otpCtrl.dispose();
    _confirmCtrl.dispose();
    super.dispose();
  }

  String _roleLabelVi(String role) {
    switch (role.toUpperCase()) {
      case 'SUPER_ADMIN':
        return 'Siêu quản trị';
      case 'ADMIN':
        return 'Quản trị';
      case 'TECHNICIAN':
        return 'Kỹ thuật viên';
      default:
        return 'Người dùng';
    }
  }

  StatusTone _roleTone(String role) {
    switch (role.toUpperCase()) {
      case 'SUPER_ADMIN':
      case 'ADMIN':
        return StatusTone.info;
      case 'TECHNICIAN':
        return StatusTone.warning;
      default:
        return StatusTone.optimal;
    }
  }

  void _startOtpCooldown(int seconds) {
    _otpCooldownTimer?.cancel();
    final initial = seconds > 0 ? seconds : 60;
    setState(() => _otpCooldownSeconds = initial);
    _otpCooldownTimer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (!mounted) {
        timer.cancel();
        return;
      }
      if (_otpCooldownSeconds <= 1) {
        timer.cancel();
        _otpCooldownTimer = null;
        setState(() => _otpCooldownSeconds = 0);
      } else {
        setState(() => _otpCooldownSeconds--);
      }
    });
  }

  Future<void> _handleExportData() async {
    if (_isExporting) return;
    setState(() => _isExporting = true);
    try {
      final exportFn = widget.onExportData ?? ApiService.exportPersonalData;
      final data = await exportFn();
      final prettyJson = const JsonEncoder.withIndent('  ').convert(data);
      await Clipboard.setData(ClipboardData(text: prettyJson));
      if (!mounted) return;
      AppToast.show(
        context,
        'Đã xuất và sao chép dữ liệu cá nhân (JSON) vào bộ nhớ tạm.',
        tone: AppToastTone.success,
      );
      await _showExportPreviewDialog(data, prettyJson);
    } catch (e) {
      if (!mounted) return;
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    } finally {
      if (mounted) setState(() => _isExporting = false);
    }
  }

  Future<void> _showExportPreviewDialog(
    Map<String, dynamic> data,
    String prettyJson,
  ) async {
    final farmsCount = data['farms'] is List ? (data['farms'] as List).length : 0;
    final devicesCount =
        data['devices'] is List ? (data['devices'] as List).length : 0;
    final telemetryCount = data['telemetry_records'] is List
        ? (data['telemetry_records'] as List).length
        : 0;
    final previewText = prettyJson.length > 1800
        ? '${prettyJson.substring(0, 1800)}\n... (đã sao chép đầy đủ ${prettyJson.length} ký tự)'
        : prettyJson;

    await showDialog<void>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: const Text('Bản sao dữ liệu cá nhân (JSON)'),
        content: SizedBox(
          width: double.maxFinite,
          child: SingleChildScrollView(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  'Tóm tắt: $farmsCount khu vườn • $devicesCount thiết bị • $telemetryCount bản ghi đo.',
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AppColors.inkPrimary,
                  ),
                ),
                const SizedBox(height: 10),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(10),
                  decoration: BoxDecoration(
                    color: AppColors.subtle,
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: AppColors.border),
                  ),
                  child: SelectableText(
                    previewText,
                    style: const TextStyle(
                      fontFamily: 'monospace',
                      fontSize: 11.5,
                      color: AppColors.inkPrimary,
                      height: 1.35,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ),
        actions: [
          TextButton.icon(
            onPressed: () async {
              await Clipboard.setData(ClipboardData(text: prettyJson));
              if (!mounted) return;
              AppToast.show(
                context,
                'Đã sao chép lại JSON dữ liệu cá nhân.',
                tone: AppToastTone.success,
              );
            },
            icon: const Icon(Icons.copy_rounded, size: 16),
            label: const Text('Sao chép lại'),
          ),
          ElevatedButton(
            onPressed: () => Navigator.of(ctx).pop(),
            child: const Text('Đóng'),
          ),
        ],
      ),
    );
  }

  Future<void> _handleRequestDeleteOtp() async {
    if (_isSendingOtp || _otpCooldownSeconds > 0) return;
    setState(() => _isSendingOtp = true);
    try {
      final reqFn =
          widget.onRequestDeleteOtp ?? ApiService.requestDeleteAccountOtp;
      final res = await reqFn();
      if (!mounted) return;
      final notice = res.message.trim().isNotEmpty
          ? res.message.trim()
          : 'Đã gửi mã OTP 6 chữ số tới ${res.maskedDestination.isNotEmpty ? res.maskedDestination : widget.user.email}.';
      setState(() => _otpNotice = notice);
      _startOtpCooldown(res.resendAfterSeconds);
      AppToast.show(context, notice, tone: AppToastTone.success);
    } catch (e) {
      if (!mounted) return;
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    } finally {
      if (mounted) setState(() => _isSendingOtp = false);
    }
  }

  Future<void> _handleDeleteAccount() async {
    if (!_canSubmitDelete || _isDeleting) return;
    setState(() => _isDeleting = true);
    try {
      final deleteFn = widget.onDeleteAccount ?? ApiService.deleteOwnAccount;
      await deleteFn(
        confirmationText: _confirmCtrl.text.trim(),
        password: widget.user.hasPassword ? _passwordCtrl.text : null,
        otpCode: widget.user.hasPassword ? null : _otpCtrl.text.trim(),
        keepAnonymizedSoilData: _keepAnonymizedSoilData,
      );
      if (!mounted) return;
      AppToast.show(
        context,
        'Tài khoản và dữ liệu cá nhân đã được xóa vĩnh viễn.',
        tone: AppToastTone.success,
      );
      final nav = Navigator.of(context);
      if (nav.canPop()) {
        nav.pop();
      } else if (mounted) {
        setState(() => _isDeleting = false);
      }
      widget.onAccountDeleted();
    } catch (e) {
      if (!mounted) return;
      setState(() => _isDeleting = false);
      AppToast.show(
        context,
        ApiService.friendlyErrorMessage(e),
        tone: AppToastTone.error,
      );
    }
  }

  Widget _buildInfoRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 6),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          SizedBox(
            width: 118,
            child: Text(
              label,
              style: const TextStyle(
                fontSize: 13,
                color: AppColors.inkSecondary,
                fontWeight: FontWeight.w500,
              ),
            ),
          ),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              value,
              style: const TextStyle(
                fontSize: 13.5,
                color: AppColors.inkPrimary,
                fontWeight: FontWeight.w600,
              ),
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final user = _user;
    final displayName =
        user.fullName.trim().isNotEmpty ? user.fullName.trim() : 'Chưa cập nhật';
    final displayPhone = (user.phone != null && user.phone!.trim().isNotEmpty)
        ? user.phone!.trim()
        : 'Chưa cập nhật';
    final roleLabel = _roleLabelVi(user.role);
    final googleStatus = user.hasPassword
        ? 'Đăng nhập mật khẩu (hỗ trợ Google)'
        : 'Đã liên kết Google (không dùng mật khẩu)';

    return Scaffold(
      backgroundColor: AppColors.canvas,
      appBar: PreferredSize(
        preferredSize: const Size.fromHeight(60),
        child: Container(
          decoration: const BoxDecoration(
            color: AppColors.surface,
            border: Border(bottom: BorderSide(color: AppColors.border)),
          ),
          child: AppBar(
            title: const Text(
              'Cài đặt & Hồ sơ',
              style: TextStyle(
                fontSize: 17,
                fontWeight: FontWeight.w700,
                color: AppColors.inkPrimary,
              ),
            ),
          ),
        ),
      ),
      body: SafeArea(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(16),
          child: Center(
            child: ConstrainedBox(
              constraints: const BoxConstraints(maxWidth: 640),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  // Card 1: Hồ sơ người dùng (chạm để mở bảng chỉnh sửa hồ sơ, avatar & mật khẩu)
                  SurfaceCard(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        InkWell(
                          key: const Key('profile-card-edit-trigger'),
                          borderRadius: BorderRadius.circular(12),
                          onTap: _openEditProfileScreen,
                          child: Padding(
                            padding: const EdgeInsets.symmetric(vertical: 4),
                            child: Row(
                              children: [
                                UserAvatarView(
                                  fullName: displayName,
                                  avatarData: user.avatarData,
                                  size: 54,
                                ),
                                const SizedBox(width: 12),
                                Expanded(
                                  child: Column(
                                    crossAxisAlignment: CrossAxisAlignment.start,
                                    children: [
                                      Wrap(
                                        spacing: 8,
                                        runSpacing: 4,
                                        crossAxisAlignment:
                                            WrapCrossAlignment.center,
                                        children: [
                                          Text(
                                            displayName,
                                            style: const TextStyle(
                                              fontSize: 16,
                                              fontWeight: FontWeight.w800,
                                              color: AppColors.inkPrimary,
                                            ),
                                          ),
                                          StatusPill(
                                            label: roleLabel,
                                            tone: _roleTone(user.role),
                                          ),
                                        ],
                                      ),
                                      const SizedBox(height: 4),
                                      Text(
                                        '${widget.ownedDeviceCount} máy đo đang kết nối · ${widget.zoneCount} lô vườn',
                                        style: const TextStyle(
                                          fontSize: 12.5,
                                          color: AppColors.inkSecondary,
                                        ),
                                      ),
                                      const SizedBox(height: 3),
                                      const Text(
                                        'Chỉnh sửa hồ sơ, ảnh đại diện & mật khẩu',
                                        style: TextStyle(
                                          fontSize: 12,
                                          fontWeight: FontWeight.w600,
                                          color: AppColors.botanical,
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                const Icon(
                                  Icons.chevron_right_rounded,
                                  color: AppColors.inkMuted,
                                  size: 22,
                                ),
                              ],
                            ),
                          ),
                        ),
                        const SizedBox(height: 10),
                        const Divider(),
                        const SizedBox(height: 8),
                        _buildInfoRow('Email', user.email),
                        _buildInfoRow('Số điện thoại', displayPhone),
                        _buildInfoRow('Vai trò', roleLabel),
                        _buildInfoRow('Liên kết Google', googleStatus),
                        _buildInfoRow(
                          'Thiết bị đang gắn',
                          '${widget.ownedDeviceCount} máy đo',
                        ),
                        const SizedBox(height: 10),
                        Wrap(
                          spacing: 8,
                          runSpacing: 8,
                          children: [
                            StatusPill(
                              label: user.emailVerified
                                  ? 'Email đã xác thực'
                                  : 'Email chưa xác thực',
                              tone: user.emailVerified
                                  ? StatusTone.optimal
                                  : StatusTone.warning,
                              showDot: true,
                            ),
                            StatusPill(
                              label: user.phoneVerified
                                  ? 'SĐT đã xác thực'
                                  : 'SĐT chưa xác thực',
                              tone: user.phoneVerified
                                  ? StatusTone.optimal
                                  : StatusTone.neutral,
                              showDot: true,
                            ),
                          ],
                        ),
                      ],
                    ),
                  ),

                  const SizedBox(height: 16),

                  // Card 2: Quyền dữ liệu cá nhân (Nghị định 13/2023/NĐ-CP)
                  SurfaceCard(
                    accentBorderLeft: AppColors.water,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Row(
                          children: [
                            Icon(
                              Icons.verified_user_outlined,
                              color: AppColors.water,
                              size: 20,
                            ),
                            SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                'Quyền dữ liệu cá nhân (Nghị định 13/2023/NĐ-CP)',
                                style: TextStyle(
                                  fontSize: 15,
                                  fontWeight: FontWeight.w700,
                                  color: AppColors.inkPrimary,
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 10),
                        const Text(
                          'Smart Soil tôn trọng quyền bảo vệ dữ liệu cá nhân của bạn theo Nghị định 13/2023/NĐ-CP. Bạn có thể xuất bản sao toàn bộ dữ liệu hồ sơ, khu vườn, thiết bị và lịch sử đo dưới dạng JSON hoặc yêu cầu xóa vĩnh viễn tài khoản bất cứ lúc nào.',
                          style: TextStyle(
                            fontSize: 13,
                            color: AppColors.inkSecondary,
                            height: 1.45,
                          ),
                        ),
                        const SizedBox(height: 14),
                        SizedBox(
                          width: double.infinity,
                          child: OutlinedButton.icon(
                            key: const Key('profile-export-data-btn'),
                            onPressed: _isExporting ? null : _handleExportData,
                            icon: _isExporting
                                ? const SizedBox(
                                    width: 16,
                                    height: 16,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: AppColors.botanical,
                                    ),
                                  )
                                : const Icon(Icons.download_rounded, size: 18),
                            label: Text(
                              _isExporting
                                  ? 'Đang xuất dữ liệu cá nhân...'
                                  : 'Xuất & sao chép dữ liệu cá nhân (JSON)',
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),

                  const SizedBox(height: 16),

                  // Card 3: Vùng nguy hiểm — Xóa tài khoản vĩnh viễn
                  SurfaceCard(
                    accentBorderLeft: AppColors.dangerDot,
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Row(
                          children: [
                            Icon(
                              Icons.warning_amber_rounded,
                              color: AppColors.dangerDot,
                              size: 21,
                            ),
                            SizedBox(width: 8),
                            Expanded(
                              child: Text(
                                'Vùng nguy hiểm: Xóa tài khoản vĩnh viễn',
                                style: TextStyle(
                                  fontSize: 15.5,
                                  fontWeight: FontWeight.w700,
                                  color: AppColors.dangerInk,
                                ),
                              ),
                            ),
                          ],
                        ),
                        const SizedBox(height: 12),
                        Container(
                          width: double.infinity,
                          padding: const EdgeInsets.all(12),
                          decoration: BoxDecoration(
                            color: AppColors.dangerBg,
                            borderRadius: BorderRadius.circular(12),
                            border: Border.all(color: AppColors.dangerBorder),
                          ),
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              const Text(
                                'Khi xác nhận xóa tài khoản, hệ thống sẽ thực hiện ngay:',
                                style: TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w700,
                                  color: AppColors.dangerInk,
                                ),
                              ),
                              const SizedBox(height: 6),
                              const Text(
                                '• Xóa sạch toàn bộ thông tin định danh cá nhân (họ tên, email, SĐT, liên kết Google).',
                                style: TextStyle(
                                  fontSize: 12.5,
                                  color: AppColors.dangerInk,
                                  height: 1.4,
                                ),
                              ),
                              const SizedBox(height: 3),
                              const Text(
                                '• Xóa toàn bộ khu vườn, lô canh tác và dữ liệu gắn với tài khoản.',
                                style: TextStyle(
                                  fontSize: 12.5,
                                  color: AppColors.dangerInk,
                                  height: 1.4,
                                ),
                              ),
                              const SizedBox(height: 3),
                              Text(
                                '• Tự động gỡ kết nối ${widget.ownedDeviceCount} máy đo ESP32 về kho thiết bị.',
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  color: AppColors.dangerInk,
                                  height: 1.4,
                                ),
                              ),
                              const SizedBox(height: 3),
                              const Text(
                                '• Thu hồi toàn bộ phiên đăng nhập trên mọi thiết bị. Hành động này không thể hoàn tác.',
                                style: TextStyle(
                                  fontSize: 12.5,
                                  fontWeight: FontWeight.w600,
                                  color: AppColors.dangerInk,
                                  height: 1.4,
                                ),
                              ),
                            ],
                          ),
                        ),
                        const SizedBox(height: 10),
                        CheckboxListTile(
                          key: const Key('delete-keep-anonymized-checkbox'),
                          value: _keepAnonymizedSoilData,
                          onChanged: _isDeleting
                              ? null
                              : (val) {
                                  setState(
                                    () =>
                                        _keepAnonymizedSoilData = val == true,
                                  );
                                },
                          controlAffinity: ListTileControlAffinity.leading,
                          contentPadding: EdgeInsets.zero,
                          dense: true,
                          activeColor: AppColors.botanical,
                          title: const Text(
                            'Tự nguyện cho phép ẩn danh 7 chỉ số cảm biến đất (đã xóa sạch tên, vườn và tọa độ GPS) để đóng góp cải thiện AI nông nghiệp.',
                            style: TextStyle(
                              fontSize: 13,
                              color: AppColors.inkPrimary,
                              height: 1.35,
                            ),
                          ),
                        ),
                        const SizedBox(height: 12),
                        if (user.hasPassword) ...[
                          TextField(
                            key: const Key('delete-password-field'),
                            controller: _passwordCtrl,
                            obscureText: _obscurePassword,
                            enabled: !_isDeleting,
                            onChanged: (_) => setState(() {}),
                            decoration: InputDecoration(
                              labelText: 'Mật khẩu hiện tại',
                              prefixIcon: const Icon(
                                Icons.lock_outline_rounded,
                                size: 18,
                              ),
                              suffixIcon: IconButton(
                                tooltip: _obscurePassword
                                    ? 'Hiện mật khẩu'
                                    : 'Ẩn mật khẩu',
                                icon: Icon(
                                  _obscurePassword
                                      ? Icons.visibility_outlined
                                      : Icons.visibility_off_outlined,
                                  size: 18,
                                ),
                                onPressed: () {
                                  setState(
                                    () => _obscurePassword = !_obscurePassword,
                                  );
                                },
                              ),
                            ),
                          ),
                        ] else ...[
                          SizedBox(
                            width: double.infinity,
                            child: OutlinedButton.icon(
                              key: const Key('delete-send-otp-btn'),
                              onPressed: (_isSendingOtp ||
                                      _otpCooldownSeconds > 0 ||
                                      _isDeleting)
                                  ? null
                                  : _handleRequestDeleteOtp,
                              icon: _isSendingOtp
                                  ? const SizedBox(
                                      width: 16,
                                      height: 16,
                                      child: CircularProgressIndicator(
                                        strokeWidth: 2,
                                        color: AppColors.botanical,
                                      ),
                                    )
                                  : const Icon(
                                      Icons.mark_email_read_outlined,
                                      size: 18,
                                    ),
                              label: Text(
                                _isSendingOtp
                                    ? 'Đang gửi mã OTP...'
                                    : (_otpCooldownSeconds > 0
                                        ? 'Gửi lại mã OTP (${_otpCooldownSeconds}s)'
                                        : 'Gửi mã OTP xác nhận tới email'),
                              ),
                            ),
                          ),
                          if (_otpNotice != null) ...[
                            const SizedBox(height: 8),
                            Container(
                              width: double.infinity,
                              padding: const EdgeInsets.symmetric(
                                horizontal: 10,
                                vertical: 8,
                              ),
                              decoration: BoxDecoration(
                                color: AppColors.infoBg,
                                borderRadius: BorderRadius.circular(10),
                                border: Border.all(color: AppColors.infoBorder),
                              ),
                              child: Text(
                                _otpNotice!,
                                style: const TextStyle(
                                  fontSize: 12.5,
                                  color: AppColors.infoInk,
                                ),
                              ),
                            ),
                          ],
                          const SizedBox(height: 10),
                          TextField(
                            key: const Key('delete-otp-field'),
                            controller: _otpCtrl,
                            enabled: !_isDeleting,
                            keyboardType: TextInputType.number,
                            maxLength: 6,
                            inputFormatters: [
                              FilteringTextInputFormatter.digitsOnly,
                            ],
                            onChanged: (_) => setState(() {}),
                            decoration: const InputDecoration(
                              labelText: 'Mã OTP xác nhận (6 chữ số)',
                              hintText: 'Nhập mã 6 chữ số từ email',
                              counterText: '',
                              prefixIcon: Icon(Icons.pin_outlined, size: 18),
                            ),
                          ),
                        ],
                        const SizedBox(height: 12),
                        TextField(
                          key: const Key('delete-confirmation-field'),
                          controller: _confirmCtrl,
                          enabled: !_isDeleting,
                          textCapitalization: TextCapitalization.characters,
                          onChanged: (_) => setState(() {}),
                          decoration: const InputDecoration(
                            labelText: 'Nhập XOA TAI KHOAN để xác nhận',
                            hintText: 'XOA TAI KHOAN',
                            prefixIcon: Icon(Icons.edit_note_rounded, size: 18),
                          ),
                        ),
                        const SizedBox(height: 16),
                        SizedBox(
                          width: double.infinity,
                          child: ElevatedButton.icon(
                            key: const Key('delete-account-submit-btn'),
                            style: ElevatedButton.styleFrom(
                              backgroundColor: AppColors.dangerDot,
                              foregroundColor: Colors.white,
                              disabledBackgroundColor: AppColors.dangerBorder,
                              disabledForegroundColor:
                                  Colors.white.withValues(alpha: 0.85),
                            ),
                            onPressed: (_canSubmitDelete && !_isDeleting)
                                ? _handleDeleteAccount
                                : null,
                            icon: _isDeleting
                                ? const SizedBox(
                                    width: 16,
                                    height: 16,
                                    child: CircularProgressIndicator(
                                      strokeWidth: 2,
                                      color: Colors.white,
                                    ),
                                  )
                                : const Icon(
                                    Icons.delete_forever_rounded,
                                    size: 19,
                                  ),
                            label: Text(
                              _isDeleting
                                  ? 'Đang xóa tài khoản...'
                                  : 'Xóa vĩnh viễn tài khoản',
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                  if (widget.onToggleAutoRefresh != null) ...[
                    const SizedBox(height: 16),
                    SurfaceCard(
                      padding: const EdgeInsets.symmetric(
                        horizontal: 14,
                        vertical: 8,
                      ),
                      child: SwitchListTile.adaptive(
                        key: const Key('settings-auto-refresh-switch'),
                        contentPadding: EdgeInsets.zero,
                        activeTrackColor: AppColors.botanical,
                        title: const Text(
                          'Tự cập nhật dữ liệu',
                          style: TextStyle(
                            fontSize: 14.5,
                            fontWeight: FontWeight.w700,
                            color: AppColors.inkPrimary,
                          ),
                        ),
                        subtitle: const Text(
                          'Tự động làm mới chỉ số đất định kỳ khi mở ứng dụng',
                          style: TextStyle(
                            fontSize: 12.5,
                            color: AppColors.inkSecondary,
                          ),
                        ),
                        value: _autoRefreshLocal,
                        onChanged: (val) {
                          setState(() => _autoRefreshLocal = val);
                          widget.onToggleAutoRefresh?.call(val);
                        },
                      ),
                    ),
                  ],
                  if (widget.onLogout != null) ...[
                    const SizedBox(height: 16),
                    OutlinedButton.icon(
                      key: const Key('settings-logout-btn'),
                      style: OutlinedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        foregroundColor: AppColors.dangerInk,
                        side: const BorderSide(color: AppColors.dangerBorder),
                        backgroundColor: AppColors.surface,
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                        ),
                      ),
                      onPressed: () {
                        Navigator.of(context).pop();
                        widget.onLogout?.call();
                      },
                      icon: const Icon(Icons.logout_rounded, size: 19),
                      label: const Text(
                        'Đăng xuất',
                        style: TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ],
                  const SizedBox(height: 20),
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
