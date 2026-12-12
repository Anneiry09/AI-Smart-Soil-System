import 'dart:convert';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import '../models/wifi_management.dart';
import '../theme/app_theme.dart';
import '../utils/qr_matrix.dart';

class WifiControlCard extends StatefulWidget {
  final WifiOverview? overview;
  final bool isBusy;
  final Future<bool> Function(
    String action,
    String ssid,
    String? password,
    bool confirmDisconnect,
  ) onWifiCommand;

  const WifiControlCard({
    super.key,
    required this.overview,
    required this.isBusy,
    required this.onWifiCommand,
  });

  @override
  State<WifiControlCard> createState() => _WifiControlCardState();
}

class _WifiControlCardState extends State<WifiControlCard> {
  static const MethodChannel _wifiSettingsChannel =
      MethodChannel('com.smartsoil.app/wifi_settings');

  final TextEditingController _ssidController = TextEditingController();
  final TextEditingController _passwordController = TextEditingController();
  bool _obscurePassword = true;

  @override
  void dispose() {
    _ssidController.dispose();
    _passwordController.dispose();
    super.dispose();
  }

  StatusTone _rssiTone(int? rssi) {
    if (rssi == null) return StatusTone.neutral;
    if (rssi >= -65) return StatusTone.optimal;
    if (rssi >= -78) return StatusTone.warning;
    return StatusTone.danger;
  }

  StatusTone _commandTone(String status) {
    switch (status) {
      case 'succeeded':
        return StatusTone.optimal;
      case 'failed':
        return StatusTone.danger;
      case 'expired':
        return StatusTone.warning;
      default:
        return StatusTone.info;
    }
  }

  Future<void> _submitForm(String action) async {
    final messenger = ScaffoldMessenger.of(context);
    final ssid = _ssidController.text.trim();
    final password = _passwordController.text;

    if (ssid.isEmpty) {
      messenger.showSnackBar(
        const SnackBar(
          content: Text('Vui lòng nhập tên mạng Wi-Fi 2.4 GHz (SSID).'),
          backgroundColor: AppColors.warningDot,
        ),
      );
      return;
    }
    if (utf8.encode(ssid).length > 32) {
      messenger.showSnackBar(
        const SnackBar(
          content: Text('Tên Wi-Fi (SSID) tối đa 32 byte UTF-8.'),
          backgroundColor: AppColors.warningDot,
        ),
      );
      return;
    }
    if (password.isNotEmpty && (password.length < 8 || password.length > 63)) {
      messenger.showSnackBar(
        const SnackBar(
          content: Text('Mật khẩu Wi-Fi để trống (mạng mở) hoặc dài 8–63 ký tự.'),
          backgroundColor: AppColors.warningDot,
        ),
      );
      return;
    }

    final ok = await widget.onWifiCommand(action, ssid, password, false);
    if (ok && mounted) {
      _passwordController.clear();
    }
  }

  Future<void> _confirmForget(WifiSavedNetwork net, bool isSoleConnected) async {
    final apSsid = widget.overview?.wifiStatus?.apSsid ?? 'SmartSoil-Setup-XXXX';
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(
          isSoleConnected
              ? 'Xóa mạng duy nhất đang kết nối?'
              : 'Quên mạng "${net.ssid}"?',
        ),
        content: Text(
          isSoleConnected
              ? '"${net.ssid}" là mạng Wi-Fi duy nhất ESP32 đang kết nối. '
                  'Xóa sẽ ngắt kết nối và đưa thiết bị về Captive Portal ($apSsid). '
                  'Bạn chắc chắn muốn tiếp tục?'
              : 'Mạng "${net.ssid}" sẽ bị xóa khỏi bộ nhớ NVS của ESP32.',
        ),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Hủy'),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: AppColors.dangerDot,
              foregroundColor: Colors.white,
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(isSoleConnected ? 'Xác nhận xóa' : 'Quên mạng'),
          ),
        ],
      ),
    );
    if (confirmed != true || !mounted) return;
    await widget.onWifiCommand('forget', net.ssid, null, isSoleConnected);
  }

  Future<void> _openWifiSettings() async {
    final messenger = ScaffoldMessenger.of(context);
    try {
      await _wifiSettingsChannel.invokeMethod<void>('openWifiSettings');
    } on MissingPluginException {
      if (mounted) {
        messenger.showSnackBar(
          const SnackBar(
            content: Text(
              'Nền tảng này không hỗ trợ mở nhanh Cài đặt Wi-Fi — hãy mở Cài đặt Wi-Fi thủ công.',
            ),
          ),
        );
      }
    } on PlatformException catch (e) {
      if (mounted) {
        messenger.showSnackBar(
          SnackBar(
            content: Text(
              e.message ?? 'Không mở được Cài đặt Wi-Fi — hãy mở thủ công trên thiết bị.',
            ),
          ),
        );
      }
    }
  }

  void _showOfflineQrSheet() {
    final initialAp =
        widget.overview?.wifiStatus?.apSsid ?? 'SmartSoil-Setup-0000';
    final apSsidCtrl = TextEditingController(text: initialAp);
    final apPassCtrl = TextEditingController(text: 'SmartSoil2026');

    showModalBottomSheet<void>(
      context: context,
      isScrollControlled: true,
      backgroundColor: AppColors.surface,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
      ),
      builder: (ctx) {
        return StatefulBuilder(
          builder: (sheetCtx, setSheetState) {
            final apSsid = apSsidCtrl.text.trim().isEmpty
                ? 'SmartSoil-Setup-0000'
                : apSsidCtrl.text.trim();
            final apPass = apPassCtrl.text;
            final qrPayload = buildWifiQrString(apSsid, apPass);

            return Padding(
              padding: EdgeInsets.fromLTRB(
                20,
                14,
                20,
                MediaQuery.of(sheetCtx).viewInsets.bottom + 20,
              ),
              child: SingleChildScrollView(
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.stretch,
                  children: [
                    Center(
                      child: Container(
                        width: 40,
                        height: 4,
                        decoration: BoxDecoration(
                          color: AppColors.borderStrong,
                          borderRadius: BorderRadius.circular(999),
                        ),
                      ),
                    ),
                    const SizedBox(height: 14),
                    const Text(
                      'Cài đặt Wi-Fi khi ESP32 ngoại tuyến',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    const SizedBox(height: 10),
                    _stepItem(
                      '1',
                      'Giữ nút BOOT trên mạch ESP32 trong 3 giây để bật AP cấu hình (giữ 10 giây để xóa sạch Wi-Fi cũ).',
                    ),
                    const SizedBox(height: 6),
                    _stepItem(
                      '2',
                      'Quét mã QR hoặc kết nối AP bên dưới. Khi điện thoại báo "Không có Internet", chọn "Giữ kết nối Wi-Fi này".',
                    ),
                    const SizedBox(height: 6),
                    _stepItem(
                      '3',
                      'Mở trình duyệt tới http://192.168.4.1 để chọn Wi-Fi 2.4 GHz mới (AP tự tắt sau 3 phút không thao tác).',
                    ),
                    const SizedBox(height: 14),
                    Center(
                      child: QrCodeView(data: qrPayload, size: 188),
                    ),
                    const SizedBox(height: 12),
                    TextField(
                      controller: apSsidCtrl,
                      maxLength: 32,
                      decoration: const InputDecoration(
                        labelText: 'Tên AP của ESP32',
                        hintText: 'SmartSoil-Setup-XXXX',
                        counterText: '',
                      ),
                      onChanged: (_) => setSheetState(() {}),
                    ),
                    const SizedBox(height: 10),
                    TextField(
                      controller: apPassCtrl,
                      maxLength: 63,
                      decoration: const InputDecoration(
                        labelText: 'Mật khẩu AP cấu hình',
                        counterText: '',
                      ),
                      onChanged: (_) => setSheetState(() {}),
                    ),
                    const SizedBox(height: 12),
                    Row(
                      children: [
                        Expanded(
                          child: OutlinedButton.icon(
                            onPressed: () async {
                              final messenger = ScaffoldMessenger.of(context);
                              await Clipboard.setData(
                                ClipboardData(text: apPassCtrl.text),
                              );
                              if (mounted) {
                                messenger.showSnackBar(
                                  const SnackBar(
                                    content: Text('Đã sao chép mật khẩu AP'),
                                    duration: Duration(seconds: 2),
                                  ),
                                );
                              }
                            },
                            icon: const Icon(Icons.copy_rounded, size: 17),
                            label: const Text('Sao chép MK'),
                          ),
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: ElevatedButton.icon(
                            onPressed: _openWifiSettings,
                            icon: const Icon(Icons.wifi_rounded, size: 17),
                            label: const Text('Mở Cài đặt Wi-Fi'),
                          ),
                        ),
                      ],
                    ),
                  ],
                ),
              ),
            );
          },
        );
      },
    ).whenComplete(() {
      apSsidCtrl.dispose();
      apPassCtrl.dispose();
    });
  }

  Widget _stepItem(String numLabel, String text) {
    return Row(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Container(
          width: 22,
          height: 22,
          alignment: Alignment.center,
          decoration: BoxDecoration(
            color: AppColors.optimalBg,
            borderRadius: BorderRadius.circular(999),
            border: Border.all(color: AppColors.optimalBorder),
          ),
          child: Text(
            numLabel,
            style: const TextStyle(
              fontSize: 11.5,
              fontWeight: FontWeight.w700,
              color: AppColors.optimalInk,
            ),
          ),
        ),
        const SizedBox(width: 8),
        Expanded(
          child: Text(
            text,
            style: const TextStyle(
              fontSize: 12.5,
              color: AppColors.inkSecondary,
              height: 1.4,
            ),
          ),
        ),
      ],
    );
  }

  @override
  Widget build(BuildContext context) {
    final status = widget.overview?.wifiStatus;
    final saved = status?.savedNetworks ?? const <WifiSavedNetwork>[];
    final latestCmd = widget.overview?.activeCommand ??
        (widget.overview != null && widget.overview!.recentCommands.isNotEmpty
            ? widget.overview!.recentCommands.first
            : null);

    final connectedSsid = status?.connectedSsid;
    final subtitleText = connectedSsid != null && connectedSsid.isNotEmpty
        ? 'Đang kết nối: $connectedSsid${status?.rssi != null ? " (${status!.rssi} dBm)" : ""}'
        : 'Mở để đổi Wi-Fi từ xa hoặc cài đặt ngoại tuyến qua QR';

    return SurfaceCard(
      padding: EdgeInsets.zero,
      child: Theme(
        data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          initiallyExpanded: false,
          tilePadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          leading: const Icon(
            Icons.wifi_tethering_rounded,
            color: AppColors.water,
            size: 20,
          ),
          title: const Text(
            'Quản lý Wi-Fi ESP32',
            style: TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          subtitle: Text(
            subtitleText,
            maxLines: 2,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
          ),
          children: [
            Wrap(
              spacing: 8,
              runSpacing: 6,
              children: [
                StatusPill(
                  label: connectedSsid != null && connectedSsid.isNotEmpty
                      ? 'Wi-Fi: $connectedSsid'
                      : 'Chưa đồng bộ Wi-Fi',
                  tone: connectedSsid != null && connectedSsid.isNotEmpty
                      ? StatusTone.optimal
                      : StatusTone.neutral,
                  showDot: true,
                ),
                if (status?.rssi != null)
                  StatusPill(
                    label: '${status!.rssi} dBm',
                    tone: _rssiTone(status.rssi),
                  ),
                if (status?.apSsid != null && status!.apSsid!.isNotEmpty)
                  StatusPill(
                    label: 'AP: ${status.apSsid}',
                    tone: StatusTone.info,
                  ),
              ],
            ),
            if (latestCmd != null) ...[
              const SizedBox(height: 12),
              Builder(
                builder: (_) {
                  final palette = StatusPalette.of(_commandTone(latestCmd.status));
                  final errText =
                      (latestCmd.status == 'failed' || latestCmd.status == 'expired')
                          ? latestCmd.friendlyErrorVi
                          : '';
                  return Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: palette.bg,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: palette.border),
                    ),
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          '${latestCmd.actionLabelVi} "${latestCmd.ssid}" • ${latestCmd.statusLabelVi}',
                          style: TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w700,
                            color: palette.ink,
                          ),
                        ),
                        if (errText.isNotEmpty) ...[
                          const SizedBox(height: 4),
                          Text(
                            errText,
                            style: TextStyle(fontSize: 12, color: palette.ink),
                          ),
                        ],
                      ],
                    ),
                  );
                },
              ),
            ],
            const SizedBox(height: 12),
            TextField(
              controller: _ssidController,
              maxLength: 32,
              decoration: const InputDecoration(
                labelText: 'Tên Wi-Fi 2.4 GHz (SSID)',
                hintText: 'Ví dụ: VuonSauRieng_2.4G',
                counterText: '',
              ),
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _passwordController,
              obscureText: _obscurePassword,
              maxLength: 63,
              decoration: InputDecoration(
                labelText: 'Mật khẩu Wi-Fi',
                hintText: 'Để trống nếu mạng mở, hoặc 8–63 ký tự',
                counterText: '',
                suffixIcon: IconButton(
                  tooltip: _obscurePassword ? 'Hiện mật khẩu' : 'Ẩn mật khẩu',
                  icon: Icon(
                    _obscurePassword
                        ? Icons.visibility_outlined
                        : Icons.visibility_off_outlined,
                    size: 19,
                  ),
                  onPressed: () =>
                      setState(() => _obscurePassword = !_obscurePassword),
                ),
              ),
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton.icon(
                    onPressed: widget.isBusy ? null : () => _submitForm('add'),
                    icon: const Icon(Icons.bookmark_add_outlined, size: 17),
                    label: const Text('Thêm sẵn'),
                  ),
                ),
                const SizedBox(width: 8),
                Expanded(
                  child: ElevatedButton.icon(
                    onPressed: widget.isBusy ? null : () => _submitForm('switch'),
                    icon: const Icon(Icons.swap_horiz_rounded, size: 17),
                    label: const Text('Đổi ngay'),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 12),
            const Align(
              alignment: Alignment.centerLeft,
              child: Text(
                'Mạng đã lưu trên ESP32 (NVS)',
                style: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: AppColors.inkPrimary,
                ),
              ),
            ),
            const SizedBox(height: 6),
            if (saved.isEmpty)
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppColors.canvas,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.border),
                ),
                child: const Text(
                  'Chưa có danh sách mạng đã đồng bộ từ ESP32.',
                  style: TextStyle(fontSize: 12, color: AppColors.inkSecondary),
                ),
              )
            else
              Column(
                children: saved.map((net) {
                  final isConn = net.isConnected ||
                      (connectedSsid != null && net.ssid == connectedSsid);
                  final isSole = isConn && saved.length <= 1;
                  return Container(
                    margin: const EdgeInsets.only(bottom: 6),
                    padding: const EdgeInsets.symmetric(
                      horizontal: 10,
                      vertical: 8,
                    ),
                    decoration: BoxDecoration(
                      color: AppColors.canvas,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: AppColors.border),
                    ),
                    child: Row(
                      children: [
                        Icon(
                          isConn ? Icons.wifi_rounded : Icons.wifi_outlined,
                          size: 18,
                          color: isConn
                              ? AppColors.botanical
                              : AppColors.inkSecondary,
                        ),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                net.ssid,
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                                style: const TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w600,
                                  color: AppColors.inkPrimary,
                                ),
                              ),
                              Text(
                                '${isConn ? "Đang kết nối" : "Đã lưu"}'
                                '${net.rssi != null ? " • ${net.rssi} dBm" : ""}',
                                style: const TextStyle(
                                  fontSize: 11.5,
                                  color: AppColors.inkSecondary,
                                ),
                              ),
                            ],
                          ),
                        ),
                        TextButton(
                          onPressed: widget.isBusy
                              ? null
                              : () => _confirmForget(net, isSole),
                          style: TextButton.styleFrom(
                            foregroundColor: AppColors.dangerInk,
                            padding: const EdgeInsets.symmetric(horizontal: 10),
                            minimumSize: const Size(0, 34),
                          ),
                          child: const Text('Quên'),
                        ),
                      ],
                    ),
                  );
                }).toList(),
              ),
            const SizedBox(height: 10),
            SizedBox(
              width: double.infinity,
              child: OutlinedButton.icon(
                onPressed: _showOfflineQrSheet,
                icon: const Icon(Icons.qr_code_2_rounded, size: 18),
                label: const Text('Cài đặt Wi-Fi khi ESP32 ngoại tuyến (QR)'),
              ),
            ),
          ],
        ),
      ),
    );
  }
}
