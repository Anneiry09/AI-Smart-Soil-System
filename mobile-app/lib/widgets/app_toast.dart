import 'dart:async';
import 'package:flutter/material.dart';
import '../theme/app_theme.dart';

enum AppToastTone { info, success, warning, error }

/// Thông báo nổi gọn phía trên (thay thế tức thì, không bao giờ xếp hàng đợi
/// và không che các nút thao tác ở đáy màn hình).
class AppToast {
  AppToast._();

  static OverlayEntry? _activeEntry;
  static Timer? _dismissTimer;
  static int _generation = 0;
  static final Map<String, DateTime> _lastActionAt = <String, DateTime>{};

  /// Chặn bấm lặp liên tiếp trong khoảng [cooldown] (mặc định 650ms).
  /// Trả về `true` nếu cho phép thực thi, `false` nếu đang trong thời gian chờ.
  static bool allowAction(
    String key, {
    Duration cooldown = const Duration(milliseconds: 650),
  }) {
    final now = DateTime.now();
    final prev = _lastActionAt[key];
    if (prev != null && now.difference(prev) < cooldown) {
      return false;
    }
    _lastActionAt[key] = now;
    return true;
  }

  /// Xóa toàn bộ thông báo đang hiển thị ngay lập tức.
  static void dismiss() {
    _dismissTimer?.cancel();
    _dismissTimer = null;
    final entry = _activeEntry;
    _activeEntry = null;
    if (entry != null) {
      try {
        entry.remove();
      } catch (_) {}
    }
  }

  /// Dùng trong test để dọn trạng thái tĩnh giữa các bài kiểm thử.
  static void resetForTest() {
    dismiss();
    _lastActionAt.clear();
  }

  static void show(
    BuildContext context,
    String message, {
    AppToastTone tone = AppToastTone.info,
    Duration? duration,
  }) {
    final trimmed = message.trim();
    if (trimmed.isEmpty) return;

    final overlay = Overlay.maybeOf(context, rootOverlay: true);
    if (overlay == null || !overlay.mounted) return;

    // Ghi đè ngay lập tức: không bao giờ xếp hàng thông báo cũ.
    dismiss();
    final int currentGen = ++_generation;

    final double topInset = MediaQuery.paddingOf(context).top;
    final double topOffset = topInset + 64;
    final Duration autoDuration = duration ??
        (tone == AppToastTone.error || tone == AppToastTone.warning
            ? const Duration(milliseconds: 3000)
            : const Duration(milliseconds: 2200));

    final entry = OverlayEntry(
      builder: (_) => _TopToastBanner(
        key: ValueKey<int>(currentGen),
        message: trimmed,
        tone: tone,
        topOffset: topOffset,
        onDismiss: () {
          if (_generation == currentGen) {
            dismiss();
          }
        },
      ),
    );

    _activeEntry = entry;
    overlay.insert(entry);
    _dismissTimer = Timer(autoDuration, () {
      if (_generation == currentGen) {
        dismiss();
      }
    });
  }
}

class _TopToastBanner extends StatelessWidget {
  final String message;
  final AppToastTone tone;
  final double topOffset;
  final VoidCallback onDismiss;

  const _TopToastBanner({
    super.key,
    required this.message,
    required this.tone,
    required this.topOffset,
    required this.onDismiss,
  });

  @override
  Widget build(BuildContext context) {
    final Color bgColor;
    final Color accentColor;
    final IconData icon;

    switch (tone) {
      case AppToastTone.success:
        bgColor = const Color(0xF213221C);
        accentColor = const Color(0xFF4ADE80);
        icon = Icons.check_circle_rounded;
      case AppToastTone.warning:
        bgColor = const Color(0xF578350F);
        accentColor = const Color(0xFFFCD34D);
        icon = Icons.warning_amber_rounded;
      case AppToastTone.error:
        bgColor = const Color(0xF5991B1B);
        accentColor = const Color(0xFFFCA5A5);
        icon = Icons.error_outline_rounded;
      case AppToastTone.info:
        bgColor = const Color(0xF213221C);
        accentColor = AppColors.water;
        icon = Icons.info_outline_rounded;
    }

    return Positioned(
      top: topOffset,
      left: 14,
      right: 14,
      child: Align(
        alignment: Alignment.topCenter,
        child: ConstrainedBox(
          constraints: const BoxConstraints(maxWidth: 460),
          child: TweenAnimationBuilder<double>(
            tween: Tween<double>(begin: 0.0, end: 1.0),
            duration: const Duration(milliseconds: 160),
            curve: Curves.easeOutCubic,
            builder: (context, t, child) => Opacity(
              opacity: t,
              child: Transform.translate(
                offset: Offset(0, -10 * (1 - t)),
                child: child,
              ),
            ),
            child: Dismissible(
              key: ValueKey<String>('toast-$message-${tone.name}'),
              direction: DismissDirection.up,
              onDismissed: (_) => onDismiss(),
              child: Material(
                color: Colors.transparent,
                child: Container(
                  padding: const EdgeInsets.fromLTRB(12, 10, 6, 10),
                  decoration: BoxDecoration(
                    color: bgColor,
                    borderRadius: BorderRadius.circular(14),
                    border: Border.all(
                      color: Colors.white.withValues(alpha: 0.14),
                      width: 1,
                    ),
                    boxShadow: const [
                      BoxShadow(
                        color: Color(0x33000000),
                        blurRadius: 14,
                        offset: Offset(0, 6),
                      ),
                    ],
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(icon, size: 19, color: accentColor),
                      const SizedBox(width: 9),
                      Expanded(
                        child: Text(
                          message,
                          maxLines: 3,
                          overflow: TextOverflow.ellipsis,
                          style: const TextStyle(
                            color: Colors.white,
                            fontSize: 13.5,
                            height: 1.3,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                      const SizedBox(width: 4),
                      InkWell(
                        borderRadius: BorderRadius.circular(999),
                        onTap: onDismiss,
                        child: Padding(
                          padding: const EdgeInsets.all(6),
                          child: Icon(
                            Icons.close_rounded,
                            size: 16,
                            color: Colors.white.withValues(alpha: 0.72),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
        ),
      ),
    );
  }
}
