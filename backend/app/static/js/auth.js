(function () {
  'use strict';

  const SD = window.SoilDashboard;
  const GOOGLE_GSI_SRC = 'https://accounts.google.com/gsi/client';
  const DEFAULT_AUTH_CONFIG = {
    email_enabled: true,
    sms_enabled: false,
    sms_provider: 'firebase',
    firebase_web_config: null,
    google_enabled: false,
    google_web_client_id: null,
    otp_expire_seconds: 300,
  };
  const AUTH_FORM_IDS = {
    login: 'login-form',
    register: 'register-form',
    otp: 'otp-verify-form',
    forgot: 'forgot-password-form',
    reset: 'reset-password-form',
  };
  const AUTH_ERROR_IDS = [
    'login-error',
    'register-error',
    'otp-error',
    'forgot-error',
    'reset-error',
    'google-error',
  ];
  const AUTH_NOTICE_IDS = ['login-notice', 'otp-notice', 'reset-notice'];
  const ROLE_LABELS = {
    SUPER_ADMIN: 'Siêu quản trị',
    ADMIN: 'Quản trị',
    TECHNICIAN: 'Kỹ thuật viên',
  };

  let initialized = false;
  let isAuthSubmitting = false;
  let isClaimSubmitting = false;
  let isProfileExporting = false;
  let isProfileDeleting = false;
  let isProfileOtpSending = false;
  let profileDeleteOtpTimerId = null;
  let authConfig = { ...DEFAULT_AUTH_CONFIG };
  let authConfigLoaded = false;
  let currentAuthMode = 'login';
  let pendingOtp = null;
  let resendTimerId = null;
  let googleScriptPromise = null;
  let googleInitialized = false;
  let lastRenderedGoogleKey = '';

  function parseErrorMessage(data, fallback) {
    if (!data) return fallback;
    if (typeof data.detail === 'string' && data.detail.trim()) {
      return data.detail.trim();
    }
    if (Array.isArray(data.detail) && data.detail.length > 0) {
      const first = data.detail[0];
      if (first && typeof first.msg === 'string') {
        const cleaned = first.msg.replace(/^Value error,\s*/i, '').trim();
        return cleaned || first.msg;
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

  function clearAllAuthMessages() {
    AUTH_ERROR_IDS.forEach((id) => setErrorText(id, ''));
    AUTH_NOTICE_IDS.forEach((id) => setErrorText(id, ''));
    const verifyBtn = document.getElementById('btn-login-verify-otp');
    if (verifyBtn) verifyBtn.hidden = true;
  }

  function clearResendCountdown() {
    if (resendTimerId !== null) {
      window.clearInterval(resendTimerId);
      resendTimerId = null;
    }
    ['btn-otp-resend', 'btn-reset-resend'].forEach((id) => {
      const btn = document.getElementById(id);
      if (btn) {
        btn.disabled = false;
        btn.textContent = 'Gửi lại mã';
      }
    });
  }

  function startResendCountdown(btnId, seconds) {
    clearResendCountdown();
    const btn = document.getElementById(btnId);
    let remaining = Math.ceil(Number(seconds) || 0);
    if (!btn || remaining <= 0) return;

    btn.disabled = true;
    btn.textContent = `Gửi lại mã (${remaining}s)`;
    resendTimerId = window.setInterval(() => {
      remaining -= 1;
      if (remaining <= 0) {
        clearResendCountdown();
        return;
      }
      btn.disabled = true;
      btn.textContent = `Gửi lại mã (${remaining}s)`;
    }, 1000);
  }

  function isSmsAuthAvailable() {
    return Boolean(
      authConfig.sms_enabled &&
      authConfig.firebase_web_config &&
      authConfig.firebase_web_config.api_key &&
      authConfig.firebase_web_config.auth_domain &&
      authConfig.firebase_web_config.project_id &&
      authConfig.firebase_web_config.app_id
    );
  }

  function getSelectedChannel(groupName) {
    const checked = document.querySelector(`input[name="${groupName}"]:checked`);
    const value = checked ? checked.value : 'email';
    if (value === 'sms' && !isSmsAuthAvailable()) return 'email';
    return value === 'sms' ? 'sms' : 'email';
  }

  function syncChannelPickerStyles(pickerId) {
    const picker = document.getElementById(pickerId);
    if (!picker) return;
    picker.querySelectorAll('.auth-channel-option').forEach((label) => {
      const input = label.querySelector('input[type="radio"]');
      label.classList.toggle('is-selected', Boolean(input && input.checked));
    });
  }

  function formatChannelLabel(channel) {
    return channel === 'sms' ? 'SMS (Firebase)' : 'Gmail';
  }

  function setOtpChannelSelection(channel) {
    const normalized = channel === 'sms' && isSmsAuthAvailable() ? 'sms' : 'email';
    const target = document.querySelector(`input[name="otp-channel"][value="${normalized}"]`);
    if (target) target.checked = true;
    syncChannelPickerStyles('otp-channel-picker');
    return normalized;
  }

  function updateResumeOtpHint() {
    const hint = document.getElementById('otp-verify-hint');
    if (!hint || !pendingOtp) return;
    const label = formatChannelLabel(pendingOtp.channel);
    const dest = pendingOtp.channel === 'sms' && pendingOtp.phoneE164 ? pendingOtp.phoneE164 : pendingOtp.identifier;
    hint.textContent = `Tài khoản ${dest} chưa được xác thực. Nhập mã OTP 6 số đã nhận qua ${label} hoặc bấm «Gửi lại mã» để nhận mã mới.`;
  }

  function syncRegisterPhoneRequirement() {
    const isSms = getSelectedChannel('register-channel') === 'sms';
    const phoneInput = document.getElementById('register-phone');
    const phoneLabel = document.getElementById('register-phone-label');
    const phoneHint = document.getElementById('register-phone-hint');
    if (phoneInput) phoneInput.required = isSms;
    if (phoneLabel) {
      phoneLabel.textContent = isSms
        ? 'Số điện thoại (bắt buộc cho SMS)'
        : 'Số điện thoại (không bắt buộc)';
    }
    if (phoneHint) phoneHint.hidden = !isSms;
  }

  function isGoogleSignInAvailable() {
    return Boolean(authConfig.google_enabled && authConfig.google_web_client_id);
  }

  function isGoogleSignInVisible() {
    const authScreen = document.getElementById('auth-screen');
    const isTabMode = currentAuthMode === 'login' || currentAuthMode === 'register';
    return Boolean(
      authScreen &&
      !authScreen.hidden &&
      isTabMode &&
      !SD.getCurrentUser() &&
      isGoogleSignInAvailable()
    );
  }

  function updateGoogleSectionVisibility() {
    const wrap = document.getElementById('google-signin-wrap');
    if (!wrap) return;
    const isTabMode = currentAuthMode === 'login' || currentAuthMode === 'register';
    wrap.hidden = !(isTabMode && isGoogleSignInAvailable());
  }

  function applyAuthConfigToUi() {
    const smsAvailable = isSmsAuthAvailable();
    [
      { pickerId: 'register-channel-picker', groupName: 'register-channel' },
      { pickerId: 'forgot-channel-picker', groupName: 'forgot-channel' },
      { pickerId: 'otp-channel-picker', groupName: 'otp-channel' },
    ].forEach(({ pickerId, groupName }) => {
      const picker = document.getElementById(pickerId);
      if (!picker) return;
      const smsOption = picker.querySelector('.auth-channel-option[data-channel="sms"]');
      const smsInput = smsOption ? smsOption.querySelector('input[type="radio"]') : null;
      const emailInput = picker.querySelector(`input[name="${groupName}"][value="email"]`);
      if (smsOption && smsInput) {
        smsInput.disabled = !smsAvailable;
        smsOption.hidden = !smsAvailable;
        if (!smsAvailable && smsInput.checked && emailInput) {
          emailInput.checked = true;
        }
      }
      syncChannelPickerStyles(pickerId);
    });
    syncRegisterPhoneRequirement();
    updateGoogleSectionVisibility();
    if (isGoogleSignInVisible()) {
      ensureGoogleSignInReady();
    }
  }

  async function loadAuthConfig() {
    if (authConfigLoaded) return authConfig;
    authConfigLoaded = true;
    try {
      const res = await fetch('/api/v1/auth/config');
      if (res.ok) {
        const data = await res.json().catch(() => null);
        if (data && typeof data === 'object') {
          authConfig = {
            ...DEFAULT_AUTH_CONFIG,
            email_enabled: Boolean(data.email_enabled),
            sms_enabled: Boolean(data.sms_enabled),
            sms_provider: data.sms_provider || 'firebase',
            firebase_web_config:
              data.firebase_web_config && typeof data.firebase_web_config === 'object'
                ? data.firebase_web_config
                : null,
            google_enabled: Boolean(data.google_enabled),
            google_web_client_id: data.google_web_client_id || null,
            otp_expire_seconds: Number(data.otp_expire_seconds) || 300,
          };
        }
      }
    } catch (_) {
      authConfig = { ...DEFAULT_AUTH_CONFIG };
    }
    applyAuthConfigToUi();
    return authConfig;
  }

  function loadGoogleGsiScript() {
    if (window.google && window.google.accounts && window.google.accounts.id) {
      return Promise.resolve();
    }
    if (googleScriptPromise) return googleScriptPromise;
    googleScriptPromise = new Promise((resolve, reject) => {
      const existing = document.querySelector(`script[src="${GOOGLE_GSI_SRC}"]`);
      if (existing) {
        existing.addEventListener('load', () => resolve(), { once: true });
        existing.addEventListener('error', () => reject(new Error('GSI load failed')), { once: true });
        return;
      }
      const script = document.createElement('script');
      script.src = GOOGLE_GSI_SRC;
      script.async = true;
      script.defer = true;
      script.onload = () => resolve();
      script.onerror = () => reject(new Error('GSI load failed'));
      document.head.appendChild(script);
    });
    return googleScriptPromise;
  }

  function computeGoogleButtonWidth(btnEl) {
    const wrapEl = document.getElementById('google-signin-wrap');
    const containerWidth = btnEl.clientWidth || (wrapEl ? wrapEl.clientWidth : 0);
    return Math.min(380, Math.max(220, Math.floor(containerWidth || (window.innerWidth - 70) || 320)));
  }

  function renderGoogleButton() {
    if (!isGoogleSignInVisible()) return;
    if (!(window.google && window.google.accounts && window.google.accounts.id)) return;
    const btnEl = document.getElementById('google-signin-btn');
    if (!btnEl) return;

    const targetWidth = computeGoogleButtonWidth(btnEl);
    const buttonText = targetWidth < 310 ? 'signin_with' : 'continue_with';
    const renderKey = `${targetWidth}:${buttonText}`;
    if (lastRenderedGoogleKey === renderKey && btnEl.childElementCount > 0) {
      return;
    }

    lastRenderedGoogleKey = renderKey;
    btnEl.innerHTML = '';
    window.google.accounts.id.renderButton(btnEl, {
      theme: 'outline',
      size: 'large',
      width: targetWidth,
      text: buttonText,
      locale: 'vi',
    });
  }

  async function ensureGoogleSignInReady() {
    if (!isGoogleSignInVisible()) return;
    const btnEl = document.getElementById('google-signin-btn');
    if (!btnEl) return;
    try {
      await loadGoogleGsiScript();
      if (!isGoogleSignInVisible()) return;
      if (!(window.google && window.google.accounts && window.google.accounts.id)) return;
      if (!googleInitialized) {
        window.google.accounts.id.initialize({
          client_id: authConfig.google_web_client_id,
          callback: handleGoogleCredential,
        });
        googleInitialized = true;
      }
      renderGoogleButton();
    } catch (_) {
      googleScriptPromise = null;
      lastRenderedGoogleKey = '';
      setErrorText('google-error', 'Không thể tải nút đăng nhập Google. Vui lòng thử lại sau.');
    }
  }

  async function handleGoogleCredential(response) {
    if (isAuthSubmitting || !response || !response.credential) return;
    isAuthSubmitting = true;
    setErrorText('google-error', '');
    try {
      const res = await fetch('/api/v1/auth/google', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id_token: response.credential }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('google-error', parseErrorMessage(data, 'Đăng nhập bằng Google không thành công.'));
        return;
      }
      SD.saveTokens(data);
      pendingOtp = null;
      clearResendCountdown();
      await enterAuthenticatedApp(data.user);
    } catch (_) {
      setErrorText('google-error', 'Không thể kết nối máy chủ để đăng nhập bằng Google.');
    } finally {
      isAuthSubmitting = false;
    }
  }

  function sanitizeOtpInput(event) {
    const input = event.target;
    if (!input) return;
    input.value = input.value.replace(/\D/g, '').slice(0, 6);
  }

  function switchAuthMode(mode) {
    const normalized = Object.prototype.hasOwnProperty.call(AUTH_FORM_IDS, mode) ? mode : 'login';
    const isTabMode = normalized === 'login' || normalized === 'register';
    const isRegister = normalized === 'register';
    currentAuthMode = normalized;
    clearResendCountdown();

    const authSwitch = document.querySelector('#auth-screen .auth-switch');
    const loginTab = document.getElementById('auth-tab-login');
    const regTab = document.getElementById('auth-tab-register');

    if (authSwitch) authSwitch.hidden = !isTabMode;
    if (loginTab) {
      loginTab.classList.toggle('is-active', !isRegister);
      loginTab.setAttribute('aria-selected', String(!isRegister));
    }
    if (regTab) {
      regTab.classList.toggle('is-active', isRegister);
      regTab.setAttribute('aria-selected', String(isRegister));
    }

    Object.entries(AUTH_FORM_IDS).forEach(([key, formId]) => {
      const form = document.getElementById(formId);
      if (form) form.hidden = key !== normalized;
    });

    clearAllAuthMessages();
    updateGoogleSectionVisibility();
    if (isGoogleSignInVisible()) {
      ensureGoogleSignInReady();
    }
  }

  function resetClientUiState() {
    clearResendCountdown();
    pendingOtp = null;
    if (SD.firebasePhone && typeof SD.firebasePhone.reset === 'function') {
      SD.firebasePhone.reset();
    }
    closeClaimModal();
    closeProfileModal();
    if (SD.telemetry && typeof SD.telemetry.resetState === 'function') {
      SD.telemetry.resetState();
    }
    if (SD.ai && typeof SD.ai.resetState === 'function') {
      SD.ai.resetState();
    }
    if (SD.map && typeof SD.map.resetState === 'function') {
      SD.map.resetState();
    }
    if (SD.admin && typeof SD.admin.resetState === 'function') {
      SD.admin.resetState();
    }
    if (SD.adminUi && typeof SD.adminUi.closeDrawer === 'function') {
      SD.adminUi.closeDrawer();
    }
  }

  function showAuthScreen(noticeMessage, isSuccessNotice) {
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

    const targetFeedbackId = isSuccessNotice ? 'login-notice' : 'login-error';

    if (SD.landing && typeof SD.landing.showLanding === 'function') {
      SD.landing.showLanding({ isAuthed: false });
      if (noticeMessage) {
        SD.landing.openAuthModal('login');
        setErrorText(targetFeedbackId, noticeMessage);
      } else {
        SD.landing.closeAuthModal();
      }
      return;
    }

    if (authScreen) authScreen.hidden = false;
    switchAuthMode('login');
    if (noticeMessage) {
      setErrorText(targetFeedbackId, noticeMessage);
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

    const isAdmin = SD.isAdmin();
    if (adminTab) adminTab.hidden = !isAdmin;
    if (userChip) userChip.hidden = false;
    if (userNameEl) {
      const displayName = (user && (user.full_name || user.email)) || 'Tài khoản';
      const role = typeof SD.getUserRole === 'function' ? SD.getUserRole() : String((user && user.role) || '').toUpperCase();
      const roleLabel = ROLE_LABELS[role] || '';
      userNameEl.textContent = roleLabel ? `${displayName} (${roleLabel})` : displayName;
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
    setErrorText('login-notice', '');
    const verifyBtn = document.getElementById('btn-login-verify-otp');
    if (verifyBtn) verifyBtn.hidden = true;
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
        const msg = parseErrorMessage(data, 'Email hoặc mật khẩu không chính xác.');
        setErrorText('login-error', msg);
        if (res.status === 403 && msg.toLowerCase().includes('chưa được xác thực')) {
          const headerChannel = (res.headers.get('X-Auth-Verification-Channel') || '').trim().toLowerCase();
          const headerPhone = (res.headers.get('X-Auth-Verification-Phone') || '').trim() || null;
          const smsAvailable = isSmsAuthAvailable();
          let resolvedChannel = 'email';
          if (headerChannel === 'sms' && smsAvailable) {
            resolvedChannel = 'sms';
          } else if (headerChannel === 'email') {
            resolvedChannel = 'email';
          } else if (
            pendingOtp &&
            pendingOtp.identifier &&
            pendingOtp.identifier.toLowerCase() === email.toLowerCase() &&
            pendingOtp.channel === 'sms' &&
            smsAvailable
          ) {
            resolvedChannel = 'sms';
          }
          pendingOtp = {
            identifier: email,
            email,
            phoneE164: headerPhone || (pendingOtp && pendingOtp.phoneE164) || null,
            channel: resolvedChannel,
            purpose: 'REGISTER',
            returnMode: 'login',
          };
          if (verifyBtn) verifyBtn.hidden = false;
        }
        return;
      }
      SD.saveTokens(data);
      pendingOtp = null;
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

  function openPendingOtpFromLogin() {
    if (!pendingOtp) {
      const email = (document.getElementById('login-email')?.value || '').trim();
      pendingOtp = {
        identifier: email,
        email,
        phoneE164: null,
        channel: 'email',
        purpose: 'REGISTER',
        returnMode: 'login',
      };
    } else {
      pendingOtp.returnMode = 'login';
    }
    switchAuthMode('otp');
    const channelWrap = document.getElementById('otp-channel-wrap');
    if (channelWrap) channelWrap.hidden = !isSmsAuthAvailable();
    pendingOtp.channel = setOtpChannelSelection(pendingOtp.channel);
    updateResumeOtpHint();
    const codeInput = document.getElementById('otp-code-input');
    if (codeInput) {
      codeInput.value = '';
      window.setTimeout(() => codeInput.focus(), 40);
    }
  }

  async function handleRegisterSubmit(event) {
    event.preventDefault();
    if (isAuthSubmitting) return;
    const fullName = (document.getElementById('register-full-name')?.value || '').trim();
    const email = (document.getElementById('register-email')?.value || '').trim();
    const phone = (document.getElementById('register-phone')?.value || '').trim();
    const password = document.getElementById('register-password')?.value || '';
    const channel = getSelectedChannel('register-channel');

    if (!fullName || !email || password.length < 8) {
      setErrorText('register-error', 'Vui lòng nhập họ tên, email hợp lệ và mật khẩu tối thiểu 8 ký tự.');
      return;
    }
    if (channel === 'sms') {
      if (!phone) {
        setErrorText('register-error', 'Vui lòng nhập số điện thoại Việt Nam khi chọn xác thực qua SMS.');
        return;
      }
      if (SD.firebasePhone && !SD.firebasePhone.normalizeVnPhoneToE164(phone)) {
        setErrorText('register-error', 'Số điện thoại không hợp lệ. Vui lòng nhập số di động Việt Nam hợp lệ.');
        return;
      }
    }

    isAuthSubmitting = true;
    setErrorText('register-error', '');
    const btn = document.getElementById('btn-register-submit');
    if (btn) btn.disabled = true;

    try {
      const payload = {
        full_name: fullName,
        email,
        password,
        verification_channel: channel,
      };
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
      const pwEl = document.getElementById('register-password');
      if (pwEl) pwEl.value = '';

      if (data && data.requires_verification) {
        const resolvedChannel = data.channel || channel;
        const expireMinutes = Math.max(
          1,
          Math.round((Number(data.expires_in_seconds) || authConfig.otp_expire_seconds || 300) / 60)
        );
        const phoneE164 =
          data.phone_e164 ||
          (phone && SD.firebasePhone ? SD.firebasePhone.normalizeVnPhoneToE164(phone) : null);

        if (resolvedChannel === 'sms' && phoneE164) {
          pendingOtp = {
            identifier: phone,
            phoneE164,
            email,
            channel: 'sms',
            purpose: 'REGISTER',
            returnMode: 'register',
          };
          switchAuthMode('otp');
          const channelWrap = document.getElementById('otp-channel-wrap');
          if (channelWrap) channelWrap.hidden = true;
          setOtpChannelSelection('sms');
          const dest = data.masked_destination || phoneE164;
          const hint = document.getElementById('otp-verify-hint');
          if (hint) {
            hint.textContent = `Đang gửi mã xác thực SMS qua Firebase tới ${dest}…`;
          }
          const codeInput = document.getElementById('otp-code-input');
          if (codeInput) {
            codeInput.value = '';
            window.setTimeout(() => codeInput.focus(), 40);
          }

          try {
            await SD.firebasePhone.sendSmsCode(authConfig.firebase_web_config, phoneE164);
            if (hint) {
              hint.textContent = `Mã xác thực SMS 6 số đã được gửi qua Firebase tới ${dest}. Mã có hiệu lực trong ${expireMinutes} phút.`;
            }
            startResendCountdown('btn-otp-resend', data.resend_after_seconds || 60);
          } catch (smsErr) {
            if (hint) {
              hint.textContent = `Tài khoản đã được tạo nhưng chưa gửi được mã SMS tới ${dest}. Hãy bấm «Gửi lại mã» để thử lại.`;
            }
            setErrorText(
              'otp-error',
              (smsErr && smsErr.message) || 'Không thể gửi mã xác thực SMS qua Firebase. Vui lòng bấm «Gửi lại mã».'
            );
            clearResendCountdown();
          }
          return;
        }

        const identifier = resolvedChannel === 'sms' ? phone : email;
        pendingOtp = {
          identifier,
          email,
          phoneE164,
          channel: resolvedChannel,
          purpose: 'REGISTER',
          returnMode: 'register',
        };
        switchAuthMode('otp');
        const channelWrap = document.getElementById('otp-channel-wrap');
        if (channelWrap) channelWrap.hidden = true;
        setOtpChannelSelection(resolvedChannel);
        const dest = data.masked_destination || identifier;
        const hint = document.getElementById('otp-verify-hint');
        if (hint) {
          hint.textContent = `Mã OTP 6 số đã được gửi tới ${dest}. Mã có hiệu lực trong ${expireMinutes} phút.`;
        }
        const codeInput = document.getElementById('otp-code-input');
        if (codeInput) {
          codeInput.value = '';
          window.setTimeout(() => codeInput.focus(), 40);
        }
        startResendCountdown('btn-otp-resend', data.resend_after_seconds || 60);
        return;
      }

      if (data && data.access_token) {
        SD.saveTokens(data);
        await enterAuthenticatedApp(data.user);
      }
    } catch (_) {
      setErrorText('register-error', 'Không thể kết nối máy chủ. Vui lòng thử lại.');
    } finally {
      isAuthSubmitting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleOtpVerifySubmit(event) {
    event.preventDefault();
    if (isAuthSubmitting) return;
    const code = (document.getElementById('otp-code-input')?.value || '').trim();
    if (!/^\d{6}$/.test(code)) {
      setErrorText('otp-error', 'Vui lòng nhập đúng mã OTP gồm 6 chữ số.');
      return;
    }
    if (!pendingOtp || !pendingOtp.identifier) {
      setErrorText('otp-error', 'Phiên xác thực OTP không hợp lệ. Vui lòng quay lại đăng nhập.');
      return;
    }

    isAuthSubmitting = true;
    setErrorText('otp-error', '');
    setErrorText('otp-notice', '');
    const btn = document.getElementById('btn-otp-submit');
    if (btn) btn.disabled = true;

    try {
      if (pendingOtp.channel === 'sms') {
        let firebaseIdToken;
        try {
          firebaseIdToken = await SD.firebasePhone.confirmSmsCode(code);
        } catch (smsErr) {
          setErrorText(
            'otp-error',
            (smsErr && smsErr.message) || 'Mã xác thực SMS không chính xác hoặc đã hết hạn.'
          );
          return;
        }
        const res = await fetch('/api/v1/auth/verify-phone-firebase', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            identifier: pendingOtp.identifier || pendingOtp.email,
            firebase_id_token: firebaseIdToken,
          }),
        });
        const data = await res.json().catch(() => null);
        if (!res.ok) {
          setErrorText('otp-error', parseErrorMessage(data, 'Không thể xác thực số điện thoại với máy chủ.'));
          return;
        }
        SD.saveTokens(data);
        pendingOtp = null;
        clearResendCountdown();
        const codeInput = document.getElementById('otp-code-input');
        if (codeInput) codeInput.value = '';
        await enterAuthenticatedApp(data.user);
        return;
      }

      const res = await fetch('/api/v1/auth/verify-otp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          identifier: pendingOtp.identifier,
          code,
          channel: pendingOtp.channel,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('otp-error', parseErrorMessage(data, 'Mã OTP không chính xác hoặc đã hết hạn.'));
        return;
      }
      SD.saveTokens(data);
      pendingOtp = null;
      clearResendCountdown();
      const codeInput = document.getElementById('otp-code-input');
      if (codeInput) codeInput.value = '';
      await enterAuthenticatedApp(data.user);
    } catch (_) {
      setErrorText('otp-error', 'Không thể kết nối máy chủ. Vui lòng thử lại.');
    } finally {
      isAuthSubmitting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleResendOtp(btnId, errorId, noticeId) {
    if (isAuthSubmitting) return;
    if (!pendingOtp || !pendingOtp.identifier) {
      setErrorText(errorId, 'Không tìm thấy thông tin tài khoản để gửi lại mã OTP.');
      return;
    }

    isAuthSubmitting = true;
    setErrorText(errorId, '');
    setErrorText(noticeId, '');
    const btn = document.getElementById(btnId);
    if (btn) btn.disabled = true;
    let countdownStarted = false;

    try {
      if (pendingOtp.channel === 'sms') {
        if (!isSmsAuthAvailable()) {
          setErrorText(errorId, 'Dịch vụ gửi SMS qua Firebase chưa sẵn sàng. Vui lòng chọn kênh Gmail.');
          return;
        }
        const targetPhoneE164 =
          pendingOtp.phoneE164 ||
          (SD.firebasePhone ? SD.firebasePhone.normalizeVnPhoneToE164(pendingOtp.identifier) : null);
        if (!targetPhoneE164) {
          setErrorText(
            errorId,
            'Tài khoản chưa có số điện thoại hợp lệ để gửi SMS. Vui lòng chuyển sang kênh Gmail hoặc đăng ký lại.'
          );
          return;
        }
        try {
          await SD.firebasePhone.sendSmsCode(authConfig.firebase_web_config, targetPhoneE164);
          pendingOtp.phoneE164 = targetPhoneE164;
          setErrorText(noticeId, 'Mã xác thực SMS mới đã được gửi qua Firebase.');
          if (btnId === 'btn-otp-resend') {
            const hint = document.getElementById('otp-verify-hint');
            if (hint) {
              hint.textContent = `Mã xác thực SMS 6 số mới đã được gửi qua Firebase tới ${targetPhoneE164}. Vui lòng nhập mã để hoàn tất xác thực.`;
            }
          } else if (btnId === 'btn-reset-resend') {
            const hint = document.getElementById('reset-hint');
            if (hint) {
              hint.textContent = `Mã xác thực SMS 6 số mới đã được gửi qua Firebase tới ${targetPhoneE164}. Nhập mã và mật khẩu mới để đặt lại mật khẩu.`;
            }
          }
          startResendCountdown(btnId, 60);
          countdownStarted = true;
        } catch (smsErr) {
          setErrorText(
            errorId,
            (smsErr && smsErr.message) || 'Không thể gửi lại mã xác thực SMS qua Firebase.'
          );
        }
        return;
      }

      const res = await fetch('/api/v1/auth/resend-otp', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          identifier: pendingOtp.identifier,
          purpose: pendingOtp.purpose,
          channel: pendingOtp.channel,
        }),
      });
      const data = await res.json().catch(() => null);
      if (res.status === 429) {
        const retryAfter = Number.parseInt(res.headers.get('Retry-After') || '0', 10);
        if (retryAfter > 0) {
          startResendCountdown(btnId, retryAfter);
          countdownStarted = true;
        }
        setErrorText(errorId, parseErrorMessage(data, 'Vui lòng đợi trước khi yêu cầu gửi lại mã OTP.'));
        return;
      }
      if (!res.ok) {
        setErrorText(errorId, parseErrorMessage(data, 'Không thể gửi lại mã OTP.'));
        return;
      }
      setErrorText(noticeId, parseErrorMessage(data, 'Mã xác thực OTP mới đã được gửi.'));
      if (btnId === 'btn-otp-resend' && data && data.masked_destination) {
        const resolvedChannel = setOtpChannelSelection(data.channel || pendingOtp.channel);
        pendingOtp.channel = resolvedChannel;
        const expireMinutes = Math.max(
          1,
          Math.round((Number(data.expires_in_seconds) || authConfig.otp_expire_seconds || 300) / 60)
        );
        const hint = document.getElementById('otp-verify-hint');
        if (hint) {
          hint.textContent = `Mã OTP 6 số mới đã được gửi qua ${formatChannelLabel(resolvedChannel)} tới ${data.masked_destination}. Mã có hiệu lực trong ${expireMinutes} phút.`;
        }
      }
      startResendCountdown(btnId, (data && data.resend_after_seconds) || 60);
      countdownStarted = true;
    } catch (_) {
      setErrorText(errorId, 'Không thể kết nối máy chủ. Vui lòng thử lại.');
    } finally {
      isAuthSubmitting = false;
      if (btn && !countdownStarted) btn.disabled = false;
    }
  }

  async function handleForgotSubmit(event) {
    event.preventDefault();
    if (isAuthSubmitting) return;
    const identifier = (document.getElementById('forgot-identifier')?.value || '').trim();
    const channel = getSelectedChannel('forgot-channel');
    if (!identifier) {
      setErrorText('forgot-error', 'Vui lòng nhập email hoặc số điện thoại đã đăng ký.');
      return;
    }

    if (channel === 'sms') {
      const phoneE164 = SD.firebasePhone ? SD.firebasePhone.normalizeVnPhoneToE164(identifier) : null;
      if (!phoneE164) {
        setErrorText('forgot-error', 'Vui lòng nhập số di động Việt Nam hợp lệ khi chọn khôi phục qua SMS.');
        return;
      }

      isAuthSubmitting = true;
      setErrorText('forgot-error', '');
      const btn = document.getElementById('btn-forgot-submit');
      if (btn) btn.disabled = true;

      try {
        await SD.firebasePhone.sendSmsCode(authConfig.firebase_web_config, phoneE164);
        pendingOtp = {
          identifier: phoneE164,
          phoneE164,
          channel: 'sms',
          purpose: 'RESET_PASSWORD',
          returnMode: 'forgot',
        };
        switchAuthMode('reset');
        const hint = document.getElementById('reset-hint');
        if (hint) {
          hint.textContent = `Mã xác thực SMS 6 số đã được gửi qua Firebase tới ${phoneE164}. Nhập mã và mật khẩu mới để đặt lại mật khẩu.`;
        }
        const codeInput = document.getElementById('reset-code-input');
        const newPwInput = document.getElementById('reset-new-password');
        if (newPwInput) newPwInput.value = '';
        if (codeInput) {
          codeInput.value = '';
          window.setTimeout(() => codeInput.focus(), 40);
        }
        startResendCountdown('btn-reset-resend', 60);
      } catch (smsErr) {
        setErrorText(
          'forgot-error',
          (smsErr && smsErr.message) || 'Không thể gửi mã SMS khôi phục qua Firebase. Vui lòng thử lại.'
        );
      } finally {
        isAuthSubmitting = false;
        if (btn) btn.disabled = false;
      }
      return;
    }

    isAuthSubmitting = true;
    setErrorText('forgot-error', '');
    const btn = document.getElementById('btn-forgot-submit');
    if (btn) btn.disabled = true;

    try {
      const res = await fetch('/api/v1/auth/forgot-password', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ identifier, channel }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('forgot-error', parseErrorMessage(data, 'Không thể gửi yêu cầu khôi phục mật khẩu.'));
        return;
      }
      pendingOtp = { identifier, channel, purpose: 'RESET_PASSWORD' };
      switchAuthMode('reset');
      const hint = document.getElementById('reset-hint');
      if (hint) {
        hint.textContent =
          (data && data.message) ||
          'Nếu thông tin khớp với tài khoản đang hoạt động, mã OTP 6 số có hiệu lực 5 phút đã được gửi.';
      }
      const codeInput = document.getElementById('reset-code-input');
      const newPwInput = document.getElementById('reset-new-password');
      if (newPwInput) newPwInput.value = '';
      if (codeInput) {
        codeInput.value = '';
        window.setTimeout(() => codeInput.focus(), 40);
      }
      startResendCountdown('btn-reset-resend', (data && data.resend_after_seconds) || 60);
    } catch (_) {
      setErrorText('forgot-error', 'Không thể kết nối máy chủ. Vui lòng thử lại.');
    } finally {
      isAuthSubmitting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleResetSubmit(event) {
    event.preventDefault();
    if (isAuthSubmitting) return;
    const code = (document.getElementById('reset-code-input')?.value || '').trim();
    const newPassword = document.getElementById('reset-new-password')?.value || '';
    if (!/^\d{6}$/.test(code)) {
      setErrorText('reset-error', 'Vui lòng nhập đúng mã OTP gồm 6 chữ số.');
      return;
    }
    if (newPassword.length < 8) {
      setErrorText('reset-error', 'Mật khẩu mới phải có tối thiểu 8 ký tự.');
      return;
    }
    if (!pendingOtp || !pendingOtp.identifier) {
      setErrorText('reset-error', 'Phiên khôi phục mật khẩu không hợp lệ. Vui lòng thử lại.');
      return;
    }

    isAuthSubmitting = true;
    setErrorText('reset-error', '');
    setErrorText('reset-notice', '');
    const btn = document.getElementById('btn-reset-submit');
    if (btn) btn.disabled = true;

    try {
      let res;
      if (pendingOtp.channel === 'sms') {
        let firebaseIdToken;
        try {
          firebaseIdToken = await SD.firebasePhone.confirmSmsCode(code);
        } catch (smsErr) {
          setErrorText(
            'reset-error',
            (smsErr && smsErr.message) || 'Mã xác thực SMS không chính xác hoặc đã hết hạn.'
          );
          return;
        }
        res = await fetch('/api/v1/auth/reset-password-firebase', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            firebase_id_token: firebaseIdToken,
            new_password: newPassword,
          }),
        });
      } else {
        res = await fetch('/api/v1/auth/reset-password', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            identifier: pendingOtp.identifier,
            channel: pendingOtp.channel,
            code,
            new_password: newPassword,
          }),
        });
      }
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('reset-error', parseErrorMessage(data, 'Không thể đặt lại mật khẩu.'));
        return;
      }
      const savedIdentifier = pendingOtp.identifier;
      pendingOtp = null;
      const codeInput = document.getElementById('reset-code-input');
      const newPwInput = document.getElementById('reset-new-password');
      if (codeInput) codeInput.value = '';
      if (newPwInput) newPwInput.value = '';

      switchAuthMode('login');
      setErrorText(
        'login-notice',
        (data && data.message) || 'Đặt lại mật khẩu thành công. Vui lòng đăng nhập lại.'
      );
      const loginEmail = document.getElementById('login-email');
      if (loginEmail && savedIdentifier.includes('@')) {
        loginEmail.value = savedIdentifier;
      }
      const focusTarget = savedIdentifier.includes('@')
        ? document.getElementById('login-password')
        : loginEmail;
      window.setTimeout(() => focusTarget?.focus(), 40);
    } catch (_) {
      setErrorText('reset-error', 'Không thể kết nối máy chủ. Vui lòng thử lại.');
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

  function setProfileFeedback(message, tone) {
    const el = document.getElementById('profile-privacy-feedback');
    if (!el) return;
    el.textContent = message || '';
    el.className = 'admin-feedback';
    if (tone === 'ok') el.classList.add('is-ok');
    else if (tone === 'err') el.classList.add('is-err');
    else if (tone === 'warn') el.classList.add('is-warn');
  }

  function clearProfileDeleteOtpCountdown() {
    if (profileDeleteOtpTimerId !== null) {
      window.clearInterval(profileDeleteOtpTimerId);
      profileDeleteOtpTimerId = null;
    }
    const btn = document.getElementById('btn-profile-delete-send-otp');
    if (btn) {
      btn.disabled = false;
      btn.innerHTML = '<i class="fa-solid fa-envelope" aria-hidden="true"></i> Gửi mã OTP xác nhận tới email';
    }
  }

  function startProfileDeleteOtpCountdown(seconds) {
    clearProfileDeleteOtpCountdown();
    const btn = document.getElementById('btn-profile-delete-send-otp');
    let remaining = Math.ceil(Number(seconds) || 0);
    if (!btn || remaining <= 0) return;

    btn.disabled = true;
    btn.textContent = `Gửi lại mã OTP (${remaining}s)`;
    profileDeleteOtpTimerId = window.setInterval(() => {
      remaining -= 1;
      if (remaining <= 0) {
        clearProfileDeleteOtpCountdown();
        return;
      }
      btn.disabled = true;
      btn.textContent = `Gửi lại mã OTP (${remaining}s)`;
    }, 1000);
  }

  function isProfilePasswordMode() {
    const user = SD.getCurrentUser();
    return !(user && user.has_password === false);
  }

  function renderProfileMetadata() {
    const grid = document.getElementById('profile-meta-grid');
    const user = SD.getCurrentUser();
    if (!grid || !user) return;

    const role = typeof SD.getUserRole === 'function' ? SD.getUserRole() : String(user.role || 'USER').toUpperCase();
    const roleLabel = ROLE_LABELS[role] || 'Người dùng';
    const verifyParts = [user.email_verified ? 'Email đã xác thực' : 'Email chưa xác thực'];
    if (user.phone) {
      verifyParts.push(user.phone_verified ? 'SĐT đã xác thực' : 'SĐT chưa xác thực');
    }
    const googleStatus =
      user.has_google === true || user.has_password === false ? 'Đã liên kết Google' : 'Chưa liên kết';
    const summary = typeof SD.getDeviceSummary === 'function' ? SD.getDeviceSummary() : null;
    const deviceCount = Array.isArray(summary && summary.devices) ? summary.devices.length : 0;

    grid.innerHTML = `
      <div class="admin-drawer-meta-item">
        <span class="admin-drawer-meta-label">Họ và tên</span>
        <span class="admin-drawer-meta-value">${SD.escapeHtml(user.full_name || '---')}</span>
      </div>
      <div class="admin-drawer-meta-item">
        <span class="admin-drawer-meta-label">Vai trò</span>
        <span class="admin-drawer-meta-value">${SD.escapeHtml(roleLabel)}</span>
      </div>
      <div class="admin-drawer-meta-item admin-drawer-meta-item-full">
        <span class="admin-drawer-meta-label">Email</span>
        <span class="admin-drawer-meta-value">${SD.escapeHtml(user.email || '---')}</span>
      </div>
      <div class="admin-drawer-meta-item">
        <span class="admin-drawer-meta-label">Số điện thoại</span>
        <span class="admin-drawer-meta-value mono-code">${SD.escapeHtml(user.phone || 'Chưa cập nhật')}</span>
      </div>
      <div class="admin-drawer-meta-item">
        <span class="admin-drawer-meta-label">Thiết bị đang sở hữu</span>
        <span class="admin-drawer-meta-value tabular-nums">${SD.escapeHtml(deviceCount)}</span>
      </div>
      <div class="admin-drawer-meta-item">
        <span class="admin-drawer-meta-label">Trạng thái xác thực</span>
        <span class="admin-drawer-meta-value">${SD.escapeHtml(verifyParts.join(' · '))}</span>
      </div>
      <div class="admin-drawer-meta-item">
        <span class="admin-drawer-meta-label">Liên kết Google</span>
        <span class="admin-drawer-meta-value">${SD.escapeHtml(googleStatus)}</span>
      </div>
    `;
  }

  function syncProfileDeleteSubmitState() {
    const submitBtn = document.getElementById('btn-profile-delete-submit');
    if (!submitBtn) return;

    const confirmVal = (document.getElementById('profile-delete-confirm-input')?.value || '').trim().toUpperCase();
    const confirmOk = confirmVal === 'XOA TAI KHOAN';

    let authOk = false;
    if (isProfilePasswordMode()) {
      const password = document.getElementById('profile-delete-password')?.value || '';
      authOk = password.length >= 1;
    } else {
      const otpCode = (document.getElementById('profile-delete-otp-input')?.value || '').trim();
      authOk = /^\d{6}$/.test(otpCode);
    }

    submitBtn.disabled = !(confirmOk && authOk) || isProfileDeleting;
  }

  function openProfileModal() {
    const user = SD.getCurrentUser();
    const modal = document.getElementById('profile-privacy-modal');
    if (!user || !modal) return;

    renderProfileMetadata();
    setProfileFeedback('', '');
    setErrorText('profile-delete-error', '');

    const keepAnonEl = document.getElementById('profile-delete-keep-anon');
    const pwEl = document.getElementById('profile-delete-password');
    const otpEl = document.getElementById('profile-delete-otp-input');
    const confirmEl = document.getElementById('profile-delete-confirm-input');
    const pwWrap = document.getElementById('profile-delete-password-wrap');
    const otpWrap = document.getElementById('profile-delete-otp-wrap');
    const otpHint = document.getElementById('profile-delete-otp-hint');

    if (keepAnonEl) keepAnonEl.checked = false;
    if (pwEl) pwEl.value = '';
    if (otpEl) otpEl.value = '';
    if (confirmEl) confirmEl.value = '';
    if (otpHint) {
      otpHint.textContent = 'Tài khoản đăng nhập qua Google cần mã OTP 6 chữ số gửi về email để xác nhận xóa.';
    }

    const passwordMode = isProfilePasswordMode();
    if (pwWrap) pwWrap.hidden = !passwordMode;
    if (otpWrap) otpWrap.hidden = passwordMode;

    syncProfileDeleteSubmitState();
    modal.hidden = false;
    document.body.classList.add('admin-overlay-open');
    const closeBtn = document.getElementById('btn-profile-modal-close');
    if (closeBtn) {
      window.setTimeout(() => closeBtn.focus(), 40);
    }
  }

  function closeProfileModal() {
    clearProfileDeleteOtpCountdown();
    const modal = document.getElementById('profile-privacy-modal');
    if (modal) modal.hidden = true;
    const drawerOpen = Boolean(
      document.getElementById('admin-detail-drawer-backdrop') &&
      !document.getElementById('admin-detail-drawer-backdrop').hidden
    );
    const dangerOpen = Boolean(
      document.getElementById('admin-danger-modal') &&
      !document.getElementById('admin-danger-modal').hidden
    );
    if (!drawerOpen && !dangerOpen) {
      document.body.classList.remove('admin-overlay-open');
    }
    const keepAnonEl = document.getElementById('profile-delete-keep-anon');
    const pwEl = document.getElementById('profile-delete-password');
    const otpEl = document.getElementById('profile-delete-otp-input');
    const confirmEl = document.getElementById('profile-delete-confirm-input');
    if (keepAnonEl) keepAnonEl.checked = false;
    if (pwEl) pwEl.value = '';
    if (otpEl) otpEl.value = '';
    if (confirmEl) confirmEl.value = '';
    setProfileFeedback('', '');
    setErrorText('profile-delete-error', '');
    syncProfileDeleteSubmitState();
  }

  async function handleProfileExportData() {
    if (isProfileExporting) return;
    isProfileExporting = true;
    const btn = document.getElementById('btn-profile-export-data');
    if (btn) btn.disabled = true;
    setProfileFeedback('Đang tạo bản sao dữ liệu cá nhân…', '');

    try {
      const res = await SD.authFetch('/api/v1/auth/me/export-data');
      if (!res.ok) {
        const errData = await res.json().catch(() => null);
        setProfileFeedback(parseErrorMessage(errData, 'Không thể tải bản sao dữ liệu cá nhân.'), 'err');
        return;
      }
      const blob = await res.blob();
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'smartsoil-personal-data.json';
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1500);
      setProfileFeedback('Đã tải xuống bản sao dữ liệu cá nhân (smartsoil-personal-data.json).', 'ok');
    } catch (_) {
      setProfileFeedback('Không thể kết nối máy chủ để tải dữ liệu cá nhân.', 'err');
    } finally {
      isProfileExporting = false;
      if (btn) btn.disabled = false;
    }
  }

  async function handleProfileSendDeleteOtp() {
    if (isProfileOtpSending) return;
    isProfileOtpSending = true;
    setErrorText('profile-delete-error', '');
    const btn = document.getElementById('btn-profile-delete-send-otp');
    if (btn) btn.disabled = true;
    let countdownStarted = false;

    try {
      const res = await SD.authFetch('/api/v1/auth/me/delete-otp', {
        method: 'POST',
      });
      const data = await res.json().catch(() => null);
      if (res.status === 429) {
        const retryAfter = Number.parseInt(res.headers.get('Retry-After') || '0', 10);
        startProfileDeleteOtpCountdown(retryAfter > 0 ? retryAfter : 60);
        countdownStarted = true;
        setErrorText('profile-delete-error', parseErrorMessage(data, 'Vui lòng đợi trước khi gửi lại mã OTP.'));
        return;
      }
      if (!res.ok) {
        setErrorText('profile-delete-error', parseErrorMessage(data, 'Không thể gửi mã OTP xác nhận xóa tài khoản.'));
        return;
      }
      const hint = document.getElementById('profile-delete-otp-hint');
      if (hint) {
        const expireMinutes = Math.max(1, Math.round((Number(data && data.expires_in_seconds) || 300) / 60));
        hint.textContent =
          (data && data.message) ||
          `Mã OTP 6 chữ số đã được gửi tới ${(data && data.masked_destination) || 'email của bạn'} (hiệu lực ${expireMinutes} phút).`;
      }
      startProfileDeleteOtpCountdown((data && data.resend_after_seconds) || 60);
      countdownStarted = true;
      const otpInput = document.getElementById('profile-delete-otp-input');
      if (otpInput) {
        window.setTimeout(() => otpInput.focus(), 40);
      }
    } catch (_) {
      setErrorText('profile-delete-error', 'Không thể kết nối máy chủ để gửi mã OTP.');
    } finally {
      isProfileOtpSending = false;
      if (btn && !countdownStarted) btn.disabled = false;
    }
  }

  async function handleProfileDeleteSubmit() {
    if (isProfileDeleting) return;

    const confirmVal = (document.getElementById('profile-delete-confirm-input')?.value || '').trim();
    if (confirmVal.toUpperCase() !== 'XOA TAI KHOAN') {
      setErrorText('profile-delete-error', 'Vui lòng nhập chính xác cụm từ XOA TAI KHOAN để xác nhận.');
      return;
    }

    const passwordMode = isProfilePasswordMode();
    const password = document.getElementById('profile-delete-password')?.value || '';
    const otpCode = (document.getElementById('profile-delete-otp-input')?.value || '').trim();
    if (passwordMode && password.length < 1) {
      setErrorText('profile-delete-error', 'Vui lòng nhập mật khẩu hiện tại để xác nhận.');
      return;
    }
    if (!passwordMode && !/^\d{6}$/.test(otpCode)) {
      setErrorText('profile-delete-error', 'Vui lòng nhập đúng mã OTP gồm 6 chữ số.');
      return;
    }

    isProfileDeleting = true;
    setErrorText('profile-delete-error', '');
    syncProfileDeleteSubmitState();

    const payload = {
      confirmation_text: confirmVal,
      keep_anonymized_soil_data: Boolean(document.getElementById('profile-delete-keep-anon')?.checked),
    };
    if (passwordMode) {
      payload.password = password;
    } else {
      payload.otp_code = otpCode;
    }

    try {
      const res = await SD.authFetch('/api/v1/auth/me/delete', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setErrorText('profile-delete-error', parseErrorMessage(data, 'Không thể xóa tài khoản. Vui lòng thử lại.'));
        return;
      }

      closeProfileModal();
      if (typeof SD.stopDashboard === 'function') {
        SD.stopDashboard();
      }
      SD.clearSession();
      SD.setDeviceSummary({ devices: [], has_historical_data: false });
      resetClientUiState();
      showAuthScreen('Tài khoản và dữ liệu cá nhân đã được xóa vĩnh viễn.', true);
    } catch (_) {
      setErrorText('profile-delete-error', 'Không thể kết nối máy chủ để xóa tài khoản.');
    } finally {
      isProfileDeleting = false;
      syncProfileDeleteSubmitState();
    }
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
    document.getElementById('otp-verify-form')?.addEventListener('submit', handleOtpVerifySubmit);
    document.getElementById('forgot-password-form')?.addEventListener('submit', handleForgotSubmit);
    document.getElementById('reset-password-form')?.addEventListener('submit', handleResetSubmit);

    document.getElementById('btn-login-verify-otp')?.addEventListener('click', openPendingOtpFromLogin);
    document.getElementById('btn-forgot-password')?.addEventListener('click', () => {
      const loginEmail = (document.getElementById('login-email')?.value || '').trim();
      switchAuthMode('forgot');
      const forgotInput = document.getElementById('forgot-identifier');
      if (forgotInput && loginEmail && !forgotInput.value) {
        forgotInput.value = loginEmail;
      }
      window.setTimeout(() => forgotInput?.focus(), 40);
    });
    document.getElementById('btn-otp-resend')?.addEventListener('click', () =>
      handleResendOtp('btn-otp-resend', 'otp-error', 'otp-notice')
    );
    document.getElementById('btn-otp-back')?.addEventListener('click', () => {
      const targetMode = (pendingOtp && pendingOtp.returnMode === 'login') ? 'login' : 'register';
      switchAuthMode(targetMode);
    });
    document.getElementById('btn-forgot-back')?.addEventListener('click', () => switchAuthMode('login'));
    document.getElementById('btn-reset-resend')?.addEventListener('click', () =>
      handleResendOtp('btn-reset-resend', 'reset-error', 'reset-notice')
    );
    document.getElementById('btn-reset-back')?.addEventListener('click', () => switchAuthMode('login'));

    document.getElementById('otp-code-input')?.addEventListener('input', sanitizeOtpInput);
    document.getElementById('reset-code-input')?.addEventListener('input', sanitizeOtpInput);
    document.querySelectorAll('input[name="register-channel"]').forEach((input) => {
      input.addEventListener('change', () => {
        syncChannelPickerStyles('register-channel-picker');
        syncRegisterPhoneRequirement();
      });
    });
    document.querySelectorAll('input[name="forgot-channel"]').forEach((input) => {
      input.addEventListener('change', () => syncChannelPickerStyles('forgot-channel-picker'));
    });
    document.querySelectorAll('input[name="otp-channel"]').forEach((input) => {
      input.addEventListener('change', () => {
        syncChannelPickerStyles('otp-channel-picker');
        if (pendingOtp) {
          pendingOtp.channel = getSelectedChannel('otp-channel');
          updateResumeOtpHint();
        }
      });
    });

    const authScreenEl = document.getElementById('auth-screen');
    if (authScreenEl && typeof window.MutationObserver === 'function') {
      const authModalObserver = new window.MutationObserver(() => {
        if (authScreenEl.hidden) {
          clearResendCountdown();
          if (SD.firebasePhone && typeof SD.firebasePhone.reset === 'function') {
            SD.firebasePhone.reset();
          }
        } else if (isGoogleSignInVisible()) {
          ensureGoogleSignInReady();
        }
      });
      authModalObserver.observe(authScreenEl, { attributes: true, attributeFilter: ['hidden'] });
    }
    window.addEventListener('resize', () => {
      if (isGoogleSignInVisible()) {
        ensureGoogleSignInReady();
      }
    });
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

    document.getElementById('user-chip')?.addEventListener('click', openProfileModal);
    document.getElementById('btn-profile-modal-close')?.addEventListener('click', closeProfileModal);
    document.getElementById('profile-privacy-modal')?.addEventListener('click', (e) => {
      if (e.target && e.target.id === 'profile-privacy-modal') {
        closeProfileModal();
      }
    });
    document.getElementById('btn-profile-export-data')?.addEventListener('click', handleProfileExportData);
    document.getElementById('btn-profile-delete-send-otp')?.addEventListener('click', handleProfileSendDeleteOtp);
    document.getElementById('profile-delete-otp-input')?.addEventListener('input', (e) => {
      sanitizeOtpInput(e);
      syncProfileDeleteSubmitState();
    });
    document.getElementById('profile-delete-password')?.addEventListener('input', syncProfileDeleteSubmitState);
    document.getElementById('profile-delete-confirm-input')?.addEventListener('input', syncProfileDeleteSubmitState);
    document.getElementById('btn-profile-delete-submit')?.addEventListener('click', handleProfileDeleteSubmit);

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        const profileModal = document.getElementById('profile-privacy-modal');
        if (profileModal && !profileModal.hidden) {
          closeProfileModal();
          return;
        }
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

  function handleResetDeepLinkIfPresent() {
    const params = new URLSearchParams(window.location.search || '');
    const auth = (params.get('auth') || '').trim().toLowerCase();
    if (auth === 'reset') {
      const identifier = (params.get('identifier') || '').trim();
      if (SD.landing && typeof SD.landing.openAuthModal === 'function') {
        SD.landing.openAuthModal('login');
      } else {
        const authScreen = document.getElementById('auth-screen');
        if (authScreen) authScreen.hidden = false;
        document.body.classList.add('modal-open');
      }

      pendingOtp = {
        identifier,
        channel: 'email',
        purpose: 'RESET_PASSWORD',
        returnMode: 'login',
      };
      switchAuthMode('reset');

      const hint = document.getElementById('reset-hint');
      if (hint) {
        hint.textContent = identifier
          ? `Nhập mã OTP 6 số đã gửi tới ${identifier} và tạo mật khẩu mới để hoàn tất đặt lại mật khẩu.`
          : 'Nhập mã OTP 6 số đã nhận qua email và tạo mật khẩu mới để hoàn tất đặt lại mật khẩu.';
      }
      const codeInput = document.getElementById('reset-code-input');
      const newPwInput = document.getElementById('reset-new-password');
      if (newPwInput) newPwInput.value = '';
      if (codeInput) {
        codeInput.value = '';
        window.setTimeout(() => codeInput.focus(), 60);
      }

      if (window.history && typeof window.history.replaceState === 'function') {
        window.history.replaceState({}, '', window.location.pathname + window.location.hash);
      }
      return true;
    }
    return false;
  }

  async function bootstrapAuth() {
    bindEvents();
    applyAuthConfigToUi();
    await loadAuthConfig();
    if (!SD.getAccessToken() && !SD.getRefreshToken()) {
      showAuthScreen('');
      handleResetDeepLinkIfPresent();
      return;
    }

    try {
      const res = await SD.authFetch('/api/v1/auth/me');
      if (!res.ok) {
        SD.clearSession();
        showAuthScreen('');
        handleResetDeepLinkIfPresent();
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
    openProfileModal,
    closeProfileModal,
    switchAuthMode,
    renderDeviceOwnershipState,
    handleResetDeepLinkIfPresent,
  };

  SD.auth = api;
  SD.registerModule('auth', api);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bootstrapAuth);
  } else {
    bootstrapAuth();
  }
})();
