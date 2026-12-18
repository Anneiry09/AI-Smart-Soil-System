(function () {
  'use strict';

  const SD = window.SoilDashboard;

  // Geological RGB stops: #2F3A2F -> #242A24 -> #171C19
  const LAYER_COLORS = [
    [47, 58, 47],
    [36, 42, 36],
    [23, 28, 25],
  ];

  const FOCAL_LENGTH = 520;
  const WORLD_DEPTH_SPAN = 2200;

  let eventsBound = false;
  let rafId = null;
  let scrollRafId = null;
  let particles = [];
  let viewW = 0;
  let viewH = 0;
  let dpr = 1;

  // Normalized pointer (-1..1) and viewport px inside sticky stage
  let pointer = { x: 0, y: 0, nx: 0, ny: 0, active: false };
  let scrollProgress = 0; // 0..1 across #strata-earth
  let heroScrollRatio = 0; // 0..1 while hero leaves viewport
  let isAuthedView = false;
  let pulseBoost = 0;
  let selectedSignalIdx = 0;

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

  function lerp(a, b, t) {
    return a + (b - a) * t;
  }

  function clamp01(v) {
    return v < 0 ? 0 : v > 1 ? 1 : v;
  }

  function sampleEarthColor(t) {
    const clamped = clamp01(t);
    const scaled = clamped * (LAYER_COLORS.length - 1);
    const i = Math.min(LAYER_COLORS.length - 2, Math.floor(scaled));
    const lt = scaled - i;
    const c0 = LAYER_COLORS[i];
    const c1 = LAYER_COLORS[i + 1];
    return [
      Math.round(lerp(c0[0], c1[0], lt)),
      Math.round(lerp(c0[1], c1[1], lt)),
      Math.round(lerp(c0[2], c1[2], lt)),
    ];
  }

  function seedParticles(width) {
    const count = width <= 768 ? 72 : 128;
    const next = [];
    for (let i = 0; i < count; i += 1) {
      const gx = ((i * 0.61803398875) % 1) * 2 - 1; // -1..1
      const gy = ((i + 0.5) / count) * WORLD_DEPTH_SPAN;
      const gz = -160 + ((i * 0.381966) % 1) * 760; // -160..600
      const isAmber = i % 5 === 0;
      next.push({
        wx: gx * Math.max(width * 0.68, 540),
        wy: gy,
        z: gz,
        r: isAmber ? 2.1 + (i % 3) * 0.55 : 1.2 + (i % 4) * 0.45,
        phase: i * 1.13,
        speed: 0.24 + (i % 5) * 0.06,
        amber: isAmber,
      });
    }
    particles = next;
  }

  function resizeCanvas() {
    const canvas = document.getElementById('strata-canvas');
    if (!canvas) return;
    dpr = Math.min(window.devicePixelRatio || 1, 2);
    viewW = window.innerWidth || 1440;
    viewH = window.innerHeight || 900;
    canvas.width = Math.round(viewW * dpr);
    canvas.height = Math.round(viewH * dpr);
    seedParticles(viewW);
    drawFrame(performance.now());
  }

  function applyHorizonParallax() {
    if (prefersReducedMotion()) return;
    const wrap = document.getElementById('strata-horizon-wrap');
    if (!wrap) return;
    const far = wrap.querySelector('.is-far');
    const mid = wrap.querySelector('.is-mid');
    const near = wrap.querySelector('.is-near');
    const sy = heroScrollRatio * 56;
    const px = pointer.nx * 18;
    if (far) far.style.transform = `translate3d(${(px * 0.55).toFixed(1)}px, ${(sy * 0.55).toFixed(1)}px, 0)`;
    if (mid) mid.style.transform = `translate3d(${(px * 0.85).toFixed(1)}px, ${(sy * 0.85).toFixed(1)}px, 0)`;
    if (near) near.style.transform = `translate3d(${(px * 1.2).toFixed(1)}px, ${(sy * 1.2).toFixed(1)}px, 0)`;
  }

  function drawFrame(now) {
    const canvas = document.getElementById('strata-canvas');
    if (!canvas || viewW <= 0 || viewH <= 0) return;
    const ctx = canvas.getContext('2d');
    if (!ctx) return;

    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

    const reduced = prefersReducedMotion();
    const t = reduced ? 0 : now * 0.001;
    if (pulseBoost > 0.005) pulseBoost *= 0.93;
    else pulseBoost = 0;

    // 1. Smoothly interpolated geological background
    const topCol = sampleEarthColor(clamp01(scrollProgress - 0.14));
    const botCol = sampleEarthColor(clamp01(scrollProgress + 0.16));
    const bgGrad = ctx.createLinearGradient(0, 0, 0, viewH);
    bgGrad.addColorStop(0, `rgb(${topCol[0]}, ${topCol[1]}, ${topCol[2]})`);
    bgGrad.addColorStop(1, `rgb(${botCol[0]}, ${botCol[1]}, ${botCol[2]})`);
    ctx.fillStyle = bgGrad;
    ctx.fillRect(0, 0, viewW, viewH);

    const isMobile = viewW <= 768;
    const spineX = isMobile ? 44 : viewW * 0.5;
    const camX = reduced ? 0 : pointer.nx * (isMobile ? 10 : 48);
    const camY = scrollProgress * (WORLD_DEPTH_SPAN - viewH * 0.75) + (reduced ? 0 : pointer.ny * 18);

    // 2. Subtle geological strata contour ribbons moving with depth
    const seamCount = 7;
    const seamStep = viewH / 4.2;
    for (let s = -1; s < seamCount; s += 1) {
      const worldY = s * seamStep;
      const offset = (camY * 0.28) % seamStep;
      const baseY = worldY - offset + 40;
      ctx.beginPath();
      for (let x = 0; x <= viewW; x += 64) {
        const wave =
          Math.sin(x * 0.0028 + s * 1.3 + t * 0.12) * 14 +
          Math.cos(x * 0.0065 - s * 0.8) * 5;
        const y = baseY + wave;
        if (x === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      }
      ctx.strokeStyle =
        s % 3 === 1
          ? 'rgba(212, 163, 89, 0.065)'
          : 'rgba(143, 184, 158, 0.075)';
      ctx.lineWidth = 1;
      ctx.stroke();
    }

    // 3. Central vertical probe spine & growing root tip
    const probeTipY = lerp(viewH * 0.14, viewH * 0.86, scrollProgress);

    ctx.beginPath();
    ctx.moveTo(spineX, 0);
    ctx.lineTo(spineX, viewH);
    ctx.strokeStyle = 'rgba(143, 184, 158, 0.18)';
    ctx.lineWidth = 1.5;
    ctx.stroke();

    const spineGrad = ctx.createLinearGradient(0, 0, 0, probeTipY);
    spineGrad.addColorStop(0, 'rgba(82, 183, 136, 0.85)');
    spineGrad.addColorStop(1, 'rgba(212, 163, 89, 0.78)');
    ctx.beginPath();
    ctx.moveTo(spineX, 0);
    ctx.lineTo(spineX, probeTipY);
    ctx.strokeStyle = spineGrad;
    ctx.lineWidth = 2;
    ctx.stroke();

    // 4. Seven branching roots / AI signals that grow with scroll and converge near Layer 3
    const branchCount = 7;
    const convergence = clamp01((scrollProgress - 0.56) / 0.36);
    const growth = clamp01(scrollProgress * 1.35 + 0.15);

    for (let b = 0; b < branchCount; b += 1) {
      const startY = lerp(viewH * 0.06, viewH * 0.44, b / (branchCount - 1));
      const endY = Math.min(viewH - 20, startY + viewH * (0.28 + growth * 0.24));
      if (startY > probeTipY + 80) continue;

      const side = isMobile ? 1 : b % 2 === 0 ? -1 : 1;
      const spreadBase = isMobile
        ? Math.min(viewW * 0.38, 70 + (b % 3) * 26)
        : Math.min(viewW * 0.24, 110 + (b % 4) * 52);
      const spread = spreadBase * (1 - convergence * 0.88);
      const isSelected = b === selectedSignalIdx;
      const lit = (isSelected ? 0.55 : 0.18) + convergence * 0.3 + pulseBoost * 0.35;

      const cp1x = spineX + side * spread * 0.55;
      const cp1y = lerp(startY, endY, 0.32);
      const cp2x = spineX + side * spread * (1 - convergence * 0.4);
      const cp2y = lerp(startY, endY, 0.72) + Math.sin(t * 0.5 + b) * (reduced ? 0 : 4);
      const targetX = spineX + side * spread * (1 - convergence);

      ctx.beginPath();
      ctx.moveTo(spineX, startY);
      ctx.bezierCurveTo(cp1x, cp1y, cp2x, cp2y, targetX, endY);
      ctx.strokeStyle =
        isSelected || b === 2 || b === 3
          ? `rgba(212, 163, 89, ${Math.min(0.75, 0.12 + lit * 0.45)})`
          : `rgba(82, 183, 136, ${Math.min(0.72, 0.12 + lit * 0.42)})`;
      ctx.lineWidth = isSelected ? 1.8 : 1.05;
      ctx.stroke();

      // Subtle glowing node at branch tip
      ctx.beginPath();
      ctx.arc(targetX, endY, isSelected ? 3.2 : 1.9, 0, Math.PI * 2);
      ctx.fillStyle = isSelected
        ? 'rgba(212, 163, 89, 0.85)'
        : 'rgba(143, 184, 158, 0.48)';
      ctx.fill();
    }

    // Converged core halo at probe tip
    const tipHalo = ctx.createRadialGradient(spineX, probeTipY, 2, spineX, probeTipY, 44 + convergence * 40);
    tipHalo.addColorStop(0, `rgba(82, 183, 136, ${0.42 + convergence * 0.25})`);
    tipHalo.addColorStop(1, 'rgba(82, 183, 136, 0)');
    ctx.fillStyle = tipHalo;
    ctx.beginPath();
    ctx.arc(spineX, probeTipY, 44 + convergence * 40, 0, Math.PI * 2);
    ctx.fill();

    ctx.beginPath();
    ctx.arc(spineX, probeTipY, 5, 0, Math.PI * 2);
    ctx.fillStyle = convergence > 0.5 ? '#D4A359' : '#52B788';
    ctx.fill();

    // 5. Volumetric Pointer Strata Scan (auto-follows scroll depth on mobile)
    const scanActive = pointer.active || isMobile;
    const scanX = pointer.active ? pointer.x : spineX + Math.sin(scrollProgress * Math.PI * 2) * 80;
    const scanY = pointer.active ? pointer.y : probeTipY;

    if (scanActive) {
      const scanGrad = ctx.createLinearGradient(0, scanY, viewW, scanY);
      const stop = Math.max(0.05, Math.min(0.95, scanX / viewW));
      scanGrad.addColorStop(0, 'rgba(212, 163, 89, 0)');
      scanGrad.addColorStop(stop, 'rgba(212, 163, 89, 0.28)');
      scanGrad.addColorStop(1, 'rgba(82, 183, 136, 0)');
      ctx.beginPath();
      ctx.moveTo(0, scanY);
      ctx.lineTo(viewW, scanY);
      ctx.strokeStyle = scanGrad;
      ctx.lineWidth = 1;
      ctx.stroke();

      const vol = ctx.createRadialGradient(scanX, scanY, 8, scanX, scanY, 190);
      vol.addColorStop(0, 'rgba(212, 163, 89, 0.14)');
      vol.addColorStop(0.55, 'rgba(82, 183, 136, 0.06)');
      vol.addColorStop(1, 'rgba(82, 183, 136, 0)');
      ctx.fillStyle = vol;
      ctx.beginPath();
      ctx.arc(scanX, scanY, 190, 0, Math.PI * 2);
      ctx.fill();
    }

    // 6. 3D perspective-projected soil & mineral particles
    const cx = viewW * 0.5;
    const cy = viewH * 0.5;
    const nearScan = [];

    for (let i = 0; i < particles.length; i += 1) {
      const p = particles[i];
      const depthZ = p.z + FOCAL_LENGTH;
      if (depthZ <= 40) continue;
      const scale = FOCAL_LENGTH / depthZ;

      const driftX = Math.sin(t * p.speed + p.phase) * 8;
      const driftY = Math.cos(t * p.speed * 0.8 + p.phase) * 5;

      // Wrap world Y cleanly across the viewport so density stays uniform while descending
      let relY = p.wy - camY * (0.45 + scale * 0.75) + driftY;
      const span = viewH + 260;
      relY = (((relY + 130) % span) + span) % span - 130;

      const sx = cx + (p.wx - camX * 1.4 + driftX) * scale;
      const sy = relY;

      if (sx < -20 || sx > viewW + 20) continue;

      const dofAlpha = clamp01((scale - 0.35) * 0.95);
      let scanGlow = 0;
      if (scanActive && p.z < 260) {
        const d = Math.hypot(sx - scanX, sy - scanY);
        if (d < 185) {
          scanGlow = 1 - d / 185;
          if (nearScan.length < 18) nearScan.push({ sx, sy, glow: scanGlow });
        }
      }

      const radius = Math.max(0.6, p.r * scale * (1 + scanGlow * 0.7));
      const alpha = Math.min(0.85, dofAlpha * 0.52 + scanGlow * 0.48 + pulseBoost * 0.16);
      const useAmber = p.amber || scanGlow > 0.45;

      ctx.beginPath();
      ctx.arc(sx, sy, radius, 0, Math.PI * 2);
      ctx.fillStyle = useAmber
        ? `rgba(212, 163, 89, ${alpha})`
        : `rgba(143, 184, 158, ${alpha})`;
      ctx.fill();
    }

    // Connect 2-3 nearby nodes in the scan field with curved hairline arcs
    for (let i = 0; i < nearScan.length; i += 1) {
      let links = 0;
      for (let j = i + 1; j < nearScan.length && links < 3; j += 1) {
        const a = nearScan[i];
        const b = nearScan[j];
        const d = Math.hypot(a.sx - b.sx, a.sy - b.sy);
        if (d < 135) {
          const strength = (1 - d / 135) * Math.min(a.glow, b.glow);
          const mx = (a.sx + b.sx) * 0.5;
          const my = (a.sy + b.sy) * 0.5 - 12;
          ctx.beginPath();
          ctx.moveTo(a.sx, a.sy);
          ctx.quadraticCurveTo(mx, my, b.sx, b.sy);
          ctx.strokeStyle = `rgba(212, 163, 89, ${strength * 0.48})`;
          ctx.lineWidth = 0.85;
          ctx.stroke();
          links += 1;
        }
      }
    }

    // Suppress unused variable hint for cy (kept for clarity)
    void cy;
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
    if (!isLandingVisible()) return;

    const vh = window.innerHeight || 900;
    const hero = document.getElementById('landing-hero');
    if (hero) {
      const hRect = hero.getBoundingClientRect();
      heroScrollRatio = clamp01(-hRect.top / Math.max(1, vh));
      applyHorizonParallax();
    }

    const earth = document.getElementById('strata-earth');
    if (!earth) return;
    const rect = earth.getBoundingClientRect();
    const scrollable = Math.max(1, rect.height - vh);
    scrollProgress = clamp01(-rect.top / scrollable);

    const fill = document.getElementById('strata-ruler-fill');
    const readout = document.getElementById('strata-depth-readout');
    const pct = `${(scrollProgress * 100).toFixed(1)}%`;
    if (fill) fill.style.height = pct;
    if (readout) {
      readout.style.top = pct;
      const cm = Math.round(scrollProgress * 30);
      readout.textContent = cm === 0 ? '0 cm' : `−${cm} cm`;
    }

    const ticks = document.querySelectorAll('#strata-ruler .strata-ruler-ticks li');
    ticks.forEach((tickEl) => {
      const val = Number.parseFloat(tickEl.getAttribute('data-tick') || '0');
      tickEl.classList.toggle('is-lit', Math.abs(scrollProgress - val) <= 0.09);
    });

    const layers = earth.querySelectorAll('.strata-layer');
    let activeLayer = 0;
    if (scrollProgress > 0.64) activeLayer = 2;
    else if (scrollProgress > 0.28) activeLayer = 1;
    layers.forEach((layer, idx) => {
      layer.classList.toggle('is-active', idx <= activeLayer);
    });

    if (prefersReducedMotion()) {
      drawFrame(performance.now());
    }
  }

  function scheduleScrollUpdate() {
    if (scrollRafId !== null) return;
    scrollRafId = window.requestAnimationFrame(updateScrollDepth);
  }

  function bindTiltCards() {
    const cards = document.querySelectorAll('[data-tilt]');
    cards.forEach((el) => {
      el.addEventListener('pointermove', (e) => {
        if (prefersReducedMotion() || (window.innerWidth || 1440) <= 768) return;
        const rect = el.getBoundingClientRect();
        if (rect.width <= 0 || rect.height <= 0) return;
        const rx = ((e.clientY - rect.top) / rect.height - 0.5) * -7; // max +-3.5deg
        const ry = ((e.clientX - rect.left) / rect.width - 0.5) * 7;
        el.style.transform = `rotateX(${rx.toFixed(2)}deg) rotateY(${ry.toFixed(2)}deg)`;
      });
      el.addEventListener('pointerleave', () => {
        el.style.transform = 'rotateX(0deg) rotateY(0deg)';
      });
    });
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
        ? 'Vào bảng điều khiển'
        : 'Tạo tài khoản';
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

    // Interactive 7-signal tokens
    const signalBtns = document.querySelectorAll('.strata-signal-btn');
    const signalNote = document.getElementById('strata-signal-note');
    const activateSignal = (btn) => {
      signalBtns.forEach((b) => b.classList.toggle('is-selected', b === btn));
      const idx = Number.parseInt(btn.getAttribute('data-signal-idx') || '0', 10);
      if (!Number.isNaN(idx)) selectedSignalIdx = idx;
      const note = btn.getAttribute('data-signal-note');
      if (signalNote && note) signalNote.textContent = note;
      pulseBoost = 1;
      if (prefersReducedMotion()) drawFrame(performance.now());
    };
    signalBtns.forEach((btn) => {
      btn.addEventListener('click', () => activateSignal(btn));
      btn.addEventListener('mouseenter', () => activateSignal(btn));
    });

    // Pointer tracking across landing view (hero parallax + underground 3D scan)
    const view = document.getElementById('landing-view');
    const hero = document.getElementById('landing-hero');
    if (view) {
      view.addEventListener('pointermove', (e) => {
        const w = window.innerWidth || 1440;
        const h = window.innerHeight || 900;
        pointer.x = e.clientX;
        pointer.y = e.clientY;
        pointer.nx = (e.clientX / w - 0.5) * 2;
        pointer.ny = (e.clientY / h - 0.5) * 2;
        pointer.active = e.pointerType !== 'touch';
        if (hero && !prefersReducedMotion()) {
          hero.style.setProperty('--mx', `${(pointer.nx * 18).toFixed(1)}px`);
          hero.style.setProperty('--my', `${(pointer.ny * 12).toFixed(1)}px`);
          applyHorizonParallax();
        }
        if (prefersReducedMotion()) drawFrame(performance.now());
      });
      view.addEventListener('pointerleave', () => {
        pointer.active = false;
        pointer.nx = 0;
        pointer.ny = 0;
        if (hero) {
          hero.style.setProperty('--mx', '0px');
          hero.style.setProperty('--my', '0px');
          applyHorizonParallax();
        }
      });
    }

    document.getElementById('btn-strata-scroll')?.addEventListener('click', (e) => {
      e.preventDefault();
      document.getElementById('strata-earth')?.scrollIntoView({
        behavior: prefersReducedMotion() ? 'auto' : 'smooth',
      });
    });

    bindTiltCards();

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
