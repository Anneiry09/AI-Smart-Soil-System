import 'package:flutter/material.dart';
import 'package:intl/intl.dart';
import '../models/crop_season.dart';
import '../models/zone_map_summary.dart';
import '../services/api_service.dart';
import '../theme/app_theme.dart';
import '../utils/crop_catalog.dart';
import '../utils/crop_stage_catalog.dart';

/// Bottom sheet quản lý đa vụ mùa & chuyển giai đoạn sinh trưởng cho một lô vườn.
/// Trả về `true` nếu có thay đổi dữ liệu để màn hình cha làm mới danh sách lô & chẩn đoán AI.
Future<bool?> showSeasonManagerSheet(
  BuildContext context, {
  required FarmZoneItem zone,
}) {
  return showModalBottomSheet<bool>(
    context: context,
    isScrollControlled: true,
    useSafeArea: true,
    backgroundColor: AppColors.surface,
    shape: const RoundedRectangleBorder(
      borderRadius: BorderRadius.vertical(top: Radius.circular(20)),
    ),
    builder: (ctx) => SafeArea(
      top: false,
      child: _SeasonManagerSheetBody(zone: zone),
    ),
  );
}

class _SeasonManagerSheetBody extends StatefulWidget {
  final FarmZoneItem zone;

  const _SeasonManagerSheetBody({required this.zone});

  @override
  State<_SeasonManagerSheetBody> createState() =>
      _SeasonManagerSheetBodyState();
}

class _SeasonManagerSheetBodyState extends State<_SeasonManagerSheetBody>
    with SingleTickerProviderStateMixin {
  late final TabController _tabCtrl;
  bool _loading = true;
  bool _busy = false;
  bool _didMutate = false;
  String? _error;
  List<CropSeasonDetail> _seasons = [];
  SeasonCompareReport? _compare;

  // Form mở vụ mới
  String? _newCropId;
  String _newStage = 'seedling';
  final _nameCtrl = TextEditingController();
  DateTime? _plantedAt;
  bool _useYearOnly = false;
  final _plantingYearCtrl = TextEditingController();

  // Form kết thúc vụ
  final _yieldCtrl = TextEditingController();
  final _completeNoteCtrl = TextEditingController();
  bool _clearZoneCropOnComplete = false;

  CropSeasonDetail? get _activeSeason {
    for (final s in _seasons) {
      if (s.isActive) return s;
    }
    return null;
  }

  @override
  void initState() {
    super.initState();
    _tabCtrl = TabController(length: 2, vsync: this);
    _newCropId = CropCatalog.normalizeKnownCropId(widget.zone.cropType);
    _loadAll();
  }

  @override
  void dispose() {
    _tabCtrl.dispose();
    _nameCtrl.dispose();
    _plantingYearCtrl.dispose();
    _yieldCtrl.dispose();
    _completeNoteCtrl.dispose();
    super.dispose();
  }

  Future<void> _loadAll() async {
    setState(() {
      _loading = true;
      _error = null;
    });
    try {
      final results = await Future.wait<dynamic>([
        ApiService.fetchZoneSeasons(widget.zone.id),
        ApiService.fetchSeasonComparison(widget.zone.id),
      ]);
      if (!mounted) return;
      setState(() {
        _seasons = results[0] as List<CropSeasonDetail>;
        _compare = results[1] as SeasonCompareReport;
        _loading = false;
      });
    } catch (e) {
      if (!mounted) return;
      setState(() {
        _error = ApiService.friendlyErrorMessage(e);
        _loading = false;
      });
    }
  }

  Future<void> _handleStartSeason() async {
    final chosenCropId = _newCropId;
    if (chosenCropId == null || chosenCropId.isEmpty) {
      setState(() => _error = 'Vui lòng chọn loại cây trồng trước khi bắt đầu vụ mùa.');
      return;
    }
    DateTime? effectivePlantedAt = _plantedAt;
    if (_useYearOnly && CropCatalog.isPerennial(chosenCropId)) {
      final rawYear = _plantingYearCtrl.text.trim();
      if (rawYear.isEmpty) {
        effectivePlantedAt = null;
      } else {
        final curYear = DateTime.now().year;
        final parsedYear = int.tryParse(rawYear);
        if (parsedYear == null || parsedYear < 1970 || parsedYear > curYear) {
          setState(
            () => _error = 'Năm trồng phải nằm trong khoảng 1970–$curYear.',
          );
          return;
        }
        effectivePlantedAt = DateTime.utc(parsedYear, 1, 1);
      }
    }
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ApiService.startCropSeason(
        zoneId: widget.zone.id,
        cropId: chosenCropId,
        seasonName: _nameCtrl.text.trim().isEmpty ? null : _nameCtrl.text.trim(),
        variety: null,
        currentStage: _newStage,
        plantedAt: effectivePlantedAt,
        closeExisting: _activeSeason != null,
      );
      _didMutate = true;
      _nameCtrl.clear();
      _plantingYearCtrl.clear();
      _useYearOnly = false;
      _plantedAt = null;
      await _loadAll();
    } catch (e) {
      if (mounted) {
        setState(() => _error = ApiService.friendlyErrorMessage(e));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleTransitionStage(String newStage) async {
    final active = _activeSeason;
    if (active == null || active.currentStage == newStage) return;
    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ApiService.transitionSeasonStage(
        zoneId: widget.zone.id,
        seasonId: active.id,
        stage: newStage,
      );
      _didMutate = true;
      await _loadAll();
    } catch (e) {
      if (mounted) {
        setState(() => _error = ApiService.friendlyErrorMessage(e));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _handleCompleteSeason() async {
    final active = _activeSeason;
    if (active == null) return;
    final yieldText = _yieldCtrl.text.trim().replaceAll(',', '.');
    final parsedYield = yieldText.isEmpty ? null : double.tryParse(yieldText);
    if (yieldText.isNotEmpty && (parsedYield == null || parsedYield < 0)) {
      setState(() => _error = 'Sản lượng phải là số không âm.');
      return;
    }

    setState(() {
      _busy = true;
      _error = null;
    });
    try {
      await ApiService.completeCropSeason(
        zoneId: widget.zone.id,
        seasonId: active.id,
        yieldKg: parsedYield,
        notes: _completeNoteCtrl.text.trim().isEmpty
            ? null
            : _completeNoteCtrl.text.trim(),
        clearZoneCrop: _clearZoneCropOnComplete,
      );
      _didMutate = true;
      _yieldCtrl.clear();
      _completeNoteCtrl.clear();
      await _loadAll();
    } catch (e) {
      if (mounted) {
        setState(() => _error = ApiService.friendlyErrorMessage(e));
      }
    } finally {
      if (mounted) setState(() => _busy = false);
    }
  }

  Future<void> _pickPlantedDate() async {
    final now = DateTime.now();
    final picked = await showDatePicker(
      context: context,
      initialDate: _plantedAt ?? now,
      firstDate: DateTime(1970),
      lastDate: now,
    );
    if (picked != null && mounted) {
      setState(() => _plantedAt = picked);
    }
  }

  @override
  Widget build(BuildContext context) {
    final bottomInset = MediaQuery.of(context).viewInsets.bottom;
    return ConstrainedBox(
      constraints: BoxConstraints(
        maxHeight: MediaQuery.of(context).size.height * 0.88,
      ),
      child: Padding(
        padding: EdgeInsets.fromLTRB(16, 10, 16, 14 + bottomInset),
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
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        'Vụ mùa & Giai đoạn · ${widget.zone.name}',
                        maxLines: 1,
                        overflow: TextOverflow.ellipsis,
                        style: const TextStyle(
                          fontSize: 16.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                      const SizedBox(height: 2),
                      const Text(
                        'Cập nhật giai đoạn cây trồng để AI phân tích đất sát thực tế',
                        style: TextStyle(
                          fontSize: 12.5,
                          color: AppColors.inkSecondary,
                        ),
                      ),
                    ],
                  ),
                ),
                IconButton(
                  tooltip: 'Đóng',
                  onPressed: () => Navigator.of(context).pop(_didMutate),
                  icon: const Icon(Icons.close_rounded, size: 20),
                ),
              ],
            ),
            const SizedBox(height: 8),
            TabBar(
              controller: _tabCtrl,
              labelColor: AppColors.botanical,
              unselectedLabelColor: AppColors.inkSecondary,
              indicatorColor: AppColors.botanical,
              tabs: const [
                Tab(text: 'Vụ hiện tại'),
                Tab(text: 'Lịch sử & So sánh'),
              ],
            ),
            if (_error != null) ...[
              const SizedBox(height: 8),
              Container(
                padding: const EdgeInsets.all(10),
                decoration: BoxDecoration(
                  color: AppColors.dangerBg,
                  borderRadius: BorderRadius.circular(10),
                  border: Border.all(color: AppColors.dangerBorder),
                ),
                child: Text(
                  _error!,
                  style: const TextStyle(
                    fontSize: 12.5,
                    fontWeight: FontWeight.w600,
                    color: AppColors.dangerInk,
                  ),
                ),
              ),
            ],
            const SizedBox(height: 10),
            Expanded(
              child: _loading
                  ? const Center(
                      child:
                          CircularProgressIndicator(color: AppColors.botanical),
                    )
                  : TabBarView(
                      controller: _tabCtrl,
                      children: [
                        _buildActiveTab(),
                        _buildHistoryCompareTab(),
                      ],
                    ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildActiveTab() {
    final active = _activeSeason;
    final dateFmt = DateFormat('dd/MM/yyyy');

    if (active == null) {
      final isEmptyLand =
          CropCatalog.normalizeKnownCropId(widget.zone.cropType) == null;
      final cropOptions = CropCatalog.allOptions
          .where((o) => o.cropId != null)
          .toList(growable: false);
      return SingleChildScrollView(
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.stretch,
          children: [
            Container(
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: AppColors.infoBg,
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: AppColors.infoBorder),
              ),
              child: Text(
                isEmptyLand
                    ? 'Lô này đang là Đất trống — chỉ cần chọn cây và mở vụ khi bạn bắt đầu trồng một loại cây cụ thể.'
                    : 'Lô này chưa mở vụ mùa theo dõi. Tạo vụ mới để AI tự động đối chiếu ẩm (FC/WP), pH, EC theo đúng từng giai đoạn cây trồng.',
                style: const TextStyle(
                  fontSize: 12.5,
                  color: AppColors.infoInk,
                  height: 1.4,
                ),
              ),
            ),
            const SizedBox(height: 12),
            DropdownButtonFormField<String?>(
              key: const Key('season-new-crop-dropdown'),
              initialValue: _newCropId,
              isExpanded: true,
              hint: const Text('-- Chọn loại cây để mở vụ --'),
              decoration: const InputDecoration(labelText: 'Loại cây trồng'),
              items: cropOptions
                  .map(
                    (o) => DropdownMenuItem<String?>(
                      value: o.cropId!,
                      child: Text(o.nameVi),
                    ),
                  )
                  .toList(),
              onChanged: _busy
                  ? null
                  : (v) => setState(() {
                        _newCropId = v;
                        if (!CropCatalog.isPerennial(v)) {
                          _useYearOnly = false;
                          _plantingYearCtrl.clear();
                        }
                      }),
            ),
            const SizedBox(height: 10),
            DropdownButtonFormField<String>(
              key: const Key('season-new-stage-dropdown'),
              initialValue: _newStage,
              isExpanded: true,
              decoration:
                  const InputDecoration(labelText: 'Giai đoạn hiện tại'),
              items: CropStageCatalog.allStages
                  .map(
                    (s) => DropdownMenuItem<String>(
                      value: s.stage,
                      child: Text(s.labelVi),
                    ),
                  )
                  .toList(),
              onChanged: _busy
                  ? null
                  : (v) {
                      if (v != null) setState(() => _newStage = v);
                    },
            ),
            const SizedBox(height: 10),
            TextField(
              controller: _nameCtrl,
              enabled: !_busy,
              decoration: const InputDecoration(
                labelText: 'Tên vụ mùa (tùy chọn)',
                hintText: 'Ví dụ: Vụ Đông Xuân 2026',
              ),
            ),
            if (CropCatalog.isPerennial(_newCropId)) ...[
              const SizedBox(height: 6),
              CheckboxListTile(
                key: const Key('season-use-year-only-checkbox'),
                contentPadding: EdgeInsets.zero,
                dense: true,
                controlAffinity: ListTileControlAffinity.leading,
                value: _useYearOnly,
                onChanged: _busy
                    ? null
                    : (v) => setState(() => _useYearOnly = v == true),
                title: const Text(
                  'Chỉ nhập năm trồng (vd 2022) — cây lâu năm',
                  style: TextStyle(fontSize: 13),
                ),
              ),
            ],
            const SizedBox(height: 8),
            if (_useYearOnly && CropCatalog.isPerennial(_newCropId))
              TextField(
                key: const Key('season-planting-year-field'),
                controller: _plantingYearCtrl,
                enabled: !_busy,
                keyboardType: TextInputType.number,
                maxLength: 4,
                decoration: InputDecoration(
                  labelText: 'Năm trồng (1970–${DateTime.now().year})',
                  hintText: 'Ví dụ: 2022',
                  counterText: '',
                ),
              )
            else
              OutlinedButton.icon(
                key: const Key('season-pick-planted-date-btn'),
                onPressed: _busy ? null : _pickPlantedDate,
                icon: const Icon(Icons.calendar_today_outlined, size: 17),
                label: Text(
                  _plantedAt != null
                      ? 'Ngày xuống giống: ${dateFmt.format(_plantedAt!)} (Năm ${_plantedAt!.year})'
                      : 'Chọn ngày xuống giống (tùy chọn)',
                ),
              ),
            const SizedBox(height: 14),
            ElevatedButton.icon(
              key: const Key('season-start-submit-btn'),
              style: ElevatedButton.styleFrom(
                backgroundColor: AppColors.botanical,
                foregroundColor: Colors.white,
                minimumSize: const Size(double.infinity, 48),
              ),
              onPressed: (_busy || _newCropId == null) ? null : _handleStartSeason,
              icon: const Icon(Icons.play_arrow_rounded),
              label: Text(_busy ? 'Đang tạo vụ...' : 'Bắt đầu theo dõi vụ mùa'),
            ),
          ],
        ),
      );
    }

    return SingleChildScrollView(
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          SurfaceCard(
            padding: const EdgeInsets.all(12),
            backgroundColor: AppColors.optimalBg,
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    Expanded(
                      child: Text(
                        '${active.seasonName} · ${active.cropVi}',
                        style: const TextStyle(
                          fontSize: 14.5,
                          fontWeight: FontWeight.w700,
                          color: AppColors.optimalInk,
                        ),
                      ),
                    ),
                    StatusPill(
                      label: active.currentStageShortVi,
                      tone: StatusTone.optimal,
                    ),
                  ],
                ),
                const SizedBox(height: 4),
                Text(
                  [
                    if (active.variety != null && active.variety!.isNotEmpty)
                      'Giống: ${active.variety}',
                    if (active.daysSincePlanting != null)
                      'Đã trồng ${active.daysSincePlanting} ngày',
                    '${active.sampleCount} lượt đo',
                  ].join(' · '),
                  style: const TextStyle(
                    fontSize: 12.5,
                    color: AppColors.inkSecondary,
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
          const Text(
            'Chạm để chuyển giai đoạn hiện tại',
            style: TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          const SizedBox(height: 8),
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: CropStageCatalog.allStages.map((opt) {
              final selected = opt.stage == active.currentStage;
              return ChoiceChip(
                key: Key('stage-chip-${opt.stage}'),
                avatar: Icon(
                  opt.icon,
                  size: 16,
                  color: selected ? Colors.white : AppColors.botanical,
                ),
                label: Text(opt.shortLabelVi),
                selected: selected,
                selectedColor: AppColors.botanical,
                labelStyle: TextStyle(
                  fontSize: 12.5,
                  fontWeight: FontWeight.w700,
                  color: selected ? Colors.white : AppColors.inkPrimary,
                ),
                onSelected: _busy
                    ? null
                    : (_) => _handleTransitionStage(opt.stage),
              );
            }).toList(),
          ),
          if (active.stageHistory.isNotEmpty) ...[
            const SizedBox(height: 14),
            const Text(
              'Nhật ký chuyển giai đoạn',
              style: TextStyle(
                fontSize: 13.5,
                fontWeight: FontWeight.w700,
                color: AppColors.inkPrimary,
              ),
            ),
            const SizedBox(height: 6),
            ...active.stageHistory.reversed.take(5).map((h) {
              final timeText = h.startedAt != null
                  ? DateFormat('dd/MM HH:mm').format(h.startedAt!)
                  : '';
              return Padding(
                padding: const EdgeInsets.only(bottom: 6),
                child: Row(
                  children: [
                    const Icon(Icons.circle, size: 7, color: AppColors.botanical),
                    const SizedBox(width: 8),
                    Expanded(
                      child: Text(
                        '${CropStageCatalog.fullLabel(h.stage)}${h.note != null && h.note!.isNotEmpty ? ' — ${h.note}' : ''}',
                        style: const TextStyle(
                          fontSize: 12.5,
                          color: AppColors.inkPrimary,
                        ),
                      ),
                    ),
                    Text(
                      timeText,
                      style: const TextStyle(
                        fontSize: 11.5,
                        color: AppColors.inkMuted,
                      ),
                    ),
                  ],
                ),
              );
            }),
          ],
          const SizedBox(height: 14),
          const Divider(),
          const SizedBox(height: 8),
          const Text(
            'Kết thúc / Thu hoạch vụ này',
            style: TextStyle(
              fontSize: 13.5,
              fontWeight: FontWeight.w700,
              color: AppColors.inkPrimary,
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _yieldCtrl,
            enabled: !_busy,
            keyboardType: const TextInputType.numberWithOptions(decimal: true),
            decoration: const InputDecoration(
              labelText: 'Sản lượng thu hoạch (kg - tùy chọn)',
              hintText: 'Ví dụ: 3500',
            ),
          ),
          const SizedBox(height: 8),
          TextField(
            controller: _completeNoteCtrl,
            enabled: !_busy,
            decoration: const InputDecoration(
              labelText: 'Ghi chú chốt vụ (tùy chọn)',
            ),
          ),
          CheckboxListTile(
            contentPadding: EdgeInsets.zero,
            value: _clearZoneCropOnComplete,
            onChanged: _busy
                ? null
                : (v) => setState(() => _clearZoneCropOnComplete = v == true),
            title: const Text(
              'Chuyển lô về trạng thái «Đất trống» sau khi thu hoạch',
              style: TextStyle(fontSize: 12.5),
            ),
          ),
          OutlinedButton.icon(
            key: const Key('season-complete-btn'),
            style: OutlinedButton.styleFrom(
              foregroundColor: AppColors.dangerInk,
              side: const BorderSide(color: AppColors.dangerBorder),
              minimumSize: const Size(double.infinity, 44),
            ),
            onPressed: _busy ? null : _handleCompleteSeason,
            icon: const Icon(Icons.check_circle_outline_rounded, size: 18),
            label: Text(_busy ? 'Đang xử lý...' : 'Hoàn thành & Lưu lịch sử vụ'),
          ),
        ],
      ),
    );
  }

  Widget _buildHistoryCompareTab() {
    final cmp = _compare;
    if (cmp == null || cmp.seasons.isEmpty) {
      return const Center(
        child: Text(
          'Chưa có lịch sử vụ mùa nào cho lô này.',
          style: TextStyle(color: AppColors.inkSecondary, fontSize: 13.5),
        ),
      );
    }

    return ListView(
      children: [
        if (cmp.trendNotesVi.isNotEmpty) ...[
          Container(
            padding: const EdgeInsets.all(12),
            decoration: BoxDecoration(
              color: AppColors.warningBg,
              borderRadius: BorderRadius.circular(12),
              border: Border.all(color: AppColors.warningBorder),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                const Text(
                  'So sánh xu hướng đất qua các vụ',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.w700,
                    color: AppColors.warningInk,
                  ),
                ),
                const SizedBox(height: 4),
                ...cmp.trendNotesVi.map(
                  (note) => Padding(
                    padding: const EdgeInsets.only(top: 3),
                    child: Text(
                      '• $note',
                      style: const TextStyle(
                        fontSize: 12.5,
                        color: AppColors.warningInk,
                        height: 1.35,
                      ),
                    ),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 12),
        ],
        ...cmp.seasons.map(
          (s) => Padding(
            padding: const EdgeInsets.only(bottom: 10),
            child: SurfaceCard(
              padding: const EdgeInsets.all(12),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          '${s.seasonName} · ${s.cropVi}',
                          style: const TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.w700,
                            color: AppColors.inkPrimary,
                          ),
                        ),
                      ),
                      StatusPill(
                        label: s.status == 'ACTIVE' ? 'Đang chạy' : 'Đã chốt',
                        tone: s.status == 'ACTIVE'
                            ? StatusTone.optimal
                            : StatusTone.neutral,
                      ),
                    ],
                  ),
                  const SizedBox(height: 4),
                  Text(
                    'Giai đoạn: ${s.currentStageVi} · ${s.sampleCount} mẫu đo${s.yieldKg != null ? ' · Thu: ${s.yieldKg!.toStringAsFixed(0)} ${s.yieldUnit}' : ''}',
                    style: const TextStyle(
                      fontSize: 12,
                      color: AppColors.inkSecondary,
                    ),
                  ),
                  if (s.sampleCount > 0) ...[
                    const SizedBox(height: 8),
                    Wrap(
                      spacing: 8,
                      runSpacing: 6,
                      children: [
                        if (s.avgHealthScore != null)
                          StatusPill(
                            label: 'Đất: ${s.avgHealthScore!.toStringAsFixed(0)}/100',
                            tone: StatusTone.info,
                          ),
                        if (s.avgPh != null)
                          StatusPill(
                            label: 'pH ${s.avgPh!.toStringAsFixed(2)}',
                            tone: StatusTone.neutral,
                          ),
                        if (s.avgEc != null)
                          StatusPill(
                            label: 'EC ${s.avgEc!.toStringAsFixed(0)}',
                            tone: StatusTone.neutral,
                          ),
                        if (s.avgMoisture != null)
                          StatusPill(
                            label: 'Ẩm ${s.avgMoisture!.toStringAsFixed(1)}%',
                            tone: StatusTone.neutral,
                          ),
                      ],
                    ),
                  ],
                ],
              ),
            ),
          ),
        ),
      ],
    );
  }
}
