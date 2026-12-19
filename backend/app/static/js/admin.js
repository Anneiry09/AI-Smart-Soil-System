(function () {
  'use strict';

  const SD = window.SoilDashboard;
  if (!SD) return;

  const SUBTAB_KEYS = ['overview', 'devices', 'calibration', 'users', 'admins'];
  const ROLE_LABELS = {
    SUPER_ADMIN: 'Siêu quản trị',
    ADMIN: 'Quản trị viên',
    TECHNICIAN: 'Kỹ thuật viên',
    USER: 'Người dùng',
  };
  const PERMISSION_KEYS = ['overview', 'devices', 'calibration', 'ai_export', 'users', 'admins_roles'];

  let cachedDevices = [];
  let cachedUsers = [];
  let cachedAdmins = [];
  let cachedActivities = [];
  let cachedRolesMatrix = [];

  let activeSubTab = 'overview';
  let activeActivityCategory = 'all';
  let eventsBound = false;
  let isLoading = false;

  let userModalState = null; // { mode: 'create-user' | 'edit-user' | 'create-staff', user: object | null }
  let roleModalTarget = null; // user object

  function getEl(id) {
    return document.getElementById(id);
  }

  function parseError(data, fallback) {
    if (!data) return fallback;
    if (typeof data.detail === 'string' && data.detail.trim()) {
      return data.detail.trim();
    }
    if (Array.isArray(data.detail) && data.detail.length > 0 && data.detail[0].msg) {
      return String(data.detail[0].msg).replace(/^Value error,\s*/i, '');
    }
    return fallback;
  }

  function setFeedback(elId, message, tone) {
    const el = getEl(elId);
    if (!el) return;
    el.textContent = message || '';
    el.className = 'admin-feedback';
    if (tone === 'ok') el.classList.add('is-ok');
    else if (tone === 'err') el.classList.add('is-err');
    else if (tone === 'warn') el.classList.add('is-warn');
  }

  function formatDateTime(iso) {
    if (!iso) return '---';
    const parsed = SD.parseDateUTC(iso);
    return parsed ? SD.formatTime(parsed) : '---';
  }

  function formatDateOnly(iso) {
    if (!iso) return '---';
    const parsed = SD.parseDateUTC(iso);
    return parsed ? parsed.toLocaleDateString('vi-VN') : '---';
  }

  function getAllowedSubTabs() {
    const role = SD.getUserRole();
    if (role === 'SUPER_ADMIN') {
      return ['overview', 'devices', 'calibration', 'users', 'admins'];
    }
    if (role === 'ADMIN') {
      return ['overview', 'devices', 'calibration', 'users'];
    }
    if (role === 'TECHNICIAN') {
      return ['overview', 'devices', 'calibration'];
    }
    return [];
  }

  function syncSubTabVisibility() {
    const allowed = getAllowedSubTabs();
    SUBTAB_KEYS.forEach((key) => {
      const btn = getEl(`admin-subtab-${key}`);
      if (btn) {
        btn.hidden = !allowed.includes(key);
      }
    });
    if (!allowed.includes(activeSubTab)) {
      activeSubTab = allowed.includes('overview') ? 'overview' : allowed[0] || 'overview';
    }
    applyActiveSubTabDom();
  }

  function applyActiveSubTabDom() {
    SUBTAB_KEYS.forEach((key) => {
      const btn = getEl(`admin-subtab-${key}`);
      const panel = getEl(`admin-view-${key}`);
      const isActive = key === activeSubTab;
      if (btn) {
        btn.classList.toggle('is-active', isActive);
        btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
      }
      if (panel) {
        panel.hidden = !isActive;
      }
    });
  }

  function renderRoleBadge(role) {
    const upper = String(role || 'USER').toUpperCase();
    const label = ROLE_LABELS[upper] || upper;
    if (upper === 'SUPER_ADMIN') {
      return `<span class="metric-badge badge-optimal">${SD.escapeHtml(label)}</span>`;
    }
    if (upper === 'ADMIN') {
      return `<span class="metric-badge badge-optimal">${SD.escapeHtml(label)}</span>`;
    }
    if (upper === 'TECHNICIAN') {
      return `<span class="metric-badge badge-warning">${SD.escapeHtml(label)}</span>`;
    }
    return `<span class="metric-badge badge-neutral">${SD.escapeHtml(label)}</span>`;
  }

  function renderAccountStatusBadge(user) {
    const status = String((user && user.account_status) || (user && user.is_active === false ? 'SUSPENDED' : 'ACTIVE')).toUpperCase();
    if (status === 'DELETED') {
      return '<span class="metric-badge badge-neutral">Đã xóa</span>';
    }
    if (status === 'BANNED') {
      return '<span class="metric-badge badge-danger">Khóa vĩnh viễn</span>';
    }
    if (status === 'SUSPENDED' || (user && user.is_active === false)) {
      return '<span class="metric-badge badge-warning">Tạm khóa</span>';
    }
    return '<span class="metric-badge badge-optimal">Hoạt động</span>';
  }

  function renderVerificationBadges(user) {
    const parts = [];
    if (user.email_verified) {
      parts.push('<span class="metric-badge badge-optimal">Email ✓</span>');
    } else {
      parts.push('<span class="metric-badge badge-neutral">Chưa XN Email</span>');
    }
    if (user.phone) {
      if (user.phone_verified) {
        parts.push('<span class="metric-badge badge-optimal">SĐT ✓</span>');
      } else {
        parts.push('<span class="metric-badge badge-neutral">Chưa XN SĐT</span>');
      }
    }
    if (user.has_google) {
      parts.push('<span class="metric-badge badge-neutral">Google</span>');
    }
    return parts.join(' ');
  }

  // -------------------------------------------------------------------------
  // Tab 1: Overview KPI & Recent Activity Feed
  // -------------------------------------------------------------------------

  function renderOverviewCards(overview) {
    const container = getEl('admin-overview-cards');
    if (!container || !overview) return;
    const cards = [
      { label: 'Tổng tài khoản', value: overview.total_users ?? 0, icon: 'fa-users', tone: '' },
      { label: 'Đang hoạt động', value: overview.active_users ?? 0, icon: 'fa-user-check', tone: 'tone-ok' },
      { label: 'Đang bị khóa', value: overview.locked_users ?? 0, icon: 'fa-user-lock', tone: 'tone-danger' },
      { label: 'Chưa xác thực', value: overview.unverified_users ?? 0, icon: 'fa-user-clock', tone: 'tone-warn' },
      { label: 'Nhân sự quản trị', value: overview.staff_users ?? 0, icon: 'fa-user-shield', tone: 'tone-info' },
      { label: 'Tổng máy đo', value: overview.total_devices ?? 0, icon: 'fa-microchip', tone: '' },
      { label: 'Đang trực tuyến', value: overview.online_devices ?? 0, icon: 'fa-signal', tone: 'tone-ok' },
      { label: 'Đã gắn chủ', value: overview.claimed_devices ?? 0, icon: 'fa-link', tone: 'tone-info' },
      { label: 'Chưa gắn chủ', value: overview.unclaimed_devices ?? 0, icon: 'fa-box-open', tone: '' },
    ];
    container.innerHTML = cards
      .map(
        (c) => `
        <div class="admin-stat-card ${SD.escapeHtml(c.tone)}">
          <span class="admin-stat-label"><i class="fa-solid ${SD.escapeHtml(c.icon)}" aria-hidden="true"></i> ${SD.escapeHtml(c.label)}</span>
          <strong class="admin-stat-value tabular-nums">${SD.escapeHtml(c.value)}</strong>
        </div>
      `
      )
      .join('');
  }

  function renderActivityItemsHtml(items, emptyText) {
    if (!Array.isArray(items) || items.length === 0) {
      return `<p class="admin-empty">${SD.escapeHtml(emptyText || 'Chưa có hoạt động nào.')}</p>`;
    }
    return items
      .map((item) => {
        const cat = String(item.category || 'admin').toLowerCase();
        const iconClass =
          cat === 'devices'
            ? 'fa-microchip'
            : cat === 'users'
              ? 'fa-user'
              : 'fa-shield-halved';
        const catClass =
          cat === 'devices'
            ? 'cat-devices'
            : cat === 'users'
              ? 'cat-users'
              : 'cat-admin';
        const actorLabel = item.actor_name || item.actor_email || 'Hệ thống';
        const reasonHtml = item.reason
          ? `<div class="admin-activity-reason">Lý do: ${SD.escapeHtml(item.reason)}</div>`
          : '';
        return `
          <div class="admin-activity-item">
            <span class="admin-activity-icon ${SD.escapeHtml(catClass)}" aria-hidden="true">
              <i class="fa-solid ${SD.escapeHtml(iconClass)}"></i>
            </span>
            <div class="admin-activity-content">
              <div class="admin-activity-top">
                <span class="admin-activity-summary">${SD.escapeHtml(item.summary || item.action || '')}</span>
                <span class="metric-badge badge-neutral mono-code">${SD.escapeHtml(item.action || '')}</span>
              </div>
              <div class="admin-activity-meta">
                <span><i class="fa-regular fa-user" aria-hidden="true"></i> ${SD.escapeHtml(actorLabel)}</span>
                <span><i class="fa-regular fa-clock" aria-hidden="true"></i> ${SD.escapeHtml(formatDateTime(item.created_at))}</span>
                ${item.target_id ? `<span class="mono-code">#${SD.escapeHtml(item.target_id)}</span>` : ''}
              </div>
              ${reasonHtml}
            </div>
          </div>
        `;
      })
      .join('');
  }

  function renderActivityFeed() {
    const feed = getEl('admin-activity-feed');
    if (!feed) return;
    feed.innerHTML = renderActivityItemsHtml(cachedActivities, 'Chưa có hoạt động nào trong nhóm này.');
  }

  async function fetchOverviewAndActivity() {
    const [ovRes, actRes] = await Promise.all([
      SD.authFetch('/api/v1/admin/overview'),
      SD.authFetch(`/api/v1/admin/activity?category=${encodeURIComponent(activeActivityCategory)}&limit=30`),
    ]);
    if (ovRes.ok) {
      renderOverviewCards(await ovRes.json());
    }
    if (actRes.ok) {
      const items = await actRes.json();
      cachedActivities = Array.isArray(items) ? items : [];
      renderActivityFeed();
    }
  }

  async function fetchActivityFeedOnly() {
    const feed = getEl('admin-activity-feed');
    if (feed) {
      feed.innerHTML = '<p class="admin-empty">Đang tải luồng hoạt động…</p>';
    }
    try {
      const res = await SD.authFetch(
        `/api/v1/admin/activity?category=${encodeURIComponent(activeActivityCategory)}&limit=30`
      );
      if (res.ok) {
        const items = await res.json();
        cachedActivities = Array.isArray(items) ? items : [];
        renderActivityFeed();
      }
    } catch (err) {
      console.warn('Lỗi tải hoạt động gần đây:', err);
    }
  }

  // -------------------------------------------------------------------------
  // Tab 2: Provisioning, Devices List & Device Detail Slide-over Drawer
  // -------------------------------------------------------------------------

  function downloadQrSvg(svgMarkup, deviceId) {
    if (!svgMarkup) return;
    const blob = new Blob([svgMarkup], { type: 'image/svg+xml;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `qr-${deviceId || 'device'}.svg`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1500);
  }

  function buildQrSvg(qrUri, size) {
    return SD.wifi && typeof SD.wifi.renderQrSvg === 'function' ? SD.wifi.renderQrSvg(qrUri, size || 196) : '';
  }

  function showProvisionCard(device, isOneTimeKey) {
    const box = getEl('admin-provision-result');
    if (!box || !device) return;
    const qrUri = device.qr_uri || `smartsoil://claim?device_id=${device.device_id}&code=${device.claim_code || ''}`;
    const svgMarkup = buildQrSvg(qrUri, 196);

    const keySection = device.plain_api_key
      ? `
        <div class="admin-key-box">
          <div class="admin-key-warn">
            <i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i>
            <span>${SD.escapeHtml(isOneTimeKey ? 'Khóa phần cứng chỉ hiển thị đúng 1 lần — hãy sao chép nạp vào mạch ngay:' : 'Khóa phần cứng mới:')}</span>
          </div>
          <div class="admin-key-row">
            <code class="mono-code" id="admin-plain-key-val">${SD.escapeHtml(device.plain_api_key)}</code>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-admin-copy-key">
              <i class="fa-solid fa-copy" aria-hidden="true"></i> Sao chép
            </button>
          </div>
        </div>
      `
      : '';

    box.hidden = false;
    box.innerHTML = `
      <div class="admin-qr-card">
        <div class="admin-qr-svg">${svgMarkup}</div>
        <div class="admin-qr-meta">
          <h4>${SD.escapeHtml(device.name || device.device_id)} <span class="mono-code">(${SD.escapeHtml(device.device_id)})</span></h4>
          <p>Mã ghép nối: <strong class="mono-code">${SD.escapeHtml(device.claim_code || '---')}</strong></p>
          <p class="farmer-hint-text mono-code">${SD.escapeHtml(qrUri)}</p>
          ${keySection}
          <div class="btn-row">
            <button type="button" class="btn btn-primary btn-sm" id="btn-admin-download-qr">
              <i class="fa-solid fa-download" aria-hidden="true"></i> Tải mã QR (.svg)
            </button>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-admin-close-qr">Đóng</button>
          </div>
        </div>
      </div>
    `;

    getEl('btn-admin-download-qr')?.addEventListener('click', () => {
      downloadQrSvg(svgMarkup, device.device_id);
    });
    getEl('btn-admin-close-qr')?.addEventListener('click', () => {
      box.hidden = true;
    });
    getEl('btn-admin-copy-key')?.addEventListener('click', async () => {
      if (!device.plain_api_key) return;
      try {
        await navigator.clipboard.writeText(device.plain_api_key);
        setFeedback('admin-provision-feedback', 'Đã sao chép khóa phần cứng vào bộ nhớ tạm.', 'ok');
      } catch (_) {
        setFeedback('admin-provision-feedback', 'Không tự sao chép được, hãy bôi đen và copy thủ công.', 'warn');
      }
    });
  }

  function getFilteredDevices() {
    const query = (getEl('admin-device-search')?.value || '').trim().toLowerCase();
    const statusFilter = (getEl('admin-device-status-filter')?.value || 'all').toLowerCase();

    return cachedDevices.filter((d) => {
      if (statusFilter === 'online' && !d.is_online) return false;
      if (statusFilter === 'offline' && d.is_online) return false;
      if (statusFilter === 'claimed' && !d.owner_user_id) return false;
      if (statusFilter === 'unclaimed' && d.owner_user_id) return false;
      if (!query) return true;
      const haystack = [d.device_id, d.name, d.owner_email, d.owner_full_name, d.claim_code]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return haystack.includes(query);
    });
  }

  function renderDevicesTable() {
    const tbody = getEl('admin-devices-tbody');
    if (!tbody) return;
    const rows = getFilteredDevices();
    if (rows.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="5" class="admin-empty">Không tìm thấy thiết bị phù hợp với bộ lọc hiện tại.</td></tr>';
      return;
    }
    tbody.innerHTML = rows
      .map((d) => {
        const ownerHtml = d.owner_email
          ? `<strong>${SD.escapeHtml(d.owner_full_name || d.owner_email)}</strong><div class="log-loc-sub">${SD.escapeHtml(d.owner_email)}</div>`
          : '<span class="metric-badge badge-neutral">Chưa gắn chủ</span>';
        const onlineBadge = d.is_online
          ? '<span class="metric-badge badge-optimal">Trực tuyến</span>'
          : '<span class="metric-badge badge-neutral">Ngoại tuyến</span>';
        const testBadge =
          d.is_field_soil === false ? ' <span class="metric-badge badge-warning">Đo thử</span>' : '';
        return `
          <tr class="admin-clickable-row" data-device-row="${SD.escapeHtml(d.device_id)}">
            <td>
              <strong class="mono-code">${SD.escapeHtml(d.device_id)}</strong>
              <div class="log-loc-sub">${SD.escapeHtml(d.name || '')}</div>
            </td>
            <td>${ownerHtml}</td>
            <td>${onlineBadge}${testBadge}</td>
            <td class="mono-code">${SD.escapeHtml(d.claim_code || '---')}</td>
            <td>
              <button type="button" class="btn btn-secondary btn-sm" data-admin-action="device-detail" data-device-id="${SD.escapeHtml(d.device_id)}">
                Chi tiết
              </button>
            </td>
          </tr>
        `;
      })
      .join('');
  }

  function renderOwnershipLogsHtml(logs) {
    if (!Array.isArray(logs) || logs.length === 0) {
      return '<p class="admin-empty">Chưa có lịch sử chuyển nhượng quyền sở hữu.</p>';
    }
    return `<ul class="admin-logs-list">${logs
      .map((log) => {
        const who = log.user_email || (log.user_id ? `User #${log.user_id}` : '---');
        const by = log.performed_by_email ? ` · bởi ${log.performed_by_email}` : '';
        const note = log.note ? ` — ${log.note}` : '';
        return `<li><strong class="mono-code">${SD.escapeHtml(log.action)}</strong> · ${SD.escapeHtml(who)}${SD.escapeHtml(by)} <span class="log-loc-sub">(${SD.escapeHtml(formatDateTime(log.created_at))})</span>${SD.escapeHtml(note)}</li>`;
      })
      .join('')}</ul>`;
  }

  async function fetchDevicesList() {
    const res = await SD.authFetch('/api/v1/admin/devices');
    if (res.ok) {
      const devs = await res.json();
      cachedDevices = Array.isArray(devs) ? devs : [];
      renderDevicesTable();
      populateCalibrationSelect();
    }
  }

  async function openDeviceDetailDrawer(deviceId, oneTimeKey) {
    if (!deviceId || !SD.adminUi) return;
    SD.adminUi.openDrawer({
      title: deviceId,
      subtitle: 'Đang tải thông tin thiết bị…',
      bodyHtml: '<p class="admin-empty">Đang tải chi tiết thiết bị…</p>',
    });

    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}`);
      const device = await res.json().catch(() => null);
      if (!res.ok || !device) {
        SD.adminUi.openDrawer({
          title: deviceId,
          subtitle: 'Không thể tải dữ liệu thiết bị',
          bodyHtml: `<div class="admin-drawer-alert is-danger">${SD.escapeHtml(parseError(device, 'Không tìm thấy thiết bị.'))}</div>`,
        });
        return;
      }

      const qrUri =
        device.qr_uri || `smartsoil://claim?device_id=${device.device_id}&code=${device.claim_code || ''}`;
      const svgMarkup = buildQrSvg(qrUri, 168);
      const cfg = device.calibration_config || {};
      const badges = [
        device.is_online
          ? '<span class="metric-badge badge-optimal">Trực tuyến</span>'
          : '<span class="metric-badge badge-neutral">Ngoại tuyến</span>',
        device.owner_user_id
          ? '<span class="metric-badge badge-optimal">Đã gắn chủ</span>'
          : '<span class="metric-badge badge-neutral">Chưa gắn chủ</span>',
        device.is_field_soil === false
          ? '<span class="metric-badge badge-warning">Đo thử nghiệm</span>'
          : '<span class="metric-badge badge-neutral">Đất thực địa</span>',
        device.is_measuring
          ? '<span class="metric-badge badge-warning">Đang đo</span>'
          : '',
      ]
        .filter(Boolean)
        .join('');

      const keyBanner = oneTimeKey
        ? `
          <div class="admin-key-box">
            <div class="admin-key-warn">
              <i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i>
              <span>Khóa phần cứng mới (chỉ hiển thị đúng 1 lần):</span>
            </div>
            <div class="admin-key-row">
              <code class="mono-code">${SD.escapeHtml(oneTimeKey)}</code>
              <button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-copy-key">
                <i class="fa-solid fa-copy" aria-hidden="true"></i> Sao chép
              </button>
            </div>
          </div>
        `
        : '';

      const ownerSummary = device.owner_email
        ? `${device.owner_full_name || device.owner_email} (${device.owner_email})`
        : 'Chưa gắn chủ sở hữu';

      const bodyHtml = `
        ${keyBanner}
        <div class="admin-feedback" id="admin-drawer-feedback" role="status"></div>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-circle-info" aria-hidden="true"></i> Thông số thiết bị
          </div>
          <div class="admin-drawer-meta-grid">
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Mã thiết bị</span>
              <span class="admin-drawer-meta-value mono-code">${SD.escapeHtml(device.device_id)}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Mã ghép nối</span>
              <span class="admin-drawer-meta-value mono-code">${SD.escapeHtml(device.claim_code || '---')}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Chủ sở hữu</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(ownerSummary)}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Khóa phần cứng</span>
              <span class="admin-drawer-meta-value">${device.has_api_key ? 'Đã cấp khóa' : 'Chưa có khóa'}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Firmware / Chế độ</span>
              <span class="admin-drawer-meta-value mono-code">${SD.escapeHtml(device.firmware_version || '---')} · ${SD.escapeHtml(device.deployment_mode || 'PORTABLE')}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Trực tuyến lần cuối</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(formatDateTime(device.last_seen_at))}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Ngày gắn chủ</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(formatDateTime(device.claimed_at))}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Ngày cấp phát</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(formatDateTime(device.created_at))}</span>
            </div>
          </div>
          <div class="farmer-hint-text mono-code">
            Hiệu chuẩn: pH(${SD.escapeHtml(cfg.ph_offset ?? 0)}, ×${SD.escapeHtml(cfg.ph_scale ?? 1)}) · EC(×${SD.escapeHtml(cfg.ec_scale ?? 1)}) · Nhiệt(${SD.escapeHtml(cfg.temp_offset ?? 0)}) · Ẩm(${SD.escapeHtml(cfg.moisture_offset ?? 0)})
          </div>
        </section>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-qrcode" aria-hidden="true"></i> Mã QR ghép nối
          </div>
          <div class="admin-drawer-qr-box">
            <div class="admin-qr-svg">${svgMarkup}</div>
            <div class="admin-qr-meta">
              <p>Mã hộp: <strong class="mono-code">${SD.escapeHtml(device.claim_code || '---')}</strong></p>
              <p class="farmer-hint-text mono-code">${SD.escapeHtml(qrUri)}</p>
              <div class="admin-drawer-actions">
                <button type="button" class="btn btn-primary btn-sm" id="btn-drawer-download-qr">
                  <i class="fa-solid fa-download" aria-hidden="true"></i> Tải mã QR (.svg)
                </button>
              </div>
            </div>
          </div>
        </section>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-wrench" aria-hidden="true"></i> Thao tác nhanh
          </div>
          <div class="admin-drawer-actions">
            <button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-reset-key">
              <i class="fa-solid fa-key" aria-hidden="true"></i> Cấp lại Key
            </button>
            ${
              device.owner_user_id
                ? `<button type="button" class="btn btn-danger-outline btn-sm" id="btn-drawer-force-unbind">
                    <i class="fa-solid fa-link-slash" aria-hidden="true"></i> Gỡ chủ cưỡng chế
                  </button>`
                : ''
            }
          </div>
        </section>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-head">
            <div class="admin-drawer-section-title">
              <i class="fa-solid fa-clock-rotate-left" aria-hidden="true"></i> Nhật ký quyền sở hữu
            </div>
            <button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-refresh-logs">
              <i class="fa-solid fa-rotate" aria-hidden="true"></i> Tải lại nhật ký
            </button>
          </div>
          <div id="drawer-device-ownership-logs">
            ${renderOwnershipLogsHtml(device.ownership_logs)}
          </div>
        </section>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-list-check" aria-hidden="true"></i> Hoạt động quản trị gần đây
          </div>
          <div class="admin-activity-feed">
            ${renderActivityItemsHtml(device.recent_activities, 'Chưa có nhật ký quản trị cho thiết bị này.')}
          </div>
        </section>
      `;

      SD.adminUi.openDrawer({
        title: device.name || device.device_id,
        subtitle: device.device_id,
        badgesHtml: badges,
        bodyHtml,
        onBind: (drawerEl) => {
          drawerEl.querySelector('#btn-drawer-download-qr')?.addEventListener('click', () => {
            downloadQrSvg(svgMarkup, device.device_id);
          });
          drawerEl.querySelector('#btn-drawer-copy-key')?.addEventListener('click', async () => {
            if (!oneTimeKey) return;
            try {
              await navigator.clipboard.writeText(oneTimeKey);
              setFeedback('admin-drawer-feedback', 'Đã sao chép khóa phần cứng vào bộ nhớ tạm.', 'ok');
            } catch (_) {
              setFeedback('admin-drawer-feedback', 'Không tự sao chép được, hãy copy thủ công.', 'warn');
            }
          });
          drawerEl.querySelector('#btn-drawer-reset-key')?.addEventListener('click', () => {
            handleResetKey(device.device_id);
          });
          drawerEl.querySelector('#btn-drawer-force-unbind')?.addEventListener('click', () => {
            handleForceUnbind(device);
          });
          drawerEl.querySelector('#btn-drawer-refresh-logs')?.addEventListener('click', async () => {
            const box = drawerEl.querySelector('#drawer-device-ownership-logs');
            if (!box) return;
            box.innerHTML = '<p class="admin-empty">Đang tải lại nhật ký sở hữu…</p>';
            try {
              const logRes = await SD.authFetch(
                `/api/v1/admin/devices/${encodeURIComponent(device.device_id)}/ownership-logs`
              );
              const logs = await logRes.json().catch(() => null);
              if (!logRes.ok) {
                box.innerHTML = `<p class="admin-feedback is-err">${SD.escapeHtml(parseError(logs, 'Không thể tải nhật ký sở hữu.'))}</p>`;
                return;
              }
              box.innerHTML = renderOwnershipLogsHtml(logs);
            } catch (_) {
              box.innerHTML = '<p class="admin-feedback is-err">Lỗi kết nối khi tải nhật ký sở hữu.</p>';
            }
          });
        },
      });
    } catch (_) {
      SD.adminUi.openDrawer({
        title: deviceId,
        subtitle: 'Lỗi kết nối',
        bodyHtml: '<div class="admin-drawer-alert is-danger">Không thể kết nối máy chủ để tải chi tiết thiết bị.</div>',
      });
    }
  }

  async function handleProvisionSubmit(event) {
    event.preventDefault();
    if (!SD.isAdmin()) return;
    const deviceIdEl = getEl('admin-new-device-id');
    const nameEl = getEl('admin-new-device-name');
    const deviceId = (deviceIdEl?.value || '').trim();
    const name = (nameEl?.value || '').trim();
    if (!deviceId || !name) {
      setFeedback('admin-provision-feedback', 'Vui lòng nhập mã thiết bị và tên gọi.', 'warn');
      return;
    }

    setFeedback('admin-provision-feedback', 'Đang cấp phát thiết bị…', '');
    try {
      const res = await SD.authFetch('/api/v1/admin/devices', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ device_id: deviceId, name, issue_api_key: true }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-provision-feedback', parseError(data, 'Không thể tạo thiết bị.'), 'err');
        return;
      }
      if (deviceIdEl) deviceIdEl.value = '';
      if (nameEl) nameEl.value = '';
      setFeedback('admin-provision-feedback', `Đã tạo thiết bị ${data.device_id} thành công.`, 'ok');
      showProvisionCard(data, true);
      await Promise.all([fetchDevicesList(), fetchOverviewAndActivity()]);
    } catch (_) {
      setFeedback('admin-provision-feedback', 'Lỗi kết nối khi cấp phát thiết bị.', 'err');
    }
  }

  async function handleResetKey(deviceId) {
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 1,
      title: 'Cấp lại khóa phần cứng thiết bị',
      message: `Khóa phần cứng mới sẽ được sinh cho thiết bị ${deviceId}.`,
      impactLines: [
        'Khóa phần cứng cũ trên mạch ESP32 sẽ ngừng hoạt động ngay lập tức.',
        'Khóa mới chỉ hiển thị đúng 1 lần sau khi xác nhận; hãy nạp lại vào firmware.',
      ],
      confirmLabel: 'Cấp lại khóa ngay',
      confirmTone: 'warning',
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}/reset-key`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ regenerate_claim_code: false }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể cấp lại khóa.'), 'err');
        return;
      }
      setFeedback('admin-provision-feedback', `Đã cấp lại khóa phần cứng cho ${deviceId}.`, 'ok');
      showProvisionCard(data, true);
      await Promise.all([fetchDevicesList(), fetchOverviewAndActivity()]);
      await openDeviceDetailDrawer(deviceId, data.plain_api_key || '');
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi cấp lại khóa.', 'err');
    }
  }

  async function handleForceUnbind(device) {
    const ownerLabel = device.owner_email || `User #${device.owner_user_id}`;
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 2,
      title: 'Gỡ quyền sở hữu cưỡng chế',
      message: `Thiết bị ${device.device_id} sẽ bị tách khỏi tài khoản ${ownerLabel}.`,
      impactLines: [
        'Dừng phiên đo đang chạy và xóa hàng đợi lệnh Wi-Fi của thiết bị.',
        'Chủ sở hữu hiện tại sẽ không còn quyền điều khiển máy đo này.',
        'Hành động được ghi nhận vào nhật ký sở hữu và nhật ký kiểm toán quản trị.',
      ],
      confirmLabel: 'Gỡ chủ cưỡng chế',
      confirmTone: 'danger',
      requireReason: true,
      reasonLabel: 'Lý do gỡ quyền sở hữu',
      reasonPlaceholder: 'Ví dụ: Người dùng mất điện thoại và yêu cầu hỗ trợ kỹ thuật',
      expectedMatchText: device.device_id,
      matchLabel: `Nhập chính xác mã thiết bị «${device.device_id}» để xác nhận:`,
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(device.device_id)}/force-unbind`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ note: confirmed.reason || undefined }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể gỡ quyền sở hữu.'), 'err');
        return;
      }
      setFeedback('admin-devices-feedback', `Đã gỡ quyền sở hữu cưỡng chế máy ${device.device_id}.`, 'ok');
      await Promise.all([fetchDevicesList(), fetchOverviewAndActivity()]);
      if (SD.auth && typeof SD.auth.loadMyDevices === 'function') {
        await SD.auth.loadMyDevices();
      }
      await openDeviceDetailDrawer(device.device_id);
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi gỡ quyền sở hữu.', 'err');
    }
  }

  // -------------------------------------------------------------------------
  // Tab 3: Calibration & Test Mode
  // -------------------------------------------------------------------------

  function populateCalibrationSelect() {
    const sel = getEl('admin-cal-device');
    if (!sel) return;
    const prev = sel.value;
    if (cachedDevices.length === 0) {
      sel.innerHTML = '<option value="">Chưa có thiết bị</option>';
      return;
    }
    sel.innerHTML = cachedDevices
      .map((d) => {
        const ownerTag = d.owner_email ? ` · ${d.owner_email}` : ' · Chưa gắn chủ';
        return `<option value="${SD.escapeHtml(d.device_id)}">${SD.escapeHtml(d.device_id)}${SD.escapeHtml(ownerTag)}</option>`;
      })
      .join('');
    if (prev && cachedDevices.some((d) => d.device_id === prev)) {
      sel.value = prev;
    }
    fillCalibrationInputs(sel.value);
  }

  function fillCalibrationInputs(deviceId) {
    const dev = cachedDevices.find((d) => d.device_id === deviceId);
    const cfg = (dev && dev.calibration_config) || {};
    const setVal = (id, val, defVal) => {
      const el = getEl(id);
      if (el) el.value = val != null ? String(val) : String(defVal);
    };
    setVal('admin-cal-ph-offset', cfg.ph_offset, 0);
    setVal('admin-cal-ph-scale', cfg.ph_scale, 1);
    setVal('admin-cal-ec-scale', cfg.ec_scale, 1);
    setVal('admin-cal-temp-offset', cfg.temp_offset, 0);
    setVal('admin-cal-moisture-offset', cfg.moisture_offset, 0);
  }

  async function handleCalibrationSubmit(event) {
    event.preventDefault();
    if (!SD.isAdmin()) return;
    const deviceId = getEl('admin-cal-device')?.value;
    if (!deviceId) {
      setFeedback('admin-calibration-feedback', 'Vui lòng chọn thiết bị cần hiệu chuẩn.', 'warn');
      return;
    }

    const readNum = (id) => {
      const raw = getEl(id)?.value;
      const n = Number(raw);
      return raw !== '' && Number.isFinite(n) ? n : undefined;
    };
    const payload = {
      ph_offset: readNum('admin-cal-ph-offset'),
      ph_scale: readNum('admin-cal-ph-scale'),
      ec_scale: readNum('admin-cal-ec-scale'),
      temp_offset: readNum('admin-cal-temp-offset'),
      moisture_offset: readNum('admin-cal-moisture-offset'),
    };
    Object.keys(payload).forEach((k) => {
      if (payload[k] === undefined) delete payload[k];
    });

    setFeedback('admin-calibration-feedback', 'Đang lưu hệ số hiệu chuẩn…', '');
    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}/calibration`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-calibration-feedback', parseError(data, 'Không thể lưu hiệu chuẩn.'), 'err');
        return;
      }
      setFeedback('admin-calibration-feedback', `Đã cập nhật hệ số hiệu chuẩn cho ${deviceId}.`, 'ok');
      await Promise.all([fetchDevicesList(), fetchOverviewAndActivity()]);
    } catch (_) {
      setFeedback('admin-calibration-feedback', 'Lỗi kết nối khi lưu hiệu chuẩn.', 'err');
    }
  }

  async function handleTestMode(enabled) {
    if (!SD.isAdmin()) return;
    const deviceId = getEl('admin-cal-device')?.value;
    if (!deviceId) {
      setFeedback('admin-calibration-feedback', 'Vui lòng chọn thiết bị.', 'warn');
      return;
    }
    const sessionName = (getEl('admin-test-session')?.value || '').trim();
    const envLabel = (getEl('admin-test-label')?.value || '').trim();

    const payload = enabled
      ? {
          enabled: true,
          action: 'start_batch',
          target_sample_count: 10,
          environment_type: 'other_test',
          environment_label: envLabel || 'Mẫu thử nghiệm',
          session_name: sessionName || 'Phiên hiệu chuẩn',
        }
      : { enabled: false, release_device: true };

    setFeedback(
      'admin-calibration-feedback',
      enabled ? `Đang bật chế độ đo thử cho ${deviceId}…` : `Đang tắt đo thử và trả máy ${deviceId}…`,
      ''
    );
    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}/test-mode`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-calibration-feedback', parseError(data, 'Không thể chuyển chế độ đo thử.'), 'err');
        return;
      }
      setFeedback(
        'admin-calibration-feedback',
        enabled
          ? `Đã bật chế độ đo thử cho ${deviceId}.`
          : `Đã tắt chế độ đo thử và giải phóng ${deviceId}.`,
        'ok'
      );
      await Promise.all([fetchDevicesList(), fetchOverviewAndActivity()]);
      if (SD.auth && typeof SD.auth.loadMyDevices === 'function') {
        await SD.auth.loadMyDevices();
      }
    } catch (_) {
      setFeedback('admin-calibration-feedback', 'Lỗi kết nối khi điều khiển chế độ đo thử.', 'err');
    }
  }

  // -------------------------------------------------------------------------
  // Tab 4: Users Multi-Filter List, Create/Edit Modal & User Detail Drawer
  // -------------------------------------------------------------------------

  function buildUsersQueryString() {
    const params = new URLSearchParams();
    const q = (getEl('admin-user-search')?.value || '').trim();
    const status = (getEl('admin-user-status-filter')?.value || '').trim();
    const verified = (getEl('admin-user-verified-filter')?.value || '').trim();
    const hasDevice = (getEl('admin-user-device-filter')?.value || '').trim();
    const fromDate = (getEl('admin-user-from-date')?.value || '').trim();
    const toDate = (getEl('admin-user-to-date')?.value || '').trim();

    if (q) params.set('q', q);
    if (status) params.set('account_status', status);
    if (verified === 'true' || verified === 'false') params.set('verified', verified);
    if (hasDevice === 'true' || hasDevice === 'false') params.set('has_device', hasDevice);
    if (fromDate) params.set('registered_from', fromDate);
    if (toDate) params.set('registered_to', toDate);

    const qs = params.toString();
    return qs ? `?${qs}` : '';
  }

  function renderUsersTable() {
    const tbody = getEl('admin-users-tbody');
    if (!tbody) return;
    if (cachedUsers.length === 0) {
      tbody.innerHTML =
        '<tr><td colspan="5" class="admin-empty">Không tìm thấy tài khoản nào phù hợp bộ lọc.</td></tr>';
      return;
    }
    tbody.innerHTML = cachedUsers
      .map((u) => {
        const phoneSub = u.phone ? ` · ${u.phone}` : '';
        const staffTag = u.role && u.role !== 'USER' ? ` ${renderRoleBadge(u.role)}` : '';
        return `
          <tr class="admin-clickable-row" data-user-row="${SD.escapeHtml(u.id)}">
            <td>
              <div class="admin-badges-inline">
                <strong>${SD.escapeHtml(u.full_name || u.email)}</strong>
                ${staffTag}
              </div>
              <div class="log-loc-sub">${SD.escapeHtml(u.email)}${SD.escapeHtml(phoneSub)}</div>
            </td>
            <td>
              <div class="admin-badges-inline">
                ${renderAccountStatusBadge(u)}
                ${renderVerificationBadges(u)}
              </div>
            </td>
            <td class="tabular-nums">${SD.escapeHtml(u.owned_device_count ?? 0)}</td>
            <td class="tabular-nums">${SD.escapeHtml(formatDateOnly(u.created_at))}</td>
            <td>
              <button type="button" class="btn btn-secondary btn-sm" data-admin-action="user-detail" data-user-id="${SD.escapeHtml(u.id)}">
                Chi tiết
              </button>
            </td>
          </tr>
        `;
      })
      .join('');
  }

  async function fetchUsersList() {
    if (!SD.hasRole(['SUPER_ADMIN', 'ADMIN'])) return;
    setFeedback('admin-users-feedback', '', '');
    try {
      const res = await SD.authFetch(`/api/v1/admin/users${buildUsersQueryString()}`);
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-users-feedback', parseError(data, 'Không thể tải danh sách tài khoản.'), 'err');
        return;
      }
      cachedUsers = Array.isArray(data) ? data : [];
      renderUsersTable();
    } catch (_) {
      setFeedback('admin-users-feedback', 'Lỗi kết nối khi tải danh sách tài khoản.', 'err');
    }
  }

  function resetUserFilters() {
    const ids = [
      'admin-user-search',
      'admin-user-status-filter',
      'admin-user-verified-filter',
      'admin-user-device-filter',
      'admin-user-from-date',
      'admin-user-to-date',
    ];
    ids.forEach((id) => {
      const el = getEl(id);
      if (el) el.value = '';
    });
  }

  async function openUserDetailDrawer(userId) {
    if (!userId || !SD.adminUi || !SD.hasRole(['SUPER_ADMIN', 'ADMIN'])) return;
    SD.adminUi.openDrawer({
      title: `Tài khoản #${userId}`,
      subtitle: 'Đang tải hồ sơ tài khoản…',
      bodyHtml: '<p class="admin-empty">Đang tải chi tiết tài khoản…</p>',
    });

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(userId)}`);
      const user = await res.json().catch(() => null);
      if (!res.ok || !user) {
        SD.adminUi.openDrawer({
          title: `Tài khoản #${userId}`,
          subtitle: 'Không thể tải dữ liệu',
          bodyHtml: `<div class="admin-drawer-alert is-danger">${SD.escapeHtml(parseError(user, 'Không tìm thấy tài khoản.'))}</div>`,
        });
        return;
      }

      const me = SD.getCurrentUser();
      const myRole = SD.getUserRole();
      const isSelf = Boolean(me && me.id === user.id);
      const isProtectedTarget = myRole === 'ADMIN' && (user.role === 'ADMIN' || user.role === 'SUPER_ADMIN');
      const status = String(user.account_status || (user.is_active === false ? 'SUSPENDED' : 'ACTIVE')).toUpperCase();
      const isDeleted = status === 'DELETED';
      const isLocked = !isDeleted && (status === 'SUSPENDED' || status === 'BANNED' || !user.is_active);

      const badgesHtml = [
        renderRoleBadge(user.role),
        renderAccountStatusBadge(user),
        renderVerificationBadges(user),
      ].join('');

      let lockBannerHtml = '';
      if (isLocked) {
        const untilLine =
          status === 'SUSPENDED' && user.suspended_until
            ? `<div>Tự động mở lại lúc: <strong>${SD.escapeHtml(formatDateTime(user.suspended_until))}</strong></div>`
            : status === 'SUSPENDED'
              ? '<div>Thời hạn tạm khóa: <strong>Cho đến khi mở khóa thủ công</strong></div>'
              : '<div>Trạng thái: <strong>Khóa vĩnh viễn</strong></div>';
        const reasonLine = user.lock_reason
          ? `<div>Lý do khóa: ${SD.escapeHtml(user.lock_reason)}</div>`
          : '';
        lockBannerHtml = `
          <div class="admin-drawer-alert ${status === 'BANNED' ? 'is-danger' : 'is-warning'}">
            <strong>Tài khoản đang bị hạn chế truy cập</strong>
            ${untilLine}
            ${reasonLine}
          </div>
        `;
      }

      const ownedDevices = Array.isArray(user.owned_devices) ? user.owned_devices : [];
      const devicesListHtml =
        ownedDevices.length > 0
          ? `<ul class="admin-drawer-device-list">${ownedDevices
              .map(
                (dev) => `
              <li class="admin-drawer-device-item">
                <div>
                  <strong class="mono-code">${SD.escapeHtml(dev.device_id)}</strong>
                  <div class="log-loc-sub">${SD.escapeHtml(dev.name || '')}</div>
                </div>
                <div class="admin-badges-inline">
                  ${
                    dev.is_online
                      ? '<span class="metric-badge badge-optimal">Trực tuyến</span>'
                      : '<span class="metric-badge badge-neutral">Ngoại tuyến</span>'
                  }
                  <button type="button" class="btn btn-secondary btn-sm" data-drawer-open-device="${SD.escapeHtml(dev.device_id)}">Xem máy</button>
                </div>
              </li>
            `
              )
              .join('')}</ul>`
          : '<p class="admin-empty">Chưa sở hữu thiết bị nào.</p>';

      let actionsSectionHtml = '';
      if (isDeleted) {
        const deletedAtNote = user.deleted_at
          ? ` Thời điểm xóa: <strong>${SD.escapeHtml(formatDateTime(user.deleted_at))}</strong>.`
          : '';
        actionsSectionHtml = `
          <section class="admin-drawer-section">
            <div class="admin-drawer-alert">
              Tài khoản này đã được xóa và ẩn danh hóa PII.${deletedAtNote}
            </div>
          </section>
        `;
      } else if (isProtectedTarget) {
        actionsSectionHtml = `
          <section class="admin-drawer-section">
            <div class="admin-drawer-alert is-warning">
              Chỉ Siêu quản trị viên (SUPER_ADMIN) mới có quyền thao tác lên tài khoản quản trị.
            </div>
          </section>
        `;
      } else {
        const resetChannelSelect = user.phone
          ? `
            <select id="drawer-reset-channel" class="geo-select" aria-label="Kênh gửi OTP đặt lại mật khẩu">
              <option value="email">Qua Email</option>
              <option value="sms">Qua SMS</option>
            </select>
          `
          : `
            <select id="drawer-reset-channel" class="geo-select" aria-label="Kênh gửi OTP đặt lại mật khẩu">
              <option value="email">Qua Email</option>
            </select>
          `;

        const lockButtons = [];
        if (!isSelf) {
          if (isLocked) {
            lockButtons.push(
              '<button type="button" class="btn btn-primary btn-sm" id="btn-drawer-unlock-user"><i class="fa-solid fa-lock-open" aria-hidden="true"></i> Mở khóa tài khoản</button>'
            );
          } else {
            lockButtons.push(
              '<button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-suspend-user"><i class="fa-solid fa-hourglass-half" aria-hidden="true"></i> Khóa tạm thời</button>'
            );
          }
          if (status !== 'BANNED') {
            lockButtons.push(
              '<button type="button" class="btn btn-danger-outline btn-sm" id="btn-drawer-ban-user"><i class="fa-solid fa-ban" aria-hidden="true"></i> Khóa vĩnh viễn</button>'
            );
          }
        }

        const promoteBtn =
          myRole === 'SUPER_ADMIN' && !isSelf
            ? '<button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-change-role"><i class="fa-solid fa-user-shield" aria-hidden="true"></i> Phân quyền</button>'
            : '';

        const forceLogoutBtn = !isSelf
          ? '<button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-force-logout"><i class="fa-solid fa-right-from-bracket" aria-hidden="true"></i> Buộc đăng xuất</button>'
          : '';

        const deleteUserBtn =
          myRole === 'SUPER_ADMIN' && !isSelf && status !== 'DELETED'
            ? '<button type="button" class="btn btn-danger btn-sm" id="btn-drawer-delete-user"><i class="fa-solid fa-trash-can" aria-hidden="true"></i> Xóa tài khoản</button>'
            : '';

        actionsSectionHtml = `
          <section class="admin-drawer-section">
            <div class="admin-drawer-section-title">
              <i class="fa-solid fa-screwdriver-wrench" aria-hidden="true"></i> Thao tác tài khoản
            </div>
            <div class="admin-drawer-actions">
              <button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-edit-user">
                <i class="fa-solid fa-pen" aria-hidden="true"></i> Chỉnh sửa hồ sơ
              </button>
              ${promoteBtn}
              ${forceLogoutBtn}
              ${lockButtons.join('')}
              ${deleteUserBtn}
            </div>

            <div class="admin-drawer-inline-control">
              <div class="admin-drawer-verify-row">
                <label class="admin-checkbox-row">
                  <input type="checkbox" id="drawer-verify-email" ${user.email_verified ? 'checked' : ''} />
                  <span>Email đã xác thực</span>
                </label>
                <label class="admin-checkbox-row">
                  <input type="checkbox" id="drawer-verify-phone" ${user.phone_verified ? 'checked' : ''} ${user.phone ? '' : 'disabled'} />
                  <span>SĐT đã xác thực</span>
                </label>
              </div>
              <button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-verify-user">
                <i class="fa-solid fa-circle-check" aria-hidden="true"></i> Xác minh thủ công
              </button>
            </div>

            <div class="admin-drawer-inline-control">
              ${resetChannelSelect}
              <button type="button" class="btn btn-secondary btn-sm" id="btn-drawer-send-reset">
                <i class="fa-solid fa-key" aria-hidden="true"></i> Gửi đặt lại mật khẩu
              </button>
            </div>
          </section>
        `;
      }

      const bodyHtml = `
        ${lockBannerHtml}
        <div class="admin-feedback" id="admin-drawer-feedback" role="status"></div>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-id-card" aria-hidden="true"></i> Hồ sơ người dùng
          </div>
          <div class="admin-drawer-meta-grid">
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Họ và tên</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(user.full_name || '---')}</span>
            </div>
            <div class="admin-drawer-meta-item admin-drawer-meta-item-full">
              <span class="admin-drawer-meta-label">Email</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(user.email)}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Số điện thoại</span>
              <span class="admin-drawer-meta-value mono-code">${SD.escapeHtml(user.phone || 'Chưa cập nhật')}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Ngày đăng ký</span>
              <span class="admin-drawer-meta-value">${SD.escapeHtml(formatDateTime(user.created_at))}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Số vườn / Vùng canh tác</span>
              <span class="admin-drawer-meta-value tabular-nums">${SD.escapeHtml(user.farm_count ?? 0)}</span>
            </div>
            <div class="admin-drawer-meta-item">
              <span class="admin-drawer-meta-label">Số mẫu đo đất</span>
              <span class="admin-drawer-meta-value tabular-nums">${SD.escapeHtml(user.telemetry_count ?? 0)}</span>
            </div>
          </div>
        </section>

        ${actionsSectionHtml}

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-microchip" aria-hidden="true"></i> Thiết bị đang sở hữu (${SD.escapeHtml(ownedDevices.length)})
          </div>
          ${devicesListHtml}
        </section>

        <section class="admin-drawer-section">
          <div class="admin-drawer-section-title">
            <i class="fa-solid fa-clock-rotate-left" aria-hidden="true"></i> Lịch sử hoạt động của tài khoản
          </div>
          <div class="admin-activity-feed">
            ${renderActivityItemsHtml(user.recent_activities, 'Chưa có lịch sử hoạt động cho tài khoản này.')}
          </div>
        </section>
      `;

      SD.adminUi.openDrawer({
        title: user.full_name || user.email,
        subtitle: `${user.email}${user.phone ? ` · ${user.phone}` : ''}`,
        badgesHtml,
        bodyHtml,
        onBind: (drawerEl) => {
          drawerEl.querySelector('#btn-drawer-edit-user')?.addEventListener('click', () => {
            openUserModal('edit-user', user);
          });
          drawerEl.querySelector('#btn-drawer-change-role')?.addEventListener('click', () => {
            openRoleModal(user);
          });
          drawerEl.querySelector('#btn-drawer-verify-user')?.addEventListener('click', () => {
            const nextEmailVerified = Boolean(drawerEl.querySelector('#drawer-verify-email')?.checked);
            const phoneCheckbox = drawerEl.querySelector('#drawer-verify-phone');
            const nextPhoneVerified = user.phone && phoneCheckbox ? Boolean(phoneCheckbox.checked) : null;
            handleManualVerifyUser(user, nextEmailVerified, nextPhoneVerified);
          });
          drawerEl.querySelector('#btn-drawer-send-reset')?.addEventListener('click', () => {
            const channel = drawerEl.querySelector('#drawer-reset-channel')?.value || 'email';
            handleSendResetPassword(user, channel);
          });
          drawerEl.querySelector('#btn-drawer-force-logout')?.addEventListener('click', () => {
            handleForceLogoutUser(user);
          });
          drawerEl.querySelector('#btn-drawer-suspend-user')?.addEventListener('click', () => {
            handleSuspendUser(user);
          });
          drawerEl.querySelector('#btn-drawer-ban-user')?.addEventListener('click', () => {
            handleBanUser(user);
          });
          drawerEl.querySelector('#btn-drawer-unlock-user')?.addEventListener('click', () => {
            handleUnlockUser(user);
          });
          drawerEl.querySelector('#btn-drawer-delete-user')?.addEventListener('click', () => {
            handleDeleteUser(user);
          });
          drawerEl.querySelectorAll('button[data-drawer-open-device]').forEach((btn) => {
            btn.addEventListener('click', () => {
              const devId = btn.getAttribute('data-drawer-open-device');
              if (devId) openDeviceDetailDrawer(devId);
            });
          });
        },
      });
    } catch (_) {
      SD.adminUi.openDrawer({
        title: `Tài khoản #${userId}`,
        subtitle: 'Lỗi kết nối',
        bodyHtml: '<div class="admin-drawer-alert is-danger">Không thể kết nối máy chủ để tải hồ sơ tài khoản.</div>',
      });
    }
  }

  async function refreshAfterUserMutation(userId) {
    const tasks = [fetchOverviewAndActivity(), fetchUsersList()];
    if (SD.hasRole(['SUPER_ADMIN'])) {
      tasks.push(fetchAdminsList());
    }
    await Promise.all(tasks);
    if (userId) {
      await openUserDetailDrawer(userId);
    }
  }

  async function handleManualVerifyUser(user, emailVerified, phoneVerified) {
    const emailUnchanged = Boolean(emailVerified) === Boolean(user.email_verified);
    const phoneUnchanged =
      phoneVerified === null || Boolean(phoneVerified) === Boolean(user.phone_verified);
    if (emailUnchanged && phoneUnchanged) {
      setFeedback(
        'admin-drawer-feedback',
        'Chưa có thay đổi nào ở trạng thái xác thực. Hãy tích chọn Email hoặc SĐT trước khi lưu.',
        'warn'
      );
      return;
    }

    const payload = { email_verified: emailVerified };
    const impacts = [`Email (${user.email}): ${emailVerified ? 'Đánh dấu ĐÃ xác thực' : 'Gỡ xác thực'}`];
    if (user.phone && phoneVerified !== null) {
      payload.phone_verified = phoneVerified;
      impacts.push(`SĐT (${user.phone}): ${phoneVerified ? 'Đánh dấu ĐÃ xác thực' : 'Gỡ xác thực'}`);
    }

    const confirmed = await SD.adminUi.confirmDanger({
      tier: 1,
      title: 'Cập nhật xác minh thủ công',
      message: `Xác nhận thay đổi trạng thái xác thực cho tài khoản ${user.email}.`,
      impactLines: impacts,
      confirmLabel: 'Lưu xác minh',
      confirmTone: 'primary',
      showReason: true,
      reasonLabel: 'Ghi chú kiểm toán (tùy chọn)',
      reasonPlaceholder: 'Ví dụ: Đã đối chiếu thông tin người dùng qua điện thoại',
    });
    if (!confirmed.confirmed) return;
    if (confirmed.reason) payload.reason = confirmed.reason;

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/verify`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể cập nhật trạng thái xác minh.'), 'err');
        return;
      }
      await refreshAfterUserMutation(user.id);
      setFeedback('admin-drawer-feedback', 'Đã cập nhật trạng thái xác minh thủ công.', 'ok');
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi cập nhật xác minh.', 'err');
    }
  }

  async function handleSendResetPassword(user, channel) {
    const safeChannel = channel === 'sms' && user.phone ? 'sms' : 'email';
    const dest = safeChannel === 'sms' ? user.phone : user.email;
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 1,
      title: 'Gửi mã đặt lại mật khẩu',
      message: `Hệ thống sẽ tạo mã OTP 6 số (hiệu lực 5 phút) và gửi tới ${dest}.`,
      impactLines: [
        `Kênh gửi: ${safeChannel === 'sms' ? 'Tin nhắn SMS' : 'Email kèm đường dẫn đặt lại mật khẩu Web'}.`,
        'Hành động sẽ được ghi vào nhật ký quản trị (giới hạn 60 giây giữa các lần gửi).',
      ],
      confirmLabel: 'Gửi mã đặt lại',
      confirmTone: 'primary',
      showReason: true,
      reasonLabel: 'Lý do hỗ trợ (tùy chọn)',
      reasonPlaceholder: 'Ví dụ: Hỗ trợ khách hàng quên mật khẩu',
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/send-reset-password`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          channel: safeChannel,
          reason: confirmed.reason || undefined,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể gửi mã đặt lại mật khẩu.'), 'err');
        return;
      }
      await refreshAfterUserMutation(user.id);
      setFeedback(
        'admin-drawer-feedback',
        data && data.message ? data.message : `Đã gửi mã đặt lại mật khẩu qua ${safeChannel.toUpperCase()}.`,
        'ok'
      );
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi gửi đặt lại mật khẩu.', 'err');
    }
  }

  async function handleForceLogoutUser(user) {
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 1,
      title: 'Buộc đăng xuất tất cả thiết bị',
      message: `Mọi phiên đăng nhập Web và Mobile của ${user.email} sẽ bị thu hồi ngay lập tức.`,
      impactLines: [
        'Tài khoản vẫn ở trạng thái hoạt động và người dùng có thể đăng nhập lại.',
        'Các JWT cũ sẽ bị từ chối ngay do token_version tăng lên.',
      ],
      confirmLabel: 'Buộc đăng xuất',
      confirmTone: 'warning',
      showReason: true,
      reasonLabel: 'Lý do thực hiện (tùy chọn)',
      reasonPlaceholder: 'Ví dụ: Nghi ngờ lộ phiên đăng nhập trên thiết bị lạ',
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/force-logout`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: confirmed.reason || undefined }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể buộc đăng xuất tài khoản.'), 'err');
        return;
      }
      await refreshAfterUserMutation(user.id);
      setFeedback('admin-drawer-feedback', 'Đã buộc đăng xuất toàn bộ thiết bị của tài khoản.', 'ok');
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi buộc đăng xuất.', 'err');
    }
  }

  async function handleSuspendUser(user) {
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 1,
      title: 'Khóa tạm thời tài khoản',
      message: `Tài khoản ${user.email} sẽ bị tạm ngưng quyền đăng nhập và thu hồi toàn bộ phiên hiện tại.`,
      impactLines: [
        'Người dùng bị đăng xuất ngay lập tức khỏi ứng dụng Web và Mobile.',
        'Nếu chọn thời hạn, tài khoản sẽ tự mở khóa khi hết hạn; JWT cũ vẫn bị thu hồi vĩnh viễn.',
      ],
      confirmLabel: 'Xác nhận tạm khóa',
      confirmTone: 'warning',
      showDurationPicker: true,
      requireReason: true,
      reasonLabel: 'Lý do tạm khóa',
      reasonPlaceholder: 'Nhập lý do tạm khóa (tối thiểu 3 ký tự)',
    });
    if (!confirmed.confirmed) return;

    const payload = { reason: confirmed.reason };
    if (confirmed.durationHours != null) {
      payload.duration_hours = confirmed.durationHours;
    }

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/suspend`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể tạm khóa tài khoản.'), 'err');
        return;
      }
      await refreshAfterUserMutation(user.id);
      setFeedback('admin-drawer-feedback', 'Đã tạm khóa tài khoản thành công.', 'ok');
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi tạm khóa tài khoản.', 'err');
    }
  }

  async function handleBanUser(user) {
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 2,
      title: 'Khóa vĩnh viễn tài khoản',
      message: `Bạn sắp khóa vĩnh viễn tài khoản ${user.email}.`,
      impactLines: [
        'Tài khoản bị khóa vĩnh viễn và không tự động mở lại.',
        'Toàn bộ phiên đăng nhập bị thu hồi ngay lập tức.',
        'Chỉ quản trị viên đủ thẩm quyền mới có thể mở khóa thủ công sau này.',
      ],
      confirmLabel: 'Khóa vĩnh viễn',
      confirmTone: 'danger',
      requireReason: true,
      reasonLabel: 'Lý do khóa vĩnh viễn',
      reasonPlaceholder: 'Ghi rõ vi phạm hoặc lý do khóa vĩnh viễn (tối thiểu 3 ký tự)',
      expectedMatchText: user.email,
      matchLabel: `Nhập chính xác email «${user.email}» để xác nhận khóa vĩnh viễn:`,
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/ban`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: confirmed.reason }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể khóa vĩnh viễn tài khoản.'), 'err');
        return;
      }
      await refreshAfterUserMutation(user.id);
      setFeedback('admin-drawer-feedback', 'Đã khóa vĩnh viễn tài khoản.', 'ok');
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi khóa vĩnh viễn tài khoản.', 'err');
    }
  }

  async function handleUnlockUser(user) {
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 1,
      title: 'Mở khóa tài khoản',
      message: `Khôi phục trạng thái hoạt động bình thường cho ${user.email}.`,
      impactLines: [
        'Tài khoản được chuyển về trạng thái ACTIVE và xóa lý do khóa hiện tại.',
        'Người dùng cần đăng nhập lại để nhận phiên mới.',
      ],
      confirmLabel: 'Mở khóa ngay',
      confirmTone: 'primary',
      showReason: true,
      reasonLabel: 'Ghi chú mở khóa (tùy chọn)',
      reasonPlaceholder: 'Ví dụ: Đã xác minh xử lý xong khiếu nại',
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/unlock`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reason: confirmed.reason || undefined }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể mở khóa tài khoản.'), 'err');
        return;
      }
      await refreshAfterUserMutation(user.id);
      setFeedback('admin-drawer-feedback', 'Đã mở khóa tài khoản thành công.', 'ok');
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi mở khóa tài khoản.', 'err');
    }
  }

  async function handleDeleteUser(user) {
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 2,
      title: 'Xóa vĩnh viễn & ẩn danh hóa tài khoản',
      message: `Bạn sắp xóa vĩnh viễn và ẩn danh hóa toàn bộ dữ liệu cá nhân của tài khoản ${user.email}.`,
      impactLines: [
        'Tự động gỡ kết nối toàn bộ thiết bị ESP32 đang gắn về kho.',
        'Xóa sạch PII (email, SĐT, họ tên, mật khẩu, liên kết Google) và giải phóng để đăng ký lại.',
        'Xóa sạch toàn bộ vườn, lô, tọa độ GPS, bản ghi đo và chẩn đoán AI của tài khoản.',
        'Hành động không thể hoàn tác.',
      ],
      confirmLabel: 'Xóa vĩnh viễn tài khoản',
      confirmTone: 'danger',
      requireReason: true,
      reasonLabel: 'Lý do xóa tài khoản (bắt buộc)',
      reasonPlaceholder: 'Ví dụ: Xóa theo yêu cầu của khách hàng theo Nghị định 13/2023/NĐ-CP',
      expectedMatchText: user.email,
      matchLabel: 'Nhập chính xác email tài khoản để xác nhận xóa',
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(user.id)}/delete`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          reason: confirmed.reason,
          keep_anonymized_soil_data: false,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-drawer-feedback', parseError(data, 'Không thể xóa tài khoản.'), 'err');
        return;
      }
      SD.adminUi.closeDrawer();
      const tasks = [fetchOverviewAndActivity(), fetchUsersList()];
      if (SD.hasRole(['SUPER_ADMIN'])) {
        tasks.push(fetchAdminsList());
      }
      await Promise.all(tasks);
      setFeedback(
        'admin-users-feedback',
        (data && data.message) || `Đã xóa vĩnh viễn và ẩn danh hóa tài khoản ${user.email}.`,
        'ok'
      );
    } catch (_) {
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi xóa tài khoản.', 'err');
    }
  }

  // -------------------------------------------------------------------------
  // Tab 5: Admins & Roles (SUPER_ADMIN only) + Permission Matrix
  // -------------------------------------------------------------------------

  function renderAdminsTable() {
    const tbody = getEl('admin-admins-tbody');
    if (!tbody) return;
    if (cachedAdmins.length === 0) {
      tbody.innerHTML = '<tr><td colspan="4" class="admin-empty">Chưa có nhân sự quản trị nào.</td></tr>';
      return;
    }
    const me = SD.getCurrentUser();
    tbody.innerHTML = cachedAdmins
      .map((staff) => {
        const isSelf = Boolean(me && me.id === staff.id);
        const phoneSub = staff.phone ? ` · ${staff.phone}` : '';
        const roleBtn = isSelf
          ? '<span class="log-loc-sub">Đang đăng nhập</span>'
          : `<button type="button" class="btn btn-secondary btn-sm" data-admin-action="change-role" data-user-id="${SD.escapeHtml(staff.id)}">Đổi vai trò</button>`;
        return `
          <tr class="admin-clickable-row" data-staff-row="${SD.escapeHtml(staff.id)}">
            <td>
              <strong>${SD.escapeHtml(staff.full_name || staff.email)}</strong>
              <div class="log-loc-sub">${SD.escapeHtml(staff.email)}${SD.escapeHtml(phoneSub)}</div>
            </td>
            <td>${renderRoleBadge(staff.role)}</td>
            <td>${renderAccountStatusBadge(staff)}</td>
            <td>
              <div class="raw-actions-group">
                ${roleBtn}
                <button type="button" class="btn btn-secondary btn-sm" data-admin-action="user-detail" data-user-id="${SD.escapeHtml(staff.id)}">Chi tiết</button>
              </div>
            </td>
          </tr>
        `;
      })
      .join('');
  }

  function renderRolesMatrix() {
    const tbody = getEl('admin-roles-matrix-tbody');
    if (!tbody) return;
    if (!Array.isArray(cachedRolesMatrix) || cachedRolesMatrix.length === 0) {
      tbody.innerHTML = '<tr><td colspan="8" class="admin-empty">Chưa có dữ liệu ma trận phân quyền.</td></tr>';
      return;
    }
    tbody.innerHTML = cachedRolesMatrix
      .map((item) => {
        const perms = item.permissions || {};
        const permCells = PERMISSION_KEYS.map((key) =>
          perms[key]
            ? '<td><i class="fa-solid fa-circle-check admin-perm-yes" aria-label="Có quyền"></i></td>'
            : '<td><i class="fa-solid fa-minus admin-perm-no" aria-label="Không có quyền"></i></td>'
        ).join('');
        return `
          <tr>
            <td>
              ${renderRoleBadge(item.role)}
              <div class="log-loc-sub mono-code">${SD.escapeHtml(item.role)}</div>
            </td>
            <td>${SD.escapeHtml(item.description || item.label || '')}</td>
            ${permCells}
          </tr>
        `;
      })
      .join('');
  }

  async function fetchAdminsList() {
    if (!SD.hasRole(['SUPER_ADMIN'])) return;
    setFeedback('admin-admins-feedback', '', '');
    try {
      const [staffRes, matrixRes] = await Promise.all([
        SD.authFetch('/api/v1/admin/admins'),
        SD.authFetch('/api/v1/admin/roles-matrix'),
      ]);
      if (staffRes.ok) {
        const staff = await staffRes.json();
        cachedAdmins = Array.isArray(staff) ? staff : [];
        renderAdminsTable();
      } else {
        const err = await staffRes.json().catch(() => null);
        setFeedback('admin-admins-feedback', parseError(err, 'Không thể tải danh sách nhân sự quản trị.'), 'err');
      }
      if (matrixRes.ok) {
        const matrix = await matrixRes.json();
        cachedRolesMatrix = Array.isArray(matrix) ? matrix : [];
        renderRolesMatrix();
      }
    } catch (_) {
      setFeedback('admin-admins-feedback', 'Lỗi kết nối khi tải dữ liệu phân quyền.', 'err');
    }
  }

  // -------------------------------------------------------------------------
  // Modals: Create/Edit User & Create Staff + Role Picker Modal
  // -------------------------------------------------------------------------

  function closeUserModal() {
    const modal = getEl('admin-user-modal');
    const errEl = getEl('admin-user-modal-error');
    const form = getEl('admin-user-modal-form');
    userModalState = null;
    if (modal) modal.hidden = true;
    if (errEl) errEl.textContent = '';
    if (form) form.reset();
  }

  function openUserModal(mode, user) {
    const modal = getEl('admin-user-modal');
    if (!modal) return;
    userModalState = { mode, user: user || null };

    const titleEl = getEl('admin-user-modal-title');
    const subEl = getEl('admin-user-modal-subtitle');
    const nameEl = getEl('admin-modal-full-name');
    const emailEl = getEl('admin-modal-email');
    const phoneEl = getEl('admin-modal-phone');
    const passWrap = getEl('admin-modal-password-wrap');
    const passEl = getEl('admin-modal-password');
    const roleWrap = getEl('admin-modal-role-wrap');
    const roleEl = getEl('admin-modal-role');
    const autoVerifyWrap = getEl('admin-modal-autoverify-wrap');
    const autoVerifyEl = getEl('admin-modal-autoverify');
    const submitBtn = getEl('btn-admin-user-modal-submit');
    const errEl = getEl('admin-user-modal-error');

    if (errEl) errEl.textContent = '';

    if (mode === 'edit-user' && user) {
      if (titleEl) titleEl.textContent = 'Chỉnh sửa hồ sơ tài khoản';
      if (subEl) subEl.textContent = `Cập nhật thông tin cho ${user.email}. Để trống SĐT để xóa số điện thoại.`;
      if (nameEl) nameEl.value = user.full_name || '';
      if (emailEl) emailEl.value = user.email || '';
      if (phoneEl) phoneEl.value = user.phone || '';
      if (passWrap) passWrap.hidden = true;
      if (passEl) {
        passEl.value = '';
        passEl.required = false;
      }
      if (roleWrap) roleWrap.hidden = true;
      if (autoVerifyWrap) autoVerifyWrap.hidden = true;
      if (submitBtn) submitBtn.textContent = 'Lưu thay đổi';
    } else if (mode === 'create-staff') {
      if (titleEl) titleEl.textContent = 'Thêm nhân sự quản trị';
      if (subEl) subEl.textContent = 'Tạo tài khoản nhân sự với vai trò Kỹ thuật viên, Quản trị viên hoặc Siêu quản trị.';
      if (nameEl) nameEl.value = '';
      if (emailEl) emailEl.value = '';
      if (phoneEl) phoneEl.value = '';
      if (passWrap) passWrap.hidden = false;
      if (passEl) {
        passEl.value = '';
        passEl.required = true;
      }
      if (roleWrap) roleWrap.hidden = false;
      if (roleEl) roleEl.value = 'TECHNICIAN';
      if (autoVerifyWrap) autoVerifyWrap.hidden = true;
      if (submitBtn) submitBtn.textContent = 'Tạo nhân sự';
    } else {
      if (titleEl) titleEl.textContent = 'Tạo tài khoản người dùng';
      if (subEl) subEl.textContent = 'Tạo tài khoản nông dân / chủ vườn mới (vai trò Người dùng).';
      if (nameEl) nameEl.value = '';
      if (emailEl) emailEl.value = '';
      if (phoneEl) phoneEl.value = '';
      if (passWrap) passWrap.hidden = false;
      if (passEl) {
        passEl.value = '';
        passEl.required = true;
      }
      if (roleWrap) roleWrap.hidden = true;
      if (autoVerifyWrap) autoVerifyWrap.hidden = false;
      if (autoVerifyEl) autoVerifyEl.checked = true;
      if (submitBtn) submitBtn.textContent = 'Tạo tài khoản';
    }

    modal.hidden = false;
    window.setTimeout(() => nameEl?.focus(), 40);
  }

  async function handleUserModalSubmit(event) {
    event.preventDefault();
    if (!userModalState) return;

    const errEl = getEl('admin-user-modal-error');
    const submitBtn = getEl('btn-admin-user-modal-submit');
    const fullName = (getEl('admin-modal-full-name')?.value || '').trim();
    const email = (getEl('admin-modal-email')?.value || '').trim();
    const phoneRaw = (getEl('admin-modal-phone')?.value || '').trim();
    const password = getEl('admin-modal-password')?.value || '';
    const role = getEl('admin-modal-role')?.value || 'TECHNICIAN';
    const autoVerifyEmail = Boolean(getEl('admin-modal-autoverify')?.checked);

    if (!fullName || !email) {
      if (errEl) errEl.textContent = 'Vui lòng nhập đầy đủ họ tên và email.';
      return;
    }

    const { mode, user } = userModalState;
    if (mode !== 'edit-user' && password.length < 8) {
      if (errEl) errEl.textContent = 'Mật khẩu khởi tạo phải có ít nhất 8 ký tự.';
      return;
    }

    if (errEl) errEl.textContent = '';
    if (submitBtn) submitBtn.disabled = true;

    try {
      let url = '/api/v1/admin/users';
      let method = 'POST';
      let body;

      if (mode === 'edit-user' && user) {
        url = `/api/v1/admin/users/${encodeURIComponent(user.id)}`;
        method = 'PATCH';
        body = {
          full_name: fullName,
          email,
          phone: phoneRaw,
        };
      } else if (mode === 'create-staff') {
        url = '/api/v1/admin/admins';
        method = 'POST';
        body = {
          full_name: fullName,
          email,
          phone: phoneRaw || null,
          password,
          role,
        };
      } else {
        body = {
          full_name: fullName,
          email,
          phone: phoneRaw || null,
          password,
          auto_verify_email: autoVerifyEmail,
        };
      }

      const res = await SD.authFetch(url, {
        method,
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        if (errEl) errEl.textContent = parseError(data, 'Không thể lưu thông tin tài khoản.');
        return;
      }

      closeUserModal();
      if (mode === 'edit-user' && user) {
        await refreshAfterUserMutation(user.id);
        setFeedback('admin-drawer-feedback', 'Đã cập nhật hồ sơ tài khoản.', 'ok');
      } else if (mode === 'create-staff') {
        setFeedback('admin-admins-feedback', `Đã tạo nhân sự quản trị ${data.email}.`, 'ok');
        await Promise.all([fetchAdminsList(), fetchUsersList(), fetchOverviewAndActivity()]);
      } else {
        setFeedback('admin-users-feedback', `Đã tạo tài khoản người dùng ${data.email}.`, 'ok');
        await Promise.all([fetchUsersList(), fetchOverviewAndActivity()]);
      }
    } catch (_) {
      if (errEl) errEl.textContent = 'Lỗi kết nối máy chủ. Vui lòng thử lại.';
    } finally {
      if (submitBtn) submitBtn.disabled = false;
    }
  }

  function closeRoleModal() {
    const modal = getEl('admin-role-modal');
    const errEl = getEl('admin-role-modal-error');
    roleModalTarget = null;
    if (modal) modal.hidden = true;
    if (errEl) errEl.textContent = '';
  }

  function openRoleModal(user) {
    if (!user || !SD.hasRole(['SUPER_ADMIN'])) return;
    const modal = getEl('admin-role-modal');
    const subEl = getEl('admin-role-modal-subtitle');
    const sel = getEl('admin-role-select');
    const errEl = getEl('admin-role-modal-error');
    if (!modal || !sel) return;

    roleModalTarget = user;
    if (subEl) {
      subEl.textContent = `Tài khoản: ${user.full_name || user.email} (${user.email}) · Vai trò hiện tại: ${ROLE_LABELS[user.role] || user.role}`;
    }
    sel.value = user.role || 'USER';
    if (errEl) errEl.textContent = '';
    modal.hidden = false;
    window.setTimeout(() => sel.focus(), 40);
  }

  async function handleRoleModalSubmit(event) {
    event.preventDefault();
    if (!roleModalTarget) return;
    const target = roleModalTarget;
    const nextRole = getEl('admin-role-select')?.value || '';
    const errEl = getEl('admin-role-modal-error');

    if (!nextRole || nextRole === target.role) {
      if (errEl) errEl.textContent = 'Vui lòng chọn một vai trò khác với vai trò hiện tại.';
      return;
    }

    closeRoleModal();

    const oldLabel = ROLE_LABELS[target.role] || target.role;
    const newLabel = ROLE_LABELS[nextRole] || nextRole;
    const confirmed = await SD.adminUi.confirmDanger({
      tier: 2,
      title: 'Xác nhận thay đổi vai trò',
      message: `Chuyển vai trò của ${target.email} từ ${oldLabel} sang ${newLabel}.`,
      impactLines: [
        'Quyền truy cập vào các phân khu quản trị sẽ thay đổi ngay lập tức.',
        'Nếu hạ cấp vai trò, toàn bộ phiên JWT hiện tại của tài khoản này sẽ bị thu hồi.',
        'Hành động được ghi nhận vào nhật ký kiểm toán quản trị.',
      ],
      confirmLabel: 'Xác nhận đổi vai trò',
      confirmTone: 'danger',
      requireReason: true,
      reasonLabel: 'Lý do thay đổi phân quyền',
      reasonPlaceholder: 'Ghi rõ lý do điều chuyển hoặc hạ quyền (tối thiểu 3 ký tự)',
      expectedMatchText: target.email,
      matchLabel: `Nhập chính xác email «${target.email}» để xác nhận đổi vai trò:`,
    });
    if (!confirmed.confirmed) return;

    try {
      const res = await SD.authFetch(`/api/v1/admin/admins/${encodeURIComponent(target.id)}/role`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          role: nextRole,
          reason: confirmed.reason,
        }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        const msg = parseError(data, 'Không thể thay đổi vai trò tài khoản.');
        setFeedback('admin-admins-feedback', msg, 'err');
        setFeedback('admin-drawer-feedback', msg, 'err');
        return;
      }

      setFeedback('admin-admins-feedback', `Đã chuyển vai trò ${target.email} sang ${newLabel}.`, 'ok');
      const drawerBackdrop = getEl('admin-detail-drawer-backdrop');
      const isDrawerOpen = Boolean(drawerBackdrop && !drawerBackdrop.hidden);
      await refreshAfterUserMutation(isDrawerOpen ? target.id : null);
      if (isDrawerOpen) {
        setFeedback('admin-drawer-feedback', `Đã chuyển vai trò sang ${newLabel}.`, 'ok');
      }
    } catch (_) {
      setFeedback('admin-admins-feedback', 'Lỗi kết nối khi thay đổi vai trò.', 'err');
      setFeedback('admin-drawer-feedback', 'Lỗi kết nối khi thay đổi vai trò.', 'err');
    }
  }

  // -------------------------------------------------------------------------
  // Sub-Tab Navigation & Dashboard Orchestration
  // -------------------------------------------------------------------------

  async function switchSubTab(tabKey) {
    if (!SD.isAdmin()) return;
    const allowed = getAllowedSubTabs();
    const target = allowed.includes(tabKey) ? tabKey : 'overview';
    activeSubTab = target;
    syncSubTabVisibility();

    if (target === 'overview') {
      await fetchOverviewAndActivity();
    } else if (target === 'devices' || target === 'calibration') {
      await fetchDevicesList();
    } else if (target === 'users' && allowed.includes('users')) {
      await fetchUsersList();
    } else if (target === 'admins' && allowed.includes('admins')) {
      await fetchAdminsList();
    }
  }

  async function loadAdminDashboard() {
    if (!SD.isAdmin() || isLoading) return;
    isLoading = true;
    syncSubTabVisibility();
    try {
      const allowed = getAllowedSubTabs();
      const tasks = [fetchOverviewAndActivity(), fetchDevicesList()];
      if (allowed.includes('users')) {
        tasks.push(fetchUsersList());
      }
      if (allowed.includes('admins')) {
        tasks.push(fetchAdminsList());
      }
      await Promise.all(tasks);
    } catch (err) {
      console.warn('Lỗi tải bảng quản trị:', err);
    } finally {
      isLoading = false;
    }
  }

  // -------------------------------------------------------------------------
  // Event Delegation & Lifecycle
  // -------------------------------------------------------------------------

  function handleDevicesTableClick(event) {
    if (!SD.isAdmin()) return;
    const btn = event.target.closest('button[data-admin-action="device-detail"]');
    if (btn) {
      const devId = btn.getAttribute('data-device-id');
      if (devId) openDeviceDetailDrawer(devId);
      return;
    }
    const row = event.target.closest('tr[data-device-row]');
    if (row) {
      const devId = row.getAttribute('data-device-row');
      if (devId) openDeviceDetailDrawer(devId);
    }
  }

  function handleUsersTableClick(event) {
    if (!SD.hasRole(['SUPER_ADMIN', 'ADMIN'])) return;
    const btn = event.target.closest('button[data-admin-action="user-detail"]');
    if (btn) {
      const userId = btn.getAttribute('data-user-id');
      if (userId) openUserDetailDrawer(userId);
      return;
    }
    const row = event.target.closest('tr[data-user-row]');
    if (row) {
      const userId = row.getAttribute('data-user-row');
      if (userId) openUserDetailDrawer(userId);
    }
  }

  function handleAdminsTableClick(event) {
    if (!SD.hasRole(['SUPER_ADMIN'])) return;
    const btn = event.target.closest('button[data-admin-action]');
    if (btn) {
      const action = btn.getAttribute('data-admin-action');
      const userId = Number(btn.getAttribute('data-user-id'));
      if (action === 'change-role' && userId) {
        const staff = cachedAdmins.find((u) => u.id === userId);
        if (staff) openRoleModal(staff);
        return;
      }
      if (action === 'user-detail' && userId) {
        openUserDetailDrawer(userId);
        return;
      }
    }
    const row = event.target.closest('tr[data-staff-row]');
    if (row) {
      const userId = row.getAttribute('data-staff-row');
      if (userId) openUserDetailDrawer(userId);
    }
  }

  function bindAdminEvents() {
    if (eventsBound) return;
    eventsBound = true;

    // 5 Sub-Tab buttons
    document.querySelectorAll('.admin-subtab-btn[data-admin-subtab]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const key = btn.getAttribute('data-admin-subtab');
        if (key) switchSubTab(key);
      });
    });

    // Overview refresh & activity filter
    getEl('btn-admin-refresh')?.addEventListener('click', loadAdminDashboard);
    getEl('admin-activity-filter')?.addEventListener('click', (event) => {
      const pill = event.target.closest('button[data-activity-cat]');
      if (!pill) return;
      const cat = pill.getAttribute('data-activity-cat') || 'all';
      activeActivityCategory = cat;
      document.querySelectorAll('#admin-activity-filter .admin-filter-pill').forEach((p) => {
        const active = p.getAttribute('data-activity-cat') === cat;
        p.classList.toggle('is-active', active);
        p.setAttribute('aria-pressed', active ? 'true' : 'false');
      });
      fetchActivityFeedOnly();
    });

    // Provisioning & Device filters
    getEl('admin-provision-form')?.addEventListener('submit', handleProvisionSubmit);
    getEl('admin-device-search')?.addEventListener('input', renderDevicesTable);
    getEl('admin-device-status-filter')?.addEventListener('change', renderDevicesTable);
    getEl('admin-devices-tbody')?.addEventListener('click', handleDevicesTableClick);

    // Calibration & Test-Mode
    getEl('admin-calibration-form')?.addEventListener('submit', handleCalibrationSubmit);
    getEl('admin-cal-device')?.addEventListener('change', (e) => {
      fillCalibrationInputs(e.target.value);
    });
    getEl('btn-admin-test-start')?.addEventListener('click', () => handleTestMode(true));
    getEl('btn-admin-test-stop')?.addEventListener('click', () => handleTestMode(false));

    // Users filters, create & list
    getEl('btn-admin-create-user')?.addEventListener('click', () => openUserModal('create-user', null));
    getEl('btn-admin-user-filter-apply')?.addEventListener('click', fetchUsersList);
    getEl('btn-admin-user-filter-reset')?.addEventListener('click', () => {
      resetUserFilters();
      fetchUsersList();
    });
    [
      'admin-user-status-filter',
      'admin-user-verified-filter',
      'admin-user-device-filter',
      'admin-user-from-date',
      'admin-user-to-date',
    ].forEach((id) => {
      getEl(id)?.addEventListener('change', fetchUsersList);
    });
    getEl('admin-user-search')?.addEventListener('keydown', (event) => {
      if (event.key === 'Enter') {
        event.preventDefault();
        fetchUsersList();
      }
    });
    getEl('admin-users-tbody')?.addEventListener('click', handleUsersTableClick);

    // Admins & Roles
    getEl('btn-admin-create-staff')?.addEventListener('click', () => openUserModal('create-staff', null));
    getEl('admin-admins-tbody')?.addEventListener('click', handleAdminsTableClick);

    // User Create/Edit Modal
    getEl('admin-user-modal-form')?.addEventListener('submit', handleUserModalSubmit);
    getEl('btn-admin-user-modal-close')?.addEventListener('click', closeUserModal);
    getEl('btn-admin-user-modal-cancel')?.addEventListener('click', closeUserModal);
    getEl('admin-user-modal')?.addEventListener('click', (event) => {
      if (event.target === getEl('admin-user-modal')) closeUserModal();
    });

    // Role Picker Modal
    getEl('admin-role-modal-form')?.addEventListener('submit', handleRoleModalSubmit);
    getEl('btn-admin-role-modal-close')?.addEventListener('click', closeRoleModal);
    getEl('btn-admin-role-modal-cancel')?.addEventListener('click', closeRoleModal);
    getEl('admin-role-modal')?.addEventListener('click', (event) => {
      if (event.target === getEl('admin-role-modal')) closeRoleModal();
    });

    // Escape closes Create/Edit User or Role Picker modal when Danger modal is not open
    document.addEventListener('keydown', (event) => {
      if (event.key !== 'Escape') return;
      const dangerOpen = Boolean(getEl('admin-danger-modal') && !getEl('admin-danger-modal').hidden);
      if (dangerOpen) return;
      const roleModal = getEl('admin-role-modal');
      if (roleModal && !roleModal.hidden) {
        event.preventDefault();
        closeRoleModal();
        return;
      }
      const userModal = getEl('admin-user-modal');
      if (userModal && !userModal.hidden) {
        event.preventDefault();
        closeUserModal();
      }
    });

    SD.onTabChange((tab) => {
      if (tab === 'admin' && SD.isAdmin()) {
        loadAdminDashboard();
      }
    });
  }

  function resetState() {
    if (SD.adminUi && typeof SD.adminUi.closeDrawer === 'function') {
      SD.adminUi.closeDrawer();
    }
    closeUserModal();
    closeRoleModal();

    cachedDevices = [];
    cachedUsers = [];
    cachedAdmins = [];
    cachedActivities = [];
    cachedRolesMatrix = [];
    activeSubTab = 'overview';
    activeActivityCategory = 'all';
    isLoading = false;

    const devSearch = getEl('admin-device-search');
    if (devSearch) devSearch.value = '';
    const devStatus = getEl('admin-device-status-filter');
    if (devStatus) devStatus.value = 'all';
    resetUserFilters();

    document.querySelectorAll('#admin-activity-filter .admin-filter-pill').forEach((p) => {
      const isAll = p.getAttribute('data-activity-cat') === 'all';
      p.classList.toggle('is-active', isAll);
      p.setAttribute('aria-pressed', isAll ? 'true' : 'false');
    });

    const usersBtn = getEl('admin-subtab-users');
    if (usersBtn) usersBtn.hidden = true;
    const adminsBtn = getEl('admin-subtab-admins');
    if (adminsBtn) adminsBtn.hidden = true;
    applyActiveSubTabDom();

    const provBox = getEl('admin-provision-result');
    if (provBox) {
      provBox.hidden = true;
      provBox.innerHTML = '';
    }
    setFeedback('admin-provision-feedback', '', '');
    setFeedback('admin-devices-feedback', '', '');
    setFeedback('admin-calibration-feedback', '', '');
    setFeedback('admin-users-feedback', '', '');
    setFeedback('admin-admins-feedback', '', '');

    const ov = getEl('admin-overview-cards');
    if (ov) ov.innerHTML = '';
    const feed = getEl('admin-activity-feed');
    if (feed) feed.innerHTML = '<p class="admin-empty">Đang tải luồng hoạt động…</p>';
    const devTbody = getEl('admin-devices-tbody');
    if (devTbody) devTbody.innerHTML = '<tr><td colspan="5" class="admin-empty">Đang tải…</td></tr>';
    const usrTbody = getEl('admin-users-tbody');
    if (usrTbody) usrTbody.innerHTML = '<tr><td colspan="5" class="admin-empty">Đang tải…</td></tr>';
    const admTbody = getEl('admin-admins-tbody');
    if (admTbody) admTbody.innerHTML = '<tr><td colspan="4" class="admin-empty">Đang tải…</td></tr>';
    const matTbody = getEl('admin-roles-matrix-tbody');
    if (matTbody) {
      matTbody.innerHTML = '<tr><td colspan="8" class="admin-empty">Đang tải ma trận phân quyền…</td></tr>';
    }
  }

  const api = {
    loadAdminDashboard,
    switchSubTab,
    resetState,
  };

  SD.admin = api;
  SD.registerModule('admin', api);

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindAdminEvents);
  } else {
    bindAdminEvents();
  }
})();
