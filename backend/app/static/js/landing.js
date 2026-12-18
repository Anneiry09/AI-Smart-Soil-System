(function () {
  'use strict';

  const SD = window.SoilDashboard;

  let eventsBound = false;
  let rafId = null;
  let scrollRafId = null;
  let particles = [];
  let canvasWidth = 0;
  let canvasHeight = 0;
  let canvasDpr = 1;
  let pointer = { x: -9999, y: -9999, active: false };
  let scrollProgress = 0;
  let isAuthedView = false;
  let pulseBoost = 0;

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

  function seedParticles(width, height) {
    const count = Math.max(36, Math.min(78, Math.floor((width * height) / 22000)));
    const next = [];
    for (let i = 0; i < count; i += 1) {
      // Deterministic-feeling spread using golden ratio
      const gx = ((i * 0.61803398875) % 1) * width;
      const gy = ((i + 0.5) / count) * height + Math.sin(i * 2.3) * 18;
      const isAmber = i % 5 === 0;
      next.push({
        baseX: gx,
        baseY: gy,
        x: gx,
        y: gy,
        r: isAmber ? 1.8 + (i % 3) * 0.5 : 1.1 + (i % 4) * 0.4,
        phase: i * 1.17,
        speed: 0.28 + (i % 5) * 0.08,
        drift: 4 + (i % 4) * 2.5,
        amber: isAmber,
      });
    }
    particles = next;
  }

  function resizeCanvas() {
    const canvas = document.getElementById('strata-canvas');
    const earth = document.getElementById('strata-earth');
    if (!canvas || !earth) return;

    const rect = earth.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return;

    canvasDpr = Math.min(window.devicePixelRatio || 1, 2);
    canvasWidth = Math.round(rect.width);
    canvasHeight = Math.round(rect.height);
    canvas.width = Math.round(canvasWidth * canvasDpr);
    canvas.height = Math.round(canvasHeight * canvasDpr);
    seedParticles(canvasWidth, canvasHeight);
    drawFrame(performance.now());
  }

  function drawFrame(now) {
    const canvas = document.getElementById('strata-canvas');
    if (!canvas || canvasWidth <= 0 || canvasHeight <= 0) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.setTransform(canvasDpr, 0, 0, canvasDpr, 0, 0);
    ctx.clearRect(0, 0, canvasWidth, canvasHeight);

    const t = prefersReducedMotion() ? 0 : now * 0.001;
    if (pulseBoost > 0.005) {
      pulseBoost *= 0.94;
    } else {
      pulseBoost = 0;
    }

    // 1. Subtle geological seam contours across the cross-section
    const bandCount = 9;
    for (let b = 0; b < bandCount; b += 1) {
      const baseY = ((b + 0.7) / bandCount) * canvasHeight;
      const proximity = pointer.active
        ? Math.max(0, 1 - Math.abs(pointer.y - baseY) / 180)
        : 0;
      ctx.beginPath();
      for (let x = 0; x <= canvasWidth; x += 48) {
        const wave =
          Math.sin(x * 0.0035 + b * 1.4 + t * 0.14) * 10 +
          Math.cos(x * 0.008 - b * 0.9) * 4;
        const y = baseY + wave;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle =
        b % 3 === 1
          ? `rgba(212, 163, 89, ${0.045 + proximity * 0.11})`
          : `rgba(143, 184, 158, ${0.055 + proximity * 0.12})`;
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    // 2. Branching root-to-signal filaments near the vertical probe spine
    const spineX = canvasWidth <= 768 ? 28 : canvasWidth * 0.5;
    const probeY = Math.max(24, scrollProgress * (canvasHeight - 40));
    const roots = 10;
    for (let r = 0; r < roots; r += 1) {
      const ry = ((r + 0.4) / roots) * canvasHeight;
      const dir = canvasWidth <= 768 ? 1 : r % 2 === 0 ? -1 : 1;
      const reach = Math.min(canvasWidth * 0.34, 140 + (r % 4) * 48);
      const distToProbe = Math.abs(probeY - ry);
      const lit = Math.max(0, 1 - distToProbe / 260) + pulseBoost * 0.5;

      ctx.beginPath();
      ctx.moveTo(spineX, ry);
      ctx.bezierCurveTo(
        spineX + dir * reach * 0.38,
        ry + 18,
        spineX + dir * reach * 0.68,
        ry - 12 + Math.sin(r + t * 0.4) * 4,
        spineX + dir * reach,
        ry + 28 + (r % 3) * 14
      );
      ctx.strokeStyle =
        r % 3 === 0
          ? `rgba(212, 163, 89, ${0.06 + lit * 0.22})`
          : `rgba(82, 183, 136, ${0.07 + lit * 0.26})`;
      ctx.lineWidth = 1 + lit * 0.7;
      ctx.stroke();
    }

    // 3. Pointer horizontal scan beam & reading halo
    if (pointer.active) {
      const scanGrad = ctx.createLinearGradient(0, pointer.y, canvasWidth, pointer.y);
      scanGrad.addColorStop(0, 'rgba(82, 183, 136, 0)');
      scanGrad.addColorStop(
        Math.max(0.05, Math.min(0.95, pointer.x / canvasWidth)),
        'rgba(82, 183, 136, 0.34)'
      );
      scanGrad.addColorStop(1, 'rgba(82, 183, 136, 0)');
      ctx.beginPath();
      ctx.moveTo(0, pointer.y);
      ctx.lineTo(canvasWidth, pointer.y);
      ctx.strokeStyle = scanGrad;
      ctx.lineWidth = 1;
      ctx.stroke();

      const halo = ctx.createRadialGradient(
        pointer.x,
        pointer.y,
        6,
        pointer.x,
        pointer.y,
        150
      );
      halo.addColorStop(0, 'rgba(82, 183, 136, 0.14)');
      halo.addColorStop(1, 'rgba(82, 183, 136, 0)');
      ctx.fillStyle = halo;
      ctx.beginPath();
      ctx.arc(pointer.x, pointer.y, 150, 0, Math.PI * 2);
      ctx.fill();
    }

    // 4. Soil & mineral particles + subtle neural links near pointer / probe
    const nearPointer = [];
    for (let i = 0; i < particles.length; i += 1) {
      const p = particles[i];
      p.x = p.baseX + Math.sin(t * p.speed + p.phase) * p.drift;
      p.y = p.baseY + Math.cos(t * p.speed * 0.8 + p.phase) * (p.drift * 0.6);

      let glow = 0;
      if (pointer.active) {
        const dx = p.x - pointer.x;
        const dy = p.y - pointer.y;
        const dist = Math.hypot(dx, dy);
        if (dist < 170) {
          glow = 1 - dist / 170;
          nearPointer.push({ p, glow });
        }
      }
      const probeDist = Math.abs(p.y - probeY);
      const probeGlow = probeDist < 120 ? (1 - probeDist / 120) * 0.45 : 0;
      const alpha = Math.min(0.9, 0.2 + glow * 0.65 + probeGlow + pulseBoost * 0.25);

      ctx.beginPath();
      ctx.arc(p.x, p.y, p.r + glow * 1.4, 0, Math.PI * 2);
      ctx.fillStyle = p.amber
        ? `rgba(212, 163, 89, ${alpha})`
        : `rgba(143, 184, 158, ${alpha})`;
      ctx.fill();
    }

    if (nearPointer.length > 1) {
      for (let i = 0; i < nearPointer.length; i += 1) {
        for (let j = i + 1; j < nearPointer.length; j += 1) {
          const a = nearPointer[i].p;
          const b = nearPointer[j].p;
          const d = Math.hypot(a.x - b.x, a.y - b.y);
          if (d < 120) {
            const strength =
              (1 - d / 120) * Math.min(nearPointer[i].glow, nearPointer[j].glow);
            ctx.beginPath();
            ctx.moveTo(a.x, a.y);
            ctx.lineTo(b.x, b.y);
            ctx.strokeStyle = `rgba(82, 183, 136, ${strength * 0.55})`;
            ctx.lineWidth = 0.9;
            ctx.stroke();
          }
        }
      }
    }
  }

  function tick(now) {
    rafId = null;
    if (!isLandingVisible() || document.hidden) return;
    drawFrame(now);
    if (!prefersReducedMotion()) {
      rafId = window.requestAnimationFrame(tick);
    }
  }

  function startAnimation() {
    if (rafId !== null || !isLandingVisible() || document.hidden) return;
    if (prefersReducedMotion()) {
      drawFrame(performance.now());
      return;
    }
    rafId = window.requestAnimationFrame(tick);
  }

  function stopAnimation() {
    if (rafId !== null) {
      window.cancelAnimationFrame(rafId);
      rafId = null;
    }
  }

  function updateScrollDepth() {
    scrollRafId = null;
    const earth = document.getElementById('strata-earth');
    if (!earth || !isLandingVisible()) return;

    const rect = earth.getBoundingClientRect();
    const vh = window.innerHeight || 800;
    const total = Math.max(1, rect.height - vh * 0.35);
    const passed = vh * 0.52 - rect.top;
    scrollProgress = Math.max(0, Math.min(1, passed / total));

    const fill = document.getElementById('strata-spine-fill');
    const head = document.getElementById('strata-probe-head');
    const readout = document.getElementById('strata-depth-readout');
    const pct = `${(scrollProgress * 100).toFixed(1)}%`;

    if (fill) fill.style.height = pct;
    if (head) head.style.top = pct;
    if (readout) {
      const cm = Math.round(2 + scrollProgress * 28);
      readout.textContent = `−${cm} cm`;
    }

    const layers = earth.querySelectorAll('.strata-layer');
    let activeLayer = 0;
    if (scrollProgress > 0.66) activeLayer = 2;
    else if (scrollProgress > 0.30) activeLayer = 1;
    layers.forEach((layer, idx) => {
      layer.classList.toggle('is-active', idx <= activeLayer);
      layer.classList.toggle('is-focused', idx === activeLayer);
    });

    if (prefersReducedMotion()) {
      drawFrame(performance.now());
    }
  }

  function scheduleScrollUpdate() {
    if (scrollRafId !== null) return;
    scrollRafId = window.requestAnimationFrame(updateScrollDepth);
  }

  function setAuthenticatedMode(isAuthed) {
    isAuthedView = Boolean(isAuthed);
    const guestNav = document.getElementById('landing-nav-guest');
    const authedNav = document.getElementById('landing-nav-authed');
    const loginCta = document.getElementById('btn-landing-login');
    const registerCta = document.getElementById('btn-landing-register');
    const openDashCta = document.getElementById('btn-landing-open-dashboard');
    const bottomCta = document.getElementById('btn-landing-bottom-cta');

    if (guestNav) guestNav.hidden = isAuthedView;
    if (authedNav) authedNav.hidden = !isAuthedView;
    if (loginCta) loginCta.hidden = isAuthedView;
    if (registerCta) registerCta.hidden = isAuthedView;
    if (openDashCta) openDashCta.hidden = !isAuthedView;
    if (bottomCta) {
      bottomCta.textContent = isAuthedView
        ? 'Quay lại bảng điều khiển'
        : 'Bắt đầu với tài khoản của bạn';
    }
  }

  function showLanding(options) {
    const opts = options || {};
    const view = document.getElementById('landing-view');
    if (!view) return;
    if (typeof opts.isAuthed === 'boolean') {
      setAuthenticatedMode(opts.isAuthed);
    }
    view.hidden = false;
    if (opts.scrollTop !== false) {
      window.scrollTo({ top: 0, behavior: 'auto' });
    }
    window.requestAnimationFrame(() => {
      resizeCanvas();
      updateScrollDepth();
      startAnimation();
    });
  }

  function hideLanding() {
    stopAnimation();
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
      stopAnimation();
    } else if (isLandingVisible()) {
      startAnimation();
    }
  }

  function bindEvents() {
    if (eventsBound) return;
    eventsBound = true;

    const openLogin = () => openAuthModal('login');
    const openRegister = () => openAuthModal('register');

    document.getElementById('btn-landing-nav-login')?.addEventListener('click', openLogin);
    document.getElementById('btn-landing-login')?.addEventListener('click', openLogin);
    document.getElementById('btn-landing-nav-register')?.addEventListener('click', openRegister);
    document.getElementById('btn-landing-register')?.addEventListener('click', openRegister);
    document.getElementById('btn-landing-bottom-cta')?.addEventListener('click', () => {
      if (isAuthedView) {
        document.getElementById('btn-landing-open-dashboard')?.click();
      } else {
        openRegister();
      }
    });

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

    // Interactive 7-signal tokens in layer 2
    const signalBtns = document.querySelectorAll('.strata-signal-btn');
    const signalNote = document.getElementById('strata-signal-note');
    const activateSignal = (btn) => {
      signalBtns.forEach((b) => b.classList.toggle('is-selected', b === btn));
      const note = btn.getAttribute('data-signal-note');
      if (signalNote && note) signalNote.textContent = note;
      pulseBoost = 1;
      if (prefersReducedMotion()) drawFrame(performance.now());
    };
    signalBtns.forEach((btn) => {
      btn.addEventListener('click', () => activateSignal(btn));
      btn.addEventListener('mouseenter', () => activateSignal(btn));
    });

    // Pointer strata scan inside the underground cross-section
    const earth = document.getElementById('strata-earth');
    if (earth) {
      earth.addEventListener('pointermove', (e) => {
        const rect = earth.getBoundingClientRect();
        pointer.x = e.clientX - rect.left;
        pointer.y = e.clientY - rect.top;
        pointer.active = true;
        if (prefersReducedMotion()) drawFrame(performance.now());
      });
      earth.addEventListener('pointerleave', () => {
        pointer.active = false;
        if (prefersReducedMotion()) drawFrame(performance.now());
      });
    }

    // Smooth scroll cue
    document.getElementById('btn-strata-scroll')?.addEventListener('click', (e) => {
      e.preventDefault();
      document.getElementById('strata-earth')?.scrollIntoView({
        behavior: prefersReducedMotion() ? 'auto' : 'smooth',
      });
    });

    window.addEventListener('scroll', scheduleScrollUpdate, { passive: true });
    window.addEventListener('resize', () => {
      if (isLandingVisible()) {
        resizeCanvas();
        scheduleScrollUpdate();
      }
    });
    document.addEventListener('visibilitychange', handleVisibilityChange);
  }

  const api = {
    showLanding,
    hideLanding,
    openAuthModal,
    closeAuthModal,
    setAuthenticatedMode,
    startAnimation,
    stopAnimation,
  };

  SD.landing = api;
  SD.registerModule('landing', api);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindEvents);
  } else {
    bindEvents();
  }
})();
