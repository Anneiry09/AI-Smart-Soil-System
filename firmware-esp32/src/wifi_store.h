#ifndef WIFI_STORE_H
#define WIFI_STORE_H

#include <Arduino.h>
#include <stddef.h>
#include <stdint.h>

struct WifiNetworkEntry {
    String ssid;
    String password;
    uint32_t seq = 0;
};

// Standalone NVS storage for multi-network Wi-Fi credentials.
// Decoupled from provisioning transports (Portal, Remote, future BLE).
class WifiStore {
public:
    static constexpr size_t MAX_WIFI_NETWORKS = 8;

    bool begin();

    static bool isValidSsid(const String& ssid);
    static bool isValidPassword(const String& password);

    bool seedIfEmpty(const char* ssid, const char* password);

    bool upsert(
        const String& ssid,
        const String& password,
        bool setPreferred = false,
        const String& currentConnectedSsid = ""
    );

    bool remove(
        const String& ssid,
        const String& currentConnectedSsid,
        bool allowDeleteLast = false,
        bool* outBlockedLast = nullptr
    );

    // Flash-wear-safe: only writes NVS when ssid is not already highest-seq.
    bool markConnected(const String& ssid);

    void clearAll();

    const WifiNetworkEntry* findBySsid(const String& ssid) const;
    size_t count() const;
    const WifiNetworkEntry* getAt(size_t index) const;
    const String& getPreferredSsid() const;

private:
    static constexpr const char* NVS_NAMESPACE = "soil_wifi";
    static constexpr const char* KEY_NETS = "nets";
    static constexpr const char* KEY_PREF = "pref";

    WifiNetworkEntry _entries[MAX_WIFI_NETWORKS];
    size_t _count = 0;
    uint32_t _maxSeq = 0;
    String _preferredSsid;

    int findIndexBySsid(const String& ssid) const;
    int findLruEvictionIndex(const String& currentConnectedSsid) const;
    bool saveToNvs() const;
    void normalizeSequencesIfNeeded();
};

#endif // WIFI_STORE_H
