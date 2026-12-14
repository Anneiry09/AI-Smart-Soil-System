(function () {
  'use strict';

  const SD = window.SoilDashboard;

  const METRIC_META = {
    moisture: {
      label: 'Độ ẩm',
      unit: '%',
      decimals: 1,
      legend: {
        good: '40 – 75%',
        warn: '30 – 40% hoặc 75 – 85%',
        bad: '< 30% hoặc > 85%',
      },
      classify: (v) => {
        if (v < 30 || v > 85) return 'bad';
        if (v >= 40 && v <= 75) return 'good';
        return 'warn';
      },
    },
    ph: {
      label: 'pH',
      unit: '',
      decimals: 1,
      legend: {
        good: '5.5 – 7.2',
        warn: '5.0 – 5.5 hoặc 7.2 – 7.8',
        bad: '< 5.0 hoặc > 7.8',
      },
      classify: (v) => {
        if (v < 5.0 || v > 7.8) return 'bad';
        if (v >= 5.5 && v <= 7.2) return 'good';
        return 'warn';
      },
    },
    ec: {
      label: 'EC',
      unit: 'µS/cm',
      decimals: 0,
      legend: {
        good: '400 – 1500 µS/cm',
        warn: '200 – 400 hoặc 1500 – 2200',
        bad: '< 200 hoặc > 2200',
      },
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
      legend: {
        good: '>= 40 mg/kg',
        warn: '20 – 40 mg/kg',
        bad: '< 20 mg/kg',
      },
      classify: (v) => {
        if (v >= 40) return 'good';
        if (v >= 20) return 'warn';
        return 'bad';
      },
    },
    phosphorus: {
      label: 'Lân (P)',
      unit: 'mg/kg',
      decimals: 0,
      legend: {
        good: '>= 30 mg/kg',
        warn: '15 – 30 mg/kg',
        bad: '< 15 mg/kg',
      },
      classify: (v) => {
        if (v >= 30) return 'good';
        if (v >= 15) return 'warn';
        return 'bad';
      },
    },
    potassium: {
      label: 'Kali (K)',
      unit: 'mg/kg',
      decimals: 0,
      legend: {
        good: '>= 80 mg/kg',
        warn: '40 – 80 mg/kg',
        bad: '< 40 mg/kg',
      },
      classify: (v) => {
        if (v >= 80) return 'good';
        if (v >= 40) return 'warn';
        return 'bad';
      },
    },
    temperature: {
      label: 'Nhiệt độ',
      unit: '°C',
      decimals: 1,
      legend: {
        good: '18 – 32 °C',
        warn: '14 – 18 hoặc 32 – 36 °C',
        bad: '< 14 hoặc > 36 °C',
      },
      classify: (v) => {
        if (v < 14 || v > 36) return 'bad';
        if (v >= 18 && v <= 32) return 'good';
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
  let draggablePinMarker = null;
  let mapInitializedBounds = false;
  let pendingBounds = null;
  let cachedZones = [];
  let cachedUnpinnedMedians = [];
  let cachedUnlocatedBatches = [];
  let cachedSurveyPointsByBatchId = {};
  let lastSurveyAreaData = null;

  let currentMetric = 'moisture';
  let currentBufferM = 1.5;
  let currentUseConcave = false;
  let currentExcludeOutliers = false;

  let isPinSubmitting = false;
  let isDrawingBoundary = false;
  let manualBoundaryLatLngs = [];
  let manualDrawLayer = null;
  let currentZoneBoundaryLocked = false;
  let currentZoneBoundarySource = 'auto';

  // State cho modal xác nhận / chỉnh sửa / gắn GPS ghim
  let modalMap = null;
  let modalMarker = null;
  let modalAccuracyCircle = null;
  let modalState = null;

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
    if (src === 'gps_filtered') return 'GPS lọc cụm (App)';
    if (src === 'gps_web') return 'GPS lọc cụm (Web)';
    if (src === 'manual_pin') return 'Ghim thủ công';
    return src || 'Chưa xác định';
  }

  function formatHullTypeLabel(hullType) {
    if (hullType === 'concave') return 'Bao lõm';
    if (hullType === 'convex') return 'Bao lồi';
    if (hullType === 'line') return 'Dải tuyến';
    if (hullType === 'point') return 'Vùng 1 điểm';
    return 'Chưa có vùng';
  }

  function setPinInputs(lat, lon) {
    const latEl = document.getElementById('geo-lat-input');
    const lonEl = document.getElementById('geo-lon-input');
    if (latEl) latEl.value = Number(lat).toFixed(6);
    if (lonEl) lonEl.value = Number(lon).toFixed(6);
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

  function placeOrMoveDraggablePin(lat, lon, panMap = false, syncInputs = true) {
    initSoilMap();
    if (!soilMap) return;
    if (!draggablePinMarker) {
      const pinIcon = L.divIcon({
        className: 'custom-drag-pin',
        html: '<div style="width:22px;height:22px;border-radius:50%;background:#D97706;border:3px solid #FFFFFF;box-shadow:0 2px 10px rgba(19,34,28,0.45);cursor:grab;"></div>',
        iconSize: [22, 22],
        iconAnchor: [11, 11],
      });
      draggablePinMarker = L.marker([lat, lon], {
        draggable: true,
        icon: pinIcon,
        zIndexOffset: 1000,
      })
        .addTo(soilMap)
        .bindTooltip('Kéo ghim đến đúng vị trí cắm cảm biến', {
          direction: 'top',
          offset: [0, -10],
        });

      draggablePinMarker.on('dragend', () => {
        const pos = draggablePinMarker.getLatLng();
        setPinInputs(pos.lat, pos.lng);
        setStatusMessage(
          `Đã tinh chỉnh ghim: ${pos.lat.toFixed(6)}, ${pos.lng.toFixed(6)}. Bấm nút xác nhận để lưu.`,
          'warn'
        );
      });
    } else {
      draggablePinMarker.setLatLng([lat, lon]);
    }
    if (syncInputs) {
      setPinInputs(lat, lon);
    }
    if (panMap && isMapContainerVisible()) {
      soilMap.setView([lat, lon], Math.max(soilMap.getZoom(), 18));
    }
  }

  function syncDraggablePinFromInputs() {
    const lat = parseFloat(document.getElementById('geo-lat-input')?.value);
    const lon = parseFloat(document.getElementById('geo-lon-input')?.value);
    if (
      !Number.isNaN(lat) &&
      !Number.isNaN(lon) &&
      lat >= -90 &&
      lat <= 90 &&
      lon >= -180 &&
      lon <= 180
    ) {
      placeOrMoveDraggablePin(lat, lon, false, false);
    }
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
        return;
      }
      placeOrMoveDraggablePin(e.latlng.lat, e.latlng.lng, false);
      setStatusMessage(
        `Đã đặt ghim tại (${e.latlng.lat.toFixed(6)}, ${e.latlng.lng.toFixed(
          6
        )}). Kéo tinh chỉnh hoặc mở danh sách Chờ gắn vị trí để lưu.`,
        'warn'
      );
    });
  }

  function renderMetricLegend(metric) {
    const meta = METRIC_META[metric] || METRIC_META.moisture;
    const titleEl = document.getElementById('survey-legend-metric');
    const goodEl = document.getElementById('survey-legend-good');
    const warnEl = document.getElementById('survey-legend-warn');
    const badEl = document.getElementById('survey-legend-bad');
    if (titleEl) titleEl.textContent = meta.label;
    if (goodEl) goodEl.textContent = meta.legend.good;
    if (warnEl) warnEl.textContent = meta.legend.warn;
    if (badEl) badEl.textContent = meta.legend.bad;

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
    if (valEl) valEl.textContent = `${currentBufferM.toFixed(1)} m`;
    refreshSoilMap();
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
    const metrics = point.metrics || {};
    const batchId = point.batch_id;
    const rawTime = point.measured_at;
    const timeStr = rawTime ? SD.formatTime(SD.parseDateUTC(rawTime)) : '--';
    const srcLabel = formatCoordSourceLabel(point.coord_source);
    const accStr =
      point.coord_source === 'manual_pin'
        ? 'Ghim thủ công'
        : point.accuracy_m != null
          ? `±${Number(point.accuracy_m).toFixed(1)} m`
          : 'Không rõ';

    const profileTxt =
      point.ai_summary?.soil_profile_code ||
      point.ai_summary?.risk_level ||
      '';
    const aiHtml = point.ai_summary
      ? `<div class="map-popup-ai">AI: <b>${Math.round(
          point.ai_summary.health_score ?? 0
        )}/100</b>${profileTxt ? ` (${SD.escapeHtml(profileTxt)})` : ''}</div>`
      : '';

    const lowAccHtml = point.excluded_low_accuracy
      ? `<div class="map-popup-warn">Sai số GPS 15–25 m (không tính vào vùng khảo sát). Hãy bấm <b>Chỉnh vị trí</b> để kéo chỉnh thành ghim thủ công.</div>`
      : '';

    const outlierHtml = point.is_outlier
      ? `<div class="map-popup-warn">Điểm nằm cách xa cụm đo (> 25 m).</div>`
      : '';

    const envSub = point.environment_label
      ? `<small>Môi trường: ${SD.escapeHtml(point.environment_label)}</small><br/>`
      : '';

    return `
      <div class="map-popup">
        <strong>${SD.escapeHtml(point.point_label || `Lô #${batchId}`)}</strong> <span class="mono-code">(#${SD.escapeHtml(batchId)})</span><br/>
        ${envSub}
        <small>Nguồn: <b>${SD.escapeHtml(srcLabel)}</b> · Sai số: <b>${SD.escapeHtml(accStr)}</b></small><br/>
        <small>Tọa độ: ${Number(point.lat).toFixed(6)}, ${Number(point.lon).toFixed(6)}</small><br/>
        <small>Thời gian: ${SD.escapeHtml(timeStr)}</small>
        ${lowAccHtml}
        ${outlierHtml}
        <hr/>
        Ẩm: <b>${formatMetricValue('moisture', metrics.moisture)}</b> | Nhiệt: <b>${formatMetricValue('temperature', metrics.temperature)}</b><br/>
        pH: <b>${formatMetricValue('ph', metrics.ph)}</b> | EC: <b>${formatMetricValue('ec', metrics.ec)}</b><br/>
        N-P-K: <b>${Math.round(metrics.nitrogen || 0)} - ${Math.round(metrics.phosphorus || 0)} - ${Math.round(metrics.potassium || 0)} mg/kg</b>
        ${aiHtml}
        <div class="map-popup-actions">
          <button type="button" class="map-popup-edit" onclick="openEditBatchLocationModal(${batchId})">
            <i class="fa-solid fa-location-dot" aria-hidden="true"></i> Chỉnh vị trí
          </button>
          <button type="button" class="map-popup-remove" onclick="unlocateBatchAction(${batchId})">
            Gỡ vị trí
          </button>
        </div>
      </div>
    `;
  }

  function renderSurveyAreaOnMap(data) {
    if (!soilMap || !mapLayerGroup) return;
    mapLayerGroup.clearLayers();
    cachedSurveyPointsByBatchId = {};
    lastSurveyAreaData = data;

    const points = Array.isArray(data.points) ? data.points : [];
    points.forEach((pt) => {
      cachedSurveyPointsByBatchId[pt.batch_id] = pt;
    });

    const sampleCount = Number(data.sample_count || 0);
    const areaM2 = Number(data.area_m2 || 0);

    // Cập nhật nhãn Vùng đã khảo sát (diện tích m² + số mẫu N)
    const areaEl = document.getElementById('geo-area-info');
    if (areaEl) {
      areaEl.textContent =
        sampleCount > 0
          ? `${formatAreaDisplay(areaM2)} · ${sampleCount} mẫu (${formatHullTypeLabel(data.hull_type)})`
          : '0 m² · 0 mẫu';
    }
    const summaryBadge = document.getElementById('survey-area-summary-badge');
    if (summaryBadge) {
      summaryBadge.textContent =
        sampleCount > 0
          ? `Vùng đã khảo sát: ${formatAreaDisplay(areaM2)} · ${sampleCount} mẫu · Đệm ${Number(
              data.buffer_m || currentBufferM
            ).toFixed(1)} m`
          : 'Vùng đã khảo sát: Chưa có mẫu đủ chuẩn';
    }

    // Bật/tắt toggle Concave Hull khi sample_count >= 8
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
          ? 'Đủ mẫu để bật đa giác lõm ôm sát vườn.'
          : `Cần tối thiểu 8 mẫu đủ chuẩn (hiện có ${sampleCount}).`;
      }
    }

    // Banner cảnh báo điểm ngoại lai (> 25 m)
    const outlierBanner = document.getElementById('survey-outlier-banner');
    const outlierText = document.getElementById('survey-outlier-text');
    const outlierBtn = document.getElementById('btn-toggle-exclude-outliers');
    const outliers = Array.isArray(data.outlier_batch_ids) ? data.outlier_batch_ids : [];
    if (outlierBanner) {
      if (outliers.length > 0) {
        outlierBanner.style.display = 'flex';
        if (outlierText) {
          outlierText.textContent = `Phát hiện ${outliers.length} điểm nằm cách xa cụm đo (> 25 m).`;
        }
        if (outlierBtn) {
          outlierBtn.textContent = currentExcludeOutliers
            ? 'Đang loại ngoại lai (Bấm để hiện lại)'
            : 'Loại điểm ngoại lai';
        }
      } else {
        outlierBanner.style.display = 'none';
        if (currentExcludeOutliers) {
          currentExcludeOutliers = false;
        }
      }
    }

    const bounds = [];

    // 1. Vẽ các ô Voronoi (hỗ trợ tự động cả Polygon & MultiPolygon nhờ L.geoJSON)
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
      } catch (_) {
        // Bỏ qua nếu geometry rỗng
      }
    });

    // 2. Vẽ boundary (nét liền bo tròn — vùng phủ ước lượng sau nới biên)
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

    // 3. Vẽ raw_hull (nét đứt mảnh màu trắng)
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

    // 4. Vẽ các marker điểm đo gốc
    points.forEach((pt) => {
      if (pt.lat == null || pt.lon == null) return;
      const ll = [pt.lat, pt.lon];
      bounds.push(ll);

      const val = pt.metrics ? pt.metrics[currentMetric] : null;
      const isLowAcc = Boolean(pt.excluded_low_accuracy);
      const isOutlier = Boolean(pt.is_outlier);
      const fillColor = isLowAcc ? '#D97706' : getMetricColor(currentMetric, val);

      const marker = L.circleMarker(ll, {
        radius: isLowAcc ? 6 : 6.5,
        color: isOutlier ? '#DC2626' : '#FFFFFF',
        weight: isOutlier ? 2.5 : 2,
        opacity: isLowAcc ? 0.65 : 1,
        fillColor,
        fillOpacity: isLowAcc ? 0.45 : 0.95,
      }).addTo(mapLayerGroup);

      marker.bindPopup(buildPointPopupHtml(pt));
    });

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

  function renderUnlocatedStatusBadge(status) {
    if (status === 'DRAFT') {
      return '<span class="metric-badge badge-info-soft">Nháp chờ xác nhận</span>';
    }
    if (status === 'PENDING_GPS') {
      return '<span class="metric-badge badge-warning">Chờ GPS</span>';
    }
    return '<span class="metric-badge badge-neutral">Chưa có vị trí</span>';
  }

  function renderUnlocatedBatchesList(list) {
    const container = document.getElementById('unlocated-batches-list');
    const countEl = document.getElementById('unlocated-batches-count');
    if (countEl) {
      countEl.textContent = String(list.length);
    }
    if (!container) return;

    if (!list || list.length === 0) {
      container.innerHTML =
        '<div class="unlocated-empty">Tất cả lô đo đã hoàn tất đều đã được xác nhận vị trí.</div>';
      return;
    }

    container.innerHTML = list
      .map((b) => {
        const dt = SD.parseDateUTC(b.completed_at || b.created_at);
        const timeStr = dt ? SD.formatTime(dt) : '--';
        const envLabel = b.metrics?.environment_label || 'Đất thực địa';
        const metricLine = b.metrics
          ? `Ẩm ${Number(b.metrics.moisture).toFixed(1)}% · pH ${Number(b.metrics.ph).toFixed(
              1
            )} · EC ${Math.round(b.metrics.ec)}`
          : 'Đang đồng bộ chỉ số';
        const draftInfo =
          b.location_status === 'DRAFT' && b.accuracy_m != null
            ? `<div class="unlocated-meta">Nháp GPS: ±${Number(b.accuracy_m).toFixed(1)} m</div>`
            : '';
        const confirmDraftBtn =
          b.location_status === 'DRAFT' && b.lat != null && b.lon != null
            ? `<button type="button" class="btn btn-primary btn-sm" onclick="openUnlocatedBatchModal(${b.id}, 'confirm_draft')">
                <i class="fa-solid fa-check" aria-hidden="true"></i> Xác nhận ghim
              </button>`
            : '';

        return `
          <div class="unlocated-item">
            <div class="unlocated-item-head">
              <strong class="mono-code">Lô #${SD.escapeHtml(b.id)}</strong>
              ${renderUnlocatedStatusBadge(b.location_status)}
            </div>
            <div class="unlocated-meta">${SD.escapeHtml(envLabel)} · ${SD.escapeHtml(timeStr)}</div>
            <div class="unlocated-metrics">${SD.escapeHtml(metricLine)}</div>
            ${draftInfo}
            <div class="unlocated-item-actions">
              ${confirmDraftBtn}
              <button type="button" class="btn btn-secondary btn-sm" onclick="openUnlocatedBatchModal(${b.id}, 'manual_pin')">
                <i class="fa-solid fa-map-pin" aria-hidden="true"></i> Đặt ghim tay
              </button>
              <button type="button" class="btn btn-secondary btn-sm" onclick="openUnlocatedBatchModal(${b.id}, 'collect_gps')">
                <i class="fa-solid fa-satellite-dish" aria-hidden="true"></i> Gắn GPS cho mẫu này
              </button>
            </div>
          </div>
        `;
      })
      .join('');
  }

  async function loadUnlocatedBatches() {
    try {
      const res = await fetch('/api/v1/batches/unlocated?device_id=ESP32_SOIL_01&limit=50');
      if (!res.ok) return;
      const list = await res.json();
      cachedUnlocatedBatches = Array.isArray(list) ? list : [];
      renderUnlocatedBatchesList(cachedUnlocatedBatches);
    } catch (err) {
      console.warn('Cảnh báo tải danh sách Chờ gắn vị trí:', err);
    }
  }

  // =========================================================================
  // MODAL XÁC NHẬN / CHỈNH VỊ TRÍ / GẮN GPS CHO MẪU
  // =========================================================================

  function stopModalGpsCollector() {
    if (modalState && modalState.collectingGps && SD.gpsCollector && SD.gpsCollector.isRunning()) {
      SD.gpsCollector.stop();
    }
    if (modalState) {
      modalState.collectingGps = false;
    }
  }

  function updateModalUiFromState() {
    if (!modalState) return;
    const coordsEl = document.getElementById('confirm-pin-coords-text');
    const warnEl = document.getElementById('confirm-pin-accuracy-warn');
    const gpsBarEl = document.getElementById('confirm-pin-gps-bar');
    const gpsBarText = document.getElementById('confirm-pin-gps-text');
    const saveBtn = document.getElementById('btn-modal-confirm-pin');
    const errEl = document.getElementById('confirm-pin-error');

    if (errEl) errEl.textContent = modalState.errorMessage || '';

    const hasCoord = Number.isFinite(modalState.lat) && Number.isFinite(modalState.lon);
    const isManual = modalState.isManuallyAdjusted || modalState.mode === 'manual_pin';
    const acc = modalState.accuracy_m;

    if (coordsEl) {
      if (hasCoord) {
        const srcText = isManual
          ? 'Ghim thủ công (manual_pin)'
          : acc != null
            ? `GPS trình duyệt (±${Number(acc).toFixed(1)} m)`
            : 'GPS trình duyệt';
        coordsEl.textContent = `${modalState.lat.toFixed(6)}, ${modalState.lon.toFixed(6)} · ${srcText}`;
      } else {
        coordsEl.textContent = 'Chạm lên ảnh vệ tinh hoặc chờ tín hiệu GPS...';
      }
    }

    // Điểm bổ sung #4: Cảnh báo rõ khi 15 < accuracy_m <= 25 m
    if (warnEl) {
      if (!isManual && acc != null && acc > 15.0 && acc <= 25.0) {
        warnEl.style.display = 'flex';
        warnEl.innerHTML = `<i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i><span>Sai số GPS hiện tại là <strong>±${Number(
          acc
        ).toFixed(
          1
        )} m</strong> (15–25 m). Nếu xác nhận bằng GPS, điểm sẽ hiển thị mờ và không tham gia dựng vùng khảo sát. Khuyến nghị <strong>kéo ghim về đúng hố đo</strong> để lưu dạng Ghim thủ công (manual_pin).</span>`;
      } else if (!isManual && acc != null && acc > 25.0) {
        warnEl.style.display = 'flex';
        warnEl.innerHTML = `<i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i><span>Sai số định vị hiện tại là <strong>±${Number(
          acc
        ).toFixed(
          1
        )} m (&gt; 25 m)</strong> — không đạt chuẩn gắn GPS tự động. Hãy đợi thêm tín hiệu GNSS hoặc <strong>kéo ghim thủ công</strong> trên ảnh vệ tinh.</span>`;
      } else {
        warnEl.style.display = 'none';
      }
    }

    if (gpsBarEl) {
      gpsBarEl.style.display = modalState.collectingGps ? 'flex' : 'none';
      if (gpsBarText && modalState.collectingGps) {
        gpsBarText.textContent = modalState.gpsLiveText || 'Đang thu cụm GPS trình duyệt...';
      }
    }

    if (saveBtn) {
      const gpsInvalid = !isManual && (acc == null || acc > 25.0);
      saveBtn.disabled = modalState.saving || !hasCoord || gpsInvalid;
      if (isManual) {
        saveBtn.innerHTML =
          '<i class="fa-solid fa-map-pin" aria-hidden="true"></i> Lưu vị trí đã chỉnh';
      } else {
        saveBtn.innerHTML =
          '<i class="fa-solid fa-check" aria-hidden="true"></i> Xác nhận vị trí GPS';
      }
    }
  }

  function updateModalMapVisuals(pan = false) {
    if (!modalMap || !modalState) return;
    if (!Number.isFinite(modalState.lat) || !Number.isFinite(modalState.lon)) return;
    const ll = [modalState.lat, modalState.lon];

    if (!modalMarker) {
      const pinIcon = L.divIcon({
        className: 'custom-drag-pin',
        html: '<div style="width:24px;height:24px;border-radius:50%;background:#157347;border:3px solid #FFFFFF;box-shadow:0 2px 10px rgba(19,34,28,0.5);cursor:grab;"></div>',
        iconSize: [24, 24],
        iconAnchor: [12, 12],
      });
      modalMarker = L.marker(ll, { draggable: true, icon: pinIcon }).addTo(modalMap);
      modalMarker.on('dragend', () => {
        const pos = modalMarker.getLatLng();
        stopModalGpsCollector();
        modalState.lat = pos.lat;
        modalState.lon = pos.lng;
        modalState.isManuallyAdjusted = true;
        modalState.accuracy_m = null;
        modalState.errorMessage = '';
        updateModalMapVisuals(false);
        updateModalUiFromState();
      });
    } else {
      modalMarker.setLatLng(ll);
    }

    const showCircle =
      !modalState.isManuallyAdjusted &&
      modalState.mode !== 'manual_pin' &&
      modalState.accuracy_m != null &&
      modalState.accuracy_m > 0;

    if (showCircle) {
      const circleColor = modalState.accuracy_m > 15.0 ? '#D97706' : '#0284C7';
      if (!modalAccuracyCircle) {
        modalAccuracyCircle = L.circle(ll, {
          radius: modalState.accuracy_m,
          color: circleColor,
          weight: 1.5,
          fillColor: circleColor,
          fillOpacity: 0.16,
          interactive: false,
        }).addTo(modalMap);
      } else {
        modalAccuracyCircle.setLatLng(ll);
        modalAccuracyCircle.setRadius(modalState.accuracy_m);
        modalAccuracyCircle.setStyle({ color: circleColor, fillColor: circleColor });
      }
    } else if (modalAccuracyCircle) {
      modalMap.removeLayer(modalAccuracyCircle);
      modalAccuracyCircle = null;
    }

    if (pan) {
      modalMap.setView(ll, Math.max(modalMap.getZoom(), 19));
    }
  }

  function initModalMap(initialLat, initialLon, initialZoom) {
    if (typeof L === 'undefined') return;
    const container = document.getElementById('confirm-pin-leaflet-map');
    if (!container) return;

    if (!modalMap) {
      const sat = L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        {
          maxNativeZoom: 17,
          maxZoom: 22,
          attribution: '&copy; Esri World Imagery',
        }
      );
      modalMap = L.map('confirm-pin-leaflet-map', {
        center: [initialLat, initialLon],
        zoom: initialZoom,
        maxZoom: 22,
        layers: [sat],
      });
      modalMap.on('click', (e) => {
        if (!modalState) return;
        stopModalGpsCollector();
        modalState.lat = e.latlng.lat;
        modalState.lon = e.latlng.lng;
        modalState.isManuallyAdjusted = true;
        modalState.accuracy_m = null;
        modalState.errorMessage = '';
        updateModalMapVisuals(false);
        updateModalUiFromState();
      });
    } else {
      modalMap.setView([initialLat, initialLon], initialZoom);
    }
  }

  async function startModalGpsTagging() {
    if (!modalState || !SD.gpsCollector) return;
    const cap = await SD.gpsCollector.checkGpsCapability();
    if (!cap.canUseGps) {
      modalState.errorMessage =
        'Trình duyệt không hỗ trợ hoặc chưa cấp quyền GPS chính xác (cần HTTPS). Hãy chạm lên ảnh vệ tinh để đặt ghim thủ công.';
      modalState.mode = 'manual_pin';
      modalState.isManuallyAdjusted = true;
      updateModalUiFromState();
      return;
    }

    modalState.collectingGps = true;
    modalState.isManuallyAdjusted = false;
    modalState.gpsLiveText = 'Đang thu cụm GPS trình duyệt (giữ đứng yên tại hố đo)...';
    modalState.errorMessage = '';
    updateModalUiFromState();

    SD.gpsCollector.start({
      mode: 'MANUAL_TAG',
      onUpdate: (snap) => {
        if (!modalState || !modalState.collectingGps) return;
        const est = snap.estimate;
        if (!est) {
          modalState.gpsLiveText = `Đang chờ fix GNSS (${snap.rawCount} mẫu)...`;
          updateModalUiFromState();
          return;
        }
        modalState.lat = est.lat;
        modalState.lon = est.lon;
        modalState.accuracy_m = est.accuracy_m;
        const confTxt = est.lowConfidence ? ' · Tin cậy thấp' : '';
        modalState.gpsLiveText = `Đã thu ${est.totalSamples} mẫu · Sai số ±${est.accuracy_m.toFixed(
          1
        )} m${confTxt}`;
        updateModalMapVisuals(true);
        updateModalUiFromState();
      },
      onError: (errCode) => {
        if (!modalState) return;
        if (errCode === 'permission_denied') {
          modalState.collectingGps = false;
          modalState.errorMessage =
            'Trình duyệt từ chối quyền vị trí. Bạn có thể chạm lên ảnh vệ tinh để chấm tay.';
          updateModalUiFromState();
        }
      },
    });
  }

  function stopModalGpsAndKeep() {
    stopModalGpsCollector();
    updateModalUiFromState();
  }

  function openConfirmPinModal(batch, options = {}) {
    if (!batch) return;
    const modalEl = document.getElementById('confirm-pin-modal');
    if (!modalEl) return;

    stopModalGpsCollector();

    const batchId = batch.id ?? batch.batch_id;
    const mode = options.mode || (batch.lat != null && batch.lon != null ? 'confirm_draft' : 'manual_pin');

    let defaultLat = batch.lat != null ? Number(batch.lat) : null;
    let defaultLon = batch.lon != null ? Number(batch.lon) : null;
    let fallbackCenterLat = 10.8231;
    let fallbackCenterLon = 106.6297;
    if (soilMap) {
      const c = soilMap.getCenter();
      if (c) {
        fallbackCenterLat = c.lat;
        fallbackCenterLon = c.lng;
      }
    }

    const startLat = defaultLat != null ? defaultLat : fallbackCenterLat;
    const startLon = defaultLon != null ? defaultLon : fallbackCenterLon;
    const startZoom = defaultLat != null ? 19 : 17;

    modalState = {
      batchId,
      mode,
      lat: defaultLat != null ? defaultLat : mode === 'manual_pin' ? startLat : null,
      lon: defaultLon != null ? defaultLon : mode === 'manual_pin' ? startLon : null,
      accuracy_m:
        mode === 'manual_pin'
          ? null
          : batch.accuracy_m != null
            ? Number(batch.accuracy_m)
            : null,
      zone_id:
        batch.zone_id != null
          ? batch.zone_id
          : document.getElementById('geo-zone-select')?.value
            ? parseInt(document.getElementById('geo-zone-select').value, 10)
            : null,
      isManuallyAdjusted: mode === 'manual_pin',
      collectingGps: false,
      gpsLiveText: '',
      errorMessage: '',
      saving: false,
    };

    const titleEl = document.getElementById('confirm-pin-modal-title');
    if (titleEl) {
      if (mode === 'collect_gps') {
        titleEl.textContent = `Gắn GPS cho lô #${batchId}`;
      } else if (mode === 'manual_pin') {
        titleEl.textContent = `Chỉnh / Đặt ghim cho lô #${batchId}`;
      } else {
        titleEl.textContent = `Xác nhận vị trí lô #${batchId}`;
      }
    }

    const subEl = document.getElementById('confirm-pin-modal-sub');
    if (subEl) {
      const m = batch.metrics || null;
      const metricsTxt = m
        ? `Ẩm ${Number(m.moisture).toFixed(1)}% · Nhiệt ${Number(m.temperature).toFixed(
            1
          )}°C · pH ${Number(m.ph).toFixed(1)} · EC ${Math.round(m.ec)} µS/cm`
        : 'Kéo ghim trên ảnh vệ tinh nếu cần tinh chỉnh đúng hố đo.';
      subEl.textContent = metricsTxt;
    }

    const labelInput = document.getElementById('confirm-pin-label');
    if (labelInput) {
      labelInput.value = batch.point_label || batch.metrics?.point_label || '';
    }

    modalEl.removeAttribute('hidden');
    document.body.classList.add('modal-open');

    initModalMap(startLat, startLon, startZoom);
    if (modalMarker && (modalState.lat == null || modalState.lon == null)) {
      modalMap.removeLayer(modalMarker);
      modalMarker = null;
    }
    if (modalAccuracyCircle && modalState.accuracy_m == null) {
      modalMap.removeLayer(modalAccuracyCircle);
      modalAccuracyCircle = null;
    }

    requestAnimationFrame(() => {
      setTimeout(() => {
        if (modalMap) {
          modalMap.invalidateSize();
          if (modalState && modalState.lat != null && modalState.lon != null) {
            updateModalMapVisuals(true);
          } else {
            modalMap.setView([startLat, startLon], startZoom);
          }
        }
      }, 60);
    });

    updateModalUiFromState();

    if (mode === 'collect_gps') {
      startModalGpsTagging();
    }
  }

  function closeConfirmPinModal() {
    stopModalGpsCollector();
    const modalEl = document.getElementById('confirm-pin-modal');
    if (modalEl) {
      modalEl.setAttribute('hidden', '');
    }
    document.body.classList.remove('modal-open');
    modalState = null;
  }

  async function submitConfirmPinModal() {
    if (!modalState || modalState.saving) return;
    if (!Number.isFinite(modalState.lat) || !Number.isFinite(modalState.lon)) {
      modalState.errorMessage = 'Chưa có tọa độ hợp lệ. Hãy chạm lên ảnh vệ tinh để đặt ghim.';
      updateModalUiFromState();
      return;
    }

    stopModalGpsCollector();
    const isManual = modalState.isManuallyAdjusted || modalState.mode === 'manual_pin';
    if (!isManual && (modalState.accuracy_m == null || modalState.accuracy_m > 25.0)) {
      modalState.errorMessage =
        'Sai số GPS vượt 25 m — vui lòng kéo ghim thủ công về đúng vị trí để lưu.';
      updateModalUiFromState();
      return;
    }

    modalState.saving = true;
    modalState.errorMessage = '';
    updateModalUiFromState();

    try {
      const labelVal = (document.getElementById('confirm-pin-label')?.value || '').trim();
      const payload = {
        location_status: 'CONFIRMED',
        lat: Number(modalState.lat.toFixed(7)),
        lon: Number(modalState.lon.toFixed(7)),
        coord_source: isManual ? 'manual_pin' : 'gps_web',
        accuracy_m: isManual ? null : Number(modalState.accuracy_m),
      };
      if (modalState.zone_id != null) {
        payload.zone_id = modalState.zone_id;
      }
      if (labelVal) {
        payload.point_label = labelVal.slice(0, 60);
      }

      const res = await SD.adminFetch(
        `/api/v1/batches/${encodeURIComponent(modalState.batchId)}/location`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        }
      );
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }

      const savedBatchId = modalState.batchId;
      closeConfirmPinModal();
      setStatusMessage(
        `Đã xác nhận vị trí cho lô #${savedBatchId} (${
          isManual ? 'Ghim thủ công' : 'GPS Web'
        }).`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap(), loadUnlocatedBatches(), loadUnpinnedMedians()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      if (modalState) {
        modalState.saving = false;
        modalState.errorMessage = `Lỗi lưu vị trí: ${err.message}`;
        updateModalUiFromState();
      }
    }
  }

  function openUnlocatedBatchModal(batchId, mode) {
    const batch = cachedUnlocatedBatches.find((b) => Number(b.id) === Number(batchId));
    if (!batch) return;
    openConfirmPinModal(batch, { mode: mode || 'manual_pin' });
  }

  function openEditBatchLocationModal(batchId) {
    const pt = cachedSurveyPointsByBatchId[batchId];
    if (!pt) return;
    openConfirmPinModal(
      {
        id: pt.batch_id,
        lat: pt.lat,
        lon: pt.lon,
        accuracy_m: pt.accuracy_m,
        point_label: pt.point_label,
        metrics: pt.metrics,
      },
      { mode: 'manual_pin' }
    );
  }

  async function unlocateBatchAction(batchId) {
    if (!window.confirm(`Gỡ vị trí lô #${batchId} và đưa về danh sách Chờ gắn vị trí?`)) {
      return;
    }
    try {
      const res = await SD.adminFetch(`/api/v1/batches/${encodeURIComponent(batchId)}/location`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ location_status: 'UNLOCATED' }),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setStatusMessage(`Đã chuyển lô #${batchId} về danh sách Chờ gắn vị trí.`, 'ok');
      mapInitializedBounds = false;
      pendingBounds = null;
      await Promise.all([refreshSoilMap(), loadUnlocatedBatches(), loadUnpinnedMedians()]);
    } catch (err) {
      setStatusMessage(`Lỗi gỡ vị trí lô #${batchId}: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  // =========================================================================
  // TƯƠNG THÍCH CHỨC NĂNG CŨ: CHỐT ĐIỂM FIXED/PORTABLE & RANH GIỚI LÔ
  // =========================================================================

  function updatePinButtonAndHint() {
    const mode = document.getElementById('geo-deploy-mode')?.value || 'PORTABLE';
    const pickerWrap = document.getElementById('geo-record-picker-wrap');
    const sel = document.getElementById('geo-record-select');
    const hint = document.getElementById('geo-record-age-hint');
    const btn = document.getElementById('btn-confirm-pin');

    if (pickerWrap) {
      pickerWrap.style.display = mode === 'FIXED' ? 'none' : '';
    }

    if (mode === 'FIXED') {
      if (btn) btn.disabled = isPinSubmitting;
      return;
    }

    const selectedId = sel && sel.value ? parseInt(sel.value, 10) : null;
    const rec = cachedUnpinnedMedians.find((r) => r.id === selectedId) || null;

    if (!rec) {
      if (hint) {
        hint.className = 'geo-age-hint geo-age-empty';
        hint.textContent =
          'Chưa có lô Trung vị nào chưa chốt — hãy bấm "Đo 1 lô (10 mẫu)" ở thanh điều khiển phía trên để đo điểm mới.';
      }
      if (btn) btn.disabled = true;
      return;
    }

    if (btn) btn.disabled = isPinSubmitting;

    const recDate = SD.parseDateUTC(rec.created_at);
    const ageSec = recDate ? Math.max(0, (Date.now() - recDate.getTime()) / 1000) : 0;
    const relTxt = SD.getRelativeTimeString(ageSec);
    if (hint) {
      if (ageSec > 900) {
        hint.className = 'geo-age-hint geo-age-warn';
        hint.textContent = `Lưu ý: TV #${rec.id} được đo ${relTxt} (cũ hơn 15 phút) — kiểm tra lại để tránh gắn nhầm vị trí.`;
      } else {
        hint.className = 'geo-age-hint';
        hint.textContent = `Sẵn sàng chốt 1-1 cho TV #${rec.id} (${rec.sample_count || 1} mẫu • đo ${relTxt}).`;
      }
    }
  }

  function onUnpinnedRecordChange() {
    updatePinButtonAndHint();
  }

  async function loadUnpinnedMedians() {
    const sel = document.getElementById('geo-record-select');
    if (!sel) return;
    const prevVal = sel.value;
    try {
      const res = await fetch('/api/v1/telemetry/unpinned-medians?device_id=ESP32_SOIL_01&limit=20');
      if (!res.ok) return;
      const list = await res.json();
      cachedUnpinnedMedians = Array.isArray(list) ? list : [];

      if (cachedUnpinnedMedians.length === 0) {
        sel.innerHTML = '<option value="">(Không có bản ghi Trung vị chưa chốt)</option>';
      } else {
        sel.innerHTML = cachedUnpinnedMedians
          .map((r) => {
            const d = SD.parseDateUTC(r.created_at);
            const ageSec = d ? Math.max(0, (Date.now() - d.getTime()) / 1000) : 0;
            const env = r.environment_label ? `${r.environment_label} • ` : '';
            const qual = r.data_quality ? `[${r.data_quality}]` : '';
            const text = `TV #${r.id} • ${env}pH ${Number(r.ph).toFixed(1)} • Ẩm ${Number(
              r.moisture
            ).toFixed(0)}% ${qual} (${SD.getRelativeTimeString(ageSec)})`;
            return `<option value="${r.id}">${SD.escapeHtml(text)}</option>`;
          })
          .join('');
        if (prevVal && cachedUnpinnedMedians.some((r) => String(r.id) === String(prevVal))) {
          sel.value = prevVal;
        }
      }
      updatePinButtonAndHint();
    } catch (err) {
      console.warn('Cảnh báo tải bản ghi trung vị chưa chốt:', err);
    }
  }

  function onDeployModeChange() {
    const mode = document.getElementById('geo-deploy-mode')?.value || 'PORTABLE';
    const btn = document.getElementById('btn-confirm-pin');
    if (!btn) return;
    if (mode === 'FIXED') {
      btn.innerHTML =
        '<i class="fa-solid fa-tower-broadcast" aria-hidden="true"></i> Lưu vị trí cố định';
    } else {
      btn.innerHTML = '<i class="fa-solid fa-map-pin" aria-hidden="true"></i> Chốt điểm tại ghim';
    }
    updatePinButtonAndHint();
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
      const zRes = await fetch('/api/v1/farms/zones');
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
      const fRes = await fetch('/api/v1/farms/');
      if (fRes.ok) farms = await fRes.json();
      let farmId = farms.length > 0 ? farms[0].id : null;
      if (!farmId) {
        const createFarmRes = await SD.adminFetch('/api/v1/farms/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: 'Trang trại chính', location: 'Việt Nam' }),
        });
        if (!createFarmRes.ok) throw new Error('Không tạo được trang trại mặc định');
        const createdFarm = await createFarmRes.json();
        farmId = createdFarm.id;
      }
      const zRes = await SD.adminFetch(`/api/v1/farms/${farmId}/zones`, {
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

  function panToBrowserHint() {
    if (
      window.location.protocol !== 'https:' &&
      window.location.hostname !== 'localhost' &&
      window.location.hostname !== '127.0.0.1'
    ) {
      setStatusMessage(
        'Cần kết nối HTTPS để đọc vị trí trình duyệt. Hãy click trực tiếp lên ảnh vệ tinh.',
        'warn'
      );
      return;
    }
    if (!navigator.geolocation) {
      setStatusMessage('Trình duyệt không hỗ trợ định vị.', 'warn');
      return;
    }
    setStatusMessage('Đang dò vị trí sơ bộ để đưa bản đồ tới khu vực của bạn...', '');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        placeOrMoveDraggablePin(pos.coords.latitude, pos.coords.longitude, true);
        setStatusMessage(
          `Vị trí sơ bộ (±${Math.round(
            pos.coords.accuracy
          )}m). Hãy kéo ghim vàng về đúng vị trí thực tế trước khi xác nhận.`,
          'warn'
        );
      },
      (err) => {
        setStatusMessage(
          `Không lấy được vị trí trình duyệt (${SD.escapeHtml(
            err.message
          )}). Hãy click trực tiếp trên bản đồ.`,
          'warn'
        );
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
    );
  }

  async function confirmPinAction() {
    if (isPinSubmitting) return;
    const mode = document.getElementById('geo-deploy-mode')?.value || 'PORTABLE';
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    const zoneId = zoneIdRaw ? parseInt(zoneIdRaw, 10) : null;
    const lat = parseFloat(document.getElementById('geo-lat-input')?.value);
    const lon = parseFloat(document.getElementById('geo-lon-input')?.value);
    const labelInput = document.getElementById('geo-label-input');
    const label = labelInput && labelInput.value.trim() ? labelInput.value.trim() : null;
    const envLabelInput = document.getElementById('geo-env-label-input');
    const envLabel = envLabelInput && envLabelInput.value.trim() ? envLabelInput.value.trim() : null;
    const recSel = document.getElementById('geo-record-select');
    const selectedRecordId = recSel && recSel.value ? parseInt(recSel.value, 10) : null;
    const btn = document.getElementById('btn-confirm-pin');

    if (Number.isNaN(lat) || Number.isNaN(lon)) {
      setStatusMessage(
        'Vui lòng click lên bản đồ vệ tinh hoặc nhập Vĩ độ/Kinh độ trước khi xác nhận.',
        'err'
      );
      return;
    }

    if (mode === 'PORTABLE' && !selectedRecordId) {
      setStatusMessage(
        'Chưa có bản ghi Trung vị chưa chốt nào. Hãy bấm "Đo 1 lô (10 mẫu)" trước khi chốt điểm.',
        'warn'
      );
      return;
    }

    isPinSubmitting = true;
    if (btn) btn.disabled = true;
    setStatusMessage('Đang gửi yêu cầu lưu tọa độ...', '');
    try {
      if (mode === 'FIXED') {
        const res = await SD.adminFetch('/api/v1/farms/devices/ESP32_SOIL_01/location', {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            deployment_mode: 'FIXED',
            latitude: lat,
            longitude: lon,
            zone_id: zoneId,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        setStatusMessage(
          `Đã chuyển ESP32_SOIL_01 sang chế độ FIXED tại (${lat.toFixed(6)}, ${lon.toFixed(
            6
          )}).`,
          'ok'
        );
      } else {
        const pinPayload = {
          device_id: 'ESP32_SOIL_01',
          telemetry_record_id: selectedRecordId,
          zone_id: zoneId,
          latitude: lat,
          longitude: lon,
          gps_accuracy_m: null,
          point_label: label,
        };
        if (envLabel) {
          pinPayload.environment_label = envLabel;
        }
        const res = await SD.adminFetch('/api/v1/telemetry/pin-point', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(pinPayload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        setStatusMessage(
          `Đã chốt 1-1 cho TV #${data.id} (${data.sample_count} mẫu) tại (${lat.toFixed(
            6
          )}, ${lon.toFixed(6)}).`,
          'ok'
        );
        if (labelInput) labelInput.value = '';
        if (envLabelInput) envLabelInput.value = '';
      }
      const tasks = [refreshSoilMap(), loadUnlocatedBatches(), loadUnpinnedMedians()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    } finally {
      isPinSubmitting = false;
      updatePinButtonAndHint();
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
        lockBtn.innerHTML = '<i class="fa-solid fa-lock" aria-hidden="true"></i> Khóa ranh giới';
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

    const srcLabel = currentZoneBoundarySource === 'manual' ? 'Thủ công' : 'Tự động';
    if (statusBadge) {
      if (currentZoneBoundaryLocked) {
        statusBadge.className = 'metric-badge badge-warning';
        statusBadge.textContent = `${srcLabel} • Đã khóa`;
      } else {
        statusBadge.className = 'metric-badge badge-optimal';
        statusBadge.textContent = srcLabel;
      }
    }

    if (lockBtn) {
      lockBtn.disabled = false;
      lockBtn.innerHTML = currentZoneBoundaryLocked
        ? '<i class="fa-solid fa-lock-open" aria-hidden="true"></i> Mở khóa ranh giới'
        : '<i class="fa-solid fa-lock" aria-hidden="true"></i> Khóa ranh giới';
    }

    if (rebuildBtn) {
      rebuildBtn.disabled = currentZoneBoundaryLocked;
      rebuildBtn.title = currentZoneBoundaryLocked
        ? 'Ranh giới đang bị khóa — hãy mở khóa trước khi dựng lại'
        : 'Dựng lại ranh giới từ các điểm đo trong lô';
    }
  }

  function renderManualBoundaryPreview() {
    if (!manualDrawLayer) return;
    manualDrawLayer.clearLayers();

    const countEl = document.getElementById('geo-draw-count');
    if (countEl) {
      countEl.textContent = `${manualBoundaryLatLngs.length} đỉnh`;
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
        .bindTooltip(`Đỉnh ${idx + 1}`, { direction: 'top', offset: [0, -6] })
        .addTo(manualDrawLayer);
    });
  }

  function addManualBoundaryVertex(lat, lon) {
    manualBoundaryLatLngs.push([lat, lon]);
    renderManualBoundaryPreview();
    setStatusMessage(
      `Đã thêm đỉnh #${manualBoundaryLatLngs.length} (${lat.toFixed(6)}, ${lon.toFixed(
        6
      )}). Cần tối thiểu 3 đỉnh rồi bấm "Lưu đa giác".`,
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
        ? '<i class="fa-solid fa-pen-ruler" aria-hidden="true"></i> Đang vẽ ranh giới...'
        : '<i class="fa-solid fa-pen-ruler" aria-hidden="true"></i> Vẽ ranh giới thủ công';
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
        'Hãy chọn một lô hoặc vùng cụ thể (hoặc bấm Tạo lô mới) trước khi vẽ ranh giới thủ công.',
        'warn'
      );
      return;
    }
    initSoilMap();
    manualBoundaryLatLngs = [];
    setManualDrawUiActive(true);
    renderManualBoundaryPreview();
    setStatusMessage(
      'Chế độ vẽ ranh giới thủ công: click lần lượt các góc khu đất trên bản đồ (tối thiểu 3 đỉnh), sau đó bấm "Lưu đa giác".',
      'warn'
    );
  }

  function undoManualBoundaryVertex() {
    if (!isDrawingBoundary || manualBoundaryLatLngs.length === 0) return;
    manualBoundaryLatLngs.pop();
    renderManualBoundaryPreview();
    setStatusMessage(
      `Đã hoàn tác đỉnh cuối (còn ${manualBoundaryLatLngs.length} đỉnh).`,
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
    if (countEl) countEl.textContent = '0 đỉnh';
    if (!silent) {
      setStatusMessage('Đã hủy chế độ vẽ ranh giới thủ công.', '');
    }
  }

  async function saveManualBoundaryAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage('Vui lòng chọn lô trồng trước khi lưu đa giác ranh giới.', 'warn');
      return;
    }
    if (manualBoundaryLatLngs.length < 3) {
      setStatusMessage(
        `Cần tối thiểu 3 đỉnh để lưu đa giác (hiện có ${manualBoundaryLatLngs.length} đỉnh).`,
        'warn'
      );
      return;
    }
    try {
      const res = await SD.adminFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary`, {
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
        `Đã lưu ranh giới thủ công (${data.vertex_count} đỉnh, ${formatAreaDisplay(
          data.area_m2
        )}) và tự động khóa chống ghi đè.`,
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
      setStatusMessage('Hãy chọn một lô trồng trước khi khóa/mở khóa ranh giới.', 'warn');
      return;
    }
    const nextLocked = !currentZoneBoundaryLocked;
    try {
      const res = await SD.adminFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary/lock`, {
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
          ? 'Đã khóa ranh giới khu đất (chống ghi đè khi dựng lại tự động).'
          : 'Đã mở khóa ranh giới khu đất — có thể dựng lại tự động.',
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
      const res = await SD.adminFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary/rebuild`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const vertexCount = data.vertex_count ?? data.point_count ?? 0;
      setStatusMessage(
        `Đã dựng đa giác (${SD.escapeHtml(mode)}) từ ${vertexCount} điểm, diện tích ${formatAreaDisplay(
          data.area_m2
        )}.`,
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
      const res = await SD.adminFetch(`/api/v1/map/points/${recordId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setStatusMessage(
        `Đã gỡ điểm #${recordId} (${data.cleared_count} bản ghi) khỏi bản đồ.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap(), loadUnlocatedBatches(), loadUnpinnedMedians()];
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
        'Gỡ toàn bộ các điểm đã chốt ghim (pin_point) khỏi bản đồ? (Số đo cảm biến vẫn được giữ nguyên)'
      )
    ) {
      return;
    }
    try {
      const res = await SD.adminFetch('/api/v1/map/points?device_id=ESP32_SOIL_01&source=pin_point', {
        method: 'DELETE',
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setStatusMessage(
        `Đã gỡ toàn bộ điểm đã chốt ghim (${data.cleared_count} bản ghi).`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap(), loadUnlocatedBatches(), loadUnpinnedMedians()];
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
      const res = await fetch(`/api/v1/farms/zones/${encodeURIComponent(zoneIdRaw)}/map-summary`);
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
        fetch(`/api/v1/map/survey-area?${params.toString()}`),
        syncZoneBoundaryMeta(zoneIdRaw),
      ]);
      if (surveyRes.ok) {
        const surveyData = await surveyRes.json();
        renderSurveyAreaOnMap(surveyData);
      }
      await Promise.all([loadUnlocatedBatches(), loadUnpinnedMedians()]);
    } catch (err) {
      console.warn('Cảnh báo tải bản đồ vùng khảo sát:', err);
    }
  }

  SD.onTabChange((tab) => {
    if (tab !== 'map') return;
    initSoilMap();
    renderMetricLegend(currentMetric);
    loadUnlocatedBatches();
    loadUnpinnedMedians();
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
    const modalEl = document.getElementById('confirm-pin-modal');
    if (modalEl) {
      modalEl.addEventListener('click', (e) => {
        if (e.target === modalEl) {
          closeConfirmPinModal();
        }
      });
    }
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape' && modalState) {
        closeConfirmPinModal();
      }
    });
  });

  const api = {
    initSoilMap,
    refreshSoilMap,
    loadZonesDropdown,
    loadUnlocatedBatches,
    loadUnpinnedMedians,
    selectSurveyMetric,
    onSurveyBufferChange,
    onSurveyConcaveToggle,
    toggleExcludeOutliers,
    openConfirmPinModal,
    closeConfirmPinModal,
    submitConfirmPinModal,
    stopModalGpsAndKeep,
    openUnlocatedBatchModal,
    openEditBatchLocationModal,
    unlocateBatchAction,
    onUnpinnedRecordChange,
    confirmPinAction,
    panToBrowserHint,
    rebuildZoneBoundaryAction,
    toggleBoundaryLockAction,
    toggleManualBoundaryMode,
    undoManualBoundaryVertex,
    saveManualBoundaryAction,
    cancelManualBoundaryMode,
    quickCreateZonePrompt,
    clearManualPins,
    removeSingleMapPoint,
    onDeployModeChange,
    onZoneSelectionChange,
    syncDraggablePinFromInputs,
    getCachedZones: () => cachedZones,
    getLastSurveyArea: () => lastSurveyAreaData,
  };

  SD.map = api;
  SD.registerModule('map', api);

  window.refreshSoilMap = refreshSoilMap;
  window.selectSurveyMetric = selectSurveyMetric;
  window.onSurveyBufferChange = onSurveyBufferChange;
  window.onSurveyConcaveToggle = onSurveyConcaveToggle;
  window.toggleExcludeOutliers = toggleExcludeOutliers;
  window.openConfirmPinModal = openConfirmPinModal;
  window.closeConfirmPinModal = closeConfirmPinModal;
  window.submitConfirmPinModal = submitConfirmPinModal;
  window.stopModalGpsAndKeep = stopModalGpsAndKeep;
  window.openUnlocatedBatchModal = openUnlocatedBatchModal;
  window.openEditBatchLocationModal = openEditBatchLocationModal;
  window.unlocateBatchAction = unlocateBatchAction;
  window.onZoneSelectionChange = onZoneSelectionChange;
  window.onDeployModeChange = onDeployModeChange;
  window.onUnpinnedRecordChange = onUnpinnedRecordChange;
  window.syncDraggablePinFromInputs = syncDraggablePinFromInputs;
  window.confirmPinAction = confirmPinAction;
  window.panToBrowserHint = panToBrowserHint;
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
