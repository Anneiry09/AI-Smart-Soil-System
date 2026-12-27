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

  /// 13 loại cây lâu năm (khớp 1:1 với nhóm `perennial_high_capex` ở Backend).
  static const Set<String> perennialCropIds = {
    'durian',
    'coconut',
    'rubber',
    'cinnamon',
    'coffee_robusta',
    'coffee_arabica',
    'pepper',
    'orange',
    'grapefruitetc',
    'mango',
    'avocado',
    'tea',
    'cashew',
  };

  /// Trả về `true` nếu mã cây thuộc nhóm cây lâu năm (cho phép nhập nhanh chỉ năm trồng).
  static bool isPerennial(String? cropId) {
    final normalized = normalizeKnownCropId(cropId);
    return normalized != null && perennialCropIds.contains(normalized);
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
  final List<String> aliases;

  const SoilTypeOption({
    required this.soilTypeId,
    required this.labelVi,
    this.aliases = const [],
  });

  factory SoilTypeOption.fromJson(Map<String, dynamic> json) {
    final rawId = json['id']?.toString().trim();
    return SoilTypeOption(
      soilTypeId: (rawId != null && rawId.isNotEmpty) ? rawId : null,
      labelVi: (json['label_vi'] ?? rawId ?? '').toString(),
      aliases: ((json['aliases'] as List?) ?? const [])
          .map((e) => e.toString())
          .toList(growable: false),
    );
  }
}

class SoilTypeCatalog {
  SoilTypeCatalog._();

  static const String autoLabelVi = 'Tự động theo GPS';

  static const List<SoilTypeOption> allOptions = [
    SoilTypeOption(soilTypeId: null, labelVi: autoLabelVi),
    SoilTypeOption(
      soilTypeId: 'sand',
      labelVi: 'Đất cát / Cát ven biển',
      aliases: ['sand', 'cat', 'dat cat', 'dat cat ven bien', 'cat trang'],
    ),
    SoilTypeOption(
      soilTypeId: 'loamy_sand',
      labelVi: 'Đất cát pha thịt',
      aliases: ['loamy_sand', 'loamy sand', 'cat pha', 'dat cat pha', 'dat cat pha thit'],
    ),
    SoilTypeOption(
      soilTypeId: 'sandy_loam',
      labelVi: 'Đất thịt pha cát / Đất xám nhẹ',
      aliases: ['sandy_loam', 'sandy loam', 'thit pha cat', 'dat thit pha cat', 'dat xam', 'dat xam bac mau'],
    ),
    SoilTypeOption(
      soilTypeId: 'loam',
      labelVi: 'Đất thịt trung bình',
      aliases: ['loam', 'dat thit', 'thit trung binh', 'dat thit trung binh'],
    ),
    SoilTypeOption(
      soilTypeId: 'red_basalt',
      labelVi: 'Đất đỏ bazan',
      aliases: ['red_basalt', 'red basalt', 'basalt', 'bazan', 'dat do', 'dat do bazan', 'ferralitic'],
    ),
    SoilTypeOption(
      soilTypeId: 'alluvial_clay',
      labelVi: 'Đất phù sa thịt sét',
      aliases: ['alluvial_clay', 'alluvial', 'phu sa', 'dat phu sa', 'dat phu sa thit set', 'silty_clay', 'clay'],
    ),
    SoilTypeOption(
      soilTypeId: 'acid_sulfate',
      labelVi: 'Đất phèn / Phèn trũng',
      aliases: ['acid_sulfate', 'acid sulfate', 'dat phen', 'phen', 'dat phen trung'],
    ),
  ];

  static List<SoilTypeOption>? _dynamicOptions;

  /// Danh sách tùy chọn hiện hành (ưu tiên metadata nạp từ backend, fallback tĩnh khi offline).
  static List<SoilTypeOption> get currentOptions => _dynamicOptions ?? allOptions;

  /// Cập nhật danh sách preset động từ `GET /api/v1/soil-ai/stages` (luôn giữ mục Auto đầu tiên).
  static void updateFromMetadata(List<SoilTypeOption> presets) {
    final valid = presets
        .where((o) => o.soilTypeId != null && o.soilTypeId!.trim().isNotEmpty)
        .toList(growable: false);
    if (valid.isEmpty) return;
    _dynamicOptions = <SoilTypeOption>[
      const SoilTypeOption(soilTypeId: null, labelVi: autoLabelVi),
      ...valid,
    ];
  }

  static void resetToDefaults() {
    _dynamicOptions = null;
  }

  static String _stripVietnameseDiacritics(String input) {
    const map = <String, String>{
      'à': 'a', 'á': 'a', 'ạ': 'a', 'ả': 'a', 'ã': 'a',
      'â': 'a', 'ầ': 'a', 'ấ': 'a', 'ậ': 'a', 'ẩ': 'a', 'ẫ': 'a',
      'ă': 'a', 'ằ': 'a', 'ắ': 'a', 'ặ': 'a', 'ẳ': 'a', 'ẵ': 'a',
      'è': 'e', 'é': 'e', 'ẹ': 'e', 'ẻ': 'e', 'ẽ': 'e',
      'ê': 'e', 'ề': 'e', 'ế': 'e', 'ệ': 'e', 'ể': 'e', 'ễ': 'e',
      'ì': 'i', 'í': 'i', 'ị': 'i', 'ỉ': 'i', 'ĩ': 'i',
      'ò': 'o', 'ó': 'o', 'ọ': 'o', 'ỏ': 'o', 'õ': 'o',
      'ô': 'o', 'ồ': 'o', 'ố': 'o', 'ộ': 'o', 'ổ': 'o', 'ỗ': 'o',
      'ơ': 'o', 'ờ': 'o', 'ớ': 'o', 'ợ': 'o', 'ở': 'o', 'ỡ': 'o',
      'ù': 'u', 'ú': 'u', 'ụ': 'u', 'ủ': 'u', 'ũ': 'u',
      'ư': 'u', 'ừ': 'u', 'ứ': 'u', 'ự': 'u', 'ử': 'u', 'ữ': 'u',
      'ỳ': 'y', 'ý': 'y', 'ỵ': 'y', 'ỷ': 'y', 'ỹ': 'y',
      'đ': 'd',
    };
    final buf = StringBuffer();
    final lower = input.toLowerCase();
    for (int i = 0; i < lower.length; i++) {
      final ch = lower[i];
      buf.write(map[ch] ?? ch);
    }
    return buf.toString();
  }

  static String _normalizeToken(String raw) {
    return _stripVietnameseDiacritics(raw.trim())
        .replaceAll(RegExp(r'[^a-z0-9]+'), ' ')
        .trim();
  }

  static String labelVi(String? soilTypeId) {
    final cleaned = soilTypeId?.trim();
    if (cleaned == null || cleaned.isEmpty) return autoLabelVi;
    final normalized = normalizeKnownSoilType(cleaned);
    if (normalized != null) {
      for (final opt in currentOptions) {
        if (opt.soilTypeId == normalized) return opt.labelVi;
      }
    }
    return cleaned;
  }

  static String? normalizeKnownSoilType(String? raw) {
    final cleaned = raw?.trim();
    if (cleaned == null || cleaned.isEmpty) return null;
    final opts = currentOptions;
    for (final opt in opts) {
      if (opt.soilTypeId != null && opt.soilTypeId == cleaned) {
        return opt.soilTypeId;
      }
    }
    final token = _normalizeToken(cleaned);
    if (token.isEmpty) return null;
    for (final opt in opts) {
      if (opt.soilTypeId == null) continue;
      if (_normalizeToken(opt.soilTypeId!) == token ||
          _normalizeToken(opt.labelVi) == token) {
        return opt.soilTypeId;
      }
      for (final alias in opt.aliases) {
        if (_normalizeToken(alias) == token) {
          return opt.soilTypeId;
        }
      }
    }
    return null;
  }

  /// Trả về giá trị và danh sách mục an toàn cho `DropdownButtonFormField<String?>`:
  /// - Nếu là preset chuẩn hoặc alias tiếng Việt (vd "Đất thịt" -> "loam"): ánh xạ về ID chuẩn.
  /// - Nếu là chuỗi tự do cũ lạ (vd "Đất sỏi cơm"): giữ nguyên giá trị bằng mục tạm `(giá trị cũ)`
  ///   để không crash dropdown và không làm mất dữ liệu gốc khi người dùng chỉ sửa tên lô.
  static ({String? value, List<SoilTypeOption> options}) resolveForDropdown(
    String? raw,
  ) {
    final base = List<SoilTypeOption>.from(currentOptions);
    final cleaned = raw?.trim();
    if (cleaned == null || cleaned.isEmpty) {
      return (value: null, options: base);
    }
    final normalized = normalizeKnownSoilType(cleaned);
    if (normalized != null) {
      return (value: normalized, options: base);
    }
    base.add(
      SoilTypeOption(
        soilTypeId: cleaned,
        labelVi: '$cleaned (giá trị cũ)',
      ),
    );
    return (value: cleaned, options: base);
  }
}
