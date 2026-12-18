import 'package:flutter/material.dart';
import '../theme/app_theme.dart';
import '../widgets/soil_stratigraphy_painter.dart';

class _OnboardingSlideData {
  final String depthLabel;
  final String title;
  final String description;

  const _OnboardingSlideData({
    required this.depthLabel,
    required this.title,
    required this.description,
  });
}

const List<_OnboardingSlideData> _onboardingSlides = <_OnboardingSlideData>[
  _OnboardingSlideData(
    depthLabel: '−5 cm',
    title: 'Đo 7 chỉ số đất ngay tại chỗ',
    description:
        'Nắm nhanh độ ẩm, nhiệt độ, độ chua và độ mặn ngay tại từng gốc cây ngoài vườn.',
  ),
  _OnboardingSlideData(
    depthLabel: '−18 cm',
    title: 'Chốt tọa độ & bản đồ khu vườn',
    description:
        'Ghi nhớ vị trí từng điểm đo, kéo ghim tinh chỉnh và quan sát toàn bộ khu đất.',
  ),
  _OnboardingSlideData(
    depthLabel: '−30 cm',
    title: 'Nhận phác đồ chăm sóc từ AI',
    description:
        'Gợi ý tưới tiêu và bón phân ngắn gọn, rõ ràng để áp dụng ngay trên luống.',
  ),
];

/// Màn hình chào 3 trang trượt ngang với nền lát cắt địa tầng sống 3D.
class WelcomeOnboardingScreen extends StatefulWidget {
  final VoidCallback onSkip;
  final VoidCallback onLogin;
  final VoidCallback onRegister;

  const WelcomeOnboardingScreen({
    super.key,
    required this.onSkip,
    required this.onLogin,
    required this.onRegister,
  });

  @override
  State<WelcomeOnboardingScreen> createState() =>
      _WelcomeOnboardingScreenState();
}

class _WelcomeOnboardingScreenState extends State<WelcomeOnboardingScreen>
    with SingleTickerProviderStateMixin, WidgetsBindingObserver {
  final PageController _pageController = PageController();
  late final AnimationController _tickerCtrl;
  late final List<StrataParticle3D> _particles;

  double _pageOffset = 0.0;
  double _dragDeltaX = 0.0;
  int _currentIndex = 0;
  bool _appResumed = true;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    _particles = generateStrataParticles(count: 64);
    _tickerCtrl = AnimationController(
      vsync: this,
      duration: const Duration(seconds: 60),
    );
    _pageController.addListener(_handlePageScroll);
  }

  @override
  void didChangeDependencies() {
    super.didChangeDependencies();
    _syncAnimationState();
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    final resumed = state == AppLifecycleState.resumed;
    if (resumed != _appResumed) {
      _appResumed = resumed;
      _syncAnimationState();
    }
  }

  void _syncAnimationState() {
    if (!mounted) return;
    final reduced = MediaQuery.disableAnimationsOf(context);
    if (_appResumed && !reduced) {
      if (!_tickerCtrl.isAnimating) {
        _tickerCtrl.repeat();
      }
    } else if (_tickerCtrl.isAnimating) {
      _tickerCtrl.stop(canceled: false);
    }
  }

  void _handlePageScroll() {
    if (!_pageController.hasClients) return;
    final next = _pageController.page ?? _currentIndex.toDouble();
    if ((next - _pageOffset).abs() > 0.0005) {
      setState(() => _pageOffset = next.clamp(0.0, 2.0));
    }
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    _pageController.removeListener(_handlePageScroll);
    _pageController.dispose();
    _tickerCtrl.dispose();
    super.dispose();
  }

  void _jumpToPage(int index) {
    final clamped = index.clamp(0, _onboardingSlides.length - 1);
    if (clamped == _currentIndex) return;
    _pageController.animateToPage(
      clamped,
      duration: const Duration(milliseconds: 300),
      curve: Curves.easeOutCubic,
    );
  }

  Widget _buildSlideVisual(int index) {
    if (index == 0) {
      return Container(
        padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
        decoration: BoxDecoration(
          border: Border(
            top: BorderSide(color: const Color(0xFF8FB89E).withValues(alpha: 0.22)),
            bottom: BorderSide(color: const Color(0xFF8FB89E).withValues(alpha: 0.22)),
          ),
        ),
        child: const Row(
          mainAxisAlignment: MainAxisAlignment.spaceEvenly,
          children: [
            _MetricTrace(label: 'Ẩm', value: '62%'),
            _TraceDivider(),
            _MetricTrace(label: 'Nhiệt', value: '27°C'),
            _TraceDivider(),
            _MetricTrace(label: 'Độ chua', value: 'pH 6.4'),
          ],
        ),
      );
    }

    if (index == 1) {
      return const Wrap(
        alignment: WrapAlignment.center,
        spacing: 6,
        runSpacing: 4,
        children: [
          _FieldPill(label: 'Đo tại gốc'),
          _FieldPill(label: 'Kéo ghim'),
          _FieldPill(label: 'Xem toàn vườn'),
        ],
      );
    }

    return Container(
      padding: const EdgeInsets.fromLTRB(12, 8, 12, 8),
      decoration: BoxDecoration(
        color: const Color(0xFF1C221E),
        borderRadius: BorderRadius.circular(10),
        border: Border.all(
          color: const Color(0xFF8FB89E).withValues(alpha: 0.26),
        ),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Container(
            width: 3,
            height: 44,
            margin: const EdgeInsets.only(right: 10, top: 2),
            decoration: BoxDecoration(
              color: const Color(0xFF52B788),
              borderRadius: BorderRadius.circular(2),
            ),
          ),
          const Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              mainAxisSize: MainAxisSize.min,
              children: [
                Text(
                  'Đất giữ ẩm ổn định, hơi chua nhẹ ở tầng rễ.',
                  maxLines: 2,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    color: Color(0xFFF4F8F5),
                    fontSize: 12.5,
                    height: 1.32,
                  ),
                ),
                SizedBox(height: 4),
                Wrap(
                  spacing: 10,
                  runSpacing: 2,
                  children: [
                    Text(
                      'Ẩm 62% · pH 6.4',
                      style: TextStyle(
                        fontFamily: 'monospace',
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFF9AD7B4),
                      ),
                    ),
                    Text(
                      '06:40 hôm nay',
                      style: TextStyle(
                        fontFamily: 'monospace',
                        fontSize: 10.5,
                        color: Color(0xFFC7D4CC),
                      ),
                    ),
                  ],
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final reducedMotion = MediaQuery.disableAnimationsOf(context);
    final slide = _onboardingSlides[_currentIndex];

    // Chuyển màu thanh trên từ chữ tối (trời sáng trang 0) sang chữ sáng (lòng đất trang 1–2)
    final darkMix = ((_pageOffset - 0.12) / 0.48).clamp(0.0, 1.0);
    final topInk =
        Color.lerp(AppColors.inkPrimary, const Color(0xFFF4F8F5), darkMix)!;
    final topBg = Color.lerp(
      const Color(0xFFEAF0EC),
      const Color.fromRGBO(23, 28, 25, 0.72),
      darkMix,
    )!;
    final topBorder = Color.lerp(
      AppColors.borderStrong,
      const Color(0xFF8FB89E).withValues(alpha: 0.34),
      darkMix,
    )!;
    final depthColor =
        Color.lerp(AppColors.botanical, const Color(0xFFD4A359), darkMix)!;

    return Scaffold(
      backgroundColor: AppColors.canvas,
      body: Stack(
        fit: StackFit.expand,
        children: [
          // Sân khấu địa tầng 3D thuần Flutter (không ảnh tĩnh, không BackdropFilter)
          AnimatedBuilder(
            animation: _tickerCtrl,
            builder: (context, _) {
              return CustomPaint(
                painter: SoilStratigraphyPainter(
                  pageOffset: _pageOffset,
                  timeSec: _tickerCtrl.value * 60.0,
                  reducedMotion: reducedMotion,
                  particles: _particles,
                ),
                size: Size.infinite,
              );
            },
          ),

          // Lớp vuốt ngang toàn màn hình (không cuộn dọc)
          PageView.builder(
            key: const Key('onboarding-page-view'),
            controller: _pageController,
            itemCount: _onboardingSlides.length,
            onPageChanged: (index) {
              if (index != _currentIndex) {
                setState(() => _currentIndex = index);
              }
            },
            itemBuilder: (_, _) => const SizedBox.expand(),
          ),

          SafeArea(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 10, 16, 14),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      Container(
                        padding: const EdgeInsets.symmetric(
                          horizontal: 12,
                          vertical: 7,
                        ),
                        decoration: BoxDecoration(
                          color: topBg,
                          borderRadius: BorderRadius.circular(999),
                          border: Border.all(color: topBorder),
                        ),
                        child: Row(
                          mainAxisSize: MainAxisSize.min,
                          children: [
                            Container(
                              width: 7,
                              height: 7,
                              decoration: BoxDecoration(
                                color: depthColor,
                                shape: BoxShape.circle,
                              ),
                            ),
                            const SizedBox(width: 7),
                            Text(
                              slide.depthLabel,
                              key: const Key('onboarding-depth-badge'),
                              style: TextStyle(
                                fontFamily: 'monospace',
                                color: topInk,
                                fontSize: 12.5,
                                fontWeight: FontWeight.w600,
                              ),
                            ),
                          ],
                        ),
                      ),
                      TextButton(
                        key: const Key('onboarding-skip-btn'),
                        onPressed: widget.onSkip,
                        style: TextButton.styleFrom(
                          foregroundColor: topInk,
                          backgroundColor: topBg,
                          padding: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 7,
                          ),
                          minimumSize: const Size(0, 34),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(999),
                            side: BorderSide(color: topBorder),
                          ),
                        ),
                        child: const Text(
                          'Bỏ qua',
                          style: TextStyle(
                            fontSize: 13.5,
                            fontWeight: FontWeight.w600,
                          ),
                        ),
                      ),
                    ],
                  ),

                  const Spacer(),

                  // Khối đáy nền đặc (matte, rõ nét ngoài nắng, không kính mờ)
                  GestureDetector(
                    behavior: HitTestBehavior.translucent,
                    onHorizontalDragStart: (_) => _dragDeltaX = 0.0,
                    onHorizontalDragUpdate: (details) =>
                        _dragDeltaX += details.delta.dx,
                    onHorizontalDragEnd: (details) {
                      final vx = details.primaryVelocity ?? 0;
                      if (vx < -200 || _dragDeltaX < -48) {
                        _jumpToPage(_currentIndex + 1);
                      } else if (vx > 200 || _dragDeltaX > 48) {
                        _jumpToPage(_currentIndex - 1);
                      }
                      _dragDeltaX = 0.0;
                    },
                    child: Container(
                      padding: const EdgeInsets.fromLTRB(16, 12, 16, 14),
                      decoration: BoxDecoration(
                        color: const Color.fromRGBO(23, 28, 25, 0.94),
                        borderRadius: BorderRadius.circular(20),
                        border: Border.all(
                          color: const Color(0xFF8FB89E).withValues(alpha: 0.28),
                        ),
                      ),
                      child: Column(
                        mainAxisSize: MainAxisSize.min,
                        crossAxisAlignment: CrossAxisAlignment.stretch,
                        children: [
                          Row(
                            mainAxisAlignment: MainAxisAlignment.center,
                            children: List<Widget>.generate(
                              _onboardingSlides.length,
                              (index) {
                                final isActive = index == _currentIndex;
                                return GestureDetector(
                                  onTap: () => _jumpToPage(index),
                                  behavior: HitTestBehavior.opaque,
                                  child: Padding(
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 4,
                                      vertical: 3,
                                    ),
                                    child: AnimatedContainer(
                                      key: Key('onboarding-dot-$index'),
                                      duration: const Duration(milliseconds: 220),
                                      curve: Curves.easeOut,
                                      width: isActive ? 22 : 7,
                                      height: 7,
                                      decoration: BoxDecoration(
                                        color: isActive
                                            ? const Color(0xFF52B788)
                                            : const Color(0xFF8FB89E)
                                                .withValues(alpha: 0.4),
                                        borderRadius: BorderRadius.circular(999),
                                      ),
                                    ),
                                  ),
                                );
                              },
                            ),
                          ),
                          const SizedBox(height: 8),
                          Text(
                            slide.title,
                            textAlign: TextAlign.center,
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: Color(0xFFF4F8F5),
                              fontSize: 18,
                              fontWeight: FontWeight.w700,
                              height: 1.2,
                              letterSpacing: -0.3,
                            ),
                          ),
                          const SizedBox(height: 5),
                          Text(
                            slide.description,
                            textAlign: TextAlign.center,
                            maxLines: 2,
                            overflow: TextOverflow.ellipsis,
                            style: const TextStyle(
                              color: Color(0xFFDCE5DF),
                              fontSize: 13.5,
                              height: 1.38,
                            ),
                          ),
                          const SizedBox(height: 10),
                          _buildSlideVisual(_currentIndex),
                          const SizedBox(height: 12),
                          Row(
                            children: [
                              Expanded(
                                child: ElevatedButton(
                                  key: const Key('onboarding-login-btn'),
                                  onPressed: widget.onLogin,
                                  style: ElevatedButton.styleFrom(
                                    minimumSize: const Size(0, 48),
                                    backgroundColor: AppColors.botanical,
                                    foregroundColor: Colors.white,
                                    elevation: 0,
                                    shape: RoundedRectangleBorder(
                                      borderRadius: BorderRadius.circular(12),
                                    ),
                                  ),
                                  child: const Text(
                                    'Đăng nhập',
                                    style: TextStyle(
                                      fontSize: 15,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                ),
                              ),
                              const SizedBox(width: 10),
                              Expanded(
                                child: OutlinedButton(
                                  key: const Key('onboarding-register-btn'),
                                  onPressed: widget.onRegister,
                                  style: OutlinedButton.styleFrom(
                                    minimumSize: const Size(0, 48),
                                    foregroundColor: const Color(0xFFF4F8F5),
                                    backgroundColor: const Color(0xFF1F2722),
                                    side: BorderSide(
                                      color: const Color(0xFF8FB89E)
                                          .withValues(alpha: 0.42),
                                    ),
                                    shape: RoundedRectangleBorder(
                                      borderRadius: BorderRadius.circular(12),
                                    ),
                                  ),
                                  child: const Text(
                                    'Tạo tài khoản',
                                    style: TextStyle(
                                      fontSize: 15,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ),
        ],
      ),
    );
  }
}

class _MetricTrace extends StatelessWidget {
  final String label;
  final String value;

  const _MetricTrace({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Column(
      mainAxisSize: MainAxisSize.min,
      children: [
        Text(
          label,
          style: const TextStyle(fontSize: 11, color: Color(0xFFC7D4CC)),
        ),
        const SizedBox(height: 2),
        Text(
          value,
          style: const TextStyle(
            fontFamily: 'monospace',
            fontSize: 13.5,
            fontWeight: FontWeight.w700,
            color: Color(0xFF9AD7B4),
          ),
        ),
      ],
    );
  }
}

class _TraceDivider extends StatelessWidget {
  const _TraceDivider();

  @override
  Widget build(BuildContext context) {
    return Container(
      width: 1,
      height: 26,
      color: const Color(0xFF8FB89E).withValues(alpha: 0.22),
    );
  }
}

class _FieldPill extends StatelessWidget {
  final String label;

  const _FieldPill({required this.label});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
      decoration: BoxDecoration(
        color: const Color(0xFF1F2722),
        borderRadius: BorderRadius.circular(999),
        border: Border.all(
          color: const Color(0xFF8FB89E).withValues(alpha: 0.34),
        ),
      ),
      child: Text(
        label,
        style: const TextStyle(
          fontSize: 12,
          fontWeight: FontWeight.w600,
          color: Color(0xFFE6EFE9),
        ),
      ),
    );
  }
}
