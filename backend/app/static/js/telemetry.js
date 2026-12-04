(function () {
  'use strict';

  const SD = window.SoilDashboard;
  let envChart = null;
  let chemChart = null;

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

  function renderHistoryTable(list) {
    const tbody = document.getElementById('logs-tbody');
    if (!tbody) return;
    if (!list || list.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="9" style="text-align:center; padding:24px; color:var(--ink-secondary);">Chưa có dữ liệu lịch sử đo đạc.</td></tr>';
      return;
    }

    tbody.innerHTML = list
      .slice(0, 10)
      .map((row) => {
        const rowDate = SD.parseDateUTC(row.created_at);
        const locDate = row.located_at ? SD.parseDateUTC(row.located_at) : null;
        const locHtml =
          row.latitude != null && row.longitude != null
            ? `<div class="log-loc-main">${SD.escapeHtml(row.location_label || 'Điểm đo')}: <span class="mono-code">${Number(
                row.latitude
              ).toFixed(5)}, ${Number(row.longitude).toFixed(5)}</span></div><div class="log-loc-sub">${
                locDate ? SD.escapeHtml(SD.formatTime(locDate)) : '--'
              }</div>`
            : '<span class="log-muted">Chưa định vị</span>';

        return `
          <tr>
            <td class="log-id">#${SD.escapeHtml(row.id)}</td>
            <td>${SD.escapeHtml(SD.formatTime(rowDate))}</td>
            <td>${locHtml}</td>
            <td class="num-col">${row.sample_count || 1}</td>
            <td class="num-col log-moisture">${Number(row.moisture).toFixed(1)}%</td>
            <td class="num-col">${Number(row.temperature).toFixed(1)}°C</td>
            <td class="num-col log-ph">${Number(row.ph).toFixed(1)}</td>
            <td class="num-col">${Math.round(row.ec)}</td>
            <td class="num-col">${Math.round(row.nitrogen || 0)} - ${Math.round(
              row.phosphorus || 0
            )} - ${Math.round(row.potassium || 0)}</td>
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

  const api = {
    fetchLatest,
    fetchHistoryAndRender,
    updateMetricStatus,
  };

  SD.telemetry = api;
  SD.registerModule('telemetry', api);
})();
