#ifndef BLE_OFFLINE_SERVICE_H
#define BLE_OFFLINE_SERVICE_H

#include <Arduino.h>
#include <NimBLEDevice.h>
#include <freertos/FreeRTOS.h>
#include <freertos/portmacro.h>
#include <stddef.h>
#include <stdint.h>
#include <string>

#include "sample_buffer.h"

// Non-blocking BLE GATT service (NimBLE-Arduino 2.x) for offline field sampling.
// GATT callbacks only enqueue parsed commands under a spinlock; Modbus I/O runs
// strictly inside loop() on the Arduino task.
class BleOfflineService {
public:
    static constexpr const char* SERVICE_UUID = "9a4c0001-7e2b-4c5a-9b3e-8f1d2e3a4b5c";
    static constexpr const char* CMD_CHAR_UUID = "9a4c0002-7e2b-4c5a-9b3e-8f1d2e3a4b5c";
    static constexpr const char* DATA_CHAR_UUID = "9a4c0003-7e2b-4c5a-9b3e-8f1d2e3a4b5c";

    static constexpr uint16_t MIN_SAMPLE_COUNT = 1;
    static constexpr uint16_t MAX_SAMPLE_COUNT = 30;
    static constexpr uint16_t DEFAULT_SAMPLE_COUNT = 10;

    static constexpr unsigned long MIN_INTERVAL_MS = 500UL;
    static constexpr unsigned long MAX_INTERVAL_MS = 30000UL;
    static constexpr unsigned long DEFAULT_INTERVAL_MS = 5000UL;

    static constexpr uint8_t MAX_CONSECUTIVE_ERRORS = 15;

    BleOfflineService();

    bool start(const char* deviceId, const char* firmwareVersion = "2.0.0");
    void stop();
    void loop(unsigned long now, SoilData (*readModbusFn)());

    bool isRunning() const;
    bool isClientConnected() const;
    bool isMeasuring() const;

private:
    enum class PendingCmdType : uint8_t {
        NONE = 0,
        PING,
        START,
        STOP
    };

    struct PendingCommand {
        PendingCmdType type = PendingCmdType::NONE;
        uint16_t count = DEFAULT_SAMPLE_COUNT;
        unsigned long intervalMs = DEFAULT_INTERVAL_MS;
    };

    class ServerCallbacks : public NimBLEServerCallbacks {
    public:
        explicit ServerCallbacks(BleOfflineService& owner) : _owner(owner) {}
        void onConnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo) override;
        void onDisconnect(NimBLEServer* pServer, NimBLEConnInfo& connInfo, int reason) override;

    private:
        BleOfflineService& _owner;
    };

    class CmdCallbacks : public NimBLECharacteristicCallbacks {
    public:
        explicit CmdCallbacks(BleOfflineService& owner) : _owner(owner) {}
        void onWrite(NimBLECharacteristic* pCharacteristic, NimBLEConnInfo& connInfo) override;

    private:
        BleOfflineService& _owner;
    };

    static constexpr size_t CMD_QUEUE_CAPACITY = 4;

    void handleConnect(NimBLEConnInfo& connInfo);
    void handleDisconnect(NimBLEConnInfo& connInfo, int reason);
    void handleCmdWrite(const uint8_t* data, size_t len);

    bool enqueueCommandLocked(const PendingCommand& cmd);
    bool dequeueCommand(PendingCommand& out);
    void clearPendingCommandsLocked();

    bool notifyJson(const char* json, size_t len);
    void sendPong(bool busy);
    void sendSample(uint16_t seq, uint16_t total, const SoilData& reading);
    void sendModbusError(uint16_t seq);
    void sendDone(uint16_t sent, uint16_t total, const char* reason = nullptr);
    void sendAborted(uint16_t sent);

    ServerCallbacks _serverCallbacks;
    CmdCallbacks _cmdCallbacks;

    NimBLEServer* _pServer = nullptr;
    NimBLEService* _pService = nullptr;
    NimBLECharacteristic* _pCmdChar = nullptr;
    NimBLECharacteristic* _pDataChar = nullptr;

    std::string _deviceId;
    std::string _firmwareVersion;

    mutable portMUX_TYPE _mux = portMUX_INITIALIZER_UNLOCKED;

    bool _running = false;
    bool _connected = false;
    bool _measuring = false;
    bool _takeImmediateSample = false;

    uint16_t _targetCount = DEFAULT_SAMPLE_COUNT;
    uint16_t _sentCount = 0;
    uint8_t _consecutiveErrors = 0;
    unsigned long _intervalMs = DEFAULT_INTERVAL_MS;
    unsigned long _lastSampleMs = 0;

    PendingCommand _cmdQueue[CMD_QUEUE_CAPACITY];
    size_t _cmdHead = 0;
    size_t _cmdCount = 0;
};

#endif // BLE_OFFLINE_SERVICE_H
