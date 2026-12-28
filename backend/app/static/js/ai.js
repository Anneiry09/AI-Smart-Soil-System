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

  const SENSOR_GUARD_LABELS_VI = {
    DRIFT_OR_STUCK_SENSOR: 'Tín hiệu đầu dò bị treo hoặc trôi bất thường',
    IN_AIR: 'Đầu dò nghi đang ở ngoài không khí hoặc chưa cắm ngập đất',
    WATER_OR_FAULT: 'Nghi ngập nước bão hòa hoặc lỗi tiếp xúc đầu dò',
  };

  const NPK_LOCK_REASON_LABELS_VI = {
    DROUGHT_BELOW_WP: 'đất đang khô hạn dưới điểm héo',
    ACID_TOXICITY: 'đất chua nặng gây khóa dưỡng chất',
    SALINITY_EXCESS: 'đất nhiễm mặn / muối hòa tan cao',
  };

  const FALLBACK_SOIL_PRESET_LABELS = {
    sand: 'Đất cát / Cát ven biển',
    loamy_sand: 'Đất cát pha thịt',
    sandy_loam: 'Đất thịt pha cát / Đất xám nhẹ',
    loam: 'Đất thịt trung bình',
    red_basalt: 'Đất đỏ bazan',
    alluvial_clay: 'Đất phù sa thịt sét',
    acid_sulfate: 'Đất phèn / Phèn trũng',
  };

  const SCORE_RING_CIRCUMFERENCE = 2 * Math.PI * 48;
  const AI_PROVIDER_STORAGE_KEY = 'smartsoil_ai_provider_mode';
  const MAX_GEMINI_POLL_ATTEMPTS = 8;
  const GEMINI_POLL_INTERVAL_MS = 2500;
  const completedActionSteps = new Set();
  let latestActionSteps = [];
  let latestDiagnosticData = null;
  let activeProviderMode = (function () {
    try {
      const saved = window.localStorage.getItem(AI_PROVIDER_STORAGE_KEY);
      if (saved === 'internal' || saved === 'gemini' || saved === 'compare') return saved;
    } catch (_) {}
    return 'internal';
  })();
  let providerControlsBound = false;
  let geminiPollTimer = null;
  let geminiPollAttempts = 0;
  let geminiCooldownTimer = null;
  let geminiCooldownUntil = 0;
  let isRetryingGemini = false;
  let cachedZones = [];
  let cachedStages = [];
  let cachedCrops = [];
  let cachedSoilPresets = [];
  let selectedZoneId = null;
  let latestSuggestedStage = null;
  let seasonControlsBound = false;
  let sessionEpoch = 0;

  function normalizeViToken(raw) {
    if (raw == null) return '';
    return String(raw)
      .trim()
      .replace(/đ/g, 'd')
      .replace(/Đ/g, 'd')
      .normalize('NFD')
      .replace(/[\u0300-\u036f]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, ' ')
      .trim();
  }

  function resolveSoilPresetId(raw) {
    const token = normalizeViToken(raw);
    if (!token) return null;
    for (const p of cachedSoilPresets) {
      if (normalizeViToken(p.id) === token || normalizeViToken(p.label_vi) === token) {
        return p.id;
      }
      if (Array.isArray(p.aliases)) {
        for (const a of p.aliases) {
          if (normalizeViToken(a) === token) return p.id;
        }
      }
    }
    if (Object.prototype.hasOwnProperty.call(FALLBACK_SOIL_PRESET_LABELS, token)) {
      return token;
    }
    return null;
  }

  function getSoilPresetLabelVi(raw) {
    if (raw == null || String(raw).trim() === '') return 'Tự động theo vị trí';
    const pid = resolveSoilPresetId(raw);
    if (pid) {
      const found = cachedSoilPresets.find((p) => p.id === pid);
      if (found && found.label_vi) return found.label_vi;
      if (FALLBACK_SOIL_PRESET_LABELS[pid]) return FALLBACK_SOIL_PRESET_LABELS[pid];
    }
    return String(raw).trim();
  }

  function parseRetryAfterSeconds(rawHeader) {
    if (!rawHeader) return null;
    const trimmed = String(rawHeader).trim();
    if (!trimmed) return null;
    if (/^\d+$/.test(trimmed)) {
      const secs = Number.parseInt(trimmed, 10);
      return Number.isFinite(secs) && secs > 0 ? Math.min(secs, 300) : null;
    }
    const parsedDate = Date.parse(trimmed);
    if (!Number.isNaN(parsedDate)) {
      const diffSec = Math.ceil((parsedDate - Date.now()) / 1000);
      return diffSec > 0 ? Math.min(diffSec, 300) : null;
    }
    return null;
  }

  function humanizeSensorGuardText(raw) {
    if (raw == null) return '';
    return String(raw)
      .replace(/DRIFT_OR_STUCK_SENSOR/g, 'tín hiệu cảm biến bị treo/trôi')
      .replace(/\bIN_AIR\b/g, 'đầu dò ngoài không khí')
      .replace(/WATER_OR_FAULT/g, 'ngập nước bão hòa hoặc lỗi đầu dò');
  }

  function resolveScoreRingClass(score, riskLevel) {
    const risk = String(riskLevel || '').toLowerCase();
    if (risk.includes('crit') || risk.includes('high')) return 'score-low';
    if (risk.includes('med')) return 'score-mid';
    if (score >= 75) return 'score-high';
    if (score >= 45) return 'score-mid';
    return 'score-low';
  }

  function showGeminiFeedback(msg, isError) {
    const el = document.getElementById('ai-gemini-feedback');
    if (!el) return;
    if (!msg) {
      el.hidden = true;
      el.textContent = '';
      el.classList.remove('is-error');
      return;
    }
    el.hidden = false;
    el.classList.toggle('is-error', Boolean(isError));
    el.textContent = msg;
  }

  function clearGeminiCooldown() {
    if (geminiCooldownTimer) {
      window.clearInterval(geminiCooldownTimer);
      geminiCooldownTimer = null;
    }
    geminiCooldownUntil = 0;
  }

  function startGeminiCooldown(seconds, baseMessage) {
    clearGeminiCooldown();
    const safeSec = Number.isFinite(seconds) && seconds > 0 ? Math.ceil(seconds) : 15;
    geminiCooldownUntil = Date.now() + safeSec * 1000;
    showGeminiFeedback(
      baseMessage ||
        `Gemini AI đang tạm nghỉ chống quá tải (vui lòng chờ khoảng ${safeSec} giây). Hệ thống vẫn giữ nguyên kết quả AI Nội bộ.`,
      false
    );
    if (latestDiagnosticData) updateGeminiStatusBar(latestDiagnosticData);
    geminiCooldownTimer = window.setInterval(() => {
      const remain = Math.ceil((geminiCooldownUntil - Date.now()) / 1000);
      if (remain <= 0) {
        clearGeminiCooldown();
        showGeminiFeedback('', false);
        if (latestDiagnosticData) updateGeminiStatusBar(latestDiagnosticData);
      }
    }, 1000);
  }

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
            <span class="plan-step-title">${SD.escapeHtml(humanizeSensorGuardText(s.title))}</span>
          </div>
          <div class="plan-step-detail">${SD.escapeHtml(humanizeSensorGuardText(s.detail))}</div>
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
        li.textContent = humanizeSensorGuardText(w);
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

  function clearGeminiPoll() {
    if (geminiPollTimer) {
      window.clearTimeout(geminiPollTimer);
      geminiPollTimer = null;
    }
    geminiPollAttempts = 0;
  }

  function scheduleGeminiPoll(deviceId) {
    if (!deviceId || geminiPollTimer) return;
    if (geminiPollAttempts >= MAX_GEMINI_POLL_ATTEMPTS) {
      clearGeminiPoll();
      return;
    }
    geminiPollTimer = window.setTimeout(async () => {
      geminiPollTimer = null;
      geminiPollAttempts += 1;
      await fetchAIDiagnostic(deviceId);
    }, GEMINI_POLL_INTERVAL_MS);
  }

  function updateProviderButtonsUi() {
    const switcher = document.getElementById('ai-provider-switcher');
    if (!switcher) return;
    switcher.querySelectorAll('[data-ai-provider]').forEach((btn) => {
      const mode = btn.getAttribute('data-ai-provider');
      const isActive = mode === activeProviderMode;
      btn.classList.toggle('is-active', isActive);
      btn.setAttribute('aria-selected', String(isActive));
    });
  }

  function updateGeminiStatusBar(data) {
    const meta = data?.gemini_meta || null;
    const status = String(meta?.status || '').toUpperCase();
    const isRateLimited = Boolean(meta?.rate_limited);
    const inCooldown = geminiCooldownUntil > Date.now();
    const pill = document.getElementById('ai-gemini-status-pill');
    const dot = document.getElementById('ai-gemini-dot');
    const retryBtn = document.getElementById('btn-retry-gemini');
    const placeholderBtn = document.getElementById('btn-placeholder-retry-gemini');
    const evalId = data?.evaluation_id;

    if (dot) {
      dot.hidden = !status;
      dot.className = 'ai-provider-dot';
      if (status === 'COMPLETED') dot.classList.add('dot-ok');
      else if (status === 'PENDING' || isRateLimited || inCooldown) dot.classList.add('dot-pending');
      else if (status === 'FAILED') dot.classList.add('dot-fail');
    }

    if (pill) {
      if (status === 'COMPLETED') {
        pill.className = 'metric-badge badge-optimal';
        pill.textContent = `Gemini AI (${meta.model || 'Gemini'}) · Sẵn sàng`;
      } else if (status === 'PENDING' || isRetryingGemini) {
        pill.className = 'metric-badge badge-warning';
        pill.textContent = `Gemini AI (${meta?.model || 'Gemini'}) · Đang phân tích...`;
      } else if (isRateLimited || inCooldown) {
        pill.className = 'metric-badge badge-warning';
        pill.textContent = 'Gemini AI · Tạm nghỉ (429)';
      } else if (status === 'FAILED') {
        pill.className = 'metric-badge badge-danger';
        pill.textContent = 'Gemini AI · Lỗi kết nối';
      } else if (status === 'DISABLED') {
        pill.className = 'metric-badge badge-neutral';
        pill.textContent = 'Gemini AI · Chưa bật';
      } else {
        pill.className = 'metric-badge badge-neutral';
        pill.textContent = 'Gemini AI · Chưa phân tích';
      }
    }

    if (retryBtn) {
      const canTrigger =
        evalId != null &&
        status !== 'PENDING' &&
        status !== 'DISABLED' &&
        !isRetryingGemini;
      retryBtn.hidden = !canTrigger;
      retryBtn.disabled = inCooldown;
      const span = retryBtn.querySelector('span');
      if (span) {
        span.textContent =
          status === 'COMPLETED'
            ? 'Chạy lại Gemini'
            : status === 'FAILED'
              ? 'Thử lại Gemini'
              : 'Phân tích bằng Gemini';
      }
    }
    if (placeholderBtn) {
      placeholderBtn.disabled = inCooldown || isRetryingGemini;
    }
  }

  function renderGeminiPlaceholder(data) {
    const box = document.getElementById('ai-gemini-placeholder');
    const icon = document.getElementById('ai-gemini-placeholder-icon');
    const titleEl = document.getElementById('ai-gemini-placeholder-title');
    const textEl = document.getElementById('ai-gemini-placeholder-text');
    const btn = document.getElementById('btn-placeholder-retry-gemini');
    if (!box) return;

    const meta = data?.gemini_meta || null;
    const status = String(meta?.status || '').toUpperCase();
    const isPending = status === 'PENDING' || isRetryingGemini;
    const isDisabled = status === 'DISABLED';
    const isRateLimited = Boolean(meta?.rate_limited) || geminiCooldownUntil > Date.now();
    const isFailed = status === 'FAILED';

    if (icon) {
      icon.className = isPending
        ? 'fa-solid fa-spinner fa-spin'
        : isRateLimited
          ? 'fa-solid fa-hourglass-half'
          : isFailed
            ? 'fa-solid fa-triangle-exclamation'
            : 'fa-solid fa-wand-magic-sparkles';
    }
    if (titleEl) {
      titleEl.textContent = isPending
        ? 'Gemini AI đang phân tích mẫu đất...'
        : isDisabled
          ? 'Gemini AI chưa được bật trên máy chủ'
          : isRateLimited
            ? 'Gemini AI đang tạm nghỉ chống quá tải (429)'
            : isFailed
              ? 'Không nhận được phản hồi từ Gemini AI'
              : 'Bản ghi này chưa có kết quả Gemini AI';
    }
    if (textEl) {
      textEl.textContent = isPending
        ? `Kết quả từ ${meta?.model || 'Gemini'} sẽ tự động hiển thị sau vài giây.`
        : isDisabled
          ? 'Máy chủ chưa cấu hình GEMINI_API_KEY hoặc đang tắt Gemini AI.'
          : isRateLimited
            ? meta?.error ||
              'Hệ thống tạm nghỉ một lát do vượt giới hạn lưu lượng Gemini và vẫn giữ nguyên kết quả AI Nội bộ.'
            : isFailed
              ? meta?.error || 'Quá thời gian chờ hoặc lỗi kết nối tới Gemini AI.'
              : 'Bản ghi được tạo trước khi bật Gemini AI. Bạn có thể bấm nút bên dưới để chạy ngay.';
    }
    if (btn) {
      btn.hidden = isPending || isDisabled || data?.evaluation_id == null;
      btn.disabled = geminiCooldownUntil > Date.now() || isRetryingGemini;
      const span = btn.querySelector('span');
      if (span) span.textContent = isFailed ? 'Thử phân tích lại' : 'Phân tích bằng Gemini';
    }
    box.hidden = false;
  }

  function renderComparisonView(data) {
    const container = document.getElementById('ai-compare-section');
    if (!container) return;
    const internal = data?.ai_evaluation;
    const gem = data?.gemini_evaluation;
    const meta = data?.gemini_meta;
    if (!internal) {
      container.hidden = true;
      return;
    }

    const intScore = internal.soil_health?.health_score != null ? Math.round(Number(internal.soil_health.health_score)) : null;
    const gemScore = gem?.soil_health?.health_score != null ? Math.round(Number(gem.soil_health.health_score)) : null;
    const deltaText =
      intScore != null && gemScore != null
        ? `Chênh lệch: Δ ${Math.abs(intScore - gemScore)} điểm`
        : 'Đang chờ kết quả Gemini AI';

    const buildColHtml = (label, sub, aiObj, isMissing) => {
      if (isMissing || !aiObj) {
        const status = String(meta?.status || '').toUpperCase();
        const msg =
          status === 'PENDING' || isRetryingGemini
            ? 'Gemini AI đang phân tích, kết quả sẽ tự cập nhật sau vài giây...'
            : status === 'FAILED'
              ? meta?.error || 'Lỗi khi gọi Gemini AI.'
              : status === 'DISABLED'
                ? 'Gemini AI chưa được bật trên máy chủ.'
                : 'Chưa có kết quả phân tích Gemini cho bản ghi này.';
        return `
          <article class="surface-card ai-compare-col">
            <div class="ai-compare-col-head">
              <div>
                <h4>${SD.escapeHtml(label)}</h4>
                <span class="ai-compare-sub">${SD.escapeHtml(sub)}</span>
              </div>
              <span class="ai-compare-score">--</span>
            </div>
            <p class="ai-compare-empty">${SD.escapeHtml(msg)}</p>
          </article>
        `;
      }
      const sc = aiObj.soil_health?.health_score != null ? `${Math.round(Number(aiObj.soil_health.health_score))}/100` : '--';
      const stageSc = aiObj.stage_soil_analysis?.stage_score != null ? `${Math.round(Number(aiObj.stage_soil_analysis.stage_score))}/100` : '--';
      const healthLabel = aiObj.soil_health?.label_vi || '';
      const npkLockedBadge =
        aiObj.diagnostic_facts?.npk_locked === true ||
        aiObj.stage_soil_analysis?.npk_locked === true
          ? '<div><span>Khuyến cáo phân bón:</span> <strong>Tạm khóa bón phân NPK</strong></div>'
          : '';
      const cropsHtml = (aiObj.crop_recommendations || [])
        .slice(0, 3)
        .map((c) => `<li>${SD.escapeHtml(c.crop_vi)} (${Math.round(Number(c.confidence_percent || 0))}%)</li>`)
        .join('') || '<li>Chưa có dữ liệu</li>';
      const stepsHtml = (aiObj.action_plan || [])
        .slice(0, 3)
        .map((s) => `<li><strong>Bước ${SD.escapeHtml(s.step)}:</strong> ${SD.escapeHtml(s.title)}</li>`)
        .join('') || '<li>Không có cảnh báo đặc biệt</li>';

      return `
        <article class="surface-card ai-compare-col">
          <div class="ai-compare-col-head">
            <div>
              <h4>${SD.escapeHtml(label)}</h4>
              <span class="ai-compare-sub">${SD.escapeHtml(sub)}</span>
            </div>
            <span class="ai-compare-score">${SD.escapeHtml(sc)}</span>
          </div>
          <div class="ai-compare-kv">
            <div><span>Mức rủi ro:</span> <strong>${SD.escapeHtml(aiObj.primary_risk || aiObj.risk_level || '--')}</strong></div>
            ${healthLabel ? `<div><span>Tình trạng nền đất:</span> <strong>${SD.escapeHtml(healthLabel)}</strong></div>` : ''}
            <div><span>Hồ sơ đất:</span> <strong>${SD.escapeHtml(aiObj.soil_profile?.profile_name || aiObj.overall_title || '--')}</strong></div>
            <div><span>Điểm giai đoạn:</span> <strong>${SD.escapeHtml(stageSc)}</strong></div>
            ${npkLockedBadge}
          </div>
          <div class="ai-compare-list-block">
            <h5>Top 3 cây trồng gợi ý</h5>
            <ul>${cropsHtml}</ul>
          </div>
          <div class="ai-compare-list-block">
            <h5>Phác đồ ưu tiên</h5>
            <ul>${stepsHtml}</ul>
          </div>
        </article>
      `;
    };

    container.innerHTML = `
      <div class="ai-compare-banner">
        <strong>So sánh song song: AI Nội bộ vs Gemini AI</strong>
        <span class="metric-badge badge-neutral">${SD.escapeHtml(deltaText)}</span>
      </div>
      <div class="ai-compare-grid">
        ${buildColHtml('AI Nội bộ', 'Soil AI v2 (Tự train)', internal, false)}
        ${buildColHtml('Gemini AI', meta?.model || 'Gemini API', gem, !gem)}
      </div>
    `;
    container.hidden = false;
  }

  function setProviderMode(mode) {
    if (mode !== 'internal' && mode !== 'gemini' && mode !== 'compare') return;
    activeProviderMode = mode;
    try {
      window.localStorage.setItem(AI_PROVIDER_STORAGE_KEY, mode);
    } catch (_) {}
    updateProviderButtonsUi();
    if (latestDiagnosticData) {
      renderAIDiagnostic(latestDiagnosticData);
    }
  }

  async function retryGeminiAnalysis() {
    const evalId = latestDiagnosticData?.evaluation_id;
    if (!evalId || isRetryingGemini || geminiCooldownUntil > Date.now()) return;
    isRetryingGemini = true;
    showGeminiFeedback('', false);
    updateGeminiStatusBar(latestDiagnosticData);
    try {
      const res = await SD.authFetch(
        `/api/v1/recommendations/${encodeURIComponent(evalId)}/gemini-analyze`,
        { method: 'POST' }
      );
      const body = await res.json().catch(() => ({}));
      if (res.status === 429) {
        const retrySec = parseRetryAfterSeconds(
          res.headers && typeof res.headers.get === 'function'
            ? res.headers.get('Retry-After')
            : null
        );
        const detailMsg =
          typeof body.detail === 'string' && body.detail.trim()
            ? `${body.detail.trim()} Hệ thống vẫn giữ nguyên kết quả AI Nội bộ.`
            : retrySec != null
              ? `Gemini AI đang tạm nghỉ chống quá tải (vui lòng thử lại sau ${retrySec} giây). Hệ thống vẫn giữ nguyên kết quả AI Nội bộ.`
              : 'Gemini AI đang tạm nghỉ chống quá tải. Vui lòng thử lại sau ít giây — hệ thống vẫn giữ nguyên kết quả AI Nội bộ.';
        startGeminiCooldown(retrySec || 15, detailMsg);
        return;
      }
      if (!res.ok) {
        throw new Error(body.detail || 'Không thể gửi yêu cầu phân tích Gemini AI.');
      }
      clearGeminiCooldown();
      showGeminiFeedback('', false);
      if (latestDiagnosticData) {
        latestDiagnosticData = {
          ...latestDiagnosticData,
          gemini_meta: body.gemini_meta || { status: 'PENDING' },
        };
      }
      clearGeminiPoll();
      const devId = latestDiagnosticData?.device_id || (SD.getActiveDeviceId && SD.getActiveDeviceId());
      if (latestDiagnosticData) renderAIDiagnostic(latestDiagnosticData);
      if (devId) scheduleGeminiPoll(devId);
    } catch (err) {
      showGeminiFeedback(err.message || 'Lỗi khi yêu cầu Gemini AI phân tích.', true);
    } finally {
      isRetryingGemini = false;
      if (latestDiagnosticData) updateGeminiStatusBar(latestDiagnosticData);
    }
  }

  function bindProviderControls() {
    if (providerControlsBound) return;
    providerControlsBound = true;
    updateProviderButtonsUi();

    const switcher = document.getElementById('ai-provider-switcher');
    if (switcher) {
      switcher.querySelectorAll('[data-ai-provider]').forEach((btn) => {
        btn.addEventListener('click', () => {
          setProviderMode(btn.getAttribute('data-ai-provider'));
        });
      });
    }
    const retryBtn = document.getElementById('btn-retry-gemini');
    if (retryBtn) retryBtn.addEventListener('click', retryGeminiAnalysis);
    const placeholderBtn = document.getElementById('btn-placeholder-retry-gemini');
    if (placeholderBtn) placeholderBtn.addEventListener('click', retryGeminiAnalysis);
  }

  function renderSensorGuardBanner(ai) {
    const banner = document.getElementById('ai-sensor-guard-banner');
    const titleEl = document.getElementById('ai-sensor-guard-title');
    const detailEl = document.getElementById('ai-sensor-guard-detail');
    if (!banner) return;

    const sg = ai?.sensor_guard && typeof ai.sensor_guard === 'object' ? ai.sensor_guard : null;
    const anom =
      ai?.anomaly_detection && typeof ai.anomaly_detection === 'object'
        ? ai.anomaly_detection
        : null;
    const isAnomaly = Boolean(anom?.is_anomaly === true || (sg && sg.is_valid_soil === false));

    if (!isAnomaly) {
      banner.hidden = true;
      return;
    }

    const rawStatus = String(sg?.status || anom?.guard_status || '').toUpperCase();
    const friendlyTitle =
      SENSOR_GUARD_LABELS_VI[rawStatus] || 'Tín hiệu cảm biến bất thường cần kiểm tra lại';
    const parts = [];
    if (sg && Number.isFinite(Number(sg.window_size)) && Number(sg.window_size) >= 2) {
      const confPct = Number.isFinite(Number(sg.confidence))
        ? ` (độ tin cậy ${Math.round(Number(sg.confidence) * 100)}%)`
        : '';
      parts.push(`Phát hiện trên chuỗi ${Math.round(Number(sg.window_size))} mẫu đo${confPct}.`);
    }
    parts.push(
      'Vui lòng kiểm tra kết nối đầu dò, rút que cắm lại vị trí khác và đo lại trước khi tưới hoặc bón phân.'
    );

    if (titleEl) titleEl.textContent = friendlyTitle;
    if (detailEl) detailEl.textContent = parts.join(' ');
    banner.hidden = false;
  }

  function renderNpkLockBanner(ai) {
    const banner = document.getElementById('ai-npk-lock-banner');
    const textEl = document.getElementById('ai-npk-lock-text');
    if (!banner || !textEl) return;

    const facts =
      ai?.diagnostic_facts && typeof ai.diagnostic_facts === 'object' ? ai.diagnostic_facts : null;
    const stage =
      ai?.stage_soil_analysis && typeof ai.stage_soil_analysis === 'object'
        ? ai.stage_soil_analysis
        : null;
    const locked = Boolean(facts?.npk_locked === true || stage?.npk_locked === true);

    if (!locked) {
      banner.hidden = true;
      textEl.textContent = '';
      return;
    }

    if (stage?.npk_lock_reason_vi) {
      textEl.textContent = stage.npk_lock_reason_vi;
    } else {
      const codes = Array.isArray(facts?.npk_lock_reason_codes)
        ? facts.npk_lock_reason_codes
        : [];
      const reasons = codes
        .map((c) => NPK_LOCK_REASON_LABELS_VI[c])
        .filter(Boolean);
      textEl.textContent =
        reasons.length > 0
          ? `Tạm khóa bón phân NPK vì ${reasons.join('; ')}. Hãy xử lý nguyên nhân gốc trước khi bón phân.`
          : 'Tạm khóa bón phân NPK cho đến khi xử lý xong yếu tố giới hạn của đất.';
    }
    banner.hidden = false;
  }

  function renderMeasurementMetadata(ai) {
    const advEl = document.getElementById('ai-confidence-advisory');
    if (advEl) {
      const advText =
        typeof ai?.confidence_advisory_vi === 'string'
          ? ai.confidence_advisory_vi.trim()
          : '';
      if (advText) {
        const texOv = ai?.soil_hydraulics?.env_context?.soil_texture_override;
        const displayAdv = texOv
          ? advText.replace(`(${texOv})`, `(${getSoilPresetLabelVi(texOv)})`)
          : advText;
        advEl.textContent = displayAdv;
        advEl.hidden = false;
      } else {
        advEl.hidden = true;
        advEl.textContent = '';
      }
    }

    const detailsEl = document.getElementById('ai-meas-meta-details');
    const bodyEl = document.getElementById('ai-meas-meta-body');
    if (!detailsEl || !bodyEl) return;

    const mm =
      ai?.measurement_metadata && typeof ai.measurement_metadata === 'object'
        ? ai.measurement_metadata
        : null;
    if (!mm) {
      detailsEl.hidden = true;
      detailsEl.open = false;
      bodyEl.innerHTML = '';
      return;
    }

    const sensor = mm.sensor_in_situ && typeof mm.sensor_in_situ === 'object' ? mm.sensor_in_situ : {};
    const priors = mm.map_priors && typeof mm.map_priors === 'object' ? mm.map_priors : {};
    const lab = mm.lab_verified && typeof mm.lab_verified === 'object' ? mm.lab_verified : {};

    const dryRiskHtml = sensor.dry_soil_ec_artifact_risk
      ? '<div><strong>Cảnh báo đo lúc đất khô:</strong> Độ ẩm đang rất thấp nên chỉ số độ dẫn điện có thể tụt thấp hơn thực tế; nên tưới ẩm ổn định rồi đo đối chiếu lại.</div>'
      : '';
    const texSrcText =
      priors.texture_source === 'field_override' && priors.soil_texture_override
        ? `Đã chọn loại đất thực địa (${getSoilPresetLabelVi(priors.soil_texture_override)})`
        : 'Tự động theo nền đất khu vực';
    const distText =
      priors.distance_km != null && Number.isFinite(Number(priors.distance_km))
        ? ` · cách tâm lưới ${Number(priors.distance_km).toFixed(1)} km`
        : '';
    const npkLabText = lab.npk_is_lab_verified
      ? 'Đã xác thực bằng mẫu phòng thí nghiệm'
      : 'Chưa có mẫu phòng thí nghiệm (chỉ số NPK trên que đo chỉ mang tính tham khảo)';
    const soilOvText = lab.soil_texture_overridden ? 'Đã chọn thủ công' : 'Tự động theo vị trí';

    bodyEl.innerHTML = `
      <div><strong>1. Cảm biến đo tại chỗ:</strong> ${SD.escapeHtml(sensor.vwc_note_vi || '')} ${SD.escapeHtml(sensor.ec_note_vi || '')}</div>
      ${dryRiskHtml}
      <div><strong>2. Nền đất tham chiếu:</strong> ${SD.escapeHtml(texSrcText)}${SD.escapeHtml(distText)}. ${SD.escapeHtml(priors.note_vi || '')}</div>
      <div><strong>3. Xác thực bổ sung:</strong> Mẫu phân tích NPK: ${SD.escapeHtml(npkLabText)} · Loại đất: ${SD.escapeHtml(soilOvText)}.</div>
    `;
    detailsEl.hidden = false;
  }

  function renderTargetCropEvaluation(tce) {
    const card = document.getElementById('ai-target-crop-card');
    if (!card) return;
    if (!tce || !tce.crop_vi) {
      card.hidden = true;
      return;
    }
    const titleEl = document.getElementById('ai-target-crop-title');
    const pctEl = document.getElementById('ai-target-crop-pct');
    const tierEl = document.getElementById('ai-target-crop-tier');
    const advEl = document.getElementById('ai-target-crop-advisory');

    const tier = String(tce.recommendation_tier || 'MODERATE_SUITABILITY').toUpperCase();
    const pct = Number.isFinite(Number(tce.confidence_percent))
      ? Math.max(0, Math.min(100, Number(tce.confidence_percent)))
      : 0;
    card.className = 'surface-card ai-target-crop-card';
    if (
      tier === 'HIGH_SUITABILITY' ||
      tier === 'SUITABLE' ||
      (tce.recommended === true &&
        tier !== 'MODERATE_SUITABILITY' &&
        tier !== 'SUITABLE_WITH_ADJUSTMENT' &&
        pct >= 75)
    ) {
      // default optimal (green)
    } else if (
      tier === 'MODERATE_SUITABILITY' ||
      tier === 'SUITABLE_WITH_ADJUSTMENT' ||
      tce.recommended === true
    ) {
      card.classList.add('tier-warn');
    } else {
      card.classList.add('tier-danger');
    }
    if (titleEl) {
      titleEl.textContent = `${tce.crop_vi}${tce.tier_label_vi ? ` · ${tce.tier_label_vi}` : ''}`;
    }
    if (pctEl) pctEl.textContent = `${pct.toFixed(1)}%`;
    if (tierEl) tierEl.textContent = 'Phù hợp';
    if (advEl) advEl.textContent = tce.advisory_vi || '';
    card.hidden = false;
  }

  function renderAIDiagnostic(data) {
    bindProviderControls();
    latestDiagnosticData = data;
    const errorBox = document.getElementById('ai-error-box');
    const sgBanner = document.getElementById('ai-sensor-guard-banner');
    const diagBody = document.getElementById('ai-diag-body');
    const actionSection = document.getElementById('ai-action-crops-section');
    const deepAnalysis = document.getElementById('ai-deep-analysis');
    const stageCard = document.getElementById('ai-stage-analysis-card');
    const targetCropCard = document.getElementById('ai-target-crop-card');
    const compareSection = document.getElementById('ai-compare-section');
    const geminiPlaceholder = document.getElementById('ai-gemini-placeholder');
    const providerBar = document.getElementById('ai-provider-switcher');
    const metaText = document.getElementById('ai-meta-text');
    const wBadge = document.getElementById('ai-weather-badge');
    const wText = document.getElementById('ai-weather-text');
    const internalAi = data?.ai_evaluation;
    if (!internalAi) return;

    updateGeminiStatusBar(data);
    if (String(data?.gemini_meta?.status || '').toUpperCase() === 'PENDING') {
      scheduleGeminiPoll(data.device_id);
    } else {
      clearGeminiPoll();
    }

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

    if (internalAi.is_hardware_error) {
      if (providerBar) providerBar.hidden = true;
      if (sgBanner) sgBanner.hidden = true;
      if (compareSection) compareSection.hidden = true;
      if (geminiPlaceholder) geminiPlaceholder.hidden = true;
      if (stageCard) stageCard.hidden = true;
      if (targetCropCard) targetCropCard.hidden = true;
      if (errorBox) errorBox.style.display = 'flex';
      if (diagBody) diagBody.style.display = 'none';
      if (actionSection) actionSection.style.display = 'none';
      if (deepAnalysis) deepAnalysis.style.display = 'none';
      if (metaText) metaText.textContent = 'Phát hiện sự cố cảm biến RS485 (Lớp 0)';
      const reasonsList = document.getElementById('ai-error-reasons');
      if (reasonsList) {
        reasonsList.innerHTML = (internalAi.fault_reasons || [])
          .map((r) => `<li>${SD.escapeHtml(r)}</li>`)
          .join('');
      }
      return;
    }

    if (providerBar) providerBar.hidden = false;
    if (errorBox) errorBox.style.display = 'none';

    if (activeProviderMode === 'compare') {
      if (sgBanner) sgBanner.hidden = true;
      if (diagBody) diagBody.style.display = 'none';
      if (stageCard) stageCard.hidden = true;
      if (targetCropCard) targetCropCard.hidden = true;
      if (actionSection) actionSection.style.display = 'none';
      if (deepAnalysis) deepAnalysis.style.display = 'none';
      if (geminiPlaceholder) geminiPlaceholder.hidden = true;
      renderComparisonView(data);
      return;
    }

    if (compareSection) compareSection.hidden = true;

    const ai = activeProviderMode === 'gemini' ? data.gemini_evaluation : internalAi;
    if (activeProviderMode === 'gemini' && !ai) {
      if (sgBanner) sgBanner.hidden = true;
      if (diagBody) diagBody.style.display = 'none';
      if (stageCard) stageCard.hidden = true;
      if (targetCropCard) targetCropCard.hidden = true;
      if (actionSection) actionSection.style.display = 'none';
      if (deepAnalysis) deepAnalysis.style.display = 'none';
      renderGeminiPlaceholder(data);
      return;
    }

    if (geminiPlaceholder) geminiPlaceholder.hidden = true;
    if (diagBody) diagBody.style.display = '';
    if (actionSection) actionSection.style.display = '';
    if (deepAnalysis) deepAnalysis.style.display = '';

    renderSensorGuardBanner(activeProviderMode === 'gemini' ? null : ai);

    const meta = ai.analysis_meta || {};
    const sampleCount = meta.sample_count || data.sample_count || 1;
    const timeStr = formatAITime(meta.analyzed_at || data.measured_at || new Date());
    if (metaText) {
      metaText.textContent =
        activeProviderMode === 'gemini'
          ? `Gemini AI (${data.gemini_meta?.model || meta.model || 'Gemini'}) · ${timeStr}`
          : `Trung vị ${sampleCount} mẫu lúc ${timeStr}`;
    }

    const health = ai.soil_health || {};
    const rawScore = Number(health.health_score ?? 50);
    const score = Math.max(0, Math.min(100, Math.round(rawScore)));
    const scoreRing = document.getElementById('ai-score-ring');
    const scoreArc = document.getElementById('ai-score-arc');
    const scoreNum = document.getElementById('ai-score-num');
    if (scoreNum) scoreNum.textContent = String(score);

    const ringClass = resolveScoreRingClass(score, ai.risk_level);
    if (scoreRing) {
      scoreRing.className = `ai-score-ring ${ringClass}`;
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
      riskTag.textContent = humanizeSensorGuardText(
        ai.primary_risk || health.label_vi || 'Thổ nhưỡng ổn định'
      );
    }

    const anomalyPill = document.getElementById('ai-anomaly-pill');
    const anomalyText = document.getElementById('ai-anomaly-text');
    if (anomalyPill && anomalyText) {
      if (ai.anomaly_detection?.is_anomaly === true) {
        anomalyPill.style.display = 'inline-flex';
        const rawGuard = String(
          ai.sensor_guard?.status || ai.anomaly_detection?.guard_status || ''
        ).toUpperCase();
        anomalyText.textContent =
          SENSOR_GUARD_LABELS_VI[rawGuard] || 'Cảnh báo bất thường tín hiệu cảm biến';
      } else {
        anomalyPill.style.display = 'none';
      }
    }

    const titleEl = document.getElementById('ai-overall-title');
    const healthLabelEl = document.getElementById('ai-health-label-vi');
    const summaryEl = document.getElementById('ai-overall-summary');
    const overallTitle = humanizeSensorGuardText(
      ai.overall_title || 'Đánh giá thổ nhưỡng tổng thể'
    );
    if (titleEl) titleEl.textContent = overallTitle;
    if (healthLabelEl) {
      const lbl = typeof health.label_vi === 'string' ? health.label_vi.trim() : '';
      if (lbl && lbl !== overallTitle) {
        healthLabelEl.textContent = lbl;
        healthLabelEl.className = 'ai-health-label-vi';
        if (ringClass === 'score-low') healthLabelEl.classList.add('tone-danger');
        else if (ringClass === 'score-mid') healthLabelEl.classList.add('tone-warn');
        healthLabelEl.hidden = false;
      } else {
        healthLabelEl.hidden = true;
        healthLabelEl.textContent = '';
      }
    }
    if (summaryEl) summaryEl.textContent = humanizeSensorGuardText(ai.overall_summary || '');

    renderNpkLockBanner(ai);
    renderMeasurementMetadata(activeProviderMode === 'gemini' ? null : ai);
    renderSoilProfile(ai.soil_profile);
    renderStageAnalysis(
      ai.stage_soil_analysis,
      ai.active_season || internalAi.active_season,
      ai.soil_hydraulics || internalAi.soil_hydraulics
    );
    renderTargetCropEvaluation(ai.target_crop_evaluation || null);
    renderPillars(ai.pillars || []);

    const shapFactors =
      activeProviderMode === 'gemini'
        ? []
        : (health && (health.top_influencing_factors || health.shap_top_factors)) ||
          ai.shap_top_factors ||
          [];
    renderShapFactors(shapFactors);
    renderCropList(ai.crop_recommendations || [], ai.crop_prerequisite_note);
    renderActionPlan(ai.action_plan || []);
    syncMoistureMetricBadgeWithAI(internalAi);
  }

  function syncMoistureMetricBadgeWithAI(internalAi) {
    const badgeEl = document.getElementById('badge-moisture');
    if (!badgeEl || !internalAi || internalAi.is_hardware_error) return;
    const stage = internalAi.stage_soil_analysis;
    const hyd = internalAi.soil_hydraulics;
    const facts = internalAi.diagnostic_facts || (stage && stage.diagnostic_facts) || {};
    const mCond = String(facts.moisture_condition || '').toUpperCase();

    if (stage && Array.isArray(stage.parameter_checks)) {
      const mCheck = stage.parameter_checks.find(
        (c) => c && (c.key === 'moisture_paw' || c.key === 'moisture')
      );
      if (mCheck) {
        const st = String(mCheck.status || '').toUpperCase();
        if (st === 'OPTIMAL') {
          badgeEl.className = 'metric-badge badge-optimal';
          badgeEl.textContent = 'Tối ưu';
          return;
        }
        if (st === 'WARNING') {
          badgeEl.className = 'metric-badge badge-warning';
          badgeEl.textContent = mCond === 'EXCESS_WET' ? 'Ẩm cao' : 'Hơi khô';
          return;
        }
        if (st === 'RISK') {
          badgeEl.className = 'metric-badge badge-danger';
          badgeEl.textContent = mCond === 'EXCESS_WET' ? 'Dư ẩm' : 'Đất khô';
          return;
        }
      }
    }

    if (hyd && hyd.moisture_status) {
      const ms = String(hyd.moisture_status).toUpperCase();
      if (ms === 'OPTIMAL') {
        badgeEl.className = 'metric-badge badge-optimal';
        badgeEl.textContent = 'Lý tưởng';
      } else if (ms === 'WATER_DEFICIT') {
        badgeEl.className = 'metric-badge badge-warning';
        badgeEl.textContent = 'Hơi khô';
      } else if (ms === 'DROUGHT_STRESS') {
        badgeEl.className = 'metric-badge badge-danger';
        badgeEl.textContent = 'Đất khô';
      } else if (ms === 'EXCESS_WET') {
        badgeEl.className = 'metric-badge badge-warning';
        badgeEl.textContent = 'Ẩm cao';
      }
    }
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
      const hasTargetRange =
        stage.target_moisture_min_pct != null && stage.target_moisture_max_pct != null;
      const tMin = hasTargetRange ? Number(stage.target_moisture_min_pct).toFixed(0) : null;
      const tMax = hasTargetRange ? Number(stage.target_moisture_max_pct).toFixed(0) : null;
      const hasPaw = stage.paw_pct != null && Number.isFinite(Number(stage.paw_pct));
      const envCtx = hydraulics?.env_context && typeof hydraulics.env_context === 'object' ? hydraulics.env_context : null;
      const texSourceTag =
        envCtx && envCtx.texture_source === 'field_override' && envCtx.soil_texture_override
          ? ` · Đất thực địa: ${getSoilPresetLabelVi(envCtx.soil_texture_override)}`
          : envCtx
            ? ' · Tự động theo vị trí'
            : '';
      const targetPart = hasTargetRange
        ? ` · Mục tiêu ẩm giai đoạn: ${tMin}–${tMax}%${hasPaw ? ` (${Math.round(Number(stage.paw_pct))}% nước hữu hiệu AWC)` : ''}`
        : '';
      hydEl.textContent = `Nền ${tex} (FC ${fc}% / WP ${wp}%)${texSourceTag}${targetPart}`;
    }

    if (suggEl) {
      const sugg = stage.stage_suggestion;
      const suggTextEl = document.getElementById('ai-stage-suggestion-text');
      const suggBtn = document.getElementById('btn-stage-suggestion-apply');
      if (sugg && sugg.note_vi) {
        const isConflict = sugg.conflict_type === 'AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE';
        suggEl.hidden = false;
        suggEl.classList.toggle('is-conflict', isConflict);
        const prefix = isConflict ? 'Cảnh báo tuổi cây: ' : 'Gợi ý theo ngày trồng: ';
        if (suggTextEl) suggTextEl.textContent = `${prefix}${sugg.note_vi}`;
        else suggEl.textContent = `${prefix}${sugg.note_vi}`;
        latestSuggestedStage = sugg.suggested_stage || null;
        if (suggBtn) {
          const z = getSelectedZoneObj();
          const canApply = Boolean(latestSuggestedStage && z && z.active_season);
          suggBtn.hidden = !canApply;
          if (canApply) {
            suggBtn.textContent = `Chuyển sang ${sugg.suggested_stage_vi || latestSuggestedStage}`;
          }
        }
      } else {
        latestSuggestedStage = null;
        suggEl.hidden = true;
        suggEl.classList.remove('is-conflict');
        if (suggTextEl) suggTextEl.textContent = '';
        if (suggBtn) suggBtn.hidden = true;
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

  function syncZoneSoilTypeSelect(zoneObj) {
    const soilSel = document.getElementById('ai-zone-soil-type-select');
    if (!soilSel) return;
    if (!zoneObj) {
      soilSel.hidden = true;
      return;
    }
    const presets =
      cachedSoilPresets.length > 0
        ? cachedSoilPresets
        : Object.keys(FALLBACK_SOIL_PRESET_LABELS).map((id) => ({
            id,
            label_vi: FALLBACK_SOIL_PRESET_LABELS[id],
          }));

    const rawSoil = zoneObj.soil_type ? String(zoneObj.soil_type).trim() : '';
    const resolvedId = rawSoil ? resolveSoilPresetId(rawSoil) : null;
    const isUnknownLegacy = Boolean(rawSoil && !resolvedId);

    const options = [
      '<option value="">Loại đất: Tự động theo vị trí</option>',
      ...presets.map(
        (p) =>
          `<option value="${SD.escapeHtml(p.id)}">Loại đất: ${SD.escapeHtml(p.label_vi)}</option>`
      ),
    ];
    if (isUnknownLegacy) {
      options.push(
        `<option value="${SD.escapeHtml(rawSoil)}">Loại đất: ${SD.escapeHtml(rawSoil)} (giá trị cũ)</option>`
      );
    }
    soilSel.innerHTML = options.join('');
    soilSel.value = resolvedId || (isUnknownLegacy ? rawSoil : '');
    soilSel.hidden = false;
  }

  function syncSeasonPlantedYearUi() {
    const cropId = (document.getElementById('season-new-crop')?.value || '').trim();
    const cropObj = cachedCrops.find((c) => c.crop_id === cropId) || null;
    const isPerennial = Boolean(cropObj && cropObj.is_perennial === true);
    const yearWrap = document.getElementById('season-new-year-wrap');
    const useYearChk = document.getElementById('season-use-year-only');
    const yearInput = document.getElementById('season-new-year');
    const dateInput = document.getElementById('season-new-planted');
    const curYear = new Date().getFullYear();

    if (dateInput) {
      dateInput.min = '1970-01-01';
      dateInput.max = new Date().toISOString().slice(0, 10);
    }
    if (yearInput) {
      yearInput.max = String(curYear);
    }
    if (!yearWrap) return;

    if (!isPerennial) {
      yearWrap.hidden = true;
      if (useYearChk) useYearChk.checked = false;
      if (yearInput) yearInput.hidden = true;
      if (dateInput) dateInput.hidden = false;
      return;
    }

    yearWrap.hidden = false;
    const yearOnly = Boolean(useYearChk && useYearChk.checked);
    if (yearInput) yearInput.hidden = !yearOnly;
    if (dateInput) dateInput.hidden = yearOnly;
  }

  function syncSeasonBarUi() {
    const zoneSel = document.getElementById('ai-zone-select');
    const pill = document.getElementById('ai-season-status-pill');
    const stageSel = document.getElementById('ai-stage-select');
    const btnApply = document.getElementById('btn-season-apply-stage');
    const btnComplete = document.getElementById('btn-season-complete');
    const btnDeleteZone = document.getElementById('btn-zone-delete');
    if (zoneSel && selectedZoneId != null) {
      zoneSel.value = String(selectedZoneId);
    }
    const z = getSelectedZoneObj();
    syncZoneSoilTypeSelect(z);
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
    if (btnDeleteZone) btnDeleteZone.hidden = !z;
  }

  async function loadSeasonMetadataAndZones() {
    const myEpoch = sessionEpoch;
    try {
      const [zonesRes, stagesRes, cropsRes] = await Promise.all([
        SD.authFetch('/api/v1/farms/zones'),
        cachedStages.length ? Promise.resolve(null) : SD.authFetch('/api/v1/soil-ai/stages'),
        cachedCrops.length ? Promise.resolve(null) : SD.authFetch('/api/v1/soil-ai/crops'),
      ]);
      if (myEpoch !== sessionEpoch) return;
      if (zonesRes && zonesRes.ok) {
        const loadedZones = await zonesRes.json();
        if (myEpoch !== sessionEpoch) return;
        cachedZones = Array.isArray(loadedZones) ? loadedZones : [];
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
        if (Array.isArray(body.soil_texture_presets) && body.soil_texture_presets.length > 0) {
          cachedSoilPresets = body.soil_texture_presets;
        }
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
          cSel.innerHTML =
            '<option value="">-- Chọn loại cây để mở vụ --</option>' +
            cachedCrops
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
    const soilTypeSel = document.getElementById('ai-zone-soil-type-select');
    const btnApplyStage = document.getElementById('btn-season-apply-stage');
    const btnSuggApply = document.getElementById('btn-stage-suggestion-apply');
    const btnOpenForm = document.getElementById('btn-season-open-form');
    const cropSelNew = document.getElementById('season-new-crop');
    const useYearChk = document.getElementById('season-use-year-only');
    const btnCreateSubmit = document.getElementById('btn-season-create-submit');
    const btnCreateCancel = document.getElementById('btn-season-create-cancel');
    const btnComplete = document.getElementById('btn-season-complete');
    const btnCompare = document.getElementById('btn-season-compare');
    const btnCompareClose = document.getElementById('btn-season-compare-close');
    const btnDeleteZone = document.getElementById('btn-zone-delete');

    if (zoneSel) {
      zoneSel.addEventListener('change', async () => {
        selectedZoneId = zoneSel.value ? Number(zoneSel.value) : null;
        syncSeasonBarUi();
        const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
        if (devId) await fetchAIDiagnostic(devId);
      });
    }

    if (soilTypeSel) {
      soilTypeSel.addEventListener('change', async () => {
        const z = getSelectedZoneObj();
        if (!z) return;
        const nextVal = soilTypeSel.value || '';
        try {
          showSeasonMsg('Đang cập nhật loại đất cho lô vườn...', false);
          const res = await SD.authFetch(`/api/v1/farms/zones/${encodeURIComponent(z.id)}`, {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ soil_type: nextVal }),
          });
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || 'Không thể cập nhật loại đất');
          }
          const updatedZone = await res.json();
          cachedZones = cachedZones.map((item) =>
            String(item.id) === String(z.id)
              ? { ...item, soil_type: updatedZone.soil_type }
              : item
          );
          syncSeasonBarUi();
          const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
          if (devId) await fetchAIDiagnostic(devId);
          showSeasonMsg(
            `Đã cập nhật loại đất sang «${getSoilPresetLabelVi(updatedZone.soil_type)}» và làm mới chẩn đoán AI.`,
            false
          );
        } catch (err) {
          syncSeasonBarUi();
          showSeasonMsg(err.message || 'Lỗi cập nhật loại đất', true);
        }
      });
    }

    async function applyStageTransition(targetStage) {
      const z = getSelectedZoneObj();
      if (!z || !z.active_season || !targetStage) return;
      try {
        showSeasonMsg('Đang cập nhật giai đoạn...', false);
        const res = await SD.authFetch(
          `/api/v1/farms/zones/${z.id}/seasons/${z.active_season.id}/stage`,
          {
            method: 'PATCH',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ stage: targetStage }),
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
    }

    if (btnApplyStage) {
      btnApplyStage.addEventListener('click', async () => {
        const stageSel = document.getElementById('ai-stage-select');
        if (!stageSel) return;
        await applyStageTransition(stageSel.value);
      });
    }

    if (btnSuggApply) {
      btnSuggApply.addEventListener('click', async () => {
        if (!latestSuggestedStage) return;
        await applyStageTransition(latestSuggestedStage);
      });
    }

    if (cropSelNew) {
      cropSelNew.addEventListener('change', syncSeasonPlantedYearUi);
    }
    if (useYearChk) {
      useYearChk.addEventListener('change', syncSeasonPlantedYearUi);
    }

    if (btnOpenForm) {
      btnOpenForm.addEventListener('click', () => {
        const panel = document.getElementById('season-create-panel');
        if (!panel) return;
        panel.hidden = !panel.hidden;
        const z = getSelectedZoneObj();
        const cropSel = document.getElementById('season-new-crop');
        if (cropSel) cropSel.value = z?.crop_type || '';
        syncSeasonPlantedYearUi();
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
        const cropId = (document.getElementById('season-new-crop')?.value || '').trim();
        if (!cropId) {
          showSeasonMsg('Vui lòng chọn loại cây trồng trước khi mở vụ mùa.', true);
          return;
        }
        const stage = document.getElementById('season-new-stage')?.value || 'seedling';
        const name = document.getElementById('season-new-name')?.value?.trim() || null;
        const cropObj = cachedCrops.find((c) => c.crop_id === cropId) || null;
        const useYearOnly = Boolean(
          cropObj?.is_perennial === true &&
            document.getElementById('season-use-year-only')?.checked
        );
        let plantedAtIso = null;
        if (useYearOnly) {
          const rawYear = (document.getElementById('season-new-year')?.value || '').trim();
          if (rawYear) {
            const yr = Number.parseInt(rawYear, 10);
            const curYr = new Date().getFullYear();
            if (!Number.isFinite(yr) || yr < 1970 || yr > curYr) {
              showSeasonMsg(`Năm trồng phải nằm trong khoảng 1970–${curYr}.`, true);
              return;
            }
            plantedAtIso = `${yr}-01-01T00:00:00Z`;
          }
        } else {
          const plantedDate = document.getElementById('season-new-planted')?.value || '';
          plantedAtIso = plantedDate ? `${plantedDate}T00:00:00Z` : null;
        }
        const payload = {
          crop_id: cropId,
          current_stage: stage,
          season_name: name,
          variety: null,
          planted_at: plantedAtIso,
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

    if (btnDeleteZone) {
      btnDeleteZone.addEventListener('click', async () => {
        const z = getSelectedZoneObj();
        if (!z) return;
        if (!window.confirm(`Xóa lô "${z.name}" và các vụ mùa thuộc lô? Dữ liệu đo lịch sử vẫn được giữ lại.`)) {
          return;
        }
        try {
          showSeasonMsg('Đang xóa lô vườn...', false);
          const res = await SD.authFetch(`/api/v1/farms/zones/${encodeURIComponent(z.id)}`, {
            method: 'DELETE',
          });
          if (!res.ok) {
            const errBody = await res.json().catch(() => ({}));
            throw new Error(errBody.detail || 'Không thể xóa lô vườn');
          }
          selectedZoneId = null;
          await loadSeasonMetadataAndZones();
          if (SD.map && typeof SD.map.loadZonesDropdown === 'function') {
            SD.map.loadZonesDropdown();
          }
          const devId = SD.getActiveDeviceId && SD.getActiveDeviceId();
          if (devId) await fetchAIDiagnostic(devId);
          showSeasonMsg(`Đã xóa lô "${z.name}".`, false);
        } catch (err) {
          showSeasonMsg(err.message || 'Lỗi xóa lô vườn', true);
        }
      });
    }
  }

  function clearDiagnosticView() {
    clearGeminiPoll();
    clearGeminiCooldown();
    showGeminiFeedback('', false);
    latestDiagnosticData = null;
    latestActionSteps = [];
    latestSuggestedStage = null;
    completedActionSteps.clear();
    isRetryingGemini = false;

    const sgBanner = document.getElementById('ai-sensor-guard-banner');
    if (sgBanner) sgBanner.hidden = true;
    const healthLabelEl = document.getElementById('ai-health-label-vi');
    if (healthLabelEl) {
      healthLabelEl.hidden = true;
      healthLabelEl.textContent = '';
    }
    const npkBanner = document.getElementById('ai-npk-lock-banner');
    if (npkBanner) npkBanner.hidden = true;
    const confAdv = document.getElementById('ai-confidence-advisory');
    if (confAdv) {
      confAdv.hidden = true;
      confAdv.textContent = '';
    }
    const mmDetails = document.getElementById('ai-meas-meta-details');
    if (mmDetails) {
      mmDetails.hidden = true;
      mmDetails.open = false;
    }
    const mmBody = document.getElementById('ai-meas-meta-body');
    if (mmBody) mmBody.innerHTML = '';
    const targetCropCard = document.getElementById('ai-target-crop-card');
    if (targetCropCard) targetCropCard.hidden = true;

    const stageCard = document.getElementById('ai-stage-analysis-card');
    if (stageCard) stageCard.hidden = true;
    const checksGrid = document.getElementById('ai-stage-checks-grid');
    if (checksGrid) checksGrid.innerHTML = '';
    const warnEl = document.getElementById('ai-stage-warnings');
    if (warnEl) {
      warnEl.hidden = true;
      warnEl.innerHTML = '';
    }
    const suggEl = document.getElementById('ai-stage-suggestion');
    if (suggEl) {
      suggEl.hidden = true;
      suggEl.classList.remove('is-conflict');
    }
    const suggTextEl = document.getElementById('ai-stage-suggestion-text');
    if (suggTextEl) suggTextEl.textContent = '';
    const suggBtn = document.getElementById('btn-stage-suggestion-apply');
    if (suggBtn) suggBtn.hidden = true;
    const hydEl = document.getElementById('ai-stage-hydraulics');
    if (hydEl) hydEl.textContent = '';
    const npkNoteEl = document.getElementById('ai-stage-npk-note');
    if (npkNoteEl) npkNoteEl.textContent = '';

    const providerBar = document.getElementById('ai-provider-switcher');
    if (providerBar) providerBar.hidden = true;
    const compareSection = document.getElementById('ai-compare-section');
    if (compareSection) {
      compareSection.hidden = true;
      compareSection.innerHTML = '';
    }
    const geminiPlaceholder = document.getElementById('ai-gemini-placeholder');
    if (geminiPlaceholder) geminiPlaceholder.hidden = true;
    const statusPill = document.getElementById('ai-gemini-status-pill');
    if (statusPill) {
      statusPill.className = 'metric-badge badge-neutral';
      statusPill.textContent = 'Gemini AI: Chưa có dữ liệu';
    }
    const retryBtn = document.getElementById('btn-retry-gemini');
    if (retryBtn) retryBtn.hidden = true;
    const dot = document.getElementById('ai-gemini-dot');
    if (dot) dot.hidden = true;

    renderSoilProfile(null);
  }

  function resetState() {
    sessionEpoch += 1;
    cachedZones = [];
    selectedZoneId = null;
    clearDiagnosticView();

    const zoneSel = document.getElementById('ai-zone-select');
    if (zoneSel) {
      zoneSel.innerHTML = '<option value="">-- Chưa có lô vườn --</option>';
    }
    const createPanel = document.getElementById('season-create-panel');
    if (createPanel) createPanel.hidden = true;
    const comparePanel = document.getElementById('season-compare-panel');
    if (comparePanel) comparePanel.hidden = true;
    const compareTbody = document.getElementById('season-compare-tbody');
    if (compareTbody) compareTbody.innerHTML = '';
    const compareTrends = document.getElementById('season-compare-trends');
    if (compareTrends) compareTrends.innerHTML = '';
    showSeasonMsg('', false);
    syncSeasonBarUi();
  }

  async function fetchAIDiagnostic(deviceId) {
    if (!deviceId) {
      clearDiagnosticView();
      return;
    }
    const myEpoch = sessionEpoch;
    bindSeasonControls();
    if (cachedZones.length === 0) {
      await loadSeasonMetadataAndZones();
      if (myEpoch !== sessionEpoch) return;
    }
    try {
      const qs = selectedZoneId != null ? `?zone_id=${encodeURIComponent(selectedZoneId)}` : '';
      const aiRes = await SD.authFetch(
        `/api/v1/recommendations/${encodeURIComponent(deviceId)}${qs}`
      );
      if (myEpoch !== sessionEpoch) return;
      const aiData = await aiRes.json().catch(() => null);
      if (!aiRes.ok || !aiData || aiData.status === 'NO_DATA') {
        clearDiagnosticView();
        return;
      }
      renderAIDiagnostic(aiData);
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
    setProviderMode,
    retryGeminiAnalysis,
    clearDiagnosticView,
    resetState,
  };

  SD.ai = api;
  SD.registerModule('ai', api);
  window.reanalyzeAI = reanalyzeAI;
})();
