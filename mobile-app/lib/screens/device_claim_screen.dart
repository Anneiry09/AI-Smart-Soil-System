import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import '../models/auth_models.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import '../utils/claim_qr_parser.dart';
import '../widgets/app_toast.dart';

class DeviceClaimScreen extends StatefulWidget {
  final bool enableCameraScanner;

  const DeviceClaimScreen({
    super.key,
    this.enableCameraScanner = true,
  });

  @override
  State<DeviceClaimScreen> createState() => _DeviceClaimScreenState();
}

class _DeviceClaimScreenState extends State<DeviceClaimScreen> {
  final TextEditingController _codeCtrl = TextEditingController();
  MobileScannerController? _scannerController;
  bool _isSubmitting = false;
  bool _scannerPaused = false;
  bool _torchOn = false;
  String? _errorText;

  bool get _canUseCamera {
    if (!widget.enableCameraScanner || kIsWeb) return false;
    return defaultTargetPlatform == TargetPlatform.android ||
        defaultTargetPlatform == TargetPlatform.iOS;
  }

  @override
  void initState() {
    super.initState();
    if (_canUseCamera) {
      _scannerController = MobileScannerController(
        detectionSpeed: DetectionSpeed.noDuplicates,
      );
    }
  }

  @override
  void dispose() {
    _scannerController?.dispose();
    _codeCtrl.dispose();
    super.dispose();
  }

  Future<void> _submitRawPayload(String rawInput) async {
    if (_isSubmitting) return;
    final parsed = parseClaimQrPayload(rawInput);
    if (parsed == null) {
      setState(() {
        _errorText =
            'Mã ghép nối chưa đúng định dạng. Hãy quét lại mã QR trên hộp máy hoặc nhập mã dạng NT-8492K7.';
      });
      return;
    }

    setState(() {
      _isSubmitting = true;
      _scannerPaused = true;
      _errorText = null;
    });

    try {
      final device = await ApiService.claimDevice(
        claimCode: parsed.claimCode,
        deviceId: parsed.deviceId,
      );
      if (!mounted) return;
      AppToast.show(
        context,
        'Đã kết nối máy đo ${device.displayLabel}.',
        tone: AppToastTone.success,
      );
      Navigator.of(context).pop<OwnedDevice>(device);
    } catch (e) {
      if (!mounted) return;
      final msg = e.toString().replaceAll('Exception: ', '');
      setState(() {
        _errorText = msg;
        _scannerPaused = false;
      });
    } finally {
      if (mounted) {
        setState(() => _isSubmitting = false);
      }
    }
  }

  void _onBarcodeDetect(BarcodeCapture capture) {
    if (_scannerPaused || _isSubmitting) return;
    for (final barcode in capture.barcodes) {
      final raw = barcode.rawValue;
      if (raw != null && raw.trim().isNotEmpty) {
        _codeCtrl.text = raw.trim();
        _submitRawPayload(raw);
        return;
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    return Scaffold(
      backgroundColor: AppColors.canvas,
      appBar: AppBar(
        title: const Text('Kết nối máy đo'),
        actions: [
          if (_scannerController != null)
            IconButton(
              tooltip: _torchOn ? 'Tắt đèn pin' : 'Bật đèn pin',
              onPressed: () async {
                await _scannerController?.toggleTorch();
                if (mounted) {
                  setState(() => _torchOn = !_torchOn);
                }
              },
              icon: Icon(
                _torchOn ? Icons.flash_on_rounded : Icons.flash_off_rounded,
              ),
            ),
        ],
      ),
      body: ListView(
        padding: const EdgeInsets.all(16),
        children: [
          if (_scannerController != null) ...[
            SurfaceCard(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Text(
                    'Quét mã QR dán trên hộp máy đo',
                    style: TextStyle(
                      fontSize: 15.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                  const SizedBox(height: 4),
                  const Text(
                    'Đưa khung camera vào mã QR trên thân hộp máy để ghép nối tự động.',
                    style: TextStyle(
                      fontSize: 13.5,
                      color: AppColors.inkSecondary,
                    ),
                  ),
                  const SizedBox(height: 12),
                  ClipRRect(
                    borderRadius: BorderRadius.circular(14),
                    child: SizedBox(
                      height: 240,
                      child: Stack(
                        fit: StackFit.expand,
                        children: [
                          MobileScanner(
                            controller: _scannerController!,
                            onDetect: _onBarcodeDetect,
                          ),
                          Center(
                            child: Container(
                              width: 170,
                              height: 170,
                              decoration: BoxDecoration(
                                borderRadius: BorderRadius.circular(14),
                                border: Border.all(
                                  color: Colors.white,
                                  width: 2.5,
                                ),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
            const SizedBox(height: 16),
          ],
          SurfaceCard(
            padding: const EdgeInsets.all(16),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                const Text(
                  'Hoặc nhập mã ghép nối thủ công',
                  style: TextStyle(
                    fontSize: 15.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
                const SizedBox(height: 6),
                const Text(
                  'Nhập mã in trên hộp máy (ví dụ NT-8492K7) hoặc dán nội dung mã QR.',
                  style: TextStyle(
                    fontSize: 13.5,
                    color: AppColors.inkSecondary,
                  ),
                ),
                const SizedBox(height: 12),
                TextField(
                  key: const Key('claim-code-field'),
                  controller: _codeCtrl,
                  textCapitalization: TextCapitalization.characters,
                  textInputAction: TextInputAction.done,
                  onSubmitted: _submitRawPayload,
                  decoration: const InputDecoration(
                    labelText: 'Mã ghép nối',
                    hintText: 'NT-8492K7',
                  ),
                ),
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
                const SizedBox(height: 14),
                ElevatedButton.icon(
                  key: const Key('claim-submit-btn'),
                  style: ElevatedButton.styleFrom(
                    minimumSize: const Size(double.infinity, 50),
                    backgroundColor: AppColors.botanical,
                    foregroundColor: Colors.white,
                  ),
                  onPressed: _isSubmitting
                      ? null
                      : () => _submitRawPayload(_codeCtrl.text),
                  icon: _isSubmitting
                      ? const SizedBox(
                          width: 18,
                          height: 18,
                          child: CircularProgressIndicator(
                            strokeWidth: 2,
                            color: Colors.white,
                          ),
                        )
                      : const Icon(Icons.qr_code_scanner_rounded),
                  label: const Text(
                    'Kết nối máy đo',
                    style: TextStyle(fontSize: 15.5, fontWeight: FontWeight.w700),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
