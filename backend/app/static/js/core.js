(function () {
  'use strict';

  const VALID_TABS = ['overview', 'analytics', 'map', 'system', 'admin'];
  const STAFF_ROLES = ['SUPER_ADMIN', 'ADMIN', 'TECHNICIAN'];
  const ACCESS_KEY = 'smartsoil_access_token';
  const REFRESH_KEY = 'smartsoil_refresh_token';
  const ACTIVE_DEVICE_KEY = 'smartsoil_active_device';
  const sessionExpiredListeners = [];
  let refreshPromise = null;
  let currentUser = null;
  let deviceSummary = { devices: [], has_historical_data: false };
  let activeDeviceId = null;
  const tabListeners = [];
  const modules = {};
  let activeTab = 'overview';
  let pollingStarted = false;
  let tabEventsBound = false;
  let deviceIsMeasuring = false;
  let telemetryTimerId = null;
  let mapTimerId = null;
  let isRefreshingTelemetry = false;
  let pendingTabRefresh = false;
  let isRefreshingMap = false;

  function parseDateUTC(isoStr) {
    if (!isoStr) return null;
    const raw = String(isoStr).trim();
    const hasTz = /(Z|[+-]\d{2}:?\d{2})$/i.test(raw);
    const cleanIso = hasTz ? raw : `${raw}Z`;
    const d = new Date(cleanIso);
    return Number.isNaN(d.getTime()) ? null : d;
  }

  function formatTime(d) {
    if (!d) return '--:--:--';
    return `${d.toLocaleTimeString('vi-VN', { hour12: false })} ${d.toLocaleDateString('vi-VN')}`;
  }

  function getRelativeTimeString(secondsAgo) {
    if (secondsAgo < 15) return 'Vừa nhận tức thời';
    if (secondsAgo < 60) return `${Math.round(secondsAgo)} giây trước`;
    if (secondsAgo < 3600) return `${Math.floor(secondsAgo / 60)} phút trước`;
    if (secondsAgo < 86400) return `${Math.floor(secondsAgo / 3600)} giờ trước`;
    return `${Math.floor(secondsAgo / 86400)} ngày trước`;
  }

  function escapeHtml(value) {
    return String(value ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
  }

  function _storageGet(key) {
    try {
      return (window.localStorage.getItem(key) || '').trim();
    } catch (_) {
      return '';
    }
  }

  function _storageSet(key, value) {
    try {
      if (value) {
        window.localStorage.setItem(key, value);
      } else {
        window.localStorage.removeItem(key);
      }
    } catch (_) {
      // Bỏ qua nếu trình duyệt chặn localStorage
    }
  }

  function getAccessToken() {
    return _storageGet(ACCESS_KEY);
  }

  function getRefreshToken() {
    return _storageGet(REFRESH_KEY);
  }

  function saveTokens(data) {
    if (!data) return;
    if (data.access_token) _storageSet(ACCESS_KEY, data.access_token);
    if (data.refresh_token) _storageSet(REFRESH_KEY, data.refresh_token);
  }

  function clearSession() {
    _storageSet(ACCESS_KEY, '');
    _storageSet(REFRESH_KEY, '');
    _storageSet(ACTIVE_DEVICE_KEY, '');
    currentUser = null;
    activeDeviceId = null;
    deviceSummary = { devices: [], has_historical_data: false };
  }

  function onSessionExpired(listener) {
    if (typeof listener === 'function') sessionExpiredListeners.push(listener);
  }

  function notifySessionExpired() {
    stopDashboard();
    clearSession();
    sessionExpiredListeners.forEach((fn) => {
      try {
        fn();
      } catch (err) {
        console.warn('Session expired listener warning:', err);
      }
    });
  }

  // Single-flight: nhiều request cùng nhận 401 chỉ gọi /auth/refresh đúng 1 lần
  function refreshAccessToken() {
    if (refreshPromise) return refreshPromise;
    const refreshToken = getRefreshToken();
    if (!refreshToken) return Promise.resolve(null);
    refreshPromise = (async () => {
      try {
        const res = await fetch('/api/v1/auth/refresh', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ refresh_token: refreshToken }),
        });
        if (!res.ok) return null;
        const data = await res.json();
        saveTokens(data);
        return data.access_token || null;
      } catch (_) {
        return null;
      } finally {
        refreshPromise = null;
      }
    })();
    return refreshPromise;
  }

  async function authFetch(url, options = {}) {
    const buildInit = (token) => {
      const headers = new Headers(options.headers || {});
      if (token) {
        headers.set('Authorization', `Bearer ${token}`);
      }
      return { ...options, headers };
    };

    let res = await fetch(url, buildInit(getAccessToken()));
    if (res.status === 401) {
      const freshToken = await refreshAccessToken();
      if (freshToken) {
        res = await fetch(url, buildInit(freshToken));
      }
      if (!freshToken || res.status === 401) {
        notifySessionExpired();
      }
    }
    return res;
  }

  async function downloadAuthenticatedFile(url, fallbackFilename) {
    const res = await authFetch(url);
    if (!res.ok) {
      throw new Error(`HTTP ${res.status}`);
    }
    const blob = await res.blob();
    const disposition = res.headers.get('Content-Disposition') || '';
    const match = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(disposition);
    const filename = match ? decodeURIComponent(match[1]) : fallbackFilename || 'smart-soil-export';
    const objectUrl = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = objectUrl;
    anchor.download = filename;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 2000);
  }

  function getCurrentUser() {
    return currentUser;
  }

  function setCurrentUser(user) {
    currentUser = user || null;
  }

  function getUserRole() {
    return currentUser && currentUser.role ? String(currentUser.role).toUpperCase() : '';
  }

  function hasRole(roles) {
    return Array.isArray(roles) && roles.includes(getUserRole());
  }

  function isAdmin() {
    return hasRole(STAFF_ROLES);
  }

  function getActiveDeviceId() {
    return activeDeviceId;
  }

  function getDeviceSummary() {
    return deviceSummary;
  }

  // Cập nhật danh sách thiết bị của tài khoản và chọn thiết bị đang dùng (nhớ lựa chọn cũ nếu còn hợp lệ)
  function setDeviceSummary(summary) {
    deviceSummary = {
      devices: Array.isArray(summary && summary.devices) ? summary.devices : [],
      has_historical_data: Boolean(summary && summary.has_historical_data),
    };
    const remembered = _storageGet(ACTIVE_DEVICE_KEY);
    const ids = deviceSummary.devices.map((d) => d.device_id);
    if (activeDeviceId && ids.includes(activeDeviceId)) {
      // giữ nguyên
    } else if (remembered && ids.includes(remembered)) {
      activeDeviceId = remembered;
    } else {
      activeDeviceId = ids.length > 0 ? ids[0] : null;
    }
    _storageSet(ACTIVE_DEVICE_KEY, activeDeviceId || '');
  }

  function setActiveDevice(deviceId) {
    const ids = deviceSummary.devices.map((d) => d.device_id);
    activeDeviceId = ids.includes(deviceId) ? deviceId : activeDeviceId;
    _storageSet(ACTIVE_DEVICE_KEY, activeDeviceId || '');
  }

  // Chuỗi query lọc theo thiết bị đang chọn (rỗng nếu chưa có máy: backend tự lọc theo chủ sở hữu)
  function deviceQuery(prefix) {
    return activeDeviceId ? `${prefix}device_id=${encodeURIComponent(activeDeviceId)}` : '';
  }
  function getActiveTab() {
    return activeTab;
  }

  function onTabChange(listener) {
    if (typeof listener === 'function') {
      tabListeners.push(listener);
    }
  }

  function activateTab(tabName, updateHash = true) {
    const nextTab = VALID_TABS.includes(tabName) && (tabName !== 'admin' || isAdmin()) ? tabName : 'overview';
    activeTab = nextTab;

    VALID_TABS.forEach((name) => {
      const btn = document.getElementById(`tab-btn-${name}`);
      const panel = document.getElementById(`panel-${name}`);
      const isSelected = name === nextTab;
      if (btn) {
        btn.setAttribute('aria-selected', String(isSelected));
        btn.tabIndex = isSelected ? 0 : -1;
      }
      if (panel) {
        if (isSelected) {
          panel.removeAttribute('hidden');
        } else {
          panel.setAttribute('hidden', '');
        }
      }
    });

    if (updateHash && window.history && typeof window.history.replaceState === 'function') {
      window.history.replaceState(null, '', `#${nextTab}`);
    }

    tabListeners.forEach((fn) => {
      try {
        fn(nextTab);
      } catch (err) {
        console.warn('Tab change listener warning:', err);
      }
    });

    if (pollingStarted && !document.hidden) {
      if (nextTab === 'admin') {
        if (telemetryTimerId !== null) {
          clearTimeout(telemetryTimerId);
          telemetryTimerId = null;
        }
        if (mapTimerId !== null) {
          clearTimeout(mapTimerId);
          mapTimerId = null;
        }
      } else if (nextTab === 'map') {
        refreshMapData().then(() => scheduleMapPoll());
      } else {
        if (mapTimerId !== null) {
          clearTimeout(mapTimerId);
          mapTimerId = null;
        }
        if (isRefreshingTelemetry) {
          pendingTabRefresh = true;
        } else {
          refreshTelemetryAndAI().then(() => scheduleTelemetryPoll());
        }
      }
    }
  }

  function bindTabEvents() {
    if (tabEventsBound) return;
    tabEventsBound = true;
    const buttons = VALID_TABS.map((t) => document.getElementById(`tab-btn-${t}`)).filter(Boolean);
    buttons.forEach((btn, idx) => {
      btn.addEventListener('click', () => {
        const target = btn.getAttribute('data-tab');
        if (target) activateTab(target, true);
      });

      btn.addEventListener('keydown', (e) => {
        let nextIdx = -1;
        if (e.key === 'ArrowRight') nextIdx = (idx + 1) % buttons.length;
        else if (e.key === 'ArrowLeft') nextIdx = (idx - 1 + buttons.length) % buttons.length;
        else if (e.key === 'Home') nextIdx = 0;
        else if (e.key === 'End') nextIdx = buttons.length - 1;

        if (nextIdx >= 0) {
          e.preventDefault();
          const nextBtn = buttons[nextIdx];
          nextBtn.focus();
          const target = nextBtn.getAttribute('data-tab');
          if (target) activateTab(target, true);
        }
      });
    });
  }

  function registerModule(name, handlers) {
    modules[name] = handlers || {};
  }

  function clearPollingTimers() {
    if (telemetryTimerId !== null) {
      clearTimeout(telemetryTimerId);
      telemetryTimerId = null;
    }
    if (mapTimerId !== null) {
      clearTimeout(mapTimerId);
      mapTimerId = null;
    }
  }

  function getTelemetryPollDelayMs() {
    return deviceIsMeasuring ? 3000 : 12000;
  }

  function scheduleTelemetryPoll() {
    if (telemetryTimerId !== null) {
      clearTimeout(telemetryTimerId);
      telemetryTimerId = null;
    }
    if (!pollingStarted || document.hidden) return;
    telemetryTimerId = window.setTimeout(async () => {
      telemetryTimerId = null;
      if (document.hidden) return;
      await refreshTelemetryAndAI();
      scheduleTelemetryPoll();
    }, getTelemetryPollDelayMs());
  }

  function scheduleMapPoll() {
    if (mapTimerId !== null) {
      clearTimeout(mapTimerId);
      mapTimerId = null;
    }
    if (!pollingStarted || document.hidden || activeTab !== 'map') return;
    mapTimerId = window.setTimeout(async () => {
      mapTimerId = null;
      if (document.hidden || activeTab !== 'map') return;
      await refreshMapData();
      scheduleMapPoll();
    }, 15000);
  }

  function setDeviceMeasuring(isMeasuring) {
    const next = Boolean(isMeasuring);
    const changed = next !== deviceIsMeasuring;
    deviceIsMeasuring = next;
    if (changed && pollingStarted && !document.hidden && telemetryTimerId !== null) {
      scheduleTelemetryPoll();
    }
  }

  async function refreshTelemetryAndAI() {
    if (isRefreshingTelemetry) return;
    const tel = modules.telemetry;
    const wifiMod = modules.wifi;
    isRefreshingTelemetry = true;
    try {
      const tasks = [];
      if (tel && typeof tel.fetchDeviceControl === 'function') {
        tasks.push(tel.fetchDeviceControl());
      }
      if (activeTab === 'overview') {
        if (tel && typeof tel.fetchLatest === 'function') tasks.push(tel.fetchLatest());
      } else if (activeTab === 'analytics') {
        if (tel && typeof tel.fetchLatest === 'function') tasks.push(tel.fetchLatest());
        if (tel && typeof tel.fetchHistoryAndRender === 'function') tasks.push(tel.fetchHistoryAndRender());
        if (tel && typeof tel.fetchRawHistoryAndRender === 'function') tasks.push(tel.fetchRawHistoryAndRender());
      } else if (activeTab === 'system') {
        if (wifiMod && typeof wifiMod.fetchWifiOverview === 'function') tasks.push(wifiMod.fetchWifiOverview());
      }
      await Promise.all(tasks);
    } finally {
      isRefreshingTelemetry = false;
      if (pendingTabRefresh && !document.hidden) {
        pendingTabRefresh = false;
        refreshTelemetryAndAI().then(() => scheduleTelemetryPoll());
      }
    }
  }

  async function refreshMapData() {
    const mapMod = modules.map;
    if (!mapMod || isRefreshingMap) return;
    isRefreshingMap = true;
    try {
      if (typeof mapMod.refreshSoilMap === 'function') {
        await mapMod.refreshSoilMap();
      }
    } finally {
      isRefreshingMap = false;
    }
  }

  async function manualRefresh() {
    const spinner = document.getElementById('refresh-spinner');
    if (spinner) spinner.classList.add('fa-spin');

    const tasks = [refreshTelemetryAndAI()];
    if (activeTab === 'map') {
      tasks.push(refreshMapData());
      if (modules.map && typeof modules.map.loadZonesDropdown === 'function') {
        tasks.push(modules.map.loadZonesDropdown());
      }
    }

    try {
      await Promise.all(tasks);
    } finally {
      if (spinner) {
        setTimeout(() => spinner.classList.remove('fa-spin'), 350);
      }
    }
  }

  function handleVisibilityChange() {
    if (document.hidden) {
      pendingTabRefresh = false;
      clearPollingTimers();
      return;
    }
    if (!pollingStarted) return;
    refreshTelemetryAndAI().then(() => scheduleTelemetryPoll());
    if (activeTab === 'map') {
      refreshMapData().then(() => scheduleMapPoll());
    }
  }

  function stopDashboard() {
    pollingStarted = false;
    pendingTabRefresh = false;
    clearPollingTimers();
    document.removeEventListener('visibilitychange', handleVisibilityChange);
  }

  function startDashboard() {
    if (pollingStarted) return;

    bindTabEvents();
    const initialHash = (window.location.hash || '').replace('#', '');
    const allowedHash = VALID_TABS.includes(initialHash) && (initialHash !== 'admin' || isAdmin());
    activateTab(allowedHash ? initialHash : 'overview', false);
    pollingStarted = true;

    document.addEventListener('visibilitychange', handleVisibilityChange);

    if (modules.map && typeof modules.map.loadZonesDropdown === 'function') {
      modules.map.loadZonesDropdown();
    }
    if (!document.hidden) {
      refreshTelemetryAndAI().then(() => scheduleTelemetryPoll());
      if (activeTab === 'map') {
        refreshMapData().then(() => scheduleMapPoll());
      }
    }
  }

  window.SoilDashboard = {
    activateTab,
    onTabChange,
    getActiveTab,
    parseDateUTC,
    formatTime,
    getRelativeTimeString,
    escapeHtml,
    authFetch,
    downloadAuthenticatedFile,
    onSessionExpired,
    saveTokens,
    clearSession,
    getAccessToken,
    getRefreshToken,
    STAFF_ROLES,
    getCurrentUser,
    setCurrentUser,
    getUserRole,
    hasRole,
    isAdmin,
    getActiveDeviceId,
    getDeviceSummary,
    setDeviceSummary,
    setActiveDevice,
    deviceQuery,
    startDashboard,
    stopDashboard,
    registerModule,
    manualRefresh,
    setDeviceMeasuring,
  };

  window.manualRefresh = manualRefresh;

  // startDashboard được auth.js gọi sau khi đăng nhập thành công (không tự chạy khi chưa xác thực)
})();
