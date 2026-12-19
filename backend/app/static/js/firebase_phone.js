(function () {
  'use strict';

  const SD = window.SoilDashboard;
  const FIREBASE_APP_COMPAT_SRC = 'https://www.gstatic.com/firebasejs/10.14.1/firebase-app-compat.js';
  const FIREBASE_AUTH_COMPAT_SRC = 'https://www.gstatic.com/firebasejs/10.14.1/firebase-auth-compat.js';
  const RECAPTCHA_CONTAINER_ID = 'firebase-recaptcha-container';

  const scriptPromises = {};
  let firebaseAuthInstance = null;
  let recaptchaVerifier = null;
  let pendingConfirmationResult = null;

  function isConfigured(firebaseWebConfig) {
    if (!firebaseWebConfig || typeof firebaseWebConfig !== 'object') return false;
    return Boolean(
      String(firebaseWebConfig.api_key || '').trim() &&
      String(firebaseWebConfig.auth_domain || '').trim() &&
      String(firebaseWebConfig.project_id || '').trim() &&
      String(firebaseWebConfig.app_id || '').trim()
    );
  }

  function normalizeVnPhoneToE164(raw) {
    const cleaned = String(raw || '').trim().replace(/[\s.\-()]+/g, '');
    if (!cleaned) return null;
    if (/^0[35789]\d{8}$/.test(cleaned)) {
      return `+84${cleaned.slice(1)}`;
    }
    if (/^84[35789]\d{8}$/.test(cleaned)) {
      return `+${cleaned}`;
    }
    if (/^\+84[35789]\d{8}$/.test(cleaned)) {
      return cleaned;
    }
    return null;
  }

  function loadScriptOnce(src) {
    if (scriptPromises[src]) return scriptPromises[src];
    scriptPromises[src] = new Promise((resolve, reject) => {
      const existing = document.querySelector(`script[src="${src}"]`);
      if (existing) {
        if (existing.getAttribute('data-loaded') === 'true') {
          resolve();
          return;
        }
        existing.addEventListener('load', () => resolve(), { once: true });
        existing.addEventListener(
          'error',
          () => {
            delete scriptPromises[src];
            reject(new Error('Không thể tải thư viện xác thực SMS Firebase. Vui lòng kiểm tra kết nối mạng.'));
          },
          { once: true }
        );
        return;
      }

      const script = document.createElement('script');
      script.src = src;
      script.async = true;
      script.onload = () => {
        script.setAttribute('data-loaded', 'true');
        resolve();
      };
      script.onerror = () => {
        script.remove();
        delete scriptPromises[src];
        reject(new Error('Không thể tải thư viện xác thực SMS Firebase. Vui lòng kiểm tra kết nối mạng.'));
      };
      document.head.appendChild(script);
    });
    return scriptPromises[src];
  }

  async function ensureFirebaseAuth(firebaseWebConfig) {
    if (!isConfigured(firebaseWebConfig)) {
      throw new Error('Dịch vụ gửi mã SMS Firebase chưa được cấu hình đầy đủ. Vui lòng chọn xác thực qua Gmail.');
    }

    if (!(window.firebase && typeof window.firebase.initializeApp === 'function')) {
      await loadScriptOnce(FIREBASE_APP_COMPAT_SRC);
    }
    if (!(window.firebase && typeof window.firebase.auth === 'function')) {
      await loadScriptOnce(FIREBASE_AUTH_COMPAT_SRC);
    }
    if (!(window.firebase && typeof window.firebase.auth === 'function')) {
      throw new Error('Không thể khởi tạo Firebase Phone Auth SDK. Vui lòng tải lại trang và thử lại.');
    }

    const mappedConfig = {
      apiKey: String(firebaseWebConfig.api_key).trim(),
      authDomain: String(firebaseWebConfig.auth_domain).trim(),
      projectId: String(firebaseWebConfig.project_id).trim(),
      appId: String(firebaseWebConfig.app_id).trim(),
    };
    const senderId = String(firebaseWebConfig.messaging_sender_id || '').trim();
    if (senderId) {
      mappedConfig.messagingSenderId = senderId;
    }

    const app =
      Array.isArray(window.firebase.apps) && window.firebase.apps.length > 0
        ? window.firebase.app()
        : window.firebase.initializeApp(mappedConfig);

    const auth = app.auth();
    auth.languageCode = 'vi';
    firebaseAuthInstance = auth;
    return auth;
  }

  function clearRecaptchaVerifier() {
    if (recaptchaVerifier) {
      try {
        recaptchaVerifier.clear();
      } catch (_) {
        // Bỏ qua lỗi khi widget reCAPTCHA đã bị gỡ khỏi DOM
      }
      recaptchaVerifier = null;
    }
    const container = document.getElementById(RECAPTCHA_CONTAINER_ID);
    if (container) {
      container.innerHTML = '';
    }
  }

  function createRecaptchaVerifier() {
    const container = document.getElementById(RECAPTCHA_CONTAINER_ID);
    if (!container) {
      throw new Error('Thiếu vùng xác minh reCAPTCHA trên trang. Vui lòng tải lại trang.');
    }
    clearRecaptchaVerifier();
    recaptchaVerifier = new window.firebase.auth.RecaptchaVerifier(RECAPTCHA_CONTAINER_ID, {
      size: 'invisible',
    });
    return recaptchaVerifier;
  }

  function mapSendError(err) {
    const code = String((err && err.code) || '').toLowerCase();
    switch (code) {
      case 'auth/invalid-phone-number':
        return 'Số điện thoại không hợp lệ. Vui lòng nhập số di động Việt Nam hợp lệ.';
      case 'auth/too-many-requests':
        return 'Bạn đã yêu cầu gửi mã SMS quá nhiều lần. Vui lòng đợi ít phút rồi thử lại.';
      case 'auth/quota-exceeded':
        return 'Hạn mức gửi SMS tạm thời đã hết. Vui lòng thử lại sau hoặc chuyển sang kênh Gmail.';
      case 'auth/captcha-check-failed':
        return 'Xác minh chống tự động (reCAPTCHA) thất bại. Vui lòng bấm «Gửi lại mã» để thử lại.';
      case 'auth/unauthorized-domain':
        return 'Tên miền hiện tại chưa được cấp phép gửi SMS trên Firebase. Vui lòng liên hệ quản trị viên.';
      case 'auth/billing-not-enabled':
        return 'Tính năng gửi SMS Firebase chưa được bật trên dự án. Vui lòng chuyển sang xác thực qua Gmail.';
      case 'auth/network-request-failed':
        return 'Lỗi kết nối mạng khi gửi mã SMS. Vui lòng kiểm tra Internet và thử lại.';
      default:
        return (err && err.message) || 'Không thể gửi mã xác thực SMS qua Firebase. Vui lòng thử lại.';
    }
  }

  function mapConfirmError(err) {
    const code = String((err && err.code) || '').toLowerCase();
    switch (code) {
      case 'auth/invalid-verification-code':
        return 'Mã xác thực SMS không chính xác. Vui lòng kiểm tra lại 6 chữ số.';
      case 'auth/code-expired':
      case 'auth/session-expired':
        return 'Mã xác thực SMS đã hết hạn. Vui lòng bấm «Gửi lại mã» để nhận mã mới.';
      case 'auth/too-many-requests':
        return 'Bạn đã nhập sai mã quá nhiều lần. Vui lòng đợi ít phút rồi thử lại.';
      default:
        return (err && err.message) || 'Không thể xác thực mã SMS. Vui lòng kiểm tra lại hoặc gửi lại mã mới.';
    }
  }

  async function sendSmsCode(firebaseWebConfig, phoneE164) {
    const normalizedPhone = normalizeVnPhoneToE164(phoneE164);
    if (!normalizedPhone) {
      throw new Error('Số điện thoại không hợp lệ. Vui lòng nhập số di động Việt Nam hợp lệ.');
    }

    const auth = await ensureFirebaseAuth(firebaseWebConfig);
    const verifier = createRecaptchaVerifier();
    try {
      pendingConfirmationResult = await auth.signInWithPhoneNumber(normalizedPhone, verifier);
      return { phoneE164: normalizedPhone };
    } catch (err) {
      pendingConfirmationResult = null;
      clearRecaptchaVerifier();
      throw new Error(mapSendError(err));
    }
  }

  async function confirmSmsCode(code) {
    const cleanCode = String(code || '').trim();
    if (!/^\d{6}$/.test(cleanCode)) {
      throw new Error('Vui lòng nhập đúng mã xác thực SMS gồm 6 chữ số.');
    }
    if (!pendingConfirmationResult) {
      throw new Error('Phiên xác thực SMS chưa được khởi tạo hoặc đã hết hạn. Vui lòng bấm «Gửi lại mã».');
    }

    try {
      const cred = await pendingConfirmationResult.confirm(cleanCode);
      const idToken = await cred.user.getIdToken(true);
      if (firebaseAuthInstance && typeof firebaseAuthInstance.signOut === 'function') {
        await firebaseAuthInstance.signOut().catch(() => {});
      }
      pendingConfirmationResult = null;
      clearRecaptchaVerifier();
      return idToken;
    } catch (err) {
      const errCode = String((err && err.code) || '').toLowerCase();
      if (errCode === 'auth/code-expired' || errCode === 'auth/session-expired') {
        pendingConfirmationResult = null;
        clearRecaptchaVerifier();
      }
      throw new Error(mapConfirmError(err));
    }
  }

  function hasPendingConfirmation() {
    return Boolean(pendingConfirmationResult);
  }

  function reset() {
    pendingConfirmationResult = null;
    clearRecaptchaVerifier();
  }

  const api = {
    isConfigured,
    normalizeVnPhoneToE164,
    sendSmsCode,
    confirmSmsCode,
    hasPendingConfirmation,
    reset,
  };

  SD.firebasePhone = api;
  SD.registerModule('firebasePhone', api);
})();
