import 'package:flutter/material.dart';

/// Bảng màu Daylight Botanical đồng bộ với Web Dashboard.
class AppColors {
  AppColors._();

  static const Color canvas = Color(0xFFF6F8F7);
  static const Color surface = Color(0xFFFFFFFF);
  static const Color subtle = Color(0xFFEEF3F0);
  static const Color border = Color(0xFFDCE5E0);
  static const Color borderStrong = Color(0xFFC5D3CB);

  static const Color inkPrimary = Color(0xFF13221C);
  static const Color inkSecondary = Color(0xFF4E625A);
  static const Color inkMuted = Color(0xFF6C8078);

  static const Color botanical = Color(0xFF157347);
  static const Color botanicalHover = Color(0xFF115C39);
  static const Color water = Color(0xFF0284C7);
  static const Color tempAccent = Color(0xFFEA580C);
  static const Color ecAccent = Color(0xFF7C3AED);

  // Semantic status: Optimal
  static const Color optimalBg = Color(0xFFE8F5EE);
  static const Color optimalBorder = Color(0xFFB7DFC9);
  static const Color optimalInk = Color(0xFF14532D);
  static const Color optimalDot = Color(0xFF157347);

  // Semantic status: Warning
  static const Color warningBg = Color(0xFFFEF6E4);
  static const Color warningBorder = Color(0xFFF3D38C);
  static const Color warningInk = Color(0xFF92400E);
  static const Color warningDot = Color(0xFFD97706);

  // Semantic status: Danger
  static const Color dangerBg = Color(0xFFFDECEC);
  static const Color dangerBorder = Color(0xFFF5BDBD);
  static const Color dangerInk = Color(0xFF991B1B);
  static const Color dangerDot = Color(0xFFDC2626);

  // Semantic status: Neutral
  static const Color neutralBg = Color(0xFFEFF3F1);
  static const Color neutralBorder = Color(0xFFD6DFDA);
  static const Color neutralInk = Color(0xFF475A52);

  // Info chip
  static const Color infoBg = Color(0xFFEDF6FB);
  static const Color infoBorder = Color(0xFFC7E3F4);
  static const Color infoInk = Color(0xFF075985);
}

enum StatusTone { optimal, warning, danger, neutral, info }

class StatusPalette {
  final Color bg;
  final Color border;
  final Color ink;
  final Color dot;

  const StatusPalette({
    required this.bg,
    required this.border,
    required this.ink,
    required this.dot,
  });

  static StatusPalette of(StatusTone tone) {
    switch (tone) {
      case StatusTone.optimal:
        return const StatusPalette(
          bg: AppColors.optimalBg,
          border: AppColors.optimalBorder,
          ink: AppColors.optimalInk,
          dot: AppColors.optimalDot,
        );
      case StatusTone.warning:
        return const StatusPalette(
          bg: AppColors.warningBg,
          border: AppColors.warningBorder,
          ink: AppColors.warningInk,
          dot: AppColors.warningDot,
        );
      case StatusTone.danger:
        return const StatusPalette(
          bg: AppColors.dangerBg,
          border: AppColors.dangerBorder,
          ink: AppColors.dangerInk,
          dot: AppColors.dangerDot,
        );
      case StatusTone.info:
        return const StatusPalette(
          bg: AppColors.infoBg,
          border: AppColors.infoBorder,
          ink: AppColors.infoInk,
          dot: AppColors.water,
        );
      case StatusTone.neutral:
        return const StatusPalette(
          bg: AppColors.neutralBg,
          border: AppColors.neutralBorder,
          ink: AppColors.neutralInk,
          dot: AppColors.inkMuted,
        );
    }
  }
}

class AppTheme {
  AppTheme._();

  static const List<FontFeature> tabularFigures = [FontFeature.tabularFigures()];

  static ThemeData lightTheme() {
    final colorScheme = ColorScheme.fromSeed(
      seedColor: AppColors.botanical,
      brightness: Brightness.light,
      primary: AppColors.botanical,
      secondary: AppColors.water,
      surface: AppColors.surface,
      error: AppColors.dangerDot,
    );

    return ThemeData(
      useMaterial3: true,
      colorScheme: colorScheme,
      scaffoldBackgroundColor: AppColors.canvas,
      dividerTheme: const DividerThemeData(
        color: AppColors.border,
        thickness: 1,
        space: 1,
      ),
      appBarTheme: const AppBarTheme(
        backgroundColor: AppColors.surface,
        foregroundColor: AppColors.inkPrimary,
        elevation: 0,
        scrolledUnderElevation: 0,
        surfaceTintColor: Colors.transparent,
        centerTitle: false,
      ),
      navigationBarTheme: NavigationBarThemeData(
        backgroundColor: AppColors.surface,
        surfaceTintColor: Colors.transparent,
        indicatorColor: AppColors.optimalBg,
        elevation: 0,
        height: 68,
        labelTextStyle: WidgetStateProperty.resolveWith((states) {
          final selected = states.contains(WidgetState.selected);
          return TextStyle(
            fontSize: 12,
            fontWeight: selected ? FontWeight.w700 : FontWeight.w500,
            color: selected ? AppColors.botanical : AppColors.inkSecondary,
          );
        }),
        iconTheme: WidgetStateProperty.resolveWith((states) {
          final selected = states.contains(WidgetState.selected);
          return IconThemeData(
            size: 22,
            color: selected ? AppColors.botanical : AppColors.inkSecondary,
          );
        }),
      ),
      cardTheme: CardThemeData(
        color: AppColors.surface,
        surfaceTintColor: Colors.transparent,
        elevation: 0,
        margin: EdgeInsets.zero,
        shape: RoundedRectangleBorder(
          borderRadius: BorderRadius.circular(16),
          side: const BorderSide(color: AppColors.border),
        ),
      ),
      inputDecorationTheme: InputDecorationTheme(
        filled: true,
        fillColor: AppColors.surface,
        isDense: true,
        contentPadding: const EdgeInsets.symmetric(horizontal: 12, vertical: 11),
        labelStyle: const TextStyle(fontSize: 13, color: AppColors.inkSecondary),
        hintStyle: const TextStyle(fontSize: 13, color: AppColors.inkMuted),
        enabledBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: const BorderSide(color: AppColors.borderStrong),
        ),
        focusedBorder: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: const BorderSide(color: AppColors.botanical, width: 1.5),
        ),
        border: OutlineInputBorder(
          borderRadius: BorderRadius.circular(10),
          borderSide: const BorderSide(color: AppColors.borderStrong),
        ),
      ),
      elevatedButtonTheme: ElevatedButtonThemeData(
        style: ElevatedButton.styleFrom(
          backgroundColor: AppColors.botanical,
          foregroundColor: Colors.white,
          elevation: 0,
          padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
          textStyle: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
        ),
      ),
      outlinedButtonTheme: OutlinedButtonThemeData(
        style: OutlinedButton.styleFrom(
          foregroundColor: AppColors.inkPrimary,
          side: const BorderSide(color: AppColors.borderStrong),
          padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 12),
          shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
          textStyle: const TextStyle(fontSize: 13.5, fontWeight: FontWeight.w600),
        ),
      ),
      segmentedButtonTheme: SegmentedButtonThemeData(
        style: ButtonStyle(
          backgroundColor: WidgetStateProperty.resolveWith((states) {
            if (states.contains(WidgetState.selected)) return AppColors.optimalBg;
            return AppColors.surface;
          }),
          foregroundColor: WidgetStateProperty.resolveWith((states) {
            if (states.contains(WidgetState.selected)) return AppColors.optimalInk;
            return AppColors.inkSecondary;
          }),
          side: WidgetStateProperty.all(const BorderSide(color: AppColors.border)),
          shape: WidgetStateProperty.all(
            RoundedRectangleBorder(borderRadius: BorderRadius.circular(10)),
          ),
          textStyle: WidgetStateProperty.all(
            const TextStyle(fontSize: 13, fontWeight: FontWeight.w600),
          ),
        ),
      ),
    );
  }
}

/// Khung thẻ phẳng chuẩn Daylight Botanical (viền mảnh 1px, không đổ bóng).
class SurfaceCard extends StatelessWidget {
  final Widget child;
  final EdgeInsetsGeometry padding;
  final Color backgroundColor;
  final Color? accentBorderLeft;
  final double radius;

  const SurfaceCard({
    super.key,
    required this.child,
    this.padding = const EdgeInsets.all(16),
    this.backgroundColor = AppColors.surface,
    this.accentBorderLeft,
    this.radius = 16,
  });

  @override
  Widget build(BuildContext context) {
    final borderRadius = BorderRadius.circular(radius);
    if (accentBorderLeft != null) {
      return Container(
        decoration: BoxDecoration(
          color: backgroundColor,
          borderRadius: borderRadius,
          border: Border.all(color: AppColors.border),
        ),
        child: ClipRRect(
          borderRadius: borderRadius,
          child: Container(
            decoration: BoxDecoration(
              border: Border(
                left: BorderSide(color: accentBorderLeft!, width: 4),
              ),
            ),
            padding: padding,
            child: child,
          ),
        ),
      );
    }

    return Material(
      color: backgroundColor,
      shape: RoundedRectangleBorder(
        borderRadius: borderRadius,
        side: const BorderSide(color: AppColors.border),
      ),
      clipBehavior: Clip.antiAlias,
      child: Padding(
        padding: padding,
        child: child,
      ),
    );
  }
}

/// Nhãn trạng thái dạng viên thuốc độ tương phản cao trên nền sáng.
class StatusPill extends StatelessWidget {
  final String label;
  final StatusTone tone;
  final bool showDot;

  const StatusPill({
    super.key,
    required this.label,
    required this.tone,
    this.showDot = false,
  });

  @override
  Widget build(BuildContext context) {
    final palette = StatusPalette.of(tone);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: palette.bg,
        borderRadius: BorderRadius.circular(999),
        border: Border.all(color: palette.border),
      ),
      child: Row(
        mainAxisSize: MainAxisSize.min,
        children: [
          if (showDot) ...[
            Container(
              width: 7,
              height: 7,
              decoration: BoxDecoration(
                color: palette.dot,
                shape: BoxShape.circle,
              ),
            ),
            const SizedBox(width: 6),
          ],
          Flexible(
            child: Text(
              label,
              maxLines: 1,
              overflow: TextOverflow.ellipsis,
              style: TextStyle(
                fontSize: 12,
                fontWeight: FontWeight.w600,
                color: palette.ink,
              ),
            ),
          ),
        ],
      ),
    );
  }
}
