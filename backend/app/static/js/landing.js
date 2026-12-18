(function () {
  'use strict';

  const SD = window.SoilDashboard;
  const SLIDE_INTERVAL_MS = 7000;

  const REGIONS = [
    {
      key: 'quang-ninh',
      title: 'Quảng Ninh (Miền Bắc)',
      desc: 'Trung du & ven biển • Giám sát biến động nhiệt độ đất và độ mặn EC',
    },
    {
      key: 'khanh-hoa',
      title: 'Khánh Hòa (Miền Trung)',
      desc: 'Duyên hải & miền núi • Kiểm soát độ ẩm đất cát pha và khoáng chất',
    },
    {
      key: 'dong-nai',
      title: 'Đồng Nai (Miền Nam)',
      desc: 'Thủ phủ đất đỏ bazan • Phân tích độ chua pH và dinh dưỡng cây ăn trái',
    },
  ];

  let activeIndex = 0;
  let slideTimerId = null;
  let eventsBound = false;

  function prefersReducedMotion() {
    return (
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches
    );
  }

  function isLandingVisible() {
    const view = document.getElementById('landing-view');
    return Boolean(view && !view.hidden);
  }

  function renderSlide(index) {
    const safeIdx = ((index % REGIONS.length) + REGIONS.length) % REGIONS.length;
    activeIndex = safeIdx;

    const slides = document.querySelectorAll('#landing-hero .landing-slide');
    slides.forEach((slide, i) => {
      slide.classList.toggle('is-active', i === safeIdx);
    });

    const pills = document.querySelectorAll('#landing-hero .landing-region-pill');
    pills.forEach((pill, i) => {
      const selected = i === safeIdx;
      pill.classList.toggle('is-active', selected);
      pill.setAttribute('aria-pressed', String(selected));
    });

    const region = REGIONS[safeIdx];
    const titleEl = document.getElementById('landing-region-title');
    const descEl = document.getElementById('landing-region-desc');
    if (titleEl) titleEl.textContent = region.title;
    if (descEl) descEl.textContent = region.desc;
  }

  function stopSlideshow() {
    if (slideTimerId !== null) {
      window.clearInterval(slideTimerId);
      slideTimerId = null;
    }
  }

  function startSlideshow() {
    stopSlideshow();
    if (!isLandingVisible() || document.hidden || prefersReducedMotion()) {
      return;
    }
    slideTimerId = window.setInterval(() => {
      if (!isLandingVisible() || document.hidden) return;
      renderSlide(activeIndex + 1);
    }, SLIDE_INTERVAL_MS);
  }

  function goToSlide(index, resetTimer) {
    renderSlide(index);
    if (resetTimer) {
      startSlideshow();
    }
  }

  function setAuthenticatedMode(isAuthed) {
    const guestNav = document.getElementById('landing-nav-guest');
    const authedNav = document.getElementById('landing-nav-authed');
    const loginCta = document.getElementById('btn-landing-login');
    const registerCta = document.getElementById('btn-landing-register');
    const openDashCta = document.getElementById('btn-landing-open-dashboard');

    if (guestNav) guestNav.hidden = Boolean(isAuthed);
    if (authedNav) authedNav.hidden = !isAuthed;
    if (loginCta) loginCta.hidden = Boolean(isAuthed);
    if (registerCta) registerCta.hidden = Boolean(isAuthed);
    if (openDashCta) openDashCta.hidden = !isAuthed;
  }

  function showLanding(options) {
    const opts = options || {};
    const view = document.getElementById('landing-view');
    if (!view) return;
    if (typeof opts.isAuthed === 'boolean') {
      setAuthenticatedMode(opts.isAuthed);
    }
    renderSlide(activeIndex);
    view.hidden = false;
    startSlideshow();
    if (opts.scrollTop !== false) {
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
  }

  function hideLanding() {
    stopSlideshow();
    const view = document.getElementById('landing-view');
    if (view) view.hidden = true;
  }

  function openAuthModal(mode) {
    if (!isLandingVisible()) {
      showLanding({ isAuthed: false, scrollTop: false });
    }
    if (SD.auth && typeof SD.auth.switchAuthMode === 'function') {
      SD.auth.switchAuthMode(mode === 'register' ? 'register' : 'login');
    }
    const modal = document.getElementById('auth-screen');
    if (modal) modal.hidden = false;
    document.body.classList.add('modal-open');

    const focusId = mode === 'register' ? 'register-full-name' : 'login-email';
    window.setTimeout(() => {
      document.getElementById(focusId)?.focus();
    }, 40);
  }

  function closeAuthModal() {
    const modal = document.getElementById('auth-screen');
    if (modal) modal.hidden = true;
    document.body.classList.remove('modal-open');
  }

  function handleVisibilityChange() {
    if (document.hidden) {
      stopSlideshow();
    } else if (isLandingVisible()) {
      startSlideshow();
    }
  }

  function bindEvents() {
    if (eventsBound) return;
    eventsBound = true;

    const pills = document.querySelectorAll('#landing-hero .landing-region-pill');
    pills.forEach((pill) => {
      pill.addEventListener('click', () => {
        const raw = pill.getAttribute('data-region-index');
        const idx = Number.parseInt(raw || '0', 10);
        if (!Number.isNaN(idx)) {
          goToSlide(idx, true);
        }
      });
    });

    const openLogin = () => openAuthModal('login');
    const openRegister = () => openAuthModal('register');

    document.getElementById('btn-landing-nav-login')?.addEventListener('click', openLogin);
    document.getElementById('btn-landing-login')?.addEventListener('click', openLogin);
    document.getElementById('btn-landing-nav-register')?.addEventListener('click', openRegister);
    document.getElementById('btn-landing-register')?.addEventListener('click', openRegister);

    document.getElementById('btn-auth-close')?.addEventListener('click', closeAuthModal);
    document.getElementById('auth-screen')?.addEventListener('click', (e) => {
      if (e.target && e.target.id === 'auth-screen') {
        closeAuthModal();
      }
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') {
        const modal = document.getElementById('auth-screen');
        if (modal && !modal.hidden) {
          closeAuthModal();
        }
      }
    });

    document.addEventListener('visibilitychange', handleVisibilityChange);
  }

  const api = {
    startSlideshow,
    stopSlideshow,
    goToSlide,
    showLanding,
    hideLanding,
    openAuthModal,
    closeAuthModal,
    setAuthenticatedMode,
  };

  SD.landing = api;
  SD.registerModule('landing', api);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindEvents);
  } else {
    bindEvents();
  }
})();
