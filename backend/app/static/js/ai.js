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
  let cachedZones = [];
  let cachedStages = [];
  let cachedCrops = [];
  let selectedZoneId = null;
  let seasonControlsBound = false;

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
    renderStageAnalysis(ai.stage_soil_analysis, ai.active_season, ai.soil_hydraulics);
    renderPillars(ai.pillars || []);

    const shapFactors =
      (health && (health.top_influencing_factors || health.shap_top_factors)) ||
      ai.shap_top_factors ||
      [];
    renderShapFactors(shapFactors);
    renderCropList(ai.crop_recommendations || [], ai.crop_prerequisite_note);
    renderActionPlan(ai.action_plan || []);
  }

  function renderStageAnalysis(stage, activeSeason, hydraulics) {
    const card = document.getElementById('ai-stage-analysis-card');
    if (!card) return;
    if (!stage || !stage.growth_stage) {
      card.hidden = true;
      return;
    }
    card.hidden = false;
    const subEl = document.getElementById('ai-stage-subtitle');
    const titleEl = document.getElementById('ai-stage-title');
    const scoreBadge = document.getElementById('ai-stage-score-badge');
    const hydEl = document.getElementById('ai-stage-hydraulics');
    const suggEl = document.getElementById('ai-stage-suggestion');
    const warnEl = document.getElementById('ai-stage-warnings');
    const checksGrid = document.getElementById('ai-stage-checks-grid');
    const npkNoteEl = document.getElementById('ai-stage-npk-note');

    const metaParts = [stage.crop_vi || ''];
    if (activeSeason?.season_name) metaParts.push(activeSeason.season_name);
    if (stage.days_since_planting != null) metaParts.push(`Ngày thứ ${stage.days_since_planting}`);
    if (subEl) subEl.textContent = metaParts.filter(Boolean).join(' · ');
    if (titleEl) titleEl.textContent = `Giai đoạn: ${stage.growth_stage_vi || stage.growth_stage}`;

    if (scoreBadge) {
      const st = String(stage.stage_status || 'OPTIMAL').toUpperCase();
      scoreBadge.className =
        'pillar-badge ' +
        (st === 'RISK' ? 'badge-nguyhiem' : st === 'ATTENTION' ? 'badge-canhbao' : 'badge-tot');
      scoreBadge.textContent = `${Math.round(Number(stage.stage_score || 0))}/100 · ${stage.stage_status_vi || ''}`;
    }

    if (hydEl) {
      const tex = hydraulics?.usda_texture_vi || 'Nền đất canh tác';
      const fc = hydraulics?.fc_vol_pct != null ? Number(hydraulics.fc_vol_pct).toFixed(0) : '--';
      const wp = hydraulics?.wp_vol_pct != null ? Number(hydraulics.wp_vol_pct).toFixed(0) : '--';
      const tMin = stage.target_moisture_min_pct != null ? Number(stage.target_moisture_min_pct).toFixed(0) : '--';
      const tMax = stage.target_moisture_max_pct != null ? Number(stage.target_moisture_max_pct).toFixed(0) : '--';
      hydEl.textContent = `Nền ${tex} (FC ${fc}% / WP ${wp}%) · Mục tiêu ẩm giai đoạn: ${tMin}–${tMax}% (${Math.round(Number(stage.paw_pct || 0))}% nước hữu hiệu AWC)`;
    }

    if (suggEl) {
      const sugg = stage.stage_suggestion;
      if (sugg && sugg.note_vi) {
        suggEl.hidden = false;
        suggEl.textContent = `Gợi ý theo ngày trồng: ${sugg.note_vi}`;
      } else {
        suggEl.hidden = true;
      }
    }

    if (warnEl) {
      const warns = Array.isArray(stage.stage_warnings) ? stage.stage_warnings : [];
      if (warns.length > 0) {
        warnEl.hidden = false;
        warnEl.innerHTML = warns.map((w) => `<div>• ${SD.escapeHtml(w)}</div>`).join('');
      } else {
        warnEl.hidden = true;
      }
    }

    if (checksGrid) {
      const checks = Array.isArray(stage.parameter_checks) ? stage.parameter_checks : [];
      checksGrid.innerHTML = checks
        .map((c) => {
          const st = String(c.status || 'OPTIMAL').toUpperCase();
          const badgeClass =
            st === 'RISK'
              ? 'badge-nguyhiem'
              : st === 'WARNING'
                ? 'badge-canhbao'
                : 'badge-tot';
          return `
            <div class="pillar-card">
              <div class="pillar-head">
                <span class="pillar-title">${SD.escapeHtml(c.label_vi)}</span>
                <span class="pillar-badge ${badgeClass}">${SD.escapeHtml(c.status_vi)}</span>
              </div>
              <div class="pillar-value">${SD.escapeHtml(c.current_text)}</div>
              <div class="pillar-note">Chuẩn: ${SD.escapeHtml(c.target_text)} — ${SD.escapeHtml(c.note_vi)}</div>
            </div>
          `;
        })
        .join('');
    }

    if (npkNoteEl) npkNoteEl.textContent = stage.npk_disclaimer_vi || '';
  }

  function showSeasonMsg(msg, isError) {
    const el = document.getElementById('season-action-msg');
    if (!el) return;
    if (!msg) {
      el.hidden = true;
      el.textContent = '';
      return;
    }
    el.hidden = false;
    el.style.color = isError ? 'var(--status-danger-ink, #991b1b)' : 'var(--accent-botanical, #157347)';
    el.textContent = msg;
  }

  function getSelectedZoneObj() {
    return cachedZones.find((z) => String(z.id) === String(selectedZoneId)) || null;
  }

  function syncSeasonBarUi() {
    const zoneSel = document.getElementById('ai-zone-select');
    const pill = document.getElementById('ai-season-status-pill');
    const stageSel = document.getElementById('ai-stage-select');
    const btnApply = document.getElementById('btn-season-apply-stage');
    const btnComplete = document.getElementById('btn-season-complete');
    if (zoneSel && selectedZoneId != null) {
      zoneSel.value = String(selectedZoneId);
    }
    const z = getSelectedZoneObj();
    const active = z?.active_season || null;
    if (pill) {
      if (active) {
        pill.className = 'metric-badge badge-optimal';
        pill.textContent = `${active.season_name} · ${active.crop_vi} · ${active.current_stage_short_vi}`;
      } else if (z) {
        pill.className = 'metric-badge badge-neutral';
        pill.textContent = z.crop_type ? `Chưa mở vụ (${z.crop_type})` : 'Đất trống';
      } else {
        pill.className = 'metric-badge badge-neutral';
        pill.textContent = 'Chưa có lô vườn';
      }
    }
    if (stageSel) {
      stageSel.hidden = !active;
      if (active) stageSel.value = active.current_stage;
    }
    if (btnApply) btnApply.hidden = !active;
    if (btnComplete) btnComplete.hidden = !active;
  }

  async function loadSeasonMetadataAndZones() {
    try {
      const [zonesRes, stagesRes, cropsRes] = await Promise.all([
        SD.authFetch('/api/v1/farms/zones'),
        cachedStages.length ? Promise.resolve(null) : SD.authFetch('/api/v1/soil-ai/stages'),
        cachedCrops.length ? Promise.resolve(null) : SD.authFetch('/api/v1/soil-ai/crops'),
      ]);
      if (zonesRes && zonesRes.ok) {
        cachedZones = await zonesRes.json();
        if (
          selectedZoneId == null ||
          !cachedZones.some((z) => String(z.id) === String(selectedZoneId))
        ) {
          selectedZoneId = cachedZones.length > 0 ? cachedZones[0].id : null;
        }
        const zoneSel = document.getElementById('ai-zone-select');
        if (zoneSel) {
          zoneSel.innerHTML =
            cachedZones.length === 0
              ? '<option value="">-- Chưa có lô vườn --</option>'
              : cachedZones
                  .map((z) => {
                    const st = z.active_season ? ` · ${z.active_season.current_stage_short_vi}` : '';
                    return `<option value="${SD.escapeHtml(z.id)}">${SD.escapeHtml(z.name)}${SD.escapeHtml(st)}</option>`;
                  })
                  .join('');
        }
      }
      if (stagesRes && stagesRes.ok) {
        const body = await stagesRes.json();
        cachedStages = Array.isArray(body.stages) ? body.stages : [];
        const optionsHtml = cachedStages
          .map((s) => `<option value="${SD.escapeHtml(s.stage)}">${SD.escapeHtml(s.label_vi)}</option>`)
          .join('');
        const s1 = document.getElementById('ai-stage-select');
        const s2 = document.getElementById('season-new-stage');
        if (s1) s1.innerHTML = optionsHtml;
        if (s2) {
          s2.innerHTML = optionsHtml;
          s2.value = 'seedling';
        }
      }
      if (cropsRes && cropsRes.ok) {
        const body = await cropsRes.json();
        cachedCrops = Array.isArray(body.crops) ? body.crops : [];
        const cSel = document.getElementById('season-new-crop');
        if (cSel) {
          cSel.innerHTML = cachedCrops
            .map((c) => `<option value="${SD.escapeHtml(c.crop_id)}">${SD.escapeHtml(c.name_vi)}</option>`)
            .join('');
        }
      }
      syncSeasonBarUi();
    } catch (err) {
      console.warn('Không thể tải danh sách lô/vụ mùa:', err);
    }
  }

  function bindSeasonControls() {
    if (seasonControlsBound) return;
    seasonControlsBound = true;

    const zoneSel = document.getElementById('ai-zone-select');
    const btnApplyStage = document.getElementById('btn-season-apply-stage');
    const btnOpenForm = document.getElementById('btn-season-open-form');
    const btnCreateSubmit = document.getElementById('btn-season-create-submit');
    const btnCreateCancel = document.getElementById('btn-season-create-cancel');
    const btnComplete = document.getElementById('btn-season-complete');
    const btnCompare = document.getElementById('btn-season-compare');
    const btnCompareClose = document.getElementById('btn-season-compare-close');

    if (zoneSel) {
      zoneSel.addEventListener('change', async () => {
        selectedZoneId = zoneSel.value ? Number(zoneSel.value) : null;
        syncSeasonBarUi();
        const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
        if (devId) await fetchAIDiagnostic(devId);
      });
    }

    if (btnApplyStage) {
      btnApplyStage.addEventListener('click', async () => {
        const z = getSelectedZoneObj();
        const stageSel = document.getElementById('ai-stage-select');
        if (!z || !z.active_season || !stageSel) return;
        try {
          showSeasonMsg('Đang cập nhật giai đoạn...', false);
          const res = await SD.authFetch(
            `/api/v1/farms/zones/${z.id}/seasons/${z.active_season.id}/stage`,
            {
              method: 'PATCH',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ stage: stageSel.value }),
            }
          );
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || 'Không thể chuyển giai đoạn');
          }
          await loadSeasonMetadataAndZones();
          const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
          if (devId) await fetchAIDiagnostic(devId);
          showSeasonMsg('Đã chuyển giai đoạn và cập nhật phân tích AI.', false);
        } catch (err) {
          showSeasonMsg(err.message || 'Lỗi chuyển giai đoạn', true);
        }
      });
    }

    if (btnOpenForm) {
      btnOpenForm.addEventListener('click', () => {
        const panel = document.getElementById('season-create-panel');
        if (!panel) return;
        panel.hidden = !panel.hidden;
        const z = getSelectedZoneObj();
        const cropSel = document.getElementById('season-new-crop');
        if (z?.crop_type && cropSel) cropSel.value = z.crop_type;
      });
    }

    if (btnCreateCancel) {
      btnCreateCancel.addEventListener('click', () => {
        const panel = document.getElementById('season-create-panel');
        if (panel) panel.hidden = true;
      });
    }

    if (btnCreateSubmit) {
      btnCreateSubmit.addEventListener('click', async () => {
        const z = getSelectedZoneObj();
        if (!z) {
          showSeasonMsg('Hãy tạo ít nhất một lô vườn trước khi mở vụ.', true);
          return;
        }
        const cropId = document.getElementById('season-new-crop')?.value;
        const stage = document.getElementById('season-new-stage')?.value || 'seedling';
        const name = document.getElementById('season-new-name')?.value?.trim() || null;
        const variety = document.getElementById('season-new-variety')?.value?.trim() || null;
        const plantedDate = document.getElementById('season-new-planted')?.value || '';
        const payload = {
          crop_id: cropId,
          current_stage: stage,
          season_name: name,
          variety,
          planted_at: plantedDate ? `${plantedDate}T00:00:00Z` : null,
          close_existing: Boolean(z.active_season),
        };
        try {
          showSeasonMsg('Đang tạo vụ mùa mới...', false);
          const res = await SD.authFetch(`/api/v1/farms/zones/${z.id}/seasons`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(payload),
          });
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || 'Không thể mở vụ mới');
          }
          const panel = document.getElementById('season-create-panel');
          if (panel) panel.hidden = true;
          await loadSeasonMetadataAndZones();
          const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
          if (devId) await fetchAIDiagnostic(devId);
          showSeasonMsg('Đã bắt đầu vụ mùa mới và làm mới chẩn đoán AI.', false);
        } catch (err) {
          showSeasonMsg(err.message || 'Lỗi tạo vụ mới', true);
        }
      });
    }

    if (btnComplete) {
      btnComplete.addEventListener('click', async () => {
        const z = getSelectedZoneObj();
        if (!z || !z.active_season) return;
        const rawYield = window.prompt('Nhập sản lượng thu hoạch (kg, bỏ trống nếu chưa có):', '');
        if (rawYield === null) return;
        const trimmed = rawYield.trim();
        const yieldVal = trimmed ? Number(trimmed.replace(',', '.')) : null;
        if (trimmed && (!Number.isFinite(yieldVal) || yieldVal < 0)) {
          showSeasonMsg('Sản lượng phải là số không âm.', true);
          return;
        }
        try {
          const res = await SD.authFetch(
            `/api/v1/farms/zones/${z.id}/seasons/${z.active_season.id}/complete`,
            {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ status: 'COMPLETED', yield_kg: yieldVal }),
            }
          );
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || 'Không thể kết thúc vụ');
          }
          await loadSeasonMetadataAndZones();
          const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
          if (devId) await fetchAIDiagnostic(devId);
          showSeasonMsg('Đã hoàn thành và lưu lịch sử vụ mùa.', false);
        } catch (err) {
          showSeasonMsg(err.message || 'Lỗi kết thúc vụ', true);
        }
      });
    }

    if (btnCompare) {
      btnCompare.addEventListener('click', async () => {
        const z = getSelectedZoneObj();
        const panel = document.getElementById('season-compare-panel');
        if (!z || !panel) return;
        try {
          const res = await SD.authFetch(`/api/v1/farms/zones/${z.id}/seasons/compare`);
          if (!res.ok) throw new Error('Không thể tải bảng so sánh vụ mùa');
          const data = await res.json();
          const trendsEl = document.getElementById('season-compare-trends');
          const tbody = document.getElementById('season-compare-tbody');
          if (trendsEl) {
            const notes = Array.isArray(data.trend_notes_vi) ? data.trend_notes_vi : [];
            trendsEl.innerHTML = notes.map((n) => `<div>• ${SD.escapeHtml(n)}</div>`).join('');
          }
          if (tbody) {
            const rows = Array.isArray(data.seasons) ? data.seasons : [];
            tbody.innerHTML =
              rows.length === 0
                ? '<tr><td colspan="9" style="text-align:center;">Chưa có dữ liệu vụ mùa nào.</td></tr>'
                : rows
                    .map(
                      (s) => `
                  <tr>
                    <td><strong>${SD.escapeHtml(s.season_name)}</strong></td>
                    <td>${SD.escapeHtml(s.crop_vi)}</td>
                    <td>${SD.escapeHtml(s.status === 'ACTIVE' ? 'Đang chạy' : 'Đã chốt')} · ${SD.escapeHtml(s.current_stage_vi)}</td>
                    <td class="num-col">${SD.escapeHtml(s.sample_count)}</td>
                    <td class="num-col">${s.avg_health_score != null ? Number(s.avg_health_score).toFixed(1) : '--'}</td>
                    <td class="num-col">${s.avg_ph != null ? Number(s.avg_ph).toFixed(2) : '--'}</td>
                    <td class="num-col">${s.avg_ec != null ? Math.round(Number(s.avg_ec)) : '--'}</td>
                    <td class="num-col">${s.avg_moisture != null ? Number(s.avg_moisture).toFixed(1) + '%' : '--'}</td>
                    <td class="num-col">${s.yield_kg != null ? Number(s.yield_kg).toFixed(0) + ' ' + SD.escapeHtml(s.yield_unit || 'kg') : '--'}</td>
                  </tr>
                `
                    )
                    .join('');
          }
          panel.hidden = false;
        } catch (err) {
          showSeasonMsg(err.message || 'Lỗi tải so sánh vụ mùa', true);
        }
      });
    }

    if (btnCompareClose) {
      btnCompareClose.addEventListener('click', () => {
        const panel = document.getElementById('season-compare-panel');
        if (panel) panel.hidden = true;
      });
    }
  }

  async function fetchAIDiagnostic(deviceId) {
    if (!deviceId) return;
    bindSeasonControls();
    if (cachedZones.length === 0) {
      await loadSeasonMetadataAndZones();
    }
    try {
      const qs = selectedZoneId != null ? `?zone_id=${encodeURIComponent(selectedZoneId)}` : '';
      const aiRes = await SD.authFetch(
        `/api/v1/recommendations/${encodeURIComponent(deviceId)}${qs}`
      );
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
