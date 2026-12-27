import 'dart:math' as math;
import 'package:flutter/material.dart';
import '../models/ai_recommendation.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';

String actionStepKey(ActionStep step) => '${step.step}::${step.title}';

const Map<String, String> _npkLockReasonLabelsVi = {
  'DROUGHT_BELOW_WP': 'đất đang khô hạn dưới điểm héo',
  'ACID_TOXICITY': 'đất chua nặng gây khóa dưỡng chất',
  'SALINITY_EXCESS': 'đất nhiễm mặn / muối hòa tan cao',
};

StatusTone _resolveScoreTone(double score, String riskLevel) {
  final riskTone = _riskTone(riskLevel);
  final lower = riskLevel.toLowerCase();
  if (lower.contains('crit') || lower.contains('high')) return StatusTone.danger;
  if (lower.contains('med')) return StatusTone.warning;
  if (lower.contains('low')) {
    final s = score.round();
    if (s >= 75) return StatusTone.optimal;
    if (s >= 45) return StatusTone.warning;
    return StatusTone.danger;
  }
  return riskTone;
}

class AiSensorGuardBanner extends StatelessWidget {
  final AiRecommendation recommendation;

  const AiSensorGuardBanner({super.key, required this.recommendation});

  @override
  Widget build(BuildContext context) {
    if (!recommendation.hasSensorGuardAnomaly) {
      return const SizedBox.shrink();
    }
    final sg = recommendation.sensorGuard;
    final anom = recommendation.anomalyDetection;
    final statusTitle = sensorGuardStatusLabelVi(sg?.status ?? anom?.guardStatus);
    final parts = <String>[];
    if (sg != null && sg.windowSize >= 2) {
      final confPct = (sg.confidence * 100).round();
      parts.add('Phát hiện trên chuỗi ${sg.windowSize} mẫu đo (độ tin cậy $confPct%).');
    }
    parts.add(
      'Kiểm tra dây cắm đầu dò, rút que cắm lại vị trí khác và đo lại trước khi tưới hoặc bón phân.',
    );

    return Container(
      key: const Key('ai-sensor-guard-banner'),
      decoration: BoxDecoration(
        color: AppColors.dangerBg,
        borderRadius: BorderRadius.circular(14),
        border: Border.all(color: AppColors.dangerBorder),
      ),
      child: ClipRRect(
        borderRadius: BorderRadius.circular(14),
        child: Container(
          decoration: const BoxDecoration(
            border: Border(left: BorderSide(color: AppColors.dangerDot, width: 4)),
          ),
          padding: const EdgeInsets.all(13),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Icon(
                Icons.sensors_off_rounded,
                color: AppColors.dangerDot,
                size: 22,
              ),
              const SizedBox(width: 10),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      statusTitle,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.w700,
                        color: AppColors.dangerInk,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      parts.join(' '),
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.inkPrimary,
                        height: 1.4,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}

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
  if (primaryRisk != null && primaryRisk.trim().isNotEmpty) {
    return humanizeSensorGuardText(primaryRisk.trim());
  }
  final lower = riskLevel.toLowerCase();
  if (lower.contains('crit') || lower.contains('high')) return 'Rủi ro cao';
  if (lower.contains('med')) return 'Cần lưu ý';
  return 'Thổ nhưỡng ổn định';
}

String _buildNpkLockText(AiRecommendation rec) {
  final stageReason = rec.stageSoilAnalysis?.npkLockReasonVi?.trim();
  if (stageReason != null && stageReason.isNotEmpty) return stageReason;
  final codes = rec.diagnosticFacts?.npkLockReasonCodes ?? const <String>[];
  final reasons = codes
      .map((c) => _npkLockReasonLabelsVi[c])
      .whereType<String>()
      .toList(growable: false);
  if (reasons.isNotEmpty) {
    return 'Tạm khóa bón phân NPK vì ${reasons.join('; ')}.';
  }
  return 'Tạm khóa bón phân NPK cho đến khi xử lý xong yếu tố giới hạn của đất.';
}

String _formatAdvisoryVi(AiRecommendation rec) {
  final raw = rec.confidenceAdvisoryVi?.trim() ?? '';
  if (raw.isEmpty) return '';
  final ov = rec.soilHydraulics?.envContext?.soilTextureOverride;
  if (ov != null && ov.isNotEmpty) {
    return raw.replaceAll('($ov)', '(${SoilTypeCatalog.labelVi(ov)})');
  }
  return raw;
}

class AiHeroSummaryCard extends StatelessWidget {
  final AiRecommendation recommendation;

  const AiHeroSummaryCard({super.key, required this.recommendation});

  @override
  Widget build(BuildContext context) {
    final score = (recommendation.healthScore ?? 0).clamp(0.0, 100.0);
    final scoreInt = score.round();
    final scoreTone = _resolveScoreTone(score, recommendation.riskLevel);
    final scorePalette = StatusPalette.of(scoreTone);
    final Color scoreColor = scorePalette.dot;
    final Color scoreInk = scorePalette.ink;
    final riskLabel = _riskLabelVi(recommendation.primaryRisk, recommendation.riskLevel);
    final displayTitle = humanizeSensorGuardText(recommendation.overallTitle);
    final displaySummary = humanizeSensorGuardText(recommendation.overallSummary);
    final healthLabelVi = recommendation.healthLabelVi?.trim();
    final showHealthLabel = healthLabelVi != null &&
        healthLabelVi.isNotEmpty &&
        healthLabelVi != displayTitle;
    final advisoryText = _formatAdvisoryVi(recommendation);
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
                key: const Key('ai-score-ring-box'),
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
                          key: const Key('ai-score-num-text'),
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
                      displayTitle,
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                        height: 1.3,
                      ),
                    ),
                    if (showHealthLabel) ...[
                      const SizedBox(height: 4),
                      Text(
                        healthLabelVi,
                        key: const Key('ai-health-label-vi'),
                        style: TextStyle(
                          fontSize: 12.5,
                          fontWeight: FontWeight.w600,
                          color: scoreInk,
                          height: 1.35,
                        ),
                      ),
                    ],
                    if (displaySummary.isNotEmpty) ...[
                      const SizedBox(height: 4),
                      Text(
                        displaySummary,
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
          if (recommendation.isNpkLocked) ...[
            const SizedBox(height: 10),
            Container(
              key: const Key('ai-npk-lock-banner'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
              decoration: BoxDecoration(
                color: AppColors.warningBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: AppColors.warningBorder),
              ),
              child: Row(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  const Icon(
                    Icons.lock_outline_rounded,
                    size: 16,
                    color: AppColors.warningDot,
                  ),
                  const SizedBox(width: 7),
                  Expanded(
                    child: Text(
                      _buildNpkLockText(recommendation),
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w600,
                        color: AppColors.warningInk,
                        height: 1.35,
                      ),
                    ),
                  ),
                ],
              ),
            ),
          ],
          if (profile != null) ...[
            const Padding(
              padding: EdgeInsets.symmetric(vertical: 14),
              child: Divider(),
            ),
            _SoilProfileBand(profile: profile),
          ],
          if (advisoryText.isNotEmpty) ...[
            const SizedBox(height: 12),
            Row(
              key: const Key('ai-confidence-advisory'),
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Padding(
                  padding: EdgeInsets.only(top: 1),
                  child: Icon(
                    Icons.info_outline_rounded,
                    size: 15,
                    color: AppColors.inkMuted,
                  ),
                ),
                const SizedBox(width: 6),
                Expanded(
                  child: Text(
                    advisoryText,
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.inkSecondary,
                      height: 1.4,
                    ),
                  ),
                ),
              ],
            ),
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
                            humanizeSensorGuardText(w),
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
                                        humanizeSensorGuardText(step.title),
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
                                      humanizeSensorGuardText(step.detail),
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

class AiMeasurementMetadataExpansionCard extends StatelessWidget {
  final MeasurementMetadata metadata;

  const AiMeasurementMetadataExpansionCard({
    super.key,
    required this.metadata,
  });

  @override
  Widget build(BuildContext context) {
    final isOverride =
        metadata.textureSource == 'field_override' &&
        (metadata.soilTextureOverride?.isNotEmpty ?? false);
    final texSummary = isOverride
        ? 'Đất thực địa: ${SoilTypeCatalog.labelVi(metadata.soilTextureOverride)}'
        : 'Tham chiếu theo GPS khu vực';
    final subtitleText = metadata.drySoilEcArtifactRisk
        ? '$texSummary · Lưu ý đất khô dễ tụt ảo EC'
        : texSummary;
    final distText = metadata.distanceKm != null
        ? ' (cách tâm lưới ${metadata.distanceKm!.toStringAsFixed(1)} km)'
        : '';
    final npkLabText = metadata.npkIsLabVerified
        ? 'Đã xác thực bằng mẫu phòng thí nghiệm'
        : 'Chưa có mẫu phòng thí nghiệm (NPK que đo chỉ để tham khảo)';
    final soilOvText =
        metadata.soilTextureOverridden ? 'Đã chọn thủ công' : 'Tự động theo GPS';

    return SurfaceCard(
      key: const Key('ai-measurement-metadata-card'),
      padding: EdgeInsets.zero,
      child: Theme(
        data: Theme.of(context).copyWith(dividerColor: Colors.transparent),
        child: ExpansionTile(
          key: const Key('ai-meas-meta-expansion'),
          initiallyExpanded: false,
          tilePadding: const EdgeInsets.symmetric(horizontal: 16, vertical: 4),
          childrenPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          leading: const Icon(
            Icons.verified_outlined,
            color: AppColors.water,
            size: 20,
          ),
          title: const Text(
            'Minh bạch nguồn đo & chuẩn cảm biến',
            style: TextStyle(
              fontSize: 14,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          subtitle: Text(
            subtitleText,
            maxLines: 1,
            overflow: TextOverflow.ellipsis,
            style: const TextStyle(fontSize: 12, color: AppColors.inkSecondary),
          ),
          children: [
            _MetadataRow(
              title: '1. Cảm biến đo tại chỗ',
              body: [
                if (metadata.vwcNoteVi?.isNotEmpty ?? false) metadata.vwcNoteVi!,
                if (metadata.ecNoteVi?.isNotEmpty ?? false) metadata.ecNoteVi!,
              ].join(' '),
            ),
            if (metadata.drySoilEcArtifactRisk) ...[
              const SizedBox(height: 8),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(9),
                decoration: BoxDecoration(
                  color: AppColors.warningBg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.warningBorder),
                ),
                child: const Text(
                  'Cảnh báo đo lúc đất khô: Độ ẩm đang rất thấp nên chỉ số EC có thể tụt thấp hơn thực tế; nên tưới ẩm ổn định rồi đo đối chiếu lại.',
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: AppColors.warningInk,
                    height: 1.35,
                  ),
                ),
              ),
            ],
            const SizedBox(height: 8),
            _MetadataRow(
              title: '2. Nền đất tham chiếu',
              body:
                  '$texSummary$distText.${metadata.mapNoteVi?.isNotEmpty == true ? ' ${metadata.mapNoteVi}' : ''}',
            ),
            const SizedBox(height: 8),
            _MetadataRow(
              title: '3. Xác thực bổ sung',
              body: 'Mẫu NPK: $npkLabText · Loại đất: $soilOvText.',
            ),
          ],
        ),
      ),
    );
  }
}

class _MetadataRow extends StatelessWidget {
  final String title;
  final String body;

  const _MetadataRow({required this.title, required this.body});

  @override
  Widget build(BuildContext context) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(10),
      decoration: BoxDecoration(
        color: AppColors.canvas,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Text(
            title,
            style: const TextStyle(
              fontSize: 12,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          const SizedBox(height: 3),
          Text(
            body,
            style: const TextStyle(
              fontSize: 12,
              color: AppColors.inkSecondary,
              height: 1.4,
            ),
          ),
        ],
      ),
    );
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
        if (recommendation.hasSensorGuardAnomaly) ...[
          AiSensorGuardBanner(recommendation: recommendation),
          const SizedBox(height: 12),
        ],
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
        if (recommendation.measurementMetadata != null) ...[
          const SizedBox(height: 14),
          AiMeasurementMetadataExpansionCard(
            metadata: recommendation.measurementMetadata!,
          ),
        ],
      ],
    );
  }
}
