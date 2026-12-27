(function () {
  'use strict';

  const SD = window.SoilDashboard;
  let envChart = null;
  let chemChart = null;
  let lastSeenMedianId = null;
  let wasMeasuring = false;
  let lastControlIsOnline = null;

  const CHART_FONT = {
    family: 'Be Vietnam Pro, system-ui, sans-serif',
    size: 12,
  };

  function setText(id, value) {
    const el = document.getElementById(id);
    if (el) el.textContent = value;
  }

  function setMetricBadge(elId, text, className) {
    const el = document.getElementById(elId);
    if (el) {
      el.className = `metric-badge ${className}`;
      el.textContent = text;
    }
  }

  function getEffectiveMetric(row, key) {
    if (!row) return null;
    const cal =
      row.calibrated_data && typeof row.calibrated_data === 'object' ? row.calibrated_data : null;
    if (cal && cal[key] != null) return Number(cal[key]);
    return row[key] != null ? Number(row[key]) : null;
  }

  function formatPhDisplay(val) {
    if (val == null || Number.isNaN(Number(val))) return '--';
    return Number(val).toFixed(2).replace(/0$/, '');
  }

  function getActiveDeviceRecord() {
    const activeId = SD.getActiveDeviceId && SD.getActiveDeviceId();
    if (!activeId) return null;
    const summary = SD.getDeviceSummary && SD.getDeviceSummary();
    const devices = Array.isArray(summary && summary.devices) ? summary.devices : [];
    return devices.find((d) => d.device_id === activeId) || { device_id: activeId, name: activeId };
  }

  function clearCharts() {
    if (envChart) {
      envChart.data.labels = [];
      envChart.data.datasets.forEach((ds) => {
        ds.data = [];
      });
      envChart.update('none');
    }
    if (chemChart) {
      chemChart.data.labels = [];
      chemChart.data.datasets.forEach((ds) => {
        ds.data = [];
      });
      chemChart.update('none');
    }
  }

  function syncLiveStatus(ctrl) {
    const dot = document.getElementById('live-status-dot');
    const deviceEl = document.getElementById('live-status-device');
    const connEl = document.getElementById('live-status-conn');
    const activityEl = document.getElementById('live-status-activity');
    const progressWrap = document.getElementById('live-status-progress');
    const progressText = document.getElementById('live-status-progress-text');
    const progressFill = document.getElementById('live-status-progress-fill');

    const dev = getActiveDeviceRecord();
    if (!dev) {
      if (dot) dot.className = 'status-dot dot-red';
      if (deviceEl) deviceEl.textContent = 'Chưa chọn máy đo';
      if (connEl) {
        connEl.className = 'metric-badge badge-neutral';
        connEl.textContent = 'Chưa gắn máy';
      }
      if (activityEl) {
        activityEl.className = 'metric-badge badge-neutral';
        activityEl.textContent = 'Đang rảnh';
      }
      if (progressWrap) progressWrap.hidden = true;
      if (progressFill) progressFill.style.width = '0%';
      const headerPill = document.getElementById('device-pill');
      const headerDot = document.getElementById('pill-dot');
      const headerText = document.getElementById('pill-text');
      if (headerPill) headerPill.className = 'status-pill pill-offline';
      if (headerDot) headerDot.className = 'status-dot dot-red';
      if (headerText) headerText.textContent = 'Chưa gắn máy';
      return;
    }

    const label = dev.name ? `${dev.name} (${dev.device_id})` : dev.device_id;
    const isOnline =
      ctrl && typeof ctrl.is_online === 'boolean' ? ctrl.is_online : Boolean(dev.is_online);
    const isMeasuring =
      ctrl && typeof ctrl.is_measuring === 'boolean' ? ctrl.is_measuring : Boolean(dev.is_measuring);

    if (deviceEl) deviceEl.textContent = label;
    if (dot) dot.className = isOnline ? 'status-dot dot-green' : 'status-dot dot-red';
    if (connEl) {
      connEl.className = isOnline ? 'metric-badge badge-optimal' : 'metric-badge badge-danger';
      connEl.textContent = isOnline ? 'Trực tuyến' : 'Ngoại tuyến';
    }

    if (isMeasuring) {
      if (activityEl) {
        activityEl.className = 'metric-badge badge-warning';
        activityEl.textContent = 'Đang đo từ ứng dụng Mobile…';
      }
      const batchSize = (ctrl && (ctrl.target_sample_count || ctrl.batch_size)) || 10;
      const collected = (ctrl && ctrl.collected_in_batch) || 0;
      const pct = Math.min(100, Math.round((collected / Math.max(1, batchSize)) * 100));
      if (progressWrap) progressWrap.hidden = false;
      if (progressText) progressText.textContent = `${collected}/${batchSize} mẫu`;
      if (progressFill) progressFill.style.width = `${pct}%`;
    } else {
      if (activityEl) {
        activityEl.className = 'metric-badge badge-neutral';
        activityEl.textContent = 'Đang rảnh';
      }
      if (progressWrap) progressWrap.hidden = true;
      if (progressFill) progressFill.style.width = '0%';
    }
  }

  function renderDeviceControlState(ctrl) {
    if (!ctrl) return;
    const prevMeasuring = wasMeasuring;
    wasMeasuring = Boolean(ctrl.is_measuring);
    if (typeof ctrl.is_online === 'boolean') {
      lastControlIsOnline = ctrl.is_online;
    }

    if (typeof SD.setDeviceMeasuring === 'function') {
      SD.setDeviceMeasuring(wasMeasuring);
    }

    syncLiveStatus(ctrl);

    if (prevMeasuring && !wasMeasuring) {
      fetchLatest();
      if (SD.map && typeof SD.map.refreshSoilMap === 'function') {
        SD.map.refreshSoilMap();
      }
    }

    const pill = document.getElementById('device-pill');
    const dot = document.getElementById('pill-dot');
    const pillText = document.getElementById('pill-text');
    if (typeof ctrl.is_online === 'boolean') {
      if (ctrl.is_online) {
        if (pill) pill.className = 'status-pill pill-online';
        if (dot) dot.className = 'status-dot dot-green';
        if (pillText) pillText.textContent = 'Máy đo trực tuyến';
      } else if (
        SD.getActiveTab &&
        SD.getActiveTab() !== 'overview' &&
        SD.getActiveTab() !== 'analytics'
      ) {
        if (pill) pill.className = 'status-pill pill-offline';
        if (dot) dot.className = 'status-dot dot-red';
        if (pillText) pillText.textContent = 'Máy đo ngoại tuyến';
      }
    }
  }

  async function fetchDeviceControl() {
    try {
      const activeDeviceId = SD.getActiveDeviceId();
      if (!activeDeviceId) {
        wasMeasuring = false;
        if (typeof SD.setDeviceMeasuring === 'function') SD.setDeviceMeasuring(false);
        syncLiveStatus(null);
        return;
      }
      const res = await SD.authFetch(
        `/api/v1/farms/devices/${encodeURIComponent(activeDeviceId)}/control?heartbeat=false`
      );
      if (!res.ok) return;
      const ctrl = await res.json();
      renderDeviceControlState(ctrl);
    } catch (err) {
      console.warn('Cảnh báo đọc trạng thái máy đo:', err);
    }
  }

  function notifyIfNewMedian(medianId) {
    if (medianId == null) return;
    const numericId = Number(medianId);
    if (!Number.isFinite(numericId)) return;
    if (lastSeenMedianId === null) {
      lastSeenMedianId = numericId;
      return;
    }
    if (numericId > lastSeenMedianId) {
      lastSeenMedianId = numericId;
      if (SD.map && typeof SD.map.refreshSoilMap === 'function') {
        SD.map.refreshSoilMap();
      }
    }
  }

  function updateMetricStatus(m, t, ph, ec) {
    const isFault = t <= -30 || ec >= 19000 || ph >= 13.5 || (m === 100 && ph === 14);
    if (isFault) {
      setMetricBadge('badge-moisture', 'Lỗi tín hiệu', 'badge-danger');
      setMetricBadge('badge-temp', 'Cực trị (-40°C)', 'badge-danger');
      setMetricBadge('badge-ph', 'Cực trị (14.0)', 'badge-danger');
      setMetricBadge('badge-ec', 'Chạm trần Max', 'badge-danger');
      setMetricBadge('badge-n', 'Chưa cắm tải', 'badge-neutral');
      setMetricBadge('badge-p', 'Chưa cắm tải', 'badge-neutral');
      setMetricBadge('badge-k', 'Chưa cắm tải', 'badge-neutral');
      return;
    }

    if (m < 40) setMetricBadge('badge-moisture', 'Đất khô', 'badge-danger');
    else if (m <= 75) setMetricBadge('badge-moisture', 'Lý tưởng', 'badge-optimal');
    else setMetricBadge('badge-moisture', 'Ẩm cao', 'badge-warning');

    if (t < 18) setMetricBadge('badge-temp', 'Hơi lạnh', 'badge-warning');
    else if (t <= 32) setMetricBadge('badge-temp', 'Tối ưu', 'badge-optimal');
    else setMetricBadge('badge-temp', 'Nóng rễ', 'badge-danger');

    if (ph < 5.5) setMetricBadge('badge-ph', 'Đất chua', 'badge-danger');
    else if (ph <= 7.0) setMetricBadge('badge-ph', 'Lý tưởng', 'badge-optimal');
    else setMetricBadge('badge-ph', 'Đất kiềm', 'badge-warning');

    if (ec === 0 && m === 0) setMetricBadge('badge-ec', 'Ngoài không khí', 'badge-neutral');
    else if (ec < 400) setMetricBadge('badge-ec', 'Nghèo khoáng', 'badge-warning');
    else if (ec <= 1600) setMetricBadge('badge-ec', 'Độ phì tốt', 'badge-optimal');
    else setMetricBadge('badge-ec', 'Quá mặn', 'badge-danger');

    setMetricBadge('badge-n', 'Khả dụng', 'badge-optimal');
    setMetricBadge('badge-p', 'Khả dụng', 'badge-optimal');
    setMetricBadge('badge-k', 'Khả dụng', 'badge-optimal');
  }

  function renderNoDataState() {
    lastSeenMedianId = 0;
    const pill = document.getElementById('device-pill');
    const dot = document.getElementById('pill-dot');
    const text = document.getElementById('pill-text');
    const banner = document.getElementById('offline-banner');
    const errorBox = document.getElementById('ai-error-box');
    const diagBody = document.getElementById('ai-diag-body');
    const actionSection = document.getElementById('ai-action-crops-section');
    const deepAnalysis = document.getElementById('ai-deep-analysis');
    const riskTag = document.getElementById('ai-risk-tag');
    const weatherBadge = document.getElementById('ai-weather-badge');
    const hasOwnedDevice = Boolean(SD.getActiveDeviceId && SD.getActiveDeviceId());

    if (pill) pill.className = 'status-pill pill-offline';
    if (dot) dot.className = 'status-dot dot-red';
    if (text) text.textContent = hasOwnedDevice ? 'Chờ số đo đầu tiên' : 'Chưa gắn máy';
    if (banner) banner.classList.remove('show');
    if (errorBox) errorBox.style.display = 'none';
    if (diagBody) diagBody.style.display = '';
    if (actionSection) actionSection.style.display = '';
    if (deepAnalysis) deepAnalysis.style.display = '';
    if (weatherBadge) weatherBadge.style.display = 'none';
    if (riskTag) {
      riskTag.className = 'ai-risk-tag risk-low';
      riskTag.textContent = 'Chờ số đo';
    }

    setText('meta-record-id', '#---');
    setText('meta-time-text', '--:--:--');
    setText('meta-relative-time', 'Chờ máy đo gửi số liệu');
    setText('ai-score-num', '--');
    setText('ai-score-label', 'Sức khỏe');
    const scoreArc = document.getElementById('ai-score-arc');
    if (scoreArc) {
      scoreArc.style.strokeDashoffset = '';
      scoreArc.style.stroke = '';
    }
    setText('ai-overall-title', 'Chưa có số đo đất');
    setText(
      'ai-overall-summary',
      'Sử dụng ứng dụng Mobile để đo đất và định vị GPS ngoài vườn. Kết quả sẽ tự động hiển thị tại đây.'
    );
    setText('ai-meta-text', 'Hệ thống sẵn sàng tiếp nhận số đo');

    ['val-moisture', 'val-temperature', 'val-ph', 'val-ec', 'val-n', 'val-p', 'val-k'].forEach(
      (id) => setText(id, '--')
    );
    [
      'badge-moisture',
      'badge-temp',
      'badge-ph',
      'badge-ec',
      'badge-n',
      'badge-p',
      'badge-k',
    ].forEach((id) => setMetricBadge(id, 'Chờ đo', 'badge-neutral'));

    const anomalyPill = document.getElementById('ai-anomaly-pill');
    if (anomalyPill) anomalyPill.style.display = 'none';

    const planSteps = document.getElementById('ai-plan-steps');
    if (planSteps) planSteps.innerHTML = '';
    const planProgress = document.getElementById('ai-plan-progress');
    if (planProgress) planProgress.style.display = 'none';
    const cropList = document.getElementById('ai-crop-list');
    if (cropList) cropList.innerHTML = '';
    const prereqAlert = document.getElementById('ai-prereq-alert');
    if (prereqAlert) prereqAlert.style.display = 'none';
    const pillarsGrid = document.getElementById('ai-pillars-grid');
    if (pillarsGrid) pillarsGrid.innerHTML = '';
    const shapList = document.getElementById('ai-shap-list');
    if (shapList) shapList.innerHTML = '';

    const stageCard = document.getElementById('ai-stage-analysis-card');
    if (stageCard) stageCard.hidden = true;
    const compareSection = document.getElementById('ai-compare-section');
    if (compareSection) {
      compareSection.hidden = true;
      compareSection.innerHTML = '';
    }
    const geminiPlaceholder = document.getElementById('ai-gemini-placeholder');
    if (geminiPlaceholder) geminiPlaceholder.hidden = true;
    const providerBar = document.getElementById('ai-provider-switcher');
    if (providerBar) providerBar.hidden = true;

    if (SD.ai && typeof SD.ai.clearDiagnosticView === 'function') {
      SD.ai.clearDiagnosticView();
    } else if (SD.ai && typeof SD.ai.renderSoilProfile === 'function') {
      SD.ai.renderSoilProfile(null);
    }
  }

  function resetState() {
    lastSeenMedianId = null;
    wasMeasuring = false;
    lastControlIsOnline = null;
    if (typeof SD.setDeviceMeasuring === 'function') {
      SD.setDeviceMeasuring(false);
    }
    syncLiveStatus(null);
    renderNoDataState();
    renderHistoryTable([]);
    renderRawHistoryTable([]);
    clearCharts();
  }

  async function fetchLatest() {
    try {
      const res = await SD.authFetch(`/api/v1/telemetry/latest${SD.deviceQuery('?')}`);
      const json = await res.json();

      if (!res.ok || json.status === 'NO_DATA') {
        renderNoDataState();
        return;
      }

      const data = json.data || json;
      const displayMoisture = getEffectiveMetric(data, 'moisture');
      const displayTemp = getEffectiveMetric(data, 'temperature');
      const displayPh = getEffectiveMetric(data, 'ph');
      const displayEc = getEffectiveMetric(data, 'ec');
      const hasOwnedDevice = Boolean(SD.getActiveDeviceId && SD.getActiveDeviceId());

      const recordDate = SD.parseDateUTC(data.created_at);
      const now = new Date();
      const diffSeconds = recordDate
        ? Math.abs((now.getTime() - recordDate.getTime()) / 1000)
        : 999;
      const isOnline =
        hasOwnedDevice &&
        (lastControlIsOnline !== null ? lastControlIsOnline : diffSeconds < 60);

      const pill = document.getElementById('device-pill');
      const dot = document.getElementById('pill-dot');
      const text = document.getElementById('pill-text');
      const banner = document.getElementById('offline-banner');
      const detail = document.getElementById('offline-detail');

      if (!hasOwnedDevice) {
        if (pill) pill.className = 'status-pill pill-offline';
        if (dot) dot.className = 'status-dot dot-red';
        if (text) text.textContent = 'Chưa gắn máy';
        if (banner) banner.classList.remove('show');
      } else if (isOnline) {
        if (pill) pill.className = 'status-pill pill-online';
        if (dot) dot.className = 'status-dot dot-green';
        if (text) text.textContent = 'Máy đo trực tuyến';
        if (banner) banner.classList.remove('show');
      } else {
        if (pill) pill.className = 'status-pill pill-offline';
        if (dot) dot.className = 'status-dot dot-red';
        if (text) text.textContent = 'Máy đo ngoại tuyến';
        if (banner) banner.classList.add('show');
        if (detail) {
          detail.innerHTML = `Máy đo đất chưa gửi số đo mới (lần cuối: <strong>${SD.escapeHtml(
            SD.getRelativeTimeString(diffSeconds)
          )}</strong>). Màn hình đang hiển thị lần đo gần nhất lúc <strong>${SD.escapeHtml(
            SD.formatTime(recordDate)
          )}</strong>.`;
        }
      }

      setText('meta-record-id', `#${data.id}`);
      setText('meta-time-text', SD.formatTime(recordDate));
      setText(
        'meta-relative-time',
        isOnline ? 'Đang cập nhật trực tuyến' : `Lần cuối: ${SD.getRelativeTimeString(diffSeconds)}`
      );

      setText('val-moisture', displayMoisture != null ? displayMoisture.toFixed(1) : '--');
      setText('val-temperature', displayTemp != null ? displayTemp.toFixed(1) : '--');
      setText('val-ph', formatPhDisplay(displayPh));
      setText('val-ec', displayEc != null ? String(Math.round(displayEc)) : '--');
      setText('val-n', data.nitrogen != null ? String(Math.round(data.nitrogen)) : '--');
      setText('val-p', data.phosphorus != null ? String(Math.round(data.phosphorus)) : '--');
      setText('val-k', data.potassium != null ? String(Math.round(data.potassium)) : '--');

      updateMetricStatus(displayMoisture, displayTemp, displayPh, displayEc);
      notifyIfNewMedian(data.id);

      if (SD.ai && typeof SD.ai.fetchAIDiagnostic === 'function') {
        await SD.ai.fetchAIDiagnostic(data.device_id);
      }
    } catch (err) {
      console.error('Lỗi tải dữ liệu telemetry:', err);
    }
  }

  function buildLightChartOptions(leftAxis, rightAxis) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      interaction: { mode: 'index', intersect: false },
      plugins: {
        legend: {
          labels: {
            color: '#13221C',
            font: CHART_FONT,
            usePointStyle: true,
            boxWidth: 8,
          },
        },
        tooltip: {
          backgroundColor: '#FFFFFF',
          titleColor: '#13221C',
          bodyColor: '#4E625A',
          borderColor: '#DCE5E0',
          borderWidth: 1,
          padding: 10,
          titleFont: { family: CHART_FONT.family, size: 12, weight: '700' },
          bodyFont: CHART_FONT,
        },
      },
      scales: {
        x: {
          ticks: {
            color: '#4E625A',
            maxTicksLimit: 6,
            font: { family: CHART_FONT.family, size: 11 },
          },
          grid: { color: '#E6ECE8' },
        },
        y: {
          type: 'linear',
          position: 'left',
          title: {
            display: true,
            text: leftAxis.title,
            color: leftAxis.color,
            font: { family: CHART_FONT.family, size: 11, weight: '600' },
          },
          ticks: { color: leftAxis.color, font: { family: CHART_FONT.family, size: 11 } },
          grid: { color: '#E6ECE8' },
          min: leftAxis.min,
          max: leftAxis.max,
        },
        y1: {
          type: 'linear',
          position: 'right',
          title: {
            display: true,
            text: rightAxis.title,
            color: rightAxis.color,
            font: { family: CHART_FONT.family, size: 11, weight: '600' },
          },
          ticks: { color: rightAxis.color, font: { family: CHART_FONT.family, size: 11 } },
          grid: { drawOnChartArea: false },
          min: rightAxis.min,
          max: rightAxis.max,
          suggestedMin: rightAxis.suggestedMin,
        },
      },
    };
  }

  function highlightRawRange(startId, endId) {
    const rawRows = document.querySelectorAll('#raw-logs-tbody tr[data-raw-id]');
    rawRows.forEach((tr) => {
      const id = Number(tr.getAttribute('data-raw-id'));
      const inRange =
        startId != null && endId != null && id >= Number(startId) && id <= Number(endId);
      tr.classList.toggle('raw-row-highlight', inRange);
    });
  }

  function formatQualityBadge(quality, isFieldSoil) {
    let html;
    if (quality === 'VALID') html = '<span class="metric-badge badge-optimal">Đạt chuẩn</span>';
    else if (quality === 'HARDWARE_ERROR')
      html = '<span class="metric-badge badge-danger">Lỗi cảm biến</span>';
    else if (quality === 'AIR_IDLE')
      html = '<span class="metric-badge badge-neutral">Ngoài không khí</span>';
    else if (quality === 'OUTLIER')
      html = '<span class="metric-badge badge-warning">Bất thường</span>';
    else html = '<span class="metric-badge badge-neutral">Đang đo</span>';

    if (isFieldSoil === false) {
      html += ' <span class="metric-badge badge-warning">Mẫu thử</span>';
    }
    return html;
  }

  function renderRawHistoryTable(list) {
    const tbody = document.getElementById('raw-logs-tbody');
    if (!tbody) return;
    if (!list || list.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="7" style="text-align:center; padding:24px; color:var(--ink-secondary);">Chưa có mẫu đo thô. Sử dụng ứng dụng Mobile để đo đất và định vị GPS ngoài vườn.</td></tr>';
      return;
    }

    tbody.innerHTML = list
      .slice(0, 20)
      .map((row) => {
        const rowDate = SD.parseDateUTC(row.created_at);
        const timeOnly = rowDate
          ? rowDate.toLocaleTimeString('vi-VN', { hour12: false })
          : '--:--:--';
        const envHtml = row.environment_label
          ? `<div class="env-tag-pill">${SD.escapeHtml(row.environment_label)}</div>`
          : '';
        const linkHtml = row.median_record_id
          ? `<span class="raw-range-pill">→ TV #${SD.escapeHtml(row.median_record_id)}</span>`
          : '<span class="log-muted">Đang gom...</span>';
        return `
          <tr data-raw-id="${SD.escapeHtml(row.id)}" data-median-id="${SD.escapeHtml(row.median_record_id || '')}">
            <td class="log-id mono-code">#${SD.escapeHtml(row.id)}</td>
            <td>${envHtml}<div class="tabular-nums log-loc-sub">${SD.escapeHtml(timeOnly)}</div></td>
            <td class="num-col"><span class="log-moisture">${Number(row.moisture).toFixed(1)}%</span> / ${Number(row.temperature).toFixed(1)}°C</td>
            <td class="num-col"><span class="log-ph">${Number(row.ph).toFixed(1)}</span> / ${Math.round(row.ec)}</td>
            <td class="num-col">${Math.round(row.nitrogen || 0)}-${Math.round(row.phosphorus || 0)}-${Math.round(row.potassium || 0)}</td>
            <td>${formatQualityBadge(row.data_quality, row.is_field_soil)} ${linkHtml}</td>
            <td>
              <button type="button" class="btn-row-delete" onclick="deleteRawRecord(${SD.escapeHtml(row.id)})" title="Xóa mẫu thô #${SD.escapeHtml(row.id)}">
                <i class="fa-solid fa-trash-can" aria-hidden="true"></i>
              </button>
            </td>
          </tr>
        `;
      })
      .join('');
  }

  async function fetchRawHistoryAndRender() {
    try {
      const res = await SD.authFetch(`/api/v1/telemetry/raw/history?limit=30${SD.deviceQuery('&')}`);
      if (!res.ok) return;
      const list = await res.json();
      renderRawHistoryTable(Array.isArray(list) ? list : []);
    } catch (err) {
      console.warn('Cảnh báo tải dữ liệu thô:', err);
    }
  }

  async function deleteRawRecord(rawId) {
    if (
      !window.confirm(`Xóa mẫu đo thô #${rawId}? (Các bản ghi Trung vị đã chốt vẫn được giữ nguyên)`)
    ) {
      return;
    }
    try {
      const res = await SD.authFetch(`/api/v1/telemetry/raw/${encodeURIComponent(rawId)}`, {
        method: 'DELETE',
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await Promise.all([fetchDeviceControl(), fetchRawHistoryAndRender()]);
    } catch (err) {
      console.error('Lỗi xóa mẫu thô:', err);
    }
  }

  async function deleteRawBulk(scope) {
    const msg =
      scope === 'all'
        ? 'Xóa TOÀN BỘ dữ liệu ở cột Thô? (Cột Trung vị đã tính vẫn được giữ nguyên)'
        : 'Xóa tất cả mẫu thô đang gom dở (chưa chốt trung vị)?';
    if (!window.confirm(msg)) return;
    try {
      const res = await SD.authFetch(
        `/api/v1/telemetry/raw?scope=${encodeURIComponent(scope)}${SD.deviceQuery('&')}`,
        { method: 'DELETE' }
      );
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      await Promise.all([fetchDeviceControl(), fetchRawHistoryAndRender()]);
    } catch (err) {
      console.error('Lỗi xóa hàng loạt mẫu thô:', err);
    }
  }

  function renderHistoryTable(list) {
    const tbody = document.getElementById('logs-tbody');
    if (!tbody) return;
    if (!list || list.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="6" style="text-align:center; padding:24px; color:var(--ink-secondary);">Chưa có bản ghi trung vị nào.</td></tr>';
      return;
    }

    tbody.innerHTML = list
      .slice(0, 12)
      .map((row) => {
        const rowDate = SD.parseDateUTC(row.created_at);
        const envHtml = row.environment_label
          ? `<div class="env-tag-pill">${SD.escapeHtml(row.environment_label)}</div>`
          : '';
        const rangePill =
          row.raw_start_id != null && row.raw_end_id != null
            ? `<span class="raw-range-pill mono-code">Từ #${SD.escapeHtml(row.raw_start_id)} → #${SD.escapeHtml(
                row.raw_end_id
              )} (${row.sample_count || 10} mẫu)</span>`
            : `<span class="metric-badge badge-neutral">${row.sample_count || 1} mẫu</span>`;
        const locHtml =
          row.latitude != null && row.longitude != null
            ? `<div class="log-loc-sub">${SD.escapeHtml(row.point_label || row.location_label || 'Đã gắn GPS')}</div>`
            : '';

        return `
          <tr class="median-row-interactive"
              onmouseenter="highlightRawRange(${row.raw_start_id ?? 'null'}, ${row.raw_end_id ?? 'null'})"
              onmouseleave="highlightRawRange(null, null)"
              onclick="highlightRawRange(${row.raw_start_id ?? 'null'}, ${row.raw_end_id ?? 'null'})">
            <td class="log-id mono-code">#${SD.escapeHtml(row.id)}</td>
            <td>${envHtml}<div>${rangePill} ${formatQualityBadge(row.data_quality, row.is_field_soil)}</div></td>
            <td><div>${SD.escapeHtml(SD.formatTime(rowDate))}</div>${locHtml}</td>
            <td class="num-col"><span class="log-moisture">${getEffectiveMetric(row, 'moisture').toFixed(1)}%</span> / ${getEffectiveMetric(row, 'temperature').toFixed(1)}°C</td>
            <td class="num-col"><span class="log-ph">${formatPhDisplay(getEffectiveMetric(row, 'ph'))}</span> / ${Math.round(getEffectiveMetric(row, 'ec'))}</td>
            <td class="num-col">${Math.round(row.nitrogen || 0)}-${Math.round(row.phosphorus || 0)}-${Math.round(row.potassium || 0)}</td>
          </tr>
        `;
      })
      .join('');
  }

  async function fetchHistoryAndRender() {
    try {
      const res = await SD.authFetch(`/api/v1/telemetry/history?limit=30${SD.deviceQuery('&')}`);
      if (!res.ok) return;
      const list = await res.json();
      if (!Array.isArray(list) || list.length === 0) {
        renderHistoryTable([]);
        clearCharts();
        return;
      }

      renderHistoryTable(list);
      notifyIfNewMedian(list[0]?.id);

      if (typeof Chart === 'undefined') return;

      const chron = [...list].reverse();
      const labels = chron.map((c) => {
        const d = SD.parseDateUTC(c.created_at);
        return d
          ? d.toLocaleTimeString('vi-VN', {
              hour12: false,
              hour: '2-digit',
              minute: '2-digit',
              second: '2-digit',
            })
          : '--:--';
      });

      const moistures = chron.map((c) => getEffectiveMetric(c, 'moisture'));
      const temps = chron.map((c) => getEffectiveMetric(c, 'temperature'));
      const phs = chron.map((c) => getEffectiveMetric(c, 'ph'));
      const ecs = chron.map((c) => getEffectiveMetric(c, 'ec'));

      const envCanvas = document.getElementById('chart-env');
      if (envCanvas) {
        if (!envChart) {
          envChart = new Chart(envCanvas.getContext('2d'), {
            type: 'line',
            data: {
              labels,
              datasets: [
                {
                  label: 'Độ ẩm đất (%)',
                  data: moistures,
                  borderColor: '#0284C7',
                  backgroundColor: 'rgba(2, 132, 199, 0.08)',
                  fill: true,
                  tension: 0.35,
                  borderWidth: 2.5,
                  pointRadius: 2.5,
                  yAxisID: 'y',
                },
                {
                  label: 'Nhiệt độ đất (°C)',
                  data: temps,
                  borderColor: '#EA580C',
                  backgroundColor: 'transparent',
                  tension: 0.35,
                  borderWidth: 2,
                  pointRadius: 2.5,
                  yAxisID: 'y1',
                },
              ],
            },
            options: buildLightChartOptions(
              { title: 'Độ ẩm (%)', color: '#0284C7', min: 0, max: 100 },
              { title: 'Nhiệt độ (°C)', color: '#EA580C', min: 0, max: 50 }
            ),
          });
        } else {
          envChart.data.labels = labels;
          envChart.data.datasets[0].data = moistures;
          envChart.data.datasets[1].data = temps;
          envChart.update('none');
        }
      }

      const chemCanvas = document.getElementById('chart-chem');
      if (chemCanvas) {
        if (!chemChart) {
          chemChart = new Chart(chemCanvas.getContext('2d'), {
            type: 'line',
            data: {
              labels,
              datasets: [
                {
                  label: 'Độ chua (pH)',
                  data: phs,
                  borderColor: '#157347',
                  backgroundColor: 'transparent',
                  tension: 0.35,
                  borderWidth: 2.5,
                  pointRadius: 2.5,
                  yAxisID: 'y',
                },
                {
                  label: 'Độ dẫn điện EC (µS/cm)',
                  data: ecs,
                  borderColor: '#7C3AED',
                  backgroundColor: 'rgba(124, 58, 237, 0.08)',
                  fill: true,
                  tension: 0.35,
                  borderWidth: 2,
                  pointRadius: 2.5,
                  yAxisID: 'y1',
                },
              ],
            },
            options: buildLightChartOptions(
              { title: 'Độ chua (pH)', color: '#157347', min: 0, max: 14 },
              { title: 'EC (µS/cm)', color: '#7C3AED', min: 0, suggestedMin: 0 }
            ),
          });
        } else {
          chemChart.data.labels = labels;
          chemChart.data.datasets[0].data = phs;
          chemChart.data.datasets[1].data = ecs;
          chemChart.update('none');
        }
      }
    } catch (err) {
      console.warn('Cảnh báo tải lịch sử telemetry:', err);
    }
  }

  SD.onTabChange((tab) => {
    if (tab === 'analytics') {
      requestAnimationFrame(() => {
        if (envChart) envChart.resize();
        if (chemChart) chemChart.resize();
      });
    }
  });

  const api = {
    fetchLatest,
    fetchHistoryAndRender,
    fetchRawHistoryAndRender,
    fetchDeviceControl,
    syncLiveStatus,
    deleteRawRecord,
    deleteRawBulk,
    highlightRawRange,
    updateMetricStatus,
    resetState,
  };

  SD.telemetry = api;
  SD.registerModule('telemetry', api);
  window.deleteRawRecord = deleteRawRecord;
  window.deleteRawBulk = deleteRawBulk;
  window.highlightRawRange = highlightRawRange;
})();
