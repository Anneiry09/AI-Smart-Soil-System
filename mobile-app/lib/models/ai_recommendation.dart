class SoilPillar {
  final String title;
  final String valueText;
  final String status;
  final String statusVi;

  SoilPillar({
    required this.title,
    required this.valueText,
    required this.status,
    required this.statusVi,
  });

  factory SoilPillar.fromJson(Map<String, dynamic> json) {
    return SoilPillar(
      title: json['title']?.toString() ?? '',
      valueText: json['value_text']?.toString() ?? '',
      status: json['status']?.toString() ?? '',
      statusVi: json['status_vi']?.toString() ?? '',
    );
  }
}

class CropSuggestion {
  final String cropNameVi;
  final double confidence;

  CropSuggestion({required this.cropNameVi, required this.confidence});

  factory CropSuggestion.fromJson(Map<String, dynamic> json) {
    return CropSuggestion(
      cropNameVi: (json['crop_vi'] ?? json['crop_name_vi'] ?? json['crop'] ?? '').toString(),
      confidence: (json['confidence'] as num?)?.toDouble() ?? (json['probability'] as num?)?.toDouble() ?? 0.0,
    );
  }
}

class ActionStep {
  final int step;
  final String priorityVi;
  final String title;
  final String detail;

  ActionStep({
    required this.step,
    required this.priorityVi,
    required this.title,
    required this.detail,
  });

  factory ActionStep.fromJson(Map<String, dynamic> json) {
    return ActionStep(
      step: (json['step'] as num?)?.toInt() ?? 1,
      priorityVi: json['priority_vi']?.toString() ?? '',
      title: json['title']?.toString() ?? '',
      detail: json['detail']?.toString() ?? '',
    );
  }
}

class AiRecommendation {
  final int? evaluationId;
  final String deviceId;
  final bool isHardwareError;
  final String overallTitle;
  final String riskLevel;
  final double? healthScore;
  final String healthCode;
  final String? prerequisiteNote;
  final List<String> faultReasons;
  final List<SoilPillar> pillars;
  final List<CropSuggestion> topCrops;
  final List<ActionStep> actionPlan;

  AiRecommendation({
    this.evaluationId,
    required this.deviceId,
    required this.isHardwareError,
    required this.overallTitle,
    required this.riskLevel,
    this.healthScore,
    required this.healthCode,
    this.prerequisiteNote,
    required this.faultReasons,
    required this.pillars,
    required this.topCrops,
    required this.actionPlan,
  });

  factory AiRecommendation.fromJson(Map<String, dynamic> json) {
    final ai = (json['ai_evaluation'] as Map<String, dynamic>?) ?? {};
    final health = (ai['soil_health'] as Map<String, dynamic>?) ?? {};
    final isErr = ai['is_hardware_error'] == true;

    return AiRecommendation(
      evaluationId: (json['evaluation_id'] as num?)?.toInt(),
      deviceId: json['device_id']?.toString() ?? 'ESP32_SOIL_01',
      isHardwareError: isErr,
      overallTitle: (ai['overall_title'] ?? ai['message'] ?? 'Chẩn đoán đất AI').toString(),
      riskLevel: ai['risk_level']?.toString() ?? 'UNKNOWN',
      healthScore: (health['health_score'] as num?)?.toDouble(),
      healthCode: health['code']?.toString() ?? (isErr ? 'HARDWARE_ERROR' : 'UNKNOWN'),
      prerequisiteNote: ai['crop_prerequisite_note']?.toString(),
      faultReasons: ((ai['fault_reasons'] as List?) ?? []).map((e) => e.toString()).toList(),
      pillars: ((ai['pillars'] as List?) ?? [])
          .map((e) => SoilPillar.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      topCrops: ((ai['top_crops'] as List?) ?? [])
          .map((e) => CropSuggestion.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
      actionPlan: ((ai['action_plan'] as List?) ?? [])
          .map((e) => ActionStep.fromJson(Map<String, dynamic>.from(e)))
          .toList(),
    );
  }
}
