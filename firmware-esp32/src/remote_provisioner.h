#ifndef REMOTE_PROVISIONER_H
#define REMOTE_PROVISIONER_H

#include <Arduino.h>
#include <ArduinoJson.h>
#include <HTTPClient.h>
#include <stdint.h>
#include "wifi_store.h"

struct WifiCommand {
    int64_t id = 0;
    String action;           // "add" | "switch" | "forget"
    String ssid;
    String password;
    bool confirmDisconnect = false;
};

enum class RemoteActionOutcome {
    IDLE,
    IN_PROGRESS,
    COMPLETED_ONLINE,
    NEED_RECONNECT_FALLBACK
};

// URL derivation helpers from API_CONTROL_URL so existing config.h needs zero changes.
String deriveWifiBaseUrl(const String& controlUrl);
String deriveHealthUrl(const String& controlUrl);
String buildControlPollUrl(const String& controlUrl);

// Non-blocking state machine for remote Wi-Fi commands (add / forget / switch + rollback).
class RemoteProvisioner {
public:
    static constexpr unsigned long WIFI_SWITCH_TIMEOUT_MS = 18000UL;
    static constexpr unsigned long WIFI_ROLLBACK_TIMEOUT_MS = 15000UL;
    static constexpr unsigned long HEALTH_CHECK_TIMEOUT_MS = 4000UL;

    void begin(const String& controlUrl, const String& deviceApiKey, const String& apSsid);

    bool syncWifiStatus(const WifiStore& store);

    RemoteActionOutcome startCommand(const WifiCommand& cmd, WifiStore& store);
    RemoteActionOutcome loop(WifiStore& store);

    bool isBusy() const { return _state != State::IDLE; }
    void cancel();

private:
    enum class State {
        IDLE,
        SWITCH_CONNECTING,
        ROLLBACK_CONNECTING
    };

    String _wifiBaseUrl;
    String _healthUrl;
    String _deviceApiKey;
    String _apSsid;

    State _state = State::IDLE;
    WifiCommand _cmd;
    String _prevSsid;
    String _prevPassword;
    String _failCode;
    String _failMessage;
    unsigned long _stateStartMs = 0;
    bool _seenNoSsid = false;
    bool _seenAuthFail = false;

    void attachAuthHeader(HTTPClient& http) const;
    void populateWifiStatusObject(JsonObject obj, const WifiStore& store) const;
    bool checkBackendHealth() const;
    bool sendAck(
        int64_t commandId,
        bool success,
        const char* errorCode,
        const char* errorMessage,
        const WifiStore& store
    ) const;
    RemoteActionOutcome beginRollback();
    void clearSecretsAndReset();
};

#endif // REMOTE_PROVISIONER_H
