import 'package:flutter/material.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';

/// Ngưỡng sai số GPS (mét) để tự động lưu tọa độ sau khi đo xong mà không cần ghim tay.
const double kAutoSaveGpsAccuracyMaxM = 12.0;

/// Trả về `true` khi độ chính xác GPS đủ tốt (`<= 12 m`) để tự động lưu vị trí.
bool shouldAutoSaveGpsLocation(double? accuracyM) {
  return accuracyM != null &&
      accuracyM.isFinite &&
      accuracyM > 0 &&
      accuracyM <= kAutoSaveGpsAccuracyMaxM;
}

/// Màu định danh ổn định cho từng lô vườn trên bản đồ & thanh chọn lô.
Color zoneAccentColor(int zoneId) {
  const palette = <Color>[
    AppColors.botanical,
    AppColors.water,
    AppColors.ecAccent,
    AppColors.tempAccent,
    Color(0xFF0F766E),
    Color(0xFFB45309),
  ];
  return palette[zoneId.abs() % palette.length];
}

/// Bottom sheet chọn lô vườn đang làm việc, sửa cây trồng hoặc tạo nhanh lô mới
/// (chỉ 2 trường: Tên lô + Loại cây đang trồng / Đất trống).
Future<FarmZoneItem?> showZonePickerSheet(
  BuildContext context, {
  required List<FarmZoneItem> zones,
  int? selectedZoneId,
  bool requireForMeasure = false,
  bool isOfflineMode = false,
  Future<FarmZoneItem> Function(String name, String? cropType, String? soilType)?
      onCreateZone,
  Future<FarmZoneItem> Function(
    int zoneId,
    String name,
    String? cropType,
    String? soilType,
  )?
      onUpdateZone,
}) {
  return showModalBottomSheet<FarmZoneItem>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: _ZonePickerSheetBody(
        initialZones: zones,
        selectedZoneId: selectedZoneId,
        requireForMeasure: requireForMeasure,
        isOfflineMode: isOfflineMode,
        onCreateZone: onCreateZone,
        onUpdateZone: onUpdateZone,
      ),
    ),
  );
}

/// Bottom sheet sửa nhanh tên lô & loại cây đang trồng cho 1 lô cụ thể.
Future<FarmZoneItem?> showEditZoneCropSheet(
  BuildContext context, {
  required FarmZoneItem zone,
  Future<FarmZoneItem> Function(
    int zoneId,
    String name,
    String? cropType,
    String? soilType,
  )?
      onUpdateZone,
}) {
  return showModalBottomSheet<FarmZoneItem>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: _ZoneEditorFormSheet(
        existingZone: zone,
        submitLabel: 'Lưu thay đổi',
        onSubmit: (name, cropId, soilType) async {
          if (onUpdateZone != null) {
            return onUpdateZone(zone.id, name, cropId, soilType);
          }
          return ApiService.updateZone(
            zoneId: zone.id,
            name: name,
            cropType: cropId,
            soilType: soilType,
            updateSoilType: true,
            farmName: zone.farmName,
          );
        },
      ),
    ),
  );
}

class _ZonePickerSheetBody extends StatefulWidget {
  final List<FarmZoneItem> initialZones;
  final int? selectedZoneId;
  final bool requireForMeasure;
  final bool isOfflineMode;
  final Future<FarmZoneItem> Function(
    String name,
    String? cropType,
    String? soilType,
  )?
      onCreateZone;
  final Future<FarmZoneItem> Function(
    int zoneId,
    String name,
    String? cropType,
    String? soilType,
  )?
      onUpdateZone;

  const _ZonePickerSheetBody({
    required this.initialZones,
    required this.selectedZoneId,
    required this.requireForMeasure,
    required this.isOfflineMode,
    this.onCreateZone,
    this.onUpdateZone,
  });

  @override
  State<_ZonePickerSheetBody> createState() => _ZonePickerSheetBodyState();
}

class _ZonePickerSheetBodyState extends State<_ZonePickerSheetBody> {
  late List<FarmZoneItem> _zones;
  bool _creatingNew = false;
  FarmZoneItem? _editingZone;

  @override
  void initState() {
    super.initState();
    _zones = List<FarmZoneItem>.from(widget.initialZones);
    if (_zones.isEmpty && !widget.isOfflineMode) {
      _creatingNew = true;
    }
  }

  @override
  Widget build(BuildContext context) {
    if (_creatingNew || _editingZone != null) {
      final editing = _editingZone;
      return _ZoneEditorFormSheet(
        existingZone: editing,
        onBack: _zones.isNotEmpty
            ? () => setState(() {
                  _creatingNew = false;
                  _editingZone = null;
                })
            : null,
        submitLabel: editing != null
            ? 'Lưu thay đổi'
            : (widget.requireForMeasure
                ? 'Lưu lô & Bắt đầu đo ngay'
                : 'Lưu lô vườn'),
        onSubmit: (name, cropId, soilType) async {
          if (editing != null) {
            final updated = widget.onUpdateZone != null
                ? await widget.onUpdateZone!(editing.id, name, cropId, soilType)
                : await ApiService.updateZone(
                    zoneId: editing.id,
                    name: name,
                    cropType: cropId,
                    soilType: soilType,
                    updateSoilType: true,
                    farmName: editing.farmName,
                  );
            return updated;
          }
          final created = widget.onCreateZone != null
              ? await widget.onCreateZone!(name, cropId, soilType)
              : await ApiService.createQuickZone(
                  name,
                  cropType: cropId,
                  soilType: soilType,
                );
          return created;
        },
      );
    }

    return ConstrainedBox(
      constraints: BoxConstraints(
        maxHeight: MediaQuery.of(context).size.height * 0.82,
      ),
      child: Padding(
        padding: const EdgeInsets.fromLTRB(16, 10, 16, 16),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: Container(
                width: 36,
                height: 4,
                decoration: BoxDecoration(
                  color: AppColors.borderStrong,
                  borderRadius: BorderRadius.circular(999),
                ),
              ),
            ),
            const SizedBox(height: 12),
            Row(
              children: [
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        widget.requireForMeasure
                            ? 'Chọn lô vườn trước khi đo'
                            : 'Chọn lô vườn đang làm việc',
                        style: const TextStyle(
                          fontSize: 16.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      const SizedBox(height: 2),
                      const Text(
                        'Mỗi lô có bản đồ riêng và loại cây cho AI phân tích',
                        style: TextStyle(
                          fontSize: 13,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'Đóng',
                  onPressed: () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close_rounded, size: 20),
                ),
              ],
            ),
            const SizedBox(height: 12),
            if (_zones.isEmpty)
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: AppColors.warningBg,
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: AppColors.warningBorder),
                ),
                child: const Text(
                  'Chưa có lô vườn nào trên máy. Hãy kết nối mạng để tạo lô vườn đầu tiên.',
                  style: TextStyle(
                    fontSize: 13.5,
                    color: AppColors.warningInk,
                    fontWeight: FontWeight.w600,
                  ),
                ),
              )
            else
              Flexible(
                child: ListView.separated(
                  shrinkWrap: true,
                  itemCount: _zones.length,
                  separatorBuilder: (_, _) => const SizedBox(height: 8),
                  itemBuilder: (context, idx) {
                    final z = _zones[idx];
                    final selected = z.id == widget.selectedZoneId;
                    final accent = zoneAccentColor(z.id);
                    return Material(
                      color: selected ? AppColors.optimalBg : AppColors.surface,
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(14),
                        side: BorderSide(
                          color: selected
                              ? AppColors.botanical
                              : AppColors.border,
                          width: selected ? 1.6 : 1.0,
                        ),
                      ),
                      child: InkWell(
                        key: Key('zone-picker-item-${z.id}'),
                        borderRadius: BorderRadius.circular(14),
                        onTap: () => Navigator.of(context).pop(z),
                        child: Padding(
                          padding: const EdgeInsets.symmetric(
                            horizontal: 12,
                            vertical: 11,
                          ),
                          child: Row(
                            children: [
                              Container(
                                width: 11,
                                height: 11,
                                decoration: BoxDecoration(
                                  color: accent,
                                  shape: BoxShape.circle,
                                ),
                              ),
                              const SizedBox(width: 10),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      z.name,
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 14.5,
                                        fontWeight: FontWeight.w700,
                                        color: AppColors.inkPrimary,
                                      ),
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      z.soilType != null
                                          ? 'Cây: ${CropCatalog.shortLabel(z.cropType)} · Đất: ${SoilTypeCatalog.labelVi(z.soilType)}'
                                          : 'Cây trồng: ${CropCatalog.fullLabel(z.cropType)}',
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                        fontSize: 12.5,
                                        color: AppColors.inkSecondary,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              if (!widget.isOfflineMode)
                                TextButton(
                                  key: Key('zone-picker-edit-${z.id}'),
                                  style: TextButton.styleFrom(
                                    foregroundColor: AppColors.botanical,
                                    minimumSize: const Size(44, 36),
                                    padding: const EdgeInsets.symmetric(
                                      horizontal: 10,
                                    ),
                                  ),
                                  onPressed: () =>
                                      setState(() => _editingZone = z),
                                  child: const Text(
                                    'Sửa',
                                    style: TextStyle(
                                      fontSize: 13,
                                      fontWeight: FontWeight.w700,
                                    ),
                                  ),
                                ),
                            ],
                          ),
                        ),
                      ),
                    );
                  },
                ),
              ),
            if (!widget.isOfflineMode) ...[
              const SizedBox(height: 12),
              ElevatedButton.icon(
                key: const Key('zone-picker-create-btn'),
                style: ElevatedButton.styleFrom(
                  backgroundColor: AppColors.botanical,
                  foregroundColor: Colors.white,
                  minimumSize: const Size(double.infinity, 48),
                  shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12),
                  ),
                ),
                onPressed: () => setState(() => _creatingNew = true),
                icon: const Icon(Icons.add_rounded, size: 20),
                label: const Text('Tạo lô vườn mới'),
              ),
            ],
          ],
        ),
      ),
    );
  }
}

class _ZoneEditorFormSheet extends StatefulWidget {
  final FarmZoneItem? existingZone;
  final VoidCallback? onBack;
  final String submitLabel;
  final Future<FarmZoneItem> Function(
    String name,
    String? cropId,
    String? soilType,
  ) onSubmit;

  const _ZoneEditorFormSheet({
    this.existingZone,
    this.onBack,
    required this.submitLabel,
    required this.onSubmit,
  });

  @override
  State<_ZoneEditorFormSheet> createState() => _ZoneEditorFormSheetState();
}

class _ZoneEditorFormSheetState extends State<_ZoneEditorFormSheet> {
  late final TextEditingController _nameCtrl;
  String? _selectedCropId;
  String? _selectedSoilType;
  late List<SoilTypeOption> _soilTypeOptions;
  bool _isSaving = false;
  String? _errorText;

  @override
  void initState() {
    super.initState();
    _nameCtrl = TextEditingController(text: widget.existingZone?.name ?? '');
    _selectedCropId =
        CropCatalog.normalizeKnownCropId(widget.existingZone?.cropType);
    final resolvedSoil =
        SoilTypeCatalog.resolveForDropdown(widget.existingZone?.soilType);
    _selectedSoilType = resolvedSoil.value;
    _soilTypeOptions = resolvedSoil.options;
  }

  @override
  void dispose() {
    _nameCtrl.dispose();
    super.dispose();
  }

  Future<void> _handleSave() async {
    final name = _nameCtrl.text.trim();
    if (name.isEmpty) {
      setState(() => _errorText = 'Vui lòng nhập tên lô vườn.');
      return;
    }
    setState(() {
      _isSaving = true;
      _errorText = null;
    });
    try {
      final saved =
          await widget.onSubmit(name, _selectedCropId, _selectedSoilType);
      if (mounted) {
        Navigator.of(context).pop(saved);
      }
    } catch (e) {
      if (mounted) {
        setState(() {
          _isSaving = false;
          _errorText = e.toString().replaceFirst(RegExp(r'^Exception:\s*'), '');
        });
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;
    return Padding(
      padding: EdgeInsets.fromLTRB(16, 10, 16, 16 + bottomInset),
      child: SingleChildScrollView(
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Center(
              child: Container(
                width: 36,
                height: 4,
                decoration: BoxDecoration(
                  color: AppColors.borderStrong,
                  borderRadius: BorderRadius.circular(999),
                ),
              ),
            ),
            const SizedBox(height: 10),
            Row(
              children: [
                if (widget.onBack != null)
                  IconButton(
                    tooltip: 'Quay lại',
                    onPressed: _isSaving ? null : widget.onBack,
                    icon: const Icon(Icons.arrow_back_rounded, size: 20),
                  ),
                Expanded(
                  child: Text(
                    widget.existingZone != null
                        ? 'Cập nhật lô vườn & cây trồng'
                        : 'Tạo lô vườn mới',
                    style: const TextStyle(
                      fontSize: 16.5,
                      fontWeight: FontWeight.w700,
                      color: AppColors.inkPrimary,
                    ),
                  ),
                ),
                IconButton(
                  tooltip: 'Đóng',
                  onPressed: _isSaving ? null : () => Navigator.of(context).pop(),
                  icon: const Icon(Icons.close_rounded, size: 20),
                ),
              ],
            ),
            const SizedBox(height: 12),
            TextField(
              key: const Key('zone-editor-name-field'),
              controller: _nameCtrl,
              enabled: !_isSaving,
              maxLength: 80,
              decoration: const InputDecoration(
                labelText: 'Tên lô vườn',
                hintText: 'Ví dụ: Lô A — Vườn trên',
                counterText: '',
              ),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String?>(
              key: const Key('zone-editor-crop-dropdown'),
              initialValue: _selectedCropId,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Loại cây đang trồng (AI dùng để phân tích)',
              ),
              items: CropCatalog.allOptions
                  .map(
                    (opt) => DropdownMenuItem<String?>(
                      value: opt.cropId,
                      child: Text(
                        opt.nameVi,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  )
                  .toList(),
              onChanged: _isSaving
                  ? null
                  : (val) => setState(() => _selectedCropId = val),
            ),
            const SizedBox(height: 6),
            const Text(
              'Chọn "Đất trống" nếu bạn chưa trồng gì để AI gợi ý cây phù hợp nhất.',
              style: TextStyle(
                fontSize: 12.5,
                color: AppColors.inkSecondary,
              ),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String?>(
              key: const Key('zone-editor-soil-type-dropdown'),
              initialValue: _selectedSoilType,
              isExpanded: true,
              decoration: const InputDecoration(
                labelText: 'Loại đất thực địa (tùy chọn cho AI thủy lý)',
              ),
              items: _soilTypeOptions
                  .map(
                    (opt) => DropdownMenuItem<String?>(
                      value: opt.soilTypeId,
                      child: Text(
                        opt.labelVi,
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                      ),
                    ),
                  )
                  .toList(),
              onChanged: _isSaving
                  ? null
                  : (val) => setState(() => _selectedSoilType = val),
            ),
            const SizedBox(height: 6),
            const Text(
              'Để "Tự động theo GPS" hoặc chọn sát nền đất vườn (đặc biệt đất cát ven biển / đất phèn) để AI tính FC/WP chuẩn hơn.',
              style: TextStyle(
                fontSize: 12.5,
                color: AppColors.inkSecondary,
              ),
            ),
            if (_errorText != null) ...[
              const SizedBox(height: 8),
              Text(
                _errorText!,
                style: const TextStyle(
                  fontSize: 13,
                  color: AppColors.dangerInk,
                  fontWeight: FontWeight.w600,
                ),
              ),
            ],
            const SizedBox(height: 14),
            ElevatedButton(
              key: const Key('zone-editor-save-btn'),
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.botanical,
                foregroundColor: Colors.white,
                minimumSize: const Size(double.infinity, 48),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(12),
                ),
              ),
              onPressed: _isSaving ? null : _handleSave,
              child: _isSaving
                  ? const SizedBox(
                      width: 20,
                      height: 20,
                      child: CircularProgressIndicator(
                        strokeWidth: 2.2,
                        color: Colors.white,
                      ),
                    )
                  : Text(
                      widget.submitLabel,
                      style: const TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w700,
                      ),
                    ),
            ),
          ],
        ),
      ),
    );
  }
}
