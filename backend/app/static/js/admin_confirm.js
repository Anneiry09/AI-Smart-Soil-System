(function () {
  'use strict';

  const SD = window.SoilDashboard;
  if (!SD) return;

  const FOCUSABLE_SELECTOR = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled]):not([type="hidden"])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(', ');

  let eventsBound = false;
  let drawerOpenerEl = null;
  let confirmOpenerEl = null;
  let activeConfirmState = null;

  function getEl(id) {
    return document.getElementById(id);
  }

  function isVisibleOverlay(el) {
    return Boolean(el && !el.hidden);
  }

  function syncBodyScrollLock() {
    const drawerBackdrop = getEl('admin-detail-drawer-backdrop');
    const dangerModal = getEl('admin-danger-modal');
    const hasOpen = isVisibleOverlay(drawerBackdrop) || isVisibleOverlay(dangerModal);
    document.body.classList.toggle('admin-overlay-open', hasOpen);
  }

  function getFocusableElements(container) {
    if (!container) return [];
    return Array.from(container.querySelectorAll(FOCUSABLE_SELECTOR)).filter(
      (el) => !el.hidden && el.offsetParent !== null
    );
  }

  function trapFocusKeydown(event, container) {
    if (event.key !== 'Tab' || !container) return;
    const focusables = getFocusableElements(container);
    if (focusables.length === 0) return;
    const first = focusables[0];
    const last = focusables[focusables.length - 1];
    if (event.shiftKey) {
      if (document.activeElement === first || !container.contains(document.activeElement)) {
        event.preventDefault();
        last.focus();
      }
    } else if (document.activeElement === last || !container.contains(document.activeElement)) {
      event.preventDefault();
      first.focus();
    }
  }

  function restoreFocus(el) {
    if (el && typeof el.focus === 'function' && document.contains(el)) {
      try {
        el.focus();
      } catch (_) {
        // Bỏ qua nếu phần tử không còn focus được
      }
    }
  }

  function closeDrawer() {
    if (activeConfirmState) {
      finishDangerModal(false);
    }

    const backdrop = getEl('admin-detail-drawer-backdrop');
    const drawer = getEl('admin-detail-drawer');
    const titleEl = getEl('admin-drawer-title');
    const subtitleEl = getEl('admin-drawer-subtitle');
    const badgesEl = getEl('admin-drawer-badges');
    const bodyEl = getEl('admin-drawer-body');
    const footerEl = getEl('admin-drawer-footer');

    if (backdrop) {
      backdrop.classList.remove('is-open');
      backdrop.hidden = true;
    }
    if (drawer) {
      drawer.classList.remove('is-open');
    }
    if (titleEl) titleEl.textContent = '';
    if (subtitleEl) {
      subtitleEl.textContent = '';
      subtitleEl.hidden = true;
    }
    if (badgesEl) {
      badgesEl.innerHTML = '';
      badgesEl.hidden = true;
    }
    if (bodyEl) bodyEl.innerHTML = '';
    if (footerEl) {
      footerEl.innerHTML = '';
      footerEl.hidden = true;
    }

    syncBodyScrollLock();
    const prevEl = drawerOpenerEl;
    drawerOpenerEl = null;
    if (!isVisibleOverlay(getEl('admin-danger-modal'))) {
      restoreFocus(prevEl);
    }
  }

  function openDrawer(options = {}) {
    bindEvents();

    const {
      title = '',
      subtitle = '',
      badgesHtml = '',
      bodyHtml = '',
      footerHtml = '',
      onBind = null,
    } = options || {};

    const backdrop = getEl('admin-detail-drawer-backdrop');
    const drawer = getEl('admin-detail-drawer');
    const titleEl = getEl('admin-drawer-title');
    const subtitleEl = getEl('admin-drawer-subtitle');
    const badgesEl = getEl('admin-drawer-badges');
    const bodyEl = getEl('admin-drawer-body');
    const footerEl = getEl('admin-drawer-footer');
    const closeBtn = getEl('btn-admin-drawer-close');

    if (!backdrop || !drawer) return null;

    const wasAlreadyOpen = isVisibleOverlay(backdrop);
    if (!wasAlreadyOpen) {
      drawerOpenerEl = document.activeElement;
    }

    if (titleEl) titleEl.textContent = String(title || '');
    if (subtitleEl) {
      const cleanSub = String(subtitle || '');
      subtitleEl.textContent = cleanSub;
      subtitleEl.hidden = !cleanSub;
    }
    if (badgesEl) {
      badgesEl.innerHTML = badgesHtml || '';
      badgesEl.hidden = !badgesHtml;
    }
    if (bodyEl) {
      bodyEl.innerHTML = bodyHtml || '';
      bodyEl.scrollTop = 0;
    }
    if (footerEl) {
      footerEl.innerHTML = footerHtml || '';
      footerEl.hidden = !footerHtml;
    }

    if (wasAlreadyOpen) {
      backdrop.hidden = false;
      backdrop.classList.add('is-open');
      drawer.classList.add('is-open');
      syncBodyScrollLock();
    } else {
      backdrop.classList.remove('is-open');
      drawer.classList.remove('is-open');
      backdrop.hidden = false;
      syncBodyScrollLock();

      window.requestAnimationFrame(() => {
        if (!backdrop.hidden) {
          backdrop.classList.add('is-open');
          drawer.classList.add('is-open');
        }
      });
    }

    if (typeof onBind === 'function') {
      onBind(drawer);
    }

    if (closeBtn) {
      window.setTimeout(() => closeBtn.focus(), 40);
    }
    return drawer;
  }

  function updateDangerConfirmValidity() {
    const confirmBtn = getEl('btn-admin-danger-confirm');
    if (!confirmBtn || !activeConfirmState) return;

    const reasonInput = getEl('admin-danger-reason-input');
    const matchInput = getEl('admin-danger-match-input');

    const reasonVal = reasonInput ? reasonInput.value : '';
    const matchVal = matchInput ? matchInput.value : '';

    const reasonOk = !activeConfirmState.requireReason || reasonVal.trim().length >= 3;
    const matchOk =
      activeConfirmState.tier !== 2 ||
      !activeConfirmState.expectedMatchText ||
      matchVal.trim().toLowerCase() === activeConfirmState.expectedMatchText.trim().toLowerCase();

    confirmBtn.disabled = !(reasonOk && matchOk);
  }

  function finishDangerModal(confirmed) {
    const modal = getEl('admin-danger-modal');
    const card = getEl('admin-danger-card');
    const reasonInput = getEl('admin-danger-reason-input');
    const matchInput = getEl('admin-danger-match-input');
    const durationSelect = getEl('admin-danger-duration');

    const state = activeConfirmState;
    activeConfirmState = null;

    let result = { confirmed: false, reason: '', durationHours: null };
    if (confirmed && state) {
      const reason = reasonInput && state.showReason ? reasonInput.value.trim() : '';
      let durationHours = null;
      if (state.showDurationPicker && durationSelect) {
        const rawDuration = (durationSelect.value || '').trim();
        if (rawDuration !== '') {
          const parsed = Number.parseInt(rawDuration, 10);
          durationHours = Number.isNaN(parsed) ? null : parsed;
        }
      }
      result = { confirmed: true, reason, durationHours };
    }

    if (modal) modal.hidden = true;
    if (card) card.classList.remove('is-tier-2');
    if (reasonInput) reasonInput.value = '';
    if (matchInput) matchInput.value = '';
    if (durationSelect) durationSelect.value = '24';

    syncBodyScrollLock();

    const prevEl = confirmOpenerEl;
    confirmOpenerEl = null;
    restoreFocus(prevEl);

    if (state && typeof state.resolve === 'function') {
      state.resolve(result);
    }
  }

  function applyConfirmTone(btn, tone) {
    if (!btn) return;
    btn.classList.remove('btn-danger', 'btn-warning', 'btn-primary');
    if (tone === 'warning') {
      btn.classList.add('btn-warning');
    } else if (tone === 'primary') {
      btn.classList.add('btn-primary');
    } else {
      btn.classList.add('btn-danger');
    }
  }

  function confirmDanger(options = {}) {
    bindEvents();

    if (activeConfirmState) {
      finishDangerModal(false);
    }

    const {
      tier = 1,
      title = 'Xác nhận thao tác',
      message = '',
      impactLines = [],
      confirmLabel = 'Xác nhận',
      confirmTone = 'danger',
      requireReason = false,
      showReason = false,
      reasonLabel = 'Lý do thực hiện',
      reasonPlaceholder = 'Nhập lý do cụ thể (tối thiểu 3 ký tự)',
      showDurationPicker = false,
      expectedMatchText = '',
      matchLabel = '',
    } = options || {};

    const modal = getEl('admin-danger-modal');
    const card = getEl('admin-danger-card');
    const titleEl = getEl('admin-danger-title');
    const bannerEl = getEl('admin-danger-banner');
    const messageEl = getEl('admin-danger-message');
    const impactListEl = getEl('admin-danger-impact-list');
    const durationWrap = getEl('admin-danger-duration-wrap');
    const durationSelect = getEl('admin-danger-duration');
    const reasonWrap = getEl('admin-danger-reason-wrap');
    const reasonLabelEl = getEl('admin-danger-reason-label');
    const reasonInput = getEl('admin-danger-reason-input');
    const matchWrap = getEl('admin-danger-match-wrap');
    const matchLabelEl = getEl('admin-danger-match-label');
    const matchTargetEl = getEl('admin-danger-match-target');
    const matchInput = getEl('admin-danger-match-input');
    const confirmBtn = getEl('btn-admin-danger-confirm');

    if (!modal || !confirmBtn) {
      return Promise.resolve({ confirmed: false, reason: '', durationHours: null });
    }

    const normalizedTier = tier === 2 ? 2 : 1;
    const cleanExpectedMatch = String(expectedMatchText || '').trim();
    const shouldShowReason = Boolean(requireReason || showReason);
    const shouldShowMatch = normalizedTier === 2 && Boolean(cleanExpectedMatch);

    confirmOpenerEl = document.activeElement;

    if (card) card.classList.toggle('is-tier-2', normalizedTier === 2);
    if (titleEl) titleEl.textContent = String(title || 'Xác nhận thao tác');
    if (bannerEl) bannerEl.hidden = normalizedTier !== 2;

    if (messageEl) {
      const cleanMessage = String(message || '');
      messageEl.textContent = cleanMessage;
      messageEl.hidden = !cleanMessage;
    }

    if (impactListEl) {
      const lines = Array.isArray(impactLines) ? impactLines.filter((line) => String(line || '').trim()) : [];
      if (lines.length > 0) {
        impactListEl.innerHTML = lines.map((line) => `<li>${SD.escapeHtml(line)}</li>`).join('');
        impactListEl.hidden = false;
      } else {
        impactListEl.innerHTML = '';
        impactListEl.hidden = true;
      }
    }

    if (durationWrap) durationWrap.hidden = !showDurationPicker;
    if (durationSelect) durationSelect.value = '24';

    if (reasonWrap) reasonWrap.hidden = !shouldShowReason;
    if (reasonLabelEl) {
      reasonLabelEl.textContent = requireReason
        ? `${reasonLabel} (bắt buộc)`
        : reasonLabel;
    }
    if (reasonInput) {
      reasonInput.value = '';
      reasonInput.placeholder = reasonPlaceholder || 'Nhập lý do cụ thể (tối thiểu 3 ký tự)';
      reasonInput.required = Boolean(requireReason);
    }

    if (matchWrap) matchWrap.hidden = !shouldShowMatch;
    if (matchLabelEl) {
      matchLabelEl.textContent =
        matchLabel || `Nhập chính xác «${cleanExpectedMatch}» để kích hoạt nút xác nhận:`;
    }
    if (matchTargetEl) matchTargetEl.textContent = cleanExpectedMatch;
    if (matchInput) {
      matchInput.value = '';
      matchInput.placeholder = cleanExpectedMatch;
    }

    confirmBtn.textContent = String(confirmLabel || 'Xác nhận');
    applyConfirmTone(confirmBtn, confirmTone);

    return new Promise((resolve) => {
      activeConfirmState = {
        tier: normalizedTier,
        requireReason: Boolean(requireReason),
        showReason: shouldShowReason,
        showDurationPicker: Boolean(showDurationPicker),
        expectedMatchText: cleanExpectedMatch,
        resolve,
      };

      updateDangerConfirmValidity();
      modal.hidden = false;
      syncBodyScrollLock();

      window.setTimeout(() => {
        if (shouldShowReason && reasonInput) {
          reasonInput.focus();
        } else if (shouldShowMatch && matchInput) {
          matchInput.focus();
        } else if (showDurationPicker && durationSelect) {
          durationSelect.focus();
        } else {
          const cancelBtn = getEl('btn-admin-danger-cancel');
          (cancelBtn || confirmBtn).focus();
        }
      }, 40);
    });
  }

  function bindEvents() {
    if (eventsBound) return;
    eventsBound = true;

    const drawerBackdrop = getEl('admin-detail-drawer-backdrop');
    const drawerCloseBtn = getEl('btn-admin-drawer-close');
    const dangerModal = getEl('admin-danger-modal');
    const dangerCloseBtn = getEl('btn-admin-danger-close');
    const dangerCancelBtn = getEl('btn-admin-danger-cancel');
    const dangerConfirmBtn = getEl('btn-admin-danger-confirm');
    const reasonInput = getEl('admin-danger-reason-input');
    const matchInput = getEl('admin-danger-match-input');

    drawerCloseBtn?.addEventListener('click', closeDrawer);
    drawerBackdrop?.addEventListener('click', (event) => {
      if (event.target === drawerBackdrop) {
        closeDrawer();
      }
    });

    dangerCloseBtn?.addEventListener('click', () => finishDangerModal(false));
    dangerCancelBtn?.addEventListener('click', () => finishDangerModal(false));
    dangerConfirmBtn?.addEventListener('click', () => {
      if (dangerConfirmBtn.disabled) return;
      finishDangerModal(true);
    });
    dangerModal?.addEventListener('click', (event) => {
      if (event.target === dangerModal) {
        finishDangerModal(false);
      }
    });

    reasonInput?.addEventListener('input', updateDangerConfirmValidity);
    matchInput?.addEventListener('input', updateDangerConfirmValidity);
    matchInput?.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        if (dangerConfirmBtn && !dangerConfirmBtn.disabled) {
          finishDangerModal(true);
        }
      }
    });

    document.addEventListener('keydown', (event) => {
      const isDangerOpen = isVisibleOverlay(getEl('admin-danger-modal'));
      const isDrawerOpen = isVisibleOverlay(getEl('admin-detail-drawer-backdrop'));
      if (!isDangerOpen && !isDrawerOpen) return;

      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopPropagation();
        if (isDangerOpen) {
          finishDangerModal(false);
        } else if (isDrawerOpen) {
          closeDrawer();
        }
        return;
      }

      if (event.key === 'Tab') {
        if (isDangerOpen) {
          trapFocusKeydown(event, getEl('admin-danger-card'));
        } else if (isDrawerOpen) {
          trapFocusKeydown(event, getEl('admin-detail-drawer'));
        }
      }
    });
  }

  const api = {
    openDrawer,
    closeDrawer,
    confirmDanger,
  };

  SD.adminUi = api;
  SD.registerModule('adminUi', api);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindEvents);
  } else {
    bindEvents();
  }
})();
