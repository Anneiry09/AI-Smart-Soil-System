import 'package:flutter/material.dart';

class CropStageOption {
  final String stage;
  final int order;
  final String labelVi;
  final String shortLabelVi;
  final String descriptionVi;
  final IconData icon;

  const CropStageOption({
    required this.stage,
    required this.order,
    required this.labelVi,
    required this.shortLabelVi,
    required this.descriptionVi,
    required this.icon,
  });
}

class CropStageCatalog {
  CropStageCatalog._();

  static const List<CropStageOption> allStages = [
    CropStageOption(
      stage: 'fallow_prep',
      order: 1,
      labelVi: 'Đất trống / Chuẩn bị vụ',
      shortLabelVi: 'Chuẩn bị đất',
      descriptionVi: 'Cải tạo pH, xả mặn và bón lót hữu cơ trước khi xuống giống.',
      icon: Icons.layers_outlined,
    ),
    CropStageOption(
      stage: 'seedling',
      order: 2,
      labelVi: 'Cây con / Mới gieo trồng',
      shortLabelVi: 'Cây con',
      descriptionVi: 'Rễ non nhạy mặn & khô hạn; giữ ẩm đều và ưu tiên Lân (P) kích rễ.',
      icon: Icons.spa_outlined,
    ),
    CropStageOption(
      stage: 'vegetative',
      order: 3,
      labelVi: 'Sinh trưởng thân lá / Kiến thiết',
      shortLabelVi: 'Thân lá',
      descriptionVi: 'Phát triển thân, cành, tán lá; ưu tiên Đạm (N) cân đối và giữ ẩm ổn định.',
      icon: Icons.eco_outlined,
    ),
    CropStageOption(
      stage: 'flowering',
      order: 4,
      labelVi: 'Phân hóa mầm hoa / Ra bông',
      shortLabelVi: 'Ra bông',
      descriptionVi: 'Tăng Lân (P) & Kali (K), hãm Đạm (N) và kiểm soát ẩm chặt để giữ hoa.',
      icon: Icons.local_florist_outlined,
    ),
    CropStageOption(
      stage: 'fruiting',
      order: 5,
      labelVi: 'Đậu trái / Nuôi trái – Làm hạt',
      shortLabelVi: 'Nuôi trái',
      descriptionVi: 'Giữ ẩm ổn định cao tránh nứt/rụng trái, tăng Kali (K) nuôi trái/hạt.',
      icon: Icons.park_outlined,
    ),
    CropStageOption(
      stage: 'pre_harvest',
      order: 6,
      labelVi: 'Gần thu hoạch / Chín',
      shortLabelVi: 'Gần thu hoạch',
      descriptionVi: 'Giảm tưới dần và ngưng Đạm để tăng độ ngọt, chất khô.',
      icon: Icons.agriculture_outlined,
    ),
    CropStageOption(
      stage: 'post_harvest',
      order: 7,
      labelVi: 'Phục hồi sau thu hoạch',
      shortLabelVi: 'Phục hồi',
      descriptionVi: 'Rửa muối tích tụ, kiểm tra pH và bổ sung hữu cơ tái tạo bộ rễ.',
      icon: Icons.autorenew_rounded,
    ),
  ];

  static final Map<String, CropStageOption> _byId = {
    for (final s in allStages) s.stage: s,
  };

  static CropStageOption? byId(String? stage) {
    if (stage == null) return null;
    return _byId[stage.trim().toLowerCase()];
  }

  static String shortLabel(String? stage) {
    return byId(stage)?.shortLabelVi ?? (stage ?? '');
  }

  static String fullLabel(String? stage) {
    return byId(stage)?.labelVi ?? (stage ?? '');
  }
}
