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

class GeminiMeta {
  final String status; // PENDING | COMPLETED | FAILED | DISABLED
  final String? model;
  final DateTime? updatedAt;
  final int? latencyMs;
  final String? error;

  const GeminiMeta({
    required this.status,
    this.model,
    this.updatedAt,
    this.latencyMs,
    this.error,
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
  final String healthCode;
  final String? prerequisiteNote;
  final SoilProfileSummary? soilProfile;
  final TargetCropEvaluation? targetCropEvaluation;
  final CropSeasonSummary? activeSeason;
  final StageSoilAnalysis? stageSoilAnalysis;
  final SoilHydraulicsSummary? soilHydraulics;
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
    required this.healthCode,
    this.prerequisiteNote,
    this.soilProfile,
    this.targetCropEvaluation,
    this.activeSeason,
    this.stageSoilAnalysis,
    this.soilHydraulics,
    required this.faultReasons,
    required this.pillars,
    required this.topCrops,
    required this.actionPlan,
    this.geminiMeta,
    this.geminiRecommendation,
  });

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
      healthCode: healthCode,
      prerequisiteNote: prerequisiteNote,
      soilProfile: soilProfile,
      targetCropEvaluation: targetCropEvaluation,
      activeSeason: activeSeason,
      stageSoilAnalysis: stageSoilAnalysis,
      soilHydraulics: soilHydraulics,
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
    final health = (ai['soil_health'] as Map<String, dynamic>?) ?? {};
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
      healthCode: health['code']?.toString() ?? (isErr ? 'HARDWARE_ERROR' : 'UNKNOWN'),
      prerequisiteNote: ai['crop_prerequisite_note']?.toString(),
      soilProfile: parsedProfile,
      targetCropEvaluation: parsedTargetCrop,
      activeSeason: parsedSeason,
      stageSoilAnalysis: parsedStage,
      soilHydraulics: parsedHyd,
      faultReasons:
          ((ai['fault_reasons'] as List?) ?? const []).map((e) => e.toString()).toList(),
      pillars: ((ai['pillars'] as List?) ?? const [])
          .map((e) => SoilPillar.fromJson(Map<String, dynamic>.from(e as Map)))
          .toList(),
      topCrops: rawCrops
          .map((e) => CropSuggestion.fromJson(Map<String, dynamic>.from(e as Map)))
          .toList(),
      actionPlan: ((ai['action_plan'] as List?) ?? const [])
          .map((e) => ActionStep.fromJson(Map<String, dynamic>.from(e as Map)))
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
