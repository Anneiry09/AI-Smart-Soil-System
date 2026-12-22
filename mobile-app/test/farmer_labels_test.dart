import 'package:flutter_test/flutter_test.dart';
import 'package:smart_soil_app/theme/app_theme.dart';
import 'package:smart_soil_app/utils/farmer_labels.dart';

void main() {
  group('FarmerLabels - chế độ đo', () {
    test('ánh xạ modeLabel chuẩn tiếng Việt thân thiện', () {
      expect(FarmerLabels.modeLabel('SINGLE_BATCH'), 'Đo điểm này');
      expect(FarmerLabels.modeLabel('single_batch'), 'Đo điểm này');
      expect(FarmerLabels.modeLabel('CONTINUOUS'), 'Đo tự động tại chỗ');
      expect(FarmerLabels.modeLabel('continuous'), 'Đo tự động tại chỗ');
      expect(FarmerLabels.modeLabel('IDLE'), 'Đang chờ đo');
      expect(FarmerLabels.modeLabel(null), 'Đang chờ đo');
      expect(FarmerLabels.modeLabel(''), 'Đang chờ đo');
    });

    test('các hằng chuỗi hướng dẫn đo đúng nội dung', () {
      expect(
        FarmerLabels.continuousDescription,
        'Chỉ dùng khi cắm yên que đo 1 chỗ, không cầm đi quanh vườn',
      );
      expect(
        FarmerLabels.measurePreHint,
        'Cắm sâu que đo, đứng sát máy rồi bấm',
      );
      expect(
        FarmerLabels.measureActiveHint,
        'Giữ yên máy cạnh que đo, đừng rút que',
      );
      expect(FarmerLabels.measurePrimaryCta, 'Đo điểm này');
    });
  });

  group('FarmerLabels - tín hiệu GPS', () {
    test('ưu tiên cảnh báo Vị trí chính xác khi isReducedAccuracy = true', () {
      final info = FarmerLabels.gpsSignal(5.0, isReducedAccuracy: true);
      expect(info.label, 'Cần bật Vị trí chính xác');
      expect(info.hint, contains('Vị trí chính xác'));
      expect(info.tone, StatusTone.danger);
    });

    test('thiết bị không có GPS phân biệt máy tính và điện thoại', () {
      final desktop = FarmerLabels.gpsSignal(
        null,
        hasGpsCapability: false,
        isDesktopLike: true,
      );
      expect(desktop.label, 'Không có định vị');
      expect(desktop.hint, contains('Máy tính không tự định vị được'));
      expect(desktop.tone, StatusTone.neutral);

      final mobileNoPerm = FarmerLabels.gpsSignal(
        null,
        hasGpsCapability: false,
        isDesktopLike: false,
      );
      expect(mobileNoPerm.label, 'Chưa có định vị');
      expect(mobileNoPerm.hint, contains('cấp quyền Vị trí chính xác'));
      expect(mobileNoPerm.tone, StatusTone.warning);
    });

    test('các ngưỡng ranh giới accuracyM', () {
      final searching = FarmerLabels.gpsSignal(null);
      expect(searching.label, 'Đang dò vị trí…');
      expect(searching.tone, StatusTone.info);

      for (final acc in [0.0, 5.0, 8.0]) {
        final info = FarmerLabels.gpsSignal(acc);
        expect(info.label, 'Định vị tốt', reason: 'acc=$acc');
        expect(info.tone, StatusTone.optimal, reason: 'acc=$acc');
      }

      for (final acc in [8.1, 12.0, 15.0]) {
        final info = FarmerLabels.gpsSignal(acc);
        expect(
          info.label,
          'Định vị hơi yếu (lệch vài bước chân)',
          reason: 'acc=$acc',
        );
        expect(info.tone, StatusTone.warning, reason: 'acc=$acc');
      }

      for (final acc in [15.1, 20.0, 25.0]) {
        final info = FarmerLabels.gpsSignal(acc);
        expect(
          info.label,
          'Sóng yếu dưới tán cây (nên kéo chấm về đúng chỗ)',
          reason: 'acc=$acc',
        );
        expect(info.hint, FarmerLabels.midAccuracySheetWarning);
        expect(info.tone, StatusTone.warning, reason: 'acc=$acc');
      }

      for (final acc in [25.1, 40.0, 120.0]) {
        final info = FarmerLabels.gpsSignal(acc);
        expect(info.label, 'Sóng quá yếu', reason: 'acc=$acc');
        expect(info.tone, StatusTone.danger, reason: 'acc=$acc');
      }
    });
  });

  group('FarmerLabels - trạng thái vị trí & nguồn tọa độ', () {
    test('locationStatusLabel và locationStatusTone', () {
      expect(
        FarmerLabels.locationStatusLabel('DRAFT'),
        'Chờ bạn bấm lưu vị trí',
      );
      expect(FarmerLabels.locationStatusTone('DRAFT'), StatusTone.warning);

      expect(
        FarmerLabels.locationStatusLabel('PENDING_GPS'),
        'Đang dở định vị',
      );
      expect(FarmerLabels.locationStatusTone('PENDING_GPS'), StatusTone.info);

      expect(
        FarmerLabels.locationStatusLabel('UNLOCATED'),
        'Chưa chọn vị trí',
      );
      expect(FarmerLabels.locationStatusTone('UNLOCATED'), StatusTone.neutral);

      expect(
        FarmerLabels.locationStatusLabel('CONFIRMED'),
        'Đã lưu trên bản đồ',
      );
      expect(FarmerLabels.locationStatusTone('CONFIRMED'), StatusTone.optimal);

      expect(FarmerLabels.locationStatusLabel(null), 'Chưa chọn vị trí');
      expect(FarmerLabels.locationStatusTone(null), StatusTone.neutral);
    });

    test('coordSourceLabel', () {
      expect(
        FarmerLabels.coordSourceLabel('gps_filtered'),
        'Tự định vị bằng điện thoại',
      );
      expect(
        FarmerLabels.coordSourceLabel('gps_web'),
        'Tự định vị bằng điện thoại',
      );
      expect(
        FarmerLabels.coordSourceLabel('manual_pin'),
        'Chấm tay trên bản đồ',
      );
      expect(
        FarmerLabels.coordSourceLabel('pin_point'),
        'Chấm tay trên bản đồ',
      );
      expect(
        FarmerLabels.coordSourceLabel('fixed_device'),
        'Chấm tay trên bản đồ',
      );
      expect(FarmerLabels.coordSourceLabel(null), 'Chưa chọn vị trí');
      expect(FarmerLabels.coordSourceLabel('unknown'), 'Chưa chọn vị trí');
    });
  });

  group('FarmerLabels - 7 chỉ số & chú giải ngưỡng', () {
    test('đủ 7 chỉ số đúng thứ tự, tên quen thuộc, đơn vị và chú thích EC', () {
      expect(FarmerLabels.metricKeys, [
        'moisture',
        'ph',
        'ec',
        'nitrogen',
        'phosphorus',
        'potassium',
        'temperature',
      ]);

      expect(FarmerLabels.metricInfo('moisture').label, 'Độ ẩm');
      expect(FarmerLabels.metricInfo('moisture').unit, '%');
      expect(FarmerLabels.metricInfo('moisture').extraNote, isNull);

      expect(FarmerLabels.metricInfo('ph').label, 'Độ chua (pH)');
      expect(FarmerLabels.metricInfo('ph').unit, '');

      final ec = FarmerLabels.metricInfo('ec');
      expect(ec.label, 'Muối hòa tan (EC)');
      expect(ec.unit, 'µS/cm');
      expect(ec.extraNote, 'Phản ánh độ mặn và lượng phân hòa tan');

      expect(FarmerLabels.metricInfo('nitrogen').label, 'Đạm (N)');
      expect(FarmerLabels.metricInfo('nitrogen').unit, 'mg/kg');

      expect(FarmerLabels.metricInfo('phosphorus').label, 'Lân (P)');
      expect(FarmerLabels.metricInfo('phosphorus').unit, 'mg/kg');

      expect(FarmerLabels.metricInfo('potassium').label, 'Kali (K)');
      expect(FarmerLabels.metricInfo('potassium').unit, 'mg/kg');

      expect(FarmerLabels.metricInfo('temperature').label, 'Nhiệt độ');
      expect(FarmerLabels.metricInfo('temperature').unit, '°C');

      expect(FarmerLabels.mapMetricKeys.first, 'health_score');
      expect(FarmerLabels.mapMetricKeys.length, 8);
      final aiMetric = FarmerLabels.metricInfo('health_score');
      expect(aiMetric.label, 'Sức khỏe đất (AI)');
      expect(aiMetric.unit, '/100');
      expect(aiMetric.legend.goodRange, '75–100');
      expect(aiMetric.legend.watchRange, '45–74');
      expect(aiMetric.legend.actionRange, '< 45');
    });

    test('ngưỡng 3 mức luôn có đủ biểu tượng ✓ Tốt, ! Theo dõi, ✕ Cần xử lý', () {
      for (final key in FarmerLabels.metricKeys) {
        final legend = FarmerLabels.thresholdLegend(key);
        expect(legend.goodLabel, '✓ Tốt', reason: 'key=$key');
        expect(legend.watchLabel, '! Theo dõi', reason: 'key=$key');
        expect(legend.actionLabel, '✕ Cần xử lý', reason: 'key=$key');
        expect(legend.goodRange, isNotEmpty, reason: 'key=$key');
        expect(legend.watchRange, isNotEmpty, reason: 'key=$key');
        expect(legend.actionRange, isNotEmpty, reason: 'key=$key');
        expect(legend.goodText, startsWith('✓ Tốt: '), reason: 'key=$key');
        expect(legend.watchText, startsWith('! Theo dõi: '), reason: 'key=$key');
        expect(
          legend.actionText,
          startsWith('✕ Cần xử lý: '),
          reason: 'key=$key',
        );
      }
    });
  });

  group('FarmerLabels - đếm ngược, thời gian & phụ trợ bản đồ', () {
    test('formatRemainingCountdown không bao giờ âm hay 0 giây', () {
      expect(
        FarmerLabels.formatRemainingCountdown(0, 10, 5000),
        'Đang đo đất… còn khoảng 50 giây',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(3, 10, 5000),
        'Đang đo đất… còn khoảng 35 giây',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(9, 10, 400),
        'Đang đo đất… còn khoảng 1 giây',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(10, 10, 5000),
        'Đang hoàn tất kết quả đo…',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(15, 10, 5000),
        'Đang hoàn tất kết quả đo…',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(-3, 10, 5000),
        'Đang đo đất… còn khoảng 50 giây',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(0, 0, 5000),
        'Đang hoàn tất kết quả đo…',
      );
      expect(
        FarmerLabels.formatRemainingCountdown(0, 100, 5000),
        'Đang đo đất… còn khoảng 300 giây',
      );

      for (var c = -2; c <= 12; c++) {
        final text = FarmerLabels.formatRemainingCountdown(c, 10, 5000);
        expect(text, isNot(matches(RegExp(r'-\d'))));
        expect(text, isNot(contains(' 0 giây')));
      }
    });

    test('formatFriendlyTime cho null, Hôm nay, Hôm qua và ngày cũ', () {
      final now = DateTime(2026, 12, 14, 16, 30);

      expect(FarmerLabels.formatFriendlyTime(null, now: now), 'Vừa xong');
      expect(
        FarmerLabels.formatFriendlyTime(DateTime(2026, 12, 14, 9, 5), now: now),
        'Hôm nay, 09:05',
      );
      expect(
        FarmerLabels.formatFriendlyTime(
          DateTime(2026, 12, 13, 14, 20),
          now: now,
        ),
        'Hôm qua, 14:20',
      );
      expect(
        FarmerLabels.formatFriendlyTime(DateTime(2026, 12, 1, 7, 8), now: now),
        '01/12, 07:08',
      );

      // Ranh giới đầu tháng
      final firstOfMonth = DateTime(2026, 3, 1, 8, 0);
      expect(
        FarmerLabels.formatFriendlyTime(
          DateTime(2026, 2, 28, 22, 15),
          now: firstOfMonth,
        ),
        'Hôm qua, 22:15',
      );
    });

    test('surveyAreaSubtitle định dạng dấu phẩy Việt và bỏ ,0', () {
      expect(
        FarmerLabels.surveyAreaSubtitle(0, 0),
        '0 điểm · khoảng 0 m² đã kiểm tra',
      );
      expect(
        FarmerLabels.surveyAreaSubtitle(6, 142.5),
        '6 điểm · khoảng 142,5 m² đã kiểm tra',
      );
      expect(
        FarmerLabels.surveyAreaSubtitle(5, 120.0),
        '5 điểm · khoảng 120 m² đã kiểm tra',
      );
      expect(
        FarmerLabels.surveyAreaSubtitle(4, -3.2),
        '4 điểm · khoảng 0 m² đã kiểm tra',
      );
    });

    test('emptyOrFewPointsHint cho 0, 1, 2 và >= 3 điểm', () {
      expect(
        FarmerLabels.emptyOrFewPointsHint(0),
        'Chưa có điểm đo nào. Cắm máy xuống đất rồi bấm «Đo điểm này» để bắt đầu.',
      );
      expect(
        FarmerLabels.emptyOrFewPointsHint(1),
        'Đã có 1 điểm. Đo thêm 2 điểm ở góc khác để hiện bản đồ màu rộng hơn.',
      );
      expect(
        FarmerLabels.emptyOrFewPointsHint(2),
        'Đã có 2 điểm. Đo thêm 1 điểm ở góc khác để hiện bản đồ màu rộng hơn.',
      );
      expect(FarmerLabels.emptyOrFewPointsHint(3), isNull);
      expect(FarmerLabels.emptyOrFewPointsHint(10), isNull);
    });

    test('outlierBannerText và bufferPresetLabel', () {
      expect(
        FarmerLabels.outlierBannerText(2),
        'Có 2 điểm nằm khá xa vườn (hơn 25 m), có thể bị lệch sóng.',
      );
      expect(FarmerLabels.bufferPresetLabel(1.5), '1,5 m · Gọn');
      expect(FarmerLabels.bufferPresetLabel(1.7), '1,7 m · Gọn');
      expect(FarmerLabels.bufferPresetLabel(2.0), '2,0 m · Vừa');
      expect(FarmerLabels.bufferPresetLabel(2.4), '2,4 m · Vừa');
      expect(FarmerLabels.bufferPresetLabel(2.5), '2,5 m · Rộng');
      expect(FarmerLabels.bufferPresetLabel(3.0), '3,0 m · Rộng');
    });
  });

  group('FarmerLabels - cấm rò rỉ thuật ngữ kỹ thuật', () {
    test('mọi chuỗi hiển thị không chứa từ kỹ thuật cấm', () {
      const forbiddenTerms = [
        'SINGLE_BATCH',
        'CONTINUOUS',
        'UNLOCATED',
        'PENDING_GPS',
        'DRAFT',
        'Convex Hull',
        'Concave Hull',
        'Voronoi',
        'buffer_m',
        'outlier',
        'raw_hull',
        'boundary',
        'epoch',
        'accuracy_m',
      ];

      final now = DateTime(2026, 12, 14, 15, 0);
      final outputs = <String>[
        FarmerLabels.modeLabel('SINGLE_BATCH'),
        FarmerLabels.modeLabel('CONTINUOUS'),
        FarmerLabels.modeLabel('IDLE'),
        FarmerLabels.continuousDescription,
        FarmerLabels.measurePreHint,
        FarmerLabels.measureActiveHint,
        FarmerLabels.measurePrimaryCta,
        FarmerLabels.midAccuracySheetWarning,
        FarmerLabels.mapTitle,
        FarmerLabels.mapEstimateCaption,
        FarmerLabels.pinSheetTitle,
        FarmerLabels.pinSheetHint,
        FarmerLabels.pinConfirmCta,
        FarmerLabels.pinDeferCta,
        FarmerLabels.lowAccuracyTapHint,
        FarmerLabels.bufferSliderLabel,
        FarmerLabels.concaveToggleLabel,
        FarmerLabels.concaveToggleHint,
        FarmerLabels.unlocatedTabTitle,
        FarmerLabels.locationStatusLabel('DRAFT'),
        FarmerLabels.locationStatusLabel('PENDING_GPS'),
        FarmerLabels.locationStatusLabel('UNLOCATED'),
        FarmerLabels.locationStatusLabel('CONFIRMED'),
        FarmerLabels.coordSourceLabel('gps_filtered'),
        FarmerLabels.coordSourceLabel('gps_web'),
        FarmerLabels.coordSourceLabel('manual_pin'),
        FarmerLabels.coordSourceLabel('pin_point'),
        FarmerLabels.coordSourceLabel('fixed_device'),
        FarmerLabels.coordSourceLabel(null),
        FarmerLabels.formatRemainingCountdown(3, 10, 5000),
        FarmerLabels.formatRemainingCountdown(10, 10, 5000),
        FarmerLabels.formatFriendlyTime(null, now: now),
        FarmerLabels.formatFriendlyTime(now, now: now),
        FarmerLabels.formatFriendlyTime(
          now.subtract(const Duration(days: 1)),
          now: now,
        ),
        FarmerLabels.formatFriendlyTime(
          now.subtract(const Duration(days: 5)),
          now: now,
        ),
        FarmerLabels.surveyAreaSubtitle(6, 142.5),
        FarmerLabels.emptyOrFewPointsHint(0)!,
        FarmerLabels.emptyOrFewPointsHint(1)!,
        FarmerLabels.emptyOrFewPointsHint(2)!,
        FarmerLabels.outlierBannerText(2),
        FarmerLabels.bufferPresetLabel(1.5),
        FarmerLabels.bufferPresetLabel(2.0),
        FarmerLabels.bufferPresetLabel(3.0),
      ];

      final gpsCases = [
        FarmerLabels.gpsSignal(5.0, isReducedAccuracy: true),
        FarmerLabels.gpsSignal(
          null,
          hasGpsCapability: false,
          isDesktopLike: true,
        ),
        FarmerLabels.gpsSignal(
          null,
          hasGpsCapability: false,
          isDesktopLike: false,
        ),
        FarmerLabels.gpsSignal(null),
        FarmerLabels.gpsSignal(5.0),
        FarmerLabels.gpsSignal(12.0),
        FarmerLabels.gpsSignal(20.0),
        FarmerLabels.gpsSignal(40.0),
      ];
      for (final g in gpsCases) {
        outputs.add(g.label);
        outputs.add(g.hint);
      }

      for (final key in FarmerLabels.metricKeys) {
        final m = FarmerLabels.metricInfo(key);
        outputs.add(m.label);
        outputs.add(m.unit);
        if (m.extraNote != null) outputs.add(m.extraNote!);
        final l = FarmerLabels.thresholdLegend(key);
        outputs.addAll([l.goodText, l.watchText, l.actionText]);
      }

      for (final text in outputs) {
        final lower = text.toLowerCase();
        for (final term in forbiddenTerms) {
          expect(
            lower.contains(term.toLowerCase()),
            isFalse,
            reason: 'Chuỗi "$text" không được chứa thuật ngữ cấm "$term"',
          );
        }
      }
    });
  });
}
