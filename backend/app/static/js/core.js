(function () {
  'use strict';

  const VALID_TABS = ['overview', 'analytics', 'map', 'system'];
  const tabListeners = [];
  const modules = {};
  let activeTab = 'overview';
  let pollingStarted = false;
  let isRefreshingTelemetry = false;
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

  function _readStoredAdminKey() {
    try {
      return (window.localStorage.getItem('smartsoil_admin_key') || '').trim();
    } catch (_) {
      return '';
    }
  }

  function _saveStoredAdminKey(key) {
    try {
      if (key) {
        window.localStorage.setItem('smartsoil_admin_key', key);
      } else {
        window.localStorage.removeItem('smartsoil_admin_key');
      }
    } catch (_) {
      // Bỏ qua nếu trình duyệt chặn localStorage
    }
  }

  async function adminFetch(url, options = {}) {
    const buildInit = (adminKey) => {
      const headers = new Headers(options.headers || {});
      if (adminKey) {
        headers.set('X-Admin-Key', adminKey);
      }
      return { ...options, headers };
    };

    const storedKey = _readStoredAdminKey();
    let res = await fetch(url, buildInit(storedKey));
    if (res.status === 401 || res.status === 403) {
      const entered = window.prompt('Nhập mã quản trị (ADMIN_API_KEY) để thực hiện thao tác này:');
      if (entered && entered.trim()) {
        const cleanKey = entered.trim();
        _saveStoredAdminKey(cleanKey);
        res = await fetch(url, buildInit(cleanKey));
      }
    }
    return res;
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
    const nextTab = VALID_TABS.includes(tabName) ? tabName : 'overview';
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
  }

  function bindTabEvents() {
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

  async function refreshTelemetryAndAI() {
    const tel = modules.telemetry;
    if (!tel || isRefreshingTelemetry) return;
    isRefreshingTelemetry = true;
    try {
      const tasks = [];
      if (typeof tel.fetchDeviceControl === 'function') tasks.push(tel.fetchDeviceControl());
      if (typeof tel.fetchLatest === 'function') tasks.push(tel.fetchLatest());
      if (typeof tel.fetchHistoryAndRender === 'function') tasks.push(tel.fetchHistoryAndRender());
      if (typeof tel.fetchRawHistoryAndRender === 'function') tasks.push(tel.fetchRawHistoryAndRender());
      await Promise.all(tasks);
    } finally {
      isRefreshingTelemetry = false;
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

    const tasks = [refreshTelemetryAndAI(), refreshMapData()];
    if (modules.map && typeof modules.map.loadZonesDropdown === 'function') {
      tasks.push(modules.map.loadZonesDropdown());
    }

    try {
      await Promise.all(tasks);
    } finally {
      if (spinner) {
        setTimeout(() => spinner.classList.remove('fa-spin'), 350);
      }
    }
  }

  function startDashboard() {
    if (pollingStarted) return;
    pollingStarted = true;

    bindTabEvents();
    const initialHash = (window.location.hash || '').replace('#', '');
    activateTab(VALID_TABS.includes(initialHash) ? initialHash : 'overview', false);

    if (modules.map && typeof modules.map.loadZonesDropdown === 'function') {
      modules.map.loadZonesDropdown();
    }
    refreshTelemetryAndAI();
    refreshMapData();

    setInterval(refreshTelemetryAndAI, 3000);
    setInterval(refreshMapData, 10000);
  }

  window.SoilDashboard = {
    activateTab,
    onTabChange,
    getActiveTab,
    parseDateUTC,
    formatTime,
    getRelativeTimeString,
    escapeHtml,
    adminFetch,
    registerModule,
    manualRefresh,
  };

  window.manualRefresh = manualRefresh;

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', startDashboard);
  } else {
    startDashboard();
  }
})();
