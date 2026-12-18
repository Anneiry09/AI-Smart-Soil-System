(function () {
  'use strict';

  const SD = window.SoilDashboard;
  let envChart = null;
  let chemChart = null;
  let lastSeenMedianId = null;
  let lastControlMode = 'OFF';
  let wasMeasuring = false;
  let activeGpsSession = null;
  let lastRenderedCtrl = null;

  const DRAFT_FALLBACK_TIMEOUT_MS = 38000;
  const MAX_AUTO_GPS_ACCURACY_M = 25.0;

  function fl() {
    return SD.farmerLabels || {};
  }

  function isLikelyDesktopBrowser() {
    try {
      if (window.matchMedia && window.matchMedia('(pointer: coarse)').matches) {
        return false;
      }
      if (/Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '')) {
        return false;
      }
    } catch (_) {}
    return true;
  }

  function getNoGpsHintForCap(cap) {
    const labels = fl();
    if (cap && cap.reason === 'permission_denied') {
      return labels.MOBILE_NO_GPS_HINT || 'Chưa bật quyền định vị.';
    }
    if (!isLikelyDesktopBrowser()) {
      return labels.MOBILE_NO_GPS_HINT || 'Chưa bật quyền định vị.';
    }
    return labels.DESKTOP_NO_GPS_HINT || 'Máy tính không tự định vị được. Đo xong bạn bấm chọn vị trí trên ảnh vườn.';
  }

  function getSelectedZoneId() {
    const zoneVal = document.getElementById('geo-zone-select')?.value;
    const zoneId = zoneVal ? parseInt(zoneVal, 10) : null;
    return Number.isInteger(zoneId) ? zoneId : null;
  }

  // Giữ helper tương thích ngược (không gọi trong POST /control để tránh chặn lệnh hoặc lấy tọa độ IP)
  function captureBrowserLocation(timeoutMs = 5000) {
    const isSecureContext =
      window.location.protocol === 'https:' ||
      window.location.hostname === 'localhost' ||
      window.location.hostname === '127.0.0.1';

    if (!isSecureContext || !navigator.geolocation) {
      return Promise.resolve({
        ok: false,
        reason: getNoGpsHintForCap({ reason: 'insecure_context' }),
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
          reason: getNoGpsHintForCap({ reason: 'timeout' }),
        });
      }, timeoutMs + 1000);

      try {
        navigator.geolocation.getCurrentPosition(
          (pos) => {
            const rawAcc = pos?.coords?.accuracy;
            const accuracy = Number.isFinite(rawAcc) && rawAcc >= 0 ? rawAcc : null;
            if (accuracy == null || accuracy > MAX_AUTO_GPS_ACCURACY_M) {
              finish({
                ok: false,
                reason: getNoGpsHintForCap({ reason: 'weak' }),
              });
              return;
            }
            finish({
              ok: true,
              latitude: pos.coords.latitude,
              longitude: pos.coords.longitude,
              location_accuracy_m: accuracy,
              location_source: 'gps_web',
            });
          },
          () => {
            finish({ ok: false, reason: getNoGpsHintForCap({ reason: 'permission_denied' }) });
          },
          {
            enableHighAccuracy: true,
            timeout: timeoutMs,
            maximumAge: 0,
          }
        );
      } catch (_) {
        finish({ ok: false, reason: getNoGpsHintForCap({ reason: 'unsupported' }) });
      }
    });
  }

  function stopContinuousLocationSync() {
    if (activeGpsSession && activeGpsSession.mode === 'CONTINUOUS') {
      stopActiveGpsSession();
    }
  }

  function startContinuousLocationSync() {
    // Luồng đo liên tục dùng SD.gpsCollector song song (không gọi /api/v1/map/checkin đơn điểm)
  }

  function setGpsStatusDisplay(signalOrText, tone) {
    const el = document.getElementById('esp32-gps-status');
    if (!el) return;
    if (!signalOrText) {
      el.style.display = 'none';
      el.textContent = '';
      el.className = 'metric-badge badge-neutral esp32-gps-badge';
      return;
    }

    if (typeof signalOrText === 'object') {
      const badgeClass = signalOrText.badgeClass || 'badge-neutral';
      const icon = signalOrText.icon || 'fa-location-dot';
      const label = signalOrText.label || '';
      if (!label) {
        el.style.display = 'none';
        el.textContent = '';
        return;
      }
      el.style.display = 'inline-flex';
      el.className = `metric-badge ${badgeClass} esp32-gps-badge`;
      el.innerHTML = `<i class="fa-solid ${SD.escapeHtml(icon)}" aria-hidden="true"></i><span>${SD.escapeHtml(label)}</span>`;
      return;
    }

    const toneClass =
      tone === 'ok'
        ? 'badge-optimal'
        : tone === 'warn'
          ? 'badge-warning'
          : tone === 'danger'
            ? 'badge-danger'
            : 'badge-neutral';
    el.style.display = 'inline-flex';
    el.className = `metric-badge ${toneClass} esp32-gps-badge`;
    el.innerHTML = `<i class="fa-solid fa-location-dot" aria-hidden="true"></i><span>${SD.escapeHtml(
      signalOrText
    )}</span>`;
  }

  function setContinuousWarning(text, isAlert = false) {
    const el = document.getElementById('esp32-continuous-warn');
    if (!el) return;
    if (!text) {
      el.style.display = 'none';
      el.textContent = '';
      el.className = 'esp32-continuous-warn';
      return;
    }
    el.style.display = 'flex';
    el.className = isAlert
      ? 'esp32-continuous-warn esp32-continuous-warn-danger'
      : 'esp32-continuous-warn';
    el.innerHTML = `<i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i><span>${SD.escapeHtml(
      text
    )}</span>`;
  }

  function formatCountdownText(ctrl) {
    const labels = fl();
    if (!ctrl) {
      return labels.formatRemainingCountdown
        ? labels.formatRemainingCountdown(0, 10, 5000)
        : 'Đang đo đất… còn khoảng 50 giây';
    }
    const batchSize = ctrl.target_sample_count || ctrl.batch_size || 10;
    const collected = ctrl.collected_in_batch || 0;
    const intervalMs = ctrl.sample_interval_ms || 5000;
    if (ctrl.mode === 'CONTINUOUS') {
      return 'Đang đo tự động tại chỗ…';
    }
    if (typeof labels.formatRemainingCountdown === 'function') {
      return labels.formatRemainingCountdown(collected, batchSize, intervalMs);
    }
    return `Đang đo đất… còn khoảng ${Math.max(1, Math.ceil(((batchSize - collected) * intervalMs) / 1000))} giây`;
  }

  function renderLiveGpsBadge(snap, session) {
    const labels = fl();
    const batchText = document.getElementById('esp32-batch-text');
    if (batchText && lastRenderedCtrl && lastRenderedCtrl.is_measuring) {
      batchText.textContent = formatCountdownText(lastRenderedCtrl);
    }
    if (!snap || !session) return;
    const est = snap.estimate;
    if (!est) {
      setGpsStatusDisplay({
        label: 'Đang dò vị trí…',
        badgeClass: 'badge-neutral',
        icon: 'fa-location-dot',
      });
      return;
    }
    if (typeof labels.gpsSignal === 'function') {
      const sig = labels.gpsSignal(est.accuracy_m, {
        hasGpsCapability: session.canUseGps,
      });
      setGpsStatusDisplay(sig);
    }
  }

  function clearSessionTimers(session) {
    if (session && session.timer38Id !== null) {
      clearTimeout(session.timer38Id);
      session.timer38Id = null;
    }
  }

  function stopActiveGpsSession() {
    const prev = activeGpsSession;
    if (prev) {
      clearSessionTimers(prev);
      activeGpsSession = null;
    }
    let finalSnap = null;
    if (SD.gpsCollector && SD.gpsCollector.isRunning()) {
      finalSnap = SD.gpsCollector.stop();
    }
    return { session: prev, finalSnap };
  }

  async function submitLocationDraft(session, estimate) {
    if (!SD.getAccessToken()) return false;
    if (
      !session ||
      !estimate ||
      !Number.isFinite(estimate.accuracy_m) ||
      estimate.accuracy_m > MAX_AUTO_GPS_ACCURACY_M ||
      session.markedUnlocated ||
      session.movedTooFar ||
      session.sendingDraft
    ) {
      return false;
    }
    if (
      session.draftSent &&
      session.draftAccuracyM != null &&
      estimate.accuracy_m >= session.draftAccuracyM
    ) {
      return false;
    }
    session.sendingDraft = true;
    try {
      const payload = {
        lat: estimate.lat,
        lon: estimate.lon,
        accuracy_m: estimate.accuracy_m,
        coord_source: 'gps_web',
      };
      if (session.zoneId != null) {
        payload.zone_id = session.zoneId;
      }
      const url = `/api/v1/batches/${encodeURIComponent(session.deviceId)}/${encodeURIComponent(
        session.controlEpoch
      )}/location-draft`;
      const res = await SD.authFetch(url, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!res.ok) return false;
      const batch = await res.json();
      session.draftSent = true;
      session.draftAccuracyM = estimate.accuracy_m;
      session.draftBatch = batch;
      if (batch && batch.id != null) {
        session.batchId = batch.id;
      }
      if (activeGpsSession === session && SD.gpsCollector) {
        renderLiveGpsBadge(SD.gpsCollector.getState(), session);
      }
      return true;
    } catch (err) {
      console.warn('Cảnh báo gửi tọa độ nháp GPS:', err);
      return false;
    } finally {
      session.sendingDraft = false;
    }
  }

  async function markSessionUnlocated(session, noticeText) {
    if (!session || session.markedUnlocated || !SD.getAccessToken()) return;
    session.markedUnlocated = true;
    const labels = fl();
    const noteEl = document.getElementById('esp32-ctrl-note');
    const msg = noticeText || getNoGpsHintForCap({ reason: 'weak' });

    if (session.batchId != null) {
      try {
        await SD.authFetch(`/api/v1/batches/${encodeURIComponent(session.batchId)}/location`, {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ location_status: 'UNLOCATED' }),
        });
      } catch (err) {
        console.warn('Cảnh báo chuyển lần đo sang chưa có vị trí:', err);
      }
    }

    if (typeof labels.gpsSignal === 'function') {
      setGpsStatusDisplay(
        labels.gpsSignal(null, {
          hasGpsCapability: false,
          isDesktopFallback: isLikelyDesktopBrowser(),
        })
      );
    } else {
      setGpsStatusDisplay('Chưa chọn vị trí', 'warn');
    }
    if (noteEl) {
      noteEl.textContent = msg;
    }
    if (SD.map && typeof SD.map.loadUnlocatedBatches === 'function') {
      SD.map.loadUnlocatedBatches();
    }
  }

  async function fetchBatchForEpoch(deviceId, controlEpoch) {
    try {
      const url = `/api/v1/batches?device_id=${encodeURIComponent(
        deviceId
      )}&control_epoch=${encodeURIComponent(controlEpoch)}&limit=1`;
      const res = await SD.authFetch(url);
      if (!res.ok) return null;
      const rows = await res.json();
      return Array.isArray(rows) && rows.length > 0 ? rows[0] : null;
    } catch (_) {
      return null;
    }
  }

  async function handleMeasurementFinished(session, finalSnap) {
    if (!session) return;
    const est = finalSnap && finalSnap.estimate ? finalSnap.estimate : null;

    if (session.mode === 'SINGLE_BATCH') {
      if (!session.draftSent && !session.markedUnlocated && !session.movedTooFar) {
        if (est && est.accuracy_m <= MAX_AUTO_GPS_ACCURACY_M) {
          await submitLocationDraft(session, est);
        } else if (session.canUseGps) {
          await markSessionUnlocated(session, getNoGpsHintForCap({ reason: 'weak' }));
        }
      }

      if (session.draftSent && !session.markedUnlocated) {
        const freshBatch = await fetchBatchForEpoch(session.deviceId, session.controlEpoch);
        const modalBatch = freshBatch || session.draftBatch;
        if (
          modalBatch &&
          modalBatch.lat != null &&
          modalBatch.lon != null &&
          (modalBatch.accuracy_m == null || modalBatch.accuracy_m <= MAX_AUTO_GPS_ACCURACY_M) &&
          SD.map &&
          typeof SD.map.openConfirmPinModal === 'function'
        ) {
          SD.map.openConfirmPinModal(modalBatch);
        }
      }
    }

    if (SD.map) {
      if (typeof SD.map.loadUnlocatedBatches === 'function') {
        SD.map.loadUnlocatedBatches();
      }
      if (typeof SD.map.refreshSoilMap === 'function') {
        SD.map.refreshSoilMap();
      }
    }
  }

  function startGpsSessionForControl(ctrl, cap) {
    stopActiveGpsSession();
    if (!ctrl || !ctrl.is_measuring) return;

    const session = {
      deviceId: ctrl.device_id || SD.getActiveDeviceId(),
      controlEpoch: ctrl.control_epoch || 1,
      batchId: ctrl.active_batch_id ?? null,
      mode: ctrl.mode || 'SINGLE_BATCH',
      zoneId: getSelectedZoneId(),
      canUseGps: Boolean(cap && cap.canUseGps),
      startedAtMs: Date.now(),
      draftSent: false,
      draftAccuracyM: null,
      draftBatch: null,
      updatedAtNine: false,
      markedUnlocated: false,
      movedTooFar: false,
      sendingDraft: false,
      timer38Id: null,
    };
    activeGpsSession = session;

    const labels = fl();
    if (session.mode === 'CONTINUOUS') {
      setContinuousWarning(
        labels.CONTINUOUS_DESC || 'Chỉ dùng khi cắm yên que đo 1 chỗ, không cầm đi quanh vườn',
        false
      );
    } else {
      setContinuousWarning('', false);
    }

    if (!session.canUseGps || !SD.gpsCollector) {
      if (typeof labels.gpsSignal === 'function') {
        setGpsStatusDisplay(
          labels.gpsSignal(null, {
            hasGpsCapability: false,
            permissionDenied: Boolean(cap && cap.reason === 'permission_denied'),
            isInsecureHttp: Boolean(cap && cap.reason === 'insecure_context'),
            isDesktopFallback: isLikelyDesktopBrowser(),
          })
        );
      }
      return;
    }

    setGpsStatusDisplay({
      label: 'Đang dò vị trí…',
      badgeClass: 'badge-neutral',
      icon: 'fa-location-dot',
    });
    const started = SD.gpsCollector.start({
      mode: session.mode,
      onUpdate: (snap) => {
        if (activeGpsSession !== session) return;
        renderLiveGpsBadge(snap, session);
        const est = snap.estimate;
        if (
          est &&
          !session.draftSent &&
          !session.movedTooFar &&
          est.under5Count >= 25 &&
          est.accuracy_m <= 5.0
        ) {
          submitLocationDraft(session, est);
        }
      },
      onError: (errCode) => {
        if (activeGpsSession !== session) return;
        if (errCode === 'permission_denied') {
          clearSessionTimers(session);
          markSessionUnlocated(session, labels.MOBILE_NO_GPS_HINT);
        }
      },
      onMovedTooFar: (distM) => {
        if (activeGpsSession !== session) return;
        session.movedTooFar = true;
        const moveMsg = `Bạn vừa di chuyển khoảng ${distM} m khi đang đo tự động tại chỗ. Lần đo này đã chuyển sang mục «Chưa có vị trí» để bạn chọn tay trên ảnh vườn.`;
        setContinuousWarning(moveMsg, true);
        markSessionUnlocated(session, moveMsg);
      },
    });

    if (!started) {
      markSessionUnlocated(session, getNoGpsHintForCap(cap));
      return;
    }

    // Mốc 38s: chốt nháp nếu <= 25m, ngược lại chuyển sang Chưa có vị trí
    session.timer38Id = window.setTimeout(() => {
      session.timer38Id = null;
      if (activeGpsSession !== session) return;
      const est = SD.gpsCollector ? SD.gpsCollector.getEstimate() : null;
      if (est && est.accuracy_m <= MAX_AUTO_GPS_ACCURACY_M && !session.movedTooFar) {
        submitLocationDraft(session, est);
      } else if (!session.draftSent && !session.markedUnlocated) {
        if (session.mode === 'SINGLE_BATCH' && SD.gpsCollector && SD.gpsCollector.isRunning()) {
          SD.gpsCollector.stop();
        }
        markSessionUnlocated(session, getNoGpsHintForCap({ reason: 'weak' }));
      }
    }, DRAFT_FALLBACK_TIMEOUT_MS);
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

  function getEffectiveMetric(row, key) {
    if (!row) return null;
    const cal = row.calibrated_data && typeof row.calibrated_data === 'object' ? row.calibrated_data : null;
    if (cal && cal[key] != null) return Number(cal[key]);
    return row[key] != null ? Number(row[key]) : null;
  }

  function formatPhDisplay(val) {
    if (val == null || Number.isNaN(Number(val))) return '--';
    return Number(val).toFixed(2).replace(/0$/, '');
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

  function resetControlCardUI() {
    const labels = fl();
    const badge = document.getElementById('esp32-ctrl-badge');
    const preBlock = document.getElementById('esp32-pre-block');
    const progressBlock = document.getElementById('esp32-progress-block');
    const stopBtn = document.getElementById('btn-esp32-stop');
    const batchFill = document.getElementById('esp32-batch-fill');
    const stepSub = document.getElementById('esp32-step-sub');
    const batchText = document.getElementById('esp32-batch-text');
    const noteEl = document.getElementById('esp32-ctrl-note');
    const envInp = document.getElementById('esp32-env-label');

    if (preBlock) preBlock.hidden = false;
    if (progressBlock) progressBlock.hidden = true;
    if (stopBtn) stopBtn.hidden = true;
    if (batchFill) batchFill.style.width = '0%';
    if (stepSub) stepSub.textContent = '(0/10)';
    if (batchText) batchText.textContent = 'Đang chờ đo';
    if (badge) {
      badge.className = 'metric-badge badge-neutral';
      badge.textContent = 'Đang chờ đo';
    }
    if (noteEl) {
      noteEl.textContent = labels.MEASURE_PRE_HINT || 'Cắm sâu que đo, đứng sát máy rồi bấm';
    }
    if (envInp) {
      envInp.value = '';
      delete envInp.dataset.userEdited;
    }
    setGpsStatusDisplay('', 'neutral');
    setContinuousWarning('', false);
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
      'Cắm que đo xuống đất rồi bấm «Đo điểm này» ở phía trên để bắt đầu kiểm tra đất.'
    );
    setText('ai-meta-text', 'Hệ thống sẵn sàng tiếp nhận số đo');

    ['val-moisture', 'val-temperature', 'val-ph', 'val-ec', 'val-n', 'val-p', 'val-k'].forEach(
      (id) => setText(id, '--')
    );
    ['badge-moisture', 'badge-temp', 'badge-ph', 'badge-ec', 'badge-n', 'badge-p', 'badge-k'].forEach(
      (id) => setMetricBadge(id, 'Chờ đo', 'badge-neutral')
    );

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

    if (SD.ai && typeof SD.ai.renderSoilProfile === 'function') {
      SD.ai.renderSoilProfile(null);
    }
  }

  function resetState() {
    stopActiveGpsSession();
    lastSeenMedianId = null;
    lastControlMode = 'OFF';
    wasMeasuring = false;
    lastRenderedCtrl = null;
    if (typeof SD.setDeviceMeasuring === 'function') {
      SD.setDeviceMeasuring(false);
    }
    resetControlCardUI();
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
      const diffSeconds = recordDate ? Math.abs((now.getTime() - recordDate.getTime()) / 1000) : 999;
      const isOnline = hasOwnedDevice && diffSeconds < 60;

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
    if (quality === 'VALID') html = '<span class="metric-badge badge-optimal">Đạt chuẩn</span>';
    else if (quality === 'HARDWARE_ERROR') html = '<span class="metric-badge badge-danger">Lỗi cảm biến</span>';
    else if (quality === 'AIR_IDLE') html = '<span class="metric-badge badge-neutral">Ngoài không khí</span>';
    else if (quality === 'OUTLIER') html = '<span class="metric-badge badge-warning">Bất thường</span>';
    else html = '<span class="metric-badge badge-neutral">Đang đo</span>';

    if (isFieldSoil === false) {
      html += ' <span class="metric-badge badge-warning">Mẫu thử</span>';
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
        '<tr><td colspan="7" style="text-align:center; padding:24px; color:var(--ink-secondary);">Chưa có mẫu đo thô. Hãy cắm que đo rồi bấm «Đo điểm này» ở phía trên.</td></tr>';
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

  function renderDeviceControlState(ctrl) {
    const labels = fl();
    const badge = document.getElementById('esp32-ctrl-badge');
    const batchText = document.getElementById('esp32-batch-text');
    const stepSub = document.getElementById('esp32-step-sub');
    const batchFill = document.getElementById('esp32-batch-fill');
    const noteEl = document.getElementById('esp32-ctrl-note');
    const activeHintEl = document.getElementById('esp32-active-hint');
    const preBlock = document.getElementById('esp32-pre-block');
    const progressBlock = document.getElementById('esp32-progress-block');
    const stopBtn = document.getElementById('btn-esp32-stop');
    if (!ctrl) return;

    lastRenderedCtrl = ctrl;
    const prevMeasuring = wasMeasuring;
    wasMeasuring = Boolean(ctrl.is_measuring);
    lastControlMode = ctrl.mode || 'OFF';

    if (typeof SD.setDeviceMeasuring === 'function') {
      SD.setDeviceMeasuring(Boolean(ctrl.is_measuring));
    }

    if (
      activeGpsSession &&
      ctrl.active_batch_id != null &&
      ctrl.control_epoch === activeGpsSession.controlEpoch
    ) {
      activeGpsSession.batchId = ctrl.active_batch_id;
    }

    // Cập nhật nháp 1 lần tại mẫu >= 9/10 nếu sai số GPS cải thiện tốt hơn
    if (
      activeGpsSession &&
      ctrl.is_measuring &&
      ctrl.control_epoch === activeGpsSession.controlEpoch &&
      (ctrl.collected_in_batch || 0) >= 9 &&
      !activeGpsSession.updatedAtNine &&
      !activeGpsSession.movedTooFar &&
      SD.gpsCollector
    ) {
      activeGpsSession.updatedAtNine = true;
      const est = SD.gpsCollector.getEstimate();
      if (
        est &&
        est.accuracy_m <= MAX_AUTO_GPS_ACCURACY_M &&
        (!activeGpsSession.draftSent ||
          activeGpsSession.draftAccuracyM == null ||
          est.accuracy_m < activeGpsSession.draftAccuracyM)
      ) {
        submitLocationDraft(activeGpsSession, est);
      }
    }

    if (ctrl.mode === 'CONTINUOUS' && ctrl.is_measuring) {
      if (!activeGpsSession || !activeGpsSession.movedTooFar) {
        setContinuousWarning(
          labels.CONTINUOUS_DESC || 'Chỉ dùng khi cắm yên que đo 1 chỗ, không cầm đi quanh vườn',
          false
        );
      }
    } else if (!ctrl.is_measuring) {
      setContinuousWarning('', false);
    }

    if (prevMeasuring && !wasMeasuring) {
      const stopped = stopActiveGpsSession();
      handleMeasurementFinished(stopped.session, stopped.finalSnap);
      fetchLatest();
    } else if (!wasMeasuring && !activeGpsSession) {
      setGpsStatusDisplay('', 'neutral');
    }

    const pill = document.getElementById('device-pill');
    const dot = document.getElementById('pill-dot');
    const pillText = document.getElementById('pill-text');
    if (typeof ctrl.is_online === 'boolean') {
      if (ctrl.is_online) {
        if (pill) pill.className = 'status-pill pill-online';
        if (dot) dot.className = 'status-dot dot-green';
        if (pillText) pillText.textContent = 'Máy đo trực tuyến';
      } else if (SD.getActiveTab && SD.getActiveTab() !== 'overview' && SD.getActiveTab() !== 'analytics') {
        if (pill) pill.className = 'status-pill pill-offline';
        if (dot) dot.className = 'status-dot dot-red';
        if (pillText) pillText.textContent = 'Máy đo ngoại tuyến';
      }
    }

    const batchSize = ctrl.target_sample_count || ctrl.batch_size || 10;
    const collected = ctrl.collected_in_batch || 0;
    const pct = Math.min(100, Math.round((collected / Math.max(1, batchSize)) * 100));

    if (preBlock) preBlock.hidden = Boolean(ctrl.is_measuring);
    if (progressBlock) progressBlock.hidden = !ctrl.is_measuring;
    if (stopBtn) stopBtn.hidden = !ctrl.is_measuring;

    if (batchText) {
      batchText.textContent = formatCountdownText(ctrl);
    }
    if (stepSub) {
      stepSub.textContent = `(${collected}/${batchSize})`;
    }
    if (batchFill) {
      batchFill.style.width = `${pct}%`;
    }
    if (activeHintEl) {
      activeHintEl.textContent =
        ctrl.mode === 'CONTINUOUS'
          ? labels.CONTINUOUS_DESC || 'Chỉ dùng khi cắm yên que đo 1 chỗ, không cầm đi quanh vườn'
          : labels.MEASURE_ACTIVE_HINT || 'Giữ yên máy cạnh que đo, đừng rút que';
    }

    if (badge) {
      if (ctrl.mode === 'SINGLE_BATCH' && ctrl.is_measuring) {
        badge.className = 'metric-badge badge-warning';
        badge.textContent =
          typeof labels.modeLabel === 'function' ? labels.modeLabel('SINGLE_BATCH') : 'Đo điểm này';
      } else if (ctrl.mode === 'CONTINUOUS' && ctrl.is_measuring) {
        badge.className = 'metric-badge badge-optimal';
        badge.textContent =
          typeof labels.modeLabel === 'function'
            ? labels.modeLabel('CONTINUOUS')
            : 'Đo tự động tại chỗ';
      } else if (ctrl.is_online) {
        badge.className = 'metric-badge badge-optimal';
        badge.textContent = 'Máy đo sẵn sàng';
      } else {
        badge.className = 'metric-badge badge-danger';
        badge.textContent = 'Máy đo chưa kết nối';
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

    if (noteEl && !(activeGpsSession && activeGpsSession.markedUnlocated)) {
      if (!ctrl.is_measuring) {
        noteEl.textContent = ctrl.is_online
          ? labels.MEASURE_PRE_HINT || 'Cắm sâu que đo, đứng sát máy rồi bấm'
          : 'Máy đo chưa kết nối mạng. Hãy kiểm tra nguồn điện hoặc Wi-Fi của máy đo.';
      }
    }
  }

  async function fetchDeviceControl() {
    try {
      const activeDeviceId = SD.getActiveDeviceId();
      if (!activeDeviceId) return;
      const res = await SD.authFetch(`/api/v1/farms/devices/${encodeURIComponent(activeDeviceId)}/control?heartbeat=false`);
      if (!res.ok) return;
      const ctrl = await res.json();
      renderDeviceControlState(ctrl);
    } catch (err) {
      console.warn('Cảnh báo đọc trạng thái máy đo:', err);
    }
  }

  async function sendEsp32Control(action, targetSampleCount) {
    const labels = fl();
    const noteEl = document.getElementById('esp32-ctrl-note');
    const envSel = document.getElementById('esp32-env-type');
    const envInp = document.getElementById('esp32-env-label');
    const isStartAction = action === 'start_batch' || action === 'start_continuous';
    const activeDeviceId = SD.getActiveDeviceId();
    if (!activeDeviceId) {
      if (noteEl) noteEl.textContent = 'Chưa có máy đo được kết nối. Hãy ghép nối máy đo trước khi đo.';
      return;
    }

    if (action === 'stop') {
      lastControlMode = 'OFF';
      stopActiveGpsSession();
      setGpsStatusDisplay('', 'neutral');
      setContinuousWarning('', false);
    }

    if (noteEl) {
      noteEl.textContent = isStartAction
        ? 'Đang bắt đầu đo đất…'
        : action === 'stop'
          ? 'Đang dừng đo…'
          : 'Đang lưu cài đặt…';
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

      let cap = { canUseGps: false };
      if (isStartAction) {
        // Kiểm tra nhanh khả năng GPS (KHÔNG chặn chờ fix trước khi gọi POST /control!)
        cap = SD.gpsCollector
          ? await SD.gpsCollector.checkGpsCapability()
          : { canUseGps: false };
        body.client_has_gps = Boolean(cap.canUseGps);
        const zoneId = getSelectedZoneId();
        if (zoneId != null) {
          body.zone_id = zoneId;
        }
      }

      const res = await SD.authFetch(`/api/v1/farms/devices/${encodeURIComponent(activeDeviceId)}/control`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const ctrl = await res.json();
      if (envSel) delete envSel.dataset.userEdited;
      if (envInp) delete envInp.dataset.userEdited;

      if (isStartAction && ctrl.is_measuring) {
        startGpsSessionForControl(ctrl, cap);
      } else if (!ctrl.is_measuring) {
        stopActiveGpsSession();
      }

      renderDeviceControlState(ctrl);

      if (noteEl) {
        if (action === 'set_environment') {
          noteEl.textContent = `Đã lưu nhãn loại đất: «${ctrl.current_environment_label || ''}».`;
        } else if (action === 'stop') {
          noteEl.textContent = labels.MEASURE_PRE_HINT || 'Cắm sâu que đo, đứng sát máy rồi bấm';
        } else if (isStartAction && !cap.canUseGps) {
          const hint = getNoGpsHintForCap(cap);
          const activeHintEl = document.getElementById('esp32-active-hint');
          if (activeHintEl && action === 'start_batch') {
            activeHintEl.textContent = `${labels.MEASURE_ACTIVE_HINT || 'Giữ yên máy cạnh que đo, đừng rút que'}. ${hint}`;
          }
          noteEl.textContent = hint;
        }
      }
      await Promise.all([fetchRawHistoryAndRender(), fetchHistoryAndRender()]);
    } catch (err) {
      if (noteEl) noteEl.textContent = `Không gửi được lệnh tới máy đo: ${err.message}`;
    }
  }

  async function deleteRawRecord(rawId) {
    if (!window.confirm(`Xóa mẫu đo thô #${rawId}? (Các bản ghi Trung vị đã chốt vẫn được giữ nguyên)`)) {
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
    if (!document.hidden && lastControlMode === 'CONTINUOUS') {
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
    resetState,
  };

  SD.telemetry = api;
  SD.registerModule('telemetry', api);
  window.sendEsp32Control = sendEsp32Control;
  window.deleteRawRecord = deleteRawRecord;
  window.deleteRawBulk = deleteRawBulk;
  window.onEsp32EnvTypeChange = onEsp32EnvTypeChange;
  window.highlightRawRange = highlightRawRange;
})();
