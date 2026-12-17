(function () {
  'use strict';

  const SD = window.SoilDashboard;
  const deviceId = () => SD.getActiveDeviceId();
  const OFFLINE_PORTAL_URL = 'http://192.168.4.1';

  const WIFI_ERROR_VI = {
    not_found: 'Không tìm thấy mạng Wi-Fi (kiểm tra tên SSID hoặc băng tần 2.4 GHz).',
    auth_fail: 'Sai mật khẩu Wi-Fi hoặc không xác thực được.',
    backend_unreachable: 'Kết nối được Wi-Fi nhưng không tới được máy chủ — ESP32 đã tự quay về mạng cũ.',
    timeout: 'Hết thời gian chờ thiết bị phản hồi.',
    cannot_delete_last: 'Không thể xóa mạng Wi-Fi duy nhất đang kết nối.',
    invalid_password: 'Mật khẩu Wi-Fi không hợp lệ (để trống hoặc dài 8–63 ký tự).',
  };

  // =========================================================================
  // Pure-JS ISO/IEC 18004 Byte-mode QR Code Generator (Versions 1–6, ECC M/L)
  // Zero external CDN / network dependency
  // =========================================================================
  const GF_EXP = new Uint8Array(512);
  const GF_LOG = new Uint8Array(256);
  (function initGaloisField() {
    let x = 1;
    for (let i = 0; i < 255; i++) {
      GF_EXP[i] = x;
      GF_LOG[x] = i;
      x <<= 1;
      if (x & 0x100) x ^= 0x11d;
    }
    for (let i = 255; i < 512; i++) {
      GF_EXP[i] = GF_EXP[i - 255];
    }
  })();

  function gfMul(a, b) {
    if (a === 0 || b === 0) return 0;
    return GF_EXP[GF_LOG[a] + GF_LOG[b]];
  }

  function rsGeneratorPoly(ecLen) {
    let gen = [1];
    for (let i = 0; i < ecLen; i++) {
      const next = new Array(gen.length + 1).fill(0);
      for (let j = 0; j < gen.length; j++) {
        next[j] ^= gen[j];
        next[j + 1] ^= gfMul(gen[j], GF_EXP[i]);
      }
      gen = next;
    }
    return gen;
  }

  function rsComputeRemainder(data, ecLen) {
    const gen = rsGeneratorPoly(ecLen);
    const rem = new Array(ecLen).fill(0);
    for (let i = 0; i < data.length; i++) {
      const factor = data[i] ^ rem[0];
      rem.shift();
      rem.push(0);
      if (factor !== 0) {
        for (let j = 0; j < ecLen; j++) {
          rem[j] ^= gfMul(gen[j + 1], factor);
        }
      }
    }
    return rem;
  }

  // [version, eccLevel, ecIndicator, dataCodewords, blocks, ecPerBlock]
  const QR_SPECS = [
    [1, 'M', 0, 16, 1, 10],
    [2, 'M', 0, 28, 1, 16],
    [3, 'M', 0, 44, 1, 26],
    [4, 'M', 0, 64, 2, 18],
    [5, 'M', 0, 86, 2, 24],
    [6, 'M', 0, 108, 4, 16],
    [6, 'L', 1, 136, 2, 18],
  ];

  function encodeUtf8Bytes(str) {
    if (typeof TextEncoder !== 'undefined') {
      return Array.from(new TextEncoder().encode(str));
    }
    const encoded = unescape(encodeURIComponent(str));
    const out = [];
    for (let i = 0; i < encoded.length; i++) out.push(encoded.charCodeAt(i));
    return out;
  }

  function computeFormatBits(ecIndicator, mask) {
    const data = ((ecIndicator & 0x3) << 3) | (mask & 0x7);
    let rem = data << 10;
    for (let i = 14; i >= 10; i--) {
      if ((rem >>> i) & 1) {
        rem ^= 0x537 << (i - 10);
      }
    }
    return ((data << 10) | rem) ^ 0x5412;
  }

  function maskMatches(mask, r, c) {
    switch (mask) {
      case 0: return (r + c) % 2 === 0;
      case 1: return r % 2 === 0;
      case 2: return c % 3 === 0;
      case 3: return (r + c) % 3 === 0;
      case 4: return ((r >> 1) + Math.floor(c / 3)) % 2 === 0;
      case 5: return ((r * c) % 2) + ((r * c) % 3) === 0;
      case 6: return (((r * c) % 2) + ((r * c) % 3)) % 2 === 0;
      case 7: return (((r + c) % 2) + ((r * c) % 3)) % 2 === 0;
      default: return false;
    }
  }

  function computePenalty(matrix, size) {
    let penalty = 0;

    // Rule 1: adjacent modules in row/column with same color
    for (let r = 0; r < size; r++) {
      let runColor = matrix[r][0];
      let runLen = 1;
      for (let c = 1; c < size; c++) {
        if (matrix[r][c] === runColor) {
          runLen++;
        } else {
          if (runLen >= 5) penalty += 3 + (runLen - 5);
          runColor = matrix[r][c];
          runLen = 1;
        }
      }
      if (runLen >= 5) penalty += 3 + (runLen - 5);
    }
    for (let c = 0; c < size; c++) {
      let runColor = matrix[0][c];
      let runLen = 1;
      for (let r = 1; r < size; r++) {
        if (matrix[r][c] === runColor) {
          runLen++;
        } else {
          if (runLen >= 5) penalty += 3 + (runLen - 5);
          runColor = matrix[r][c];
          runLen = 1;
        }
      }
      if (runLen >= 5) penalty += 3 + (runLen - 5);
    }

    // Rule 2: 2x2 blocks of same color
    for (let r = 0; r < size - 1; r++) {
      for (let c = 0; c < size - 1; c++) {
        const v = matrix[r][c];
        if (v === matrix[r][c + 1] && v === matrix[r + 1][c] && v === matrix[r + 1][c + 1]) {
          penalty += 3;
        }
      }
    }

    // Rule 3: finder-like patterns in rows/cols
    const checkPattern = (line) => {
      let count = 0;
      for (let i = 0; i <= size - 11; i++) {
        const p1 =
          line[i] && !line[i + 1] && line[i + 2] && line[i + 3] && line[i + 4] &&
          !line[i + 5] && line[i + 6] && !line[i + 7] && !line[i + 8] && !line[i + 9] && !line[i + 10];
        const p2 =
          !line[i] && !line[i + 1] && !line[i + 2] && !line[i + 3] && line[i + 4] &&
          !line[i + 5] && line[i + 6] && line[i + 7] && line[i + 8] && !line[i + 9] && line[i + 10];
        if (p1 || p2) count += 40;
      }
      return count;
    };
    for (let r = 0; r < size; r++) penalty += checkPattern(matrix[r]);
    for (let c = 0; c < size; c++) {
      const col = new Array(size);
      for (let r = 0; r < size; r++) col[r] = matrix[r][c];
      penalty += checkPattern(col);
    }

    // Rule 4: dark module balance
    let darkCount = 0;
    for (let r = 0; r < size; r++) {
      for (let c = 0; c < size; c++) {
        if (matrix[r][c]) darkCount++;
      }
    }
    const ratio = (darkCount * 100) / (size * size);
    const k = Math.floor(Math.abs(ratio - 50) / 5);
    penalty += k * 10;

    return penalty;
  }

  function applyFormatBits(matrix, size, formatBits) {
    const bit = (idx) => Boolean((formatBits >>> idx) & 1);
    const topLeftCoords = [
      [8, 0], [8, 1], [8, 2], [8, 3], [8, 4], [8, 5],
      [8, 7], [8, 8], [7, 8],
      [5, 8], [4, 8], [3, 8], [2, 8], [1, 8], [0, 8],
    ];
    for (let i = 0; i < 15; i++) {
      const val = bit(14 - i);
      matrix[topLeftCoords[i][0]][topLeftCoords[i][1]] = val;
    }
    for (let i = 0; i < 7; i++) {
      matrix[size - 1 - i][8] = bit(14 - i);
    }
    for (let i = 0; i < 8; i++) {
      matrix[8][size - 8 + i] = bit(7 - i);
    }
  }

  function generateQrMatrix(text) {
    const bytes = encodeUtf8Bytes(String(text || ''));
    let spec = null;
    for (let i = 0; i < QR_SPECS.length; i++) {
      if (bytes.length + 2 <= QR_SPECS[i][3]) {
        spec = QR_SPECS[i];
        break;
      }
    }
    if (!spec) {
      throw new Error('Nội dung QR vượt quá giới hạn 134 byte');
    }

    const [version, , ecIndicator, dataCodewords, blocks, ecPerBlock] = spec;
    const size = 17 + 4 * version;

    // 1. Build bit stream: Byte mode (0100), 8-bit length, payload bytes, terminator, pad bytes
    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
    };
    pushBits(0x4, 4);
    pushBits(bytes.length, 8);
    for (let i = 0; i < bytes.length; i++) pushBits(bytes[i], 8);

    const maxDataBits = dataCodewords * 8;
    const termLen = Math.min(4, maxDataBits - bits.length);
    for (let i = 0; i < termLen; i++) bits.push(0);
    while (bits.length % 8 !== 0) bits.push(0);

    const codewords = [];
    for (let i = 0; i < bits.length; i += 8) {
      let b = 0;
      for (let j = 0; j < 8; j++) b = (b << 1) | bits[i + j];
      codewords.push(b);
    }
    const padBytes = [0xec, 0x11];
    let padIdx = 0;
    while (codewords.length < dataCodewords) {
      codewords.push(padBytes[padIdx & 1]);
      padIdx++;
    }

    // 2. Reed-Solomon ECC & interleaving
    const blockDataLen = dataCodewords / blocks;
    const dataBlocks = [];
    const ecBlocks = [];
    for (let b = 0; b < blocks; b++) {
      const slice = codewords.slice(b * blockDataLen, (b + 1) * blockDataLen);
      dataBlocks.push(slice);
      ecBlocks.push(rsComputeRemainder(slice, ecPerBlock));
    }
    const finalBytes = [];
    for (let i = 0; i < blockDataLen; i++) {
      for (let b = 0; b < blocks; b++) finalBytes.push(dataBlocks[b][i]);
    }
    for (let i = 0; i < ecPerBlock; i++) {
      for (let b = 0; b < blocks; b++) finalBytes.push(ecBlocks[b][i]);
    }

    // 3. Place function patterns
    const base = Array.from({ length: size }, () => new Array(size).fill(false));
    const isFunc = Array.from({ length: size }, () => new Array(size).fill(false));

    const setFunc = (r, c, dark) => {
      if (r < 0 || r >= size || c < 0 || c >= size) return;
      base[r][c] = dark;
      isFunc[r][c] = true;
    };

    const drawFinder = (top, left) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const r = top + dr;
          const c = left + dc;
          if (r < 0 || r >= size || c < 0 || c >= size) continue;
          const isOuter = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          const isInner = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          const inBox = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          setFunc(r, c, inBox && (isOuter || isInner));
        }
      }
    };
    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment pattern for versions 2..6
    if (version >= 2) {
      const center = size - 7;
      for (let dr = -2; dr <= 2; dr++) {
        for (let dc = -2; dc <= 2; dc++) {
          const dist = Math.max(Math.abs(dr), Math.abs(dc));
          setFunc(center + dr, center + dc, dist === 2 || dist === 0);
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      setFunc(6, i, i % 2 === 0);
      setFunc(i, 6, i % 2 === 0);
    }

    // Reserve format areas + dark module
    for (let i = 0; i <= 8; i++) {
      if (i !== 6) {
        setFunc(8, i, false);
        setFunc(i, 8, false);
      }
    }
    for (let i = size - 8; i < size; i++) {
      setFunc(8, i, false);
      setFunc(i, 8, false);
    }
    setFunc(size - 8, 8, true);

    // 4. Place data bits in zig-zag order
    const finalBits = [];
    for (let i = 0; i < finalBytes.length; i++) {
      for (let b = 7; b >= 0; b--) {
        finalBits.push(Boolean((finalBytes[i] >>> b) & 1));
      }
    }

    let bitIdx = 0;
    let upward = true;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let step = 0; step < size; step++) {
        const r = upward ? size - 1 - step : step;
        for (let offset = 0; offset < 2; offset++) {
          const c = right - offset;
          if (!isFunc[r][c]) {
            base[r][c] = bitIdx < finalBits.length ? finalBits[bitIdx] : false;
            bitIdx++;
          }
        }
      }
      upward = !upward;
    }

    // 5. Evaluate 8 masks and choose lowest penalty
    let bestMatrix = null;
    let bestPenalty = Infinity;
    for (let mask = 0; mask < 8; mask++) {
      const candidate = base.map((row) => row.slice());
      for (let r = 0; r < size; r++) {
        for (let c = 0; c < size; c++) {
          if (!isFunc[r][c] && maskMatches(mask, r, c)) {
            candidate[r][c] = !candidate[r][c];
          }
        }
      }
      applyFormatBits(candidate, size, computeFormatBits(ecIndicator, mask));
      const p = computePenalty(candidate, size);
      if (p < bestPenalty) {
        bestPenalty = p;
        bestMatrix = candidate;
      }
    }

    return { size, version, modules: bestMatrix };
  }

  function escapeWifiQrField(value) {
    return String(value ?? '').replace(/([\\;,:])/g, '\\$1');
  }

  function buildWifiQrPayload(ssid, password) {
    const cleanSsid = escapeWifiQrField(String(ssid ?? '').trim());
    const rawPass = String(password ?? '');
    if (!rawPass) {
      return `WIFI:T:nopass;S:${cleanSsid};;`;
    }
    const cleanPass = escapeWifiQrField(rawPass);
    return `WIFI:T:WPA;S:${cleanSsid};P:${cleanPass};;`;
  }

  function renderQrSvg(text, sizePx = 192) {
    const qr = generateQrMatrix(text);
    const quiet = 4;
    const total = qr.size + quiet * 2;
    const rects = [];
    for (let r = 0; r < qr.size; r++) {
      for (let c = 0; c < qr.size; c++) {
        if (qr.modules[r][c]) {
          rects.push(`<rect x="${c + quiet}" y="${r + quiet}" width="1" height="1"/>`);
        }
      }
    }
    return (
      `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" ` +
      `width="${sizePx}" height="${sizePx}" shape-rendering="crispEdges" role="img" ` +
      `aria-label="Mã QR kết nối Wi-Fi cấu hình ESP32">` +
      `<rect width="${total}" height="${total}" fill="#FFFFFF"/>` +
      `<g fill="#13221C">${rects.join('')}</g>` +
      `</svg>`
    );
  }

  // =========================================================================
  // Online Management & Offline Setup UI
  // =========================================================================
  let lastOverview = null;
  let isWifiSubmitting = false;

  function setWifiFeedback(msg, tone) {
    const el = document.getElementById('wifi-form-feedback');
    if (!el) return;
    el.textContent = msg || '';
    el.className = 'wifi-feedback';
    if (tone === 'ok') el.classList.add('wifi-feedback-ok');
    else if (tone === 'warn') el.classList.add('wifi-feedback-warn');
    else if (tone === 'err') el.classList.add('wifi-feedback-err');
  }

  function formatRssiLabel(rssi) {
    if (rssi == null || Number.isNaN(Number(rssi))) return '-- dBm';
    const val = Number(rssi);
    if (val >= -60) return `${val} dBm • Mạnh`;
    if (val >= -75) return `${val} dBm • Khá`;
    return `${val} dBm • Yếu`;
  }

  function formatRssiBadgeClass(rssi) {
    if (rssi == null || Number.isNaN(Number(rssi))) return 'badge-neutral';
    const val = Number(rssi);
    if (val >= -65) return 'badge-optimal';
    if (val >= -78) return 'badge-warning';
    return 'badge-danger';
  }

  function translateWifiError(code, fallbackMsg) {
    if (code && WIFI_ERROR_VI[code]) {
      return WIFI_ERROR_VI[code];
    }
    return fallbackMsg || (code ? `Mã lỗi: ${code}` : '');
  }

  function formatActionLabel(action) {
    if (action === 'add') return 'Thêm sẵn (Pre-save)';
    if (action === 'switch') return 'Đổi Wi-Fi ngay';
    if (action === 'forget') return 'Quên mạng';
    return action || '';
  }

  function renderCommandBanner(overview) {
    const box = document.getElementById('wifi-cmd-status');
    if (!box) return;
    const active = overview?.active_command;
    const latest = active || (Array.isArray(overview?.recent_commands) ? overview.recent_commands[0] : null);
    if (!latest) {
      box.style.display = 'none';
      box.innerHTML = '';
      return;
    }

    let cls = 'wifi-cmd-banner';
    let statusVi = latest.status;
    if (latest.status === 'pending') {
      cls += ' wifi-cmd-pending';
      statusVi = 'Đang chờ ESP32 nhận lệnh';
    } else if (latest.status === 'in_progress') {
      cls += ' wifi-cmd-pending';
      statusVi = 'ESP32 đang thực thi';
    } else if (latest.status === 'succeeded') {
      cls += ' wifi-cmd-ok';
      statusVi = 'Thành công';
    } else if (latest.status === 'failed') {
      cls += ' wifi-cmd-err';
      statusVi = 'Thất bại';
    } else if (latest.status === 'expired') {
      cls += ' wifi-cmd-warn';
      statusVi = 'Hết hạn';
    }

    const errText =
      latest.status === 'failed' || latest.status === 'expired'
        ? translateWifiError(latest.error_code, latest.error_message)
        : '';
    const timeStr = latest.acked_at || latest.created_at;
    const parsedTime = timeStr ? SD.formatTime(SD.parseDateUTC(timeStr)) : '';

    box.style.display = '';
    box.className = cls;
    box.innerHTML = `
      <div class="wifi-cmd-head">
        <strong>${SD.escapeHtml(formatActionLabel(latest.action))} → "${SD.escapeHtml(latest.ssid)}"</strong>
        <span class="wifi-cmd-state">${SD.escapeHtml(statusVi)}</span>
      </div>
      ${errText ? `<div class="wifi-cmd-detail">${SD.escapeHtml(errText)}</div>` : ''}
      ${parsedTime ? `<div class="wifi-cmd-time tabular-nums">Cập nhật: ${SD.escapeHtml(parsedTime)}</div>` : ''}
    `;
  }

  function renderWifiOverview(overview) {
    lastOverview = overview;
    const status = overview?.wifi_status || null;
    const connectedEl = document.getElementById('wifi-connected-ssid');
    const rssiEl = document.getElementById('wifi-connected-rssi');
    const apEl = document.getElementById('wifi-ap-ssid-badge');
    const listEl = document.getElementById('wifi-saved-list');

    if (connectedEl) {
      connectedEl.textContent = status?.connected_ssid || 'Chưa đồng bộ';
    }
    if (rssiEl) {
      rssiEl.className = `metric-badge ${formatRssiBadgeClass(status?.rssi)}`;
      rssiEl.textContent = formatRssiLabel(status?.rssi);
    }
    if (apEl) {
      apEl.textContent = status?.ap_ssid || 'SmartSoil-Setup-XXXX';
    }

    const apInput = document.getElementById('wifi-ap-ssid-input');
    if (apInput && status?.ap_ssid && !apInput.dataset.userEdited && document.activeElement !== apInput) {
      apInput.value = status.ap_ssid;
      renderOfflineQr();
    }

    renderCommandBanner(overview);

    if (!listEl) return;
    const saved = Array.isArray(status?.saved_networks) ? status.saved_networks : [];
    if (saved.length === 0) {
      listEl.innerHTML =
        '<div class="wifi-empty-note">Chưa có danh sách Wi-Fi đồng bộ từ ESP32. Khi mạch kết nối máy chủ, danh sách SSID đã lưu trong NVS sẽ hiển thị tại đây.</div>';
      return;
    }

    listEl.innerHTML = saved
      .map((item) => {
        const isConnected = Boolean(item.is_connected || (status?.connected_ssid && item.ssid === status.connected_ssid));
        const isSoleConnected = isConnected && saved.length <= 1;
        const rssiBadge =
          item.rssi != null
            ? `<span class="metric-badge ${formatRssiBadgeClass(item.rssi)}">${SD.escapeHtml(String(item.rssi))} dBm</span>`
            : '';
        const connBadge = isConnected
          ? '<span class="metric-badge badge-optimal">Đang kết nối</span>'
          : '<span class="metric-badge badge-neutral">Đã lưu</span>';
        return `
          <div class="wifi-network-row">
            <div class="wifi-network-meta">
              <div class="wifi-network-ssid mono-code">${SD.escapeHtml(item.ssid)}</div>
              <div class="wifi-network-badges">${connBadge} ${rssiBadge}</div>
            </div>
            <button type="button"
                    class="btn btn-danger-outline btn-sm wifi-forget-btn"
                    data-ssid="${SD.escapeHtml(item.ssid || '')}"
                    data-sole="${isSoleConnected ? '1' : '0'}">
              <i class="fa-solid fa-trash-can" aria-hidden="true"></i>
              <span>Quên mạng</span>
            </button>
          </div>
        `;
      })
      .join('');
  }

  async function fetchWifiOverview() {
    if (!deviceId()) return;
    try {
      const res = await SD.authFetch(`/api/v1/farms/devices/${encodeURIComponent(deviceId())}/wifi`);
      if (!res.ok) return;
      const data = await res.json();
      renderWifiOverview(data);
    } catch (err) {
      console.warn('Cảnh báo tải thông tin Wi-Fi ESP32:', err);
    }
  }

  async function submitWifiCommand(action) {
    if (isWifiSubmitting) return;
    if (!deviceId()) {
      setWifiFeedback('Chưa có máy đo được kết nối để gửi lệnh Wi-Fi.', 'warn');
      return;
    }
    const ssidEl = document.getElementById('wifi-ssid-input');
    const passEl = document.getElementById('wifi-password-input');
    const ssid = (ssidEl?.value || '').trim();
    const password = passEl?.value || '';

    if (!ssid) {
      setWifiFeedback('Vui lòng nhập tên Wi-Fi (SSID) 2.4 GHz.', 'warn');
      return;
    }
    if (encodeUtf8Bytes(ssid).length > 32) {
      setWifiFeedback('Tên Wi-Fi (SSID) không được vượt quá 32 byte UTF-8.', 'warn');
      return;
    }
    if (password.length > 0 && (password.length < 8 || password.length > 63)) {
      setWifiFeedback('Mật khẩu Wi-Fi phải để trống (mạng mở) hoặc dài từ 8 đến 63 ký tự.', 'warn');
      return;
    }

    isWifiSubmitting = true;
    setWifiFeedback(
      action === 'switch'
        ? `Đang gửi lệnh đổi sang "${ssid}" (tự rollback nếu mất kết nối)...`
        : `Đang lưu sẵn "${ssid}" vào hàng đợi cho ESP32...`,
      ''
    );

    try {
      const res = await SD.authFetch(`/api/v1/farms/devices/${encodeURIComponent(deviceId())}/wifi/commands`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action,
          ssid,
          password,
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      if (passEl) passEl.value = '';
      setWifiFeedback(
        action === 'switch'
          ? `Đã đưa lệnh đổi sang "${ssid}" vào hàng đợi (#${data.id}). ESP32 sẽ thử kết nối & kiểm tra máy chủ trước khi lưu.`
          : `Đã đưa lệnh lưu sẵn "${ssid}" vào hàng đợi (#${data.id}).`,
        'ok'
      );
      await fetchWifiOverview();
    } catch (err) {
      setWifiFeedback(`Lỗi gửi lệnh Wi-Fi: ${err.message}`, 'err');
    } finally {
      isWifiSubmitting = false;
    }
  }

  async function forgetWifiNetwork(ssid, isSoleConnected) {
    if (!ssid || isWifiSubmitting || !deviceId()) return;
    const msg = isSoleConnected
      ? `CẢNH BÁO: "${ssid}" là mạng Wi-Fi DUY NHẤT đang kết nối! Xóa mạng này sẽ ngắt kết nối ESP32 và chuyển thiết bị sang chế độ Captive Portal (${lastOverview?.wifi_status?.ap_ssid || 'SmartSoil-Setup-XXXX'}). Bạn chắc chắn muốn tiếp tục?`
      : `Xóa mạng Wi-Fi "${ssid}" khỏi bộ nhớ ESP32?`;
    if (!window.confirm(msg)) return;

    isWifiSubmitting = true;
    setWifiFeedback(`Đang gửi lệnh quên mạng "${ssid}"...`, '');
    try {
      const res = await SD.authFetch(`/api/v1/farms/devices/${encodeURIComponent(deviceId())}/wifi/commands`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          action: 'forget',
          ssid,
          confirm_disconnect: Boolean(isSoleConnected),
        }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) {
        throw new Error(data.detail || `HTTP ${res.status}`);
      }
      setWifiFeedback(`Đã gửi lệnh quên mạng "${ssid}" (#${data.id}).`, 'ok');
      await fetchWifiOverview();
    } catch (err) {
      setWifiFeedback(`Lỗi xóa mạng Wi-Fi: ${err.message}`, 'err');
    } finally {
      isWifiSubmitting = false;
    }
  }

  function toggleWifiPasswordVisibility() {
    const input = document.getElementById('wifi-password-input');
    const icon = document.getElementById('wifi-password-eye-icon');
    if (!input) return;
    const show = input.type === 'password';
    input.type = show ? 'text' : 'password';
    if (icon) {
      icon.className = show ? 'fa-solid fa-eye-slash' : 'fa-solid fa-eye';
    }
  }

  function renderOfflineQr() {
    const container = document.getElementById('wifi-qr-container');
    const caption = document.getElementById('wifi-qr-caption');
    const apSsidEl = document.getElementById('wifi-ap-ssid-input');
    const apPassEl = document.getElementById('wifi-ap-pass-input');
    if (!container) return;

    const apSsid = (apSsidEl?.value || '').trim() || 'SmartSoil-Setup-XXXX';
    const apPass = apPassEl?.value || '';
    try {
      const payload = buildWifiQrPayload(apSsid, apPass);
      container.innerHTML = renderQrSvg(payload, 188);
      if (caption) {
        caption.textContent = `AP: ${apSsid} • Cổng cấu hình: ${OFFLINE_PORTAL_URL}`;
      }
    } catch (err) {
      container.innerHTML = `<div class="wifi-empty-note">${SD.escapeHtml(err.message)}</div>`;
    }
  }

  async function copyApPassword() {
    const apPassEl = document.getElementById('wifi-ap-pass-input');
    const btnLabel = document.getElementById('wifi-copy-ap-label');
    const text = apPassEl?.value || '';
    if (!text) return;
    try {
      if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
        await navigator.clipboard.writeText(text);
      } else {
        apPassEl.select();
        document.execCommand('copy');
      }
      if (btnLabel) {
        btnLabel.textContent = 'Đã sao chép!';
        setTimeout(() => {
          btnLabel.textContent = 'Sao chép mật khẩu AP';
        }, 1600);
      }
    } catch (_) {
      setWifiFeedback('Không thể tự động sao chép, vui lòng sao chép thủ công mật khẩu AP.', 'warn');
    }
  }

  function bindWifiEvents() {
    const apSsidEl = document.getElementById('wifi-ap-ssid-input');
    const apPassEl = document.getElementById('wifi-ap-pass-input');
    const savedListEl = document.getElementById('wifi-saved-list');
    if (apSsidEl) {
      apSsidEl.addEventListener('input', () => {
        apSsidEl.dataset.userEdited = '1';
        renderOfflineQr();
      });
    }
    if (apPassEl) {
      apPassEl.addEventListener('input', renderOfflineQr);
    }
    if (savedListEl && !savedListEl.dataset.delegatedClick) {
      savedListEl.dataset.delegatedClick = '1';
      savedListEl.addEventListener('click', (event) => {
        const target = event.target;
        const btn = target && typeof target.closest === 'function' ? target.closest('button[data-ssid]') : null;
        if (!btn) return;
        forgetWifiNetwork(btn.dataset.ssid || '', btn.dataset.sole === '1');
      });
    }
    renderOfflineQr();
  }

  if (SD && typeof SD.onTabChange === 'function') {
    SD.onTabChange((tab) => {
      if (tab === 'system') {
        renderOfflineQr();
      }
    });
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', bindWifiEvents);
  } else {
    bindWifiEvents();
  }

  const api = {
    buildWifiQrPayload,
    generateQrMatrix,
    renderQrSvg,
    fetchWifiOverview,
    submitWifiCommand,
    forgetWifiNetwork,
    toggleWifiPasswordVisibility,
    renderOfflineQr,
    copyApPassword,
    OFFLINE_PORTAL_URL,
  };

  if (SD) {
    SD.wifi = api;
    SD.registerModule('wifi', api);
  }

  window.submitWifiCommand = submitWifiCommand;
  window.forgetWifiNetwork = forgetWifiNetwork;
  window.toggleWifiPasswordVisibility = toggleWifiPasswordVisibility;
  window.copyApPassword = copyApPassword;
})();
