(function () {
  'use strict';

  const SD = window.SoilDashboard;

  const SOIL_PROFILE_LEVELS = {
    DAT_CHUA_MAN: 'danger',
    DAT_NGHI_PHEN: 'danger',
    DAT_NHIEM_MAN: 'danger',
    DAT_CHUA_MANH: 'danger',
    DAT_KIEM_CAO: 'danger',
    DAT_BAC_MAU_CHUA: 'warn',
    DAT_CHUA_NHE: 'warn',
    DAT_HOI_KIEM: 'warn',
    DAT_BAC_MAU: 'warn',
    DAT_TRUNG_TINH_TOT: 'good',
    DAT_TRUNG_TINH_ON_DINH: 'good',
  };

  const SOIL_PROFILE_LEVEL_UI = {
    danger: { label: 'Rủi ro cao', badge: 'badge-nguyhiem' },
    warn: { label: 'Cần lưu ý', badge: 'badge-canhbao' },
    good: { label: 'Thuận lợi', badge: 'badge-tot' },
  };

  const PILLAR_ICONS = {
    physical: 'fa-temperature-half',
    chemical_ph: 'fa-flask',
    salinity_ec: 'fa-bolt',
    nutrition_npk: 'fa-seedling',
  };

  const SCORE_RING_CIRCUMFERENCE = 2 * Math.PI * 48;
  const completedActionSteps = new Set();
  let latestActionSteps = [];

  function formatAITime(rawTime) {
    if (!rawTime) return '--:--:--';
    const d = rawTime instanceof Date ? rawTime : new Date(rawTime);
    if (Number.isNaN(d.getTime())) return String(rawTime);
    return SD.formatTime(d);
  }

  function getStepKey(stepObj) {
    return `${stepObj.step || 0}::${stepObj.title || ''}`;
  }

  function updatePlanProgress(steps) {
    const chip = document.getElementById('ai-plan-progress');
    if (!chip) return;
    if (!steps || steps.length === 0) {
      chip.style.display = 'none';
      return;
    }
    const doneCount = steps.filter((s) => completedActionSteps.has(getStepKey(s))).length;
    chip.style.display = 'inline-flex';
    chip.textContent = `${doneCount}/${steps.length} hoàn thành`;
  }

  function toggleActionStep(stepKey) {
    if (completedActionSteps.has(stepKey)) completedActionSteps.delete(stepKey);
    else completedActionSteps.add(stepKey);
    renderActionPlan(latestActionSteps);
  }

  function renderActionPlan(steps) {
    latestActionSteps = Array.isArray(steps) ? steps : [];
    const container = document.getElementById('ai-plan-steps');
    if (!container) return;
    updatePlanProgress(latestActionSteps);

    if (latestActionSteps.length === 0) {
      container.innerHTML =
        '<div style="font-size:0.88rem; color:var(--ink-secondary);">Không có cảnh báo can thiệp đặc biệt.</div>';
      return;
    }

    container.replaceChildren();
    latestActionSteps.forEach((s) => {
      const key = getStepKey(s);
      const isDone = completedActionSteps.has(key);
      let badgeClass = 'badge-care';
      if (s.priority === 'KHAN_CAP') badgeClass = 'badge-urgent';
      else if (s.priority === 'THEO_DOI') badgeClass = 'badge-monitor';

      const card = document.createElement('div');
      card.className = `plan-step-card${isDone ? ' is-done' : ''}`;
      card.setAttribute('role', 'checkbox');
      card.setAttribute('aria-checked', String(isDone));
      card.tabIndex = 0;
      card.addEventListener('click', () => toggleActionStep(key));
      card.addEventListener('keydown', (e) => {
        if (e.key === 'Enter' || e.key === ' ') {
          e.preventDefault();
          toggleActionStep(key);
        }
      });

      card.innerHTML = `
        <div class="plan-step-number">${
          isDone ? '<i class="fa-solid fa-check" aria-hidden="true"></i>' : SD.escapeHtml(s.step)
        }</div>
        <div class="plan-step-content">
          <div class="plan-step-head">
            <span class="step-badge ${badgeClass}">${SD.escapeHtml(s.priority_vi)}</span>
            <span class="plan-step-title">${SD.escapeHtml(s.title)}</span>
          </div>
          <div class="plan-step-detail">${SD.escapeHtml(s.detail)}</div>
        </div>
        <span class="step-check-btn" title="${
          isDone ? 'Bỏ đánh dấu hoàn thành' : 'Đánh dấu đã hoàn thành'
        }">
          <i class="fa-solid fa-check" aria-hidden="true"></i>
        </span>
      `;
      container.appendChild(card);
    });
  }

  function renderSoilProfile(profile) {
    const card = document.getElementById('ai-profile-card');
    if (!card) return;
    const levelBadge = document.getElementById('ai-profile-level');
    const nameEl = document.getElementById('ai-profile-name');
    const matchEl = document.getElementById('ai-profile-match');
    const tagsEl = document.getElementById('ai-profile-tags');
    const warnBox = document.getElementById('ai-profile-warning');
    const warnList = document.getElementById('ai-profile-warning-list');

    if (!profile?.profile_name) {
      card.className = 'surface-card ai-profile-card profile-empty';
      if (levelBadge) levelBadge.style.display = 'none';
      if (nameEl) nameEl.textContent = 'Chưa có hồ sơ mẫu đất';
      if (matchEl)
        matchEl.textContent =
          'Bản ghi hiện tại chưa có trường phân loại nhóm đặc tính đất.';
      if (tagsEl) {
        tagsEl.replaceChildren();
        tagsEl.style.display = 'none';
      }
      if (warnList) warnList.replaceChildren();
      if (warnBox) warnBox.style.display = 'none';
      return;
    }

    const level = SOIL_PROFILE_LEVELS[profile.profile_code] || 'good';
    const ui = SOIL_PROFILE_LEVEL_UI[level];
    card.className = `surface-card ai-profile-card profile-${level}`;

    if (levelBadge) {
      levelBadge.style.display = 'inline-flex';
      levelBadge.className = `pillar-badge ${ui.badge}`;
      levelBadge.textContent = ui.label;
    }
    if (nameEl) nameEl.textContent = profile.profile_name;
    if (matchEl) matchEl.textContent = profile.common_match || '';

    if (tagsEl) {
      tagsEl.replaceChildren();
      (Array.isArray(profile.tags) ? profile.tags : []).forEach((tag) => {
        const chip = document.createElement('span');
        chip.className = 'profile-tag';
        chip.textContent = tag;
        tagsEl.appendChild(chip);
      });
      tagsEl.style.display = tagsEl.childElementCount > 0 ? 'flex' : 'none';
    }

    if (warnBox && warnList) {
      const warnings = Array.isArray(profile.measurement_warnings)
        ? profile.measurement_warnings
        : [];
      warnList.replaceChildren();
      warnings.forEach((w) => {
        const li = document.createElement('li');
        li.textContent = w;
        warnList.appendChild(li);
      });
      warnBox.style.display = warnings.length > 0 ? 'flex' : 'none';
    }
  }

  function renderPillars(pillars) {
    const pillarsGrid = document.getElementById('ai-pillars-grid');
    if (!pillarsGrid) return;
    pillarsGrid.innerHTML = (pillars || [])
      .map((p) => {
        let badgeClass = 'badge-tot';
        let statusClass = 'pillar-status-good';
        if (p.status === 'CANH_BAO') {
          badgeClass = 'badge-canhbao';
          statusClass = 'pillar-status-warn';
        } else if (p.status === 'NGUY_HIEM') {
          badgeClass = 'badge-nguyhiem';
          statusClass = 'pillar-status-danger';
        }
        const iconClass = PILLAR_ICONS[p.key] || 'fa-cube';
        return `
          <div class="pillar-card">
            <div class="pillar-head">
              <span class="pillar-title-wrap">
                <i class="fa-solid ${iconClass} ${statusClass}" aria-hidden="true"></i>
                <span class="pillar-title">${SD.escapeHtml(p.title)}</span>
              </span>
              <span class="pillar-badge ${badgeClass}">${SD.escapeHtml(p.status_vi)}</span>
            </div>
            <div class="pillar-value">${SD.escapeHtml(p.value_text)}</div>
            <div class="pillar-note">${SD.escapeHtml(p.short_note)}</div>
          </div>
        `;
      })
      .join('');
  }

  function renderShapFactors(shapFactors) {
    const shapList = document.getElementById('ai-shap-list');
    if (!shapList) return;
    if (!shapFactors || shapFactors.length === 0) {
      shapList.innerHTML =
        '<div style="font-size:0.86rem; color:var(--ink-secondary);">Đang tổng hợp trọng số các yếu tố ảnh hưởng.</div>';
      return;
    }

    shapList.innerHTML = shapFactors
      .map((f) => {
        const rawVal = Number(
          f.shap_value !== undefined ? f.shap_value : f.impact_weight || 0.5
        );
        const impact = Math.abs(rawVal);
        const percent = Math.min(100, Math.max(20, Math.round(impact * 65)));
        const isPos = rawVal >= 0 && !String(f.direction || '').includes('Tiêu cực');
        const barClass = isPos ? 'bar-pos' : 'bar-neg';
        const textClass = isPos ? 'is-pos' : 'is-neg';
        const signStr = rawVal > 0 ? `+${rawVal.toFixed(2)}` : `${rawVal.toFixed(2)}`;
        const dirStr = f.direction ? `${f.direction} (${signStr})` : signStr;

        return `
          <div class="ai-shap-item">
            <div class="shap-row-head">
              <span class="shap-name">${SD.escapeHtml(f.name_vi || f.feature)}</span>
              <span class="shap-impact ${textClass}">${SD.escapeHtml(dirStr)}</span>
            </div>
            <div class="shap-track">
              <div class="shap-bar ${barClass}" style="width: ${percent}%;"></div>
            </div>
          </div>
        `;
      })
      .join('');
  }

  function renderCropList(crops, prerequisiteNote) {
    const prereqAlert = document.getElementById('ai-prereq-alert');
    const prereqText = document.getElementById('ai-prereq-text');
    if (prereqAlert && prereqText) {
      if (prerequisiteNote) {
        prereqAlert.style.display = 'flex';
        prereqText.textContent = prerequisiteNote;
      } else {
        prereqAlert.style.display = 'none';
      }
    }

    const cropList = document.getElementById('ai-crop-list');
    if (!cropList) return;
    if (!crops || crops.length === 0) {
      cropList.innerHTML =
        '<div style="font-size:0.86rem; color:var(--ink-secondary);">Chưa có dữ liệu gợi ý cây trồng.</div>';
      return;
    }

    cropList.innerHTML = crops
      .map((c, idx) => {
        const conf = Math.max(0, Math.min(100, Number(c.confidence_percent || 0)));
        return `
          <div class="crop-card">
            <div class="crop-top">
              <div class="crop-name-group">
                <span class="crop-rank">#${idx + 1}</span>
                <span class="crop-name-vi">${SD.escapeHtml(c.crop_vi)}</span>
                <span class="crop-name-en">${SD.escapeHtml(c.crop_en)}</span>
              </div>
              <span class="crop-conf">${conf.toFixed(1)}%</span>
            </div>
            <div class="crop-bar-track">
              <div class="crop-bar-fill" style="width: ${Math.max(8, conf)}%;"></div>
            </div>
          </div>
        `;
      })
      .join('');
  }

  function renderAIDiagnostic(data) {
    const errorBox = document.getElementById('ai-error-box');
    const diagBody = document.getElementById('ai-diag-body');
    const actionSection = document.getElementById('ai-action-crops-section');
    const deepAnalysis = document.getElementById('ai-deep-analysis');
    const metaText = document.getElementById('ai-meta-text');
    const wBadge = document.getElementById('ai-weather-badge');
    const wText = document.getElementById('ai-weather-text');
    const ai = data?.ai_evaluation;
    if (!ai) return;

    if (wBadge && wText) {
      if (data.weather) {
        wBadge.style.display = 'inline-flex';
        const wSrc = data.weather.source === 'open-meteo-live' ? 'Live' : 'Dự báo';
        const rawLoc = String(data.weather.location || '')
          .replace(/\s*-\s*Dữ liệu mùa vụ\s*$/i, '')
          .trim();
        const wLoc = rawLoc || 'Khu vực đo';
        wText.textContent = `${wLoc}: ${data.weather.temperature}°C, ẩm ${data.weather.humidity}%, mưa ${data.weather.rainfall}mm (${wSrc})`;
      } else {
        wBadge.style.display = 'none';
      }
    }

    if (ai.is_hardware_error) {
      if (errorBox) errorBox.style.display = 'flex';
      if (diagBody) diagBody.style.display = 'none';
      if (actionSection) actionSection.style.display = 'none';
      if (deepAnalysis) deepAnalysis.style.display = 'none';
      if (metaText) metaText.textContent = 'Phát hiện sự cố cảm biến RS485 (Lớp 0)';
      const reasonsList = document.getElementById('ai-error-reasons');
      if (reasonsList) {
        reasonsList.innerHTML = (ai.fault_reasons || [])
          .map((r) => `<li>${SD.escapeHtml(r)}</li>`)
          .join('');
      }
      return;
    }

    if (errorBox) errorBox.style.display = 'none';
    if (diagBody) diagBody.style.display = '';
    if (actionSection) actionSection.style.display = '';
    if (deepAnalysis) deepAnalysis.style.display = '';

    const meta = ai.analysis_meta || {};
    const sampleCount = meta.sample_count || data.sample_count || 1;
    const timeStr = formatAITime(meta.analyzed_at || data.measured_at || new Date());
    if (metaText) metaText.textContent = `Trung vị ${sampleCount} mẫu lúc ${timeStr}`;

    const health = ai.soil_health || {};
    const rawScore = Number(health.health_score ?? 50);
    const score = Math.max(0, Math.min(100, Math.round(rawScore)));
    const scoreRing = document.getElementById('ai-score-ring');
    const scoreArc = document.getElementById('ai-score-arc');
    const scoreNum = document.getElementById('ai-score-num');
    if (scoreNum) scoreNum.textContent = String(score);

    if (scoreRing) {
      scoreRing.className = 'ai-score-ring';
      if (score >= 75) scoreRing.classList.add('score-high');
      else if (score >= 45) scoreRing.classList.add('score-mid');
      else scoreRing.classList.add('score-low');
    }

    if (scoreArc) {
      const offset = SCORE_RING_CIRCUMFERENCE * (1 - score / 100);
      scoreArc.style.strokeDasharray = SCORE_RING_CIRCUMFERENCE.toFixed(2);
      scoreArc.style.strokeDashoffset = offset.toFixed(2);
    }

    const riskTag = document.getElementById('ai-risk-tag');
    if (riskTag) {
      const riskLvl = (ai.risk_level || 'LOW').toLowerCase();
      riskTag.className = 'ai-risk-tag';
      if (riskLvl.includes('crit') || riskLvl.includes('high')) riskTag.classList.add('risk-high');
      else if (riskLvl.includes('med')) riskTag.classList.add('risk-med');
      else riskTag.classList.add('risk-low');
      riskTag.textContent = ai.primary_risk || health.label_vi || 'Thổ nhưỡng ổn định';
    }

    const anomalyPill = document.getElementById('ai-anomaly-pill');
    const anomalyText = document.getElementById('ai-anomaly-text');
    if (anomalyPill && anomalyText) {
      if (ai.anomaly_detection?.is_anomaly === true) {
        anomalyPill.style.display = 'inline-flex';
        anomalyText.textContent = ai.anomaly_detection.note || 'Cảnh báo bất thường tổ hợp chỉ số';
      } else {
        anomalyPill.style.display = 'none';
      }
    }

    const titleEl = document.getElementById('ai-overall-title');
    const summaryEl = document.getElementById('ai-overall-summary');
    if (titleEl) titleEl.textContent = ai.overall_title || 'Đánh giá thổ nhưỡng tổng thể';
    if (summaryEl) summaryEl.textContent = ai.overall_summary || '';

    renderSoilProfile(ai.soil_profile);
    renderPillars(ai.pillars || []);

    const shapFactors =
      (health && (health.top_influencing_factors || health.shap_top_factors)) ||
      ai.shap_top_factors ||
      [];
    renderShapFactors(shapFactors);
    renderCropList(ai.crop_recommendations || [], ai.crop_prerequisite_note);
    renderActionPlan(ai.action_plan || []);
  }

  async function fetchAIDiagnostic(deviceId) {
    if (!deviceId) return;
    try {
      const aiRes = await SD.authFetch(`/api/v1/recommendations/${encodeURIComponent(deviceId)}`);
      const aiData = await aiRes.json();
      if (aiData.status === 'NO_DATA') return;
      if (aiRes.ok && aiData) {
        renderAIDiagnostic(aiData);
      }
    } catch (err) {
      console.error('Lỗi nạp chẩn đoán AI:', err);
    }
  }

  async function reanalyzeAI() {
    const btn = document.getElementById('btn-reanalyze');
    const icon = document.getElementById('reanalyze-icon');
    const label = document.getElementById('reanalyze-label');
    if (btn) {
      btn.disabled = true;
      btn.classList.add('is-loading');
    }
    if (icon) icon.classList.add('fa-spin');
    if (label) label.textContent = 'Đang phân tích...';
    try {
      const tasks = [];
      if (SD.telemetry && typeof SD.telemetry.fetchLatest === 'function') {
        tasks.push(SD.telemetry.fetchLatest());
      }
      if (SD.telemetry && typeof SD.telemetry.fetchHistoryAndRender === 'function') {
        tasks.push(SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } finally {
      if (btn) {
        btn.disabled = false;
        btn.classList.remove('is-loading');
      }
      if (icon) icon.classList.remove('fa-spin');
      if (label) label.textContent = 'Phân tích lại';
    }
  }

  const api = {
    fetchAIDiagnostic,
    renderAIDiagnostic,
    renderSoilProfile,
    renderActionPlan,
    reanalyzeAI,
  };

  SD.ai = api;
  SD.registerModule('ai', api);
  window.reanalyzeAI = reanalyzeAI;
})();
