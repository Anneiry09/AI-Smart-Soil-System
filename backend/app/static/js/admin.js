(function () {
  'use strict';

  const SD = window.SoilDashboard;
  let cachedDevices = [];
  let cachedUsers = [];
  let eventsBound = false;
  let isLoading = false;

  function parseError(data, fallback) {
    if (!data) return fallback;
    if (typeof data.detail === 'string' && data.detail.trim()) {
      return data.detail.trim();
    }
    if (Array.isArray(data.detail) && data.detail.length > 0 && data.detail[0].msg) {
      return data.detail[0].msg;
    }
    return fallback;
  }

  function setFeedback(elId, message, tone) {
    const el = document.getElementById(elId);
    if (!el) return;
    el.textContent = message || '';
    el.className = 'admin-feedback';
    if (tone === 'ok') el.classList.add('is-ok');
    else if (tone === 'err') el.classList.add('is-err');
    else if (tone === 'warn') el.classList.add('is-warn');
  }

  function renderOverviewCards(overview) {
    const container = document.getElementById('admin-overview-cards');
    if (!container || !overview) return;
    const cards = [
      { label: 'Tổng tài khoản', value: overview.total_users ?? 0, icon: 'fa-users' },
      { label: 'Đang hoạt động', value: overview.active_users ?? 0, icon: 'fa-user-check' },
      { label: 'Tổng máy đo', value: overview.total_devices ?? 0, icon: 'fa-microchip' },
      { label: 'Đang trực tuyến', value: overview.online_devices ?? 0, icon: 'fa-signal' },
      { label: 'Đã gắn chủ', value: overview.claimed_devices ?? 0, icon: 'fa-link' },
      { label: 'Chưa gắn chủ', value: overview.unclaimed_devices ?? 0, icon: 'fa-box-open' },
    ];
    container.innerHTML = cards
      .map(
        (c) => `
        <div class="admin-stat-card">
          <span class="admin-stat-label"><i class="fa-solid ${c.icon}" aria-hidden="true"></i> ${SD.escapeHtml(c.label)}</span>
          <strong class="admin-stat-value tabular-nums">${SD.escapeHtml(c.value)}</strong>
        </div>
      `
      )
      .join('');
  }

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

  function showProvisionCard(device, isOneTimeKey) {
    const box = document.getElementById('admin-provision-result');
    if (!box || !device) return;
    const qrUri = device.qr_uri || `smartsoil://claim?device_id=${device.device_id}&code=${device.claim_code || ''}`;
    const svgMarkup =
      SD.wifi && typeof SD.wifi.renderQrSvg === 'function' ? SD.wifi.renderQrSvg(qrUri, 196) : '';

    const keySection = device.plain_api_key
      ? `
        <div class="admin-key-box">
          <div class="admin-key-warn">
            <i class="fa-solid fa-triangle-exclamation" aria-hidden="true"></i>
            <span>${isOneTimeKey ? 'Khóa phần cứng chỉ hiển thị đúng 1 lần — hãy sao chép nạp vào mạch ngay:' : 'Khóa phần cứng mới:'}</span>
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

    document.getElementById('btn-admin-download-qr')?.addEventListener('click', () => {
      downloadQrSvg(svgMarkup, device.device_id);
    });
    document.getElementById('btn-admin-close-qr')?.addEventListener('click', () => {
      box.hidden = true;
    });
    document.getElementById('btn-admin-copy-key')?.addEventListener('click', async () => {
      if (!device.plain_api_key) return;
      try {
        await navigator.clipboard.writeText(device.plain_api_key);
        setFeedback('admin-provision-feedback', 'Đã sao chép khóa phần cứng vào bộ nhớ tạm.', 'ok');
      } catch (_) {
        setFeedback('admin-provision-feedback', 'Không tự sao chép được, hãy bôi đen và copy thủ công.', 'warn');
      }
    });
  }

  function populateCalibrationSelect() {
    const sel = document.getElementById('admin-cal-device');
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
      const el = document.getElementById(id);
      if (el) el.value = val != null ? String(val) : String(defVal);
    };
    setVal('admin-cal-ph-offset', cfg.ph_offset, 0);
    setVal('admin-cal-ph-scale', cfg.ph_scale, 1);
    setVal('admin-cal-ec-scale', cfg.ec_scale, 1);
    setVal('admin-cal-temp-offset', cfg.temp_offset, 0);
    setVal('admin-cal-moisture-offset', cfg.moisture_offset, 0);
  }

  function renderDevicesTable() {
    const tbody = document.getElementById('admin-devices-tbody');
    if (!tbody) return;
    if (cachedDevices.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="admin-empty">Chưa có thiết bị nào trong hệ thống.</td></tr>';
      return;
    }
    tbody.innerHTML = cachedDevices
      .map((d) => {
        const ownerHtml = d.owner_email
          ? `<strong>${SD.escapeHtml(d.owner_full_name || d.owner_email)}</strong><div class="log-loc-sub">${SD.escapeHtml(d.owner_email)}</div>`
          : '<span class="metric-badge badge-neutral">Chưa gắn chủ</span>';
        const onlineBadge = d.is_online
          ? '<span class="metric-badge badge-optimal">Trực tuyến</span>'
          : '<span class="metric-badge badge-neutral">Ngoại tuyến</span>';
        const testBadge =
          d.is_field_soil === false ? ' <span class="metric-badge badge-warning">Đo thử</span>' : '';
        const forceBtn = d.owner_user_id
          ? `<button type="button" class="btn btn-danger-outline btn-sm" data-admin-action="force-unbind" data-device-id="${SD.escapeHtml(d.device_id)}">Gỡ chủ</button>`
          : '';
        return `
          <tr>
            <td>
              <strong class="mono-code">${SD.escapeHtml(d.device_id)}</strong>
              <div class="log-loc-sub">${SD.escapeHtml(d.name || '')}</div>
            </td>
            <td>${ownerHtml}</td>
            <td>${onlineBadge}${testBadge}</td>
            <td class="mono-code">${SD.escapeHtml(d.claim_code || '---')}</td>
            <td>
              <div class="raw-actions-group">
                <button type="button" class="btn btn-secondary btn-sm" data-admin-action="show-qr" data-device-id="${SD.escapeHtml(d.device_id)}">Mã QR</button>
                <button type="button" class="btn btn-secondary btn-sm" data-admin-action="reset-key" data-device-id="${SD.escapeHtml(d.device_id)}">Cấp lại Key</button>
                <button type="button" class="btn btn-secondary btn-sm" data-admin-action="logs" data-device-id="${SD.escapeHtml(d.device_id)}">Nhật ký</button>
                ${forceBtn}
              </div>
            </td>
          </tr>
        `;
      })
      .join('');
  }

  function renderUsersTable() {
    const tbody = document.getElementById('admin-users-tbody');
    if (!tbody) return;
    if (cachedUsers.length === 0) {
      tbody.innerHTML = '<tr><td colspan="5" class="admin-empty">Chưa có tài khoản nào.</td></tr>';
      return;
    }
    const me = SD.getCurrentUser();
    tbody.innerHTML = cachedUsers
      .map((u) => {
        const isSelf = Boolean(me && me.id === u.id);
        const roleBadge =
          u.role === 'ADMIN'
            ? '<span class="metric-badge badge-optimal">Quản trị</span>'
            : '<span class="metric-badge badge-neutral">Người dùng</span>';
        const statusBadge = u.is_active
          ? '<span class="metric-badge badge-optimal">Hoạt động</span>'
          : '<span class="metric-badge badge-danger">Đã khóa</span>';
        const actionBtn = isSelf
          ? '<span class="log-loc-sub">Tài khoản hiện tại</span>'
          : `<button type="button" class="btn ${u.is_active ? 'btn-danger-outline' : 'btn-secondary'} btn-sm" data-admin-action="toggle-user" data-user-id="${SD.escapeHtml(u.id)}" data-next-active="${u.is_active ? 'false' : 'true'}">${u.is_active ? 'Khóa' : 'Mở khóa'}</button>`;
        return `
          <tr>
            <td>
              <strong>${SD.escapeHtml(u.full_name || u.email)}</strong>
              <div class="log-loc-sub">${SD.escapeHtml(u.email)}</div>
            </td>
            <td>${roleBadge}</td>
            <td class="tabular-nums">${SD.escapeHtml(u.owned_device_count ?? 0)}</td>
            <td>${statusBadge}</td>
            <td>${actionBtn}</td>
          </tr>
        `;
      })
      .join('');
  }

  async function loadAdminDashboard() {
    if (!SD.isAdmin() || isLoading) return;
    isLoading = true;
    try {
      const [ovRes, devRes, usrRes] = await Promise.all([
        SD.authFetch('/api/v1/admin/overview'),
        SD.authFetch('/api/v1/admin/devices'),
        SD.authFetch('/api/v1/admin/users'),
      ]);
      if (ovRes.ok) renderOverviewCards(await ovRes.json());
      if (devRes.ok) {
        const devs = await devRes.json();
        cachedDevices = Array.isArray(devs) ? devs : [];
        renderDevicesTable();
        populateCalibrationSelect();
      }
      if (usrRes.ok) {
        const users = await usrRes.json();
        cachedUsers = Array.isArray(users) ? users : [];
        renderUsersTable();
      }
    } catch (err) {
      console.warn('Lỗi tải bảng quản trị:', err);
    } finally {
      isLoading = false;
    }
  }

  async function handleProvisionSubmit(event) {
    event.preventDefault();
    if (!SD.isAdmin()) return;
    const deviceIdEl = document.getElementById('admin-new-device-id');
    const nameEl = document.getElementById('admin-new-device-name');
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
      await loadAdminDashboard();
    } catch (_) {
      setFeedback('admin-provision-feedback', 'Lỗi kết nối khi cấp phát thiết bị.', 'err');
    }
  }

  async function handleCalibrationSubmit(event) {
    event.preventDefault();
    if (!SD.isAdmin()) return;
    const deviceId = document.getElementById('admin-cal-device')?.value;
    if (!deviceId) {
      setFeedback('admin-calibration-feedback', 'Vui lòng chọn thiết bị cần hiệu chuẩn.', 'warn');
      return;
    }

    const readNum = (id) => {
      const raw = document.getElementById(id)?.value;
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
      await loadAdminDashboard();
    } catch (_) {
      setFeedback('admin-calibration-feedback', 'Lỗi kết nối khi lưu hiệu chuẩn.', 'err');
    }
  }

  async function handleTestMode(enabled) {
    if (!SD.isAdmin()) return;
    const deviceId = document.getElementById('admin-cal-device')?.value;
    if (!deviceId) {
      setFeedback('admin-calibration-feedback', 'Vui lòng chọn thiết bị.', 'warn');
      return;
    }
    const sessionName = (document.getElementById('admin-test-session')?.value || '').trim();
    const envLabel = (document.getElementById('admin-test-label')?.value || '').trim();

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
      await loadAdminDashboard();
      if (SD.auth && typeof SD.auth.loadMyDevices === 'function') {
        await SD.auth.loadMyDevices();
      }
    } catch (_) {
      setFeedback('admin-calibration-feedback', 'Lỗi kết nối khi điều khiển chế độ đo thử.', 'err');
    }
  }

  async function handleResetKey(deviceId) {
    if (!window.confirm(`Cấp lại khóa phần cứng cho máy "${deviceId}"? Khóa cũ sẽ ngừng hoạt động ngay.`)) {
      return;
    }
    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}/reset-key`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ regenerate_claim_code: false }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        setFeedback('admin-provision-feedback', parseError(data, 'Không thể cấp lại khóa.'), 'err');
        return;
      }
      setFeedback('admin-provision-feedback', `Đã cấp lại khóa phần cứng cho ${deviceId}.`, 'ok');
      showProvisionCard(data, true);
      await loadAdminDashboard();
    } catch (_) {
      setFeedback('admin-provision-feedback', 'Lỗi kết nối khi cấp lại khóa.', 'err');
    }
  }

  async function handleForceUnbind(deviceId) {
    const note = window.prompt(`Nhập lý do gỡ quyền sở hữu cưỡng chế máy "${deviceId}" (không bắt buộc):`, 'Hỗ trợ kỹ thuật');
    if (note === null) return;
    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}/force-unbind`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ note: note.trim() || undefined }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        window.alert(parseError(data, 'Không thể gỡ quyền sở hữu.'));
        return;
      }
      await loadAdminDashboard();
      if (SD.auth && typeof SD.auth.loadMyDevices === 'function') {
        await SD.auth.loadMyDevices();
      }
    } catch (_) {
      window.alert('Lỗi kết nối khi gỡ quyền sở hữu.');
    }
  }

  async function handleViewOwnershipLogs(deviceId) {
    const box = document.getElementById('admin-logs-box');
    if (!box) return;
    box.hidden = false;
    box.innerHTML = `<p class="farmer-hint-text">Đang tải nhật ký quyền sở hữu của <strong class="mono-code">${SD.escapeHtml(deviceId)}</strong>…</p>`;
    try {
      const res = await SD.authFetch(`/api/v1/admin/devices/${encodeURIComponent(deviceId)}/ownership-logs`);
      const logs = await res.json().catch(() => null);
      if (!res.ok) {
        box.innerHTML = `<p class="admin-feedback is-err">${SD.escapeHtml(parseError(logs, 'Không thể tải nhật ký.'))}</p>`;
        return;
      }
      if (!Array.isArray(logs) || logs.length === 0) {
        box.innerHTML = `<p class="farmer-hint-text">Chưa có lịch sử chuyển nhượng cho máy <strong class="mono-code">${SD.escapeHtml(deviceId)}</strong>.</p>`;
        return;
      }
      const rows = logs
        .map((log) => {
          const dt = SD.formatTime(SD.parseDateUTC(log.created_at));
          const who = log.user_email || `User #${log.user_id || '-'}`;
          const by = log.performed_by_email ? ` · bởi ${log.performed_by_email}` : '';
          const note = log.note ? ` — ${log.note}` : '';
          return `<li><strong class="mono-code">${SD.escapeHtml(log.action)}</strong> · ${SD.escapeHtml(who)}${SD.escapeHtml(by)} <span class="log-loc-sub">(${SD.escapeHtml(dt)})</span>${SD.escapeHtml(note)}</li>`;
        })
        .join('');
      box.innerHTML = `
        <div class="admin-logs-head">
          <strong>Nhật ký quyền sở hữu: <span class="mono-code">${SD.escapeHtml(deviceId)}</span></strong>
          <button type="button" class="btn btn-secondary btn-sm" id="btn-admin-close-logs">Đóng</button>
        </div>
        <ul class="admin-logs-list">${rows}</ul>
      `;
      document.getElementById('btn-admin-close-logs')?.addEventListener('click', () => {
        box.hidden = true;
      });
    } catch (_) {
      box.innerHTML = '<p class="admin-feedback is-err">Lỗi kết nối khi tải nhật ký.</p>';
    }
  }

  async function handleToggleUserStatus(userId, nextActive) {
    const label = nextActive ? 'mở khóa' : 'khóa';
    if (!window.confirm(`Bạn có chắc muốn ${label} tài khoản #${userId}?`)) return;
    try {
      const res = await SD.authFetch(`/api/v1/admin/users/${encodeURIComponent(userId)}/status`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ is_active: nextActive }),
      });
      const data = await res.json().catch(() => null);
      if (!res.ok) {
        window.alert(parseError(data, 'Không thể cập nhật trạng thái tài khoản.'));
        return;
      }
      await loadAdminDashboard();
    } catch (_) {
      window.alert('Lỗi kết nối khi cập nhật tài khoản.');
    }
  }

  function handleAdminTableClick(event) {
    const btn = event.target.closest('button[data-admin-action]');
    if (!btn || !SD.isAdmin()) return;
    const action = btn.getAttribute('data-admin-action');
    const deviceId = btn.getAttribute('data-device-id');
    const userId = btn.getAttribute('data-user-id');

    if (action === 'show-qr' && deviceId) {
      const dev = cachedDevices.find((d) => d.device_id === deviceId);
      if (dev) showProvisionCard(dev, false);
    } else if (action === 'reset-key' && deviceId) {
      handleResetKey(deviceId);
    } else if (action === 'force-unbind' && deviceId) {
      handleForceUnbind(deviceId);
    } else if (action === 'logs' && deviceId) {
      handleViewOwnershipLogs(deviceId);
    } else if (action === 'toggle-user' && userId) {
      const nextActive = btn.getAttribute('data-next-active') === 'true';
      handleToggleUserStatus(userId, nextActive);
    }
  }

  function bindAdminEvents() {
    if (eventsBound) return;
    eventsBound = true;

    document.getElementById('btn-admin-refresh')?.addEventListener('click', loadAdminDashboard);
    document.getElementById('admin-provision-form')?.addEventListener('submit', handleProvisionSubmit);
    document.getElementById('admin-calibration-form')?.addEventListener('submit', handleCalibrationSubmit);
    document.getElementById('admin-cal-device')?.addEventListener('change', (e) => {
      fillCalibrationInputs(e.target.value);
    });
    document.getElementById('btn-admin-test-start')?.addEventListener('click', () => handleTestMode(true));
    document.getElementById('btn-admin-test-stop')?.addEventListener('click', () => handleTestMode(false));
    document.getElementById('admin-devices-tbody')?.addEventListener('click', handleAdminTableClick);
    document.getElementById('admin-users-tbody')?.addEventListener('click', handleAdminTableClick);

    SD.onTabChange((tab) => {
      if (tab === 'admin' && SD.isAdmin()) {
        loadAdminDashboard();
      }
    });
  }

  function resetState() {
    cachedDevices = [];
    cachedUsers = [];
    isLoading = false;
    const provBox = document.getElementById('admin-provision-result');
    if (provBox) {
      provBox.hidden = true;
      provBox.innerHTML = '';
    }
    const logsBox = document.getElementById('admin-logs-box');
    if (logsBox) {
      logsBox.hidden = true;
      logsBox.innerHTML = '';
    }
    setFeedback('admin-provision-feedback', '', '');
    setFeedback('admin-calibration-feedback', '', '');
    const ov = document.getElementById('admin-overview-cards');
    if (ov) ov.innerHTML = '';
    const devTbody = document.getElementById('admin-devices-tbody');
    if (devTbody) devTbody.innerHTML = '<tr><td colspan="5" class="admin-empty">Đang tải…</td></tr>';
    const usrTbody = document.getElementById('admin-users-tbody');
    if (usrTbody) usrTbody.innerHTML = '<tr><td colspan="5" class="admin-empty">Đang tải…</td></tr>';
  }

  const api = {
    loadAdminDashboard,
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
