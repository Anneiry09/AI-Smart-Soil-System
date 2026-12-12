#include "remote_provisioner.h"

#include <ArduinoJson.h>
#include <WiFi.h>
#include <esp_wifi.h>

String deriveWifiBaseUrl(const String& controlUrl) {
    String base = controlUrl;
    int qPos = base.indexOf('?');
    if (qPos >= 0) {
        base = base.substring(0, qPos);
    }
    while (base.endsWith("/")) {
        base.remove(base.length() - 1);
    }
    if (base.endsWith("/control")) {
        base = base.substring(0, base.length() - 8) + "/wifi";
    } else {
        base += "/wifi";
    }
    return base;
}

String deriveHealthUrl(const String& controlUrl) {
    int schemePos = controlUrl.indexOf("://");
    int searchFrom = (schemePos >= 0) ? (schemePos + 3) : 0;
    int slashPos = controlUrl.indexOf('/', searchFrom);
    String origin = (slashPos >= 0) ? controlUrl.substring(0, slashPos) : controlUrl;
    return origin + "/health";
}

String buildControlPollUrl(const String& controlUrl) {
    int qPos = controlUrl.indexOf('?');
    String path = (qPos >= 0) ? controlUrl.substring(0, qPos) : controlUrl;
    String query = (qPos >= 0) ? controlUrl.substring(qPos + 1) : String("");

    while (path.endsWith("/")) {
        path.remove(path.length() - 1);
    }

    if (query.length() == 0) {
        return path + "?heartbeat=true";
    }

    int hbPos = query.indexOf("heartbeat=");
    if (hbPos >= 0 && (hbPos == 0 || query.charAt(hbPos - 1) == '&')) {
        int ampPos = query.indexOf('&', hbPos);
        String before = query.substring(0, hbPos);
        String after = (ampPos >= 0) ? query.substring(ampPos) : String("");
        return path + "?" + before + "heartbeat=true" + after;
    }
    return path + "?" + query + "&heartbeat=true";
}

void RemoteProvisioner::begin(const String& controlUrl, const String& deviceApiKey, const String& apSsid) {
    _wifiBaseUrl = deriveWifiBaseUrl(controlUrl);
    _healthUrl = deriveHealthUrl(controlUrl);
    _deviceApiKey = deviceApiKey;
    _apSsid = apSsid;
    clearSecretsAndReset();
}

void RemoteProvisioner::cancel() {
    clearSecretsAndReset();
}

void RemoteProvisioner::clearSecretsAndReset() {
    _cmd.id = 0;
    _cmd.action = "";
    _cmd.ssid = "";
    _cmd.password = "";
    _cmd.confirmDisconnect = false;
    _prevSsid = "";
    _prevPassword = "";
    _failCode = "";
    _failMessage = "";
    _seenNoSsid = false;
    _seenAuthFail = false;
    _state = State::IDLE;
}

void RemoteProvisioner::attachAuthHeader(HTTPClient& http) const {
    if (_deviceApiKey.length() > 0) {
        http.addHeader("X-Device-Key", _deviceApiKey);
    }
}

void RemoteProvisioner::populateWifiStatusObject(JsonObject obj, const WifiStore& store) const {
    bool isConnected = (WiFi.status() == WL_CONNECTED);
    String currentSsid = isConnected ? WiFi.SSID() : "";

    if (currentSsid.length() > 0) {
        obj["connected_ssid"] = currentSsid;
        obj["rssi"] = WiFi.RSSI();
    } else {
        obj["connected_ssid"] = nullptr;
        obj["rssi"] = nullptr;
    }
    obj["ap_ssid"] = _apSsid;

    JsonArray saved = obj["saved_networks"].to<JsonArray>();
    for (size_t i = 0; i < store.count(); ++i) {
        const WifiNetworkEntry* entry = store.getAt(i);
        if (entry == nullptr) continue;
        JsonObject item = saved.add<JsonObject>();
        item["ssid"] = entry->ssid;
        item["is_connected"] = (isConnected && entry->ssid == currentSsid);
    }
}

bool RemoteProvisioner::syncWifiStatus(const WifiStore& store) {
    if (WiFi.status() != WL_CONNECTED) {
        return false;
    }

    JsonDocument doc;
    JsonObject root = doc.to<JsonObject>();
    populateWifiStatusObject(root, store);

    String payload;
    serializeJson(doc, payload);

    String url = _wifiBaseUrl + "/sync";
    HTTPClient http;
    http.begin(url);
    attachAuthHeader(http);
    http.addHeader("Content-Type", "application/json");
    http.setTimeout(5000);

    int code = http.POST(payload);
    http.end();

    bool ok = (code >= 200 && code < 300);
    Serial.printf("[RemoteWifi] Sync trang thai Wi-Fi -> HTTP %d\n", code);
    return ok;
}

bool RemoteProvisioner::sendAck(
    int64_t commandId,
    bool success,
    const char* errorCode,
    const char* errorMessage,
    const WifiStore& store
) const {
    if (WiFi.status() != WL_CONNECTED || commandId <= 0) {
        return false;
    }

    JsonDocument doc;
    doc["success"] = success;
    if (!success && errorCode != nullptr && strlen(errorCode) > 0) {
        doc["error_code"] = errorCode;
    } else {
        doc["error_code"] = nullptr;
    }
    if (errorMessage != nullptr && strlen(errorMessage) > 0) {
        doc["error_message"] = errorMessage;
    } else {
        doc["error_message"] = nullptr;
    }

    JsonObject statusObj = doc["wifi_status"].to<JsonObject>();
    populateWifiStatusObject(statusObj, store);

    String payload;
    serializeJson(doc, payload);

    String url = _wifiBaseUrl + "/commands/" + String(static_cast<long long>(commandId)) + "/ack";
    HTTPClient http;
    http.begin(url);
    attachAuthHeader(http);
    http.addHeader("Content-Type", "application/json");
    http.setTimeout(5000);

    int code = http.POST(payload);
    http.end();

    Serial.printf("[RemoteWifi] ACK lenh #%lld (success=%s, err=%s) -> HTTP %d\n",
                  static_cast<long long>(commandId),
                  success ? "true" : "false",
                  (errorCode != nullptr) ? errorCode : "none",
                  code);
    return (code >= 200 && code < 300);
}

bool RemoteProvisioner::checkBackendHealth() const {
    if (WiFi.status() != WL_CONNECTED) {
        return false;
    }

    HTTPClient http;
    http.begin(_healthUrl);
    http.setTimeout(HEALTH_CHECK_TIMEOUT_MS);
    int code = http.GET();
    http.end();

    Serial.printf("[RemoteWifi] Kiem tra /health (%s) -> HTTP %d\n", _healthUrl.c_str(), code);
    return (code == 200);
}

RemoteActionOutcome RemoteProvisioner::startCommand(const WifiCommand& cmd, WifiStore& store) {
    if (_state != State::IDLE) {
        return RemoteActionOutcome::IN_PROGRESS;
    }

    String currentSsid = (WiFi.status() == WL_CONNECTED) ? WiFi.SSID() : "";
    Serial.printf("[RemoteWifi] Nhan lenh #%lld: action=%s, ssid=%s\n",
                  static_cast<long long>(cmd.id),
                  cmd.action.c_str(),
                  cmd.ssid.c_str());

    if (cmd.action == "add") {
        if (!WifiStore::isValidSsid(cmd.ssid) || !WifiStore::isValidPassword(cmd.password)) {
            sendAck(cmd.id, false, "invalid_params", "SSID hoac mat khau khong hop le", store);
            return RemoteActionOutcome::COMPLETED_ONLINE;
        }
        bool ok = store.upsert(cmd.ssid, cmd.password, false, currentSsid);
        if (ok) {
            sendAck(cmd.id, true, nullptr, nullptr, store);
            syncWifiStatus(store);
        } else {
            sendAck(cmd.id, false, "nvs_error", "Khong the luu Wi-Fi vao NVS", store);
        }
        return RemoteActionOutcome::COMPLETED_ONLINE;
    }

    if (cmd.action == "forget") {
        bool blockedLast = false;
        bool removed = store.remove(cmd.ssid, currentSsid, cmd.confirmDisconnect, &blockedLast);
        if (blockedLast) {
            sendAck(cmd.id, false, "cannot_delete_last",
                    "Khong the xoa mang duy nhat dang ket noi", store);
            return RemoteActionOutcome::COMPLETED_ONLINE;
        }
        if (!removed) {
            sendAck(cmd.id, false, "not_found",
                    "Khong tim thay mang Wi-Fi trong bo nho", store);
            return RemoteActionOutcome::COMPLETED_ONLINE;
        }

        if (currentSsid.length() > 0 && cmd.ssid == currentSsid) {
            // Best-effort ACK before disconnecting active SSID.
            sendAck(cmd.id, true, nullptr, nullptr, store);
            WiFi.disconnect(false);
            Serial.println("[RemoteWifi] Da xoa mang dang ket noi -> chuyen sang quet mang khac/Portal.");
            return RemoteActionOutcome::NEED_RECONNECT_FALLBACK;
        }

        sendAck(cmd.id, true, nullptr, nullptr, store);
        return RemoteActionOutcome::COMPLETED_ONLINE;
    }

    if (cmd.action == "switch") {
        if (!WifiStore::isValidSsid(cmd.ssid) || !WifiStore::isValidPassword(cmd.password)) {
            sendAck(cmd.id, false, "invalid_params", "SSID hoac mat khau khong hop le", store);
            return RemoteActionOutcome::COMPLETED_ONLINE;
        }

        // Keep new credentials in RAM only; DO NOT commit to NVS until WL_CONNECTED + /health == 200.
        _cmd = cmd;
        _prevSsid = currentSsid;
        const WifiNetworkEntry* prevEntry = store.findBySsid(currentSsid);
        if (prevEntry != nullptr) {
            _prevPassword = prevEntry->password;
        } else {
            _prevPassword = WiFi.psk();
        }
        _failCode = "";
        _failMessage = "";
        _seenNoSsid = false;
        _seenAuthFail = false;
        _stateStartMs = millis();
        _state = State::SWITCH_CONNECTING;

        Serial.printf("[RemoteWifi] Bat dau thu chuyen Wi-Fi sang '%s' (timeout 18s)...\n",
                      _cmd.ssid.c_str());
        esp_wifi_scan_stop();
        WiFi.scanDelete();
        WiFi.disconnect(false, false, 1000);
        WiFi.mode(WIFI_STA);
        WiFi.begin(_cmd.ssid.c_str(), _cmd.password.length() > 0 ? _cmd.password.c_str() : nullptr);
        return RemoteActionOutcome::IN_PROGRESS;
    }

    sendAck(cmd.id, false, "unsupported_action", "Hanh dong Wi-Fi khong duoc ho tro", store);
    return RemoteActionOutcome::COMPLETED_ONLINE;
}

RemoteActionOutcome RemoteProvisioner::beginRollback() {
    // Discard candidate password from RAM immediately.
    _cmd.password = "";

    if (_prevSsid.length() == 0) {
        Serial.println("[RemoteWifi] Khong co mang cu de rollback -> fallback quet NVS/Portal.");
        clearSecretsAndReset();
        return RemoteActionOutcome::NEED_RECONNECT_FALLBACK;
    }

    Serial.printf("[RemoteWifi] Rollback ve mang cu '%s' (ly do: %s)...\n",
                  _prevSsid.c_str(), _failCode.c_str());
    esp_wifi_scan_stop();
    WiFi.scanDelete();
    WiFi.disconnect(false, false, 1000);
    WiFi.mode(WIFI_STA);
    WiFi.begin(_prevSsid.c_str(), _prevPassword.length() > 0 ? _prevPassword.c_str() : nullptr);
    _stateStartMs = millis();
    _state = State::ROLLBACK_CONNECTING;
    return RemoteActionOutcome::IN_PROGRESS;
}

RemoteActionOutcome RemoteProvisioner::loop(WifiStore& store) {
    if (_state == State::IDLE) {
        return RemoteActionOutcome::IDLE;
    }

    unsigned long now = millis();
    unsigned long elapsed = now - _stateStartMs;
    wl_status_t st = WiFi.status();

    if (_state == State::SWITCH_CONNECTING) {
        if (elapsed >= 500UL && st == WL_CONNECTED && WiFi.SSID() == _cmd.ssid) {
            if (checkBackendHealth()) {
                store.upsert(_cmd.ssid, _cmd.password, true, _cmd.ssid);
                int64_t doneId = _cmd.id;
                clearSecretsAndReset();
                sendAck(doneId, true, nullptr, nullptr, store);
                Serial.println("[RemoteWifi] Chuyen Wi-Fi THANH CONG + /health OK. Da luu NVS.");
                return RemoteActionOutcome::COMPLETED_ONLINE;
            }
            _failCode = "backend_unreachable";
            _failMessage = "Ket noi Wi-Fi thanh cong nhung khong truy cap duoc /health server";
            return beginRollback();
        }

        if (st == WL_NO_SSID_AVAIL) _seenNoSsid = true;
        if (st == WL_CONNECT_FAILED) _seenAuthFail = true;

        bool fastFail = (elapsed >= 3500UL) && (st == WL_NO_SSID_AVAIL || st == WL_CONNECT_FAILED);
        bool timedOut = (elapsed >= WIFI_SWITCH_TIMEOUT_MS);

        if (fastFail || timedOut) {
            if (st == WL_NO_SSID_AVAIL || (_seenNoSsid && !_seenAuthFail)) {
                _failCode = "not_found";
                _failMessage = "Khong tim thay mang Wi-Fi moi (chi ho tro 2.4 GHz)";
            } else if (st == WL_CONNECT_FAILED || _seenAuthFail) {
                _failCode = "auth_fail";
                _failMessage = "Sai mat khau hoac bi router tu choi ket noi";
            } else {
                _failCode = "timeout";
                _failMessage = "Het thoi gian ket noi Wi-Fi moi (18s)";
            }
            return beginRollback();
        }

        return RemoteActionOutcome::IN_PROGRESS;
    }

    if (_state == State::ROLLBACK_CONNECTING) {
        if (elapsed >= 500UL && st == WL_CONNECTED && WiFi.SSID() == _prevSsid) {
            int64_t failId = _cmd.id;
            String code = _failCode;
            String msg = _failMessage;
            clearSecretsAndReset();
            sendAck(failId, false, code.c_str(), msg.c_str(), store);
            Serial.printf("[RemoteWifi] Rollback THANH CONG, da bao loi '%s' ve server.\n", code.c_str());
            return RemoteActionOutcome::COMPLETED_ONLINE;
        }

        if (elapsed >= WIFI_ROLLBACK_TIMEOUT_MS) {
            Serial.println("[RemoteWifi] Rollback ve mang cu THAT BAI -> fallback quet NVS/Portal.");
            WiFi.disconnect(false);
            clearSecretsAndReset();
            return RemoteActionOutcome::NEED_RECONNECT_FALLBACK;
        }

        return RemoteActionOutcome::IN_PROGRESS;
    }

    return RemoteActionOutcome::IDLE;
}
