import 'package:flutter/material.dart';

import '../models/ai_recommendation.dart';
import '../theme/app_theme.dart';

/// Thẻ hiển thị trạng thái chờ / lỗi / bản ghi cũ chưa có kết quả Gemini AI.
class GeminiStatusPlaceholderCard extends StatelessWidget {
  final GeminiMeta? geminiMeta;
  final VoidCallback? onRetryGemini;
  final bool isRetryingGemini;
  final bool isOfflineMode;

  const GeminiStatusPlaceholderCard({
    super.key,
    required this.geminiMeta,
    this.onRetryGemini,
    this.isRetryingGemini = false,
    this.isOfflineMode = false,
  });

  @override
  Widget build(BuildContext context) {
    final meta = geminiMeta;
    final isPending = (meta?.isPending ?? false) || isRetryingGemini;
    final isRateLimited = meta?.rateLimited == true;
    final isFailed = meta?.isFailed ?? false;
    final isDisabled = meta?.isDisabled ?? false;

    String title;
    String subtitle;
    String ctaLabel = 'Phân tích bằng Gemini';
    StatusTone tone = StatusTone.info;

    if (isPending) {
      title = 'Gemini AI đang phân tích mẫu đất...';
      subtitle =
          'Kết quả từ mô hình bên thứ 3 (${meta?.model ?? 'Gemini'}) sẽ tự động cập nhật sau vài giây.';
      tone = StatusTone.info;
    } else if (isDisabled) {
      title = 'Gemini AI chưa được bật trên máy chủ';
      subtitle =
          'Máy chủ hiện chưa cấu hình GEMINI_API_KEY hoặc đang tắt chế độ phân tích Gemini.';
      tone = StatusTone.warning;
    } else if (isRateLimited) {
      title = 'Gemini AI đang tạm nghỉ chống quá tải (429)';
      subtitle =
          (meta?.error?.trim().isNotEmpty ?? false)
              ? meta!.error!.trim()
              : 'Hệ thống tạm nghỉ một lát do vượt giới hạn lưu lượng Gemini và vẫn giữ nguyên kết quả AI Nội bộ.';
      ctaLabel = 'Thử lại sau';
      tone = StatusTone.warning;
    } else if (isFailed) {
      title = 'Chưa nhận được kết quả từ Gemini AI';
      subtitle =
          (meta?.error?.trim().isNotEmpty ?? false)
              ? meta!.error!.trim()
              : 'Kết nối tới Gemini AI bị gián đoạn hoặc quá thời gian chờ.';
      ctaLabel = 'Thử phân tích lại';
      tone = StatusTone.danger;
    } else {
      title = 'Bản ghi này chưa có phân tích Gemini AI';
      subtitle =
          'Bản ghi được tạo trước khi bật Gemini AI hoặc khi thiết bị đang ngoại tuyến. Bạn có thể yêu cầu Gemini phân tích ngay.';
      ctaLabel = 'Phân tích bằng Gemini';
      tone = StatusTone.info;
    }

    return SurfaceCard(
      key: const Key('gemini-status-placeholder-card'),
      padding: const EdgeInsets.all(16),
      backgroundColor: isRateLimited ? AppColors.warningBg : AppColors.surface,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              if (isPending)
                const SizedBox(
                  width: 18,
                  height: 18,
                  child: CircularProgressIndicator(
                    strokeWidth: 2.2,
                    color: AppColors.botanical,
                  ),
                )
              else
                Icon(
                  isRateLimited
                      ? Icons.hourglass_top_rounded
                      : (isFailed
                          ? Icons.error_outline_rounded
                          : Icons.auto_awesome_outlined),
                  size: 20,
                  color: StatusPalette.of(tone).dot,
                ),
              const SizedBox(width: 10),
              Expanded(
                child: Text(
                  title,
                  style: const TextStyle(
                    fontSize: 14.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
            ],
          ),
          const SizedBox(height: 8),
          Text(
            subtitle,
            style: const TextStyle(
              fontSize: 13,
              color: AppColors.inkSecondary,
              height: 1.45,
            ),
          ),
          if (!isPending && !isDisabled && onRetryGemini != null && !isOfflineMode) ...[
            const SizedBox(height: 12),
            OutlinedButton.icon(
              key: const Key('btn-retry-gemini-mobile'),
              onPressed: onRetryGemini,
              icon: const Icon(Icons.auto_awesome_rounded, size: 17),
              label: Text(ctaLabel),
            ),
          ],
        ],
      ),
    );
  }
}

/// Thẻ so sánh ngang hàng kết quả giữa AI Nội bộ (Soil AI v2) và Gemini AI.
class AiComparisonCard extends StatelessWidget {
  final AiRecommendation internalAi;
  final GeminiMeta? geminiMeta;
  final VoidCallback? onRetryGemini;
  final bool isRetryingGemini;
  final bool isOfflineMode;

  const AiComparisonCard({
    super.key,
    required this.internalAi,
    this.geminiMeta,
    this.onRetryGemini,
    this.isRetryingGemini = false,
    this.isOfflineMode = false,
  });

  String _scoreText(double? score) =>
      score == null ? '--' : '${score.round()}/100';

  StatusTone _riskTone(String riskLevel) {
    final lower = riskLevel.toLowerCase();
    if (lower.contains('crit') || lower.contains('high')) return StatusTone.danger;
    if (lower.contains('med')) return StatusTone.warning;
    return StatusTone.optimal;
  }

  String _riskText(AiRecommendation rec) {
    if (rec.primaryRisk != null && rec.primaryRisk!.trim().isNotEmpty) {
      return rec.primaryRisk!.trim();
    }
    return rec.riskLevel;
  }

  @override
  Widget build(BuildContext context) {
    final gem = internalAi.geminiRecommendation;
    final intScore = internalAi.healthScore;
    final gemScore = gem?.healthScore;
    final int? delta = (intScore != null && gemScore != null)
        ? (intScore.round() - gemScore.round()).abs()
        : null;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        SurfaceCard(
          padding: const EdgeInsets.all(14),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                children: [
                  const Icon(
                    Icons.compare_arrows_rounded,
                    size: 18,
                    color: AppColors.botanical,
                  ),
                  const SizedBox(width: 8),
                  const Expanded(
                    child: Text(
                      'So sánh 2 mô hình AI',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ),
                  if (delta != null)
                    StatusPill(
                      label: 'Δ $delta điểm',
                      tone: delta <= 10 ? StatusTone.optimal : StatusTone.warning,
                    ),
                ],
              ),
              const SizedBox(height: 12),
              if (gem == null) ...[
                _SingleSideSummaryRow(
                  label: 'AI Nội bộ (Soil AI v2)',
                  scoreText: _scoreText(intScore),
                  riskLabel: _riskText(internalAi),
                  riskTone: _riskTone(internalAi.riskLevel),
                  profileName:
                      internalAi.soilProfile?.profileName ?? internalAi.overallTitle,
                ),
                const SizedBox(height: 12),
                GeminiStatusPlaceholderCard(
                  geminiMeta: geminiMeta,
                  onRetryGemini: onRetryGemini,
                  isRetryingGemini: isRetryingGemini,
                  isOfflineMode: isOfflineMode,
                ),
              ] else ...[
                Row(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Expanded(
                      child: _CompareColumn(
                        header: 'AI Nội bộ',
                        subHeader: 'Soil AI v2',
                        accent: AppColors.botanical,
                        rec: internalAi,
                      ),
                    ),
                    const SizedBox(width: 10),
                    Expanded(
                      child: _CompareColumn(
                        header: 'Gemini AI',
                        subHeader: geminiMeta?.model ?? 'Gemini',
                        accent: AppColors.water,
                        rec: gem,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                const Divider(height: 1, color: AppColors.border),
                const SizedBox(height: 10),
                _CompareSectionRow(
                  title: 'Top cây trồng gợi ý',
                  leftItems: internalAi.topCrops
                      .take(3)
                      .map((c) => '${c.cropNameVi} (${c.confidencePercent.round()}%)')
                      .toList(),
                  rightItems: gem.topCrops
                      .take(3)
                      .map((c) => '${c.cropNameVi} (${c.confidencePercent.round()}%)')
                      .toList(),
                ),
                const SizedBox(height: 10),
                _CompareSectionRow(
                  title: 'Phác đồ ưu tiên (Bước 1–3)',
                  leftItems: internalAi.actionPlan
                      .take(3)
                      .map((s) => '${s.step}. ${s.title}')
                      .toList(),
                  rightItems: gem.actionPlan
                      .take(3)
                      .map((s) => '${s.step}. ${s.title}')
                      .toList(),
                ),
                if (onRetryGemini != null && !isOfflineMode) ...[
                  const SizedBox(height: 10),
                  Align(
                    alignment: Alignment.centerRight,
                    child: TextButton.icon(
                      onPressed: isRetryingGemini ? null : onRetryGemini,
                      icon: const Icon(Icons.refresh_rounded, size: 16),
                      label: const Text('Phân tích lại Gemini'),
                    ),
                  ),
                ],
              ],
            ],
          ),
        ),
      ],
    );
  }
}

class _SingleSideSummaryRow extends StatelessWidget {
  final String label;
  final String scoreText;
  final String riskLabel;
  final StatusTone riskTone;
  final String profileName;

  const _SingleSideSummaryRow({
    required this.label,
    required this.scoreText,
    required this.riskLabel,
    required this.riskTone,
    required this.profileName,
  });

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.subtle,
        borderRadius: BorderRadius.circular(12),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  label,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
              Text(
                scoreText,
                style: const TextStyle(
                  fontSize: 16,
                  fontWeight: FontWeight.w700,
                  color: AppColors.botanical,
                  fontFeatures: AppTheme.tabularFigures,
                ),
              ),
            ],
          ),
          const SizedBox(height: 6),
          StatusPill(label: riskLabel, tone: riskTone),
          const SizedBox(height: 6),
          Text(
            profileName,
            style: const TextStyle(fontSize: 12.5, color: AppColors.inkSecondary),
          ),
        ],
      ),
    );
  }
}

class _CompareColumn extends StatelessWidget {
  final String header;
  final String subHeader;
  final Color accent;
  final AiRecommendation rec;

  const _CompareColumn({
    required this.header,
    required this.subHeader,
    required this.accent,
    required this.rec,
  });

  @override
  Widget build(BuildContext context) {
    final scoreStr =
        rec.healthScore == null ? '--' : '${rec.healthScore!.round()}/100';
    final stageScore = rec.stageSoilAnalysis?.stageScore;
    final lowerRisk = rec.riskLevel.toLowerCase();
    final tone = (lowerRisk.contains('crit') || lowerRisk.contains('high'))
        ? StatusTone.danger
        : (lowerRisk.contains('med') ? StatusTone.warning : StatusTone.optimal);

    return Container(
      padding: const EdgeInsets.all(11),
      decoration: BoxDecoration(
        color: AppColors.subtle,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: accent.withValues(alpha: 0.25)),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            header,
            style: TextStyle(
              fontSize: 13,
              fontWeight: FontWeight.w700,
              color: accent,
            ),
          ),
          Text(
            subHeader,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 11, color: AppColors.inkMuted),
          ),
          const SizedBox(height: 8),
          Text(
            scoreStr,
            style: const TextStyle(
              fontSize: 20,
              fontWeight: FontWeight.w800,
              color: AppColors.inkPrimary,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
          if (stageScore != null) ...[
            const SizedBox(height: 2),
            Text(
              'Giai đoạn: ${stageScore.round()}/100',
              style: const TextStyle(
                fontSize: 11.5,
                color: AppColors.inkSecondary,
                fontFeatures: AppTheme.tabularFigures,
              ),
            ),
          ],
          const SizedBox(height: 8),
          StatusPill(
            label: (rec.primaryRisk?.trim().isNotEmpty ?? false)
                ? humanizeSensorGuardText(rec.primaryRisk!.trim())
                : rec.riskLevel,
            tone: tone,
          ),
          if (rec.isNpkLocked) ...[
            const SizedBox(height: 6),
            const StatusPill(
              label: 'Tạm khóa NPK',
              tone: StatusTone.warning,
            ),
          ],
          const SizedBox(height: 8),
          Text(
            rec.soilProfile?.profileName ??
                rec.healthLabelVi ??
                humanizeSensorGuardText(rec.overallTitle),
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w600,
              color: AppColors.inkPrimary,
              height: 1.3,
            ),
          ),
        ],
      ),
    );
  }
}

class _CompareSectionRow extends StatelessWidget {
  final String title;
  final List<String> leftItems;
  final List<String> rightItems;

  const _CompareSectionRow({
    required this.title,
    required this.leftItems,
    required this.rightItems,
  });

  Widget _buildList(List<String> items) {
    if (items.isEmpty) {
      return const Text(
        'Không có dữ liệu',
        style: TextStyle(fontSize: 12, color: AppColors.inkMuted),
      );
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: items
          .map(
            (text) => Padding(
              padding: const EdgeInsets.only(bottom: 4),
              child: Text(
                '• $text',
                style: const TextStyle(
                  fontSize: 12,
                  color: AppColors.inkPrimary,
                  height: 1.35,
                ),
              ),
            ),
          )
          .toList(),
    );
  }

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          title,
          style: const TextStyle(
            fontSize: 12.5,
            fontWeight: FontWeight.w700,
            color: AppColors.inkSecondary,
          ),
        ),
        const SizedBox(height: 6),
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(child: _buildList(leftItems)),
            const SizedBox(width: 10),
            Expanded(child: _buildList(rightItems)),
          ],
        ),
      ],
    );
  }
}
