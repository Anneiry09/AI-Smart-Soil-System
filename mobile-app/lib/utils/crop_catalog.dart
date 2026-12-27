/// Danh mục 29 loại cây trồng chuẩn đồng bộ 1:1 với Model 1 (Crop SDM v1.2) ở backend,
/// kèm tùy chọn "Đất trống" (null/rỗng) khi người dùng chưa trồng cây.
class CropOption {
  final String? cropId; // null = Đất trống
  final String nameVi;
  final String groupVi;

  const CropOption({
    required this.cropId,
    required this.nameVi,
    required this.groupVi,
  });
}

class CropCatalog {
  CropCatalog._();

  static const String emptyCropShortLabel = 'Đất trống';
  static const String emptyCropFullLabel = 'Đất trống (chưa trồng gì)';

  static const List<CropOption> allOptions = [
    CropOption(cropId: null, nameVi: emptyCropFullLabel, groupVi: 'Tự gợi ý cây'),
    CropOption(cropId: 'durian', nameVi: 'Sầu riêng', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'coffee_robusta', nameVi: 'Cà phê Robusta', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'coffee_arabica', nameVi: 'Cà phê Arabica', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'pepper', nameVi: 'Hồ tiêu', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'avocado', nameVi: 'Bơ', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'dragon_fruit', nameVi: 'Thanh long', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'mango', nameVi: 'Xoài', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'orange', nameVi: 'Cam', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'grapefruitetc', nameVi: 'Bưởi', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'banana', nameVi: 'Chuối', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'coconut', nameVi: 'Dừa', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'pineapple', nameVi: 'Dứa', groupVi: 'Cây ăn trái'),
    CropOption(cropId: 'watermelon', nameVi: 'Dưa hấu', groupVi: 'Ngắn ngày'),
    CropOption(cropId: 'rice', nameVi: 'Lúa nước', groupVi: 'Lương thực'),
    CropOption(cropId: 'maize', nameVi: 'Ngô', groupVi: 'Lương thực'),
    CropOption(cropId: 'cassava', nameVi: 'Sắn', groupVi: 'Lương thực'),
    CropOption(cropId: 'sweetpotato', nameVi: 'Khoai lang', groupVi: 'Lương thực'),
    CropOption(cropId: 'potato', nameVi: 'Khoai tây', groupVi: 'Ngắn ngày'),
    CropOption(cropId: 'sugarcane', nameVi: 'Mía đường', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'rubber', nameVi: 'Cao su', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'cashew', nameVi: 'Điều', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'tea', nameVi: 'Chè', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'cinnamon', nameVi: 'Quế', groupVi: 'Công nghiệp'),
    CropOption(cropId: 'groundnut', nameVi: 'Lạc', groupVi: 'Ngắn ngày'),
    CropOption(cropId: 'pimento', nameVi: 'Ớt', groupVi: 'Rau màu'),
    CropOption(cropId: 'onion', nameVi: 'Hành', groupVi: 'Rau màu'),
    CropOption(cropId: 'cabbage', nameVi: 'Bắp cải', groupVi: 'Rau màu'),
    CropOption(cropId: 'cauliflower', nameVi: 'Súp lơ', groupVi: 'Rau màu'),
    CropOption(cropId: 'cucumberetc', nameVi: 'Dưa chuột', groupVi: 'Rau màu'),
  ];

  static final Map<String, CropOption> _byId = {
    for (final opt in allOptions)
      if (opt.cropId != null) opt.cropId!: opt,
  };

  /// Trả về tên ngắn gọn của cây (hoặc 'Đất trống' khi null/rỗng).
  static String shortLabel(String? cropId) {
    final cleaned = cropId?.trim();
    if (cleaned == null || cleaned.isEmpty) return emptyCropShortLabel;
    return _byId[cleaned]?.nameVi ?? cleaned;
  }

  /// Trả về tên đầy đủ dùng trong dropdown/sheet.
  static String fullLabel(String? cropId) {
    final cleaned = cropId?.trim();
    if (cleaned == null || cleaned.isEmpty) return emptyCropFullLabel;
    return _byId[cleaned]?.nameVi ?? cleaned;
  }

  /// Chuẩn hóa mã cây hợp lệ theo danh mục 29 cây (trả null nếu là Đất trống hoặc không thuộc danh mục).
  static String? normalizeKnownCropId(String? raw) {
    final cleaned = raw?.trim();
    if (cleaned == null || cleaned.isEmpty) return null;
    if (_byId.containsKey(cleaned)) return cleaned;
    final lower = cleaned.toLowerCase();
    for (final opt in allOptions) {
      if (opt.cropId != null && opt.nameVi.toLowerCase() == lower) {
        return opt.cropId;
      }
    }
    return null;
  }
}

/// Danh mục 7 nhóm loại đất thực địa đồng bộ 1:1 với `soil_texture_presets` ở backend
/// (kèm tùy chọn null = Tự động theo GPS / SoilGrids).
class SoilTypeOption {
  final String? soilTypeId;
  final String labelVi;

  const SoilTypeOption({
    required this.soilTypeId,
    required this.labelVi,
  });
}

class SoilTypeCatalog {
  SoilTypeCatalog._();

  static const String autoLabelVi = 'Tự động theo GPS';

  static const List<SoilTypeOption> allOptions = [
    SoilTypeOption(soilTypeId: null, labelVi: autoLabelVi),
    SoilTypeOption(soilTypeId: 'sand', labelVi: 'Đất cát / Cát ven biển'),
    SoilTypeOption(soilTypeId: 'loamy_sand', labelVi: 'Đất cát pha thịt'),
    SoilTypeOption(soilTypeId: 'sandy_loam', labelVi: 'Đất thịt pha cát / Đất xám nhẹ'),
    SoilTypeOption(soilTypeId: 'loam', labelVi: 'Đất thịt trung bình'),
    SoilTypeOption(soilTypeId: 'red_basalt', labelVi: 'Đất đỏ bazan'),
    SoilTypeOption(soilTypeId: 'alluvial_clay', labelVi: 'Đất phù sa thịt sét'),
    SoilTypeOption(soilTypeId: 'acid_sulfate', labelVi: 'Đất phèn / Phèn trũng'),
  ];

  static final Map<String, SoilTypeOption> _byId = {
    for (final opt in allOptions)
      if (opt.soilTypeId != null) opt.soilTypeId!: opt,
  };

  static String labelVi(String? soilTypeId) {
    final cleaned = soilTypeId?.trim();
    if (cleaned == null || cleaned.isEmpty) return autoLabelVi;
    return _byId[cleaned]?.labelVi ?? cleaned;
  }

  static String? normalizeKnownSoilType(String? raw) {
    final cleaned = raw?.trim();
    if (cleaned == null || cleaned.isEmpty) return null;
    if (_byId.containsKey(cleaned)) return cleaned;
    final lower = cleaned.toLowerCase();
    for (final opt in allOptions) {
      if (opt.soilTypeId != null && opt.labelVi.toLowerCase() == lower) {
        return opt.soilTypeId;
      }
    }
    return null;
  }
}
