#ifndef PORTAL_PROVISIONER_H
#define PORTAL_PROVISIONER_H

#include <Arduino.h>
#include <DNSServer.h>
#include <WebServer.h>
#include "wifi_store.h"

enum class PortalResult {
    RUNNING,
    CONNECTED_SAVED,
    TIMED_OUT
};

// Non-blocking Captive Portal (WIFI_AP_STA + DNSServer + WebServer)
// with 3-minute idle timeout and zero external CDN assets.
class PortalProvisioner {
public:
    static constexpr unsigned long IDLE_TIMEOUT_MS = 180000UL;
    static constexpr unsigned long STA_TEST_TIMEOUT_MS = 15000UL;
    static constexpr unsigned long GRACEFUL_SHUTDOWN_MS = 2000UL;
    static constexpr unsigned long FALLBACK_SHUTDOWN_MS = 6000UL;

    static String buildApSsid();

    bool start(WifiStore& store, const char* apPassword, const char* deviceId);
    void loop();
    void stop();

    bool isRunning() const { return _running; }
    PortalResult getResult() const { return _result; }
    const String& getApSsid() const { return _apSsid; }

private:
    enum class TestState {
        IDLE,
        CONNECTING,
        SUCCEEDED,
        FAILED
    };

    WifiStore* _store = nullptr;
    WebServer _server{80};
    DNSServer _dnsServer;

    bool _running = false;
    bool _routesRegistered = false;
    PortalResult _result = PortalResult::RUNNING;

    String _apSsid;
    String _deviceId;
    unsigned long _lastActivityMs = 0;

    // Non-blocking STA test state
    TestState _testState = TestState::IDLE;
    String _testSsid;
    String _testPass;
    String _testIp;
    String _testMessage;
    unsigned long _testStartMs = 0;
    bool _testSeenNoSsid = false;
    bool _testSeenAuthFail = false;

    // Delayed AP shutdown after successful test so client receives JSON response
    bool _shutdownScheduled = false;
    unsigned long _shutdownStartMs = 0;
    unsigned long _shutdownDelayMs = GRACEFUL_SHUTDOWN_MS;

    // Cached scan JSON so page does not constantly re-trigger radio scans
    String _cachedScanJson;

    void touchActivity();
    void registerRoutes();
    void sendCaptiveRedirect();
    void handleRoot();
    void handleScan();
    void handleSaved();
    void handleTestSave();
    void handleTestStatus();
    void handleForget();
    void handleNotFound();
    void stepStaTest(unsigned long now);
    String buildScanJsonFromResults(int count);
};

#endif // PORTAL_PROVISIONER_H
