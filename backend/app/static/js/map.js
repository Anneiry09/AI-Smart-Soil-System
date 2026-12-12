(function () {
  'use strict';

  const SD = window.SoilDashboard;

  let soilMap = null;
  let mapLayerGroup = null;
  let draggablePinMarker = null;
  let mapInitializedBounds = false;
  let pendingBounds = null;
  let cachedZones = [];
  let cachedUnpinnedMedians = [];
  let isPinSubmitting = false;
  let isDrawingBoundary = false;
  let manualBoundaryLatLngs = [];
  let manualDrawLayer = null;
  let currentZoneBoundaryLocked = false;
  let currentZoneBoundarySource = 'auto';

  function setStatusMessage(htmlContent, level) {
    const statusEl = document.getElementById('geo-checkin-status');
    if (!statusEl) return;
    const cls =
      level === 'ok'
        ? 'status-msg-ok'
        : level === 'err'
          ? 'status-msg-err'
          : level === 'warn'
            ? 'status-msg-warn'
            : '';
    statusEl.innerHTML = cls ? `<span class="${cls}">${htmlContent}</span>` : htmlContent;
  }

  function getMetricColor(metric, val) {
    if (val == null) return '#6C8078';
    if (metric === 'health_score') {
      if (val >= 75) return '#157347';
      if (val >= 45) return '#D97706';
      return '#DC2626';
    }
    if (metric === 'moisture') {
      if (val < 35) return '#DC2626';
      if (val <= 75) return '#157347';
      return '#0284C7';
    }
    if (metric === 'ph') {
      if (val < 5.5) return '#DC2626';
      if (val <= 7.2) return '#157347';
      return '#7C3AED';
    }
    if (metric === 'ec') {
      if (val < 400) return '#D97706';
      if (val <= 1500) return '#157347';
      return '#DC2626';
    }
    return val > 34 ? '#DC2626' : '#0284C7';
  }

  function formatAreaDisplay(areaM2) {
    const m2 = Number(areaM2 || 0);
    if (m2 <= 0) return '0 m²';
    const ha = (m2 / 10000).toFixed(4);
    return `${m2.toLocaleString('vi-VN', { maximumFractionDigits: 1 })} m² (${ha} ha)`;
  }

  function setPinInputs(lat, lon) {
    const latEl = document.getElementById('geo-lat-input');
    const lonEl = document.getElementById('geo-lon-input');
    if (latEl) latEl.value = Number(lat).toFixed(6);
    if (lonEl) lonEl.value = Number(lon).toFixed(6);
  }

  function isMapContainerVisible() {
    const el = document.getElementById('soil-leaflet-map');
    return Boolean(el && el.offsetWidth > 0 && el.offsetHeight > 0);
  }

  function applyPendingBoundsIfVisible() {
    if (!soilMap || !pendingBounds || pendingBounds.length === 0 || mapInitializedBounds) return;
    if (!isMapContainerVisible()) return;
    soilMap.fitBounds(pendingBounds, { padding: [36, 36], maxZoom: 19 });
    mapInitializedBounds = true;
    pendingBounds = null;
  }

  function placeOrMoveDraggablePin(lat, lon, panMap = false, syncInputs = true) {
    initSoilMap();
    if (!soilMap) return;
    if (!draggablePinMarker) {
      const pinIcon = L.divIcon({
        className: 'custom-drag-pin',
        html: '<div style="width:22px;height:22px;border-radius:50%;background:#D97706;border:3px solid #FFFFFF;box-shadow:0 2px 10px rgba(19,34,28,0.45);cursor:grab;"></div>',
        iconSize: [22, 22],
        iconAnchor: [11, 11],
      });
      draggablePinMarker = L.marker([lat, lon], {
        draggable: true,
        icon: pinIcon,
        zIndexOffset: 1000,
      })
        .addTo(soilMap)
        .bindTooltip('Kéo ghim đến đúng vị trí cắm cảm biến', {
          direction: 'top',
          offset: [0, -10],
        });

      draggablePinMarker.on('dragend', () => {
        const pos = draggablePinMarker.getLatLng();
        setPinInputs(pos.lat, pos.lng);
        setStatusMessage(
          `Đã tinh chỉnh ghim: ${pos.lat.toFixed(6)}, ${pos.lng.toFixed(6)}. Bấm nút xác nhận để lưu.`,
          'warn'
        );
      });
    } else {
      draggablePinMarker.setLatLng([lat, lon]);
    }
    if (syncInputs) {
      setPinInputs(lat, lon);
    }
    if (panMap && isMapContainerVisible()) {
      soilMap.setView([lat, lon], Math.max(soilMap.getZoom(), 18));
    }
  }

  function syncDraggablePinFromInputs() {
    const lat = parseFloat(document.getElementById('geo-lat-input')?.value);
    const lon = parseFloat(document.getElementById('geo-lon-input')?.value);
    if (
      !Number.isNaN(lat) &&
      !Number.isNaN(lon) &&
      lat >= -90 &&
      lat <= 90 &&
      lon >= -180 &&
      lon <= 180
    ) {
      placeOrMoveDraggablePin(lat, lon, false, false);
    }
  }

  function initSoilMap() {
    if (soilMap || typeof L === 'undefined') return;
    const container = document.getElementById('soil-leaflet-map');
    if (!container) return;

    const sat = L.tileLayer(
      'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
      {
        maxNativeZoom: 17,
        maxZoom: 22,
        attribution: '&copy; Esri World Imagery',
      }
    );
    const osm = L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png', {
      maxNativeZoom: 19,
      maxZoom: 22,
      attribution: '&copy; OpenStreetMap',
    });

    soilMap = L.map('soil-leaflet-map', {
      center: [10.8231, 106.6297],
      zoom: 17,
      maxZoom: 22,
      layers: [sat],
    });
    L.control.layers({ 'Ảnh vệ tinh (Esri)': sat, 'Bản đồ đường (OSM)': osm }).addTo(soilMap);
    mapLayerGroup = L.layerGroup().addTo(soilMap);
    manualDrawLayer = L.layerGroup().addTo(soilMap);

    soilMap.on('click', (e) => {
      if (isDrawingBoundary) {
        addManualBoundaryVertex(e.latlng.lat, e.latlng.lng);
        return;
      }
      placeOrMoveDraggablePin(e.latlng.lat, e.latlng.lng, false);
      setStatusMessage(
        `Đã đặt ghim tại (${e.latlng.lat.toFixed(6)}, ${e.latlng.lng.toFixed(
          6
        )}). Kéo tinh chỉnh rồi bấm xác nhận.`,
        'warn'
      );
    });
  }

  function updatePinButtonAndHint() {
    const mode = document.getElementById('geo-deploy-mode')?.value || 'PORTABLE';
    const pickerWrap = document.getElementById('geo-record-picker-wrap');
    const sel = document.getElementById('geo-record-select');
    const hint = document.getElementById('geo-record-age-hint');
    const btn = document.getElementById('btn-confirm-pin');

    if (pickerWrap) {
      pickerWrap.style.display = mode === 'FIXED' ? 'none' : '';
    }

    if (mode === 'FIXED') {
      if (btn) btn.disabled = isPinSubmitting;
      return;
    }

    const selectedId = sel && sel.value ? parseInt(sel.value, 10) : null;
    const rec = cachedUnpinnedMedians.find((r) => r.id === selectedId) || null;

    if (!rec) {
      if (hint) {
        hint.className = 'geo-age-hint geo-age-empty';
        hint.textContent =
          'Chưa có lô Trung vị nào chưa chốt — hãy bấm "Đo 1 lô (10 mẫu)" ở thanh điều khiển phía trên để đo điểm mới.';
      }
      if (btn) btn.disabled = true;
      return;
    }

    if (btn) btn.disabled = isPinSubmitting;

    const recDate = SD.parseDateUTC(rec.created_at);
    const ageSec = recDate ? Math.max(0, (Date.now() - recDate.getTime()) / 1000) : 0;
    const relTxt = SD.getRelativeTimeString(ageSec);
    if (hint) {
      if (ageSec > 900) {
        hint.className = 'geo-age-hint geo-age-warn';
        hint.textContent = `Lưu ý: TV #${rec.id} được đo ${relTxt} (cũ hơn 15 phút) — kiểm tra lại để tránh gắn nhầm vị trí.`;
      } else {
        hint.className = 'geo-age-hint';
        hint.textContent = `Sẵn sàng chốt 1-1 cho TV #${rec.id} (${rec.sample_count || 1} mẫu • đo ${relTxt}).`;
      }
    }
  }

  function onUnpinnedRecordChange() {
    updatePinButtonAndHint();
  }

  async function loadUnpinnedMedians() {
    const sel = document.getElementById('geo-record-select');
    if (!sel) return;
    const prevVal = sel.value;
    try {
      const res = await fetch('/api/v1/telemetry/unpinned-medians?device_id=ESP32_SOIL_01&limit=20');
      if (!res.ok) return;
      const list = await res.json();
      cachedUnpinnedMedians = Array.isArray(list) ? list : [];

      if (cachedUnpinnedMedians.length === 0) {
        sel.innerHTML = '<option value="">(Không có bản ghi Trung vị chưa chốt)</option>';
      } else {
        sel.innerHTML = cachedUnpinnedMedians
          .map((r) => {
            const d = SD.parseDateUTC(r.created_at);
            const ageSec = d ? Math.max(0, (Date.now() - d.getTime()) / 1000) : 0;
            const env = r.environment_label ? `${r.environment_label} • ` : '';
            const qual = r.data_quality ? `[${r.data_quality}]` : '';
            const text = `TV #${r.id} • ${env}pH ${Number(r.ph).toFixed(1)} • Ẩm ${Number(
              r.moisture
            ).toFixed(0)}% ${qual} (${SD.getRelativeTimeString(ageSec)})`;
            return `<option value="${r.id}">${SD.escapeHtml(text)}</option>`;
          })
          .join('');
        if (prevVal && cachedUnpinnedMedians.some((r) => String(r.id) === String(prevVal))) {
          sel.value = prevVal;
        }
      }
      updatePinButtonAndHint();
    } catch (err) {
      console.warn('Cảnh báo tải bản ghi trung vị chưa chốt:', err);
    }
  }

  function onDeployModeChange() {
    const mode = document.getElementById('geo-deploy-mode')?.value || 'PORTABLE';
    const btn = document.getElementById('btn-confirm-pin');
    if (!btn) return;
    if (mode === 'FIXED') {
      btn.innerHTML =
        '<i class="fa-solid fa-tower-broadcast" aria-hidden="true"></i> Lưu vị trí cố định';
    } else {
      btn.innerHTML = '<i class="fa-solid fa-map-pin" aria-hidden="true"></i> Chốt điểm tại ghim';
    }
    updatePinButtonAndHint();
  }

  function onZoneSelectionChange() {
    if (isDrawingBoundary) {
      cancelManualBoundaryMode(true);
    }
    mapInitializedBounds = false;
    pendingBounds = null;
    refreshSoilMap();
  }

  async function loadZonesDropdown() {
    const sel = document.getElementById('geo-zone-select');
    if (!sel) return;
    const prevVal = sel.value;
    try {
      const zRes = await fetch('/api/v1/farms/zones');
      if (!zRes.ok) return;
      const zones = await zRes.json();
      cachedZones = Array.isArray(zones) ? zones : [];
      sel.innerHTML =
        '<option value="">Tất cả điểm (Tổng quan)</option>' +
        cachedZones
          .map(
            (z) =>
              `<option value="${z.id}">${SD.escapeHtml(z.farm_name)} — ${SD.escapeHtml(
                z.name
              )} (#${z.id})</option>`
          )
          .join('');
      if (prevVal && cachedZones.some((z) => String(z.id) === String(prevVal))) {
        sel.value = prevVal;
      }
    } catch (err) {
      console.warn('Cảnh báo tải danh sách vùng:', err);
    }
  }

  async function quickCreateZonePrompt() {
    const zoneName = prompt('Nhập tên lô hoặc khu vực trồng mới (ví dụ: Vườn Sầu Riêng Lô A):');
    if (!zoneName || !zoneName.trim()) return;
    try {
      let farms = [];
      const fRes = await fetch('/api/v1/farms/');
      if (fRes.ok) farms = await fRes.json();
      let farmId = farms.length > 0 ? farms[0].id : null;
      if (!farmId) {
        const createFarmRes = await SD.adminFetch('/api/v1/farms/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ name: 'Trang trại chính', location: 'Việt Nam' }),
        });
        if (!createFarmRes.ok) throw new Error('Không tạo được trang trại mặc định');
        const createdFarm = await createFarmRes.json();
        farmId = createdFarm.id;
      }
      const zRes = await SD.adminFetch(`/api/v1/farms/${farmId}/zones`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: zoneName.trim() }),
      });
      if (!zRes.ok) throw new Error(`HTTP ${zRes.status}`);
      const createdZone = await zRes.json();
      await loadZonesDropdown();
      const sel = document.getElementById('geo-zone-select');
      if (sel) sel.value = String(createdZone.id);
      if (isDrawingBoundary) {
        cancelManualBoundaryMode(true);
      }
      setStatusMessage(
        `Đã tạo vùng "${SD.escapeHtml(createdZone.name)}" (#${createdZone.id}).`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      refreshSoilMap();
    } catch (err) {
      setStatusMessage(`Lỗi tạo vùng: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  function panToBrowserHint() {
    if (
      window.location.protocol !== 'https:' &&
      window.location.hostname !== 'localhost' &&
      window.location.hostname !== '127.0.0.1'
    ) {
      setStatusMessage(
        'Cần kết nối HTTPS để đọc vị trí trình duyệt. Hãy click trực tiếp lên ảnh vệ tinh.',
        'warn'
      );
      return;
    }
    if (!navigator.geolocation) {
      setStatusMessage('Trình duyệt không hỗ trợ định vị.', 'warn');
      return;
    }
    setStatusMessage('Đang dò vị trí sơ bộ để đưa bản đồ tới khu vực của bạn...', '');
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        placeOrMoveDraggablePin(pos.coords.latitude, pos.coords.longitude, true);
        setStatusMessage(
          `Vị trí sơ bộ (±${Math.round(
            pos.coords.accuracy
          )}m). Hãy kéo ghim vàng về đúng vị trí thực tế trước khi xác nhận.`,
          'warn'
        );
      },
      (err) => {
        setStatusMessage(
          `Không lấy được vị trí trình duyệt (${SD.escapeHtml(
            err.message
          )}). Hãy click trực tiếp trên bản đồ.`,
          'warn'
        );
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 0 }
    );
  }

  async function confirmPinAction() {
    if (isPinSubmitting) return;
    const mode = document.getElementById('geo-deploy-mode')?.value || 'PORTABLE';
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    const zoneId = zoneIdRaw ? parseInt(zoneIdRaw, 10) : null;
    const lat = parseFloat(document.getElementById('geo-lat-input')?.value);
    const lon = parseFloat(document.getElementById('geo-lon-input')?.value);
    const labelInput = document.getElementById('geo-label-input');
    const label = labelInput && labelInput.value.trim() ? labelInput.value.trim() : null;
    const envLabelInput = document.getElementById('geo-env-label-input');
    const envLabel = envLabelInput && envLabelInput.value.trim() ? envLabelInput.value.trim() : null;
    const recSel = document.getElementById('geo-record-select');
    const selectedRecordId = recSel && recSel.value ? parseInt(recSel.value, 10) : null;
    const btn = document.getElementById('btn-confirm-pin');

    if (Number.isNaN(lat) || Number.isNaN(lon)) {
      setStatusMessage(
        'Vui lòng click lên bản đồ vệ tinh hoặc nhập Vĩ độ/Kinh độ trước khi xác nhận.',
        'err'
      );
      return;
    }

    if (mode === 'PORTABLE' && !selectedRecordId) {
      setStatusMessage(
        'Chưa có bản ghi Trung vị chưa chốt nào. Hãy bấm "Đo 1 lô (10 mẫu)" trước khi chốt điểm.',
        'warn'
      );
      return;
    }

    isPinSubmitting = true;
    if (btn) btn.disabled = true;
    setStatusMessage('Đang gửi yêu cầu lưu tọa độ...', '');
    try {
      if (mode === 'FIXED') {
        const res = await SD.adminFetch('/api/v1/farms/devices/ESP32_SOIL_01/location', {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            deployment_mode: 'FIXED',
            latitude: lat,
            longitude: lon,
            zone_id: zoneId,
          }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        setStatusMessage(
          `Đã chuyển ESP32_SOIL_01 sang chế độ FIXED tại (${lat.toFixed(6)}, ${lon.toFixed(
            6
          )}).`,
          'ok'
        );
      } else {
        const pinPayload = {
          device_id: 'ESP32_SOIL_01',
          telemetry_record_id: selectedRecordId,
          zone_id: zoneId,
          latitude: lat,
          longitude: lon,
          gps_accuracy_m: null,
          point_label: label,
        };
        if (envLabel) {
          pinPayload.environment_label = envLabel;
        }
        const res = await SD.adminFetch('/api/v1/telemetry/pin-point', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(pinPayload),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
        setStatusMessage(
          `Đã chốt 1-1 cho TV #${data.id} (${data.sample_count} mẫu) tại (${lat.toFixed(
            6
          )}, ${lon.toFixed(6)}).`,
          'ok'
        );
        if (labelInput) labelInput.value = '';
        if (envLabelInput) envLabelInput.value = '';
      }
      const tasks = [refreshSoilMap(), loadUnpinnedMedians()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    } finally {
      isPinSubmitting = false;
      updatePinButtonAndHint();
    }
  }

  function renderBoundaryControlsState(hasZoneSelected) {
    const statusBadge = document.getElementById('geo-boundary-status');
    const lockBtn = document.getElementById('btn-toggle-boundary-lock');
    const rebuildBtn = document.getElementById('btn-rebuild-boundary');
    const drawBtn = document.getElementById('btn-draw-boundary');

    if (!hasZoneSelected) {
      if (statusBadge) {
        statusBadge.className = 'metric-badge badge-neutral';
        statusBadge.textContent = 'Chưa chọn lô';
      }
      if (lockBtn) {
        lockBtn.disabled = true;
        lockBtn.innerHTML = '<i class="fa-solid fa-lock" aria-hidden="true"></i> Khóa ranh giới';
      }
      if (rebuildBtn) {
        rebuildBtn.disabled = false;
        rebuildBtn.title = '';
      }
      if (drawBtn) {
        drawBtn.disabled = false;
      }
      return;
    }

    const srcLabel = currentZoneBoundarySource === 'manual' ? 'Thủ công' : 'Tự động';
    if (statusBadge) {
      if (currentZoneBoundaryLocked) {
        statusBadge.className = 'metric-badge badge-warning';
        statusBadge.textContent = `${srcLabel} • Đã khóa`;
      } else {
        statusBadge.className = 'metric-badge badge-optimal';
        statusBadge.textContent = srcLabel;
      }
    }

    if (lockBtn) {
      lockBtn.disabled = false;
      lockBtn.innerHTML = currentZoneBoundaryLocked
        ? '<i class="fa-solid fa-lock-open" aria-hidden="true"></i> Mở khóa ranh giới'
        : '<i class="fa-solid fa-lock" aria-hidden="true"></i> Khóa ranh giới';
    }

    if (rebuildBtn) {
      rebuildBtn.disabled = currentZoneBoundaryLocked;
      rebuildBtn.title = currentZoneBoundaryLocked
        ? 'Ranh giới đang bị khóa — hãy mở khóa trước khi dựng lại'
        : 'Dựng lại ranh giới từ các điểm đo trong lô';
    }
  }

  function renderManualBoundaryPreview() {
    if (!manualDrawLayer) return;
    manualDrawLayer.clearLayers();

    const countEl = document.getElementById('geo-draw-count');
    if (countEl) {
      countEl.textContent = `${manualBoundaryLatLngs.length} đỉnh`;
    }

    if (manualBoundaryLatLngs.length >= 3) {
      L.polygon(manualBoundaryLatLngs, {
        color: '#157347',
        weight: 2.5,
        dashArray: '6, 4',
        fillColor: '#157347',
        fillOpacity: 0.16,
      }).addTo(manualDrawLayer);
    } else if (manualBoundaryLatLngs.length === 2) {
      L.polyline(manualBoundaryLatLngs, {
        color: '#157347',
        weight: 2.5,
        dashArray: '6, 4',
      }).addTo(manualDrawLayer);
    }

    manualBoundaryLatLngs.forEach((ll, idx) => {
      L.circleMarker(ll, {
        radius: 6,
        color: '#FFFFFF',
        weight: 2,
        fillColor: '#157347',
        fillOpacity: 1,
      })
        .bindTooltip(`Đỉnh ${idx + 1}`, { direction: 'top', offset: [0, -6] })
        .addTo(manualDrawLayer);
    });
  }

  function addManualBoundaryVertex(lat, lon) {
    manualBoundaryLatLngs.push([lat, lon]);
    renderManualBoundaryPreview();
    setStatusMessage(
      `Đã thêm đỉnh #${manualBoundaryLatLngs.length} (${lat.toFixed(6)}, ${lon.toFixed(
        6
      )}). Cần tối thiểu 3 đỉnh rồi bấm "Lưu đa giác".`,
      'ok'
    );
  }

  function setManualDrawUiActive(active) {
    isDrawingBoundary = active;
    const drawToolbar = document.getElementById('geo-draw-actions');
    const drawBtn = document.getElementById('btn-draw-boundary');
    const mapBox = document.getElementById('soil-leaflet-map');
    if (drawToolbar) {
      drawToolbar.style.display = active ? '' : 'none';
    }
    if (drawBtn) {
      drawBtn.innerHTML = active
        ? '<i class="fa-solid fa-pen-ruler" aria-hidden="true"></i> Đang vẽ ranh giới...'
        : '<i class="fa-solid fa-pen-ruler" aria-hidden="true"></i> Vẽ ranh giới thủ công';
    }
    if (mapBox) {
      mapBox.style.cursor = active ? 'crosshair' : '';
    }
  }

  function toggleManualBoundaryMode() {
    if (isDrawingBoundary) {
      cancelManualBoundaryMode();
      return;
    }
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage(
        'Hãy chọn một lô hoặc vùng cụ thể (hoặc bấm Tạo lô mới) trước khi vẽ ranh giới thủ công.',
        'warn'
      );
      return;
    }
    initSoilMap();
    manualBoundaryLatLngs = [];
    setManualDrawUiActive(true);
    renderManualBoundaryPreview();
    setStatusMessage(
      'Chế độ vẽ ranh giới thủ công: click lần lượt các góc khu đất trên bản đồ (tối thiểu 3 đỉnh), sau đó bấm "Lưu đa giác".',
      'warn'
    );
  }

  function undoManualBoundaryVertex() {
    if (!isDrawingBoundary || manualBoundaryLatLngs.length === 0) return;
    manualBoundaryLatLngs.pop();
    renderManualBoundaryPreview();
    setStatusMessage(
      `Đã hoàn tác đỉnh cuối (còn ${manualBoundaryLatLngs.length} đỉnh).`,
      'warn'
    );
  }

  function cancelManualBoundaryMode(silent = false) {
    manualBoundaryLatLngs = [];
    setManualDrawUiActive(false);
    if (manualDrawLayer) {
      manualDrawLayer.clearLayers();
    }
    const countEl = document.getElementById('geo-draw-count');
    if (countEl) countEl.textContent = '0 đỉnh';
    if (!silent) {
      setStatusMessage('Đã hủy chế độ vẽ ranh giới thủ công.', '');
    }
  }

  async function saveManualBoundaryAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage('Vui lòng chọn lô trồng trước khi lưu đa giác ranh giới.', 'warn');
      return;
    }
    if (manualBoundaryLatLngs.length < 3) {
      setStatusMessage(
        `Cần tối thiểu 3 đỉnh để lưu đa giác (hiện có ${manualBoundaryLatLngs.length} đỉnh).`,
        'warn'
      );
      return;
    }
    try {
      const res = await SD.adminFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          coordinates: manualBoundaryLatLngs.map(([lat, lon]) => [lon, lat]),
          boundary_locked: true,
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      cancelManualBoundaryMode(true);
      setStatusMessage(
        `Đã lưu ranh giới thủ công (${data.vertex_count} đỉnh, ${formatAreaDisplay(
          data.area_m2
        )}) và tự động khóa chống ghi đè.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    }
  }

  async function toggleBoundaryLockAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage('Hãy chọn một lô trồng trước khi khóa/mở khóa ranh giới.', 'warn');
      return;
    }
    const nextLocked = !currentZoneBoundaryLocked;
    try {
      const res = await SD.adminFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary/lock`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ boundary_locked: nextLocked }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      currentZoneBoundaryLocked = Boolean(data.boundary_locked);
      currentZoneBoundarySource = data.boundary_source || currentZoneBoundarySource;
      renderBoundaryControlsState(true);
      setStatusMessage(
        currentZoneBoundaryLocked
          ? 'Đã khóa ranh giới khu đất (chống ghi đè khi dựng lại tự động).'
          : 'Đã mở khóa ranh giới khu đất — có thể dựng lại tự động.',
        'ok'
      );
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    }
  }

  async function rebuildZoneBoundaryAction() {
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value;
    if (!zoneIdRaw) {
      setStatusMessage(
        'Hãy chọn một lô hoặc vùng cụ thể (hoặc bấm Tạo lô mới) để dựng ranh giới diện tích.',
        'warn'
      );
      return;
    }
    if (currentZoneBoundaryLocked) {
      setStatusMessage(
        'Ranh giới khu đất đang bị khóa. Hãy bấm "Mở khóa ranh giới" trước khi dựng lại.',
        'warn'
      );
      return;
    }
    const mode = document.getElementById('geo-boundary-mode')?.value || 'convex_hull';
    try {
      const res = await SD.adminFetch(`/api/v1/farms/zones/${zoneIdRaw}/boundary/rebuild`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      const vertexCount = data.vertex_count ?? data.point_count ?? 0;
      setStatusMessage(
        `Đã dựng đa giác (${SD.escapeHtml(mode)}) từ ${vertexCount} điểm, diện tích ${formatAreaDisplay(
          data.area_m2
        )}.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      await refreshSoilMap();
    } catch (err) {
      setStatusMessage(SD.escapeHtml(err.message), 'err');
    }
  }

  async function removeSingleMapPoint(recordId) {
    try {
      const res = await SD.adminFetch(`/api/v1/map/points/${recordId}`, { method: 'DELETE' });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setStatusMessage(
        `Đã gỡ điểm #${recordId} (${data.cleared_count} bản ghi) khỏi bản đồ.`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap(), loadUnpinnedMedians()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      setStatusMessage(`Lỗi gỡ điểm: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  async function clearManualPins() {
    if (
      !confirm(
        'Gỡ toàn bộ các điểm đã chốt ghim (pin_point) khỏi bản đồ? (Số đo cảm biến vẫn được giữ nguyên)'
      )
    ) {
      return;
    }
    try {
      const res = await SD.adminFetch('/api/v1/map/points?device_id=ESP32_SOIL_01&source=pin_point', {
        method: 'DELETE',
      });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      const data = await res.json();
      setStatusMessage(
        `Đã gỡ toàn bộ điểm đã chốt ghim (${data.cleared_count} bản ghi).`,
        'ok'
      );
      mapInitializedBounds = false;
      pendingBounds = null;
      const tasks = [refreshSoilMap(), loadUnpinnedMedians()];
      if (SD.telemetry) {
        tasks.push(SD.telemetry.fetchLatest(), SD.telemetry.fetchHistoryAndRender());
      }
      await Promise.all(tasks);
    } catch (err) {
      setStatusMessage(`Lỗi gỡ điểm đã chốt ghim: ${SD.escapeHtml(err.message)}`, 'err');
    }
  }

  async function refreshSoilMap() {
    initSoilMap();
    if (!soilMap || !mapLayerGroup) return;
    const metric = document.getElementById('map-metric-select')?.value || 'moisture';
    const zoneIdRaw = document.getElementById('geo-zone-select')?.value || '';
    const areaEl = document.getElementById('geo-area-info');

    try {
      mapLayerGroup.clearLayers();
      const bounds = [];

      if (zoneIdRaw) {
        const res = await fetch(`/api/v1/farms/zones/${zoneIdRaw}/map-summary`);
        if (!res.ok) return;
        const summary = await res.json();
        currentZoneBoundaryLocked = Boolean(summary.boundary_locked);
        currentZoneBoundarySource = summary.boundary_source || 'auto';
        renderBoundaryControlsState(true);

        if (areaEl) {
          const areaTxt = summary.area_m2
            ? formatAreaDisplay(summary.area_m2)
            : 'Chưa dựng đa giác';
          const lockSuffix = currentZoneBoundaryLocked ? ' • Đã khóa' : '';
          areaEl.textContent = `${summary.point_count} điểm — ${areaTxt}${lockSuffix}`;
        }

        if (summary.boundary_geojson && summary.boundary_geojson.type === 'Polygon') {
          const latlngs = summary.boundary_geojson.coordinates[0].map((c) => [c[1], c[0]]);
          L.polygon(latlngs, {
            color: '#0284C7',
            weight: 2.5,
            fillColor: '#0284C7',
            fillOpacity: 0.14,
          }).addTo(mapLayerGroup);
          latlngs.forEach((ll) => bounds.push(ll));
        }

        (summary.points || []).forEach((p) => {
          const ll = [p.latitude, p.longitude];
          bounds.push(ll);
          const metricVal =
            metric === 'health_score'
              ? p.ai_evaluation
                ? p.ai_evaluation.health_score
                : null
              : p[metric];
          const color = getMetricColor(metric, metricVal);
          const marker = L.circleMarker(ll, {
            radius: 9,
            color: '#FFFFFF',
            weight: 2.5,
            fillColor: color,
            fillOpacity: 0.95,
          }).addTo(mapLayerGroup);
          const recId = p.id ?? p.record_id;
          const modeLabel = p.location_source || (p.is_pinned_point ? 'PORTABLE' : 'FIXED');
          const rawTime = p.located_at || p.created_at || p.measured_at;
          const locTime = rawTime ? SD.formatTime(SD.parseDateUTC(rawTime)) : '--';
          const accTxt =
            p.gps_accuracy_m != null ? ` (±${Number(p.gps_accuracy_m).toFixed(1)}m)` : '';
          const profileTxt =
            p.ai_evaluation?.soil_profile_code ||
            p.ai_evaluation?.soil_profile ||
            p.ai_evaluation?.risk_level ||
            '';
          const aiHtml = p.ai_evaluation
            ? `<div class="map-popup-ai">AI: <b>${Math.round(
                p.ai_evaluation.health_score ?? 0
              )}/100</b>${profileTxt ? ` (${SD.escapeHtml(profileTxt)})` : ''}</div>`
            : '';

          marker.bindPopup(`
            <div class="map-popup">
              <strong>${SD.escapeHtml(p.point_label || 'Điểm đo')}</strong> (#${recId})<br/>
              <small>${SD.escapeHtml(p.device_id)} [${SD.escapeHtml(modeLabel)}] — ${
                p.sample_count || 1
              } mẫu</small><br/>
              <small>Tọa độ: ${Number(p.latitude).toFixed(6)}, ${Number(p.longitude).toFixed(
                6
              )}${accTxt}</small><br/>
              <small>Thời gian: ${locTime}</small>
              <hr/>
              Ẩm: <b>${p.moisture}%</b> | Nhiệt: <b>${p.temperature}°C</b><br/>
              pH: <b>${p.ph}</b> | EC: <b>${Math.round(p.ec)} µS/cm</b><br/>
              NPK: <b>${Math.round(p.nitrogen || 0)} - ${Math.round(
                p.phosphorus || 0
              )} - ${Math.round(p.potassium || 0)}</b>
              ${aiHtml}
              <button type="button" class="map-popup-remove" onclick="removeSingleMapPoint(${recId})">
                Gỡ điểm này khỏi bản đồ
              </button>
            </div>
          `);
        });
      } else {
        currentZoneBoundaryLocked = false;
        currentZoneBoundarySource = 'auto';
        renderBoundaryControlsState(false);
        const mapMetric = metric === 'health_score' ? 'moisture' : metric;
        const res = await fetch(`/api/v1/map/geojson?metric=${encodeURIComponent(mapMetric)}`);
        if (!res.ok) return;
        const payload = await res.json();

        if (areaEl) {
          if (payload.geometry_mode === 'polygon') {
            areaEl.textContent = `${payload.point_count} điểm — ${formatAreaDisplay(
              payload.area_m2
            )}`;
          } else if (payload.geometry_mode === 'line') {
            areaEl.textContent = `${payload.point_count} điểm — Cách nhau ${payload.distance_m} m`;
          } else {
            areaEl.textContent = `${payload.point_count} điểm`;
          }
        }

        (payload.idw_grid || []).forEach((cell) => {
          L.circleMarker([cell.lat, cell.lon], {
            radius: 10,
            stroke: false,
            fillColor: getMetricColor(mapMetric, cell.value),
            fillOpacity: 0.28,
          }).addTo(mapLayerGroup);
        });

        (payload.geojson?.features || []).forEach((feat) => {
          const g = feat.geometry;
          const p = feat.properties || {};
          if (g.type === 'Polygon') {
            const latlngs = g.coordinates[0].map((c) => [c[1], c[0]]);
            L.polygon(latlngs, {
              color: '#0284C7',
              weight: 2.5,
              fillColor: '#0284C7',
              fillOpacity: 0.14,
            }).addTo(mapLayerGroup);
            latlngs.forEach((ll) => bounds.push(ll));
          } else if (g.type === 'LineString') {
            const latlngs = g.coordinates.map((c) => [c[1], c[0]]);
            L.polyline(latlngs, {
              color: '#D97706',
              weight: 2.5,
              dashArray: '6, 6',
            }).addTo(mapLayerGroup);
            latlngs.forEach((ll) => bounds.push(ll));
          } else if (g.type === 'Point') {
            const ll = [g.coordinates[1], g.coordinates[0]];
            bounds.push(ll);
            const color = getMetricColor(mapMetric, p[mapMetric]);
            const marker = L.circleMarker(ll, {
              radius: 8,
              color: '#FFFFFF',
              weight: 2.5,
              fillColor: color,
              fillOpacity: 0.95,
            }).addTo(mapLayerGroup);
            const locTime = p.located_at
              ? SD.formatTime(SD.parseDateUTC(p.located_at))
              : p.created_at
                ? SD.formatTime(SD.parseDateUTC(p.created_at))
                : '--';

            marker.bindPopup(`
              <div class="map-popup">
                <strong>${SD.escapeHtml(p.location_label || 'Điểm đo')}</strong> (#${p.id})<br/>
                <small>Thiết bị: ${SD.escapeHtml(p.device_id)} (${
                  p.sample_count || 1
                } mẫu trung vị)</small><br/>
                <small>Tọa độ: ${Number(p.latitude).toFixed(6)}, ${Number(
                  p.longitude
                ).toFixed(6)}</small><br/>
                <small>Thời gian vị trí: ${locTime}</small>
                <hr/>
                Ẩm: <b>${p.moisture}%</b> | Nhiệt: <b>${p.temperature}°C</b><br/>
                pH: <b>${p.ph}</b> | EC: <b>${Math.round(p.ec)} µS/cm</b><br/>
                NPK: <b>${Math.round(p.nitrogen || 0)} - ${Math.round(
                  p.phosphorus || 0
                )} - ${Math.round(p.potassium || 0)}</b>
                <button type="button" class="map-popup-remove" onclick="removeSingleMapPoint(${
                  p.id
                })">
                  Gỡ điểm này khỏi bản đồ
                </button>
              </div>
            `);
          }
        });
      }

      if (bounds.length > 0) {
        if (!isMapContainerVisible()) {
          mapInitializedBounds = false;
          pendingBounds = bounds;
        } else if (!mapInitializedBounds) {
          pendingBounds = bounds;
          applyPendingBoundsIfVisible();
        }
      } else {
        pendingBounds = null;
      }
      await loadUnpinnedMedians();
    } catch (err) {
      console.warn('Cảnh báo tải bản đồ:', err);
    }
  }

  SD.onTabChange((tab) => {
    if (tab !== 'map') return;
    initSoilMap();
    loadUnpinnedMedians();
    requestAnimationFrame(() => {
      setTimeout(() => {
        if (soilMap) {
          soilMap.invalidateSize();
          applyPendingBoundsIfVisible();
        }
      }, 60);
    });
  });

  const api = {
    initSoilMap,
    refreshSoilMap,
    loadZonesDropdown,
    loadUnpinnedMedians,
    onUnpinnedRecordChange,
    confirmPinAction,
    panToBrowserHint,
    rebuildZoneBoundaryAction,
    toggleBoundaryLockAction,
    toggleManualBoundaryMode,
    undoManualBoundaryVertex,
    saveManualBoundaryAction,
    cancelManualBoundaryMode,
    quickCreateZonePrompt,
    clearManualPins,
    removeSingleMapPoint,
    onDeployModeChange,
    onZoneSelectionChange,
    syncDraggablePinFromInputs,
    getCachedZones: () => cachedZones,
  };

  SD.map = api;
  SD.registerModule('map', api);

  window.refreshSoilMap = refreshSoilMap;
  window.onZoneSelectionChange = onZoneSelectionChange;
  window.onDeployModeChange = onDeployModeChange;
  window.onUnpinnedRecordChange = onUnpinnedRecordChange;
  window.syncDraggablePinFromInputs = syncDraggablePinFromInputs;
  window.confirmPinAction = confirmPinAction;
  window.panToBrowserHint = panToBrowserHint;
  window.rebuildZoneBoundaryAction = rebuildZoneBoundaryAction;
  window.toggleBoundaryLockAction = toggleBoundaryLockAction;
  window.toggleManualBoundaryMode = toggleManualBoundaryMode;
  window.undoManualBoundaryVertex = undoManualBoundaryVertex;
  window.saveManualBoundaryAction = saveManualBoundaryAction;
  window.cancelManualBoundaryMode = cancelManualBoundaryMode;
  window.quickCreateZonePrompt = quickCreateZonePrompt;
  window.clearManualPins = clearManualPins;
  window.removeSingleMapPoint = removeSingleMapPoint;
})();
