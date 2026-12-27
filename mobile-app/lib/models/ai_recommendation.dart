import 'crop_season.dart';

enum AiProviderMode {
  internal('internal', 'AI Nội bộ'),
  gemini('gemini', 'Gemini AI'),
  compare('compare', 'So sánh');

  final String wireValue;
  final String labelVi;

  const AiProviderMode(this.wireValue, this.labelVi);

  static AiProviderMode fromWireValue(String? raw) {
    final norm = (raw ?? '').trim().toLowerCase();
    for (final mode in AiProviderMode.values) {
      if (mode.wireValue == norm) return mode;
    }
    return AiProviderMode.internal;
  }
}

/// Chuẩn hóa mã kỹ thuật Sensor Guard sang tiếng Việt thân thiện cho nông dân.
String sensorGuardStatusLabelVi(String? rawStatus) {
  switch ((rawStatus ?? '').trim().toUpperCase()) {
    case 'DRIFT_OR_STUCK_SENSOR':
      return 'Tín hiệu đầu dò bị treo hoặc trôi bất thường';
    case 'IN_AIR':
      return 'Đầu dò nghi đang ở ngoài không khí hoặc chưa cắm ngập đất';
    case 'WATER_OR_FAULT':
      return 'Nghi ngập nước bão hòa hoặc lỗi tiếp xúc đầu dò';
    default:
      return 'Tín hiệu cảm biến bất thường cần kiểm tra lại';
  }
}

/// Thay thế mọi mã enum kỹ thuật Sensor Guard (nếu lọt trong chuỗi câu) bằng tiếng Việt dễ hiểu.
String humanizeSensorGuardText(String raw) {
  if (raw.isEmpty) return raw;
  return raw
      .replaceAll('DRIFT_OR_STUCK_SENSOR', 'tín hiệu cảm biến bị treo/trôi')
      .replaceAll(RegExp(r'\bIN_AIR\b'), 'đầu dò ngoài không khí')
      .replaceAll('WATER_OR_FAULT', 'ngập nước bão hòa hoặc lỗi đầu dò');
}

class GeminiMeta {
  final String status; // PENDING | COMPLETED | FAILED | DISABLED
  final String? model;
  final DateTime? updatedAt;
  final int? latencyMs;
  final String? error;
  final bool rateLimited;
  final bool fromCache;

  const GeminiMeta({
    required this.status,
    this.model,
    this.updatedAt,
    this.latencyMs,
    this.error,
    this.rateLimited = false,
    this.fromCache = false,
  });

  bool get isPending => status.toUpperCase() == 'PENDING';
  bool get isCompleted => status.toUpperCase() == 'COMPLETED';
  bool get isFailed => status.toUpperCase() == 'FAILED';
  bool get isDisabled => status.toUpperCase() == 'DISABLED';

  factory GeminiMeta.fromJson(Map<String, dynamic> json) {
    DateTime? parsedDt;
    final rawTs = json['updated_at']?.toString().trim();
    if (rawTs != null && rawTs.isNotEmpty) {
      parsedDt = DateTime.tryParse(rawTs);
    }
    return GeminiMeta(
      status: (json['status'] ?? 'DISABLED').toString().trim().toUpperCase(),
      model: json['model']?.toString(),
      updatedAt: parsedDt,
      latencyMs: (json['latency_ms'] as num?)?.toInt(),
      error: json['error']?.toString(),
      rateLimited: json['rate_limited'] == true,
      fromCache: json['from_cache'] == true,
    );
  }
}

class SensorGuardInfo {
  final String status;
  final bool isValidSoil;
  final double confidence;
  final int windowSize;
  final bool isSingleSampleFallback;

  const SensorGuardInfo({
    required this.status,
    required this.isValidSoil,
    required this.confidence,
    required this.windowSize,
    this.isSingleSampleFallback = false,
  });

  factory SensorGuardInfo.fromJson(Map<String, dynamic> json) {
    final status = (json['status'] ?? 'VALID_SOIL').toString().trim().toUpperCase();
    return SensorGuardInfo(
      status: status,
      isValidSoil: json['is_valid_soil'] == null
          ? status == 'VALID_SOIL'
          : json['is_valid_soil'] == true,
      confidence: (json['confidence'] as num?)?.toDouble() ?? 0.0,
      windowSize: (json['window_size'] as num?)?.toInt() ?? 1,
      isSingleSampleFallback: json['is_single_sample_fallback'] == true,
    );
  }
}

class AnomalyDetectionInfo {
  final bool isAnomaly;
  final double? anomalyScore;
  final String? guardStatus;
  final String? note;

  const AnomalyDetectionInfo({
    required this.isAnomaly,
    this.anomalyScore,
    this.guardStatus,
    this.note,
  });

  factory AnomalyDetectionInfo.fromJson(Map<String, dynamic> json) {
    return AnomalyDetectionInfo(
      isAnomaly: json['is_anomaly'] == true,
      anomalyScore: (json['anomaly_score'] as num?)?.toDouble(),
      guardStatus: json['guard_status']?.toString(),
      note: json['note']?.toString(),
    );
  }
}

class DiagnosticFacts {
  final String? ecCondition;
  final String? moistureCondition;
  final String? phCondition;
  final String? thermalCondition;
  final bool npkLocked;
  final List<String> npkLockReasonCodes;
  final String? soilFertilityState;
  final String? soilTextureSource;
  final String? soilTextureOverride;

  const DiagnosticFacts({
    this.ecCondition,
    this.moistureCondition,
    this.phCondition,
    this.thermalCondition,
    this.npkLocked = false,
    this.npkLockReasonCodes = const [],
    this.soilFertilityState,
    this.soilTextureSource,
    this.soilTextureOverride,
  });

  factory DiagnosticFacts.fromJson(Map<String, dynamic> json) {
    final rawOv = json['soil_texture_override']?.toString().trim();
    return DiagnosticFacts(
      ecCondition: json['ec_condition']?.toString(),
      moistureCondition: json['moisture_condition']?.toString(),
      phCondition: json['ph_condition']?.toString(),
      thermalCondition: json['thermal_condition']?.toString(),
      npkLocked: json['npk_locked'] == true,
      npkLockReasonCodes: ((json['npk_lock_reason_codes'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList(growable: false),
      soilFertilityState: json['soil_fertility_state']?.toString(),
      soilTextureSource: json['soil_texture_source']?.toString(),
      soilTextureOverride: (rawOv != null && rawOv.isNotEmpty) ? rawOv : null,
    );
  }
}

class MeasurementMetadata {
  final String? vwcNoteVi;
  final String? ecScale;
  final String? ecNoteVi;
  final String? phNoteVi;
  final String? tempNoteVi;
  final String? npkReliability;
  final bool drySoilEcArtifactRisk;
  final String? mapSource;
  final double? gridResolutionDeg;
  final double? distanceKm;
  final String? textureSource;
  final String? soilTextureOverride;
  final String? mapNoteVi;
  final bool npkIsLabVerified;
  final bool soilTextureOverridden;

  const MeasurementMetadata({
    this.vwcNoteVi,
    this.ecScale,
    this.ecNoteVi,
    this.phNoteVi,
    this.tempNoteVi,
    this.npkReliability,
    this.drySoilEcArtifactRisk = false,
    this.mapSource,
    this.gridResolutionDeg,
    this.distanceKm,
    this.textureSource,
    this.soilTextureOverride,
    this.mapNoteVi,
    this.npkIsLabVerified = false,
    this.soilTextureOverridden = false,
  });

  factory MeasurementMetadata.fromJson(Map<String, dynamic> json) {
    final sensor = json['sensor_in_situ'] is Map
        ? Map<String, dynamic>.from(json['sensor_in_situ'] as Map)
        : const <String, dynamic>{};
    final priors = json['map_priors'] is Map
        ? Map<String, dynamic>.from(json['map_priors'] as Map)
        : const <String, dynamic>{};
    final lab = json['lab_verified'] is Map
        ? Map<String, dynamic>.from(json['lab_verified'] as Map)
        : const <String, dynamic>{};
    final rawOv = priors['soil_texture_override']?.toString().trim();

    return MeasurementMetadata(
      vwcNoteVi: sensor['vwc_note_vi']?.toString(),
      ecScale: sensor['ec_scale']?.toString(),
      ecNoteVi: sensor['ec_note_vi']?.toString(),
      phNoteVi: sensor['ph_note_vi']?.toString(),
      tempNoteVi: sensor['temp_note_vi']?.toString(),
      npkReliability: sensor['npk_reliability']?.toString(),
      drySoilEcArtifactRisk: sensor['dry_soil_ec_artifact_risk'] == true,
      mapSource: priors['source']?.toString(),
      gridResolutionDeg: (priors['grid_resolution_deg'] as num?)?.toDouble(),
      distanceKm: (priors['distance_km'] as num?)?.toDouble(),
      textureSource: priors['texture_source']?.toString(),
      soilTextureOverride: (rawOv != null && rawOv.isNotEmpty) ? rawOv : null,
      mapNoteVi: priors['note_vi']?.toString(),
      npkIsLabVerified: lab['npk_is_lab_verified'] == true,
      soilTextureOverridden: lab['soil_texture_overridden'] == true,
    );
  }
}

class SoilPillar {
  final String key;
  final String title;
  final String valueText;
  final String status;
  final String statusVi;
  final String shortNote;

  SoilPillar({
    this.key = '',
    required this.title,
    required this.valueText,
    required this.status,
    required this.statusVi,
    this.shortNote = '',
  });

  factory SoilPillar.fromJson(Map<String, dynamic> json) {
    return SoilPillar(
      key: json['key']?.toString() ?? '',
      title: json['title']?.toString() ?? '',
      valueText: json['value_text']?.toString() ?? '',
      status: json['status']?.toString() ?? '',
      statusVi: json['status_vi']?.toString() ?? '',
      shortNote: json['short_note']?.toString() ?? '',
    );
  }
}

class CropSuggestion {
  final String cropNameVi;
  final String cropNameEn;
  final double confidence;
  final double confidencePercent;

  CropSuggestion({
    required this.cropNameVi,
    this.cropNameEn = '',
    required this.confidence,
    double? confidencePercent,
  }) : confidencePercent = confidencePercent ?? (confidence <= 1.0 ? confidence * 100.0 : confidence);

  factory CropSuggestion.fromJson(Map<String, dynamic> json) {
    final rawPercent = (json['confidence_percent'] as num?)?.toDouble();
    final rawConf = (json['confidence'] as num?)?.toDouble() ??
        (json['probability'] as num?)?.toDouble();
    final double normalizedPercent;
    final double normalizedConf;
    if (rawPercent != null) {
      normalizedPercent = rawPercent.clamp(0.0, 100.0);
      normalizedConf = normalizedPercent / 100.0;
    } else if (rawConf != null) {
      normalizedConf = rawConf;
      normalizedPercent = (rawConf <= 1.0 ? rawConf * 100.0 : rawConf).clamp(0.0, 100.0);
    } else {
      normalizedConf = 0.0;
      normalizedPercent = 0.0;
    }

    return CropSuggestion(
      cropNameVi: (json['crop_vi'] ?? json['crop_name_vi'] ?? json['crop'] ?? '').toString(),
      cropNameEn: (json['crop_en'] ?? '').toString(),
      confidence: normalizedConf,
      confidencePercent: normalizedPercent,
    );
  }
}

class ActionStep {
  final int step;
  final String priority;
  final String priorityVi;
  final String title;
  final String detail;

  ActionStep({
    required this.step,
    this.priority = 'CHAM_SOC',
    required this.priorityVi,
    required this.title,
    required this.detail,
  });

  factory ActionStep.fromJson(Map<String, dynamic> json) {
    return ActionStep(
      step: (json['step'] as num?)?.toInt() ?? 1,
      priority: json['priority']?.toString() ?? 'CHAM_SOC',
      priorityVi: json['priority_vi']?.toString() ?? '',
      title: json['title']?.toString() ?? '',
      detail: json['detail']?.toString() ?? '',
    );
  }
}

class SoilProfileSummary {
  final String profileCode;
  final String profileName;
  final String commonMatch;
  final List<String> tags;
  final List<String> measurementWarnings;

  SoilProfileSummary({
    required this.profileCode,
    required this.profileName,
    this.commonMatch = '',
    this.tags = const [],
    this.measurementWarnings = const [],
  });

  factory SoilProfileSummary.fromJson(Map<String, dynamic> json) {
    return SoilProfileSummary(
      profileCode: json['profile_code']?.toString() ?? '',
      profileName: json['profile_name']?.toString() ?? '',
      commonMatch: json['common_match']?.toString() ?? '',
      tags: ((json['tags'] as List?) ?? const []).map((e) => e.toString()).toList(),
      measurementWarnings:
          ((json['measurement_warnings'] as List?) ?? const []).map((e) => e.toString()).toList(),
    );
  }
}

class TargetCropEvaluation {
  final String cropId;
  final String cropVi;
  final double suitabilityScore;
  final double confidencePercent;
  final bool recommended;
  final String recommendationTier;
  final String tierLabelVi;
  final String advisoryVi;

  const TargetCropEvaluation({
    required this.cropId,
    required this.cropVi,
    required this.suitabilityScore,
    required this.confidencePercent,
    required this.recommended,
    required this.recommendationTier,
    required this.tierLabelVi,
    required this.advisoryVi,
  });

  factory TargetCropEvaluation.fromJson(Map<String, dynamic> json) {
    final score = (json['suitability_score'] as num?)?.toDouble() ?? 0.0;
    final pct = (json['confidence_percent'] as num?)?.toDouble() ??
        (score * 100.0).clamp(0.0, 100.0);
    return TargetCropEvaluation(
      cropId: (json['crop_id'] ?? '').toString(),
      cropVi: (json['crop_vi'] ?? json['crop_id'] ?? '').toString(),
      suitabilityScore: score,
      confidencePercent: pct.clamp(0.0, 100.0),
      recommended: json['recommended'] == true,
      recommendationTier:
          (json['recommendation_tier'] ?? 'MODERATE_SUITABILITY').toString(),
      tierLabelVi: (json['tier_label_vi'] ?? 'Đang đánh giá').toString(),
      advisoryVi: (json['advisory_vi'] ?? '').toString(),
    );
  }
}

class AiRecommendation {
  final int? evaluationId;
  final String deviceId;
  final String provider;
  final bool isHardwareError;
  final String overallTitle;
  final String overallSummary;
  final String? primaryRisk;
  final String riskLevel;
  final double? healthScore;
  final double? baseHealthScore;
  final String healthCode;
  final String? healthLabelVi;
  final String? prerequisiteNote;
  final SoilProfileSummary? soilProfile;
  final TargetCropEvaluation? targetCropEvaluation;
  final CropSeasonSummary? activeSeason;
  final StageSoilAnalysis? stageSoilAnalysis;
  final SoilHydraulicsSummary? soilHydraulics;
  final SensorGuardInfo? sensorGuard;
  final AnomalyDetectionInfo? anomalyDetection;
  final DiagnosticFacts? diagnosticFacts;
  final MeasurementMetadata? measurementMetadata;
  final String? confidenceAdvisoryVi;
  final List<String> faultReasons;
  final List<SoilPillar> pillars;
  final List<CropSuggestion> topCrops;
  final List<ActionStep> actionPlan;
  final GeminiMeta? geminiMeta;
  final AiRecommendation? geminiRecommendation;

  AiRecommendation({
    this.evaluationId,
    required this.deviceId,
    this.provider = 'internal',
    required this.isHardwareError,
    required this.overallTitle,
    this.overallSummary = '',
    this.primaryRisk,
    required this.riskLevel,
    this.healthScore,
    this.baseHealthScore,
    required this.healthCode,
    this.healthLabelVi,
    this.prerequisiteNote,
    this.soilProfile,
    this.targetCropEvaluation,
    this.activeSeason,
    this.stageSoilAnalysis,
    this.soilHydraulics,
    this.sensorGuard,
    this.anomalyDetection,
    this.diagnosticFacts,
    this.measurementMetadata,
    this.confidenceAdvisoryVi,
    required this.faultReasons,
    required this.pillars,
    required this.topCrops,
    required this.actionPlan,
    this.geminiMeta,
    this.geminiRecommendation,
  });

  bool get hasSensorGuardAnomaly =>
      anomalyDetection?.isAnomaly == true ||
      (sensorGuard != null && !sensorGuard!.isValidSoil);

  bool get isNpkLocked =>
      diagnosticFacts?.npkLocked == true || stageSoilAnalysis?.npkLocked == true;

  AiRecommendation copyWithGemini({
    GeminiMeta? geminiMeta,
    AiRecommendation? geminiRecommendation,
  }) {
    return AiRecommendation(
      evaluationId: evaluationId,
      deviceId: deviceId,
      provider: provider,
      isHardwareError: isHardwareError,
      overallTitle: overallTitle,
      overallSummary: overallSummary,
      primaryRisk: primaryRisk,
      riskLevel: riskLevel,
      healthScore: healthScore,
      baseHealthScore: baseHealthScore,
      healthCode: healthCode,
      healthLabelVi: healthLabelVi,
      prerequisiteNote: prerequisiteNote,
      soilProfile: soilProfile,
      targetCropEvaluation: targetCropEvaluation,
      activeSeason: activeSeason,
      stageSoilAnalysis: stageSoilAnalysis,
      soilHydraulics: soilHydraulics,
      sensorGuard: sensorGuard,
      anomalyDetection: anomalyDetection,
      diagnosticFacts: diagnosticFacts,
      measurementMetadata: measurementMetadata,
      confidenceAdvisoryVi: confidenceAdvisoryVi,
      faultReasons: faultReasons,
      pillars: pillars,
      topCrops: topCrops,
      actionPlan: actionPlan,
      geminiMeta: geminiMeta ?? this.geminiMeta,
      geminiRecommendation: geminiRecommendation ?? this.geminiRecommendation,
    );
  }

  factory AiRecommendation.fromEvaluationMap(
    Map<String, dynamic> ai, {
    int? evaluationId,
    required String deviceId,
    String defaultProvider = 'internal',
    GeminiMeta? geminiMeta,
    AiRecommendation? geminiRecommendation,
  }) {
    final health = ai['soil_health'] is Map
        ? Map<String, dynamic>.from(ai['soil_health'] as Map)
        : const <String, dynamic>{};
    final isErr = ai['is_hardware_error'] == true;
    final rawCrops =
        (ai['crop_recommendations'] as List?) ?? (ai['top_crops'] as List?) ?? const [];
    final rawProfile = ai['soil_profile'] is Map
        ? Map<String, dynamic>.from(ai['soil_profile'] as Map)
        : null;
    final parsedProfile = (rawProfile != null &&
            (rawProfile['profile_name']?.toString().isNotEmpty ?? false))
        ? SoilProfileSummary.fromJson(rawProfile)
        : null;
    final rawTargetCrop = ai['target_crop_evaluation'] is Map
        ? Map<String, dynamic>.from(ai['target_crop_evaluation'] as Map)
        : null;
    final parsedTargetCrop = (rawTargetCrop != null &&
            (rawTargetCrop['crop_id']?.toString().isNotEmpty ?? false))
        ? TargetCropEvaluation.fromJson(rawTargetCrop)
        : null;
    final rawSeason = ai['active_season'] is Map
        ? Map<String, dynamic>.from(ai['active_season'] as Map)
        : null;
    final parsedSeason = (rawSeason != null &&
            (rawSeason['crop_id']?.toString().isNotEmpty ?? false))
        ? CropSeasonSummary.fromJson(rawSeason)
        : null;
    final rawStage = ai['stage_soil_analysis'] is Map
        ? Map<String, dynamic>.from(ai['stage_soil_analysis'] as Map)
        : null;
    final parsedStage = (rawStage != null &&
            (rawStage['growth_stage']?.toString().isNotEmpty ?? false))
        ? StageSoilAnalysis.fromJson(rawStage)
        : null;
    final rawHyd = ai['soil_hydraulics'] is Map
        ? Map<String, dynamic>.from(ai['soil_hydraulics'] as Map)
        : null;
    final parsedHyd = rawHyd != null ? SoilHydraulicsSummary.fromJson(rawHyd) : null;

    final rawSg = ai['sensor_guard'] is Map
        ? Map<String, dynamic>.from(ai['sensor_guard'] as Map)
        : null;
    final parsedSg = rawSg != null ? SensorGuardInfo.fromJson(rawSg) : null;

    final rawAnom = ai['anomaly_detection'] is Map
        ? Map<String, dynamic>.from(ai['anomaly_detection'] as Map)
        : null;
    final parsedAnom = rawAnom != null ? AnomalyDetectionInfo.fromJson(rawAnom) : null;

    final rawFacts = ai['diagnostic_facts'] is Map
        ? Map<String, dynamic>.from(ai['diagnostic_facts'] as Map)
        : null;
    final parsedFacts = rawFacts != null ? DiagnosticFacts.fromJson(rawFacts) : null;

    final rawMeasMeta = ai['measurement_metadata'] is Map
        ? Map<String, dynamic>.from(ai['measurement_metadata'] as Map)
        : null;
    final parsedMeasMeta =
        rawMeasMeta != null ? MeasurementMetadata.fromJson(rawMeasMeta) : null;

    final rawLabelVi = health['label_vi']?.toString().trim();
    final rawConfAdv = ai['confidence_advisory_vi']?.toString().trim();

    return AiRecommendation(
      evaluationId: evaluationId,
      deviceId: deviceId,
      provider: (ai['provider'] ?? defaultProvider).toString(),
      isHardwareError: isErr,
      overallTitle: (ai['overall_title'] ?? ai['message'] ?? 'Chẩn đoán đất AI').toString(),
      overallSummary: ai['overall_summary']?.toString() ?? '',
      primaryRisk: ai['primary_risk']?.toString(),
      riskLevel: ai['risk_level']?.toString() ?? 'UNKNOWN',
      healthScore: (health['health_score'] as num?)?.toDouble(),
      baseHealthScore: (health['base_health_score'] as num?)?.toDouble(),
      healthCode: health['code']?.toString() ?? (isErr ? 'HARDWARE_ERROR' : 'UNKNOWN'),
      healthLabelVi: (rawLabelVi != null && rawLabelVi.isNotEmpty) ? rawLabelVi : null,
      prerequisiteNote: ai['crop_prerequisite_note']?.toString(),
      soilProfile: parsedProfile,
      targetCropEvaluation: parsedTargetCrop,
      activeSeason: parsedSeason,
      stageSoilAnalysis: parsedStage,
      soilHydraulics: parsedHyd,
      sensorGuard: parsedSg,
      anomalyDetection: parsedAnom,
      diagnosticFacts: parsedFacts,
      measurementMetadata: parsedMeasMeta,
      confidenceAdvisoryVi:
          (rawConfAdv != null && rawConfAdv.isNotEmpty) ? rawConfAdv : null,
      faultReasons:
          ((ai['fault_reasons'] as List?) ?? const []).map((e) => e.toString()).toList(),
      pillars: ((ai['pillars'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => SoilPillar.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      topCrops: rawCrops
          .whereType<Map>()
          .map((e) => CropSuggestion.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      actionPlan: ((ai['action_plan'] as List?) ?? const [])
          .whereType<Map>()
          .map((e) => ActionStep.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      geminiMeta: geminiMeta,
      geminiRecommendation: geminiRecommendation,
    );
  }

  factory AiRecommendation.fromJson(Map<String, dynamic> json) {
    final ai = (json['ai_evaluation'] as Map<String, dynamic>?) ?? {};
    final evalId = (json['evaluation_id'] as num?)?.toInt();
    final devId = json['device_id']?.toString() ?? '';

    final rawGemMeta = json['gemini_meta'] is Map
        ? Map<String, dynamic>.from(json['gemini_meta'] as Map)
        : null;
    final parsedGemMeta = rawGemMeta != null ? GeminiMeta.fromJson(rawGemMeta) : null;

    final rawGemEval = json['gemini_evaluation'] is Map
        ? Map<String, dynamic>.from(json['gemini_evaluation'] as Map)
        : null;
    final parsedGemRec = rawGemEval != null
        ? AiRecommendation.fromEvaluationMap(
            rawGemEval,
            evaluationId: evalId,
            deviceId: devId,
            defaultProvider: 'gemini',
          )
        : null;

    return AiRecommendation.fromEvaluationMap(
      ai,
      evaluationId: evalId,
      deviceId: devId,
      defaultProvider: 'internal',
      geminiMeta: parsedGemMeta,
      geminiRecommendation: parsedGemRec,
    );
  }
}
