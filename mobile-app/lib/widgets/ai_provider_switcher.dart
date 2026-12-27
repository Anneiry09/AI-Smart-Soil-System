import 'package:flutter/material.dart';

import '../models/ai_recommendation.dart';
import '../theme/app_theme.dart';

/// Thanh chọn 3 chế độ xem phân tích AI: AI Nội bộ | Gemini AI | So sánh.
class AiProviderSwitcher extends StatelessWidget {
  final AiProviderMode selectedMode;
  final ValueChanged<AiProviderMode> onChanged;
  final GeminiMeta? geminiMeta;

  const AiProviderSwitcher({
    super.key,
    required this.selectedMode,
    required this.onChanged,
    this.geminiMeta,
  });

  Color? _geminiStatusDotColor() {
    final meta = geminiMeta;
    if (meta == null) return null;
    if (meta.isCompleted) return AppColors.optimalDot;
    if (meta.isPending || meta.rateLimited) return AppColors.warningDot;
    if (meta.isFailed) return AppColors.dangerDot;
    return AppColors.inkMuted;
  }

  @override
  Widget build(BuildContext context) {
    final dotColor = _geminiStatusDotColor();
    return SurfaceCard(
      padding: const EdgeInsets.all(6),
      radius: 14,
      backgroundColor: AppColors.subtle,
      child: Row(
        children: AiProviderMode.values.map((mode) {
          final isSelected = mode == selectedMode;
          final showDot = mode == AiProviderMode.gemini && dotColor != null;
          final icon = switch (mode) {
            AiProviderMode.internal => Icons.memory_rounded,
            AiProviderMode.gemini => Icons.auto_awesome_rounded,
            AiProviderMode.compare => Icons.compare_arrows_rounded,
          };

          return Expanded(
            child: GestureDetector(
              key: Key('ai-provider-tab-${mode.wireValue}'),
              onTap: () {
                if (!isSelected) onChanged(mode);
              },
              child: AnimatedContainer(
                duration: const Duration(milliseconds: 160),
                padding: const EdgeInsets.symmetric(horizontal: 6, vertical: 9),
                decoration: BoxDecoration(
                  color: isSelected ? Colors.white : Colors.transparent,
                  borderRadius: BorderRadius.circular(10),
                  border: isSelected
                      ? Border.all(color: AppColors.borderStrong)
                      : null,
                ),
                child: Row(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Icon(
                      icon,
                      size: 15,
                      color: isSelected
                          ? AppColors.botanical
                          : AppColors.inkSecondary,
                    ),
                    const SizedBox(width: 5),
                    Flexible(
                      child: Text(
                        mode.labelVi,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: isSelected
                              ? FontWeight.w700
                              : FontWeight.w600,
                          color: isSelected
                              ? AppColors.inkPrimary
                              : AppColors.inkSecondary,
                        ),
                      ),
                    ),
                    if (showDot) ...[
                      const SizedBox(width: 4),
                      Container(
                        width: 7,
                        height: 7,
                        decoration: BoxDecoration(
                          color: dotColor,
                          shape: BoxShape.circle,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ),
          );
        }).toList(),
      ),
    );
  }
}
