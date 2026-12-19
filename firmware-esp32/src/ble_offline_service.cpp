#include "ble_offline_service.h"

#include <ArduinoJson.h>
#include <cmath>
#include <cstdio>
#include <cstring>

namespace {

constexpr size_t MAX_ADV_NAME_LEN = 29;

bool isHardwareErrorReading(const SoilData& d) {
    if (std::isnan(d.moisture) || std::isnan(d.temperature) ||
        std::isnan(d.ec) || std::isnan(d.ph) ||
        std::isnan(d.nitrogen) || std::isnan(d.phosphorus) || std::isnan(d.potassium)) {
        return true;
    }
    return d.moisture < 0.0f || d.moisture > 100.0f ||
           d.temperature <= -30.0f || d.temperature > 80.0f ||
           d.ec < 0.0f || d.ec >= 19000.0f ||
           d.ph < 0.0f || d.ph >= 13.5f;
}

uint16_t clampSampleCount(long raw) {
    if (raw < static_cast<long>(BleOfflineService::MIN_SAMPLE_COUNT)) {
        return BleOfflineService::MIN_SAMPLE_COUNT;
    }
    if (raw > static_cast<long>(BleOfflineService::MAX_SAMPLE_COUNT)) {
        return BleOfflineService::MAX_SAMPLE_COUNT;
    }
    return static_cast<uint16_t>(raw);
}

unsigned long clampIntervalMs(long raw) {
    if (raw < static_cast<long>(BleOfflineService::MIN_INTERVAL_MS)) {
        return BleOfflineService::MIN_INTERVAL_MS;
    }
    if (raw > static_cast<long>(BleOfflineService::MAX_INTERVAL_MS)) {
        return BleOfflineService::MAX_INTERVAL_MS;
    }
    return static_cast<unsigned long>(raw);
}

} // namespace

BleOfflineService::BleOfflineService()
    : _serverCallbacks(*this),
      _cmdCallbacks(*this) {}

void BleOfflineService::ServerCallbacks::onConnect(NimBLEServer* /*pServer*/, NimBLEConnInfo& connInfo) {
    _owner.handleConnect(connInfo);
}

void BleOfflineService::ServerCallbacks::onDisconnect(NimBLEServer* /*pServer*/, NimBLEConnInfo& connInfo, int reason) {
    _owner.handleDisconnect(connInfo, reason);
}

void BleOfflineService::CmdCallbacks::onWrite(NimBLECharacteristic* pCharacteristic, NimBLEConnInfo& /*connInfo*/) {
    if (pCharacteristic == nullptr) {
        return;
    }
    NimBLEAttValue val = pCharacteristic->getValue();
    _owner.handleCmdWrite(val.data(), val.size());
}

bool BleOfflineService::start(const char* deviceId, const char* firmwareVersion) {
    if (isRunning()) {
        return true;
    }

    _deviceId = (deviceId != nullptr && deviceId[0] != '\0') ? deviceId : "ESP32";
    _firmwareVersion = (firmwareVersion != nullptr && firmwareVersion[0] != '\0') ? firmwareVersion : "2.0.0";

    std::string advName = "SmartSoil_" + _deviceId;
    if (advName.size() > MAX_ADV_NAME_LEN) {
        advName.resize(MAX_ADV_NAME_LEN);
    }

    if (!NimBLEDevice::init(advName)) {
        Serial.println("[BLE] NimBLEDevice::init failed");
        return false;
    }

    NimBLEDevice::setMTU(256);
    NimBLEDevice::setPower(6);

    _pServer = NimBLEDevice::createServer();
    if (_pServer == nullptr) {
        Serial.println("[BLE] createServer failed");
        NimBLEDevice::deinit(true);
        return false;
    }

    _pServer->setCallbacks(&_serverCallbacks, false);
    _pServer->advertiseOnDisconnect(false);

    _pService = _pServer->createService(SERVICE_UUID);
    if (_pService == nullptr) {
        Serial.println("[BLE] createService failed");
        NimBLEDevice::deinit(true);
        _pServer = nullptr;
        return false;
    }

    _pCmdChar = _pService->createCharacteristic(
        CMD_CHAR_UUID,
        NIMBLE_PROPERTY::WRITE | NIMBLE_PROPERTY::WRITE_NR
    );
    _pDataChar = _pService->createCharacteristic(
        DATA_CHAR_UUID,
        NIMBLE_PROPERTY::NOTIFY
    );

    if (_pCmdChar == nullptr || _pDataChar == nullptr) {
        Serial.println("[BLE] createCharacteristic failed");
        NimBLEDevice::deinit(true);
        _pServer = nullptr;
        _pService = nullptr;
        _pCmdChar = nullptr;
        _pDataChar = nullptr;
        return false;
    }

    _pCmdChar->setCallbacks(&_cmdCallbacks);
    if (!_pServer->start()) {
        Serial.println("[BLE] server->start failed");
        NimBLEDevice::deinit(true);
        _pServer = nullptr;
        _pService = nullptr;
        _pCmdChar = nullptr;
        _pDataChar = nullptr;
        return false;
    }

    portENTER_CRITICAL(&_mux);
    _running = true;
    _connected = false;
    _measuring = false;
    _takeImmediateSample = false;
    _targetCount = DEFAULT_SAMPLE_COUNT;
    _sentCount = 0;
    _consecutiveErrors = 0;
    _intervalMs = DEFAULT_INTERVAL_MS;
    _lastSampleMs = 0;
    clearPendingCommandsLocked();
    portEXIT_CRITICAL(&_mux);

    NimBLEAdvertising* pAdv = NimBLEDevice::getAdvertising();
    if (pAdv != nullptr) {
        pAdv->enableScanResponse(true);
        pAdv->addServiceUUID(SERVICE_UUID);
        pAdv->setName(advName);
    }

    if (!NimBLEDevice::startAdvertising()) {
        Serial.println("[BLE] startAdvertising failed");
        stop();
        return false;
    }

    Serial.printf("[BLE] Offline GATT started as '%s' (UUID: %s)\n", advName.c_str(), SERVICE_UUID);
    return true;
}

void BleOfflineService::stop() {
    bool wasRunning = false;

    portENTER_CRITICAL(&_mux);
    wasRunning = _running;
    _running = false;
    _connected = false;
    _measuring = false;
    _takeImmediateSample = false;
    _sentCount = 0;
    _consecutiveErrors = 0;
    clearPendingCommandsLocked();
    portEXIT_CRITICAL(&_mux);

    if (!wasRunning) {
        return;
    }

    NimBLEDevice::stopAdvertising();
    NimBLEDevice::deinit(true);

    _pServer = nullptr;
    _pService = nullptr;
    _pCmdChar = nullptr;
    _pDataChar = nullptr;

    Serial.println("[BLE] Offline GATT stopped and BT RAM released");
}

void BleOfflineService::loop(unsigned long now, SoilData (*readModbusFn)()) {
    if (!isRunning()) {
        return;
    }

    PendingCommand cmd;
    while (dequeueCommand(cmd)) {
        switch (cmd.type) {
            case PendingCmdType::PING: {
                sendPong(isMeasuring());
                break;
            }
            case PendingCmdType::START: {
                bool started = false;
                portENTER_CRITICAL(&_mux);
                if (_running && _connected) {
                    _measuring = true;
                    _targetCount = cmd.count;
                    _intervalMs = cmd.intervalMs;
                    _sentCount = 0;
                    _consecutiveErrors = 0;
                    _takeImmediateSample = true;
                    _lastSampleMs = now;
                    started = true;
                }
                portEXIT_CRITICAL(&_mux);
                if (started) {
                    Serial.printf("[BLE] Start sampling: count=%u, interval=%lu ms\n",
                                  static_cast<unsigned>(cmd.count),
                                  cmd.intervalMs);
                }
                break;
            }
            case PendingCmdType::STOP: {
                uint16_t sent = 0;
                bool connected = false;
                portENTER_CRITICAL(&_mux);
                sent = _sentCount;
                connected = _connected;
                _measuring = false;
                _takeImmediateSample = false;
                _sentCount = 0;
                _consecutiveErrors = 0;
                portEXIT_CRITICAL(&_mux);
                if (connected) {
                    sendAborted(sent);
                }
                Serial.printf("[BLE] Sampling aborted (sent=%u)\n", static_cast<unsigned>(sent));
                break;
            }
            case PendingCmdType::NONE:
            default:
                break;
        }
    }

    bool shouldSample = false;
    portENTER_CRITICAL(&_mux);
    if (_running && _connected && _measuring &&
        (_takeImmediateSample || (now - _lastSampleMs >= _intervalMs))) {
        _takeImmediateSample = false;
        _lastSampleMs = now;
        shouldSample = true;
    }
    portEXIT_CRITICAL(&_mux);

    if (!shouldSample || readModbusFn == nullptr) {
        return;
    }

    SoilData reading = readModbusFn();

    // Re-check state after Modbus read in case the client disconnected or aborted mid-read.
    bool stillActive = false;
    portENTER_CRITICAL(&_mux);
    stillActive = (_running && _connected && _measuring);
    portEXIT_CRITICAL(&_mux);
    if (!stillActive) {
        return;
    }

    if (!reading.isValid || isHardwareErrorReading(reading)) {
        uint16_t errSeq = 0;
        uint16_t sent = 0;
        uint16_t target = 0;
        bool sensorFailed = false;

        portENTER_CRITICAL(&_mux);
        if (_running && _connected && _measuring) {
            _consecutiveErrors++;
            errSeq = _sentCount + 1;
            sent = _sentCount;
            target = _targetCount;
            if (_consecutiveErrors >= MAX_CONSECUTIVE_ERRORS) {
                _measuring = false;
                sensorFailed = true;
            }
        }
        portEXIT_CRITICAL(&_mux);

        if (errSeq > 0) {
            sendModbusError(errSeq);
        }
        if (sensorFailed) {
            sendDone(sent, target, "sensor_error");
            Serial.printf("[BLE] Stopped after %u consecutive Modbus errors (sent=%u/%u)\n",
                          static_cast<unsigned>(MAX_CONSECUTIVE_ERRORS),
                          static_cast<unsigned>(sent),
                          static_cast<unsigned>(target));
        }
        return;
    }

    uint16_t seq = 0;
    uint16_t target = 0;
    bool finished = false;

    portENTER_CRITICAL(&_mux);
    if (_running && _connected && _measuring) {
        _consecutiveErrors = 0;
        _sentCount++;
        seq = _sentCount;
        target = _targetCount;
        if (_sentCount >= _targetCount) {
            _measuring = false;
            finished = true;
        }
    }
    portEXIT_CRITICAL(&_mux);

    if (seq == 0) {
        return;
    }

    sendSample(seq, target, reading);
    if (finished) {
        sendDone(seq, target);
        Serial.printf("[BLE] Sampling complete (%u/%u)\n",
                      static_cast<unsigned>(seq),
                      static_cast<unsigned>(target));
    }
}

bool BleOfflineService::isRunning() const {
    portENTER_CRITICAL(&_mux);
    bool val = _running;
    portEXIT_CRITICAL(&_mux);
    return val;
}

bool BleOfflineService::isClientConnected() const {
    portENTER_CRITICAL(&_mux);
    bool val = _connected;
    portEXIT_CRITICAL(&_mux);
    return val;
}

bool BleOfflineService::isMeasuring() const {
    portENTER_CRITICAL(&_mux);
    bool val = _measuring;
    portEXIT_CRITICAL(&_mux);
    return val;
}

void BleOfflineService::handleConnect(NimBLEConnInfo& connInfo) {
    portENTER_CRITICAL(&_mux);
    _connected = true;
    portEXIT_CRITICAL(&_mux);

    Serial.printf("[BLE] Client connected: %s (MTU=%u)\n",
                  connInfo.getAddress().toString().c_str(),
                  static_cast<unsigned>(connInfo.getMTU()));
}

void BleOfflineService::handleDisconnect(NimBLEConnInfo& connInfo, int reason) {
    bool shouldRestartAdv = false;

    portENTER_CRITICAL(&_mux);
    shouldRestartAdv = _running;
    _connected = false;
    _measuring = false;
    _takeImmediateSample = false;
    _sentCount = 0;
    _consecutiveErrors = 0;
    clearPendingCommandsLocked();
    portEXIT_CRITICAL(&_mux);

    Serial.printf("[BLE] Client disconnected: %s (reason=%d)\n",
                  connInfo.getAddress().toString().c_str(),
                  reason);

    if (shouldRestartAdv) {
        NimBLEDevice::startAdvertising();
    }
}

void BleOfflineService::handleCmdWrite(const uint8_t* data, size_t len) {
    if (data == nullptr || len == 0) {
        return;
    }

    JsonDocument doc;
    DeserializationError err = deserializeJson(doc, data, len);
    if (err) {
        Serial.printf("[BLE] Invalid CMD JSON: %s\n", err.c_str());
        return;
    }

    const char* cmd = doc["cmd"] | "";
    PendingCommand pending;

    if (std::strcmp(cmd, "ping") == 0) {
        pending.type = PendingCmdType::PING;
    } else if (std::strcmp(cmd, "start") == 0) {
        pending.type = PendingCmdType::START;
        long rawCount = doc["count"] | static_cast<long>(DEFAULT_SAMPLE_COUNT);
        long rawInterval = doc["interval_ms"] | static_cast<long>(DEFAULT_INTERVAL_MS);
        pending.count = clampSampleCount(rawCount);
        pending.intervalMs = clampIntervalMs(rawInterval);
    } else if (std::strcmp(cmd, "stop") == 0) {
        pending.type = PendingCmdType::STOP;
    } else {
        Serial.printf("[BLE] Unknown CMD: %s\n", cmd);
        return;
    }

    portENTER_CRITICAL(&_mux);
    enqueueCommandLocked(pending);
    portEXIT_CRITICAL(&_mux);
}

bool BleOfflineService::enqueueCommandLocked(const PendingCommand& cmd) {
    if (_cmdCount == CMD_QUEUE_CAPACITY) {
        // Overwrite oldest pending command to ensure fresh commands (especially stop) are never dropped.
        _cmdQueue[_cmdHead] = cmd;
        _cmdHead = (_cmdHead + 1) % CMD_QUEUE_CAPACITY;
        return true;
    }
    size_t tail = (_cmdHead + _cmdCount) % CMD_QUEUE_CAPACITY;
    _cmdQueue[tail] = cmd;
    _cmdCount++;
    return true;
}

bool BleOfflineService::dequeueCommand(PendingCommand& out) {
    bool hasItem = false;
    portENTER_CRITICAL(&_mux);
    if (_cmdCount > 0) {
        out = _cmdQueue[_cmdHead];
        _cmdHead = (_cmdHead + 1) % CMD_QUEUE_CAPACITY;
        _cmdCount--;
        if (_cmdCount == 0) {
            _cmdHead = 0;
        }
        hasItem = true;
    }
    portEXIT_CRITICAL(&_mux);
    return hasItem;
}

void BleOfflineService::clearPendingCommandsLocked() {
    _cmdHead = 0;
    _cmdCount = 0;
}

bool BleOfflineService::notifyJson(const char* json, size_t len) {
    if (!isRunning() || !isClientConnected() || _pDataChar == nullptr || json == nullptr || len == 0) {
        return false;
    }
    return _pDataChar->notify(reinterpret_cast<const uint8_t*>(json), len);
}

void BleOfflineService::sendPong(bool busy) {
    JsonDocument doc;
    doc["t"] = "pong";
    doc["id"] = _deviceId.c_str();
    doc["fw"] = _firmwareVersion.c_str();
    doc["busy"] = busy;

    char buf[160];
    size_t len = serializeJson(doc, buf, sizeof(buf));
    if (len > 0 && len < sizeof(buf)) {
        notifyJson(buf, len);
    }
}

void BleOfflineService::sendSample(uint16_t seq, uint16_t total, const SoilData& reading) {
    char buf[160];
    int written = std::snprintf(
        buf,
        sizeof(buf),
        "{\"t\":\"sample\",\"seq\":%u,\"total\":%u,\"m\":%.1f,\"tc\":%.1f,\"ec\":%ld,\"ph\":%.1f,\"n\":%ld,\"p\":%ld,\"k\":%ld}",
        static_cast<unsigned>(seq),
        static_cast<unsigned>(total),
        reading.moisture,
        reading.temperature,
        std::lround(reading.ec),
        reading.ph,
        std::lround(reading.nitrogen),
        std::lround(reading.phosphorus),
        std::lround(reading.potassium)
    );
    if (written > 0 && static_cast<size_t>(written) < sizeof(buf)) {
        notifyJson(buf, static_cast<size_t>(written));
    }
}

void BleOfflineService::sendModbusError(uint16_t seq) {
    char buf[64];
    int written = std::snprintf(
        buf,
        sizeof(buf),
        "{\"t\":\"err\",\"seq\":%u,\"code\":\"modbus_fail\"}",
        static_cast<unsigned>(seq)
    );
    if (written > 0 && static_cast<size_t>(written) < sizeof(buf)) {
        notifyJson(buf, static_cast<size_t>(written));
    }
}

void BleOfflineService::sendDone(uint16_t sent, uint16_t total, const char* reason) {
    char buf[96];
    int written = 0;
    if (reason != nullptr && reason[0] != '\0') {
        written = std::snprintf(
            buf,
            sizeof(buf),
            "{\"t\":\"done\",\"sent\":%u,\"total\":%u,\"reason\":\"%s\"}",
            static_cast<unsigned>(sent),
            static_cast<unsigned>(total),
            reason
        );
    } else {
        written = std::snprintf(
            buf,
            sizeof(buf),
            "{\"t\":\"done\",\"sent\":%u,\"total\":%u}",
            static_cast<unsigned>(sent),
            static_cast<unsigned>(total)
        );
    }
    if (written > 0 && static_cast<size_t>(written) < sizeof(buf)) {
        notifyJson(buf, static_cast<size_t>(written));
    }
}

void BleOfflineService::sendAborted(uint16_t sent) {
    char buf[48];
    int written = std::snprintf(
        buf,
        sizeof(buf),
        "{\"t\":\"aborted\",\"sent\":%u}",
        static_cast<unsigned>(sent)
    );
    if (written > 0 && static_cast<size_t>(written) < sizeof(buf)) {
        notifyJson(buf, static_cast<size_t>(written));
    }
}
