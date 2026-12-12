#include "portal_provisioner.h"

#include <ArduinoJson.h>
#include <WiFi.h>
#include <esp_idf_version.h>
#include <esp_wifi.h>
#include <algorithm>
#include <vector>

namespace {

const char PORTAL_HTML[] PROGMEM = R"rawliteral(<!DOCTYPE html>
<html lang="vi">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,maximum-scale=1">
<title>SmartSoil Wi-Fi Setup</title>
<style>
*{box-sizing:border-box;margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;background:#f2f6f3;color:#1b2a1f;padding:16px;line-height:1.45}
.wrap{max-width:460px;margin:0 auto}
.card{background:#fff;border-radius:14px;padding:16px;margin-bottom:14px;box-shadow:0 2px 10px rgba(0,0,0,.06);border:1px solid #e1ebe4}
h1{font-size:1.2rem;color:#1b5e20;margin-bottom:4px}
h2{font-size:1rem;color:#2e4a34;margin-bottom:10px;display:flex;justify-content:space-between;align-items:center}
.sub{font-size:.82rem;color:#5a6e5f}
.badge{display:inline-block;padding:2px 8px;border-radius:999px;font-size:.74rem;font-weight:600;background:#e8f5e9;color:#1b5e20}
.badge-warn{background:#fff3e0;color:#b25e00}
label{display:block;font-size:.84rem;font-weight:600;margin:10px 0 4px;color:#2c3e30}
input[type=text],input[type=password]{width:100%;padding:10px 12px;border:1px solid #c8d6cc;border-radius:9px;font-size:.95rem;background:#fbfdfb}
input:focus{outline:none;border-color:#2e7d32;background:#fff}
.pw-row{display:flex;gap:8px;align-items:center}
.pw-row input{flex:1}
.btn{border:none;border-radius:9px;padding:10px 14px;font-size:.9rem;font-weight:600;cursor:pointer;transition:opacity .15s}
.btn:disabled{opacity:.55;cursor:not-allowed}
.btn-primary{background:#2e7d32;color:#fff;width:100%;margin-top:12px}
.btn-sec{background:#e8f0ea;color:#1f3b24}
.btn-outline{background:#fff;color:#2e7d32;border:1px solid #2e7d32;width:100%;margin-top:8px}
.btn-danger{background:#fdecea;color:#b71c1c;padding:6px 10px;font-size:.8rem}
.btn-sm{padding:6px 10px;font-size:.8rem}
.list{list-style:none;max-height:220px;overflow-y:auto;border:1px solid #e5ede7;border-radius:10px}
.net-item{display:flex;justify-content:space-between;align-items:center;padding:10px 12px;border-bottom:1px solid #eef3ef;cursor:pointer}
.net-item:last-child{border-bottom:none}
.net-item:hover,.net-item.active{background:#edf7ef}
.net-name{font-weight:600;font-size:.92rem;word-break:break-word}
.net-meta{font-size:.78rem;color:#5a6e5f;white-space:nowrap;margin-left:8px}
.msg{margin-top:10px;padding:10px 12px;border-radius:9px;font-size:.86rem;display:none}
.msg.show{display:block}
.msg.info{background:#e3f2fd;color:#0d47a1}
.msg.ok{background:#e8f5e9;color:#1b5e20}
.msg.err{background:#fdecea;color:#b71c1c}
.empty{padding:12px;text-align:center;color:#6c7d70;font-size:.85rem}
.hint{font-size:.76rem;color:#66786b;margin-top:4px}
</style>
</head>
<body>
<div class="wrap">
  <div class="card">
    <h1>AI Smart Soil - Cấu hình Wi-Fi</h1>
    <div class="sub" id="hdrInfo">Đang tải thông tin thiết bị...</div>
  </div>

  <div class="card">
    <h2>
      <span>Mạng Wi-Fi 2.4 GHz xung quanh</span>
      <button class="btn btn-sec btn-sm" id="btnScan" onclick="loadScan(true)">Quét lại</button>
    </h2>
    <ul class="list" id="scanList"><li class="empty">Đang quét mạng Wi-Fi...</li></ul>
  </div>

  <div class="card">
    <h2><span>Kết nối / Lưu Wi-Fi mới</span></h2>
    <label for="ssid">Tên mạng (SSID - hỗ trợ mạng ẩn)</label>
    <input id="ssid" type="text" maxlength="32" placeholder="Chọn ở trên hoặc nhập tên Wi-Fi">
    <label for="pass">Mật khẩu (để trống nếu Wi-Fi mở, hoặc 8-63 ký tự)</label>
    <div class="pw-row">
      <input id="pass" type="password" maxlength="63" placeholder="Nhập mật khẩu Wi-Fi">
      <button class="btn btn-sec btn-sm" type="button" id="btnTogglePw" onclick="togglePw()">Hiện</button>
    </div>
    <div class="hint">Chỉ hỗ trợ băng tần 2.4 GHz (ESP32 không hỗ trợ 5 GHz).</div>
    <button class="btn btn-primary" id="btnTestSave" onclick="submitWifi(false)">Kiểm tra &amp; Lưu Wi-Fi</button>
    <button class="btn btn-outline" id="btnSaveOnly" onclick="submitWifi(true)">Chỉ lưu trước (không cần kiểm tra)</button>
    <div class="msg" id="statusMsg"></div>
  </div>

  <div class="card">
    <h2><span>Mạng Wi-Fi đã lưu trên thiết bị</span></h2>
    <ul class="list" id="savedList"><li class="empty">Đang tải danh sách...</li></ul>
  </div>
</div>

<script>
let pollTimer = null;
let scanTimer = null;

function esc(s) {
  return String(s).replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
}

function showMsg(text, cls) {
  const el = document.getElementById('statusMsg');
  el.textContent = text;
  el.className = 'msg show ' + cls;
}

function togglePw() {
  const inp = document.getElementById('pass');
  const btn = document.getElementById('btnTogglePw');
  if (inp.type === 'password') {
    inp.type = 'text';
    btn.textContent = 'Ẩn';
  } else {
    inp.type = 'password';
    btn.textContent = 'Hiện';
  }
}

function setBusy(busy) {
  document.getElementById('btnTestSave').disabled = busy;
  document.getElementById('btnSaveOnly').disabled = busy;
}

function pickSsid(ssid, isOpen) {
  document.getElementById('ssid').value = ssid;
  const pw = document.getElementById('pass');
  if (isOpen) {
    pw.value = '';
  } else {
    pw.focus();
  }
}

function loadScan(refresh) {
  if (scanTimer) { clearTimeout(scanTimer); scanTimer = null; }
  const btn = document.getElementById('btnScan');
  btn.disabled = true;
  const list = document.getElementById('scanList');
  if (refresh) list.innerHTML = '<li class="empty">Đang quét mạng 2.4 GHz...</li>';

  fetch('/api/scan' + (refresh ? '?refresh=1' : ''))
    .then(r => r.json())
    .then(data => {
      if (data.scanning) {
        scanTimer = setTimeout(() => loadScan(false), 900);
        return;
      }
      btn.disabled = false;
      const nets = data.networks || [];
      if (!nets.length) {
        list.innerHTML = '<li class="empty">Không tìm thấy mạng 2.4 GHz nào. Bạn có thể nhập SSID thủ công.</li>';
        return;
      }
      list.innerHTML = '';
      nets.forEach(n => {
        const li = document.createElement('li');
        li.className = 'net-item';
        li.onclick = () => pickSsid(n.ssid, !!n.open);
        li.innerHTML = '<span class="net-name">' + esc(n.ssid) + '</span>'
          + '<span class="net-meta">' + (n.open ? 'Mở' : 'WPA2') + ' · ' + n.rssi + ' dBm</span>';
        list.appendChild(li);
      });
    })
    .catch(() => {
      btn.disabled = false;
      list.innerHTML = '<li class="empty">Lỗi quét Wi-Fi. Nhấn Quét lại để thử.</li>';
    });
}

function loadSaved() {
  fetch('/api/saved')
    .then(r => r.json())
    .then(data => {
      const hdr = document.getElementById('hdrInfo');
      const conn = data.connected_ssid ? ('Đang kết nối: ' + data.connected_ssid) : 'Chưa kết nối Wi-Fi';
      hdr.textContent = (data.device_id ? ('Thiết bị: ' + data.device_id + ' · ') : '')
        + (data.ap_ssid || '') + ' · ' + conn;

      const list = document.getElementById('savedList');
      const nets = data.networks || [];
      if (!nets.length) {
        list.innerHTML = '<li class="empty">Chưa có mạng Wi-Fi nào được lưu.</li>';
        return;
      }
      list.innerHTML = '';
      nets.forEach(n => {
        const li = document.createElement('li');
        li.className = 'net-item';
        let tags = '';
        if (n.is_connected) tags += ' <span class="badge">Đang dùng</span>';
        else if (n.is_preferred) tags += ' <span class="badge badge-warn">Ưu tiên</span>';

        const left = document.createElement('div');
        left.innerHTML = '<span class="net-name">' + esc(n.ssid) + '</span>' + tags;
        const btn = document.createElement('button');
        btn.className = 'btn btn-danger';
        btn.textContent = 'Quên';
        btn.onclick = (e) => { e.stopPropagation(); forgetWifi(n.ssid, false); };
        li.appendChild(left);
        li.appendChild(btn);
        list.appendChild(li);
      });
    })
    .catch(() => {});
}

function submitWifi(saveOnly) {
  const ssid = document.getElementById('ssid').value.trim();
  const password = document.getElementById('pass').value;
  if (!ssid || ssid.length > 32) {
    showMsg('Tên mạng (SSID) phải từ 1 đến 32 ký tự.', 'err');
    return;
  }
  if (password.length > 0 && (password.length < 8 || password.length > 63)) {
    showMsg('Mật khẩu phải để trống (mạng mở) hoặc từ 8 đến 63 ký tự.', 'err');
    return;
  }

  setBusy(true);
  showMsg(saveOnly ? 'Đang lưu mạng Wi-Fi...' : 'Đang thử kết nối Wi-Fi (tối đa 15 giây)...', 'info');

  fetch('/api/test-save', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ssid, password, save_only: !!saveOnly})
  })
  .then(r => r.json())
  .then(data => {
    if (data.pending) {
      pollTestStatus();
      return;
    }
    setBusy(false);
    if (data.ok) {
      showMsg(data.message || 'Thành công!', 'ok');
      document.getElementById('pass').value = '';
      loadSaved();
    } else {
      showMsg(data.message || 'Không thể lưu Wi-Fi.', 'err');
    }
  })
  .catch(() => {
    setBusy(false);
    showMsg('Mất kết nối tới cổng cấu hình. Hãy kiểm tra lại kết nối AP.', 'err');
  });
}

function pollTestStatus() {
  if (pollTimer) clearTimeout(pollTimer);
  fetch('/api/test-status')
    .then(r => r.json())
    .then(data => {
      if (!data.done) {
        pollTimer = setTimeout(pollTestStatus, 600);
        return;
      }
      setBusy(false);
      if (data.ok) {
        const ipTxt = data.ip ? (' (IP: ' + data.ip + ')') : '';
        showMsg((data.message || 'Kết nối thành công!') + ipTxt, 'ok');
        loadSaved();
      } else {
        showMsg(data.message || 'Kết nối thất bại. Kiểm tra mật khẩu hoặc tín hiệu 2.4 GHz.', 'err');
      }
    })
    .catch(() => {
      setBusy(false);
      showMsg('Thiết bị có thể đã kết nối thành công và đóng AP.', 'info');
    });
}

function forgetWifi(ssid, confirmDisconnect) {
  fetch('/api/forget', {
    method: 'POST',
    headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({ssid, confirm_disconnect: !!confirmDisconnect})
  })
  .then(r => r.json().then(d => ({status: r.status, data: d})))
  .then(({status, data}) => {
    if (status === 409 && data.error_code === 'cannot_delete_last') {
      if (confirm(data.message || 'Đây là mạng duy nhất đang kết nối. Bạn chắc chắn muốn xóa?')) {
        forgetWifi(ssid, true);
      }
      return;
    }
    showMsg(data.message || (data.ok ? 'Đã xóa.' : 'Lỗi xóa mạng.'), data.ok ? 'ok' : 'err');
    loadSaved();
  })
  .catch(() => showMsg('Lỗi khi gửi yêu cầu xóa mạng.', 'err'));
}

loadScan(false);
loadSaved();
</script>
</body>
</html>)rawliteral";

struct ScannedNet {
    String ssid;
    int32_t rssi;
    bool isOpen;
};

bool s_apEventsRegistered = false;

void onPortalWifiEvent(arduino_event_id_t event, arduino_event_info_t info) {
    if (event == ARDUINO_EVENT_WIFI_AP_STACONNECTED) {
        Serial.printf("[Portal] Dien thoai/PC da ket noi AP (AID=%u, tong=%u)\n",
                      static_cast<unsigned>(info.wifi_ap_staconnected.aid),
                      static_cast<unsigned>(WiFi.softAPgetStationNum()));
    } else if (event == ARDUINO_EVENT_WIFI_AP_STAIPASSIGNED) {
        IPAddress ip(info.wifi_ap_staipassigned.ip.addr);
        Serial.printf("[Portal] Da cap IP DHCP cho client: %s\n", ip.toString().c_str());
    } else if (event == ARDUINO_EVENT_WIFI_AP_STADISCONNECTED) {
        Serial.printf("[Portal] Client ngat ket noi AP (AID=%u, reason=%u)\n",
                      static_cast<unsigned>(info.wifi_ap_stadisconnected.aid),
                      static_cast<unsigned>(info.wifi_ap_stadisconnected.reason));
    }
}

} // namespace

String PortalProvisioner::buildApSsid() {
    uint64_t mac = ESP.getEfuseMac();
    uint8_t b4 = static_cast<uint8_t>((mac >> 32) & 0xFF);
    uint8_t b5 = static_cast<uint8_t>((mac >> 40) & 0xFF);
    char buf[32];
    snprintf(buf, sizeof(buf), "SmartSoil-Setup-%02X%02X", b4, b5);
    return String(buf);
}

bool PortalProvisioner::start(WifiStore& store, const char* apPassword, const char* deviceId) {
    _store = &store;
    _apSsid = buildApSsid();
    _deviceId = (deviceId != nullptr) ? String(deviceId) : String("");
    _result = PortalResult::RUNNING;
    _testState = TestState::IDLE;
    _testSsid = "";
    _testPass = "";
    _testIp = "";
    _testMessage = "";
    _shutdownScheduled = false;
    _cachedScanJson = "";

    const char* safePass = (apPassword != nullptr && strlen(apPassword) >= 8)
        ? apPassword
        : "SmartSoil2026";

    if (!s_apEventsRegistered) {
        WiFi.onEvent(onPortalWifiEvent);
        s_apEventsRegistered = true;
    }

    // Ngắt STA auto-reconnect & modem sleep để radio 2.4 GHz không nhảy kênh làm rớt điện thoại khỏi SoftAP
    WiFi.setAutoReconnect(false);
    WiFi.setSleep(false);
    esp_wifi_scan_stop();
    WiFi.scanDelete();
    WiFi.disconnect(false, false, 1000);

    // Quét trước danh sách Wi-Fi 2.4 GHz TRƯỚC khi phát SoftAP để tránh nhảy kênh lúc điện thoại đang kết nối
    WiFi.mode(WIFI_STA);
    WiFi.setTxPower(WIFI_POWER_15dBm);
    int preScanCount = WiFi.scanNetworks(false, false, false, 200);
    if (preScanCount >= 0) {
        _cachedScanJson = buildScanJsonFromResults(preScanCount);
        WiFi.scanDelete();
    } else {
        _cachedScanJson = "{\"scanning\":false,\"networks\":[]}";
    }

    // Dùng thuần WIFI_AP khi chờ cấu hình để STA không can thiệp radio; chỉ bật WIFI_AP_STA khi quét lại hoặc test Wi-Fi
    WiFi.mode(WIFI_AP);
    bool apOk = WiFi.softAP(_apSsid.c_str(), safePass, 1, 0, 4);
    if (!apOk) {
        Serial.println("[Portal] Loi khoi dong SoftAP!");
        return false;
    }
    IPAddress apIP(192, 168, 4, 1);
    IPAddress netMsk(255, 255, 255, 0);
    WiFi.softAPConfig(apIP, apIP, netMsk);
#if ESP_IDF_VERSION >= ESP_IDF_VERSION_VAL(5, 4, 2)
    // Phát DHCP Option 114 (RFC 8910) để Android/iOS nhận diện chuẩn Captive Portal thay vì đá về Wi-Fi nhà
    WiFi.AP.enableDhcpCaptivePortal();
#endif
    // Giảm công suất phát SoftAP xuống 15 dBm để tránh sụt áp 3.3V (brownout reset) khi cấp nguồn qua cáp USB/có RS485
    WiFi.setTxPower(WIFI_POWER_15dBm);
    delay(100);

    _dnsServer.setErrorReplyCode(DNSReplyCode::NoError);
    _dnsServer.start(53, "*", WiFi.softAPIP());

    if (!_routesRegistered) {
        registerRoutes();
        _routesRegistered = true;
    }
    _server.begin();

    _running = true;
    touchActivity();

    Serial.printf("[Portal] Captive Portal SAN SANG: SSID=%s, IP=%s (kenh 1, timeout 3 phut)\n",
                  _apSsid.c_str(), WiFi.softAPIP().toString().c_str());
    return true;
}

void PortalProvisioner::stop() {
    if (!_running) {
        return;
    }
    _testPass = "";
    _testState = TestState::IDLE;
    _shutdownScheduled = false;

    _server.stop();
    _dnsServer.stop();
    WiFi.scanDelete();
    WiFi.softAPdisconnect(true);
    _running = false;
    Serial.println("[Portal] Da dong Captive Portal.");
}

void PortalProvisioner::loop() {
    if (!_running) {
        return;
    }

    _dnsServer.processNextRequest();
    _server.handleClient();

    // Lấy millis() SAU handleClient() vì các HTTP handler có thể cập nhật _lastActivityMs / _shutdownStartMs / _testStartMs
    unsigned long now = millis();

    if (_testState == TestState::CONNECTING) {
        stepStaTest(now);
        now = millis();
    }

    if (_shutdownScheduled && (static_cast<long>(now - _shutdownStartMs) >= static_cast<long>(_shutdownDelayMs))) {
        stop();
        _result = PortalResult::CONNECTED_SAVED;
        return;
    }

    if (!_shutdownScheduled && _testState != TestState::CONNECTING) {
        if (static_cast<long>(now - _lastActivityMs) >= static_cast<long>(IDLE_TIMEOUT_MS)) {
            Serial.println("[Portal] Qua 3 phut khong co thao tac -> dong AP, thu ket noi lai mang da luu.");
            stop();
            _result = PortalResult::TIMED_OUT;
            return;
        }
    }
}

void PortalProvisioner::touchActivity() {
    _lastActivityMs = millis();
}

void PortalProvisioner::registerRoutes() {
    _server.on("/", HTTP_GET, [this]() { handleRoot(); });
    _server.on("/favicon.ico", HTTP_GET, [this]() { _server.send(204); });

    // Captive portal probe endpoints (Android, iOS/macOS, Windows)
    _server.on("/generate_204", HTTP_GET, [this]() { sendCaptiveRedirect(); });
    _server.on("/gen_204", HTTP_GET, [this]() { sendCaptiveRedirect(); });
    _server.on("/hotspot-detect.html", HTTP_GET, [this]() { sendCaptiveRedirect(); });
    _server.on("/library/test/success.html", HTTP_GET, [this]() { sendCaptiveRedirect(); });
    _server.on("/connecttest.txt", HTTP_GET, [this]() { sendCaptiveRedirect(); });
    _server.on("/ncsi.txt", HTTP_GET, [this]() { sendCaptiveRedirect(); });
    _server.on("/redirect", HTTP_GET, [this]() { sendCaptiveRedirect(); });

    // Portal JSON API
    _server.on("/api/scan", HTTP_GET, [this]() { handleScan(); });
    _server.on("/api/saved", HTTP_GET, [this]() { handleSaved(); });
    _server.on("/api/test-save", HTTP_POST, [this]() { handleTestSave(); });
    _server.on("/api/test-status", HTTP_GET, [this]() { handleTestStatus(); });
    _server.on("/api/forget", HTTP_POST, [this]() { handleForget(); });

    _server.onNotFound([this]() { handleNotFound(); });
}

void PortalProvisioner::sendCaptiveRedirect() {
    touchActivity();
    String target = String("http://") + WiFi.softAPIP().toString() + "/";
    _server.sendHeader("Location", target, true);
    _server.sendHeader("Cache-Control", "no-store");
    _server.send(302, "text/plain", "");
}

void PortalProvisioner::handleRoot() {
    touchActivity();
    _server.sendHeader("Cache-Control", "no-store");
    _server.send_P(200, "text/html; charset=utf-8", PORTAL_HTML);
}

void PortalProvisioner::handleNotFound() {
    touchActivity();
    if (_server.uri().startsWith("/api/")) {
        _server.send(404, "application/json", "{\"ok\":false,\"message\":\"Not found\"}");
        return;
    }
    sendCaptiveRedirect();
}

String PortalProvisioner::buildScanJsonFromResults(int count) {
    std::vector<ScannedNet> nets;
    nets.reserve(count > 0 ? static_cast<size_t>(count) : 0);

    for (int i = 0; i < count; ++i) {
        String ssid = WiFi.SSID(i);
        if (ssid.length() == 0) continue;
        int32_t rssi = WiFi.RSSI(i);
        bool isOpen = (WiFi.encryptionType(i) == WIFI_AUTH_OPEN);

        bool merged = false;
        for (auto& existing : nets) {
            if (existing.ssid == ssid) {
                if (rssi > existing.rssi) {
                    existing.rssi = rssi;
                    existing.isOpen = isOpen;
                }
                merged = true;
                break;
            }
        }
        if (!merged) {
            nets.push_back(ScannedNet{ssid, rssi, isOpen});
        }
    }

    std::sort(nets.begin(), nets.end(), [](const ScannedNet& a, const ScannedNet& b) {
        return a.rssi > b.rssi;
    });

    JsonDocument doc;
    doc["scanning"] = false;
    JsonArray arr = doc["networks"].to<JsonArray>();
    for (const auto& n : nets) {
        JsonObject obj = arr.add<JsonObject>();
        obj["ssid"] = n.ssid;
        obj["rssi"] = n.rssi;
        obj["open"] = n.isOpen;
    }

    String out;
    serializeJson(doc, out);
    return out;
}

void PortalProvisioner::handleScan() {
    touchActivity();
    if (_testState == TestState::CONNECTING) {
        if (_cachedScanJson.length() > 0) {
            _server.send(200, "application/json", _cachedScanJson);
        } else {
            _server.send(200, "application/json", "{\"scanning\":false,\"networks\":[]}");
        }
        return;
    }

    bool forceRefresh = (_server.hasArg("refresh") && _server.arg("refresh") == "1");
    int status = WiFi.scanComplete();

    if (forceRefresh && status != WIFI_SCAN_RUNNING) {
        _cachedScanJson = "";
        WiFi.mode(WIFI_AP_STA);
        WiFi.scanDelete();
        WiFi.scanNetworks(true, false);
        _server.send(200, "application/json", "{\"scanning\":true,\"networks\":[]}");
        return;
    }

    if (status == WIFI_SCAN_RUNNING) {
        _server.send(200, "application/json", "{\"scanning\":true,\"networks\":[]}");
        return;
    }

    if (status >= 0) {
        _cachedScanJson = buildScanJsonFromResults(status);
        WiFi.scanDelete();
        if (_testState != TestState::CONNECTING) {
            WiFi.mode(WIFI_AP);
        }
        _server.send(200, "application/json", _cachedScanJson);
        return;
    }

    if (_cachedScanJson.length() > 0) {
        _server.send(200, "application/json", _cachedScanJson);
        return;
    }

    // Không tự kích hoạt quét radio khi mới mở trang (tránh nhảy kênh làm rớt SoftAP)
    _server.send(200, "application/json", "{\"scanning\":false,\"networks\":[]}");
}

void PortalProvisioner::handleSaved() {
    touchActivity();
    JsonDocument doc;
    String connectedSsid = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : "";
    doc["ap_ssid"] = _apSsid;
    doc["device_id"] = _deviceId;
    doc["connected_ssid"] = connectedSsid;
    doc["preferred_ssid"] = (_store != nullptr) ? _store->getPreferredSsid() : String("");

    JsonArray arr = doc["networks"].to<JsonArray>();
    if (_store != nullptr) {
        for (size_t i = 0; i < _store->count(); ++i) {
            const WifiNetworkEntry* entry = _store->getAt(i);
            if (entry == nullptr) continue;
            JsonObject obj = arr.add<JsonObject>();
            obj["ssid"] = entry->ssid;
            obj["is_connected"] = (connectedSsid.length() > 0 && entry->ssid == connectedSsid);
            obj["is_preferred"] = (entry->ssid == _store->getPreferredSsid());
        }
    }

    String out;
    serializeJson(doc, out);
    _server.send(200, "application/json", out);
}

void PortalProvisioner::handleTestSave() {
    touchActivity();
    if (_store == nullptr) {
        _server.send(500, "application/json", "{\"ok\":false,\"message\":\"WifiStore chua san sang\"}");
        return;
    }

    if (_testState == TestState::CONNECTING) {
        _server.send(409, "application/json", "{\"ok\":false,\"message\":\"Dang thu ket noi mang khac, vui long doi.\"}");
        return;
    }

    JsonDocument req;
    DeserializationError err = deserializeJson(req, _server.arg("plain"));
    if (err || !req.is<JsonObject>()) {
        _server.send(400, "application/json", "{\"ok\":false,\"message\":\"Du lieu JSON khong hop le.\"}");
        return;
    }

    String ssid = req["ssid"] | "";
    ssid.trim();
    String pass = req["password"] | "";
    bool saveOnly = req["save_only"] | false;

    if (!WifiStore::isValidSsid(ssid)) {
        _server.send(422, "application/json", "{\"ok\":false,\"message\":\"SSID phai tu 1 den 32 byte.\"}");
        return;
    }
    if (!WifiStore::isValidPassword(pass)) {
        _server.send(422, "application/json", "{\"ok\":false,\"message\":\"Mat khau phai de trong hoac dai 8-63 ky tu.\"}");
        return;
    }

    String currentConnected = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : "";

    if (saveOnly) {
        bool ok = _store->upsert(ssid, pass, false, currentConnected);
        if (ok) {
            Serial.printf("[Portal] Da luu truoc mang Wi-Fi (save_only): %s\n", ssid.c_str());
            _server.send(200, "application/json", "{\"ok\":true,\"saved_only\":true,\"message\":\"Da luu truoc mang Wi-Fi vao bo nho.\"}");
        } else {
            _server.send(500, "application/json", "{\"ok\":false,\"message\":\"Loi ghi NVS khi luu mang Wi-Fi.\"}");
        }
        return;
    }

    // Start non-blocking STA connection test while keeping AP alive.
    _testSsid = ssid;
    _testPass = pass;
    _testIp = "";
    _testMessage = "Dang thu ket noi Wi-Fi...";
    _testSeenNoSsid = false;
    _testSeenAuthFail = false;
    _testStartMs = millis();
    _testState = TestState::CONNECTING;
    _shutdownScheduled = false;

    Serial.printf("[Portal] Bat dau thu ket noi STA toi SSID: %s\n", _testSsid.c_str());
    WiFi.mode(WIFI_AP_STA);
    esp_wifi_scan_stop();
    WiFi.scanDelete();
    WiFi.disconnect(false, false, 1000);
    WiFi.begin(_testSsid.c_str(), _testPass.length() > 0 ? _testPass.c_str() : nullptr);

    _server.send(202, "application/json",
                 "{\"ok\":true,\"pending\":true,\"message\":\"Dang thu ket noi Wi-Fi (toi da 15 giay)...\"}");
}

void PortalProvisioner::handleTestStatus() {
    touchActivity();
    JsonDocument doc;

    if (_testState == TestState::CONNECTING) {
        doc["done"] = false;
        doc["ok"] = false;
        doc["pending"] = true;
        doc["message"] = _testMessage;
    } else if (_testState == TestState::SUCCEEDED) {
        doc["done"] = true;
        doc["ok"] = true;
        doc["ip"] = _testIp;
        doc["message"] = _testMessage;
        // Client received success result -> tighten AP shutdown timer to 2s.
        _shutdownScheduled = true;
        _shutdownStartMs = millis();
        _shutdownDelayMs = GRACEFUL_SHUTDOWN_MS;
    } else if (_testState == TestState::FAILED) {
        doc["done"] = true;
        doc["ok"] = false;
        doc["message"] = _testMessage;
    } else {
        doc["done"] = true;
        doc["ok"] = false;
        doc["message"] = "Khong co phien kiem tra nao dang chay.";
    }

    String out;
    serializeJson(doc, out);
    _server.send(200, "application/json", out);
}

void PortalProvisioner::handleForget() {
    touchActivity();
    if (_store == nullptr) {
        _server.send(500, "application/json", "{\"ok\":false,\"message\":\"WifiStore chua san sang\"}");
        return;
    }

    JsonDocument req;
    DeserializationError err = deserializeJson(req, _server.arg("plain"));
    if (err || !req.is<JsonObject>()) {
        _server.send(400, "application/json", "{\"ok\":false,\"message\":\"Du lieu JSON khong hop le.\"}");
        return;
    }

    String ssid = req["ssid"] | "";
    ssid.trim();
    bool confirmDisconnect = req["confirm_disconnect"] | false;
    if (ssid.length() == 0) {
        _server.send(422, "application/json", "{\"ok\":false,\"message\":\"Thieu ten mang SSID.\"}");
        return;
    }

    String currentConnected = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : "";
    bool blockedLast = false;
    bool removed = _store->remove(ssid, currentConnected, confirmDisconnect, &blockedLast);

    if (blockedLast) {
        _server.send(409, "application/json",
                     "{\"ok\":false,\"error_code\":\"cannot_delete_last\",\"message\":\"Day la mang Wi-Fi duy nhat dang ket noi. Xac nhan neu ban chac chan muon xoa.\"}");
        return;
    }
    if (!removed) {
        _server.send(404, "application/json", "{\"ok\":false,\"message\":\"Khong tim thay mang Wi-Fi nay.\"}");
        return;
    }

    if (currentConnected.length() > 0 && ssid == currentConnected) {
        WiFi.disconnect(false);
    }

    Serial.printf("[Portal] Da xoa mang Wi-Fi: %s\n", ssid.c_str());
    _server.send(200, "application/json", "{\"ok\":true,\"message\":\"Da xoa mang Wi-Fi khoi bo nho.\"}");
}

void PortalProvisioner::stepStaTest(unsigned long now) {
    wl_status_t st = WiFi.status();
    unsigned long elapsed = now - _testStartMs;

    if (elapsed >= 500UL && st == WL_CONNECTED && WiFi.SSID() == _testSsid) {
        _testIp = WiFi.localIP().toString();
        bool saved = (_store != nullptr) ? _store->upsert(_testSsid, _testPass, true, _testSsid) : false;
        _testPass = "";

        if (saved) {
            _testState = TestState::SUCCEEDED;
            _testMessage = "Ket noi thanh cong! Dang dong cong cau hinh...";
            _shutdownScheduled = true;
            _shutdownStartMs = now;
            _shutdownDelayMs = FALLBACK_SHUTDOWN_MS;
            Serial.printf("[Portal] Thu ket noi THANH CONG toi %s (IP: %s). Da luu NVS.\n",
                          _testSsid.c_str(), _testIp.c_str());
        } else {
            _testState = TestState::FAILED;
            _testMessage = "Ket noi duoc nhung loi ghi NVS.";
            WiFi.disconnect(false);
            WiFi.mode(WIFI_AP);
        }
        return;
    }

    if (st == WL_NO_SSID_AVAIL) _testSeenNoSsid = true;
    if (st == WL_CONNECT_FAILED) _testSeenAuthFail = true;

    bool fastFail = (elapsed >= 3500UL) && (st == WL_NO_SSID_AVAIL || st == WL_CONNECT_FAILED);
    bool timedOut = (elapsed >= STA_TEST_TIMEOUT_MS);

    if (fastFail || timedOut) {
        WiFi.disconnect(false);
        WiFi.mode(WIFI_AP);
        _testPass = "";
        _testState = TestState::FAILED;

        if (st == WL_NO_SSID_AVAIL || (_testSeenNoSsid && !_testSeenAuthFail)) {
            _testMessage = "Khong tim thay mang Wi-Fi (chi ho tro 2.4 GHz).";
        } else if (st == WL_CONNECT_FAILED || _testSeenAuthFail) {
            _testMessage = "Sai mat khau hoac bi router tu choi ket noi.";
        } else {
            _testMessage = "Het thoi gian cho ket noi (15s). Kiem tra mat khau va tin hieu.";
        }
        Serial.printf("[Portal] Thu ket noi THAT BAI toi %s: %s\n",
                      _testSsid.c_str(), _testMessage.c_str());
    }
}
