import '../utils/crop_stage_catalog.dart';

DateTime? _parseIsoDate(dynamic raw) {
  if (raw == null) return null;
  final text = raw.toString().trim();
  if (text.isEmpty) return null;
  return DateTime.tryParse(text)?.toLocal();
}

class StageSuggestion {
  final String suggestedStage;
  final String suggestedStageVi;
  final int? daysSincePlanting;
  final int? plantingYear;
  final int? plantAgeYears;
  final int? minBearingYears;
  final String? conflictType;
  final String noteVi;

  const StageSuggestion({
    required this.suggestedStage,
    required this.suggestedStageVi,
    this.daysSincePlanting,
    this.plantingYear,
    this.plantAgeYears,
    this.minBearingYears,
    this.conflictType,
    required this.noteVi,
  });

  bool get isAgeConflict =>
      conflictType == 'AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE';

  factory StageSuggestion.fromJson(Map<String, dynamic> json) {
    final rawConflict = json['conflict_type']?.toString().trim();
    return StageSuggestion(
      suggestedStage: (json['suggested_stage'] ?? '').toString(),
      suggestedStageVi: (json['suggested_stage_vi'] ?? '').toString(),
      daysSincePlanting: (json['days_since_planting'] as num?)?.toInt(),
      plantingYear: (json['planting_year'] as num?)?.toInt(),
      plantAgeYears: (json['plant_age_years'] as num?)?.toInt(),
      minBearingYears: (json['min_bearing_years'] as num?)?.toInt(),
      conflictType:
          (rawConflict != null && rawConflict.isNotEmpty) ? rawConflict : null,
      noteVi: (json['note_vi'] ?? '').toString(),
    );
  }

  Map<String, dynamic> toJson() => {
        'suggested_stage': suggestedStage,
        'suggested_stage_vi': suggestedStageVi,
        if (daysSincePlanting != null) 'days_since_planting': daysSincePlanting,
        if (plantingYear != null) 'planting_year': plantingYear,
        if (plantAgeYears != null) 'plant_age_years': plantAgeYears,
        if (minBearingYears != null) 'min_bearing_years': minBearingYears,
        if (conflictType != null) 'conflict_type': conflictType,
        'note_vi': noteVi,
      };
}

class CropSeasonSummary {
  final int id;
  final int zoneId;
  final String cropId;
  final String cropVi;
  final String seasonName;
  final String? variety;
  final String status;
  final String currentStage;
  final String currentStageVi;
  final String currentStageShortVi;
  final DateTime? plantedAt;
  final int? plantingYear;
  final DateTime? expectedHarvestAt;
  final DateTime? stageStartedAt;
  final DateTime? endedAt;
  final int? daysSincePlanting;
  final StageSuggestion? stageSuggestion;

  const CropSeasonSummary({
    required this.id,
    required this.zoneId,
    required this.cropId,
    required this.cropVi,
    required this.seasonName,
    this.variety,
    required this.status,
    required this.currentStage,
    required this.currentStageVi,
    required this.currentStageShortVi,
    this.plantedAt,
    this.plantingYear,
    this.expectedHarvestAt,
    this.stageStartedAt,
    this.endedAt,
    this.daysSincePlanting,
    this.stageSuggestion,
  });

  bool get isActive => status.toUpperCase() == 'ACTIVE';

  int? get effectivePlantingYear => plantingYear ?? plantedAt?.year;

  factory CropSeasonSummary.fromJson(Map<String, dynamic> json) {
    final stageCode = (json['current_stage'] ?? 'seedling').toString();
    final rawSugg = json['stage_suggestion'];
    final parsedPlanted = _parseIsoDate(json['planted_at']);
    final parsedYear =
        (json['planting_year'] as num?)?.toInt() ?? parsedPlanted?.year;
    return CropSeasonSummary(
      id: ((json['id'] ?? json['season_id']) as num?)?.toInt() ?? 0,
      zoneId: (json['zone_id'] as num?)?.toInt() ?? 0,
      cropId: (json['crop_id'] ?? '').toString(),
      cropVi: (json['crop_vi'] ?? json['crop_id'] ?? '').toString(),
      seasonName: (json['season_name'] ?? 'Vụ hiện tại').toString(),
      variety: json['variety']?.toString(),
      status: (json['status'] ?? 'ACTIVE').toString(),
      currentStage: stageCode,
      currentStageVi: (json['current_stage_vi'] ??
              CropStageCatalog.fullLabel(stageCode))
          .toString(),
      currentStageShortVi: (json['current_stage_short_vi'] ??
              CropStageCatalog.shortLabel(stageCode))
          .toString(),
      plantedAt: parsedPlanted,
      plantingYear: parsedYear,
      expectedHarvestAt: _parseIsoDate(json['expected_harvest_at']),
      stageStartedAt: _parseIsoDate(json['stage_started_at']),
      endedAt: _parseIsoDate(json['ended_at']),
      daysSincePlanting: (json['days_since_planting'] as num?)?.toInt(),
      stageSuggestion: rawSugg is Map
          ? StageSuggestion.fromJson(Map<String, dynamic>.from(rawSugg))
          : null,
    );
  }

  Map<String, dynamic> toJson() => {
        'id': id,
        'zone_id': zoneId,
        'crop_id': cropId,
        'crop_vi': cropVi,
        'season_name': seasonName,
        if (variety != null) 'variety': variety,
        'status': status,
        'current_stage': currentStage,
        'current_stage_vi': currentStageVi,
        'current_stage_short_vi': currentStageShortVi,
        if (plantedAt != null) 'planted_at': plantedAt!.toUtc().toIso8601String(),
        if (effectivePlantingYear != null) 'planting_year': effectivePlantingYear,
        if (expectedHarvestAt != null)
          'expected_harvest_at': expectedHarvestAt!.toUtc().toIso8601String(),
        if (stageStartedAt != null)
          'stage_started_at': stageStartedAt!.toUtc().toIso8601String(),
        if (endedAt != null) 'ended_at': endedAt!.toUtc().toIso8601String(),
        if (daysSincePlanting != null) 'days_since_planting': daysSincePlanting,
        if (stageSuggestion != null) 'stage_suggestion': stageSuggestion!.toJson(),
      };
}

class StageHistoryEntry {
  final String stage;
  final DateTime? startedAt;
  final DateTime? endedAt;
  final String? note;
  final String? changedBy;

  const StageHistoryEntry({
    required this.stage,
    this.startedAt,
    this.endedAt,
    this.note,
    this.changedBy,
  });

  factory StageHistoryEntry.fromJson(Map<String, dynamic> json) {
    return StageHistoryEntry(
      stage: (json['stage'] ?? '').toString(),
      startedAt: _parseIsoDate(json['started_at']),
      endedAt: _parseIsoDate(json['ended_at']),
      note: json['note']?.toString(),
      changedBy: json['changed_by']?.toString(),
    );
  }
}

class CropSeasonDetail extends CropSeasonSummary {
  final List<StageHistoryEntry> stageHistory;
  final double? yieldKg;
  final String yieldUnit;
  final String? notes;
  final int sampleCount;
  final double? avgHealthScore;

  const CropSeasonDetail({
    required super.id,
    required super.zoneId,
    required super.cropId,
    required super.cropVi,
    required super.seasonName,
    super.variety,
    required super.status,
    required super.currentStage,
    required super.currentStageVi,
    required super.currentStageShortVi,
    super.plantedAt,
    super.expectedHarvestAt,
    super.stageStartedAt,
    super.endedAt,
    super.daysSincePlanting,
    super.stageSuggestion,
    this.stageHistory = const [],
    this.yieldKg,
    this.yieldUnit = 'kg',
    this.notes,
    this.sampleCount = 0,
    this.avgHealthScore,
  });

  factory CropSeasonDetail.fromJson(Map<String, dynamic> json) {
    final base = CropSeasonSummary.fromJson(json);
    final rawHist = (json['stage_history'] as List?) ?? const [];
    return CropSeasonDetail(
      id: base.id,
      zoneId: base.zoneId,
      cropId: base.cropId,
      cropVi: base.cropVi,
      seasonName: base.seasonName,
      variety: base.variety,
      status: base.status,
      currentStage: base.currentStage,
      currentStageVi: base.currentStageVi,
      currentStageShortVi: base.currentStageShortVi,
      plantedAt: base.plantedAt,
      expectedHarvestAt: base.expectedHarvestAt,
      stageStartedAt: base.stageStartedAt,
      endedAt: base.endedAt,
      daysSincePlanting: base.daysSincePlanting,
      stageSuggestion: base.stageSuggestion,
      stageHistory: rawHist
          .whereType<Map>()
          .map((e) => StageHistoryEntry.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      yieldKg: (json['yield_kg'] as num?)?.toDouble(),
      yieldUnit: (json['yield_unit'] ?? 'kg').toString(),
      notes: json['notes']?.toString(),
      sampleCount: (json['sample_count'] as num?)?.toInt() ?? 0,
      avgHealthScore: (json['avg_health_score'] as num?)?.toDouble(),
    );
  }
}

class StageParameterCheck {
  final String key;
  final String labelVi;
  final String status;
  final String statusVi;
  final String currentText;
  final String targetText;
  final String noteVi;

  const StageParameterCheck({
    required this.key,
    required this.labelVi,
    required this.status,
    required this.statusVi,
    required this.currentText,
    required this.targetText,
    required this.noteVi,
  });

  factory StageParameterCheck.fromJson(Map<String, dynamic> json) {
    return StageParameterCheck(
      key: (json['key'] ?? '').toString(),
      labelVi: (json['label_vi'] ?? '').toString(),
      status: (json['status'] ?? 'OPTIMAL').toString(),
      statusVi: (json['status_vi'] ?? '').toString(),
      currentText: (json['current_text'] ?? '').toString(),
      targetText: (json['target_text'] ?? '').toString(),
      noteVi: (json['note_vi'] ?? '').toString(),
    );
  }
}

class StageSoilAnalysis {
  final String? cropId;
  final String cropVi;
  final String growthStage;
  final String growthStageVi;
  final String growthStageShortVi;
  final double stageScore;
  final String stageStatus;
  final String stageStatusVi;
  final String careFocusVi;
  final double pawPct;
  final double targetMoistureMinPct;
  final double targetMoistureMaxPct;
  final double targetPhMin;
  final double targetPhMax;
  final double targetEcWarnUs;
  final double targetEcMaxUs;
  final int? daysSincePlanting;
  final int? plantingYear;
  final int? plantAgeYears;
  final bool npkLocked;
  final String? npkLockReasonVi;
  final List<String> npkLockReasonCodes;
  final StageSuggestion? stageSuggestion;
  final List<StageParameterCheck> parameterChecks;
  final List<String> stageWarnings;
  final String npkDisclaimerVi;

  const StageSoilAnalysis({
    this.cropId,
    required this.cropVi,
    required this.growthStage,
    required this.growthStageVi,
    required this.growthStageShortVi,
    required this.stageScore,
    required this.stageStatus,
    required this.stageStatusVi,
    required this.careFocusVi,
    required this.pawPct,
    required this.targetMoistureMinPct,
    required this.targetMoistureMaxPct,
    required this.targetPhMin,
    required this.targetPhMax,
    required this.targetEcWarnUs,
    required this.targetEcMaxUs,
    this.daysSincePlanting,
    this.plantingYear,
    this.plantAgeYears,
    this.npkLocked = false,
    this.npkLockReasonVi,
    this.npkLockReasonCodes = const [],
    this.stageSuggestion,
    this.parameterChecks = const [],
    this.stageWarnings = const [],
    this.npkDisclaimerVi = '',
  });

  factory StageSoilAnalysis.fromJson(Map<String, dynamic> json) {
    final stageCode = (json['growth_stage'] ?? 'vegetative').toString();
    final rawChecks = (json['parameter_checks'] as List?) ?? const [];
    final rawSugg = json['stage_suggestion'];
    final rawLockReason = json['npk_lock_reason_vi']?.toString().trim();
    return StageSoilAnalysis(
      cropId: json['crop_id']?.toString(),
      cropVi: (json['crop_vi'] ?? '').toString(),
      growthStage: stageCode,
      growthStageVi: (json['growth_stage_vi'] ??
              CropStageCatalog.fullLabel(stageCode))
          .toString(),
      growthStageShortVi: (json['growth_stage_short_vi'] ??
              CropStageCatalog.shortLabel(stageCode))
          .toString(),
      stageScore: (json['stage_score'] as num?)?.toDouble() ?? 0.0,
      stageStatus: (json['stage_status'] ?? 'OPTIMAL').toString(),
      stageStatusVi: (json['stage_status_vi'] ?? '').toString(),
      careFocusVi: (json['care_focus_vi'] ?? '').toString(),
      pawPct: (json['paw_pct'] as num?)?.toDouble() ?? 0.0,
      targetMoistureMinPct:
          (json['target_moisture_min_pct'] as num?)?.toDouble() ?? 0.0,
      targetMoistureMaxPct:
          (json['target_moisture_max_pct'] as num?)?.toDouble() ?? 0.0,
      targetPhMin: (json['target_ph_min'] as num?)?.toDouble() ?? 5.5,
      targetPhMax: (json['target_ph_max'] as num?)?.toDouble() ?? 7.0,
      targetEcWarnUs: (json['target_ec_warn_us'] as num?)?.toDouble() ?? 1200.0,
      targetEcMaxUs: (json['target_ec_max_us'] as num?)?.toDouble() ?? 1800.0,
      daysSincePlanting: (json['days_since_planting'] as num?)?.toInt(),
      plantingYear: (json['planting_year'] as num?)?.toInt(),
      plantAgeYears: (json['plant_age_years'] as num?)?.toInt(),
      npkLocked: json['npk_locked'] == true,
      npkLockReasonVi: (rawLockReason != null && rawLockReason.isNotEmpty)
          ? rawLockReason
          : null,
      npkLockReasonCodes:
          ((json['npk_lock_reason_codes'] as List?) ?? const [])
              .map((e) => e.toString())
              .toList(growable: false),
      stageSuggestion: rawSugg is Map
          ? StageSuggestion.fromJson(Map<String, dynamic>.from(rawSugg))
          : null,
      parameterChecks: rawChecks
          .whereType<Map>()
          .map((e) => StageParameterCheck.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      stageWarnings: ((json['stage_warnings'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList(),
      npkDisclaimerVi: (json['npk_disclaimer_vi'] ?? '').toString(),
    );
  }
}

class EnvContextSummary {
  final String? source;
  final double? distanceKm;
  final double? elevM;
  final String? textureSource;
  final String? soilTextureOverride;

  const EnvContextSummary({
    this.source,
    this.distanceKm,
    this.elevM,
    this.textureSource,
    this.soilTextureOverride,
  });

  bool get isFieldOverride =>
      textureSource == 'field_override' &&
      (soilTextureOverride?.trim().isNotEmpty ?? false);

  factory EnvContextSummary.fromJson(Map<String, dynamic> json) {
    final rawOv = json['soil_texture_override']?.toString().trim();
    return EnvContextSummary(
      source: json['source']?.toString(),
      distanceKm: (json['distance_km'] as num?)?.toDouble(),
      elevM: (json['elev_m'] as num?)?.toDouble(),
      textureSource: json['texture_source']?.toString(),
      soilTextureOverride: (rawOv != null && rawOv.isNotEmpty) ? rawOv : null,
    );
  }
}

class SoilHydraulicsSummary {
  final String usdaTextureVi;
  final double fcVolPct;
  final double wpVolPct;
  final double awcVolPct;
  final double? madpVolPct;
  final String moistureStatusVi;
  final double sqiScore;
  final String? sqiTier;
  final EnvContextSummary? envContext;

  const SoilHydraulicsSummary({
    required this.usdaTextureVi,
    required this.fcVolPct,
    required this.wpVolPct,
    required this.awcVolPct,
    this.madpVolPct,
    required this.moistureStatusVi,
    required this.sqiScore,
    this.sqiTier,
    this.envContext,
  });

  factory SoilHydraulicsSummary.fromJson(Map<String, dynamic> json) {
    final rawEnv = json['env_context'];
    return SoilHydraulicsSummary(
      usdaTextureVi: (json['usda_texture_vi'] ?? '').toString(),
      fcVolPct: (json['fc_vol_pct'] as num?)?.toDouble() ?? 0.0,
      wpVolPct: (json['wp_vol_pct'] as num?)?.toDouble() ?? 0.0,
      awcVolPct: (json['awc_vol_pct'] as num?)?.toDouble() ?? 0.0,
      madpVolPct: (json['madp_vol_pct'] as num?)?.toDouble(),
      moistureStatusVi: (json['moisture_status_vi'] ?? '').toString(),
      sqiScore: (json['sqi_score'] as num?)?.toDouble() ?? 0.0,
      sqiTier: json['sqi_tier']?.toString(),
      envContext: rawEnv is Map
          ? EnvContextSummary.fromJson(Map<String, dynamic>.from(rawEnv))
          : null,
    );
  }
}

class SeasonCompareItem {
  final int seasonId;
  final String seasonName;
  final String cropId;
  final String cropVi;
  final String? variety;
  final String status;
  final String currentStageVi;
  final double? yieldKg;
  final String yieldUnit;
  final int sampleCount;
  final double? avgMoisture;
  final double? avgPh;
  final double? avgEc;
  final double? avgHealthScore;

  const SeasonCompareItem({
    required this.seasonId,
    required this.seasonName,
    required this.cropId,
    required this.cropVi,
    this.variety,
    required this.status,
    required this.currentStageVi,
    this.yieldKg,
    this.yieldUnit = 'kg',
    this.sampleCount = 0,
    this.avgMoisture,
    this.avgPh,
    this.avgEc,
    this.avgHealthScore,
  });

  factory SeasonCompareItem.fromJson(Map<String, dynamic> json) {
    return SeasonCompareItem(
      seasonId: (json['season_id'] as num?)?.toInt() ?? 0,
      seasonName: (json['season_name'] ?? '').toString(),
      cropId: (json['crop_id'] ?? '').toString(),
      cropVi: (json['crop_vi'] ?? '').toString(),
      variety: json['variety']?.toString(),
      status: (json['status'] ?? '').toString(),
      currentStageVi: (json['current_stage_vi'] ?? '').toString(),
      yieldKg: (json['yield_kg'] as num?)?.toDouble(),
      yieldUnit: (json['yield_unit'] ?? 'kg').toString(),
      sampleCount: (json['sample_count'] as num?)?.toInt() ?? 0,
      avgMoisture: (json['avg_moisture'] as num?)?.toDouble(),
      avgPh: (json['avg_ph'] as num?)?.toDouble(),
      avgEc: (json['avg_ec'] as num?)?.toDouble(),
      avgHealthScore: (json['avg_health_score'] as num?)?.toDouble(),
    );
  }
}

class SeasonCompareReport {
  final int zoneId;
  final String zoneName;
  final int seasonCount;
  final List<SeasonCompareItem> seasons;
  final Map<String, dynamic>? deltasVsPrevious;
  final List<String> trendNotesVi;

  const SeasonCompareReport({
    required this.zoneId,
    required this.zoneName,
    required this.seasonCount,
    required this.seasons,
    this.deltasVsPrevious,
    this.trendNotesVi = const [],
  });

  factory SeasonCompareReport.fromJson(Map<String, dynamic> json) {
    final rawSeasons = (json['seasons'] as List?) ?? const [];
    final rawDeltas = json['deltas_vs_previous'];
    return SeasonCompareReport(
      zoneId: (json['zone_id'] as num?)?.toInt() ?? 0,
      zoneName: (json['zone_name'] ?? '').toString(),
      seasonCount: (json['season_count'] as num?)?.toInt() ?? rawSeasons.length,
      seasons: rawSeasons
          .whereType<Map>()
          .map((e) => SeasonCompareItem.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      deltasVsPrevious:
          rawDeltas is Map ? Map<String, dynamic>.from(rawDeltas) : null,
      trendNotesVi: ((json['trend_notes_vi'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList(),
    );
  }
}
