import 'dart:ui';

import 'package:flutter/material.dart';
import '../theme/app_theme.dart';

class _OnboardingSlideData {
  final String regionBadge;
  final String assetPath;
  final String title;
  final String description;
  final List<Color> fallbackGradient;

  const _OnboardingSlideData({
    required this.regionBadge,
    required this.assetPath,
    required this.title,
    required this.description,
    required this.fallbackGradient,
  });
}

const List<_OnboardingSlideData> _onboardingSlides = <_OnboardingSlideData>[
  _OnboardingSlideData(
    regionBadge: 'Miền Bắc • Quảng Ninh',
    assetPath: 'assets/images/regions/quang_ninh.webp',
    title: 'Đo 7 chỉ số đất tức thì',
    description:
        'Theo dõi chính xác pH, độ ẩm, nhiệt độ và độ mặn EC ngay ngoài vườn.',
    fallbackGradient: <Color>[
      Color(0xFF1A3A3D),
      Color(0xFF2F5E58),
      Color(0xFF1A3B2E),
    ],
  ),
  _OnboardingSlideData(
    regionBadge: 'Miền Trung • Khánh Hòa',
    assetPath: 'assets/images/regions/khanh_hoa.webp',
    title: 'Định vị GNSS & Bản đồ đất',
    description:
        'Chốt tọa độ chính xác, kéo ghim tinh chỉnh và vẽ vùng khảo sát trực quan.',
    fallbackGradient: <Color>[
      Color(0xFF1B4563),
      Color(0xFF316D82),
      Color(0xFF8C6D46),
    ],
  ),
  _OnboardingSlideData(
    regionBadge: 'Miền Nam • Đồng Nai',
    assetPath: 'assets/images/regions/dong_nai.webp',
    title: 'Chẩn đoán AI & Khuyến nghị',
    description:
        'Hiểu rõ đất đỏ bazan và nhận phác đồ cải tạo đất, bón phân kịp thời.',
    fallbackGradient: <Color>[
      Color(0xFF4A2B22),
      Color(0xFF8A452E),
      Color(0xFF2E4B30),
    ],
  ),
];

/// Màn hình chào 3 trang trượt ngang lấy nền 3 tỉnh đại diện 3 miền Việt Nam.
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

class _WelcomeOnboardingScreenState extends State<WelcomeOnboardingScreen> {
  final PageController _pageController = PageController();
  int _currentIndex = 0;

  @override
  void dispose() {
    _pageController.dispose();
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

  @override
  Widget build(BuildContext context) {
    final slide = _onboardingSlides[_currentIndex];

    return Scaffold(
      backgroundColor: const Color(0xFF163026),
      body: Stack(
        fit: StackFit.expand,
        children: [
          PageView.builder(
            key: const Key('onboarding-page-view'),
            controller: _pageController,
            itemCount: _onboardingSlides.length,
            onPageChanged: (index) {
              if (index != _currentIndex) {
                setState(() => _currentIndex = index);
              }
            },
            itemBuilder: (context, index) {
              final item = _onboardingSlides[index];
              return DecoratedBox(
                decoration: BoxDecoration(
                  gradient: LinearGradient(
                    begin: Alignment.topLeft,
                    end: Alignment.bottomRight,
                    colors: item.fallbackGradient,
                  ),
                ),
                child: Image.asset(
                  item.assetPath,
                  fit: BoxFit.cover,
                  width: double.infinity,
                  height: double.infinity,
                  errorBuilder: (_, _, _) => const SizedBox.shrink(),
                ),
              );
            },
          ),

          // Lớp phủ tối dịu bảo đảm chữ trắng sắc nét trên mọi ảnh nền
          const IgnorePointer(
            child: DecoratedBox(
              decoration: BoxDecoration(
                gradient: LinearGradient(
                  begin: Alignment.topCenter,
                  end: Alignment.bottomCenter,
                  stops: <double>[0.0, 0.42, 1.0],
                  colors: <Color>[
                    Color.fromRGBO(14, 24, 20, 0.54),
                    Color.fromRGBO(14, 24, 20, 0.22),
                    Color.fromRGBO(12, 20, 17, 0.84),
                  ],
                ),
              ),
            ),
          ),

          SafeArea(
            child: Padding(
              padding: const EdgeInsets.fromLTRB(16, 12, 16, 16),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Row(
                    children: [
                      Flexible(
                        child: AnimatedSwitcher(
                          duration: const Duration(milliseconds: 220),
                          child: Container(
                            key: ValueKey<String>(slide.regionBadge),
                            padding: const EdgeInsets.symmetric(
                              horizontal: 12,
                              vertical: 8,
                            ),
                            decoration: BoxDecoration(
                              color: const Color.fromRGBO(18, 30, 25, 0.52),
                              borderRadius: BorderRadius.circular(999),
                              border: Border.all(
                                color: Colors.white.withValues(alpha: 0.34),
                              ),
                            ),
                            child: Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const Icon(
                                  Icons.place_rounded,
                                  color: Colors.white,
                                  size: 16,
                                ),
                                const SizedBox(width: 6),
                                Flexible(
                                  child: Text(
                                    slide.regionBadge,
                                    key: const Key('onboarding-region-badge'),
                                    maxLines: 1,
                                    overflow: TextOverflow.ellipsis,
                                    style: const TextStyle(
                                      color: Colors.white,
                                      fontSize: 13,
                                      fontWeight: FontWeight.w600,
                                    ),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                      const SizedBox(width: 8),
                      TextButton(
                        key: const Key('onboarding-skip-btn'),
                        onPressed: widget.onSkip,
                        style: TextButton.styleFrom(
                          foregroundColor: Colors.white,
                          backgroundColor:
                              const Color.fromRGBO(18, 30, 25, 0.44),
                          padding: const EdgeInsets.symmetric(
                            horizontal: 14,
                            vertical: 8,
                          ),
                          shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(999),
                            side: BorderSide(
                              color: Colors.white.withValues(alpha: 0.28),
                            ),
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

                  // Thẻ kính mờ ghim cạnh dưới — tối ưu thao tác một tay ngoài vườn
                  GestureDetector(
                    behavior: HitTestBehavior.translucent,
                    onHorizontalDragEnd: (details) {
                      final vx = details.primaryVelocity ?? 0;
                      if (vx < -200) {
                        _jumpToPage(_currentIndex + 1);
                      } else if (vx > 200) {
                        _jumpToPage(_currentIndex - 1);
                      }
                    },
                    child: ClipRRect(
                      borderRadius: BorderRadius.circular(24),
                      child: BackdropFilter(
                        filter: ImageFilter.blur(sigmaX: 16, sigmaY: 16),
                        child: Container(
                          padding: const EdgeInsets.fromLTRB(20, 16, 20, 18),
                          decoration: BoxDecoration(
                            color: const Color.fromRGBO(16, 28, 23, 0.72),
                            borderRadius: BorderRadius.circular(24),
                            border: Border.all(
                              color: Colors.white.withValues(alpha: 0.24),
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
                                          vertical: 4,
                                        ),
                                        child: AnimatedContainer(
                                          key: Key('onboarding-dot-$index'),
                                          duration:
                                              const Duration(milliseconds: 220),
                                          curve: Curves.easeOut,
                                          width: isActive ? 24 : 8,
                                          height: 8,
                                          decoration: BoxDecoration(
                                            color: isActive
                                                ? Colors.white
                                                : Colors.white
                                                    .withValues(alpha: 0.42),
                                            borderRadius:
                                                BorderRadius.circular(999),
                                          ),
                                        ),
                                      ),
                                    );
                                  },
                                ),
                              ),
                              const SizedBox(height: 12),
                              AnimatedSwitcher(
                                duration: const Duration(milliseconds: 220),
                                child: Column(
                                  key: ValueKey<int>(_currentIndex),
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    Text(
                                      slide.title,
                                      textAlign: TextAlign.center,
                                      style: const TextStyle(
                                        color: Colors.white,
                                        fontSize: 21,
                                        fontWeight: FontWeight.w700,
                                        height: 1.2,
                                        letterSpacing: -0.3,
                                      ),
                                    ),
                                    const SizedBox(height: 6),
                                    Text(
                                      slide.description,
                                      textAlign: TextAlign.center,
                                      maxLines: 2,
                                      overflow: TextOverflow.ellipsis,
                                      style: TextStyle(
                                        color:
                                            Colors.white.withValues(alpha: 0.9),
                                        fontSize: 14,
                                        height: 1.4,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(height: 16),
                              ElevatedButton(
                                key: const Key('onboarding-login-btn'),
                                onPressed: widget.onLogin,
                                style: ElevatedButton.styleFrom(
                                  minimumSize: const Size(double.infinity, 48),
                                  backgroundColor: AppColors.botanical,
                                  foregroundColor: Colors.white,
                                  elevation: 0,
                                  shape: RoundedRectangleBorder(
                                    borderRadius: BorderRadius.circular(14),
                                  ),
                                ),
                                child: const Text(
                                  'Đăng nhập',
                                  style: TextStyle(
                                    fontSize: 15.5,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                              const SizedBox(height: 10),
                              OutlinedButton(
                                key: const Key('onboarding-register-btn'),
                                onPressed: widget.onRegister,
                                style: OutlinedButton.styleFrom(
                                  minimumSize: const Size(double.infinity, 48),
                                  foregroundColor: Colors.white,
                                  backgroundColor:
                                      Colors.white.withValues(alpha: 0.12),
                                  side: BorderSide(
                                    color: Colors.white.withValues(alpha: 0.42),
                                  ),
                                  shape: RoundedRectangleBorder(
                                    borderRadius: BorderRadius.circular(14),
                                  ),
                                ),
                                child: const Text(
                                  'Tạo tài khoản',
                                  style: TextStyle(
                                    fontSize: 15.5,
                                    fontWeight: FontWeight.w700,
                                  ),
                                ),
                              ),
                            ],
                          ),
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
    );
  }
}
