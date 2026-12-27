import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/ai_recommendation.dart';
import '../models/offline_models.dart';
import '../models/soil_data.dart';
import '../models/zone_map_summary.dart';
import '../theme/app_theme.dart';
import '../utils/farmer_labels.dart';
import '../utils/offline_soil_preview.dart';
import '../widgets/ai_comparison_card.dart';
import '../widgets/ai_diagnosis_card.dart';
import '../widgets/ai_provider_switcher.dart';
import '../widgets/stage_soil_analysis_card.dart';

class OverviewTab extends StatelessWidget {
  final SoilData? latestData;
  final AiRecommendation? aiRecommendation;
  final bool isLoading;
  final String? errorMessage;
  final bool isAutoRefresh;
  final bool hasActiveDevice;
  final bool hasHistoricalData;
  final VoidCallback? onPairDevice;
  final Set<String> completedActionKeys;
  final ValueChanged<String> onToggleActionStep;
  final Future<void> Function() onRefresh;
  final OfflineBatchRecord? latestOfflineBatch;
  final bool isOfflineMode;
  final VoidCallback? onOpenOfflineQueue;
  final FarmZoneItem? activeZone;
  final VoidCallback? onEditZoneCrop;
  final VoidCallback? onManageSeasons;
  final ValueChanged<String>? onQuickTransitionStage;
  final AiProviderMode aiProviderMode;
  final ValueChanged<AiProviderMode>? onAiProviderModeChanged;
  final VoidCallback? onRetryGeminiAnalysis;
  final bool isRetryingGemini;

  const OverviewTab({
    super.key,
    required this.latestData,
    required this.aiRecommendation,
    required this.isLoading,
    required this.errorMessage,
    required this.isAutoRefresh,
    this.hasActiveDevice = true,
    this.hasHistoricalData = false,
    this.onPairDevice,
    required this.completedActionKeys,
    required this.onToggleActionStep,
    required this.onRefresh,
    this.latestOfflineBatch,
    this.isOfflineMode = false,
    this.onOpenOfflineQueue,
    this.activeZone,
    this.onEditZoneCrop,
    this.onManageSeasons,
    this.onQuickTransitionStage,
    this.aiProviderMode = AiProviderMode.internal,
    this.onAiProviderModeChanged,
    this.onRetryGeminiAnalysis,
    this.isRetryingGemini = false,
  });

  Widget _buildOfflinePreviewCard(OfflineBatchRecord batch) {
    final preview = evaluateBasicAgronomicPreview(batch.calibratedPreview);
    final cal = batch.calibratedPreview;

    String fmt(String key, int digits) {
      final v = cal[key];
      if (v == null || !v.isFinite) return '--';
      return v.toStringAsFixed(digits);
    }

    final ({String label, StatusTone tone}) statusPill = switch (batch.status) {
      OfflineBatchStatus.pending => (label: 'Chờ đồng bộ', tone: StatusTone.warning),
      OfflineBatchStatus.syncing => (label: 'Đang đồng bộ', tone: StatusTone.info),
      OfflineBatchStatus.synced => (label: 'Đã đồng bộ', tone: StatusTone.optimal),
      OfflineBatchStatus.rejectedOwnership => (
        label: 'Bị từ chối sở hữu',
        tone: StatusTone.danger,
      ),
      OfflineBatchStatus.failed => (label: 'Đồng bộ lỗi', tone: StatusTone.danger),
    };

    return SurfaceCard(
      padding: const EdgeInsets.all(14),
      accentBorderLeft: AppColors.warningDot,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Row(
            children: [
              const Icon(
                Icons.bluetooth_audio_rounded,
                size: 18,
                color: AppColors.warningDot,
              ),
              const SizedBox(width: 7),
              const Expanded(
                child: Text(
                  'Kết quả đo ngoại tuyến gần nhất',
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: TextStyle(
                    fontSize: 14.5,
                    fontWeight: FontWeight.w700,
                    color: AppColors.inkPrimary,
                  ),
                ),
              ),
              const SizedBox(width: 6),
              StatusPill(
                label: statusPill.label,
                tone: statusPill.tone,
                showDot: true,
              ),
            ],
          ),
          const SizedBox(height: 4),
          Text(
            '${batch.deviceId} · ${FarmerLabels.formatFriendlyTime(batch.measuredAtUtc)} · ${batch.rawSamples.length} mẫu',
            style: const TextStyle(
              fontSize: 12,
              color: AppColors.inkSecondary,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
          const SizedBox(height: 12),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              _OfflinePreviewMetricBox(label: 'Độ ẩm', value: '${fmt('moisture', 1)}%'),
              _OfflinePreviewMetricBox(label: 'Nhiệt độ', value: '${fmt('temperature', 1)}°C'),
              _OfflinePreviewMetricBox(label: 'Độ pH', value: fmt('ph', 2)),
              _OfflinePreviewMetricBox(label: 'EC', value: '${fmt('ec', 0)} µS/cm'),
              _OfflinePreviewMetricBox(label: 'Đạm (N)', value: '${fmt('nitrogen', 0)} mg/kg'),
              _OfflinePreviewMetricBox(label: 'Lân (P)', value: '${fmt('phosphorus', 0)} mg/kg'),
              _OfflinePreviewMetricBox(label: 'Kali (K)', value: '${fmt('potassium', 0)} mg/kg'),
            ],
          ),
          const SizedBox(height: 10),
          Wrap(
            spacing: 6,
            runSpacing: 6,
            children: preview.items
                .map(
                  (item) => StatusPill(
                    label: '${item.label}: ${item.status}',
                    tone: item.tone,
                  ),
                )
                .toList(),
          ),
          const SizedBox(height: 10),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 8),
            decoration: BoxDecoration(
              color: AppColors.infoBg,
              borderRadius: BorderRadius.circular(10),
              border: Border.all(color: AppColors.infoBorder),
            ),
            child: Row(
              children: [
                const Icon(
                  Icons.auto_awesome_outlined,
                  size: 16,
                  color: AppColors.water,
                ),
                const SizedBox(width: 8),
                const Expanded(
                  child: Text(
                    kOfflineAgronomicDisclaimer,
                    style: TextStyle(
                      fontSize: 12.5,
                      fontWeight: FontWeight.w600,
                      color: AppColors.infoInk,
                    ),
                  ),
                ),
                if (onOpenOfflineQueue != null)
                  TextButton(
                    style: TextButton.styleFrom(
                      visualDensity: VisualDensity.compact,
                      padding: const EdgeInsets.symmetric(horizontal: 8),
                    ),
                    onPressed: onOpenOfflineQueue,
                    child: const Text('Hàng đợi'),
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
    if (isLoading && latestData == null && latestOfflineBatch == null) {
      return const Center(
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            CircularProgressIndicator(color: AppColors.botanical),
            SizedBox(height: 14),
            Text(
              'Đang kết nối tới máy chủ...',
              style: TextStyle(color: AppColors.inkSecondary, fontSize: 14),
            ),
          ],
        ),
      );
    }

    if (errorMessage != null && latestData == null && latestOfflineBatch == null) {
      return Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: SurfaceCard(
            padding: const EdgeInsets.all(24),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                const Icon(Icons.cloud_off_rounded, size: 48, color: AppColors.dangerDot),
                const SizedBox(height: 12),
                Text(
                  errorMessage!,
                  textAlign: TextAlign.center,
                  style: const TextStyle(color: AppColors.dangerInk, fontSize: 14),
                ),
                const SizedBox(height: 16),
                ElevatedButton.icon(
                  onPressed: onRefresh,
                  icon: const Icon(Icons.refresh_rounded, size: 18),
                  label: const Text('Thử kết nối lại'),
                ),
              ],
            ),
          ),
        ),
      );
    }

    if (latestData == null) {
      return RefreshIndicator(
        onRefresh: onRefresh,
        color: AppColors.botanical,
        child: ListView(
          physics: const AlwaysScrollableScrollPhysics(),
          padding: const EdgeInsets.all(16),
          children: [
            if (latestOfflineBatch != null) ...[
              _buildOfflinePreviewCard(latestOfflineBatch!),
              const SizedBox(height: 14),
            ],
            SurfaceCard(
              padding: const EdgeInsets.all(20),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    !hasActiveDevice
                        ? 'Chưa kết nối máy đo đất'
                        : (isOfflineMode
                            ? 'Đang ở chế độ ngoại tuyến'
                            : 'Chờ dữ liệu từ thiết bị đo'),
                    style: const TextStyle(
                      fontSize: 16,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                  const SizedBox(height: 6),
                  Text(
                    !hasActiveDevice
                        ? 'Hãy quét mã QR trên hộp máy đo hoặc nhập mã ghép nối để bắt đầu thu thập dữ liệu thổ nhưỡng.'
                        : (isOfflineMode
                            ? 'Chưa có bản ghi trực tuyến lưu đệm. Bạn có thể bấm nút «Đo BLE» ở giữa màn hình để đo trực tiếp qua Bluetooth mà không cần mạng.'
                            : 'Chưa có bản ghi cảm biến nào. Hãy bấm nút «Đo» ở giữa màn hình để bắt đầu lấy mẫu hoặc kéo xuống để làm mới.'),
                    style: const TextStyle(
                      fontSize: 13.5,
                      color: AppColors.inkSecondary,
                      height: 1.45,
                    ),
                  ),
                  if (!hasActiveDevice && onPairDevice != null) ...[
                    const SizedBox(height: 14),
                    ElevatedButton.icon(
                      style: ElevatedButton.styleFrom(
                        minimumSize: const Size(double.infinity, 48),
                        backgroundColor: AppColors.botanical,
                        foregroundColor: Colors.white,
                      ),
                      onPressed: onPairDevice,
                      icon: const Icon(Icons.qr_code_scanner_rounded, size: 20),
                      label: const Text('Kết nối thiết bị (Quét QR)'),
                    ),
                  ],
                ],
              ),
            ),
          ],
        ),
      );
    }

    final data = latestData!;
    final ai = aiRecommendation;
    final AiRecommendation? displayedAi = (ai != null && !ai.isHardwareError)
        ? (aiProviderMode == AiProviderMode.gemini ? ai.geminiRecommendation : ai)
        : ai;
    final bool isCompareMode =
        ai != null && !ai.isHardwareError && aiProviderMode == AiProviderMode.compare;
    final bool isGeminiMode =
        ai != null && !ai.isHardwareError && aiProviderMode == AiProviderMode.gemini;
    final timeFormat = DateFormat('HH:mm:ss dd/MM');

    return RefreshIndicator(
      onRefresh: onRefresh,
      color: AppColors.botanical,
      child: ListView(
        physics: const AlwaysScrollableScrollPhysics(),
        padding: const EdgeInsets.fromLTRB(16, 16, 16, 44),
        children: [
          if (latestOfflineBatch != null) ...[
            _buildOfflinePreviewCard(latestOfflineBatch!),
            const SizedBox(height: 14),
          ],
          if (!hasActiveDevice) ...[
            SurfaceCard(
              padding: const EdgeInsets.all(14),
              backgroundColor: AppColors.warningBg,
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  const Row(
                    children: [
                      Icon(Icons.history_rounded, size: 19, color: AppColors.warningDot),
                      SizedBox(width: 8),
                      Expanded(
                        child: Text(
                          'Thiết bị đã ngắt kết nối — Đang xem dữ liệu lịch sử',
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w700,
                            color: AppColors.warningInk,
                          ),
                        ),
                      ),
                    ],
                  ),
                  if (onPairDevice != null) ...[
                    const SizedBox(height: 10),
                    OutlinedButton.icon(
                      onPressed: onPairDevice,
                      icon: const Icon(Icons.qr_code_scanner_rounded, size: 18),
                      label: const Text('Kết nối thiết bị (Quét QR)'),
                    ),
                  ],
                ],
              ),
            ),
            const SizedBox(height: 12),
          ] else if (!data.isOnline) ...[
            _AlertBanner(
              tone: StatusTone.warning,
              icon: Icons.info_outline_rounded,
              text: 'ESP32 đang ngoại tuyến. Giao diện đang hiển thị bản ghi lưu trữ cuối cùng.',
            ),
            const SizedBox(height: 12),
          ],
          if (data.isFault) ...[
            _AlertBanner(
              tone: StatusTone.danger,
              icon: Icons.warning_amber_rounded,
              text: 'Tín hiệu cảm biến bất thường (-40°C hoặc EC chạm trần). Kiểm tra dây RS485 và nguồn 12V.',
            ),
            const SizedBox(height: 12),
          ],

          // Dải ngữ cảnh lô vườn & thời gian đo gần nhất (bỏ mã kỹ thuật rườm rà)
          SurfaceCard(
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 11),
            radius: 14,
            child: Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        activeZone != null
                            ? activeZone!.pillLabel
                            : 'Đất vườn thực tế',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      const SizedBox(height: 3),
                      Text(
                        'Đo gần nhất: ${timeFormat.format(data.createdAt)}',
                        style: const TextStyle(
                          fontSize: 12.5,
                          color: AppColors.inkSecondary,
                          fontFeatures: AppTheme.tabularFigures,
                        ),
                      ),
                    ],
                  ),
                ),
                if (activeZone != null && onManageSeasons != null) ...[
                  const SizedBox(width: 6),
                  TextButton(
                    key: const Key('overview-manage-season-btn'),
                    style: TextButton.styleFrom(
                      backgroundColor: AppColors.infoBg,
                      foregroundColor: AppColors.infoInk,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 6,
                      ),
                      minimumSize: const Size(0, 34),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10),
                      ),
                    ),
                    onPressed: onManageSeasons,
                    child: Text(
                      activeZone!.activeSeason != null
                          ? 'Vụ & GĐ'
                          : 'Mở vụ',
                      style: const TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
                if (activeZone != null && onEditZoneCrop != null) ...[
                  const SizedBox(width: 6),
                  TextButton(
                    key: const Key('overview-change-crop-btn'),
                    style: TextButton.styleFrom(
                      backgroundColor: AppColors.optimalBg,
                      foregroundColor: AppColors.botanical,
                      padding: const EdgeInsets.symmetric(
                        horizontal: 10,
                        vertical: 6,
                      ),
                      minimumSize: const Size(0, 34),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(10),
                      ),
                    ),
                    onPressed: onEditZoneCrop,
                    child: const Text(
                      'Đổi cây',
                      style: TextStyle(
                        fontSize: 12.5,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 14),

          // Thanh chuyển đổi 3 chế độ AI (AI Nội bộ | Gemini AI | So sánh)
          if (ai != null &&
              !ai.isHardwareError &&
              onAiProviderModeChanged != null) ...[
            AiProviderSwitcher(
              selectedMode: aiProviderMode,
              geminiMeta: ai.geminiMeta,
              onChanged: onAiProviderModeChanged!,
            ),
            const SizedBox(height: 12),
          ],

          if (isCompareMode) ...[
            AiComparisonCard(
              internalAi: ai,
              geminiMeta: ai.geminiMeta,
              onRetryGemini: onRetryGeminiAnalysis,
              isRetryingGemini: isRetryingGemini,
              isOfflineMode: isOfflineMode,
            ),
            const SizedBox(height: 18),
          ] else if (isGeminiMode && displayedAi == null) ...[
            GeminiStatusPlaceholderCard(
              geminiMeta: ai.geminiMeta,
              onRetryGemini: onRetryGeminiAnalysis,
              isRetryingGemini: isRetryingGemini,
              isOfflineMode: isOfflineMode,
            ),
            const SizedBox(height: 18),
          ] else ...[
            if (isGeminiMode && ai.geminiMeta != null) ...[
              Padding(
                padding: const EdgeInsets.only(bottom: 10),
                child: Row(
                  children: [
                    StatusPill(
                      label:
                          'Nguồn: Gemini AI (${ai.geminiMeta!.model ?? 'Gemini'})',
                      tone: StatusTone.info,
                      showDot: true,
                    ),
                    const Spacer(),
                    if (onRetryGeminiAnalysis != null && !isOfflineMode)
                      TextButton(
                        style: TextButton.styleFrom(
                          visualDensity: VisualDensity.compact,
                          padding: const EdgeInsets.symmetric(horizontal: 8),
                        ),
                        onPressed:
                            isRetryingGemini ? null : onRetryGeminiAnalysis,
                        child: const Text('Phân tích lại'),
                      ),
                  ],
                ),
              ),
            ],
            // Thẻ đánh giá AI riêng cho loại cây đang trồng của lô (nếu lô đã gắn cây)
            if (displayedAi != null &&
                !displayedAi.isHardwareError &&
                displayedAi.stageSoilAnalysis != null) ...[
              StageSoilAnalysisCard(
                analysis: displayedAi.stageSoilAnalysis!,
                activeSeason: displayedAi.activeSeason ?? activeZone?.activeSeason,
                hydraulics: displayedAi.soilHydraulics ?? ai?.soilHydraulics,
                onManageSeason: onManageSeasons,
                onQuickTransitionStage: onQuickTransitionStage,
              ),
              const SizedBox(height: 14),
            ] else if (displayedAi != null &&
                !displayedAi.isHardwareError &&
                !isGeminiMode &&
                activeZone != null &&
                activeZone!.cropType != null &&
                onManageSeasons != null) ...[
              SurfaceCard(
                padding: const EdgeInsets.all(12),
                accentBorderLeft: AppColors.botanical,
                child: Row(
                  children: [
                    const Expanded(
                      child: Text(
                        'Thiết lập vụ mùa & giai đoạn sinh trưởng để AI chấm độ ẩm theo FC/WP và gợi ý chăm sóc sát thực tế hơn.',
                        style: TextStyle(
                          fontSize: 12.5,
                          color: AppColors.inkSecondary,
                          height: 1.35,
                        ),
                      ),
                    ),
                    const SizedBox(width: 8),
                    TextButton(
                      onPressed: onManageSeasons,
                      child: const Text('Mở vụ'),
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 14),
            ],
            if (displayedAi != null &&
                !displayedAi.isHardwareError &&
                displayedAi.targetCropEvaluation != null) ...[
              _TargetCropAiCard(
                evaluation: displayedAi.targetCropEvaluation!,
                onChangeCrop: onEditZoneCrop,
              ),
              const SizedBox(height: 14),
            ] else if (displayedAi != null &&
                !displayedAi.isHardwareError &&
                !isGeminiMode &&
                activeZone != null &&
                activeZone!.cropType == null) ...[
              SurfaceCard(
                padding: const EdgeInsets.all(14),
                accentBorderLeft: AppColors.water,
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    const Text(
                      'Đất trống — AI gợi ý cây phù hợp',
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w700,
                        color: AppColors.infoInk,
                      ),
                    ),
                    const SizedBox(height: 4),
                    const Text(
                      'Lô này chưa gắn loại cây trồng. Xem gợi ý cây phù hợp ở phần AI bên dưới hoặc gắn loại cây bạn định trồng.',
                      style: TextStyle(
                        fontSize: 13,
                        height: 1.35,
                        color: AppColors.inkSecondary,
                      ),
                    ),
                    if (onEditZoneCrop != null) ...[
                      const SizedBox(height: 10),
                      OutlinedButton(
                        onPressed: onEditZoneCrop,
                        child: const Text('Gắn loại cây cho lô này'),
                      ),
                    ],
                  ],
                ),
              ),
              const SizedBox(height: 14),
            ],

            // Tầng 1: Điểm sức khỏe AI & Hồ sơ đất (hoặc cảnh báo lỗi RS485)
            if (displayedAi != null) ...[
              if (displayedAi.isHardwareError)
                AiHardwareErrorBox(recommendation: displayedAi)
              else
                AiHeroSummaryCard(recommendation: displayedAi),
              const SizedBox(height: 18),
            ],
          ],

          // Tầng 2: 7 Chỉ số thổ nhưỡng chia 2 cụm cân đối
          const Padding(
            padding: EdgeInsets.only(bottom: 10),
            child: Text(
              'Chỉ số thổ nhưỡng thực tế',
              style: TextStyle(
                fontSize: 15.5,
                fontWeight: FontWeight.w700,
                color: AppColors.inkPrimary,
              ),
            ),
          ),
          Row(
            children: [
              Expanded(
                child: _MetricTile(
                  title: 'Độ ẩm đất',
                  value: data.moisture.toStringAsFixed(1),
                  unit: '%',
                  status: data.moistureStatus,
                  tone: data.moistureTone,
                  icon: Icons.water_drop_outlined,
                  iconColor: AppColors.water,
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: _MetricTile(
                  title: 'Nhiệt độ đất',
                  value: data.temperature.toStringAsFixed(1),
                  unit: '°C',
                  status: data.tempStatus,
                  tone: data.tempTone,
                  icon: Icons.thermostat_outlined,
                  iconColor: AppColors.tempAccent,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Row(
            children: [
              Expanded(
                child: _MetricTile(
                  title: 'Độ chua pH',
                  value: data.ph.toStringAsFixed(1),
                  unit: 'pH',
                  status: data.phStatus,
                  tone: data.phTone,
                  icon: Icons.science_outlined,
                  iconColor: AppColors.botanical,
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: _MetricTile(
                  title: 'Độ dẫn điện EC',
                  value: data.ec.toStringAsFixed(0),
                  unit: 'µS/cm',
                  status: data.ecStatus,
                  tone: data.ecTone,
                  icon: Icons.bolt_outlined,
                  iconColor: AppColors.ecAccent,
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),

          // Dải NPK 3 cột trên nền phụ #EEF3F0
          SurfaceCard(
            backgroundColor: AppColors.subtle,
            padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 14),
            radius: 14,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Row(
                  children: [
                    Icon(Icons.grass_rounded, color: AppColors.botanical, size: 18),
                    SizedBox(width: 7),
                    Expanded(
                      child: Text(
                        'Dinh dưỡng đa lượng (NPK)',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 12),
                IntrinsicHeight(
                  child: Row(
                    children: [
                      Expanded(
                        child: _NpkColumn(label: 'Đạm (N)', value: data.nitrogen.toStringAsFixed(0)),
                      ),
                      const VerticalDivider(width: 16, thickness: 1, color: AppColors.borderStrong),
                      Expanded(
                        child: _NpkColumn(label: 'Lân (P)', value: data.phosphorus.toStringAsFixed(0)),
                      ),
                      const VerticalDivider(width: 16, thickness: 1, color: AppColors.borderStrong),
                      Expanded(
                        child: _NpkColumn(label: 'Kali (K)', value: data.potassium.toStringAsFixed(0)),
                      ),
                    ],
                  ),
                ),
              ],
            ),
          ),

          // Tầng 3 & 4: Phác đồ ưu tiên, Top 3 cây & 4 Trụ cột thu gọn (ẩn khi lỗi RS485 hoặc đang ở chế độ So sánh)
          if (!isCompareMode && displayedAi != null && !displayedAi.isHardwareError) ...[
            const SizedBox(height: 18),
            AiActionAndCropsSection(
              recommendation: displayedAi,
              completedStepKeys: completedActionKeys,
              onToggleStep: onToggleActionStep,
            ),
            if (displayedAi.pillars.isNotEmpty) ...[
              const SizedBox(height: 14),
              AiPillarsExpansionCard(pillars: displayedAi.pillars),
            ],
          ],
        ],
      ),
    );
  }
}

class _AlertBanner extends StatelessWidget {
  final StatusTone tone;
  final IconData icon;
  final String text;

  const _AlertBanner({
    required this.tone,
    required this.icon,
    required this.text,
  });

  @override
  Widget build(BuildContext context) {
    final palette = StatusPalette.of(tone);
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 10),
      decoration: BoxDecoration(
        color: palette.bg,
        borderRadius: BorderRadius.circular(12),
        border: Border.all(color: palette.border),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(icon, size: 18, color: palette.dot),
          const SizedBox(width: 8),
          Expanded(
            child: Text(
              text,
              style: TextStyle(fontSize: 12.5, color: palette.ink, fontWeight: FontWeight.w500, height: 1.4),
            ),
          ),
        ],
      ),
    );
  }
}

class _MetricTile extends StatelessWidget {
  final String title;
  final String value;
  final String unit;
  final String status;
  final StatusTone tone;
  final IconData icon;
  final Color iconColor;

  const _MetricTile({
    required this.title,
    required this.value,
    required this.unit,
    required this.status,
    required this.tone,
    required this.icon,
    required this.iconColor,
  });

  @override
  Widget build(BuildContext context) {
    return SurfaceCard(
      padding: const EdgeInsets.all(14),
      radius: 14,
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              Expanded(
                child: Text(
                  title,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w600,
                    color: AppColors.inkSecondary,
                  ),
                ),
              ),
              Icon(icon, color: iconColor, size: 19),
            ],
          ),
          const SizedBox(height: 10),
          Row(
            crossAxisAlignment: CrossAxisAlignment.baseline,
            textBaseline: TextBaseline.alphabetic,
            children: [
              Flexible(
                child: Text(
                  value,
                  maxLines: 1,
                  overflow: TextOverflow.ellipsis,
                  style: const TextStyle(
                    fontSize: 23,
                    fontWeight: FontWeight.w700,
                    height: 1.1,
                    color: AppColors.inkPrimary,
                    fontFeatures: AppTheme.tabularFigures,
                  ),
                ),
              ),
              const SizedBox(width: 4),
              Text(
                unit,
                style: const TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.w500,
                  color: AppColors.inkMuted,
                ),
              ),
            ],
          ),
          const SizedBox(height: 10),
          StatusPill(label: status, tone: tone),
        ],
      ),
    );
  }
}

class _NpkColumn extends StatelessWidget {
  final String label;
  final String value;

  const _NpkColumn({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          label,
          style: const TextStyle(
            fontSize: 12,
            fontWeight: FontWeight.w600,
            color: AppColors.inkSecondary,
          ),
        ),
        const SizedBox(height: 4),
        Row(
          crossAxisAlignment: CrossAxisAlignment.baseline,
          textBaseline: TextBaseline.alphabetic,
          children: [
            Text(
              value,
              style: const TextStyle(
                fontSize: 18,
                fontWeight: FontWeight.w700,
                color: AppColors.inkPrimary,
                fontFeatures: AppTheme.tabularFigures,
              ),
            ),
            const SizedBox(width: 3),
            const Flexible(
              child: Text(
                'mg/kg',
                overflow: TextOverflow.ellipsis,
                style: TextStyle(fontSize: 11, color: AppColors.inkMuted),
              ),
            ),
          ],
        ),
      ],
    );
  }
}

class _TargetCropAiCard extends StatelessWidget {
  final TargetCropEvaluation evaluation;
  final VoidCallback? onChangeCrop;

  const _TargetCropAiCard({
    required this.evaluation,
    this.onChangeCrop,
  });

  @override
  Widget build(BuildContext context) {
    final StatusTone tone;
    if (evaluation.recommendationTier == 'HIGH_SUITABILITY') {
      tone = StatusTone.optimal;
    } else if (evaluation.recommendationTier == 'MODERATE_SUITABILITY') {
      tone = StatusTone.warning;
    } else {
      tone = StatusTone.danger;
    }
    final palette = StatusPalette.of(tone);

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
                      'Đánh giá AI cho cây đang trồng',
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w700,
                        color: palette.ink,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Text(
                      '${evaluation.cropVi} · ${evaluation.tierLabelVi}',
                      style: const TextStyle(
                        fontSize: 15.5,
                        fontWeight: FontWeight.w800,
                        color: AppColors.inkPrimary,
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 10),
              Container(
                padding: const EdgeInsets.symmetric(
                  horizontal: 10,
                  vertical: 7,
                ),
                decoration: BoxDecoration(
                  color: palette.bg,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: palette.border),
                ),
                child: Column(
                  children: [
                    Text(
                      '${evaluation.confidencePercent.round()}%',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.w800,
                        color: palette.ink,
                        height: 1.0,
                        fontFeatures: AppTheme.tabularFigures,
                      ),
                    ),
                    const SizedBox(height: 2),
                    Text(
                      'Phù hợp',
                      style: TextStyle(
                        fontSize: 11,
                        fontWeight: FontWeight.w600,
                        color: palette.ink,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          if (evaluation.advisoryVi.isNotEmpty) ...[
            const SizedBox(height: 8),
            Text(
              evaluation.advisoryVi,
              style: const TextStyle(
                fontSize: 13.5,
                height: 1.4,
                color: AppColors.inkSecondary,
              ),
            ),
          ],
        ],
      ),
    );
  }
}

class _OfflinePreviewMetricBox extends StatelessWidget {
  final String label;
  final String value;

  const _OfflinePreviewMetricBox({required this.label, required this.value});

  @override
  Widget build(BuildContext context) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 7),
      decoration: BoxDecoration(
        color: AppColors.subtle,
        borderRadius: BorderRadius.circular(10),
        border: Border.all(color: AppColors.border),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        mainAxisSize: MainAxisSize.min,
        children: [
          Text(
            label,
            style: const TextStyle(
              fontSize: 11,
              color: AppColors.inkSecondary,
              fontWeight: FontWeight.w600,
            ),
          ),
          const SizedBox(height: 2),
          Text(
            value,
            style: const TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
              fontFeatures: AppTheme.tabularFigures,
            ),
          ),
        ],
      ),
    );
  }
}
