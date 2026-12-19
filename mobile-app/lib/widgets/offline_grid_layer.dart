import 'package:flutter/material.dart';
import '../theme/app_theme.dart';

/// Nền bản đồ vector ngoại tuyến dạng lưới tọa độ sáng ban ngày (`#F4F7F5`),
/// thuần Flutter (`CustomPainter`, không phụ thuộc thư viện native).
class OfflineGridLayer extends StatelessWidget {
  final bool showBadge;
  final String badgeLabel;
  final EdgeInsets badgePadding;

  const OfflineGridLayer({
    super.key,
    this.showBadge = true,
    this.badgeLabel = 'Bản đồ ngoại tuyến',
    this.badgePadding = const EdgeInsets.only(top: 62, left: 10),
  });

  @override
  Widget build(BuildContext context) {
    return IgnorePointer(
      child: SizedBox.expand(
        child: Stack(
          children: [
            const Positioned.fill(
              child: CustomPaint(
                painter: _OfflineCoordinateGridPainter(),
              ),
            ),
            if (showBadge)
              Positioned(
                top: badgePadding.top,
                left: badgePadding.left,
                child: Container(
                  key: const Key('offline-map-badge'),
                  padding: const EdgeInsets.symmetric(
                    horizontal: 10,
                    vertical: 5,
                  ),
                  decoration: BoxDecoration(
                    color: AppColors.surface.withValues(alpha: 0.92),
                    borderRadius: BorderRadius.circular(999),
                    border: Border.all(color: AppColors.warningBorder),
                    boxShadow: const [
                      BoxShadow(
                        color: Color(0x1813221C),
                        blurRadius: 8,
                        offset: Offset(0, 2),
                      ),
                    ],
                  ),
                  child: Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      const Icon(
                        Icons.cloud_off_rounded,
                        size: 14,
                        color: AppColors.warningDot,
                      ),
                      const SizedBox(width: 6),
                      Text(
                        badgeLabel,
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                          color: AppColors.warningInk,
                        ),
                      ),
                    ],
                  ),
                ),
              ),
          ],
        ),
      ),
    );
  }
}

class _OfflineCoordinateGridPainter extends CustomPainter {
  static const Color _bgColor = Color(0xFFF4F7F5);
  static const Color _minorLineColor = Color(0xFFE1EAE5);
  static const Color _majorLineColor = Color(0xFFCBDBD3);
  static const double _minorSpacing = 24.0;
  static const int _majorEvery = 4;

  const _OfflineCoordinateGridPainter();

  @override
  void paint(Canvas canvas, Size size) {
    final bgPaint = Paint()..color = _bgColor;
    canvas.drawRect(Offset.zero & size, bgPaint);

    final minorPaint = Paint()
      ..color = _minorLineColor
      ..strokeWidth = 0.8;
    final majorPaint = Paint()
      ..color = _majorLineColor
      ..strokeWidth = 1.25;

    int col = 0;
    for (double x = 0; x <= size.width; x += _minorSpacing) {
      final isMajor = col % _majorEvery == 0;
      canvas.drawLine(
        Offset(x, 0),
        Offset(x, size.height),
        isMajor ? majorPaint : minorPaint,
      );
      col++;
    }

    int row = 0;
    for (double y = 0; y <= size.height; y += _minorSpacing) {
      final isMajor = row % _majorEvery == 0;
      canvas.drawLine(
        Offset(0, y),
        Offset(size.width, y),
        isMajor ? majorPaint : minorPaint,
      );
      row++;
    }
  }

  @override
  bool shouldRepaint(covariant _OfflineCoordinateGridPainter oldDelegate) =>
      false;
}
