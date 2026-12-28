import 'package:flutter/material.dart';
import '../models/crop_season.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';

class StageSoilAnalysisCard extends StatelessWidget {
  final StageSoilAnalysis analysis;
  final CropSeasonSummary? activeSeason;
  final SoilHydraulicsSummary? hydraulics;
  final VoidCallback? onManageSeason;
  final ValueChanged<String>? onQuickTransitionStage;

  const StageSoilAnalysisCard({
    super.key,
    required this.analysis,
    this.activeSeason,
    this.hydraulics,
    this.onManageSeason,
    this.onQuickTransitionStage,
  });

  StatusTone _stageTone(String status) {
    switch (status.toUpperCase()) {
      case 'RISK':
        return StatusTone.danger;
      case 'ATTENTION':
      case 'WARNING':
        return StatusTone.warning;
      case 'UNKNOWN':
        return StatusTone.neutral;
      default:
        return StatusTone.optimal;
    }
  }

  @override
  Widget build(BuildContext context) {
    final tone = _stageTone(analysis.stageStatus);
    final palette = StatusPalette.of(tone);
    final suggestion = analysis.stageSuggestion ?? activeSeason?.stageSuggestion;
    final days = analysis.daysSincePlanting ?? activeSeason?.daysSincePlanting;

    return SurfaceCard(
      padding: const EdgeInsets.all(14),
      accentBorderLeft: palette.dot,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      'Phân tích đất theo giai đoạn · ${analysis.cropVi}',
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkSecondary,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      analysis.growthStageVi,
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w700,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                    if (activeSeason != null || days != null) ...[
                      const SizedBox(height: 3),
                      Text(
                        [
                          if (activeSeason != null) activeSeason!.seasonName,
                          if (activeSeason?.variety != null &&
                              activeSeason!.variety!.isNotEmpty)
                            'Giống ${activeSeason!.variety}',
                          if (days != null) 'Ngày thứ $days',
                        ].join(' · '),
                        style: const TextStyle(
                          fontSize: 12,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(width: 8),
              Column(
                crossAxisAlignment: CrossAxisAlignment.end,
                children: [
                  StatusPill(
                    label: '${analysis.stageScore.round()}/100',
                    tone: tone,
                  ),
                  if (onManageSeason != null) ...[
                    const SizedBox(height: 6),
                    InkWell(
                      key: const Key('stage-card-manage-btn'),
                      onTap: onManageSeason,
                      borderRadius: BorderRadius.circular(8),
                      child: const Padding(
                        padding: EdgeInsets.symmetric(horizontal: 6, vertical: 3),
                        child: Text(
                          'Đổi giai đoạn',
                          style: TextStyle(
                            fontSize: 12,
                            fontWeight: FontWeight.w700,
                            color: AppColors.botanical,
                          ),
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ],
          ),

          if (hydraulics != null && hydraulics!.usdaTextureVi.isNotEmpty) ...[
            const SizedBox(height: 10),
            Container(
              key: const Key('stage-hydraulics-bar'),
              width: double.infinity,
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
              decoration: BoxDecoration(
                color: AppColors.subtle,
                borderRadius: BorderRadius.circular(10),
              ),
              child: Text(
                () {
                  final envCtx = hydraulics!.envContext;
                  final sourceTag = envCtx == null
                      ? ''
                      : (envCtx.isFieldOverride
                          ? ' · Đất thực địa: ${SoilTypeCatalog.labelVi(envCtx.soilTextureOverride)}'
                          : ' · Tham chiếu GPS');
                  final targetPart = analysis.targetMoistureMaxPct > 0
                      ? ' · Mục tiêu ẩm: ${analysis.targetMoistureMinPct.toStringAsFixed(0)}–${analysis.targetMoistureMaxPct.toStringAsFixed(0)}%'
                      : '';
                  return 'Nền ${hydraulics!.usdaTextureVi} · FC ${hydraulics!.fcVolPct.toStringAsFixed(0)}% / WP ${hydraulics!.wpVolPct.toStringAsFixed(0)}%$sourceTag$targetPart';
                }(),
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w600,
                  color: AppColors.inkPrimary,
                  fontFeatures: AppTheme.tabularFigures,
                ),
              ),
            ),
          ],

          if (suggestion != null) ...[
            const SizedBox(height: 10),
            Container(
              key: const Key('stage-suggestion-box'),
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: suggestion.isAgeConflict
                    ? AppColors.warningBg
                    : AppColors.infoBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(
                  color: suggestion.isAgeConflict
                      ? AppColors.warningBorder
                      : AppColors.infoBorder,
                ),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    suggestion.isAgeConflict
                        ? 'Cảnh báo tuổi cây: ${suggestion.noteVi}'
                        : suggestion.noteVi,
                    style: TextStyle(
                      fontSize: 12.5,
                      color: suggestion.isAgeConflict
                          ? AppColors.warningInk
                          : AppColors.infoInk,
                      fontWeight: FontWeight.w600,
                      height: 1.35,
                    ),
                  ),
                  if (onQuickTransitionStage != null) ...[
                    const SizedBox(height: 6),
                    TextButton(
                      style: TextButton.styleFrom(
                        backgroundColor: AppColors.surface,
                        foregroundColor: AppColors.botanical,
                        padding: const EdgeInsets.symmetric(
                          horizontal: 10,
                          vertical: 5,
                        ),
                        minimumSize: const Size(0, 32),
                      ),
                      onPressed: () =>
                          onQuickTransitionStage!(suggestion.suggestedStage),
                      child: Text(
                        'Chuyển sang ${suggestion.suggestedStageVi}',
                        style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w700,
                        ),
                      ),
                    ),
                  ],
                ],
              ),
            ),
          ],

          if (analysis.stageWarnings.isNotEmpty) ...[
            const SizedBox(height: 10),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(10),
              decoration: BoxDecoration(
                color: AppColors.dangerBg,
                borderRadius: BorderRadius.circular(10),
                border: Border.all(color: AppColors.dangerBorder),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: analysis.stageWarnings
                    .map(
                      (w) => Padding(
                        padding: const EdgeInsets.only(bottom: 3),
                        child: Text(
                          '• $w',
                          style: const TextStyle(
                            fontSize: 12.5,
                            fontWeight: FontWeight.w600,
                            color: AppColors.dangerInk,
                            height: 1.35,
                          ),
                        ),
                      ),
                    )
                    .toList(),
              ),
            ),
          ],

          const SizedBox(height: 10),
          ...analysis.parameterChecks.map((chk) {
            final chkTone = _stageTone(chk.status);
            return Padding(
              padding: const EdgeInsets.only(bottom: 8),
              child: Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppColors.canvas,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.border),
                ),
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      children: [
                        Expanded(
                          child: Text(
                            chk.labelVi,
                            style: const TextStyle(
                              fontSize: 12.5,
                              fontWeight: FontWeight.w700,
                              color: AppColors.inkPrimary,
                            ),
                          ),
                        ),
                        StatusPill(label: chk.statusVi, tone: chkTone),
                      ],
                    ),
                    const SizedBox(height: 4),
                    Text(
                      'Thực đo: ${chk.currentText}  •  Chuẩn: ${chk.targetText}',
                      style: const TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: AppColors.inkSecondary,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                    if (chk.noteVi.isNotEmpty) ...[
                      const SizedBox(height: 3),
                      Text(
                        chk.noteVi,
                        style: const TextStyle(
                          fontSize: 12,
                          color: AppColors.inkSecondary,
                          height: 1.35,
                        ),
                      ),
                    ],
                  ],
                ),
              ),
            );
          }),

          if (analysis.npkDisclaimerVi.isNotEmpty) ...[
            const SizedBox(height: 2),
            Text(
              analysis.npkDisclaimerVi,
              style: const TextStyle(
                fontSize: 11,
                fontStyle: FontStyle.italic,
                color: AppColors.inkMuted,
                height: 1.35,
              ),
            ),
          ],
        ],
      ),
    );
  }
}
