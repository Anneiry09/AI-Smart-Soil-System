(function () {
  'use strict';

  const SD = window.SoilDashboard;

  function fl() {
    return SD.farmerLabels || {};
  }

  const METRIC_META = {
    moisture: {
      label: 'Độ ẩm',
      unit: '%',
      decimals: 1,
      classify: (v) => {
        if (v < 30 || v > 85) return 'bad';
        if (v >= 40 && v <= 75) return 'good';
        return 'warn';
      },
    },
    ph: {
      label: 'Độ chua (pH)',
      unit: '',
      decimals: 1,
      classify: (v) => {
        if (v < 5.5 || v > 7.8) return 'bad';
        if (v >= 6.0 && v <= 7.2) return 'good';
        return 'warn';
      },
    },
    ec: {
      label: 'Muối hòa tan (EC)',
      unit: 'µS/cm',
      decimals: 0,
      classify: (v) => {
        if (v < 200 || v > 2200) return 'bad';
        if (v >= 400 && v <= 1500) return 'good';
        return 'warn';
      },
    },
    nitrogen: {
      label: 'Đạm (N)',
      unit: 'mg/kg',
      decimals: 0,
      classify: (v) => {
        if (v < 15 || v > 120) return 'bad';
        if (v >= 30 && v <= 80) return 'good';
        return 'warn';
      },
    },
    phosphorus: {
      label: 'Lân (P)',
      unit: 'mg/kg',
      decimals: 0,
      classify: (v) => {
        if (v < 10 || v > 90) return 'bad';
        if (v >= 20 && v <= 60) return 'good';
        return 'warn';
      },
    },
    potassium: {
      label: 'Kali (K)',
      unit: 'mg/kg',
      decimals: 0,
      classify: (v) => {
        if (v < 30 || v > 220) return 'bad';
        if (v >= 60 && v <= 150) return 'good';
        return 'warn';
      },
    },
    temperature: {
      label: 'Nhiệt độ',
      unit: '°C',
      decimals: 1,
      classify: (v) => {
        if (v < 16 || v > 36) return 'bad';
        if (v >= 20 && v <= 32) return 'good';
        return 'warn';
      },
    },
  };

  const LEVEL_COLORS = {
    good: '#157347',
    warn: '#D97706',
    bad: '#DC2626',
    unknown: '#6C8078',
  };

  let soilMap = null;
  let mapLayerGroup = null;
  let mapInitializedBounds = false;
  let pendingBounds = null;
  let lastAllBounds = [];
  let cachedZones = [];
  let cachedSurveyPointsByBatchId = {};
  let lastSurveyAreaData = null;

  let currentMetric = 'moisture';
  let currentBufferM = 2.0;
  let currentUseConcave = false;
  let currentExcludeOutliers = false;
  let bufferDebounceTimer = null;

  let isDrawingBoundary = false;
  let manualBoundaryLatLngs = [];
  let manualDrawLayer = null;
  let currentZoneBoundaryLocked = false;
  let currentZoneBoundarySource = 'auto';

  function setStatusMessage(htmlContent, level) {
    const statusEl = document.getElementById('geo-checkin-status');
    if (!statusEl) return;
    const cls =
      level === 'ok'
        ? 'status-msg-ok'
        : level === 'err'
          ? 'status-msg-err'
          : level === 'warn'
            ? 'status-msg-warn'
            : '';
    statusEl.innerHTML = cls ? `<span class="${cls}">${htmlContent}</span>` : htmlContent;
  }

  function getMetricColor(metric, val) {
    if (val == null || !Number.isFinite(Number(val))) return LEVEL_COLORS.unknown;
    const meta = METRIC_META[metric] || METRIC_META.moisture;
    const level = meta.classify(Number(val));
    return LEVEL_COLORS[level] || LEVEL_COLORS.unknown;
  }

  function formatMetricValue(metric, val) {
    if (val == null || !Number.isFinite(Number(val))) return '--';
    const meta = METRIC_META[metric] || METRIC_META.moisture;
    const num = Number(val).toFixed(meta.decimals);
    return meta.unit ? `${num} ${meta.unit}` : num;
  }

  function formatAreaDisplay(areaM2) {
    const m2 = Number(areaM2 || 0);
    if (m2 <= 0) return '0 m²';
    if (m2 >= 10000) {
      return `${m2.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} m² (${(
        m2 / 10000
      ).toFixed(3)} ha)`;
    }
    return `${m2.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} m²`;
  }

  function formatCoordSourceLabel(src) {
    const labels = fl();
    if (typeof labels.coordSourceLabel === 'function') {
      return labels.coordSourceLabel(src);
    }
    if (src === 'gps_filtered' || src === 'gps_web') return 'Tự định vị bằng điện thoại';
    if (src === 'manual_pin') return 'Chấm tay trên bản đồ';
    return 'Chưa chọn vị trí';
  }

  function isMapContainerVisible() {
    const el = document.getElementById('soil-leaflet-map');
    return Boolean(el && el.offsetWidth > 0 && el.offsetHeight > 0);
  }

  function applyPendingBoundsIfVisible() {
    if (!soilMap || !pendingBounds || pendingBounds.length === 0 || mapInitializedBounds) return;
    if (!isMapContainerVisible()) return;
    soilMap.fitBounds(pendingBounds, { padding: [36, 36], maxZoom: 20 });
    mapInitializedBounds = true;
    pendingBounds = null;
  }

  function initSoilMap() {
    if (soilMap || typeof L === 'undefined') return;
    const container = document.getElementById('soil-leaflet-map');
    if (!container) return;

    const sat = L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      {
        maxNativeZoom: 17,
        maxZoom: 22,
        attribution: '&copy; Esri World Imagery',
      }
    );
    const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxNativeZoom: 19,
      maxZoom: 22,
      attribution: '&copy; OpenStreetMap',
    });

    soilMap = L.map('soil-leaflet-map', {
      center: [10.8231, 106.6297],
      zoom: 17,
      maxZoom: 22,
      layers: [sat],
    });
    L.control.layers({ 'Ảnh vệ tinh (Esri)': sat, 'Bản đồ đường (OSM)': osm }).addTo(soilMap);
    mapLayerGroup = L.layerGroup().addTo(soilMap);
    manualDrawLayer = L.layerGroup().addTo(soilMap);

    soilMap.on('click', (e) => {
      if (isDrawingBoundary) {
        addManualBoundaryVertex(e.latlng.lat, e.latlng.lng);
      }
    });
  }

  function fitMapToAllPoints() {
    initSoilMap();
    if (!soilMap) return;
    if (lastAllBounds && lastAllBounds.length > 0) {
      soilMap.fitBounds(lastAllBounds, { padding: [36, 36], maxZoom: 20 });
      setStatusMessage('Đã căn khung xem toàn bộ vườn.', 'ok');
    } else {
      setStatusMessage('Chưa có điểm đo nào trên bản đồ để xem toàn bộ vườn.', 'warn');
    }
  }

  function renderMetricLegend(metric) {
    const labels = fl();
    const info =
      typeof labels.metricInfo === 'function'
        ? labels.metricInfo(metric)
        : METRIC_META[metric] || METRIC_META.moisture;
    const legend =
      typeof labels.thresholdLegend === 'function' ? labels.thresholdLegend(metric) : null;

    const titleEl = document.getElementById('survey-legend-metric');
    const goodEl = document.getElementById('survey-legend-good');
    const warnEl = document.getElementById('survey-legend-warn');
    const badEl = document.getElementById('survey-legend-bad');
    if (titleEl) titleEl.textContent = info.label;
    if (legend) {
      if (goodEl) goodEl.textContent = legend.good;
      if (warnEl) warnEl.textContent = legend.warn;
      if (badEl) badEl.textContent = legend.bad;
    }

    const chips = document.querySelectorAll('.survey-metric-chip');
    chips.forEach((chip) => {
      const isActive = chip.getAttribute('data-metric') === metric;
      chip.classList.toggle('is-active', isActive);
      chip.setAttribute('aria-pressed', String(isActive));
    });

    const metricSel = document.getElementById('map-metric-select');
    if (metricSel && metricSel.value !== metric) {
      metricSel.value = metric;
    }
  }

  function selectSurveyMetric(metric) {
    if (!METRIC_META[metric]) return;
    currentMetric = metric;
    renderMetricLegend(metric);
    refreshSoilMap();
  }

  function onSurveyBufferChange(val) {
    const parsed = parseFloat(val);
    if (!Number.isFinite(parsed)) return;
    currentBufferM = Math.min(3.0, Math.max(1.5, Number(parsed.toFixed(1))));
    const valEl = document.getElementById('survey-buffer-val');
    const labels = fl();
    if (valEl) {
      valEl.textContent =
        typeof labels.bufferPresetLabel === 'function'
          ? labels.bufferPresetLabel(currentBufferM)
          : `${currentBufferM.toFixed(1).replace('.', ',')} m`;
    }
    if (bufferDebounceTimer !== null) {
      clearTimeout(bufferDebounceTimer);
    }
    bufferDebounceTimer = window.setTimeout(() => {
      bufferDebounceTimer = null;
      refreshSoilMap();
    }, 150);
  }

  function onSurveyConcaveToggle(checked) {
    currentUseConcave = Boolean(checked);
    refreshSoilMap();
  }

  function toggleExcludeOutliers() {
    currentExcludeOutliers = !currentExcludeOutliers;
    refreshSoilMap();
  }

  function buildPointPopupHtml(point) {
    const labels = fl();
    const metrics = point.metrics || {};
    const batchId = point.batch_id;
    const timeStr =
      typeof labels.formatFriendlyTime === 'function'
        ? labels.formatFriendlyTime(point.measured_at)
        : point.measured_at
          ? SD.formatTime(SD.parseDateUTC(point.measured_at))
          : 'Chưa rõ thời gian';
    const srcLabel = formatCoordSourceLabel(point.coord_source);
    const sigText =
      point.coord_source === 'manual_pin'
        ? 'Chấm tay trên bản đồ'
        : typeof labels.gpsSignal === 'function'
          ? labels.gpsSignal(point.accuracy_m).label
          : 'Định vị tự động';

    const ecInfo = typeof labels.metricInfo === 'function' ? labels.metricInfo('ec') : null;
    const ecNoteHtml =
      ecInfo && ecInfo.note
        ? `<small class="map-popup-ec-note">${SD.escapeHtml(ecInfo.note)}</small>`
        : '';

    const aiTitle =
      point.ai_summary?.overall_title ||
      point.ai_summary?.health_label_vi ||
      '';
    const aiProfile =
      point.ai_summary?.profile_name && point.ai_summary.profile_name !== aiTitle
        ? point.ai_summary.profile_name
        : '';
    const profileTxt =
      point.ai_summary?.soil_profile_code ||
      point.ai_summary?.risk_level ||
      '';
    const aiHtml = point.ai_summary
      ? `<div class="map-popup-ai">Đánh giá đất: <b>${Math.round(
          point.ai_summary.health_score ?? 0
        )}/100 điểm</b>${
          aiTitle ? `<div style="margin-top:2px;">${SD.escapeHtml(aiTitle)}</div>` : ''
        }${
          aiProfile
            ? `<small style="color:var(--ink-secondary);">${SD.escapeHtml(aiProfile)}</small>`
            : ''
        }</div>`
      : '';
    void profileTxt;

    const lowAccHtml = point.excluded_low_accuracy
      ? `<div class="map-popup-warn">${SD.escapeHtml(
          labels.LOW_ACCURACY_TAP_HINT ||
            'Điểm này đo lúc sóng yếu nên chưa tô màu. Bấm «Sửa vị trí» để kéo về đúng chỗ.'
        )}</div>`
      : '';

    const outlierHtml = point.is_outlier
      ? '<div class="map-popup-warn">Điểm này nằm khá xa vườn (hơn 25 m), có thể bị lệch sóng.</div>'
      : '';

    const envSub = point.environment_label
      ? `<small>Khu vực / loại đất: ${SD.escapeHtml(point.environment_label)}</small><br/>`
      : '';

    const mLabel = (key, fallback) =>
      typeof labels.metricInfo === 'function' ? labels.metricInfo(key).label : fallback;

    return `
      <div class="map-popup">
        <strong>${SD.escapeHtml(point.point_label || `Điểm đo #${batchId}`)}</strong><br/>
        ${envSub}
        <small>Thời gian: <b>${SD.escapeHtml(timeStr)}</b></small><br/>
        <small>Cách định vị: <b>${SD.escapeHtml(srcLabel)}</b></small><br/>
        <small>Tín hiệu: <b>${SD.escapeHtml(sigText)}</b></small>
        ${lowAccHtml}
        ${outlierHtml}
        <hr/>
        <div class="map-popup-metrics">
          <div>${SD.escapeHtml(mLabel('moisture', 'Độ ẩm'))}: <b>${formatMetricValue('moisture', metrics.moisture)}</b></div>
          <div>${SD.escapeHtml(mLabel('ph', 'Độ chua (pH)'))}: <b>${formatMetricValue('ph', metrics.ph)}</b></div>
          <div>${SD.escapeHtml(mLabel('ec', 'Muối hòa tan (EC)'))}: <b>${formatMetricValue('ec', metrics.ec)}</b>${ecNoteHtml}</div>
          <div>${SD.escapeHtml(mLabel('nitrogen', 'Đạm (N)'))}: <b>${formatMetricValue('nitrogen', metrics.nitrogen)}</b></div>
          <div>${SD.escapeHtml(mLabel('phosphorus', 'Lân (P)'))}: <b>${formatMetricValue('phosphorus', metrics.phosphorus)}</b></div>
          <div>${SD.escapeHtml(mLabel('potassium', 'Kali (K)'))}: <b>${formatMetricValue('potassium', metrics.potassium)}</b></div>
          <div>${SD.escapeHtml(mLabel('temperature', 'Nhiệt độ'))}: <b>${formatMetricValue('temperature', metrics.temperature)}</b></div>
        </div>
        ${aiHtml}
        <div class="map-popup-actions">
          <button type="button" class="map-popup-remove" onclick="unlocateBatchAction(${batchId})">
            Gỡ điểm khỏi bản đồ
          </button>
        </div>
      </div>
    `;
  }

  function renderSurveyAreaOnMap(data) {
    if (!soilMap || !mapLayerGroup) return;
    const labels = fl();
    mapLayerGroup.clearLayers();
    cachedSurveyPointsByBatchId = {};
    lastSurveyAreaData = data;

    const points = Array.isArray(data.points) ? data.points : [];
    points.forEach((pt) => {
      cachedSurveyPointsByBatchId[pt.batch_id] = pt;
    });

    const sampleCount = Number(data.sample_count || 0);
    const areaM2 = Number(data.area_m2 || 0);

    const subtitleText =
      typeof labels.surveyAreaSubtitle === 'function'
        ? labels.surveyAreaSubtitle(sampleCount, areaM2)
        : `${sampleCount} điểm · khoảng ${formatAreaDisplay(areaM2)} đã kiểm tra`;

    const areaEl = document.getElementById('geo-area-info');
    if (areaEl) {
      areaEl.textContent = subtitleText;
    }
    const summaryBadge = document.getElementById('survey-area-summary-badge');
    if (summaryBadge) {
      summaryBadge.textContent = subtitleText;
    }

    // Thẻ hướng dẫn trống / ít điểm (N = 0, N = 1..2)
    const guideOverlay = document.getElementById('map-guide-overlay');
    const guideText = document.getElementById('map-guide-text');
    if (guideOverlay) {
      const hint =
        typeof labels.emptyOrFewPointsHint === 'function'
          ? labels.emptyOrFewPointsHint(sampleCount)
          : null;
      if (hint) {
        guideOverlay.hidden = false;
        if (guideText) guideText.textContent = hint;
      } else {
        guideOverlay.hidden = true;
      }
    }

    // Công tắc Ôm sát hình dáng vườn (chỉ bật khi sample_count >= 8)
    const concaveToggle = document.getElementById('survey-concave-toggle');
    const concaveHint = document.getElementById('survey-concave-hint');
    if (concaveToggle) {
      const canConcave = sampleCount >= 8;
      concaveToggle.disabled = !canConcave;
      if (!canConcave && concaveToggle.checked) {
        concaveToggle.checked = false;
        currentUseConcave = false;
      }
      if (concaveHint) {
        concaveHint.textContent = canConcave
          ? 'Bật khi vườn hình chữ L, chữ U hoặc có ao ở giữa.'
          : `Bật khi vườn hình chữ L, chữ U hoặc có ao ở giữa (cần từ 8 điểm trở lên, hiện có ${sampleCount} điểm).`;
      }
    }

    // Banner cảnh báo điểm ở xa vườn (> 25 m)
    const outlierBanner = document.getElementById('survey-outlier-banner');
    const outlierText = document.getElementById('survey-outlier-text');
    const outlierBtn = document.getElementById('btn-toggle-exclude-outliers');
    const outliers = Array.isArray(data.outlier_batch_ids) ? data.outlier_batch_ids : [];
    if (outlierBanner) {
      if (outliers.length > 0) {
        outlierBanner.style.display = 'flex';
        if (outlierText) {
          outlierText.textContent =
            typeof labels.outlierBannerText === 'function'
              ? labels.outlierBannerText(outliers.length)
              : `Có ${outliers.length} điểm nằm khá xa vườn (hơn 25 m), có thể bị lệch sóng.`;
        }
        if (outlierBtn) {
          outlierBtn.textContent = currentExcludeOutliers ? 'Hiện lại điểm xa' : 'Tạm ẩn điểm xa';
        }
      } else {
        outlierBanner.style.display = 'none';
        if (currentExcludeOutliers) {
          currentExcludeOutliers = false;
        }
      }
    }

    const bounds = [];

    // 1. Vẽ các ô màu ước lượng quanh từng điểm đo
    const cells = Array.isArray(data.voronoi_cells) ? data.voronoi_cells : [];
    cells.forEach((cell) => {
      if (!cell || !cell.geometry) return;
      const pointMeta = cachedSurveyPointsByBatchId[cell.batch_id];
      const cellColor = getMetricColor(currentMetric, cell.value);
      const layer = L.geoJSON(cell.geometry, {
        style: {
          fillColor: cellColor,
          fillOpacity: 0.5,
          color: '#FFFFFF',
          weight: 1,
          opacity: 0.75,
        },
      }).addTo(mapLayerGroup);
      if (pointMeta) {
        layer.bindPopup(buildPointPopupHtml(pointMeta));
      }
      try {
        const b = layer.getBounds();
        if (b && b.isValid()) {
          bounds.push(b.getSouthWest(), b.getNorthEast());
        }
      } catch (_) {}
    });

    // 2. Vẽ viền vùng đã kiểm tra
    if (data.boundary) {
      const boundaryLayer = L.geoJSON(data.boundary, {
        interactive: false,
        style: {
          color: '#157347',
          weight: 2.5,
          opacity: 0.95,
          fillOpacity: 0,
        },
      }).addTo(mapLayerGroup);
      try {
        const b = boundaryLayer.getBounds();
        if (b && b.isValid()) {
          bounds.push(b.getSouthWest(), b.getNorthEast());
        }
      } catch (_) {}
    }

    // 3. Vẽ đường nối nét đứt mảnh quanh các điểm gốc
    if (data.raw_hull) {
      L.geoJSON(data.raw_hull, {
        interactive: false,
        style: {
          color: '#FFFFFF',
          weight: 1.5,
          dashArray: '6, 6',
          opacity: 0.9,
          fillOpacity: 0,
        },
      }).addTo(mapLayerGroup);
    }

    // 4. Vẽ các marker điểm đo gốc (điểm sóng yếu dùng chấm mờ viền nét đứt)
    points.forEach((pt) => {
      if (pt.lat == null || pt.lon == null) return;
      const ll = [pt.lat, pt.lon];
      bounds.push(ll);

      const val = pt.metrics ? pt.metrics[currentMetric] : null;
      const isLowAcc = Boolean(pt.excluded_low_accuracy);
      const isOutlier = Boolean(pt.is_outlier);

      let marker;
      if (isLowAcc) {
        const dashedIcon = L.divIcon({
          className: 'marker-low-accuracy-dashed',
          iconSize: [18, 18],
          iconAnchor: [9, 9],
        });
        marker = L.marker(ll, { icon: dashedIcon }).addTo(mapLayerGroup);
      } else {
        const fillColor = getMetricColor(currentMetric, val);
        marker = L.circleMarker(ll, {
          radius: 7,
          color: isOutlier ? '#DC2626' : '#FFFFFF',
          weight: isOutlier ? 2.5 : 2,
          opacity: 1,
          fillColor,
          fillOpacity: 0.95,
        }).addTo(mapLayerGroup);
      }

      marker.bindPopup(buildPointPopupHtml(pt));
    });

    lastAllBounds = bounds.slice();

    if (bounds.length > 0) {
      if (!isMapContainerVisible()) {
        mapInitializedBounds = false;
        pendingBounds = bounds;
      } else if (!mapInitializedBounds) {
        pendingBounds = bounds;
        applyPendingBoundsIfVisible();
      }
    } else {
      pendingBounds = null;
    }
  }

  async function unlocateBatchAction(batchId) {
    if (!window.confirm('Gỡ điểm đo lỗi này khỏi bản đồ? (Số đo đất gốc vẫn được giữ nguyên trong lịch sử)')) {
      return;
    }
    try {
      const res = await SD.authFetch(`/api/v1/batches/${encodeURIComponent(batchId)}/location`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ location_status: 'UNLOCATED' }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMessage('Đã gỡ điểm đo khỏi bản đồ.', 'ok');
      mapInitializedBounds = false;
      pendingBounds = null;
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(`Không gỡ được điểm: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  function onZoneSelectionChange() {
    if (isDrawingBoundary) {
      cancelManualBoundaryMode(true);
    }
    mapInitializedBounds = false;
    pendingBounds = null;
    refreshSoilMap();
  }

  async function loadZonesDropdown() {
    const sel = document.getElementById('geo-zone-select');
    if (!sel) return;
    const prevVal = sel.value;
    try {
      const zRes = await SD.authFetch('/api/v1/farms/zones');
      if (!zRes.ok) return;
      const zones = await zRes.json();
      cachedZones = Array.isArray(zones) ? zones : [];
      sel.innerHTML =
        '<option value="">Tất cả điểm (Tổng quan)</option>' +
        cachedZones
          .map(
            (z) =>
              `<option value="${z.id}">${SD.escapeHtml(z.farm_name)} — ${SD.escapeHtml(
                z.name
              )} (#${z.id})</option>`
          )
          .join('');
      if (prevVal && cachedZones.some((z) => String(z.id) === String(prevVal))) {
        sel.value = prevVal;
      }
    } catch (err) {
      console.warn('Cảnh báo tải danh sách vùng:', err);
    }
  }

  async function quickCreateZonePrompt() {
    const zoneName = prompt('Nhập tên lô hoặc khu vực trồng mới (ví dụ: Vườn Sầu Riêng Lô A):');
    if (!zoneName || !zoneName.trim()) return;
    try {
      let farms = [];
      const fRes = await SD.authFetch('/api/v1/farms/');
      if (fRes.ok) farms = await fRes.json();
      let farmId = farms.length > 0 ? farms[0].id : null;
      if (!farmId) {
        const createFarmRes = await SD.authFetch('/api/v1/farms/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: 'Trang trại chính', location: 'Việt Nam' }),
        });
        if (!createFarmRes.ok) throw new Error('Không tạo được trang trại mặc định');
        const createdFarm = await createFarmRes.json();
        farmId = createdFarm.id;
      }
      const zRes = await SD.authFetch(`/api/v1/farms/${farmId}/zones`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: zoneName.trim() }),
      });
      if (!zRes.ok) throw new Error(`HTTP ${zRes.status}`);
      const createdZone = await zRes.json();
      await loadZonesDropdown();
      const sel = document.getElementById('geo-zone-select');
      if (sel) sel.value = String(createdZone.id);
      if (isDrawingBoundary) {
        cancelManualBoundaryMode(true);
      }
      setStatusMessage(
        `Đã tạo vùng "${SD.escapeHtml(createdZone.name)}" (#${createdZone.id}).`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      refreshSoilMap();
    } catch (err) {
      setStatusMessage(`Lỗi tạo vùng: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  function renderBoundaryControlsState(hasZoneSelected) {
    const statusBadge = document.getElementById('geo-boundary-status');
    const lockBtn = document.getElementById('btn-toggle-boundary-lock');
    const rebuildBtn = document.getElementById('btn-rebuild-boundary');
    const drawBtn = document.getElementById('btn-draw-boundary');

    if (!hasZoneSelected) {
      if (statusBadge) {
        statusBadge.className = 'metric-badge badge-neutral';
        statusBadge.textContent = 'Chưa chọn lô';
      }
      if (lockBtn) {
        lockBtn.disabled = true;
        lockBtn.innerHTML = '<i class="fa-solid fa-lock" aria-hidden="true"></i> Khóa đường viền';
      }
      if (rebuildBtn) {
        rebuildBtn.disabled = false;
        rebuildBtn.title = '';
      }
      if (drawBtn) {
        drawBtn.disabled = false;
      }
      return;
    }

    const srcLabel = currentZoneBoundarySource === 'manual' ? 'Vẽ tay' : 'Tự động';
    if (statusBadge) {
      if (currentZoneBoundaryLocked) {
        statusBadge.className = 'metric-badge badge-warning';
        statusBadge.textContent = `${srcLabel} · Đã khóa`;
      } else {
        statusBadge.className = 'metric-badge badge-optimal';
        statusBadge.textContent = srcLabel;
      }
    }

    if (lockBtn) {
      lockBtn.disabled = false;
      lockBtn.innerHTML = currentZoneBoundaryLocked
        ? '<i class="fa-solid fa-lock-open" aria-hidden="true"></i> Mở khóa đường viền'
        : '<i class="fa-solid fa-lock" aria-hidden="true"></i> Khóa đường viền';
    }

    if (rebuildBtn) {
      rebuildBtn.disabled = currentZoneBoundaryLocked;
      rebuildBtn.title = currentZoneBoundaryLocked
        ? 'Đường viền đang bị khóa — hãy mở khóa trước khi dựng lại'
        : 'Dựng lại đường viền từ các điểm đo trong lô';
    }
  }

  function renderManualBoundaryPreview() {
    if (!manualDrawLayer) return;
    manualDrawLayer.clearLayers();

    const countEl = document.getElementById('geo-draw-count');
    if (countEl) {
      countEl.textContent = `${manualBoundaryLatLngs.length} góc`;
    }

    if (manualBoundaryLatLngs.length >= 3) {
      L.polygon(manualBoundaryLatLngs, {
        color: '#157347',
        weight: 2.5,
        dashArray: '6, 4',
        fillColor: '#157347',
        fillOpacity: 0.16,
      }).addTo(manualDrawLayer);
    } else if (manualBoundaryLatLngs.length === 2) {
      L.polyline(manualBoundaryLatLngs, {
        color: '#157347',
        weight: 2.5,
        dashArray: '6, 4',
      }).addTo(manualDrawLayer);
    }

    manualBoundaryLatLngs.forEach((ll, idx) => {
      L.circleMarker(ll, {
        radius: 6,
        color: '#FFFFFF',
        weight: 2,
        fillColor: '#157347',
        fillOpacity: 1,
      })
        .bindTooltip(`Góc ${idx + 1}`, { direction: 'top', offset: [0, -6] })
        .addTo(manualDrawLayer);
    });
  }

  function addManualBoundaryVertex(lat, lon) {
    manualBoundaryLatLngs.push([lat, lon]);
    renderManualBoundaryPreview();
    setStatusMessage(
      `Đã chọn góc #${manualBoundaryLatLngs.length}. Chọn ít nhất 3 góc rồi bấm «Lưu đường viền».`,
      'ok'
    );
  }

  function setManualDrawUiActive(active) {
    isDrawingBoundary = active;
    const drawToolbar = document.getElementById('geo-draw-actions');
    const drawBtn = document.getElementById('btn-draw-boundary');
    const mapBox = document.getElementById('soil-leaflet-map');
    if (drawToolbar) {
      drawToolbar.style.display = active ? '' : 'none';
    }
    if (drawBtn) {
      drawBtn.innerHTML = active
        ? '<i class="fa-solid fa-pen-ruler" aria-hidden="true"></i> Đang vẽ đường viền…'
        : '<i class="fa-solid fa-pen-ruler" aria-hidden="true"></i> Vẽ đường viền bằng tay';
    }
    if (mapBox) {
      mapBox.style.cursor = active ? 'crosshair' : '';
    }
  }

  function toggleManualBoundaryMode() {
    if (isDrawingBoundary) {
      cancelManualBoundaryMode();
      return;
    }
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage(
        'Hãy chọn một lô cụ thể (hoặc bấm Tạo lô mới) trước khi vẽ đường viền.',
        'warn'
      );
      return;
    }
    initSoilMap();
    manualBoundaryLatLngs = [];
    setManualDrawUiActive(true);
    renderManualBoundaryPreview();
    setStatusMessage(
      'Chạm lần lượt các góc khu vườn trên ảnh (ít nhất 3 góc), sau đó bấm «Lưu đường viền».',
      'warn'
    );
  }

  function undoManualBoundaryVertex() {
    if (!isDrawingBoundary || manualBoundaryLatLngs.length === 0) return;
    manualBoundaryLatLngs.pop();
    renderManualBoundaryPreview();
    setStatusMessage(
      `Đã lùi 1 góc (còn ${manualBoundaryLatLngs.length} góc).`,
      'warn'
    );
  }

  function cancelManualBoundaryMode(silent = false) {
    manualBoundaryLatLngs = [];
    setManualDrawUiActive(false);
    if (manualDrawLayer) {
      manualDrawLayer.clearLayers();
    }
    const countEl = document.getElementById('geo-draw-count');
    if (countEl) countEl.textContent = '0 góc';
    if (!silent) {
      setStatusMessage('Đã hủy vẽ đường viền.', '');
    }
  }

  async function saveManualBoundaryAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage('Hãy chọn một lô trước khi lưu đường viền.', 'warn');
      return;
    }
    if (manualBoundaryLatLngs.length < 3) {
      setStatusMessage(
        `Cần chọn ít nhất 3 góc để lưu đường viền (hiện có ${manualBoundaryLatLngs.length} góc).`,
        'warn'
      );
      return;
    }
    try {
      const res = await SD.authFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          coordinates: manualBoundaryLatLngs.map(([lat, lon]) => [lon, lat]),
          boundary_locked: true,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      cancelManualBoundaryMode(true);
      setStatusMessage(
        `Đã lưu đường viền (${data.vertex_count} góc, khoảng ${formatAreaDisplay(
          data.area_m2
        )}) và tự động khóa lại.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    }
  }

  async function toggleBoundaryLockAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage('Hãy chọn một lô trước khi khóa hoặc mở khóa đường viền.', 'warn');
      return;
    }
    const nextLocked = !currentZoneBoundaryLocked;
    try {
      const res = await SD.authFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary/lock`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ boundary_locked: nextLocked }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      currentZoneBoundaryLocked = Boolean(data.boundary_locked);
      currentZoneBoundarySource = data.boundary_source || currentZoneBoundarySource;
      renderBoundaryControlsState(true);
      setStatusMessage(
        currentZoneBoundaryLocked
          ? 'Đã khóa đường viền lô (không bị thay đổi khi dựng lại).'
          : 'Đã mở khóa đường viền lô — có thể dựng lại tự động.',
        'ok'
      );
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    }
  }

  async function rebuildZoneBoundaryAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage(
        'Hãy chọn một lô hoặc vùng cụ thể (hoặc bấm Tạo lô mới) để dựng ranh giới diện tích.',
        'warn'
      );
      return;
    }
    if (currentZoneBoundaryLocked) {
      setStatusMessage(
        'Ranh giới khu đất đang bị khóa. Hãy bấm "Mở khóa ranh giới" trước khi dựng lại.',
        'warn'
      );
      return;
    }
    const mode = document.getElementById('geo-boundary-mode')?.value || 'convex_hull';
    try {
      const res = await SD.authFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary/rebuild`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const vertexCount = data.vertex_count ?? data.point_count ?? 0;
      setStatusMessage(
        `Đã dựng lại đường viền từ ${vertexCount} điểm (khoảng ${formatAreaDisplay(data.area_m2)}).`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    }
  }

  async function removeSingleMapPoint(recordId) {
    try {
      const res = await SD.authFetch(`/api/v1/map/points/${recordId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setStatusMessage(
        `Đã gỡ điểm #${recordId} (${data.cleared_count} bản ghi) khỏi bản đồ.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      setStatusMessage(`Lỗi gỡ điểm: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  async function clearManualPins() {
    if (
      !confirm(
        'Xóa toàn bộ các điểm đã chấm tay khỏi bản đồ? (Số đo đất vẫn được giữ nguyên)'
      )
    ) {
      return;
    }
    try {
      const res = await SD.authFetch(`/api/v1/map/points?source=pin_point${SD.deviceQuery('&')}`, {
        method: 'DELETE',
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setStatusMessage(
        `Đã xóa ${data.cleared_count} điểm chấm tay khỏi bản đồ.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      setStatusMessage(`Lỗi gỡ điểm đã chốt ghim: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  async function syncZoneBoundaryMeta(zoneIdRaw) {
    if (!zoneIdRaw) {
      currentZoneBoundaryLocked = false;
      currentZoneBoundarySource = 'auto';
      renderBoundaryControlsState(false);
      return;
    }
    try {
      const res = await SD.authFetch(`/api/v1/farms/zones/${encodeURIComponent(zoneIdRaw)}/map-summary`);
      if (!res.ok) return;
      const summary = await res.json();
      currentZoneBoundaryLocked = Boolean(summary.boundary_locked);
      currentZoneBoundarySource = summary.boundary_source || 'auto';
      renderBoundaryControlsState(true);
    } catch (_) {
      renderBoundaryControlsState(true);
    }
  }

  async function refreshSoilMap() {
    initSoilMap();
    if (!soilMap || !mapLayerGroup) return;

    const metricSelVal = document.getElementById('map-metric-select')?.value;
    if (metricSelVal && METRIC_META[metricSelVal]) {
      currentMetric = metricSelVal;
    }
    renderMetricLegend(currentMetric);

    const zoneIdRaw = document.getElementById('geo-zone-select')?.value || '';
    const params = new URLSearchParams({
      buffer_m: currentBufferM.toFixed(1),
      use_concave: String(currentUseConcave),
      exclude_outliers: String(currentExcludeOutliers),
      metric: currentMetric,
    });
    if (zoneIdRaw) {
      params.set('zone_id', zoneIdRaw);
    }

    try {
      const [surveyRes] = await Promise.all([
        SD.authFetch(`/api/v1/map/survey-area?${params.toString()}`),
        syncZoneBoundaryMeta(zoneIdRaw),
      ]);
      if (surveyRes.ok) {
        const surveyData = await surveyRes.json();
        renderSurveyAreaOnMap(surveyData);
      }
    } catch (err) {
      console.warn('Cảnh báo tải bản đồ vùng khảo sát:', err);
    }
  }

  function resetState() {
    if (isDrawingBoundary) {
      cancelManualBoundaryMode(true);
    }
    cachedZones = [];
    cachedSurveyPointsByBatchId = {};
    lastSurveyAreaData = null;
    lastAllBounds = [];
    pendingBounds = null;
    mapInitializedBounds = false;
    if (mapLayerGroup) mapLayerGroup.clearLayers();
    if (manualDrawLayer) manualDrawLayer.clearLayers();
    const sel = document.getElementById('geo-zone-select');
    if (sel) sel.innerHTML = '<option value="">Tất cả điểm đã đo</option>';
    renderBoundaryControlsState(false);
  }

  SD.onTabChange((tab) => {
    if (tab !== 'map') return;
    initSoilMap();
    renderMetricLegend(currentMetric);
    requestAnimationFrame(() => {
      setTimeout(() => {
        if (soilMap) {
          soilMap.invalidateSize();
          applyPendingBoundsIfVisible();
        }
      }, 60);
    });
  });

  document.addEventListener('DOMContentLoaded', () => {
    renderMetricLegend(currentMetric);
  });

  const api = {
    initSoilMap,
    refreshSoilMap,
    fitMapToAllPoints,
    loadZonesDropdown,
    selectSurveyMetric,
    onSurveyBufferChange,
    onSurveyConcaveToggle,
    toggleExcludeOutliers,
    unlocateBatchAction,
    rebuildZoneBoundaryAction,
    toggleBoundaryLockAction,
    toggleManualBoundaryMode,
    undoManualBoundaryVertex,
    saveManualBoundaryAction,
    cancelManualBoundaryMode,
    quickCreateZonePrompt,
    clearManualPins,
    removeSingleMapPoint,
    onZoneSelectionChange,
    resetState,
    getCachedZones: () => cachedZones,
    getLastSurveyArea: () => lastSurveyAreaData,
  };

  SD.map = api;
  SD.registerModule('map', api);

  window.refreshSoilMap = refreshSoilMap;
  window.fitMapToAllPoints = fitMapToAllPoints;
  window.selectSurveyMetric = selectSurveyMetric;
  window.onSurveyBufferChange = onSurveyBufferChange;
  window.onSurveyConcaveToggle = onSurveyConcaveToggle;
  window.toggleExcludeOutliers = toggleExcludeOutliers;
  window.unlocateBatchAction = unlocateBatchAction;
  window.onZoneSelectionChange = onZoneSelectionChange;
  window.rebuildZoneBoundaryAction = rebuildZoneBoundaryAction;
  window.toggleBoundaryLockAction = toggleBoundaryLockAction;
  window.toggleManualBoundaryMode = toggleManualBoundaryMode;
  window.undoManualBoundaryVertex = undoManualBoundaryVertex;
  window.saveManualBoundaryAction = saveManualBoundaryAction;
  window.cancelManualBoundaryMode = cancelManualBoundaryMode;
  window.quickCreateZonePrompt = quickCreateZonePrompt;
  window.clearManualPins = clearManualPins;
  window.removeSingleMapPoint = removeSingleMapPoint;
})();
