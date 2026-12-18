(function () {
  'use strict';

  const SD = window.SoilDashboard;
  let initialized = false;
  let isAuthSubmitting = false;
  let isClaimSubmitting = false;

  function parseErrorMessage(data, fallback) {
    if (!data) return fallback;
    if (typeof data.detail === 'string' && data.detail.trim()) {
      return data.detail.trim();
    }
    if (Array.isArray(data.detail) && data.detail.length > 0) {
      const first = data.detail[0];
      if (first && typeof first.msg === 'string') {
        return first.msg;
      }
    }
    if (typeof data.message === 'string' && data.message.trim()) {
      return data.message.trim();
    }
    return fallback;
  }

  function setErrorText(elId, message) {
    const el = document.getElementById(elId);
    if (!el) return;
    el.textContent = message || '';
    el.style.display = message ? 'block' : 'none';
  }

  function switchAuthMode(mode) {
    const isRegister = mode === 'register';
    const loginTab = document.getElementById('auth-tab-login');
    const regTab = document.getElementById('auth-tab-register');
    const loginForm = document.getElementById('login-form');
    const regForm = document.getElementById('register-form');

    if (loginTab) {
      loginTab.classList.toggle('is-active', !isRegister);
      loginTab.setAttribute('aria-selected', String(!isRegister));
    }
    if (regTab) {
      regTab.classList.toggle('is-active', isRegister);
      regTab.setAttribute('aria-selected', String(isRegister));
    }
    if (loginForm) loginForm.hidden = isRegister;
    if (regForm) regForm.hidden = !isRegister;
    setErrorText('login-error', '');
    setErrorText('register-error', '');
  }

  function resetClientUiState() {
    closeClaimModal();
    if (SD.telemetry && typeof SD.telemetry.resetState === 'function') {
      SD.telemetry.resetState();
    }
    if (SD.map && typeof SD.map.resetState === 'function') {
      SD.map.resetState();
    }
    if (SD.admin && typeof SD.admin.resetState === 'function') {
      SD.admin.resetState();
    }
  }

  function showAuthScreen(noticeMessage) {
    const authScreen = document.getElementById('auth-screen');
    const appHeader = document.getElementById('app-header');
    const appMain = document.getElementById('app-main');
    const appFooter = document.getElementById('app-footer');
    const adminTab = document.getElementById('tab-btn-admin');
    const adminPanel = document.getElementById('panel-admin');
    const userChip = document.getElementById('user-chip');

    resetClientUiState();
    if (window.location.hash && window.history && typeof window.history.replaceState === 'function') {
      window.history.replaceState(null, '', window.location.pathname + window.location.search);
    }
    if (appHeader) appHeader.hidden = true;
    if (appMain) appMain.hidden = true;
    if (appFooter) appFooter.hidden = true;
    if (adminTab) adminTab.hidden = true;
    if (adminPanel) adminPanel.hidden = true;
    if (userChip) userChip.hidden = true;

    if (SD.landing && typeof SD.landing.showLanding === 'function') {
      SD.landing.showLanding({ isAuthed: false });
      if (noticeMessage) {
        SD.landing.openAuthModal('login');
        setErrorText('login-error', noticeMessage);
      } else {
        SD.landing.closeAuthModal();
      }
      return;
    }

    if (authScreen) authScreen.hidden = false;
    switchAuthMode('login');
    if (noticeMessage) {
      setErrorText('login-error', noticeMessage);
    }
  }

  function applyUserChrome(user) {
    const authScreen = document.getElementById('auth-screen');
    const appHeader = document.getElementById('app-header');
    const appMain = document.getElementById('app-main');
    const appFooter = document.getElementById('app-footer');
    const adminTab = document.getElementById('tab-btn-admin');
    const userChip = document.getElementById('user-chip');
    const userNameEl = document.getElementById('user-chip-name');

    if (SD.landing && typeof SD.landing.hideLanding === 'function') {
      SD.landing.setAuthenticatedMode(true);
      SD.landing.hideLanding();
      SD.landing.closeAuthModal();
    } else {
      if (authScreen) authScreen.hidden = true;
      document.body.classList.remove('modal-open');
    }
    if (appHeader) appHeader.hidden = false;
    if (appMain) appMain.hidden = false;
    if (appFooter) appFooter.hidden = false;

    const isAdmin = Boolean(user && user.role === 'ADMIN');
    if (adminTab) adminTab.hidden = !isAdmin;
    if (userChip) userChip.hidden = false;
    if (userNameEl) {
      const displayName = (user && (user.full_name || user.email)) || 'Tài khoản';
      userNameEl.textContent = isAdmin ? `${displayName} (Quản trị)` : displayName;
    }
  }

  function openLandingPreview(event) {
    if (event) event.preventDefault();
    if (!SD.getCurrentUser()) return;
    const appHeader = document.getElementById('app-header');
    const appMain = document.getElementById('app-main');
    const appFooter = document.getElementById('app-footer');
    if (appHeader) appHeader.hidden = true;
    if (appMain) appMain.hidden = true;
    if (appFooter) appFooter.hidden = true;
    if (SD.landing && typeof SD.landing.showLanding === 'function') {
      SD.landing.closeAuthModal();
      SD.landing.showLanding({ isAuthed: true });
    }
  }

  function returnToDashboardFromLanding() {
    const user = SD.getCurrentUser();
    if (!user) {
      if (SD.landing && typeof SD.landing.openAuthModal === 'function') {
        SD.landing.openAuthModal('login');
      }
      return;
    }
    applyUserChrome(user);
    if (SD.getActiveTab() === 'map' && SD.map && typeof SD.map.refreshSoilMap === 'function') {
      SD.map.refreshSoilMap();
    }
  }

  function setDeviceControlsLocked(locked) {
    const controls = document.querySelectorAll('[data-requires-device]');
    controls.forEach((el) => {
      el.disabled = Boolean(locked);
      if (locked) {
        el.setAttribute('aria-disabled', 'true');
      } else {
        el.removeAttribute('aria-disabled');
      }
    });
  }

  function renderDeviceOwnershipState(summary) {
    const banner = document.getElementById('device-state-banner');
    const iconEl = document.getElementById('device-state-icon');
    const titleEl = document.getElementById('device-state-title');
    const descEl = document.getElementById('device-state-desc');
    const switcher = document.getElementById('device-switcher');
    const claimBtn = document.getElementById('btn-open-claim');
    const unbindBtn = document.getElementById('btn-unbind-device');

    const devices = Array.isArray(summary && summary.devices) ? summary.devices : [];
    const hasHistory = Boolean(summary && summary.has_historical_data);
    const activeId = SD.getActiveDeviceId();

    if (banner) {
      banner.hidden = false;
      banner.classList.remove('state-empty', 'state-connected', 'state-history');
    }

    if (devices.length === 0 && !hasHistory) {
      // Trạng thái 1: Chưa có máy đo và chưa có lịch sử
      if (banner) banner.classList.add('state-empty');
      if (iconEl) iconEl.innerHTML = '<i class="fa-solid fa-qrcode"></i>';
      if (titleEl) titleEl.textContent = 'Chưa có máy đo nào được kết nối';
      if (descEl) {
        descEl.textContent =
          'Bấm «Kết nối máy đo» rồi nhập mã in trên hộp (ví dụ NT-8492K7) hoặc dán nội dung mã QR để bắt đầu đo đất.';
      }
      if (switcher) {
        switcher.innerHTML = '';
        switcher.hidden = true;
      }
      if (claimBtn) claimBtn.hidden = false;
      if (unbindBtn) unbindBtn.hidden = true;
      setDeviceControlsLocked(true);
      if (SD.telemetry && typeof SD.telemetry.syncLiveStatus === 'function') {
        SD.telemetry.syncLiveStatus(null);
      }
      return;
    }

    if (devices.length === 0 && hasHistory) {
      // Trạng thái 3: Đã hủy kết nối máy đo nhưng vẫn còn lịch sử đo trước đó
      if (banner) banner.classList.add('state-history');
      if (iconEl) iconEl.innerHTML = '<i class="fa-solid fa-clock-rotate-left"></i>';
      if (titleEl) titleEl.textContent = 'Thiết bị đã ngắt kết nối — Đang xem dữ liệu lịch sử';
      if (descEl) {
        descEl.textContent =
          'Bạn vẫn có thể xem lại kết quả đo, chẩn đoán AI, biểu đồ và bản đồ cũ. Hãy kết nối máy đo mới để tiếp tục đo ngoài vườn.';
      }
      if (switcher) {
        switcher.innerHTML = '';
        switcher.hidden = true;
      }
      if (claimBtn) claimBtn.hidden = false;
      if (unbindBtn) unbindBtn.hidden = true;
      setDeviceControlsLocked(true);
      if (SD.telemetry && typeof SD.telemetry.syncLiveStatus === 'function') {
        SD.telemetry.syncLiveStatus(null);
      }
      return;
    }

    // Trạng thái 2: Đang sở hữu ít nhất 1 máy đo
    const activeDevice = devices.find((d) => d.device_id === activeId) || devices[0];
    if (banner) banner.classList.add('state-connected');
    if (iconEl) iconEl.innerHTML = '<i class="fa-solid fa-microchip"></i>';
    if (titleEl) {
      const statusText = activeDevice.is_online ? 'Trực tuyến' : 'Ngoại tuyến';
      titleEl.textContent = `${activeDevice.name || activeDevice.device_id} · ${statusText}`;
    }
    if (descEl) {
      descEl.textContent =
        devices.length > 1
          ? `Tài khoản đang quản lý ${devices.length} máy đo. Chọn máy muốn thao tác ở danh sách bên cạnh.`
          : `Mã máy đang dùng: ${activeDevice.device_id}. Mọi số liệu đo được sẽ lưu riêng cho tài khoản của bạn.`;
    }

    if (switcher) {
      switcher.innerHTML = devices
        .map((d) => {
          const label = d.name ? `${d.name} (${d.device_id})` : d.device_id;
          const selected = d.device_id === activeDevice.device_id ? ' selected' : '';
          return `<option value="${SD.escapeHtml(d.device_id)}"${selected}>${SD.escapeHtml(label)}</option>`;
        })
        .join('');
      switcher.hidden = devices.length <= 1;
    }
    if (claimBtn) claimBtn.hidden = false;
    if (unbindBtn) unbindBtn.hidden = false;
    setDeviceControlsLocked(false);
    if (SD.telemetry && typeof SD.telemetry.syncLiveStatus === 'function') {
      SD.telemetry.syncLiveStatus(null);
    }
  }

  async function loadMyDevices() {
    try {
      const res = await SD.authFetch('/api/v1/devices/my');
      if (!res.ok) return null;
      const summary = await res.json();
      SD.setDeviceSummary(summary);
      renderDeviceOwnershipState(summary);
      return summary;
    } catch (err) {
      console.warn('Không thể tải danh sách máy đo:', err);
      return null;
    }
  }

  async function enterAuthenticatedApp(user) {
    resetClientUiState();
    SD.setCurrentUser(user);
    applyUserChrome(user);
    await loadMyDevices();
    SD.startDashboard();
    if (SD.getActiveTab() === 'admin' && SD.admin && typeof SD.admin.loadAdminDashboard === 'function') {
      SD.admin.loadAdminDashboard();
    }
  }

  async function handleLoginSubmit(event) {
    event.preventDefault();
    if (isAuthSubmitting) return;
    const email = (document.getElementById('login-email')?.value || '').trim();
    const password = document.getElementById('login-password')?.value || '';
    if (!email || !password) {
      setErrorText('login-error', 'Vui lòng nhập đầy đủ email và mật khẩu.');
      return;
    }

    isAuthSubmitting = true;
    setErrorText('login-error', '');
    const btn = document.getElementById('btn-login-submit');
    if (btn) btn.disabled = true;

    try {
      const res = await fetch('/api/v1/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email, password }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('login-error', parseErrorMessage(data, 'Email hoặc mật khẩu không chính xác.'));
        return;
      }
      SD.saveTokens(data);
      const pwEl = document.getElementById('login-password');
      if (pwEl) pwEl.value = '';
      await enterAuthenticatedApp(data.user);
    } catch (_) {
      setErrorText('login-error', 'Không thể kết nối máy chủ. Vui lòng thử lại.');
    } finally {
      isAuthSubmitting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleRegisterSubmit(event) {
    event.preventDefault();
    if (isAuthSubmitting) return;
    const fullName = (document.getElementById('register-full-name')?.value || '').trim();
    const email = (document.getElementById('register-email')?.value || '').trim();
    const phone = (document.getElementById('register-phone')?.value || '').trim();
    const password = document.getElementById('register-password')?.value || '';

    if (!fullName || !email || password.length < 8) {
      setErrorText('register-error', 'Vui lòng nhập họ tên, email hợp lệ và mật khẩu tối thiểu 8 ký tự.');
      return;
    }

    isAuthSubmitting = true;
    setErrorText('register-error', '');
    const btn = document.getElementById('btn-register-submit');
    if (btn) btn.disabled = true;

    try {
      const payload = { full_name: fullName, email, password };
      if (phone) payload.phone = phone;
      const res = await fetch('/api/v1/auth/register', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('register-error', parseErrorMessage(data, 'Không thể tạo tài khoản.'));
        return;
      }
      SD.saveTokens(data);
      const pwEl = document.getElementById('register-password');
      if (pwEl) pwEl.value = '';
      await enterAuthenticatedApp(data.user);
    } catch (_) {
      setErrorText('register-error', 'Không thể kết nối máy chủ. Vui lòng thử lại.');
    } finally {
      isAuthSubmitting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleLogout() {
    try {
      const token = SD.getAccessToken();
      if (token) {
        await fetch('/api/v1/auth/logout', {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Authorization: `Bearer ${token}`,
          },
          body: JSON.stringify({ revoke_all: false }),
        });
      }
    } catch (_) {
      // Vẫn xóa phiên cục bộ nếu mạng tạm gián đoạn
    } finally {
      if (typeof SD.stopDashboard === 'function') {
        SD.stopDashboard();
      }
      SD.clearSession();
      SD.setDeviceSummary({ devices: [], has_historical_data: false });
      showAuthScreen('');
    }
  }

  function openClaimModal() {
    const modal = document.getElementById('claim-modal');
    const input = document.getElementById('claim-code-input');
    setErrorText('claim-error', '');
    if (modal) modal.hidden = false;
    if (input) {
      input.value = '';
      window.setTimeout(() => input.focus(), 40);
    }
  }

  function closeClaimModal() {
    const modal = document.getElementById('claim-modal');
    if (modal) modal.hidden = true;
    setErrorText('claim-error', '');
  }

  async function handleClaimSubmit() {
    if (isClaimSubmitting) return;
    const input = document.getElementById('claim-code-input');
    const rawCode = (input?.value || '').trim();
    if (!rawCode) {
      setErrorText('claim-error', 'Vui lòng nhập mã in trên hộp máy đo hoặc dán nội dung mã QR.');
      return;
    }

    isClaimSubmitting = true;
    setErrorText('claim-error', '');
    const btn = document.getElementById('btn-claim-submit');
    if (btn) btn.disabled = true;

    try {
      const res = await SD.authFetch('/api/v1/devices/claim', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ claim_code: rawCode }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('claim-error', parseErrorMessage(data, 'Không thể ghép nối máy đo.'));
        return;
      }
      closeClaimModal();
      await loadMyDevices();
      if (data && data.device_id) {
        SD.setActiveDevice(data.device_id);
        renderDeviceOwnershipState(SD.getDeviceSummary());
      }
      await SD.manualRefresh();
    } catch (_) {
      setErrorText('claim-error', 'Không thể kết nối máy chủ để ghép nối máy đo.');
    } finally {
      isClaimSubmitting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleUnbindActiveDevice() {
    const deviceId = SD.getActiveDeviceId();
    if (!deviceId) return;
    const ok = window.confirm(
      `Hủy kết nối máy đo "${deviceId}" khỏi tài khoản của bạn? Dữ liệu đo cũ của bạn vẫn được giữ nguyên trong lịch sử.`
    );
    if (!ok) return;

    const btn = document.getElementById('btn-unbind-device');
    if (btn) btn.disabled = true;
    try {
      const res = await SD.authFetch(`/api/v1/devices/${encodeURIComponent(deviceId)}/unbind`, {
        method: 'POST',
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        window.alert(parseErrorMessage(data, 'Không thể hủy kết nối máy đo.'));
        return;
      }
      await loadMyDevices();
      await SD.manualRefresh();
    } catch (_) {
      window.alert('Không thể kết nối máy chủ để hủy kết nối máy đo.');
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function handleDeviceSwitcherChange(event) {
    const nextId = event.target.value;
    if (!nextId) return;
    SD.setActiveDevice(nextId);
    renderDeviceOwnershipState(SD.getDeviceSummary());
    await SD.manualRefresh();
    if (SD.map && typeof SD.map.loadZonesDropdown === 'function') {
      SD.map.loadZonesDropdown();
    }
  }

  async function handleDownloadClick(event) {
    const btn = event.target.closest('[data-download-url]');
    if (!btn) return;
    event.preventDefault();
    const baseUrl = btn.getAttribute('data-download-url');
    if (!baseUrl) return;
    const fallbackName = btn.getAttribute('data-download-name') || 'smart-soil-export';

    let finalUrl = baseUrl;
    if (baseUrl.startsWith('/api/v1/telemetry/')) {
      const prefix = baseUrl.includes('?') ? '&' : '?';
      finalUrl = `${baseUrl}${SD.deviceQuery(prefix)}`;
    }

    const prevDisabled = btn.disabled;
    btn.disabled = true;
    try {
      await SD.downloadAuthenticatedFile(finalUrl, fallbackName);
    } catch (err) {
      window.alert(`Không thể tải tệp xuất dữ liệu (${err.message || 'lỗi mạng'}).`);
    } finally {
      btn.disabled = prevDisabled;
    }
  }

  function bindEvents() {
    if (initialized) return;
    initialized = true;

    document.getElementById('auth-tab-login')?.addEventListener('click', () => switchAuthMode('login'));
    document.getElementById('auth-tab-register')?.addEventListener('click', () => switchAuthMode('register'));
    document.getElementById('login-form')?.addEventListener('submit', handleLoginSubmit);
    document.getElementById('register-form')?.addEventListener('submit', handleRegisterSubmit);
    document.getElementById('btn-logout')?.addEventListener('click', handleLogout);
    document.getElementById('btn-landing-logout')?.addEventListener('click', handleLogout);
    document.getElementById('btn-brand-landing')?.addEventListener('click', openLandingPreview);
    document.getElementById('btn-landing-return-app')?.addEventListener('click', returnToDashboardFromLanding);
    document.getElementById('btn-landing-open-dashboard')?.addEventListener('click', returnToDashboardFromLanding);

    document.getElementById('btn-open-claim')?.addEventListener('click', openClaimModal);
    document.getElementById('btn-claim-close')?.addEventListener('click', closeClaimModal);
    document.getElementById('btn-claim-cancel')?.addEventListener('click', closeClaimModal);
    document.getElementById('btn-claim-submit')?.addEventListener('click', handleClaimSubmit);
    document.getElementById('claim-code-input')?.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        handleClaimSubmit();
      }
    });
    document.getElementById('claim-modal')?.addEventListener('click', (e) => {
      if (e.target && e.target.id === 'claim-modal') {
        closeClaimModal();
      }
    });
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        const modal = document.getElementById('claim-modal');
        if (modal && !modal.hidden) closeClaimModal();
      }
    });

    document.getElementById('btn-unbind-device')?.addEventListener('click', handleUnbindActiveDevice);
    document.getElementById('device-switcher')?.addEventListener('change', handleDeviceSwitcherChange);
    document.addEventListener('click', handleDownloadClick);

    SD.onSessionExpired(() => {
      SD.setDeviceSummary({ devices: [], has_historical_data: false });
      showAuthScreen('Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.');
    });
  }

  async function bootstrapAuth() {
    bindEvents();
    if (!SD.getAccessToken() && !SD.getRefreshToken()) {
      showAuthScreen('');
      return;
    }

    try {
      const res = await SD.authFetch('/api/v1/auth/me');
      if (!res.ok) {
        SD.clearSession();
        showAuthScreen('');
        return;
      }
      const user = await res.json();
      await enterAuthenticatedApp(user);
    } catch (_) {
      showAuthScreen('Không thể xác thực phiên đăng nhập. Vui lòng đăng nhập lại.');
    }
  }

  const api = {
    loadMyDevices,
    openClaimModal,
    closeClaimModal,
    switchAuthMode,
    renderDeviceOwnershipState,
  };

  SD.auth = api;
  SD.registerModule('auth', api);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrapAuth);
  } else {
    bootstrapAuth();
  }
})();
