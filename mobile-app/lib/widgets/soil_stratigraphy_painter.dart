import 'dart:math' as math;

import 'package:flutter/material.dart';
import '../theme/app_theme.dart';

const Color _strataHumus = Color(0xFF2F3A2F);
const Color _strataLoam = Color(0xFF242A24);
const Color _strataMineral = Color(0xFF171C19);
const Color _strataHorizonFar = Color(0xFFDCE6E0);
const Color _strataSage = Color(0xFF52B788);
const Color _strataSageSoft = Color(0xFF8FB89E);
const Color _strataAmber = Color(0xFFD4A359);

/// Nội suy mượt 3 tầng địa chất: `#2F3A2F` (0.0) → `#242A24` (0.5) → `#171C19` (1.0).
Color sampleStrataColor(double progress) {
  final t = progress.clamp(0.0, 1.0);
  if (t <= 0.5) {
    return Color.lerp(_strataHumus, _strataLoam, t * 2.0)!;
  }
  return Color.lerp(_strataLoam, _strataMineral, (t - 0.5) * 2.0)!;
}

class StrataParticle3D {
  final double wx;
  final double wy;
  final double z;
  final double radius;
  final double phase;
  final double speed;
  final bool isAmber;

  const StrataParticle3D({
    required this.wx,
    required this.wy,
    required this.z,
    required this.radius,
    required this.phase,
    required this.speed,
    required this.isAmber,
  });
}

class ProjectedParticle {
  final double x;
  final double y;
  final double radius;
  final double alpha;
  final double scale;
  final bool isAmber;

  const ProjectedParticle({
    required this.x,
    required this.y,
    required this.radius,
    required this.alpha,
    required this.scale,
    required this.isAmber,
  });
}

/// Tạo tập hạt đất/khoáng 3D phân bố đều theo tỷ lệ vàng (tắt định, không đổi khi rebuild).
List<StrataParticle3D> generateStrataParticles({int count = 64}) {
  const worldSpan = 1600.0;
  return List<StrataParticle3D>.generate(count, (i) {
    final gx = ((i * 0.61803398875) % 1.0) * 2.0 - 1.0; // -1..1
    final gy = ((i + 0.5) / count) * worldSpan;
    final gz = -140.0 + ((i * 0.381966) % 1.0) * 660.0; // -140..520
    final isAmber = i % 5 == 0;
    return StrataParticle3D(
      wx: gx * 360.0,
      wy: gy,
      z: gz,
      radius: isAmber ? 2.0 + (i % 3) * 0.5 : 1.15 + (i % 4) * 0.4,
      phase: i * 1.17,
      speed: 0.25 + (i % 5) * 0.06,
      isAmber: isAmber,
    );
  });
}

/// Chiếu phối cảnh 3D một hạt khoáng lên mặt phẳng viewport.
ProjectedParticle? projectParticle3D({
  required StrataParticle3D particle,
  required Size viewport,
  required double camX,
  required double camY,
  required double timeSec,
  required bool reducedMotion,
  double focalLength = 460.0,
}) {
  final depthZ = particle.z + focalLength;
  if (depthZ <= 40.0) return null;

  final scale = focalLength / depthZ;
  final t = reducedMotion ? 0.0 : timeSec;
  final driftX = math.sin(t * particle.speed + particle.phase) * 7.0;
  final driftY = math.cos(t * particle.speed * 0.8 + particle.phase) * 4.5;

  final span = viewport.height + 160.0;
  final rawY = particle.wy - camY * (0.45 + scale * 0.72) + driftY;
  final wrappedY = (((rawY + 80.0) % span) + span) % span - 80.0;
  final sx = viewport.width * 0.5 + (particle.wx - camX * 1.3 + driftX) * scale;

  final dofAlpha = ((scale - 0.36) * 0.95).clamp(0.08, 0.72);
  return ProjectedParticle(
    x: sx,
    y: wrappedY,
    radius: math.max(0.65, particle.radius * scale),
    alpha: dofAlpha,
    scale: scale,
    isAmber: particle.isAmber,
  );
}

/// Vẽ lát cắt địa tầng sống 3D đồng bộ theo tỷ lệ vuốt `pageOffset` (`0.0..2.0`).
class SoilStratigraphyPainter extends CustomPainter {
  final double pageOffset;
  final double timeSec;
  final bool reducedMotion;
  final List<StrataParticle3D> particles;

  const SoilStratigraphyPainter({
    required this.pageOffset,
    required this.timeSec,
    required this.reducedMotion,
    required this.particles,
  });

  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;

    final progress = (pageOffset / 2.0).clamp(0.0, 1.0);
    final t = reducedMotion ? 0.0 : timeSec;
    final spineX = size.width * 0.5;

    // 1. Nền đất nội suy mượt theo độ sâu
    final topColor = sampleStrataColor((progress - 0.14).clamp(0.0, 1.0));
    final bottomColor = sampleStrataColor((progress + 0.16).clamp(0.0, 1.0));
    final bgPaint = Paint()
      ..shader = LinearGradient(
        begin: Alignment.topCenter,
        end: Alignment.bottomCenter,
        colors: <Color>[topColor, bottomColor],
      ).createShader(Offset.zero & size);
    canvas.drawRect(Offset.zero & size, bgPaint);

    // 2. Đường đồng mức địa chất nhẹ trôi lên khi đi sâu
    final camY = progress * 920.0;
    final seamStep = size.height / 4.4;
    for (int s = -1; s < 7; s++) {
      final baseY = s * seamStep - (camY * 0.28) % seamStep + 36.0;
      final path = Path();
      for (double x = 0; x <= size.width + 40; x += 36) {
        final y = baseY +
            math.sin(x * 0.008 + s * 1.4 + t * 0.18) * 10.0 +
            math.cos(x * 0.017 - s * 0.9) * 3.5;
        if (x == 0) {
          path.moveTo(x, y);
        } else {
          path.lineTo(x, y);
        }
      }
      canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.0
          ..color = (s % 3 == 1 ? _strataAmber : _strataSageSoft)
              .withValues(alpha: 0.075),
      );
    }

    // 3. Vị trí đường ranh mặt đất trượt lên trên khi vuốt từ trang 0 → 1
    final horizonLift = (pageOffset / 0.88).clamp(0.0, 1.25);
    final midHorizonY = size.height * (0.39 - horizonLift * 0.56);
    final spineStartY = math.max(0.0, midHorizonY);
    final probeTipY = uiLerp(size.height * 0.48, size.height * 0.62, progress);

    // 4. Trục thăm dò dọc & 7 nhánh rễ hội tụ dần về trang 3
    if (spineStartY < size.height) {
      canvas.drawLine(
        Offset(spineX, spineStartY),
        Offset(spineX, size.height),
        Paint()
          ..strokeWidth = 1.4
          ..color = _strataSageSoft.withValues(alpha: 0.18),
      );

      if (probeTipY > spineStartY) {
        final spinePaint = Paint()
          ..strokeWidth = 2.0
          ..shader = LinearGradient(
            begin: Alignment.topCenter,
            end: Alignment.bottomCenter,
            colors: <Color>[
              _strataSage.withValues(alpha: 0.85),
              _strataAmber.withValues(alpha: 0.78),
            ],
          ).createShader(
            Rect.fromLTRB(spineX, spineStartY, spineX, probeTipY),
          );
        canvas.drawLine(
          Offset(spineX, spineStartY),
          Offset(spineX, probeTipY),
          spinePaint,
        );
      }
    }

    final convergence = ((progress - 0.52) / 0.42).clamp(0.0, 1.0);
    final growth = (progress * 1.25 + 0.18).clamp(0.0, 1.0);
    for (int b = 0; b < 7; b++) {
      final startY = uiLerp(
        spineStartY + 12.0,
        spineStartY + size.height * 0.24,
        b / 6.0,
      );
      if (startY > probeTipY + 40.0) continue;
      final endY = math.min(
        size.height * 0.82,
        startY + size.height * (0.14 + growth * 0.18),
      );
      final side = b.isEven ? -1.0 : 1.0;
      final baseSpread = math.min(size.width * 0.34, 62.0 + (b % 4) * 28.0);
      final spread = baseSpread * (1.0 - convergence * 0.86);
      final sway = reducedMotion ? 0.0 : math.sin(t * 0.7 + b) * 3.5;

      final rootPath = Path()
        ..moveTo(spineX, startY)
        ..cubicTo(
          spineX + side * spread * 0.5,
          uiLerp(startY, endY, 0.32),
          spineX + side * spread * (1.0 - convergence * 0.35),
          uiLerp(startY, endY, 0.7) + sway,
          spineX + side * spread * (1.0 - convergence),
          endY,
        );
      final isAmberBranch = b == 2 || b == 3;
      canvas.drawPath(
        rootPath,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = isAmberBranch ? 1.35 : 1.05
          ..color = (isAmberBranch ? _strataAmber : _strataSage)
              .withValues(alpha: (0.2 + progress * 0.32).clamp(0.0, 0.68)),
      );

      final tipX = spineX + side * spread * (1.0 - convergence);
      canvas.drawCircle(
        Offset(tipX, endY),
        isAmberBranch ? 2.4 : 1.8,
        Paint()
          ..color = (isAmberBranch ? _strataAmber : _strataSageSoft)
              .withValues(alpha: 0.62),
      );
    }

    // Quầng sáng thể tích quanh đầu dò
    final haloRadius = 46.0 + convergence * 38.0;
    final haloOffset = Offset(spineX, probeTipY);
    canvas.drawCircle(
      haloOffset,
      haloRadius,
      Paint()
        ..shader = RadialGradient(
          colors: <Color>[
            _strataAmber.withValues(alpha: 0.22 + convergence * 0.14),
            _strataSage.withValues(alpha: 0.08),
            Colors.transparent,
          ],
          stops: const <double>[0.0, 0.55, 1.0],
        ).createShader(Rect.fromCircle(center: haloOffset, radius: haloRadius)),
    );
    canvas.drawCircle(
      haloOffset,
      4.5,
      Paint()..color = convergence > 0.45 ? _strataAmber : _strataSage,
    );

    // 5. Hạt khoáng 3D chiếu phối cảnh + nối Bézier mảnh quanh đầu dò
    final camX = pageOffset * 42.0;
    final nearProbe = <ProjectedParticle>[];
    for (final p in particles) {
      final proj = projectParticle3D(
        particle: p,
        viewport: size,
        camX: camX,
        camY: camY,
        timeSec: t,
        reducedMotion: reducedMotion,
      );
      if (proj == null) continue;
      if (proj.x < -12 || proj.x > size.width + 12) continue;
      if (proj.y < spineStartY - 8) continue;

      final dist = _dist(proj.x - spineX, proj.y - probeTipY);
      double glow = 0.0;
      if (dist < 150.0 && p.z < 220.0) {
        glow = 1.0 - dist / 150.0;
        if (nearProbe.length < 14) nearProbe.add(proj);
      }

      final alpha = (proj.alpha + glow * 0.42).clamp(0.0, 0.85);
      final color = (proj.isAmber || glow > 0.45) ? _strataAmber : _strataSageSoft;
      canvas.drawCircle(
        Offset(proj.x, proj.y),
        proj.radius * (1.0 + glow * 0.6),
        Paint()..color = color.withValues(alpha: alpha),
      );
    }

    for (int i = 0; i < nearProbe.length; i++) {
      int links = 0;
      for (int j = i + 1; j < nearProbe.length && links < 2; j++) {
        final a = nearProbe[i];
        final b = nearProbe[j];
        final d = _dist(a.x - b.x, a.y - b.y);
        if (d < 115.0) {
          final strength = (1.0 - d / 115.0) * 0.42;
          final arc = Path()
            ..moveTo(a.x, a.y)
            ..quadraticBezierTo(
              (a.x + b.x) * 0.5,
              (a.y + b.y) * 0.5 - 10.0,
              b.x,
              b.y,
            );
          canvas.drawPath(
            arc,
            Paint()
              ..style = PaintingStyle.stroke
              ..strokeWidth = 0.85
              ..color = _strataAmber.withValues(alpha: strength),
          );
          links++;
        }
      }
    }

    // 6. Bầu trời sáng + đường ranh 3 lớp parallax + cây mầm cắm thẳng vào 0 cm (khi còn thấy ở trang 0)
    if (midHorizonY > -80.0) {
      _paintSkyAndHorizon(canvas, size, midHorizonY, pageOffset, t);
    }
  }

  void _paintSkyAndHorizon(
    Canvas canvas,
    Size size,
    double midY,
    double offset,
    double t,
  ) {
    final farY = midY - 26.0 + offset * 18.0;
    final nearY = midY + 26.0 - offset * 14.0;
    final shift = -offset * 24.0;

    // Nền trời sáng Daylight Botanical phía trên đường ranh xa
    final skyBottom = math.max(0.0, farY + 42.0);
    canvas.drawRect(
      Rect.fromLTRB(0, 0, size.width, skyBottom),
      Paint()..color = AppColors.canvas,
    );

    // Đường đồng mức mờ trên nền trời sáng
    final topoPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0
      ..color = AppColors.inkPrimary.withValues(alpha: 0.055);
    for (int i = 0; i < 4; i++) {
      final y0 = skyBottom * (0.28 + i * 0.16);
      final p = Path()
        ..moveTo(-20 + shift * 0.35, y0)
        ..cubicTo(
          size.width * 0.3 + shift * 0.35,
          y0 - 22,
          size.width * 0.7 + shift * 0.35,
          y0 + 22,
          size.width + 20 + shift * 0.35,
          y0 - 8,
        );
      canvas.drawPath(p, topoPaint);
    }

    // Lớp xa (#DCE6E0 — parallax 0.55x)
    final farPath = Path()
      ..moveTo(-24, size.height)
      ..lineTo(-24, farY + 12)
      ..cubicTo(
        size.width * 0.3 + shift * 0.55,
        farY - 20,
        size.width * 0.7 + shift * 0.55,
        farY + 22,
        size.width + 24,
        farY - 8,
      )
      ..lineTo(size.width + 24, midY + 48)
      ..lineTo(-24, midY + 48)
      ..close();
    canvas.drawPath(farPath, Paint()..color = _strataHorizonFar);

    // Lớp giữa (#2F3A2F — parallax 0.85x) + viền xanh rêu mảnh
    final midCurve = Path()
      ..moveTo(-24, midY + 8)
      ..cubicTo(
        size.width * 0.28 + shift * 0.85,
        midY - 12,
        size.width * 0.72 + shift * 0.85,
        midY + 14,
        size.width + 24,
        midY - 4,
      );
    final midFill = Path.from(midCurve)
      ..lineTo(size.width + 24, midY + 60)
      ..lineTo(-24, midY + 60)
      ..close();
    canvas.drawPath(midFill, Paint()..color = _strataHumus);
    canvas.drawPath(
      midCurve,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.4
        ..color = _strataSage.withValues(alpha: 0.38),
    );

    // Lớp tiền cảnh (#242A24 mờ — parallax 1.2x)
    final nearPath = Path()
      ..moveTo(-24, nearY + 6)
      ..cubicTo(
        size.width * 0.32 + shift * 1.2,
        nearY - 6,
        size.width * 0.68 + shift * 1.2,
        nearY + 10,
        size.width + 24,
        nearY - 2,
      )
      ..lineTo(size.width + 24, nearY + 28)
      ..lineTo(-24, nearY + 28)
      ..close();
    canvas.drawPath(
      nearPath,
      Paint()..color = _strataLoam.withValues(alpha: 0.45),
    );

    // Cây mầm cắm trực tiếp vào đường ranh giữa tại 0 cm
    final cx = size.width * 0.5;
    final cy = midY + 1.0;

    // Vòng xung nhẹ tại cổ rễ
    final pulse = reducedMotion ? 0.35 : (t * 0.32) % 1.0;
    canvas.drawCircle(
      Offset(cx, cy),
      10.0 + pulse * 26.0,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.2
        ..color = _strataSage.withValues(alpha: (1.0 - pulse) * 0.45),
    );

    // Thân cây vươn lên từ đất
    canvas.drawPath(
      Path()
        ..moveTo(cx, cy)
        ..cubicTo(cx, cy - 30, cx - 2, cy - 58, cx, cy - 84),
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 2.6
        ..strokeCap = StrokeCap.round
        ..color = AppColors.botanical,
    );

    void drawLeaf(Path path, double fillAlpha) {
      canvas.drawPath(
        path,
        Paint()..color = AppColors.botanical.withValues(alpha: fillAlpha),
      );
      canvas.drawPath(
        path,
        Paint()
          ..style = PaintingStyle.stroke
          ..strokeWidth = 1.6
          ..strokeJoin = StrokeJoin.round
          ..color = AppColors.botanical,
      );
    }

    // Lá trái
    drawLeaf(
      Path()
        ..moveTo(cx, cy - 42)
        ..cubicTo(cx - 26, cy - 48, cx - 44, cy - 64, cx - 48, cy - 86)
        ..cubicTo(cx - 24, cy - 82, cx - 6, cy - 68, cx, cy - 42)
        ..close(),
      0.22,
    );
    // Lá phải
    drawLeaf(
      Path()
        ..moveTo(cx, cy - 62)
        ..cubicTo(cx + 26, cy - 70, cx + 44, cy - 86, cx + 48, cy - 108)
        ..cubicTo(cx + 24, cy - 104, cx + 6, cy - 88, cx, cy - 62)
        ..close(),
      0.28,
    );
    // Chồi đỉnh
    drawLeaf(
      Path()
        ..moveTo(cx, cy - 84)
        ..cubicTo(cx - 7, cy - 98, cx - 7, cy - 112, cx, cy - 124)
        ..cubicTo(cx + 7, cy - 112, cx + 7, cy - 98, cx, cy - 84)
        ..close(),
      0.34,
    );

    // Chấm cổ rễ 0 cm
    canvas.drawCircle(Offset(cx, cy), 4.2, Paint()..color = _strataSage);
  }

  @override
  bool shouldRepaint(covariant SoilStratigraphyPainter oldDelegate) {
    return oldDelegate.pageOffset != pageOffset ||
        oldDelegate.timeSec != timeSec ||
        oldDelegate.reducedMotion != reducedMotion ||
        oldDelegate.particles != particles;
  }
}

double uiLerp(double a, double b, double t) => a + (b - a) * t;

double _dist(double dx, double dy) => math.sqrt(dx * dx + dy * dy);

/// Dải đường đồng mức & ranh đất 2 lớp ở mép trên `AuthScreen` (nền sáng ngoài nắng).
class AuthTopoBanner extends StatelessWidget {
  final double height;

  const AuthTopoBanner({super.key, this.height = 150});

  @override
  Widget build(BuildContext context) {
    return SizedBox(
      width: double.infinity,
      height: height,
      child: CustomPaint(painter: _AuthTopoPainter()),
    );
  }
}

class _AuthTopoPainter extends CustomPainter {
  @override
  void paint(Canvas canvas, Size size) {
    if (size.isEmpty) return;

    final topoPaint = Paint()
      ..style = PaintingStyle.stroke
      ..strokeWidth = 1.0
      ..color = AppColors.inkPrimary.withValues(alpha: 0.06);
    for (int i = 0; i < 4; i++) {
      final y = size.height * (0.24 + i * 0.16);
      final path = Path()
        ..moveTo(-16, y)
        ..cubicTo(
          size.width * 0.32,
          y - 18,
          size.width * 0.68,
          y + 18,
          size.width + 16,
          y - 6,
        );
      canvas.drawPath(path, topoPaint);
    }

    final seamY = size.height * 0.82;
    final ridgePath = Path()
      ..moveTo(-16, 0)
      ..lineTo(size.width + 16, 0)
      ..lineTo(size.width + 16, seamY - 12)
      ..cubicTo(
        size.width * 0.68,
        seamY + 14,
        size.width * 0.32,
        seamY - 22,
        -16,
        seamY + 4,
      )
      ..close();
    canvas.drawPath(
      ridgePath,
      Paint()..color = _strataHorizonFar.withValues(alpha: 0.55),
    );

    final accentCurve = Path()
      ..moveTo(-16, seamY + 4)
      ..cubicTo(
        size.width * 0.32,
        seamY - 22,
        size.width * 0.68,
        seamY + 14,
        size.width + 16,
        seamY - 12,
      );
    canvas.drawPath(
      accentCurve,
      Paint()
        ..style = PaintingStyle.stroke
        ..strokeWidth = 1.4
        ..color = AppColors.botanical.withValues(alpha: 0.28),
    );
  }

  @override
  bool shouldRepaint(covariant CustomPainter oldDelegate) => false;
}
