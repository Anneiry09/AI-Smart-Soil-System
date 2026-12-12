(function () {
  'use strict';

  const SD = window.SoilDashboard;
  let envChart = null;
  let chemChart = null;
  let lastSeenMedianId = null;
  let lastControlMode = 'OFF';
  let wasMeasuring = false;
  let continuousLocationTimerId = null;
  let isContinuousLocationSyncing = false;

  const CONTINUOUS_GPS_SYNC_INTERVAL_MS = 25000;

  function getSelectedZoneId() {
    const zoneVal = document.getElementById('geo-zone-select')?.value;
    const zoneId = zoneVal ? parseInt(zoneVal, 10) : null;
    return Number.isInteger(zoneId) ? zoneId : null;
  }

  function captureBrowserLocation(timeoutMs = 5000) {
    const isSecureContext =
      window.location.protocol === 'https:' ||
      window.location.hostname === 'localhost' ||
      window.location.hostname === '127.0.0.1';

    if (!isSecureContext || !navigator.geolocation) {
      return Promise.resolve({
        ok: false,
        reason:
          'Cần HTTPS để trình duyệt tự định vị GPS — vẫn tiến hành đo, có thể ghim tay trên bản đồ sau.',
      });
    }

    return new Promise((resolve) => {
      let settled = false;
      let fallbackTimerId = null;

      const finish = (result) => {
        if (settled) return;
        settled = true;
        if (fallbackTimerId !== null) {
          clearTimeout(fallbackTimerId);
          fallbackTimerId = null;
        }
        resolve(result);
      };

      fallbackTimerId = window.setTimeout(() => {
        finish({
          ok: false,
          reason:
            'Hết thời gian chờ GPS trình duyệt — vẫn tiến hành đo, có thể ghim tay trên bản đồ sau.',
        });
      }, timeoutMs + 1000);

      try {
        navigator.geolocation.getCurrentPosition(
          (pos) => {
            const rawAcc = pos?.coords?.accuracy;
            const accuracy = Number.isFinite(rawAcc) && rawAcc >= 0 ? rawAcc : null;
            finish({
              ok: true,
              latitude: pos.coords.latitude,
              longitude: pos.coords.longitude,
              location_accuracy_m: accuracy,
              location_source: 'web_gps',
            });
          },
          (err) => {
            const code = err && typeof err.code === 'number' ? err.code : 0;
            let reason = 'Không lấy được vị trí GPS trình duyệt — vẫn tiến hành đo, có thể ghim tay sau.';
            if (code === 1) {
              reason = 'Trình duyệt từ chối quyền GPS — vẫn tiến hành đo, có thể ghim tay trên bản đồ sau.';
            } else if (code === 3) {
              reason = 'Hết thời gian chờ GPS trình duyệt — vẫn tiến hành đo, có thể ghim tay trên bản đồ sau.';
            }
            finish({ ok: false, reason });
          },
          {
            enableHighAccuracy: true,
            timeout: timeoutMs,
            maximumAge: 15000,
          }
        );
      } catch (_) {
        finish({
          ok: false,
          reason: 'Không lấy được vị trí GPS trình duyệt — vẫn tiến hành đo, có thể ghim tay sau.',
        });
      }
    });
  }

  function stopContinuousLocationSync() {
    if (continuousLocationTimerId !== null) {
      clearInterval(continuousLocationTimerId);
      continuousLocationTimerId = null;
    }
  }

  async function syncContinuousLocationOnce() {
    if (document.hidden || lastControlMode !== 'CONTINUOUS' || isContinuousLocationSyncing) {
      return;
    }
    isContinuousLocationSyncing = true;
    try {
      const loc = await captureBrowserLocation(5000);
      if (!loc.ok || document.hidden || lastControlMode !== 'CONTINUOUS') {
        return;
      }
      const envLabel = (document.getElementById('esp32-env-label')?.value || '').trim();
      const payload = {
        device_id: 'ESP32_SOIL_01',
        latitude: loc.latitude,
        longitude: loc.longitude,
        location_source: loc.location_source,
        attach_to_latest: false,
        one_shot: false,
      };
      if (loc.location_accuracy_m != null) {
        payload.location_accuracy_m = loc.location_accuracy_m;
      }
      if (envLabel) {
        payload.location_label = envLabel.slice(0, 100);
      }
      const zoneId = getSelectedZoneId();
      if (zoneId != null) {
        payload.zone_id = zoneId;
      }
      await SD.adminFetch('/api/v1/map/checkin', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
    } catch (err) {
      console.warn('Cảnh báo đồng bộ GPS liên tục:', err);
    } finally {
      isContinuousLocationSyncing = false;
    }
  }

  function startContinuousLocationSync() {
    stopContinuousLocationSync();
    if (document.hidden || lastControlMode !== 'CONTINUOUS') {
      return;
    }
    continuousLocationTimerId = window.setInterval(
      syncContinuousLocationOnce,
      CONTINUOUS_GPS_SYNC_INTERVAL_MS
    );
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

    if (pill) pill.className = 'status-pill pill-offline';
    if (dot) dot.className = 'status-dot dot-red';
    if (text) text.textContent = 'Ngoại tuyến (Chờ dữ liệu)';
    if (banner) banner.classList.remove('show');
    if (errorBox) errorBox.style.display = 'none';
    if (diagBody) diagBody.style.display = '';
    if (actionSection) actionSection.style.display = '';
    if (deepAnalysis) deepAnalysis.style.display = '';
    if (weatherBadge) weatherBadge.style.display = 'none';
    if (riskTag) {
      riskTag.className = 'ai-risk-tag risk-low';
      riskTag.textContent = 'Chờ dữ liệu';
    }

    setText('meta-relative-time', 'Chờ ESP32 gửi dữ liệu');
    setText('ai-overall-title', 'Chờ dữ liệu thực từ thiết bị ESP32');
    setText(
      'ai-overall-summary',
      'Cơ sở dữ liệu đang trống và sẵn sàng tiếp nhận dữ liệu đo thực tế từ mạch ESP32.'
    );
    setText('ai-meta-text', 'Hệ thống sẵn sàng tiếp nhận tín hiệu');

    const anomalyPill = document.getElementById('ai-anomaly-pill');
    if (anomalyPill) anomalyPill.style.display = 'none';

    if (SD.ai && typeof SD.ai.renderSoilProfile === 'function') {
      SD.ai.renderSoilProfile(null);
    }
  }

  async function fetchLatest() {
    try {
      const res = await fetch('/api/v1/telemetry/latest?device_id=ESP32_SOIL_01');
      const json = await res.json();

      if (!res.ok || json.status === 'NO_DATA') {
        renderNoDataState();
        return;
      }

      const data = json.data || json;
      const recordDate = SD.parseDateUTC(data.created_at);
      const now = new Date();
      const diffSeconds = recordDate ? Math.abs((now.getTime() - recordDate.getTime()) / 1000) : 999;
      const isOnline = diffSeconds < 60;

      const pill = document.getElementById('device-pill');
      const dot = document.getElementById('pill-dot');
      const text = document.getElementById('pill-text');
      const banner = document.getElementById('offline-banner');
      const detail = document.getElementById('offline-detail');

      if (isOnline) {
        if (pill) pill.className = 'status-pill pill-online';
        if (dot) dot.className = 'status-dot dot-green';
        if (text) text.textContent = 'Trực tuyến: ESP32';
        if (banner) banner.classList.remove('show');
      } else {
        if (pill) pill.className = 'status-pill pill-offline';
        if (dot) dot.className = 'status-dot dot-red';
        if (text) text.textContent = 'Ngoại tuyến (ESP32)';
        if (banner) banner.classList.add('show');
        if (detail) {
          detail.innerHTML = `ESP32 chưa gửi dữ liệu mới (lần gửi cuối: <strong>${SD.escapeHtml(
            SD.getRelativeTimeString(diffSeconds)
          )}</strong>). Bảng điều khiển đang hiển thị bản ghi lưu trữ <strong>#${SD.escapeHtml(
            data.id
          )}</strong> lúc <strong>${SD.escapeHtml(SD.formatTime(recordDate))}</strong>.`;
        }
      }

      setText('meta-record-id', `#${data.id}`);
      setText('meta-time-text', SD.formatTime(recordDate));
      setText(
        'meta-relative-time',
        isOnline ? 'Đang cập nhật trực tuyến' : `Lần cuối: ${SD.getRelativeTimeString(diffSeconds)}`
      );

      setText('val-moisture', data.moisture != null ? Number(data.moisture).toFixed(1) : '--');
      setText('val-temperature', data.temperature != null ? Number(data.temperature).toFixed(1) : '--');
      setText('val-ph', data.ph != null ? Number(data.ph).toFixed(1) : '--');
      setText('val-ec', data.ec != null ? String(Math.round(data.ec)) : '--');
      setText('val-n', data.nitrogen != null ? String(Math.round(data.nitrogen)) : '--');
      setText('val-p', data.phosphorus != null ? String(Math.round(data.phosphorus)) : '--');
      setText('val-k', data.potassium != null ? String(Math.round(data.potassium)) : '--');

      const coordsEl = document.getElementById('geo-latest-coords');
      const locTimeEl = document.getElementById('geo-latest-time');
      const sampleEl = document.getElementById('geo-sample-count');
      if (coordsEl) {
        if (data.latitude != null && data.longitude != null) {
          const lbl = data.location_label ? `${data.location_label} — ` : '';
          const acc =
            data.location_accuracy_m != null ? ` (±${Math.round(data.location_accuracy_m)}m)` : '';
          coordsEl.textContent = `${lbl}${Number(data.latitude).toFixed(6)}, ${Number(
            data.longitude
          ).toFixed(6)}${acc}`;
        } else {
          coordsEl.textContent = 'Chưa gắn tọa độ';
        }
      }
      if (locTimeEl) {
        locTimeEl.textContent = data.located_at
          ? SD.formatTime(SD.parseDateUTC(data.located_at))
          : SD.formatTime(recordDate);
      }
      if (sampleEl) {
        sampleEl.textContent = `${data.sample_count || 1} mẫu`;
      }

      updateMetricStatus(data.moisture, data.temperature, data.ph, data.ec);
      notifyIfNewMedian(data.id);

      if (SD.ai && typeof SD.ai.fetchAIDiagnostic === 'function') {
        await SD.ai.fetchAIDiagnostic();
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
          ticks: { color: '#4E625A', maxTicksLimit: 6, font: { family: CHART_FONT.family, size: 11 } },
          grid: { color: '#E6ECE8' },
        },
        y: {
          type: 'linear',
          position: 'left',
          title: { display: true, text: leftAxis.title, color: leftAxis.color, font: { family: CHART_FONT.family, size: 11, weight: '600' } },
          ticks: { color: leftAxis.color, font: { family: CHART_FONT.family, size: 11 } },
          grid: { color: '#E6ECE8' },
          min: leftAxis.min,
          max: leftAxis.max,
        },
        y1: {
          type: 'linear',
          position: 'right',
          title: { display: true, text: rightAxis.title, color: rightAxis.color, font: { family: CHART_FONT.family, size: 11, weight: '600' } },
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
      const inRange = startId != null && endId != null && id >= Number(startId) && id <= Number(endId);
      tr.classList.toggle('raw-row-highlight', inRange);
    });
  }

  function formatQualityBadge(quality, isFieldSoil) {
    let html;
    if (quality === 'VALID') html = '<span class="metric-badge badge-optimal">VALID</span>';
    else if (quality === 'HARDWARE_ERROR') html = '<span class="metric-badge badge-danger">LỖI RS485</span>';
    else if (quality === 'AIR_IDLE') html = '<span class="metric-badge badge-neutral">KHÔNG KHÍ</span>';
    else if (quality === 'OUTLIER') html = '<span class="metric-badge badge-warning">OUTLIER</span>';
    else html = `<span class="metric-badge badge-neutral">${SD.escapeHtml(quality || 'RAW')}</span>`;

    if (isFieldSoil === false) {
      html += ' <span class="metric-badge badge-warning">MẪU THỬ</span>';
    }
    return html;
  }

  const ENV_DEFAULT_LABELS = {
    field_production: 'Đất trồng thực tế',
    other_test: 'Mẫu thử nghiệm',
  };

  function onEsp32EnvTypeChange() {
    const sel = document.getElementById('esp32-env-type');
    const inp = document.getElementById('esp32-env-label');
    if (!sel || !inp) return;
    sel.dataset.userEdited = '1';
    const defLabel = ENV_DEFAULT_LABELS[sel.value] || '';
    const current = inp.value.trim();
    const isOldDefault = !current || Object.values(ENV_DEFAULT_LABELS).includes(current);
    if (isOldDefault) {
      inp.value = defLabel;
      inp.dataset.userEdited = '1';
    }
  }

  function renderRawHistoryTable(list) {
    const tbody = document.getElementById('raw-logs-tbody');
    if (!tbody) return;
    if (!list || list.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="7" style="text-align:center; padding:24px; color:var(--ink-secondary);">Chưa có mẫu đo thô. Hãy chọn môi trường rồi bấm "Đo 1 lô (10 mẫu)" hoặc "Bật đo liên tục".</td></tr>';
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
      const res = await fetch('/api/v1/telemetry/raw/history?device_id=ESP32_SOIL_01&limit=30');
      if (!res.ok) return;
      const list = await res.json();
      renderRawHistoryTable(Array.isArray(list) ? list : []);
    } catch (err) {
      console.warn('Cảnh báo tải dữ liệu thô:', err);
    }
  }

  function renderDeviceControlState(ctrl) {
    const badge = document.getElementById('esp32-ctrl-badge');
    const batchText = document.getElementById('esp32-batch-text');
    const batchFill = document.getElementById('esp32-batch-fill');
    const noteEl = document.getElementById('esp32-ctrl-note');
    if (!ctrl) return;

    const prevMeasuring = wasMeasuring;
    wasMeasuring = Boolean(ctrl.is_measuring);
    lastControlMode = ctrl.mode || 'OFF';
    if (lastControlMode !== 'CONTINUOUS') {
      stopContinuousLocationSync();
    }

    if (typeof SD.setDeviceMeasuring === 'function') {
      SD.setDeviceMeasuring(Boolean(ctrl.is_measuring));
    }

    if (prevMeasuring && !wasMeasuring) {
      fetchLatest();
    }

    const pill = document.getElementById('device-pill');
    const dot = document.getElementById('pill-dot');
    const pillText = document.getElementById('pill-text');
    if (typeof ctrl.is_online === 'boolean') {
      if (ctrl.is_online) {
        if (pill) pill.className = 'status-pill pill-online';
        if (dot) dot.className = 'status-dot dot-green';
        if (pillText) pillText.textContent = 'Trực tuyến: ESP32';
      } else if (SD.getActiveTab && SD.getActiveTab() !== 'overview' && SD.getActiveTab() !== 'analytics') {
        if (pill) pill.className = 'status-pill pill-offline';
        if (dot) dot.className = 'status-dot dot-red';
        if (pillText) pillText.textContent = 'Ngoại tuyến (ESP32)';
      }
    }

    const batchSize = ctrl.batch_size || 10;
    const collected = ctrl.collected_in_batch || 0;
    const pct = Math.min(100, Math.round((collected / batchSize) * 100));

    if (batchText) {
      batchText.textContent = `Tiến độ lô: ${collected}/${batchSize} mẫu (Lượt #${ctrl.control_epoch || 1})`;
    }
    if (batchFill) {
      batchFill.style.width = `${pct}%`;
    }
    const sampleSec = Math.max(1, Math.round((ctrl.sample_interval_ms || 5000) / 1000));
    const batchDurationSec = Math.max(sampleSec, (batchSize - 1) * sampleSec);

    if (badge) {
      if (ctrl.mode === 'SINGLE_BATCH') {
        badge.className = 'metric-badge badge-warning';
        badge.textContent = `Đang đo 1 lô (${collected}/${ctrl.target_sample_count || batchSize} mẫu)`;
      } else if (ctrl.mode === 'CONTINUOUS') {
        badge.className = 'metric-badge badge-optimal';
        badge.textContent = `Đang đo liên tục (${sampleSec}s/mẫu)`;
      } else if (ctrl.is_online) {
        badge.className = 'metric-badge badge-neutral';
        badge.textContent = 'ESP32 Online • Đang tạm dừng';
      } else {
        badge.className = 'metric-badge badge-danger';
        badge.textContent = 'ESP32 Ngoại tuyến • Đang tắt';
      }
    }
    const envSel = document.getElementById('esp32-env-type');
    const envInp = document.getElementById('esp32-env-label');
    if (envSel && document.activeElement !== envSel && !envSel.dataset.userEdited) {
      envSel.value = ctrl.is_field_soil === false ? 'other_test' : 'field_production';
    }
    if (envInp && document.activeElement !== envInp && ctrl.current_environment_label && !envInp.dataset.userEdited) {
      envInp.value = ctrl.current_environment_label;
    }

    if (noteEl) {
      if (ctrl.is_measuring) {
        noteEl.textContent =
          ctrl.mode === 'SINGLE_BATCH'
            ? `ESP32 đang gửi từng mẫu thô mỗi ${sampleSec} giây (${sampleSec}s/mẫu, ${batchSize} mẫu ≈ ${batchDurationSec} giây). Đủ lô sẽ tự tính trung vị, gắn GPS (nếu có) và tự ngắt.`
            : `ESP32 đang đo liên tục (${sampleSec}s/mẫu), cứ đủ ${batchSize} mẫu thô tự chốt 1 bản ghi trung vị và đồng bộ GPS định kỳ. Bấm Tắt ESP32 khi muốn đổi môi trường.`;
      } else {
        noteEl.textContent = ctrl.is_online
          ? 'ESP32 đang kết nối và chờ lệnh (poll mỗi 2 giây). Bấm "Đo 1 lô" (5s/mẫu, ~45 giây) hoặc "Bật đo liên tục" — tự lấy GPS khi bấm đo.'
          : 'ESP32 đang tạm dừng và chưa gửi nhịp poll gần đây. Kiểm tra nguồn / Wi-Fi mạch ESP32.';
      }
    }
  }

  async function fetchDeviceControl() {
    try {
      const res = await fetch('/api/v1/farms/devices/ESP32_SOIL_01/control?heartbeat=false');
      if (!res.ok) return;
      const ctrl = await res.json();
      renderDeviceControlState(ctrl);
    } catch (err) {
      console.warn('Cảnh báo đọc trạng thái điều khiển ESP32:', err);
    }
  }

  async function sendEsp32Control(action, targetSampleCount) {
    const noteEl = document.getElementById('esp32-ctrl-note');
    const envSel = document.getElementById('esp32-env-type');
    const envInp = document.getElementById('esp32-env-label');
    const isStartAction = action === 'start_batch' || action === 'start_continuous';

    if (action === 'stop') {
      lastControlMode = 'OFF';
      stopContinuousLocationSync();
    }

    if (noteEl) {
      noteEl.textContent = isStartAction
        ? 'Đang lấy vị trí GPS trình duyệt và gửi lệnh bật ESP32...'
        : 'Đang gửi lệnh điều khiển tới máy chủ...';
    }

    try {
      const body = { action };
      if (targetSampleCount != null) body.target_sample_count = targetSampleCount;
      if (envSel && envSel.value) {
        body.environment_type = envSel.value;
        body.is_field_soil = envSel.value === 'field_production';
      }
      if (envInp) {
        body.environment_label = envInp.value.trim();
      }

      let loc = null;
      if (isStartAction) {
        loc = await captureBrowserLocation(5000);
        const zoneId = getSelectedZoneId();
        if (zoneId != null) {
          body.zone_id = zoneId;
        }
        if (loc.ok) {
          body.latitude = loc.latitude;
          body.longitude = loc.longitude;
          if (loc.location_accuracy_m != null) {
            body.location_accuracy_m = loc.location_accuracy_m;
          }
          body.location_source = loc.location_source;
          body.location_label = body.environment_label
            ? body.environment_label.slice(0, 100)
            : null;
        }
      }

      const res = await SD.adminFetch('/api/v1/farms/devices/ESP32_SOIL_01/control', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const ctrl = await res.json();
      if (envSel) delete envSel.dataset.userEdited;
      if (envInp) delete envInp.dataset.userEdited;
      renderDeviceControlState(ctrl);

      if (action === 'start_continuous' && loc && loc.ok && ctrl.mode === 'CONTINUOUS') {
        startContinuousLocationSync();
      } else if (ctrl.mode !== 'CONTINUOUS') {
        stopContinuousLocationSync();
      }

      if (noteEl) {
        if (action === 'set_environment') {
          noteEl.textContent = `Đã gắn nhãn môi trường đo: "${ctrl.current_environment_label || ''}".`;
        } else if (isStartAction) {
          if (loc && loc.ok) {
            const accText =
              loc.location_accuracy_m != null ? ` (±${Math.round(loc.location_accuracy_m)}m)` : '';
            noteEl.textContent =
              action === 'start_batch'
                ? `Đã tự gắn GPS trình duyệt${accText} và bật đo 1 lô 10 mẫu (5s/mẫu, ~45 giây) — sẽ tự cập nhật lên bản đồ.`
                : `Đã tự gắn GPS trình duyệt${accText} và bật đo liên tục (5s/mẫu, đồng bộ GPS mỗi 25s).`;
          } else {
            const reason = (loc && loc.reason) || 'Không lấy được GPS trình duyệt.';
            noteEl.textContent =
              action === 'start_batch'
                ? `${reason} Đã bật đo 1 lô 10 mẫu (5s/mẫu, ~45 giây).`
                : `${reason} Đã bật đo liên tục (5s/mẫu).`;
          }
        }
      }
      await Promise.all([fetchRawHistoryAndRender(), fetchHistoryAndRender()]);
    } catch (err) {
      if (noteEl) noteEl.textContent = `Lỗi gửi lệnh điều khiển: ${err.message}`;
    }
  }

  async function deleteRawRecord(rawId) {
    if (!window.confirm(`Xóa mẫu đo thô #${rawId}? (Các bản ghi Trung vị đã chốt vẫn được giữ nguyên)`)) {
      return;
    }
    try {
      const res = await SD.adminFetch(`/api/v1/telemetry/raw/${encodeURIComponent(rawId)}`, {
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
      const res = await SD.adminFetch(
        `/api/v1/telemetry/raw?device_id=ESP32_SOIL_01&scope=${encodeURIComponent(scope)}`,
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
            <td class="num-col"><span class="log-moisture">${Number(row.moisture).toFixed(1)}%</span> / ${Number(row.temperature).toFixed(1)}°C</td>
            <td class="num-col"><span class="log-ph">${Number(row.ph).toFixed(1)}</span> / ${Math.round(row.ec)}</td>
            <td class="num-col">${Math.round(row.nitrogen || 0)}-${Math.round(row.phosphorus || 0)}-${Math.round(row.potassium || 0)}</td>
          </tr>
        `;
      })
      .join('');
  }

  async function fetchHistoryAndRender() {
    try {
      const res = await fetch('/api/v1/telemetry/history?limit=30&device_id=ESP32_SOIL_01');
      if (!res.ok) return;
      const list = await res.json();
      if (!Array.isArray(list) || list.length === 0) {
        renderHistoryTable([]);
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

      const moistures = chron.map((c) => c.moisture);
      const temps = chron.map((c) => c.temperature);
      const phs = chron.map((c) => c.ph);
      const ecs = chron.map((c) => c.ec);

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
              { title: 'Độ pH (0 - 14)', color: '#157347', min: 0, max: 14 },
              { title: 'EC (µS/cm)', color: '#7C3AED', suggestedMin: 0 }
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

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) {
      stopContinuousLocationSync();
    } else if (lastControlMode === 'CONTINUOUS') {
      startContinuousLocationSync();
    }
  });

  document.addEventListener('DOMContentLoaded', () => {
    const envInp = document.getElementById('esp32-env-label');
    if (envInp) {
      envInp.addEventListener('input', () => {
        envInp.dataset.userEdited = '1';
      });
    }
  });

  const api = {
    fetchLatest,
    fetchHistoryAndRender,
    fetchRawHistoryAndRender,
    fetchDeviceControl,
    sendEsp32Control,
    captureBrowserLocation,
    startContinuousLocationSync,
    stopContinuousLocationSync,
    deleteRawRecord,
    deleteRawBulk,
    onEsp32EnvTypeChange,
    highlightRawRange,
    updateMetricStatus,
  };

  SD.telemetry = api;
  SD.registerModule('telemetry', api);
  window.sendEsp32Control = sendEsp32Control;
  window.deleteRawRecord = deleteRawRecord;
  window.deleteRawBulk = deleteRawBulk;
  window.onEsp32EnvTypeChange = onEsp32EnvTypeChange;
  window.highlightRawRange = highlightRawRange;
})();
