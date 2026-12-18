import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/widgets/soil_stratigraphy_painter.dart';

void main() {
  test('sampleStrataColor interpolates exact 3 geological stops and clamps', () {
    expect(sampleStrataColor(-0.5), const Color(0xFF2F3A2F));
    expect(sampleStrataColor(0.0), const Color(0xFF2F3A2F));
    expect(sampleStrataColor(0.5), const Color(0xFF242A24));
    expect(sampleStrataColor(1.0), const Color(0xFF171C19));
    expect(sampleStrataColor(2.0), const Color(0xFF171C19));
  });

  test('projectParticle3D scales nearer particles larger and skips behind camera', () {
    const viewport = Size(390, 844);
    const near = StrataParticle3D(
      wx: 40,
      wy: 200,
      z: -120,
      radius: 2,
      phase: 0,
      speed: 0.3,
      isAmber: false,
    );
    const far = StrataParticle3D(
      wx: 40,
      wy: 200,
      z: 420,
      radius: 2,
      phase: 0,
      speed: 0.3,
      isAmber: false,
    );
    const behind = StrataParticle3D(
      wx: 0,
      wy: 0,
      z: -450,
      radius: 2,
      phase: 0,
      speed: 0.3,
      isAmber: false,
    );

    final pNear = projectParticle3D(
      particle: near,
      viewport: viewport,
      camX: 0,
      camY: 0,
      timeSec: 0,
      reducedMotion: true,
    );
    final pFar = projectParticle3D(
      particle: far,
      viewport: viewport,
      camX: 0,
      camY: 0,
      timeSec: 0,
      reducedMotion: true,
    );
    final pBehind = projectParticle3D(
      particle: behind,
      viewport: viewport,
      camX: 0,
      camY: 0,
      timeSec: 0,
      reducedMotion: true,
    );

    expect(pBehind, isNull);
    expect(pNear, isNotNull);
    expect(pFar, isNotNull);
    expect(pNear!.radius, greaterThan(pFar!.radius));
    expect(pNear.scale, greaterThan(pFar.scale));
  });

  testWidgets(
      'SoilStratigraphyPainter and AuthTopoBanner paint across page offsets without errors',
      (tester) async {
    final particles = generateStrataParticles(count: 48);
    for (final offset in const [0.0, 0.5, 1.0, 2.0]) {
      await tester.pumpWidget(
        MaterialApp(
          home: Scaffold(
            body: Stack(
              children: [
                CustomPaint(
                  size: const Size(390, 844),
                  painter: SoilStratigraphyPainter(
                    pageOffset: offset,
                    timeSec: 1.2,
                    reducedMotion: false,
                    particles: particles,
                  ),
                ),
                const AuthTopoBanner(height: 140),
              ],
            ),
          ),
        ),
      );
      expect(tester.takeException(), isNull);
    }
  });
}
