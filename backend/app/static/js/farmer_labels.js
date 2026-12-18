(function () {
  'use strict';

  const SD = (window.SoilDashboard = window.SoilDashboard || {});

  const CONTINUOUS_DESC = 'Chỉ dùng khi cắm yên que đo 1 chỗ, không cầm đi quanh vườn';
  const MEASURE_PRE_HINT = 'Cắm sâu que đo, đứng sát máy rồi bấm';
  const MEASURE_ACTIVE_HINT = 'Giữ yên máy cạnh que đo, đừng rút que';
  const MID_ACCURACY_WARNING =
    'Dưới tán cây sóng hơi lệch. Hãy kéo chấm đỏ về đúng luống để hiện lên bản đồ màu.';
  const LOW_ACCURACY_TAP_HINT =
    'Điểm này đo lúc sóng yếu nên chưa tô màu. Bấm «Sửa vị trí» để kéo về đúng chỗ.';
  const DESKTOP_NO_GPS_HINT =
    'Máy tính không tự định vị được. Đo xong bạn bấm chọn vị trí trên ảnh vườn.';
  const MOBILE_NO_GPS_HINT =
    'Chưa bật quyền định vị. Hãy bật Vị trí chính xác trên trình duyệt hoặc bấm chấm tay trên ảnh vườn.';

  const METRICS = {
    moisture: {
      key: 'moisture',
      label: 'Độ ẩm',
      unit: '%',
      good: '40 – 75%',
      warn: '30 – 40% hoặc 75 – 85%',
      bad: 'Dưới 30% hoặc trên 85%',
    },
    ph: {
      key: 'ph',
      label: 'Độ chua (pH)',
      unit: '',
      good: '6,0 – 7,2',
      warn: '5,5 – 6,0 hoặc 7,2 – 7,8',
      bad: 'Dưới 5,5 hoặc trên 7,8',
    },
    ec: {
      key: 'ec',
      label: 'Muối hòa tan (EC)',
      unit: 'µS/cm',
      note: 'Phản ánh độ mặn và lượng phân hòa tan',
      good: '400 – 1.500',
      warn: '200 – 400 hoặc 1.500 – 2.200',
      bad: 'Dưới 200 hoặc trên 2.200',
    },
    nitrogen: {
      key: 'nitrogen',
      label: 'Đạm (N)',
      unit: 'mg/kg',
      good: '30 – 80',
      warn: '15 – 30 hoặc 80 – 120',
      bad: 'Dưới 15 hoặc trên 120',
    },
    phosphorus: {
      key: 'phosphorus',
      label: 'Lân (P)',
      unit: 'mg/kg',
      good: '20 – 60',
      warn: '10 – 20 hoặc 60 – 90',
      bad: 'Dưới 10 hoặc trên 90',
    },
    potassium: {
      key: 'potassium',
      label: 'Kali (K)',
      unit: 'mg/kg',
      good: '60 – 150',
      warn: '30 – 60 hoặc 150 – 220',
      bad: 'Dưới 30 hoặc trên 220',
    },
    temperature: {
      key: 'temperature',
      label: 'Nhiệt độ',
      unit: '°C',
      good: '20 – 32°C',
      warn: '16 – 20°C hoặc 32 – 36°C',
      bad: 'Dưới 16°C hoặc trên 36°C',
    },
  };

  const METRIC_ALIASES = {
    moisture: 'moisture',
    ph: 'ph',
    ec: 'ec',
    nitrogen: 'nitrogen',
    n: 'nitrogen',
    phosphorus: 'phosphorus',
    p: 'phosphorus',
    potassium: 'potassium',
    k: 'potassium',
    temperature: 'temperature',
    temp: 'temperature',
  };

  function modeLabel(mode) {
    const normalized = String(mode || '').trim().toUpperCase();
    if (normalized === 'SINGLE_BATCH') return 'Đo điểm này';
    if (normalized === 'CONTINUOUS') return 'Đo tự động tại chỗ';
    return 'Đang chờ đo';
  }

  function gpsSignal(accuracyM, opts) {
    const options = Object.assign(
      {
        hasGpsCapability: true,
        permissionDenied: false,
        isInsecureHttp: false,
        isDesktopFallback: false,
      },
      opts || {}
    );

    if (options.permissionDenied || options.isInsecureHttp) {
      return {
        label: 'Chưa bật quyền định vị',
        badgeClass: 'badge-neutral',
        icon: 'fa-location-dot',
        level: 'none',
        hint: MOBILE_NO_GPS_HINT,
      };
    }

    if (options.hasGpsCapability === false || options.isDesktopFallback === true) {
      return {
        label: 'Cần bấm chọn vị trí trên ảnh vườn',
        badgeClass: 'badge-neutral',
        icon: 'fa-map-pin',
        level: 'none',
        hint: DESKTOP_NO_GPS_HINT,
      };
    }

    const acc =
      accuracyM === null || accuracyM === undefined || accuracyM === ''
        ? NaN
        : Number(accuracyM);

    if (!Number.isFinite(acc) || acc < 0) {
      return {
        label: 'Chưa có tín hiệu định vị',
        badgeClass: 'badge-neutral',
        icon: 'fa-location-dot',
        level: 'none',
        hint: MOBILE_NO_GPS_HINT,
      };
    }

    if (acc <= 8) {
      return {
        label: 'Định vị tốt',
        badgeClass: 'badge-optimal',
        icon: 'fa-signal',
        level: 'good',
        hint: null,
      };
    }

    if (acc <= 15) {
      return {
        label: 'Định vị hơi yếu (lệch vài bước chân)',
        badgeClass: 'badge-warning',
        icon: 'fa-signal',
        level: 'fair',
        hint: null,
      };
    }

    if (acc <= 25) {
      return {
        label: 'Sóng yếu dưới tán cây (nên kéo chấm về đúng chỗ)',
        badgeClass: 'badge-amber',
        icon: 'fa-triangle-exclamation',
        level: 'weak',
        hint: MID_ACCURACY_WARNING,
      };
    }

    return {
      label: 'Sóng định vị yếu, hãy chọn tay trên ảnh vườn',
      badgeClass: 'badge-danger',
      icon: 'fa-triangle-exclamation',
      level: 'poor',
      hint: DESKTOP_NO_GPS_HINT,
    };
  }

  function locationStatus(status) {
    const normalized = String(status || '').trim().toUpperCase();
    if (normalized === 'DRAFT') {
      return { label: 'Chờ bạn bấm lưu vị trí', badgeClass: 'badge-warning' };
    }
    if (normalized === 'PENDING_GPS') {
      return { label: 'Đang dở định vị', badgeClass: 'badge-info' };
    }
    if (normalized === 'UNLOCATED') {
      return { label: 'Chưa chọn vị trí', badgeClass: 'badge-neutral' };
    }
    if (normalized === 'CONFIRMED') {
      return { label: 'Đã lưu trên bản đồ', badgeClass: 'badge-optimal' };
    }
    return { label: 'Chưa chọn vị trí', badgeClass: 'badge-neutral' };
  }

  function locationStatusLabel(status) {
    return locationStatus(status).label;
  }

  function coordSourceLabel(source) {
    const normalized = String(source || '').trim().toLowerCase();
    if (normalized === 'gps_filtered' || normalized === 'gps_web') {
      return 'Tự định vị bằng điện thoại';
    }
    if (
      normalized === 'manual_pin' ||
      normalized === 'pin_point' ||
      normalized === 'fixed_device'
    ) {
      return 'Chấm tay trên bản đồ';
    }
    return 'Chưa chọn vị trí';
  }

  function metricInfo(key) {
    const normalized = String(key || '').trim().toLowerCase();
    const mapped = METRIC_ALIASES[normalized] || 'moisture';
    return METRICS[mapped];
  }

  function thresholdLegend(key) {
    const info = metricInfo(key);
    return {
      metric: info,
      good: `✓ Tốt: ${info.good}`,
      warn: `! Theo dõi: ${info.warn}`,
      bad: `✕ Cần xử lý: ${info.bad}`,
    };
  }

  function formatRemainingCountdown(collected, batchSize, sampleIntervalMs) {
    const done = Math.max(0, Number(collected) || 0);
    const total = Math.max(1, Number(batchSize) || 10);
    const interval = Math.max(500, Number(sampleIntervalMs) || 5000);
    if (done >= total) {
      return 'Đang hoàn tất kết quả đo…';
    }
    const remainingSec = Math.max(1, Math.ceil(((total - done) * interval) / 1000));
    return `Đang đo đất… còn khoảng ${remainingSec} giây`;
  }

  function _pad2(num) {
    return String(num).padStart(2, '0');
  }

  function _parseIsoLocal(isoStr) {
    if (!isoStr) return null;
    if (isoStr instanceof Date) {
      return Number.isNaN(isoStr.getTime()) ? null : isoStr;
    }
    if (typeof SD.parseDateUTC === 'function') {
      return SD.parseDateUTC(isoStr);
    }
    const raw = String(isoStr).trim();
    if (!raw) return null;
    const hasTz = /(Z|[+-]\d{2}:?\d{2})$/i.test(raw);
    const d = new Date(hasTz ? raw : `${raw}Z`);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function formatFriendlyTime(isoStr, nowRef) {
    const d = _parseIsoLocal(isoStr);
    if (!d) return 'Chưa rõ thời gian';

    const now = nowRef instanceof Date && !Number.isNaN(nowRef.getTime()) ? nowRef : new Date();
    const hhmm = `${_pad2(d.getHours())}:${_pad2(d.getMinutes())}`;

    const isSameDay = (a, b) =>
      a.getFullYear() === b.getFullYear() &&
      a.getMonth() === b.getMonth() &&
      a.getDate() === b.getDate();

    if (isSameDay(d, now)) {
      return `Hôm nay, ${hhmm}`;
    }

    const yesterday = new Date(now.getFullYear(), now.getMonth(), now.getDate() - 1);
    if (isSameDay(d, yesterday)) {
      return `Hôm qua, ${hhmm}`;
    }

    return `${_pad2(d.getDate())}/${_pad2(d.getMonth() + 1)}, ${hhmm}`;
  }

  function _formatViNumber(value, maxDecimals) {
    const num = Math.max(0, Number(value) || 0);
    const fixed = num.toFixed(maxDecimals);
    const parts = fixed.split('.');
    const intFormatted = parts[0].replace(/\B(?=(\d{3})+(?!\d))/g, '.');
    const decPart = parts[1] ? parts[1].replace(/0+$/, '') : '';
    return decPart ? `${intFormatted},${decPart}` : intFormatted;
  }

  function surveyAreaSubtitle(sampleCount, areaM2) {
    const count = Math.max(0, Math.floor(Number(sampleCount) || 0));
    const areaText = _formatViNumber(areaM2, 1);
    return `${count} điểm · khoảng ${areaText} m² đã kiểm tra`;
  }

  function emptyOrFewPointsHint(sampleCount) {
    const count = Math.max(0, Math.floor(Number(sampleCount) || 0));
    if (count === 0) {
      return 'Chưa có điểm đo nào. Hãy dùng ứng dụng Mobile để đo đất và định vị GPS ngoài vườn.';
    }
    if (count === 1 || count === 2) {
      return `Đã có ${count} điểm. Đo thêm ${3 - count} điểm ở góc khác để hiện bản đồ màu rộng hơn.`;
    }
    return null;
  }

  function outlierBannerText(count) {
    const k = Math.max(0, Math.floor(Number(count) || 0));
    if (k <= 0) return '';
    return `Có ${k} điểm nằm khá xa vườn (hơn 25 m), có thể bị lệch sóng.`;
  }

  function bufferPresetLabel(bufferM) {
    const val = Number(bufferM);
    if (!Number.isFinite(val)) return '2,0 m · Vừa';
    const clamped = Math.max(0.5, val);
    const formatted = clamped.toFixed(1).replace('.', ',');
    if (clamped <= 1.75) return `${formatted} m · Gọn`;
    if (clamped <= 2.5) return `${formatted} m · Vừa`;
    return `${formatted} m · Rộng`;
  }

  SD.farmerLabels = {
    CONTINUOUS_DESC,
    MEASURE_PRE_HINT,
    MEASURE_ACTIVE_HINT,
    MID_ACCURACY_WARNING,
    LOW_ACCURACY_TAP_HINT,
    DESKTOP_NO_GPS_HINT,
    MOBILE_NO_GPS_HINT,
    METRICS,
    modeLabel,
    gpsSignal,
    locationStatus,
    locationStatusLabel,
    coordSourceLabel,
    metricInfo,
    thresholdLegend,
    formatRemainingCountdown,
    formatFriendlyTime,
    surveyAreaSubtitle,
    emptyOrFewPointsHint,
    outlierBannerText,
    bufferPresetLabel,
  };
})();
