(function (root) {
  'use strict';

  const MAX_AUTO_ACCURACY_M = 25.0;
  const IDEAL_ACCURACY_M = 8.0;
  const EARLY_DRAFT_ACCURACY_M = 5.0;
  const WARMUP_MS = 5000;
  const STALE_TOLERANCE_MS = 2000;
  const CONTINUOUS_DRIFT_LIMIT_M = 5.0;

  function median(values) {
    if (!Array.isArray(values) || values.length === 0) return null;
    const sorted = [...values].sort((a, b) => a - b);
    const mid = Math.floor(sorted.length / 2);
    if (sorted.length % 2 === 1) return sorted[mid];
    return (sorted[mid - 1] + sorted[mid]) / 2;
  }

  function haversineDistanceM(lat1, lon1, lat2, lon2) {
    const R = 6371000.0;
    const toRad = (deg) => (deg * Math.PI) / 180.0;
    const dLat = toRad(lat2 - lat1);
    const dLon = toRad(lon2 - lon1);
    const a =
      Math.sin(dLat / 2) * Math.sin(dLat / 2) +
      Math.cos(toRad(lat1)) *
        Math.cos(toRad(lat2)) *
        Math.sin(dLon / 2) *
        Math.sin(dLon / 2);
    const c = 2 * Math.atan2(Math.sqrt(a), Math.sqrt(Math.max(0, 1 - a)));
    return R * c;
  }

  /**
   * Pipeline lọc cụm GNSS 6 bước đồng nhất với Flutter:
   * 1. Loại mẫu có timestamp < startedAtMs - 2000 (cache cũ của HĐH)
   * 2. Bỏ 5s khởi động đầu; nếu còn < 3 mẫu thì dùng toàn bộ mẫu sau bước 1
   * 3. Giữ 0 < accuracy <= 8.0 m; nếu < 5 mẫu thì lấy 50% mẫu accuracy nhỏ nhất (Math.ceil(n/2)) và đặt lowConfidence = true
   * 4. Tính trung vị (medLat, medLon), hiệu chỉnh kinh độ cos(medLat), cắt 20% điểm xa tâm nhất khi còn >= 5 mẫu
   * 5. Tính trung bình trọng số w_i = 1 / Math.max(acc, 1.0) ** 2
   * 6. Sai số accuracy_m = trung vị accuracy của mẫu giữ lại (KHÔNG chia sqrt(N))
   */
  function filterGpsCluster(samples, startedAtMs) {
    if (!Array.isArray(samples) || samples.length === 0) return null;
    const startMs = Number.isFinite(startedAtMs) ? startedAtMs : 0;

    // Bước 1: Loại mẫu không hợp lệ hoặc cache cũ trước khi bấm đo (> 2s)
    const step1 = samples.filter(
      (s) =>
        s != null &&
        Number.isFinite(s.lat) &&
        Number.isFinite(s.lon) &&
        s.lat >= -90 &&
        s.lat <= 90 &&
        s.lon >= -180 &&
        s.lon <= 180 &&
        Number.isFinite(s.accuracy) &&
        s.accuracy > 0 &&
        Number.isFinite(s.timestamp) &&
        s.timestamp >= startMs - STALE_TOLERANCE_MS
    );
    if (step1.length === 0) return null;

    // Bước 2: Bỏ 5s khởi động đầu, fallback dùng toàn bộ step1 nếu còn < 3 mẫu
    const afterWarmup = step1.filter((s) => s.timestamp >= startMs + WARMUP_MS);
    const step2 = afterWarmup.length >= 3 ? afterWarmup : step1;

    // Bước 3: Lọc độ chính xác <= 8.0 m; nếu < 5 mẫu lấy 50% mẫu tốt nhất + lowConfidence
    const accurate = step2.filter((s) => s.accuracy > 0 && s.accuracy <= IDEAL_ACCURACY_M);
    let step3;
    let lowConfidence = false;
    if (accurate.length >= 5) {
      step3 = accurate;
    } else {
      const sortedByAcc = [...step2].sort((a, b) => a.accuracy - b.accuracy);
      const keepCount = Math.ceil(sortedByAcc.length / 2);
      step3 = sortedByAcc.slice(0, keepCount);
      lowConfidence = true;
    }
    if (step3.length === 0) return null;

    // Bước 4: Trung vị tọa độ + hiệu chỉnh kinh độ cos(medLat), cắt 20% xa tâm nhất khi >= 5 mẫu
    const medLat = median(step3.map((s) => s.lat));
    const medLon = median(step3.map((s) => s.lon));
    const cosLat = Math.cos((medLat * Math.PI) / 180.0);

    let step4 = step3;
    if (step3.length >= 5) {
      const withDist = step3.map((s) => {
        const dx = (s.lon - medLon) * cosLat;
        const dy = s.lat - medLat;
        return { sample: s, distSq: dx * dx + dy * dy };
      });
      withDist.sort((a, b) => a.distSq - b.distSq);
      const trimCount = Math.floor(step3.length * 0.2);
      step4 = withDist.slice(0, step3.length - trimCount).map((item) => item.sample);
    }

    // Bước 5: Trung bình trọng số nghịch đảo bình phương sai số
    let sumWeight = 0;
    let sumLat = 0;
    let sumLon = 0;
    for (let i = 0; i < step4.length; i += 1) {
      const s = step4[i];
      const clampedAcc = Math.max(s.accuracy, 1.0);
      const w = 1.0 / (clampedAcc * clampedAcc);
      sumWeight += w;
      sumLat += s.lat * w;
      sumLon += s.lon * w;
    }
    if (sumWeight <= 0) return null;

    // Bước 6: Sai số = trung vị accuracy của mẫu giữ lại (không chia sqrt(N))
    const accuracyM = median(step4.map((s) => s.accuracy));
    const under5Count = step2.filter((s) => s.accuracy <= EARLY_DRAFT_ACCURACY_M).length;

    return {
      lat: Number((sumLat / sumWeight).toFixed(7)),
      lon: Number((sumLon / sumWeight).toFixed(7)),
      accuracy_m: Number(accuracyM.toFixed(2)),
      sampleCount: step4.length,
      totalSamples: step1.length,
      under5Count,
      lowConfidence,
    };
  }

  function isSecureGpsContext() {
    if (typeof window === 'undefined' || !window.location) return false;
    const protocol = window.location.protocol;
    const host = window.location.hostname;
    return protocol === 'https:' || host === 'localhost' || host === '127.0.0.1';
  }

  async function checkGpsCapability() {
    if (!isSecureGpsContext()) {
      return {
        canUseGps: false,
        reason: 'insecure_context',
        message: 'Cần HTTPS hoặc localhost để trình duyệt truy cập GPS chính xác.',
      };
    }
    if (typeof navigator === 'undefined' || !navigator.geolocation) {
      return {
        canUseGps: false,
        reason: 'unsupported',
        message: 'Trình duyệt không hỗ trợ định vị GNSS.',
      };
    }
    if (navigator.permissions && typeof navigator.permissions.query === 'function') {
      try {
        const perm = await navigator.permissions.query({ name: 'geolocation' });
        if (perm && perm.state === 'denied') {
          return {
            canUseGps: false,
            reason: 'permission_denied',
            message: 'Trình duyệt đã từ chối quyền truy cập vị trí.',
          };
        }
      } catch (_) {
        // Fallback true khi trình duyệt không hỗ trợ Permissions API cho geolocation
      }
    }
    return {
      canUseGps: true,
      reason: 'available',
      message: 'Sẵn sàng thu cụm GNSS trình duyệt.',
    };
  }

  let running = false;
  let watchId = null;
  let wakeLockSentinel = null;
  let startedAtMs = 0;
  let activeMode = 'SINGLE_BATCH';
  let samples = [];
  let lastEstimate = null;
  let anchorCoord = null;
  let movedTooFar = false;
  let driftDistanceM = 0;
  let lastError = null;
  let callbacks = {
    onUpdate: null,
    onError: null,
    onMovedTooFar: null,
  };

  async function acquireWakeLock() {
    try {
      if (
        typeof navigator !== 'undefined' &&
        navigator.wakeLock &&
        typeof navigator.wakeLock.request === 'function'
      ) {
        wakeLockSentinel = await navigator.wakeLock.request('screen');
        if (wakeLockSentinel && typeof wakeLockSentinel.addEventListener === 'function') {
          wakeLockSentinel.addEventListener('release', () => {
            wakeLockSentinel = null;
          });
        }
      }
    } catch (_) {
      wakeLockSentinel = null;
    }
  }

  async function releaseWakeLock() {
    const sentinel = wakeLockSentinel;
    wakeLockSentinel = null;
    if (sentinel && typeof sentinel.release === 'function') {
      try {
        await sentinel.release();
      } catch (_) {
        // Bỏ qua lỗi giải phóng Wake Lock
      }
    }
  }

  function getSnapshot() {
    return {
      running,
      mode: activeMode,
      startedAtMs,
      elapsedMs: running && startedAtMs > 0 ? Math.max(0, Date.now() - startedAtMs) : 0,
      rawCount: samples.length,
      estimate: lastEstimate ? { ...lastEstimate } : null,
      anchorCoord: anchorCoord ? { ...anchorCoord } : null,
      movedTooFar,
      driftDistanceM,
      lastError,
    };
  }

  function emitUpdate() {
    if (typeof callbacks.onUpdate === 'function') {
      try {
        callbacks.onUpdate(getSnapshot());
      } catch (err) {
        console.warn('GPS collector onUpdate warning:', err);
      }
    }
  }

  function handlePosition(pos) {
    if (!running || !pos || !pos.coords) return;
    const lat = pos.coords.latitude;
    const lon = pos.coords.longitude;
    const accuracy = pos.coords.accuracy;
    const ts =
      Number.isFinite(pos.timestamp) && pos.timestamp > 1e12 ? pos.timestamp : Date.now();

    if (!Number.isFinite(lat) || !Number.isFinite(lon) || !Number.isFinite(accuracy) || accuracy <= 0) {
      return;
    }

    lastError = null;
    samples.push({ lat, lon, accuracy, timestamp: ts });
    lastEstimate = filterGpsCluster(samples, startedAtMs);

    if (activeMode === 'CONTINUOUS' && lastEstimate && lastEstimate.accuracy_m <= MAX_AUTO_ACCURACY_M) {
      if (!anchorCoord && (ts >= startedAtMs + WARMUP_MS || lastEstimate.sampleCount >= 3)) {
        anchorCoord = { lat: lastEstimate.lat, lon: lastEstimate.lon };
      } else if (anchorCoord && accuracy <= 15.0) {
        const dist = haversineDistanceM(anchorCoord.lat, anchorCoord.lon, lat, lon);
        driftDistanceM = Number(dist.toFixed(1));
        if (dist > CONTINUOUS_DRIFT_LIMIT_M && !movedTooFar) {
          movedTooFar = true;
          if (typeof callbacks.onMovedTooFar === 'function') {
            try {
              callbacks.onMovedTooFar(driftDistanceM, getSnapshot());
            } catch (err) {
              console.warn('GPS collector onMovedTooFar warning:', err);
            }
          }
        }
      }
    }

    emitUpdate();
  }

  function handlePositionError(err) {
    if (!running) return;
    const code = err && typeof err.code === 'number' ? err.code : 0;
    if (code === 1) {
      lastError = 'permission_denied';
      stop();
    } else if (code === 2) {
      lastError = 'position_unavailable';
    } else if (code === 3) {
      lastError = 'timeout';
    } else {
      lastError = 'unknown';
    }
    if (typeof callbacks.onError === 'function') {
      try {
        callbacks.onError(lastError, err, getSnapshot());
      } catch (cbErr) {
        console.warn('GPS collector onError warning:', cbErr);
      }
    }
  }

  function start(options = {}) {
    stop();

    if (!isSecureGpsContext() || typeof navigator === 'undefined' || !navigator.geolocation) {
      lastError = 'insecure_or_unsupported';
      if (typeof options.onError === 'function') {
        options.onError(lastError, null, getSnapshot());
      }
      return false;
    }

    running = true;
    startedAtMs = Date.now();
    activeMode = options.mode || 'SINGLE_BATCH';
    samples = [];
    lastEstimate = null;
    anchorCoord = null;
    movedTooFar = false;
    driftDistanceM = 0;
    lastError = null;
    callbacks = {
      onUpdate: typeof options.onUpdate === 'function' ? options.onUpdate : null,
      onError: typeof options.onError === 'function' ? options.onError : null,
      onMovedTooFar: typeof options.onMovedTooFar === 'function' ? options.onMovedTooFar : null,
    };

    acquireWakeLock();

    try {
      watchId = navigator.geolocation.watchPosition(handlePosition, handlePositionError, {
        enableHighAccuracy: true,
        maximumAge: 0,
        timeout: 10000,
      });
    } catch (err) {
      running = false;
      releaseWakeLock();
      lastError = 'watch_failed';
      if (typeof callbacks.onError === 'function') {
        callbacks.onError(lastError, err, getSnapshot());
      }
      return false;
    }

    emitUpdate();
    return true;
  }

  function stop() {
    if (watchId !== null && typeof navigator !== 'undefined' && navigator.geolocation) {
      try {
        navigator.geolocation.clearWatch(watchId);
      } catch (_) {
        // Bỏ qua lỗi clearWatch
      }
      watchId = null;
    }
    running = false;
    releaseWakeLock();
    return getSnapshot();
  }

  function resetAnchor() {
    anchorCoord = lastEstimate ? { lat: lastEstimate.lat, lon: lastEstimate.lon } : null;
    movedTooFar = false;
    driftDistanceM = 0;
  }

  if (typeof document !== 'undefined') {
    document.addEventListener('visibilitychange', () => {
      if (!document.hidden && running && !wakeLockSentinel) {
        acquireWakeLock();
      }
    });
  }

  const collectorApi = {
    MAX_AUTO_ACCURACY_M,
    CONTINUOUS_DRIFT_LIMIT_M,
    filterGpsCluster,
    haversineDistanceM,
    isSecureGpsContext,
    checkGpsCapability,
    start,
    stop,
    resetAnchor,
    getState: getSnapshot,
    getEstimate: () => (lastEstimate ? { ...lastEstimate } : null),
    isRunning: () => running,
  };

  if (root && root.SoilDashboard) {
    root.SoilDashboard.gpsCollector = collectorApi;
    if (typeof root.SoilDashboard.registerModule === 'function') {
      root.SoilDashboard.registerModule('gpsCollector', collectorApi);
    }
  }
  if (root) {
    root.filterGpsCluster = filterGpsCluster;
  }
  if (typeof module !== 'undefined' && module.exports) {
    module.exports = collectorApi;
  }
})(typeof window !== 'undefined' ? window : globalThis);
