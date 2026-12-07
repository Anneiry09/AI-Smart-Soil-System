import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../models/ai_recommendation.dart';
import '../theme/app_theme.dart';

String actionStepKey(ActionStep step) => '${step.step}::${step.title}';

StatusTone _riskTone(String riskLevel) {
  final lower = riskLevel.toLowerCase();
  if (lower.contains('crit') || lower.contains('high')) return StatusTone.danger;
  if (lower.contains('med')) return StatusTone.warning;
  return StatusTone.optimal;
}

StatusTone _profileTone(String code) {
  const dangerCodes = {
    'DAT_CHUA_MAN',
    'DAT_NGHI_PHEN',
    'DAT_NHIEM_MAN',
    'DAT_CHUA_MANH',
    'DAT_KIEM_CAO',
  };
  const warnCodes = {
    'DAT_BAC_MAU_CHUA',
    'DAT_CHUA_NHE',
    'DAT_HOI_KIEM',
    'DAT_BAC_MAU',
  };
  if (dangerCodes.contains(code)) return StatusTone.danger;
  if (warnCodes.contains(code)) return StatusTone.warning;
  return StatusTone.optimal;
}

class AiHardwareErrorBox extends StatelessWidget {
  final AiRecommendation recommendation;

  const AiHardwareErrorBox({super.key, required this.recommendation});

  @override
  Widget build(BuildContext context) {
    return Container(
      decoration: BoxDecoration(
        color: AppColors.dangerBg,
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: AppColors.dangerBorder),
      ),
      padding: const EdgeInsets.all(16),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          const Icon(Icons.warning_amber_rounded, color: AppColors.dangerDot, size: 24),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  recommendation.overallTitle,
                  style: const TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.w700,
                    color: AppColors.dangerInk,
                  ),
                ),
                const SizedBox(height: 4),
                const Text(
                  'Hệ thống tạm dừng khuyến nghị AI để tránh đưa ra gợi ý sai lệch khi cảm biến gặp sự cố.',
                  style: TextStyle(fontSize: 13, color: AppColors.inkPrimary, height: 1.4),
                ),
                if (recommendation.faultReasons.isNotEmpty) ...[
                  const SizedBox(height: 8),
                  ...recommendation.faultReasons.map(
                    (r) => Padding(
                      padding: const EdgeInsets.only(bottom: 4),
                      child: Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text('– ', style: TextStyle(color: AppColors.dangerInk, fontWeight: FontWeight.w700)),
                          Expanded(
                            child: Text(
                              r,
                              style: const TextStyle(fontSize: 12.5, color: AppColors.dangerInk),
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
        ],
      ),
    );
  }
}

String _riskLabelVi(String? primaryRisk, String riskLevel) {
  if (primaryRisk != null && primaryRisk.trim().isNotEmpty) return primaryRisk.trim();
  final lower = riskLevel.toLowerCase();
  if (lower.contains('crit') || lower.contains('high')) return 'Rủi ro cao';
  if (lower.contains('med')) return 'Cần lưu ý';
  return 'Thổ nhưỡng ổn định';
}

class AiHeroSummaryCard extends StatelessWidget {
  final AiRecommendation recommendation;

  const AiHeroSummaryCard({super.key, required this.recommendation});

  @override
  Widget build(BuildContext context) {
    final score = (recommendation.healthScore ?? 0).clamp(0.0, 100.0);
    final scoreInt = score.round();
    final Color scoreColor = scoreInt >= 75
        ? AppColors.optimalDot
        : (scoreInt >= 45 ? AppColors.warningDot : AppColors.dangerDot);
    final Color scoreInk = scoreInt >= 75
        ? AppColors.optimalInk
        : (scoreInt >= 45 ? AppColors.warningInk : AppColors.dangerInk);
    final riskLabel = _riskLabelVi(recommendation.primaryRisk, recommendation.riskLevel);
    final profile = recommendation.soilProfile;

    return SurfaceCard(
      padding: const EdgeInsets.all(16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              SizedBox(
                width: 84,
                height: 84,
                child: CustomPaint(
                  painter: _ScoreRingPainter(
                    progress: score / 100.0,
                    activeColor: scoreColor,
                    trackColor: AppColors.subtle,
                  ),
                  child: Center(
                    child: Column(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        Text(
                          recommendation.healthScore != null ? '$scoreInt' : '--',
                          style: TextStyle(
                            fontSize: 24,
                            fontWeight: FontWeight.w700,
                            height: 1.0,
                            color: scoreInk,
                            fontFeatures: AppTheme.tabularFigures,
                          ),
                        ),
                        const SizedBox(height: 2),
                        const Text(
                          '/ 100',
                          style: TextStyle(
                            fontSize: 11,
                            fontWeight: FontWeight.w600,
                            color: AppColors.inkMuted,
                            fontFeatures: AppTheme.tabularFigures,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
              const SizedBox(width: 16),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    StatusPill(
                      label: riskLabel,
                      tone: _riskTone(recommendation.riskLevel),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      recommendation.overallTitle,
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                        height: 1.3,
                      ),
                    ),
                    if (recommendation.overallSummary.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      Text(
                        recommendation.overallSummary,
                        style: const TextStyle(
                          fontSize: 13,
                          color: AppColors.inkSecondary,
                          height: 1.45,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            ],
          ),
          if (profile != null) ...[
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 14),
              child: Divider(),
            ),
            _SoilProfileBand(profile: profile),
          ],
        ],
      ),
    );
  }
}

class _SoilProfileBand extends StatelessWidget {
  final SoilProfileSummary profile;

  const _SoilProfileBand({required this.profile});

  @override
  Widget build(BuildContext context) {
    final tone = _profileTone(profile.profileCode);
    final palette = StatusPalette.of(tone);
    final levelText = tone == StatusTone.danger
        ? 'Rủi ro cao'
        : (tone == StatusTone.warning ? 'Cần lưu ý' : 'Thuận lợi');

    return Container(
      decoration: BoxDecoration(
        color: AppColors.canvas,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(12),
        child: Container(
          decoration: BoxDecoration(
            border: Border(left: BorderSide(color: palette.dot, width: 3.5)),
          ),
          padding: const EdgeInsets.all(12),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  const Expanded(
                    child: Text(
                      'Đặc tính đất dự đoán',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkSecondary,
                      ),
                    ),
                  ),
                  StatusPill(label: levelText, tone: tone),
                ],
              ),
              const SizedBox(height: 6),
              Text(
                profile.profileName,
                style: TextStyle(
                  fontSize: 14.5,
                  fontWeight: FontWeight.w700,
                  color: palette.ink,
                ),
              ),
              if (profile.commonMatch.isNotEmpty) ...[
                const SizedBox(height: 3),
                Text(
                  profile.commonMatch,
                  style: const TextStyle(fontSize: 12.5, color: AppColors.inkSecondary, height: 1.4),
                ),
              ],
              if (profile.tags.isNotEmpty) ...[
                const SizedBox(height: 8),
                Wrap(
                  spacing: 6,
                  runSpacing: 6,
                  children: profile.tags
                      .map(
                        (tag) => Container(
                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                          decoration: BoxDecoration(
                            color: AppColors.subtle,
                            borderRadius: BorderRadius.circular(999),
                            border: Border.all(color: AppColors.border),
                          ),
                          child: Text(
                            tag,
                            style: const TextStyle(
                              fontSize: 11.5,
                              fontWeight: FontWeight.w600,
                              color: AppColors.inkSecondary,
                            ),
                          ),
                        ),
                      )
                      .toList(),
                ),
              ],
              if (profile.measurementWarnings.isNotEmpty) ...[
                const SizedBox(height: 8),
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(8),
                  decoration: BoxDecoration(
                    color: AppColors.warningBg,
                    borderRadius: BorderRadius.circular(8),
                    border: Border.all(color: AppColors.warningBorder),
                  ),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: profile.measurementWarnings
                        .map(
                          (w) => Text(
                            w,
                            style: const TextStyle(fontSize: 12, color: AppColors.warningInk),
                          ),
                        )
                        .toList(),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
    );
  }
}

class AiActionAndCropsSection extends StatelessWidget {
  final AiRecommendation recommendation;
  final Set<String> completedStepKeys;
  final ValueChanged<String> onToggleStep;

  const AiActionAndCropsSection({
    super.key,
    required this.recommendation,
    required this.completedStepKeys,
    required this.onToggleStep,
  });

  @override
  Widget build(BuildContext context) {
    final steps = recommendation.actionPlan;
    final doneCount = steps.where((s) => completedStepKeys.contains(actionStepKey(s))).length;
    final crops = recommendation.topCrops;

    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        if (steps.isNotEmpty) ...[
          SurfaceCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Icon(Icons.checklist_rounded, color: AppColors.warningDot, size: 20),
                    const SizedBox(width: 8),
                    const Expanded(
                      child: Text(
                        'Phác đồ xử lý ưu tiên',
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                    ),
                    StatusPill(
                      label: '$doneCount/${steps.length} xong',
                      tone: doneCount == steps.length ? StatusTone.optimal : StatusTone.info,
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                const Text(
                  'Chạm vào từng bước để đánh dấu đã hoàn thành',
                  style: TextStyle(fontSize: 12.5, color: AppColors.inkSecondary),
                ),
                const SizedBox(height: 12),
                ...steps.map((step) {
                  final key = actionStepKey(step);
                  final isDone = completedStepKeys.contains(key);
                  final tone = step.priority == 'KHAN_CAP'
                      ? StatusTone.danger
                      : (step.priority == 'THEO_DOI' ? StatusTone.info : StatusTone.optimal);

                  return Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: InkWell(
                      borderRadius: BorderRadius.circular(12),
                      onTap: () => onToggleStep(key),
                      child: Container(
                        padding: const EdgeInsets.all(12),
                        decoration: BoxDecoration(
                          color: isDone ? AppColors.optimalBg : AppColors.canvas,
                          borderRadius: BorderRadius.circular(12),
                          border: Border.all(
                            color: isDone ? AppColors.optimalBorder : AppColors.border,
                          ),
                        ),
                        child: Row(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Container(
                              width: 26,
                              height: 26,
                              alignment: Alignment.center,
                              decoration: BoxDecoration(
                                color: isDone ? AppColors.botanical : AppColors.infoBg,
                                shape: BoxShape.circle,
                                border: Border.all(
                                  color: isDone ? AppColors.botanical : AppColors.infoBorder,
                                ),
                              ),
                              child: isDone
                                  ? const Icon(Icons.check, size: 15, color: Colors.white)
                                  : Text(
                                      '${step.step}',
                                      style: const TextStyle(
                                        fontSize: 12,
                                        fontWeight: FontWeight.w700,
                                        color: AppColors.infoInk,
                                        fontFeatures: AppTheme.tabularFigures,
                                      ),
                                    ),
                            ),
                            const SizedBox(width: 10),
                            Expanded(
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Wrap(
                                    spacing: 6,
                                    runSpacing: 4,
                                    crossAxisAlignment: WrapCrossAlignment.center,
                                    children: [
                                      if (step.priorityVi.isNotEmpty)
                                        StatusPill(label: step.priorityVi, tone: tone),
                                      Text(
                                        step.title,
                                        style: TextStyle(
                                          fontSize: 13.5,
                                          fontWeight: FontWeight.w700,
                                          color: isDone ? AppColors.inkSecondary : AppColors.inkPrimary,
                                          decoration: isDone ? TextDecoration.lineThrough : null,
                                        ),
                                      ),
                                    ],
                                  ),
                                  if (step.detail.isNotEmpty) ...[
                                    const SizedBox(height: 4),
                                    Text(
                                      step.detail,
                                      style: TextStyle(
                                        fontSize: 12.5,
                                        color: AppColors.inkSecondary,
                                        height: 1.45,
                                        decoration: isDone ? TextDecoration.lineThrough : null,
                                      ),
                                    ),
                                  ],
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                    ),
                  );
                }),
              ],
            ),
          ),
          const SizedBox(height: 14),
        ],
        if (crops.isNotEmpty)
          SurfaceCard(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Row(
                  children: [
                    Icon(Icons.spa_outlined, color: AppColors.botanical, size: 20),
                    SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        'Cây trồng phù hợp nhất',
                        style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                    ),
                  ],
                ),
                if (recommendation.prerequisiteNote != null &&
                    recommendation.prerequisiteNote!.isNotEmpty) ...[
                  const SizedBox(height: 10),
                  Container(
                    width: double.infinity,
                    padding: const EdgeInsets.all(10),
                    decoration: BoxDecoration(
                      color: AppColors.warningBg,
                      borderRadius: BorderRadius.circular(10),
                      border: Border.all(color: AppColors.warningBorder),
                    ),
                    child: Row(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        const Icon(Icons.shield_outlined, size: 16, color: AppColors.warningDot),
                        const SizedBox(width: 8),
                        Expanded(
                          child: Text(
                            recommendation.prerequisiteNote!,
                            style: const TextStyle(fontSize: 12.5, color: AppColors.warningInk),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
                const SizedBox(height: 12),
                ...crops.take(3).toList().asMap().entries.map((entry) {
                  final idx = entry.key;
                  final crop = entry.value;
                  final pct = crop.confidencePercent.clamp(0.0, 100.0);
                  return Padding(
                    padding: EdgeInsets.only(bottom: idx == crops.take(3).length - 1 ? 0 : 10),
                    child: Container(
                      padding: const EdgeInsets.all(12),
                      decoration: BoxDecoration(
                        color: AppColors.canvas,
                        borderRadius: BorderRadius.circular(12),
                        border: Border.all(color: AppColors.border),
                      ),
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Row(
                            children: [
                              StatusPill(label: '#${idx + 1}', tone: StatusTone.info),
                              const SizedBox(width: 8),
                              Expanded(
                                child: Text(
                                  crop.cropNameVi,
                                  style: const TextStyle(
                                    fontSize: 14,
                                    fontWeight: FontWeight.w700,
                                    color: AppColors.inkPrimary,
                                  ),
                                ),
                              ),
                              Text(
                                '${pct.toStringAsFixed(1)}%',
                                style: const TextStyle(
                                  fontSize: 13.5,
                                  fontWeight: FontWeight.w700,
                                  color: AppColors.botanical,
                                  fontFeatures: AppTheme.tabularFigures,
                                ),
                              ),
                            ],
                          ),
                          const SizedBox(height: 8),
                          ClipRRect(
                            borderRadius: BorderRadius.circular(999),
                            child: LinearProgressIndicator(
                              value: (pct / 100.0).clamp(0.06, 1.0),
                              minHeight: 6,
                              backgroundColor: AppColors.subtle,
                              valueColor: const AlwaysStoppedAnimation<Color>(AppColors.botanical),
                            ),
                          ),
                        ],
                      ),
                    ),
                  );
                }),
              ],
            ),
          ),
      ],
    );
  }
}

class AiPillarsExpansionCard extends StatelessWidget {
  final List<SoilPillar> pillars;

  const AiPillarsExpansionCard({super.key, required this.pillars});

  @override
  Widget build(BuildContext context) {
    if (pillars.isEmpty) return const SizedBox.shrink();

    final rows = <Widget>[];
    for (int i = 0; i < pillars.length; i += 2) {
      final left = pillars[i];
      final right = i + 1 < pillars.length ? pillars[i + 1] : null;
      rows.add(
        Row(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Expanded(child: _PillarTile(pillar: left)),
            const SizedBox(width: 10),
            Expanded(
              child: right != null ? _PillarTile(pillar: right) : const SizedBox.shrink(),
            ),
          ],
        ),
      );
      if (i + 2 < pillars.length) {
        rows.add(const SizedBox(height: 10));
      }
    }

    return SurfaceCard(
      padding: EdgeInsets.zero,
      child: Theme(
        data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          initiallyExpanded: false,
          tilePadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          leading: const Icon(Icons.biotech_outlined, color: AppColors.water, size: 20),
          title: const Text(
            'Phân tích chi tiết: 4 trụ cột đất',
            style: TextStyle(
              fontSize: 14.5,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          subtitle: const Text(
            'Chạm để xem đánh giá từng nhóm chỉ số',
            style: TextStyle(fontSize: 12, color: AppColors.inkSecondary),
          ),
          children: rows,
        ),
      ),
    );
  }
}

class _PillarTile extends StatelessWidget {
  final SoilPillar pillar;

  const _PillarTile({required this.pillar});

  @override
  Widget build(BuildContext context) {
    final tone = pillar.status == 'NGUY_HIEM'
        ? StatusTone.danger
        : (pillar.status == 'CANH_BAO' ? StatusTone.warning : StatusTone.optimal);

    return Container(
      padding: const EdgeInsets.all(12),
      decoration: BoxDecoration(
        color: AppColors.canvas,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            pillar.title,
            style: const TextStyle(
              fontSize: 12.5,
              fontWeight: FontWeight.w600,
              color: AppColors.inkSecondary,
            ),
          ),
          const SizedBox(height: 6),
          Text(
            pillar.valueText,
            style: const TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
          const SizedBox(height: 6),
          StatusPill(label: pillar.statusVi, tone: tone),
          if (pillar.shortNote.isNotEmpty) ...[
            const SizedBox(height: 6),
            Text(
              pillar.shortNote,
              style: const TextStyle(fontSize: 11.5, color: AppColors.inkSecondary, height: 1.35),
            ),
          ],
        ],
      ),
    );
  }
}

class _ScoreRingPainter extends CustomPainter {
  final double progress;
  final Color activeColor;
  final Color trackColor;

  const _ScoreRingPainter({
    required this.progress,
    required this.activeColor,
    required this.trackColor,
  });

  @override
  void paint(Canvas canvas, Size size) {
    const strokeWidth = 7.0;
    final center = Offset(size.width / 2, size.height / 2);
    final radius = (math.min(size.width, size.height) - strokeWidth) / 2;

    final trackPaint = Paint()
      ..color = trackColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = strokeWidth;

    final progressPaint = Paint()
      ..color = activeColor
      ..style = PaintingStyle.stroke
      ..strokeWidth = strokeWidth
      ..strokeCap = StrokeCap.round;

    canvas.drawCircle(center, radius, trackPaint);
    canvas.drawArc(
      Rect.fromCircle(center: center, radius: radius),
      -math.pi / 2,
      2 * math.pi * progress.clamp(0.0, 1.0),
      false,
      progressPaint,
    );
  }

  @override
  bool shouldRepaint(covariant _ScoreRingPainter oldDelegate) {
    return oldDelegate.progress != progress || oldDelegate.activeColor != activeColor;
  }
}

/// Widget tổng hợp giữ tên AiDiagnosisCard để tương thích với các vị trí gọi đơn lẻ.
class AiDiagnosisCard extends StatelessWidget {
  final AiRecommendation recommendation;
  final Set<String> completedStepKeys;
  final ValueChanged<String>? onToggleStep;

  const AiDiagnosisCard({
    super.key,
    required this.recommendation,
    this.completedStepKeys = const {},
    this.onToggleStep,
  });

  @override
  Widget build(BuildContext context) {
    if (recommendation.isHardwareError) {
      return AiHardwareErrorBox(recommendation: recommendation);
    }
    return Column(
      crossAxisAlignment: CrossAxisAlignment.stretch,
      children: [
        AiHeroSummaryCard(recommendation: recommendation),
        const SizedBox(height: 14),
        AiActionAndCropsSection(
          recommendation: recommendation,
          completedStepKeys: completedStepKeys,
          onToggleStep: onToggleStep ?? (_) {},
        ),
        if (recommendation.pillars.isNotEmpty) ...[
          const SizedBox(height: 14),
          AiPillarsExpansionCard(pillars: recommendation.pillars),
        ],
      ],
    );
  }
}
