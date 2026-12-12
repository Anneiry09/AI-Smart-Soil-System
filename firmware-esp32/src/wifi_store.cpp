#include "wifi_store.h"

#include <ArduinoJson.h>
#include <Preferences.h>

bool WifiStore::isValidSsid(const String& ssid) {
    size_t len = ssid.length();
    return len >= 1 && len <= 32;
}

bool WifiStore::isValidPassword(const String& password) {
    size_t len = password.length();
    return len == 0 || (len >= 8 && len <= 63);
}

bool WifiStore::begin() {
    _count = 0;
    _maxSeq = 0;
    _preferredSsid = "";

    Preferences prefs;
    if (!prefs.begin(NVS_NAMESPACE, true)) {
        // Namespace may not exist yet on fresh flash; start empty cleanly.
        Serial.println("[WifiStore] NVS chua khoi tao, bat dau voi danh sach rong.");
        return true;
    }

    String netsJson = prefs.getString(KEY_NETS, "");
    _preferredSsid = prefs.getString(KEY_PREF, "");
    prefs.end();

    if (netsJson.length() > 0) {
        JsonDocument doc;
        DeserializationError err = deserializeJson(doc, netsJson);
        if (!err && doc.is<JsonArray>()) {
            JsonArray arr = doc.as<JsonArray>();
            for (JsonVariant item : arr) {
                if (_count >= MAX_WIFI_NETWORKS) break;
                if (!item.is<JsonObject>()) continue;

                const char* s = item["s"] | "";
                const char* p = item["p"] | "";
                uint32_t q = item["q"] | 0U;

                String ssid(s);
                String pass(p);
                if (!isValidSsid(ssid) || !isValidPassword(pass)) continue;
                if (findIndexBySsid(ssid) >= 0) continue;

                _entries[_count].ssid = ssid;
                _entries[_count].password = pass;
                _entries[_count].seq = q;
                if (q > _maxSeq) {
                    _maxSeq = q;
                }
                _count++;
            }
        } else {
            Serial.println("[WifiStore] Canh bao: Loi parse NVS nets JSON, khoi phuc rong.");
        }
    }

    if (_preferredSsid.length() > 0 && findIndexBySsid(_preferredSsid) < 0) {
        _preferredSsid = "";
    }

    normalizeSequencesIfNeeded();
    Serial.printf("[WifiStore] Da nap %u mang Wi-Fi tu NVS (preferred: %s).\n",
                  static_cast<unsigned>(_count),
                  _preferredSsid.length() > 0 ? _preferredSsid.c_str() : "khong");
    return true;
}

bool WifiStore::seedIfEmpty(const char* ssid, const char* password) {
    if (_count > 0 || ssid == nullptr) {
        return false;
    }
    String ssidStr(ssid);
    ssidStr.trim();
    String passStr(password != nullptr ? password : "");

    if (!isValidSsid(ssidStr) || !isValidPassword(passStr)) {
        Serial.println("[WifiStore] Bo qua seed config.h: SSID hoac mat khau khong hop le.");
        return false;
    }

    bool ok = upsert(ssidStr, passStr, true, "");
    if (ok) {
        Serial.printf("[WifiStore] Da seed mang mac dinh tu config.h: %s\n", ssidStr.c_str());
    }
    return ok;
}

bool WifiStore::upsert(
    const String& ssid,
    const String& password,
    bool setPreferred,
    const String& currentConnectedSsid
) {
    if (!isValidSsid(ssid) || !isValidPassword(password)) {
        return false;
    }

    int idx = findIndexBySsid(ssid);
    if (idx >= 0) {
        bool alreadyTopSeq = true;
        for (size_t i = 0; i < _count; ++i) {
            if (static_cast<int>(i) != idx && _entries[i].seq >= _entries[idx].seq) {
                alreadyTopSeq = false;
                break;
            }
        }
        bool passUnchanged = (_entries[idx].password == password);
        bool prefUnchanged = (!setPreferred || _preferredSsid == ssid);
        if (passUnchanged && prefUnchanged && alreadyTopSeq) {
            return true;
        }

        _entries[idx].password = password;
        _entries[idx].seq = ++_maxSeq;
        if (setPreferred) {
            _preferredSsid = ssid;
        }
        normalizeSequencesIfNeeded();
        return saveToNvs();
    }

    if (_count >= MAX_WIFI_NETWORKS) {
        int evictIdx = findLruEvictionIndex(currentConnectedSsid);
        if (evictIdx < 0) {
            return false;
        }
        Serial.printf("[WifiStore] Day bo nho (%u mang), thay the LRU: %s\n",
                      static_cast<unsigned>(MAX_WIFI_NETWORKS),
                      _entries[evictIdx].ssid.c_str());
        if (_preferredSsid == _entries[evictIdx].ssid) {
            _preferredSsid = "";
        }
        _entries[evictIdx].ssid = ssid;
        _entries[evictIdx].password = password;
        _entries[evictIdx].seq = ++_maxSeq;
    } else {
        _entries[_count].ssid = ssid;
        _entries[_count].password = password;
        _entries[_count].seq = ++_maxSeq;
        _count++;
    }

    if (setPreferred) {
        _preferredSsid = ssid;
    }

    normalizeSequencesIfNeeded();
    return saveToNvs();
}

bool WifiStore::remove(
    const String& ssid,
    const String& currentConnectedSsid,
    bool allowDeleteLast,
    bool* outBlockedLast
) {
    if (outBlockedLast != nullptr) {
        *outBlockedLast = false;
    }

    int idx = findIndexBySsid(ssid);
    if (idx < 0) {
        return false;
    }

    bool isCurrent = (currentConnectedSsid.length() > 0 && ssid == currentConnectedSsid);
    if (isCurrent && _count <= 1 && !allowDeleteLast) {
        if (outBlockedLast != nullptr) {
            *outBlockedLast = true;
        }
        Serial.printf("[WifiStore] Tu choi xoa mang duy nhat dang ket noi: %s\n", ssid.c_str());
        return false;
    }

    for (size_t i = static_cast<size_t>(idx); i + 1 < _count; ++i) {
        _entries[i] = _entries[i + 1];
    }
    _count--;
    _entries[_count] = WifiNetworkEntry{};

    if (_preferredSsid == ssid) {
        _preferredSsid = "";
    }

    return saveToNvs();
}

bool WifiStore::markConnected(const String& ssid) {
    int idx = findIndexBySsid(ssid);
    if (idx < 0) {
        return false;
    }

    // Flash-wear protection: skip NVS write if ssid already has the unique highest seq.
    bool alreadyHighest = (_entries[idx].seq > 0);
    for (size_t i = 0; i < _count; ++i) {
        if (static_cast<int>(i) != idx && _entries[i].seq >= _entries[idx].seq) {
            alreadyHighest = false;
            break;
        }
    }
    if (alreadyHighest) {
        return true;
    }

    _entries[idx].seq = ++_maxSeq;
    normalizeSequencesIfNeeded();
    return saveToNvs();
}

void WifiStore::clearAll() {
    for (size_t i = 0; i < MAX_WIFI_NETWORKS; ++i) {
        _entries[i] = WifiNetworkEntry{};
    }
    _count = 0;
    _maxSeq = 0;
    _preferredSsid = "";

    Preferences prefs;
    if (prefs.begin(NVS_NAMESPACE, false)) {
        prefs.remove(KEY_NETS);
        prefs.remove(KEY_PREF);
        prefs.end();
    }
    Serial.println("[WifiStore] Da xoa toan bo danh sach Wi-Fi trong NVS.");
}

const WifiNetworkEntry* WifiStore::findBySsid(const String& ssid) const {
    int idx = findIndexBySsid(ssid);
    if (idx < 0) return nullptr;
    return &_entries[idx];
}

size_t WifiStore::count() const {
    return _count;
}

const WifiNetworkEntry* WifiStore::getAt(size_t index) const {
    if (index >= _count) return nullptr;
    return &_entries[index];
}

const String& WifiStore::getPreferredSsid() const {
    return _preferredSsid;
}

int WifiStore::findIndexBySsid(const String& ssid) const {
    for (size_t i = 0; i < _count; ++i) {
        if (_entries[i].ssid == ssid) {
            return static_cast<int>(i);
        }
    }
    return -1;
}

int WifiStore::findLruEvictionIndex(const String& currentConnectedSsid) const {
    int evictIdx = -1;
    uint32_t lowestSeq = 0xFFFFFFFFUL;

    for (size_t i = 0; i < _count; ++i) {
        if (currentConnectedSsid.length() > 0 && _entries[i].ssid == currentConnectedSsid) {
            continue;
        }
        if (evictIdx < 0 || _entries[i].seq < lowestSeq) {
            lowestSeq = _entries[i].seq;
            evictIdx = static_cast<int>(i);
        }
    }
    return evictIdx;
}

bool WifiStore::saveToNvs() const {
    JsonDocument doc;
    JsonArray arr = doc.to<JsonArray>();
    for (size_t i = 0; i < _count; ++i) {
        JsonObject obj = arr.add<JsonObject>();
        obj["s"] = _entries[i].ssid;
        obj["p"] = _entries[i].password;
        obj["q"] = _entries[i].seq;
    }

    String serialized;
    serializeJson(doc, serialized);

    Preferences prefs;
    if (!prefs.begin(NVS_NAMESPACE, false)) {
        Serial.println("[WifiStore] Loi mo NVS de ghi!");
        return false;
    }

    size_t written = prefs.putString(KEY_NETS, serialized);
    prefs.putString(KEY_PREF, _preferredSsid);
    prefs.end();

    return (serialized.length() == 0 || written > 0);
}

void WifiStore::normalizeSequencesIfNeeded() {
    if (_maxSeq < 0xF0000000UL || _count == 0) {
        return;
    }
    // Re-rank sequences compactly 1.._count preserving relative order.
    size_t order[MAX_WIFI_NETWORKS];
    for (size_t i = 0; i < _count; ++i) {
        order[i] = i;
    }
    for (size_t i = 0; i < _count; ++i) {
        for (size_t j = i + 1; j < _count; ++j) {
            if (_entries[order[j]].seq < _entries[order[i]].seq) {
                size_t tmp = order[i];
                order[i] = order[j];
                order[j] = tmp;
            }
        }
    }
    for (size_t rank = 0; rank < _count; ++rank) {
        _entries[order[rank]].seq = static_cast<uint32_t>(rank + 1);
    }
    _maxSeq = static_cast<uint32_t>(_count);
}
