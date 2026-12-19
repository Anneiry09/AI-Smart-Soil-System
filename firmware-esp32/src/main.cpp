#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <ModbusMaster.h>
#include <algorithm>
#include <cmath>
#include <cstring>

#include "config.h"
#include "sample_buffer.h"
#include "wifi_store.h"
#include "portal_provisioner.h"
#include "remote_provisioner.h"
#include "ble_offline_service.h"

#ifndef FIRMWARE_VERSION
#define FIRMWARE_VERSION "2.0.0"
#endif

#ifndef PORTAL_AP_PASSWORD
#define PORTAL_AP_PASSWORD "SmartSoil2026"
#endif

#ifndef BOOT_BUTTON_PIN
#define BOOT_BUTTON_PIN 0
#endif

#ifndef STATUS_LED_PIN
#define STATUS_LED_PIN 2
#endif

// ================================================================
// ĐỐI TƯỢNG PHẦN CỨNG & MODULE QUẢN LÝ WI-FI / ĐỆM DỮ LIỆU
// ================================================================
ModbusMaster node;
WifiStore wifiStore;
PortalProvisioner portalProvisioner;
RemoteProvisioner remoteProvisioner;
BleOfflineService bleOfflineService;
SampleRingBuffer sampleBuffer;

String controlPollUrl;
String deviceApiKey;
String apSsid;

static constexpr unsigned long DEFAULT_RAW_SAMPLE_INTERVAL_MS = 5000UL;

// Trạng thái điều khiển từ xa (HTTP Polling + Piggyback)
bool isMeasuring = false; // Mặc định TẮT khi cắm nguồn để không gửi rác
bool currentModeIsSingleBatch = false;
uint16_t currentTargetSampleCount = 10;
unsigned long sampleIntervalMs = DEFAULT_RAW_SAMPLE_INTERVAL_MS;
unsigned long pollIntervalMs = CONTROL_POLL_INTERVAL_MS;
uint32_t currentControlEpoch = 1;
uint32_t nextSampleSeq = 0;
uint16_t validReadCount = 0;
uint8_t consecutiveReadErrors = 0;
bool localEpochSamplingDone = false;

static constexpr uint8_t MAX_CONSECUTIVE_READ_ERRORS = 15;
static constexpr unsigned long POST_BATCH_FAST_POLL_MS = 75000UL;

// Adaptive polling & retry backoff
unsigned long lastControlPollMs = 0;
unsigned long currentPollIntervalMs = CONTROL_POLL_INTERVAL_MS;
unsigned long singleBatchFinishedMs = 0;
uint8_t idlePollStreak = 0;
uint8_t errPollStreak = 0;

unsigned long lastSampleMs = 0;
unsigned long lastRawSendAttemptMs = 0;
unsigned long rawRetryBackoffMs = 0;
uint8_t rawConsecutiveErrors = 0;

// ================================================================
// MÁY TRẠNG THÁI CHÍNH (NON-BLOCKING)
// ================================================================
enum class SystemState {
    WIFI_CONNECTING,
    ONLINE,
    PORTAL,
    REMOTE_SWITCH,
    BLE_OFFLINE
};

enum class WifiConnectPhase {
    START_SCAN,
    WAIT_SCAN,
    TRY_CANDIDATE,
    WAIT_CONNECT,
    RETRY_PAUSE
};

static constexpr unsigned long WIFI_CONNECT_BUDGET_MS = 90000UL;
static constexpr unsigned long WIFI_SCAN_WAIT_MAX_MS = 6000UL;
static constexpr unsigned long WIFI_CANDIDATE_MAX_MS = 8000UL;
static constexpr unsigned long WIFI_RETRY_PAUSE_MS = 3000UL;
static constexpr unsigned long VPS_UNREACHABLE_BLE_MS = 90000UL;
static constexpr unsigned long ACTIVE_CONTROL_SYNC_MS = 10000UL;

static constexpr unsigned long BOOT_DEBOUNCE_MS = 50UL;
static constexpr unsigned long BOOT_DOUBLE_CLICK_GAP_MS = 500UL;
static constexpr unsigned long BOOT_SHORT_PRESS_MAX_MS = 600UL;
static constexpr unsigned long BOOT_BLE_HOLD_MS = 3000UL;
static constexpr unsigned long BOOT_WIPE_HOLD_MS = 10000UL;

static constexpr unsigned long LED_BLINK_SLOW_MS = 500UL;
static constexpr unsigned long LED_BLINK_FAST_MS = 120UL;
static constexpr unsigned long LED_BLE_CONNECTED_PULSE_MS = 1000UL;
static constexpr unsigned long LED_BLE_IDLE_PULSE_MS = 100UL;
static constexpr unsigned long LED_BLE_IDLE_CYCLE_MS = 1500UL;

SystemState systemState = SystemState::WIFI_CONNECTING;
WifiConnectPhase wifiConnectPhase = WifiConnectPhase::START_SCAN;

size_t candidateIndices[WifiStore::MAX_WIFI_NETWORKS];
size_t candidateCount = 0;
size_t candidatePos = 0;
unsigned long connectBudgetStartMs = 0;
unsigned long scanStartMs = 0;
unsigned long retryPauseStartMs = 0;
unsigned long candidateStartMs = 0;
unsigned long candidateTimeoutMs = WIFI_CANDIDATE_MAX_MS;
unsigned long vpsFailStartMs = 0UL;
bool candidateSeenNoSsid = false;
bool candidateSeenAuthFail = false;

// Trạng thái nút BOOT (GPIO 0, active LOW)
bool bootLastRawLow = false;
bool bootPressed = false;
bool bootBleHintLogged = false;
bool bootWipeTriggered = false;
bool bootHasPendingClick = false;
unsigned long bootLastChangeMs = 0;
unsigned long bootPressStartMs = 0;
unsigned long bootLastShortReleaseMs = 0;

// Trạng thái LED (GPIO 2)
unsigned long lastLedToggleMs = 0;
unsigned long bleLedCycleStartMs = 0;
bool lastBleLedConnected = false;
bool ledLevel = false;

// Khai báo trước các hàm chuyển trạng thái
void enterWifiConnectingState();
void enterOnlineState();
void enterPortalState();
void enterRemoteSwitchState();
void enterBleOfflineState();

// ================================================================
// HÀM ĐỌC 1 MẪU THÔ TỪ MODBUS RS485 (Thanh ghi 0x0000 - 0x0006)
// ================================================================
SoilData readModbusSingleSample() {
    SoilData data;
    data.isValid = false;

    // Gửi lệnh Modbus Function Code 03 đọc 7 thanh ghi liên tiếp từ 0x0000
    uint8_t result = node.readHoldingRegisters(0x0000, 7);

    if (result == node.ku8MBSuccess) {
        // Chuyển đổi theo datasheet cảm biến 7-in-1
        data.moisture    = node.getResponseBuffer(0) / 10.0f;
        data.temperature = (int16_t)node.getResponseBuffer(1) / 10.0f; // int16_t hỗ trợ nhiệt độ âm
        data.ec          = (float)node.getResponseBuffer(2);
        data.ph          = node.getResponseBuffer(3) / 10.0f;
        data.nitrogen    = (float)node.getResponseBuffer(4);
        data.phosphorus  = (float)node.getResponseBuffer(5);
        data.potassium   = (float)node.getResponseBuffer(6);
        data.isValid     = true;
    } else {
        Serial.printf("[Modbus] Loi doc thanh ghi! Ma loi: 0x%02X\n", result);
    }

    return data;
}

// ================================================================
// BỘ LỌC TRUNG VỊ (MEDIAN FILTER) - Lọc sạch xung nhiễu đột biến
// ================================================================
SoilData readFilteredSoilData() {
    float moistArr[MEDIAN_SAMPLE_SIZE];
    float tempArr[MEDIAN_SAMPLE_SIZE];
    float ecArr[MEDIAN_SAMPLE_SIZE];
    float phArr[MEDIAN_SAMPLE_SIZE];
    float nArr[MEDIAN_SAMPLE_SIZE];
    float pArr[MEDIAN_SAMPLE_SIZE];
    float kArr[MEDIAN_SAMPLE_SIZE];

    int validCount = 0;
    int maxAttempts = MEDIAN_SAMPLE_SIZE + 5; // Cho phép thử thêm nếu có lỗi timeout thoáng qua

    for (int i = 0; i < maxAttempts && validCount < MEDIAN_SAMPLE_SIZE; i++) {
        SoilData sample = readModbusSingleSample();
        if (sample.isValid) {
            moistArr[validCount] = sample.moisture;
            tempArr[validCount]  = sample.temperature;
            ecArr[validCount]    = sample.ec;
            phArr[validCount]    = sample.ph;
            nArr[validCount]     = sample.nitrogen;
            pArr[validCount]     = sample.phosphorus;
            kArr[validCount]     = sample.potassium;
            validCount++;
        }
        delay(SAMPLE_DELAY_MS);
    }

    SoilData filtered;
    int minRequired = (MEDIAN_SAMPLE_SIZE >= 10) ? 6 : 3;
    if (validCount < minRequired) {
        filtered.sampleCount = validCount;
        filtered.isValid = false;
        return filtered;
    }

    std::sort(moistArr, moistArr + validCount);
    std::sort(tempArr,  tempArr  + validCount);
    std::sort(ecArr,    ecArr    + validCount);
    std::sort(phArr,    phArr    + validCount);
    std::sort(nArr,     nArr     + validCount);
    std::sort(pArr,     pArr     + validCount);
    std::sort(kArr,     kArr     + validCount);

    auto calcMedian = [](float* arr, int n) -> float {
        int mid = n / 2;
        return (n % 2 == 0) ? (arr[mid - 1] + arr[mid]) / 2.0f : arr[mid];
    };

    filtered.moisture    = calcMedian(moistArr, validCount);
    filtered.temperature = calcMedian(tempArr,  validCount);
    filtered.ec          = calcMedian(ecArr,    validCount);
    filtered.ph          = calcMedian(phArr,    validCount);
    filtered.nitrogen    = calcMedian(nArr,     validCount);
    filtered.phosphorus  = calcMedian(pArr,     validCount);
    filtered.potassium   = calcMedian(kArr,     validCount);
    filtered.sampleCount = validCount;
    filtered.isValid     = true;

    return filtered;
}

// ================================================================
// GẮN HEADER XÁC THỰC THIẾT BỊ (X-Device-Key) NẾU ĐƯỢC KHAI BÁO
// ================================================================
void attachDeviceKeyHeader(HTTPClient& http) {
#ifdef DEVICE_API_KEY
    if (strlen(DEVICE_API_KEY) > 0) {
        http.addHeader("X-Device-Key", DEVICE_API_KEY);
    }
#endif
}

// ================================================================
// HÀM ĐÓNG GÓI JSON & GỬI HTTP POST LÊN MÁY CHỦ VPS (LEGACY MEDIAN)
// ================================================================
bool sendTelemetryToServer(const SoilData& data) {
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[HTTP] Khong the gui: Wi-Fi chua ket noi!");
        return false;
    }

    JsonDocument doc;
    doc["device_id"]    = DEVICE_ID;
    doc["moisture"]     = data.moisture;
    doc["temperature"]  = data.temperature;
    doc["ec"]           = data.ec;
    doc["ph"]           = data.ph;
    doc["nitrogen"]     = data.nitrogen;
    doc["phosphorus"]   = data.phosphorus;
    doc["potassium"]    = data.potassium;
    doc["sample_count"] = data.sampleCount;

    String jsonPayload;
    serializeJson(doc, jsonPayload);

    HTTPClient http;
    http.begin(API_SERVER_URL);
    attachDeviceKeyHeader(http);
    http.addHeader("Content-Type", "application/json");
    http.setTimeout(5000);

    Serial.print("[HTTP] Dang gui du lieu len VPS: ");
    Serial.println(jsonPayload);

    int httpCode = http.POST(jsonPayload);

    bool isSuccess = false;
    if (httpCode > 0) {
        String response = http.getString();
        Serial.printf("[HTTP] Server phan hoi (Ma %d): %s\n", httpCode, response.c_str());
        if (httpCode == 200 || httpCode == 201) {
            isSuccess = true;
        }
    } else {
        Serial.printf("[HTTP] Gui that bai! Ma loi: %s\n", http.errorToString(httpCode).c_str());
    }

    http.end();
    return isSuccess;
}

// ================================================================
// KIỂM TRA CỰC TRỊ LỖI PHẦN CỨNG CẢM BIẾN (KHỚP quality.py BACKEND)
// ================================================================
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

// ================================================================
// CẬP NHẬT EPOCH VÀ RESET BỘ ĐỆM MẪU CŨ KHI ĐỔI TRẠNG THÁI
// ================================================================
void syncControlEpoch(uint32_t nextEpoch) {
    if (nextEpoch != currentControlEpoch) {
        size_t dropped = sampleBuffer.clearForEpoch(nextEpoch);
        Serial.printf("[Control] Doi control_epoch %lu -> %lu (bo %u mau cu trong buffer)\n",
                      static_cast<unsigned long>(currentControlEpoch),
                      static_cast<unsigned long>(nextEpoch),
                      static_cast<unsigned>(dropped));
        currentControlEpoch = nextEpoch;
        nextSampleSeq = 0;
        validReadCount = 0;
        consecutiveReadErrors = 0;
        localEpochSamplingDone = false;
    }
}

unsigned long computeAdaptivePollInterval() {
    unsigned long baseMs = (pollIntervalMs >= 1000UL) ? pollIntervalMs : 2000UL;
    if (errPollStreak >= 3) return 10000UL;
    if (errPollStreak == 2) return (baseMs > 5000UL) ? baseMs : 5000UL;
    if (errPollStreak == 1) return baseMs;

    if (isMeasuring) return baseMs;
    if (singleBatchFinishedMs > 0UL) {
        if ((millis() - singleBatchFinishedMs) < POST_BATCH_FAST_POLL_MS) {
            return baseMs;
        }
        singleBatchFinishedMs = 0UL;
    }
    if (idlePollStreak >= 15) return 10000UL;
    if (idlePollStreak >= 5) return (baseMs > 5000UL) ? baseMs : 5000UL;
    return baseMs;
}

unsigned long computeRawRetryBackoff(uint8_t consecutiveErrors) {
    if (consecutiveErrors == 0) return 0UL;
    if (consecutiveErrors == 1) return 1000UL;
    if (consecutiveErrors == 2) return 2000UL;
    if (consecutiveErrors == 3) return 5000UL;
    return 10000UL;
}

// ================================================================
// HTTP POLLING: ĐỌC LỆNH BẬT/TẮT + LỆNH WI-FI TỪ VPS
// ================================================================
bool pollDeviceControl() {
    if (WiFi.status() != WL_CONNECTED) {
        return false;
    }

    HTTPClient http;
    http.begin(controlPollUrl);
    attachDeviceKeyHeader(http);
    http.setTimeout(4000);

    int httpCode = http.GET();
    if (httpCode == 200) {
        String body = http.getString();
        http.end();

        JsonDocument respDoc;
        DeserializationError err = deserializeJson(respDoc, body);
        if (err) {
            Serial.println("[Control] Loi parse JSON phan hoi /control");
            errPollStreak = (errPollStreak < 10) ? (errPollStreak + 1) : 10;
            currentPollIntervalMs = computeAdaptivePollInterval();
            return false;
        }

        errPollStreak = 0;
        bool prevMeasuring = isMeasuring;
        bool prevModeIsSingleBatch = currentModeIsSingleBatch;
        uint32_t prevEpoch = currentControlEpoch;

        bool nextState = respDoc["is_measuring"] | false;
        unsigned long nextSampleInterval = respDoc["sample_interval_ms"] | DEFAULT_RAW_SAMPLE_INTERVAL_MS;
        sampleIntervalMs = (nextSampleInterval > 0UL) ? nextSampleInterval : DEFAULT_RAW_SAMPLE_INTERVAL_MS;
        pollIntervalMs = respDoc["poll_interval_ms"] | CONTROL_POLL_INTERVAL_MS;
        uint32_t nextEpoch = respDoc["control_epoch"] | currentControlEpoch;
        const char* modeStr = respDoc["mode"] | "OFF";
        uint16_t nextTargetCount = respDoc["target_sample_count"] | static_cast<uint16_t>(10);
        if (nextTargetCount == 0) {
            nextTargetCount = 10;
        }

        bool epochChanged = (nextEpoch != prevEpoch);
        syncControlEpoch(nextEpoch);

        bool nextModeIsSingleBatch = (strcmp(modeStr, "SINGLE_BATCH") == 0);
        bool transitionedSingleBatchToOff = (prevModeIsSingleBatch && strcmp(modeStr, "OFF") == 0);

        if (localEpochSamplingDone) {
            if (nextState) {
                Serial.printf("[Control] Bo qua BAT DO cung epoch=%lu (da xong doc cuc bo, cho xa buffer=%u)\n",
                              static_cast<unsigned long>(currentControlEpoch),
                              static_cast<unsigned>(sampleBuffer.size()));
            }
            isMeasuring = false;
            if (transitionedSingleBatchToOff) {
                currentModeIsSingleBatch = false;
                unsigned long finishTs = millis();
                singleBatchFinishedMs = (finishTs == 0UL) ? 1UL : finishTs;
                idlePollStreak = 0;
            }
        } else {
            if (transitionedSingleBatchToOff) {
                unsigned long finishTs = millis();
                singleBatchFinishedMs = (finishTs == 0UL) ? 1UL : finishTs;
                idlePollStreak = 0;
            }
            currentModeIsSingleBatch = nextModeIsSingleBatch;
            currentTargetSampleCount = nextTargetCount;
            if (nextState != prevMeasuring) {
                Serial.printf("[Control] Chuyen trang thai -> %s (mode=%s, target=%u, interval=%lums, epoch=%lu)\n",
                              nextState ? "BAT DO" : "TAM DUNG",
                              modeStr,
                              static_cast<unsigned>(currentTargetSampleCount),
                              sampleIntervalMs,
                              static_cast<unsigned long>(currentControlEpoch));
            }
            if (nextState && (!prevMeasuring || epochChanged)) {
                lastSampleMs = millis() - sampleIntervalMs;
                singleBatchFinishedMs = 0UL;
            }
            isMeasuring = nextState;
        }

        bool handledWifiCmd = false;
        if (!respDoc["pending_wifi_command"].isNull() && respDoc["pending_wifi_command"].is<JsonObject>()) {
            JsonObject cmdObj = respDoc["pending_wifi_command"].as<JsonObject>();
            WifiCommand cmd;
            cmd.id = cmdObj["id"] | static_cast<int64_t>(0);
            cmd.action = cmdObj["action"] | "";
            cmd.ssid = cmdObj["ssid"] | "";
            cmd.password = cmdObj["password"].isNull() ? String("") : String(cmdObj["password"] | "");
            cmd.confirmDisconnect = cmdObj["confirm_disconnect"] | false;

            if (cmd.id > 0 && cmd.action.length() > 0) {
                handledWifiCmd = true;
                idlePollStreak = 0;
                currentPollIntervalMs = computeAdaptivePollInterval();

                RemoteActionOutcome outcome = remoteProvisioner.startCommand(cmd, wifiStore);
                if (outcome == RemoteActionOutcome::IN_PROGRESS) {
                    enterRemoteSwitchState();
                } else if (outcome == RemoteActionOutcome::NEED_RECONNECT_FALLBACK) {
                    isMeasuring = false;
                    enterWifiConnectingState();
                }
                return true;
            }
        }

        bool inPostBatchFastPoll = (!isMeasuring && singleBatchFinishedMs > 0UL &&
                                    (millis() - singleBatchFinishedMs) < POST_BATCH_FAST_POLL_MS);
        if (isMeasuring || inPostBatchFastPoll || nextState != prevMeasuring || nextEpoch != prevEpoch || handledWifiCmd) {
            idlePollStreak = 0;
        } else {
            if (idlePollStreak < 250) idlePollStreak++;
        }
        currentPollIntervalMs = computeAdaptivePollInterval();
        return true;
    }

    Serial.printf("[Control] Khong doc duoc /control (Ma %d)\n", httpCode);
    http.end();

    if (errPollStreak < 10) errPollStreak++;
    if (errPollStreak >= 3) {
        isMeasuring = false;
    }
    currentPollIntervalMs = computeAdaptivePollInterval();
    return false;
}

// ================================================================
// ĐẨY 1 MẪU TỪ RING BUFFER LÊN VPS + ĐỌC PIGGYBACK (should_measure)
// ================================================================
bool flushOneBufferedSample() {
    if (WiFi.status() != WL_CONNECTED) {
        return false;
    }

    BufferedSample item;
    if (!sampleBuffer.peek(item)) {
        return false;
    }

    uint32_t ageMs = static_cast<uint32_t>(millis() - item.capturedMs);

    JsonDocument doc;
    doc["device_id"]     = DEVICE_ID;
    doc["moisture"]      = item.data.moisture;
    doc["temperature"]   = item.data.temperature;
    doc["ec"]            = item.data.ec;
    doc["ph"]            = item.data.ph;
    doc["nitrogen"]      = item.data.nitrogen;
    doc["phosphorus"]    = item.data.phosphorus;
    doc["potassium"]     = item.data.potassium;
    doc["control_epoch"] = item.controlEpoch;
    doc["sample_seq"]    = item.sampleSeq;
    doc["age_ms"]        = ageMs;

    String jsonPayload;
    serializeJson(doc, jsonPayload);

    HTTPClient http;
    http.begin(API_RAW_TELEMETRY_URL);
    attachDeviceKeyHeader(http);
    http.addHeader("Content-Type", "application/json");
    http.setTimeout(5000);

    Serial.printf("[RAW HTTP] Gui mau seq=%lu epoch=%lu age=%lums (buf=%u): %s\n",
                  static_cast<unsigned long>(item.sampleSeq),
                  static_cast<unsigned long>(item.controlEpoch),
                  static_cast<unsigned long>(ageMs),
                  static_cast<unsigned>(sampleBuffer.size()),
                  jsonPayload.c_str());

    lastRawSendAttemptMs = millis();
    int httpCode = http.POST(jsonPayload);

    if (httpCode == 200 || httpCode == 201) {
        String response = http.getString();
        http.end();

        JsonDocument respDoc;
        DeserializationError err = deserializeJson(respDoc, response);
        bool seqAccepted = false;
        if (!err) {
            seqAccepted = !respDoc["accepted_seq"].isNull()
                && respDoc["accepted_seq"].is<uint32_t>()
                && (respDoc["accepted_seq"].as<uint32_t>() == item.sampleSeq);
        }

        if (err || !seqAccepted) {
            if (err) {
                Serial.printf("[RAW HTTP] Ma %d nhung loi JSON -> giu lai trong buffer: %s\n",
                              httpCode, response.c_str());
            } else if (respDoc["accepted_seq"].isNull() || !respDoc["accepted_seq"].is<uint32_t>()) {
                Serial.printf("[RAW HTTP] Thieu hoac sai kieu accepted_seq (gui=%lu) -> giu lai trong buffer\n",
                              static_cast<unsigned long>(item.sampleSeq));
            } else {
                Serial.printf("[RAW HTTP] accepted_seq khong khop (gui=%lu, nhan=%lu) -> giu lai trong buffer\n",
                              static_cast<unsigned long>(item.sampleSeq),
                              static_cast<unsigned long>(respDoc["accepted_seq"].as<uint32_t>()));
            }
            if (rawConsecutiveErrors < 10) rawConsecutiveErrors++;
            rawRetryBackoffMs = computeRawRetryBackoff(rawConsecutiveErrors);
            return false;
        }

        sampleBuffer.pop();
        rawConsecutiveErrors = 0;
        rawRetryBackoffMs = 0;

        const char* statusStr = respDoc["status"] | "recorded";
        const char* batchStatusStr = respDoc["batch_status"] | "COLLECTING";
        bool prevMeasuring = isMeasuring;
        uint32_t prevEpoch = currentControlEpoch;

        bool nextMeasure = respDoc["should_measure"] | false;
        unsigned long nextSampleInterval = respDoc["sample_interval_ms"] | DEFAULT_RAW_SAMPLE_INTERVAL_MS;
        sampleIntervalMs = (nextSampleInterval > 0UL) ? nextSampleInterval : DEFAULT_RAW_SAMPLE_INTERVAL_MS;
        uint32_t nextEpoch = respDoc["control_epoch"] | currentControlEpoch;
        int rawId = respDoc["raw_record_id"] | 0;
        int medId = respDoc["median_record_id"] | 0;
        int prog = respDoc["batch_progress"] | 0;
        int bSize = respDoc["batch_size"] | 10;

        bool epochChanged = (nextEpoch != prevEpoch);
        syncControlEpoch(nextEpoch);
        if (epochChanged) {
            isMeasuring = false;
            idlePollStreak = 0;
            currentPollIntervalMs = computeAdaptivePollInterval();
            Serial.printf("[RAW HTTP] Piggyback doi epoch=%lu -> tam dung doc, ep poll /control de dong bo mode & target\n",
                          static_cast<unsigned long>(currentControlEpoch));
        } else if (localEpochSamplingDone) {
            isMeasuring = false;
        } else {
            if (nextMeasure && !prevMeasuring) {
                lastSampleMs = millis() - sampleIntervalMs;
                singleBatchFinishedMs = 0UL;
            }
            isMeasuring = nextMeasure;
        }

        if (strcmp(batchStatusStr, "READY") == 0 && (!nextMeasure || localEpochSamplingDone)) {
            unsigned long finishTs = millis();
            singleBatchFinishedMs = (finishTs == 0UL) ? 1UL : finishTs;
            idlePollStreak = 0;
            currentPollIntervalMs = computeAdaptivePollInterval();
        }

        if (epochChanged) {
            lastControlPollMs = millis() - currentPollIntervalMs;
        }

        Serial.printf("[RAW HTTP] %s/%s (seq=%lu, age=%lums, raw=#%d, lo=%d/%d, TV=#%d, tiep_tuc=%s, epoch=%lu)\n",
                      statusStr, batchStatusStr,
                      static_cast<unsigned long>(item.sampleSeq),
                      static_cast<unsigned long>(ageMs),
                      rawId, prog, bSize, medId,
                      isMeasuring ? "CO" : "TAT",
                      static_cast<unsigned long>(currentControlEpoch));
        return true;
    }

    Serial.printf("[RAW HTTP] Loi gui mau (Ma %d: %s) -> giu lai trong buffer (%u mau)\n",
                  httpCode, http.errorToString(httpCode).c_str(),
                  static_cast<unsigned>(sampleBuffer.size()));
    http.end();

    if (rawConsecutiveErrors < 10) rawConsecutiveErrors++;
    rawRetryBackoffMs = computeRawRetryBackoff(rawConsecutiveErrors);
    return false;
}

// ================================================================
// CÁC HÀM CHUYỂN TRẠNG THÁI CHÍNH
// ================================================================
void enterWifiConnectingState() {
    if (bleOfflineService.isRunning()) {
        bleOfflineService.stop();
    }
    portalProvisioner.stop();
    remoteProvisioner.cancel();
    isMeasuring = false;
    vpsFailStartMs = 0UL;

    if (wifiStore.count() == 0) {
        Serial.println("[Wi-Fi] Khong co mang nao trong NVS -> mo Captive Portal.");
        enterPortalState();
        return;
    }

    systemState = SystemState::WIFI_CONNECTING;
    wifiConnectPhase = WifiConnectPhase::START_SCAN;
    candidateCount = 0;
    candidatePos = 0;
    connectBudgetStartMs = millis();
    Serial.printf("[Wi-Fi] Bat dau quet & ket noi (%u mang da luu, toi da %lus)...\n",
                  static_cast<unsigned>(wifiStore.count()),
                  WIFI_CONNECT_BUDGET_MS / 1000UL);
}

void enterOnlineState() {
    portalProvisioner.stop();
    WiFi.setTxPower(WIFI_POWER_19_5dBm);
    systemState = SystemState::ONLINE;

    String connectedSsid = WiFi.SSID();
    Serial.printf("[Wi-Fi] ONLINE: SSID=%s, IP=%s, RSSI=%d dBm\n",
                  connectedSsid.c_str(),
                  WiFi.localIP().toString().c_str(),
                  WiFi.RSSI());

    wifiStore.markConnected(connectedSsid);
    remoteProvisioner.syncWifiStatus(wifiStore);

    vpsFailStartMs = 0UL;
    idlePollStreak = 0;
    errPollStreak = 0;
    rawConsecutiveErrors = 0;
    rawRetryBackoffMs = 0;
    currentPollIntervalMs = (pollIntervalMs >= 1000UL) ? pollIntervalMs : 2000UL;
    lastControlPollMs = millis() - currentPollIntervalMs;
}

void enterPortalState() {
    if (bleOfflineService.isRunning()) {
        bleOfflineService.stop();
    }
    portalProvisioner.stop();
    remoteProvisioner.cancel();
    isMeasuring = false;
    vpsFailStartMs = 0UL;
    WiFi.scanDelete();

    if (!portalProvisioner.start(wifiStore, PORTAL_AP_PASSWORD, DEVICE_ID)) {
        Serial.println("[Portal] Khoi dong Portal that bai, thu quet Wi-Fi lai.");
        systemState = SystemState::WIFI_CONNECTING;
        wifiConnectPhase = WifiConnectPhase::START_SCAN;
        connectBudgetStartMs = millis();
        return;
    }
    systemState = SystemState::PORTAL;
}

void enterRemoteSwitchState() {
    isMeasuring = false;
    systemState = SystemState::REMOTE_SWITCH;
}

void enterBleOfflineState() {
    portalProvisioner.stop();
    remoteProvisioner.cancel();
    isMeasuring = false;
    sampleBuffer.clear();
    vpsFailStartMs = 0UL;

    WiFi.scanDelete();
    WiFi.disconnect(true, false); // wifioff=true, eraseap=false -> bao toan NVS Wi-Fi
    WiFi.mode(WIFI_OFF);
    delay(100);

    if (!bleOfflineService.start(DEVICE_ID, FIRMWARE_VERSION)) {
        Serial.println("[BLE] Khoi dong BLE Offline that bai! Thu ket noi Wi-Fi lai...");
        enterWifiConnectingState();
        return;
    }

    systemState = SystemState::BLE_OFFLINE;
    unsigned long now = millis();
    lastLedToggleMs = now;
    bleLedCycleStartMs = now;
    lastBleLedConnected = false;
    ledLevel = false;
    digitalWrite(STATUS_LED_PIN, LOW);
    Serial.println("[System] Da chuyen sang che do BLE OFFLINE (Wi-Fi OFF, GATT dang quang ba).");
}

// ================================================================
// XÂY DỰNG DANH SÁCH ỨNG VIÊN WI-FI: preferred_ssid -> RSSI MẠNH NHẤT -> ẨN
// ================================================================
void buildWifiCandidateOrder(int scanCount) {
    candidateCount = 0;
    bool used[WifiStore::MAX_WIFI_NETWORKS] = {false};
    int32_t bestRssi[WifiStore::MAX_WIFI_NETWORKS];
    bool seenInScan[WifiStore::MAX_WIFI_NETWORKS] = {false};

    for (size_t i = 0; i < wifiStore.count(); ++i) {
        bestRssi[i] = -1000;
    }

    for (int s = 0; s < scanCount; ++s) {
        String scannedSsid = WiFi.SSID(s);
        int32_t rssi = WiFi.RSSI(s);
        for (size_t i = 0; i < wifiStore.count(); ++i) {
            const WifiNetworkEntry* entry = wifiStore.getAt(i);
            if (entry != nullptr && entry->ssid == scannedSsid) {
                seenInScan[i] = true;
                if (rssi > bestRssi[i]) {
                    bestRssi[i] = rssi;
                }
            }
        }
    }

    // 1. Ưu tiên preferred_ssid đầu tiên (kể cả khi là mạng ẩn)
    const String& pref = wifiStore.getPreferredSsid();
    if (pref.length() > 0) {
        for (size_t i = 0; i < wifiStore.count(); ++i) {
            const WifiNetworkEntry* entry = wifiStore.getAt(i);
            if (entry != nullptr && entry->ssid == pref) {
                candidateIndices[candidateCount++] = i;
                used[i] = true;
                break;
            }
        }
    }

    // 2. Các mạng đã lưu có thấy trong kết quả quét, sắp xếp RSSI giảm dần
    size_t visibleList[WifiStore::MAX_WIFI_NETWORKS];
    size_t visibleCount = 0;
    for (size_t i = 0; i < wifiStore.count(); ++i) {
        if (!used[i] && seenInScan[i]) {
            visibleList[visibleCount++] = i;
        }
    }
    for (size_t i = 0; i < visibleCount; ++i) {
        for (size_t j = i + 1; j < visibleCount; ++j) {
            if (bestRssi[visibleList[j]] > bestRssi[visibleList[i]]) {
                size_t tmp = visibleList[i];
                visibleList[i] = visibleList[j];
                visibleList[j] = tmp;
            }
        }
    }
    for (size_t i = 0; i < visibleCount; ++i) {
        candidateIndices[candidateCount++] = visibleList[i];
        used[visibleList[i]] = true;
    }

    // 3. Các mạng đã lưu không thấy trong scan (ví dụ SSID ẩn), sắp theo seq mới nhất
    size_t hiddenList[WifiStore::MAX_WIFI_NETWORKS];
    size_t hiddenCount = 0;
    for (size_t i = 0; i < wifiStore.count(); ++i) {
        if (!used[i]) {
            hiddenList[hiddenCount++] = i;
        }
    }
    for (size_t i = 0; i < hiddenCount; ++i) {
        for (size_t j = i + 1; j < hiddenCount; ++j) {
            const WifiNetworkEntry* a = wifiStore.getAt(hiddenList[i]);
            const WifiNetworkEntry* b = wifiStore.getAt(hiddenList[j]);
            if (a != nullptr && b != nullptr && b->seq > a->seq) {
                size_t tmp = hiddenList[i];
                hiddenList[i] = hiddenList[j];
                hiddenList[j] = tmp;
            }
        }
    }
    for (size_t i = 0; i < hiddenCount; ++i) {
        candidateIndices[candidateCount++] = hiddenList[i];
        used[hiddenList[i]] = true;
    }
}

void stepWifiConnecting(unsigned long now) {
    if (now - connectBudgetStartMs >= WIFI_CONNECT_BUDGET_MS) {
        Serial.println("[Wi-Fi] Het ngan sach ket noi 90s -> chuyen sang che do BLE Offline.");
        enterBleOfflineState();
        return;
    }

    switch (wifiConnectPhase) {
        case WifiConnectPhase::START_SCAN: {
            WiFi.mode(WIFI_STA);
            WiFi.setTxPower(WIFI_POWER_19_5dBm);
            WiFi.disconnect(false);
            WiFi.scanDelete();
            WiFi.scanNetworks(true, false);
            scanStartMs = now;
            wifiConnectPhase = WifiConnectPhase::WAIT_SCAN;
            break;
        }
        case WifiConnectPhase::WAIT_SCAN: {
            int scanRes = WiFi.scanComplete();
            if (scanRes == WIFI_SCAN_RUNNING && (now - scanStartMs < WIFI_SCAN_WAIT_MAX_MS)) {
                return;
            }
            int validCount = (scanRes > 0) ? scanRes : 0;
            buildWifiCandidateOrder(validCount);
            WiFi.scanDelete();
            candidatePos = 0;
            wifiConnectPhase = WifiConnectPhase::TRY_CANDIDATE;
            break;
        }
        case WifiConnectPhase::TRY_CANDIDATE: {
            unsigned long elapsedBudget = now - connectBudgetStartMs;
            unsigned long remainingBudget = (elapsedBudget < WIFI_CONNECT_BUDGET_MS)
                ? (WIFI_CONNECT_BUDGET_MS - elapsedBudget)
                : 0UL;

            if (candidatePos >= candidateCount) {
                WiFi.disconnect(false);
                if (remainingBudget >= WIFI_RETRY_PAUSE_MS) {
                    Serial.printf("[Wi-Fi] Da thu het %u mang da luu, tam nghi %lus truoc khi quet lai (con %lus)...\n",
                                  static_cast<unsigned>(candidateCount),
                                  WIFI_RETRY_PAUSE_MS / 1000UL,
                                  remainingBudget / 1000UL);
                    retryPauseStartMs = now;
                    wifiConnectPhase = WifiConnectPhase::RETRY_PAUSE;
                } else {
                    Serial.println("[Wi-Fi] Da thu het danh sach mang & het ngan sach 90s -> chuyen sang BLE Offline.");
                    enterBleOfflineState();
                }
                return;
            }

            const WifiNetworkEntry* entry = wifiStore.getAt(candidateIndices[candidatePos]);
            if (entry == nullptr) {
                candidatePos++;
                return;
            }

            if (remainingBudget < 1500UL) {
                Serial.println("[Wi-Fi] Het ngan sach ket noi 90s -> chuyen sang BLE Offline.");
                enterBleOfflineState();
                return;
            }

            candidateTimeoutMs = (remainingBudget < WIFI_CANDIDATE_MAX_MS)
                ? remainingBudget
                : WIFI_CANDIDATE_MAX_MS;
            candidateStartMs = now;
            candidateSeenNoSsid = false;
            candidateSeenAuthFail = false;

            Serial.printf("[Wi-Fi] Thu ket noi (%u/%u) toi SSID: %s\n",
                          static_cast<unsigned>(candidatePos + 1),
                          static_cast<unsigned>(candidateCount),
                          entry->ssid.c_str());

            WiFi.disconnect(false);
            WiFi.begin(entry->ssid.c_str(), entry->password.length() > 0 ? entry->password.c_str() : nullptr);
            wifiConnectPhase = WifiConnectPhase::WAIT_CONNECT;
            break;
        }
        case WifiConnectPhase::WAIT_CONNECT: {
            wl_status_t st = WiFi.status();
            if (st == WL_CONNECTED) {
                enterOnlineState();
                return;
            }

            if (st == WL_NO_SSID_AVAIL) candidateSeenNoSsid = true;
            if (st == WL_CONNECT_FAILED) candidateSeenAuthFail = true;

            unsigned long candElapsed = now - candidateStartMs;
            bool fastFail = (candElapsed >= 3000UL) && (st == WL_NO_SSID_AVAIL || st == WL_CONNECT_FAILED);
            if (fastFail || candElapsed >= candidateTimeoutMs) {
                WiFi.disconnect(false);
                candidatePos++;
                wifiConnectPhase = WifiConnectPhase::TRY_CANDIDATE;
            }
            break;
        }
        case WifiConnectPhase::RETRY_PAUSE: {
            if (now - retryPauseStartMs >= WIFI_RETRY_PAUSE_MS) {
                wifiConnectPhase = WifiConnectPhase::START_SCAN;
            }
            break;
        }
    }
}

void stepOnline(unsigned long now) {
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[Wi-Fi] Mat ket noi mang! Chuyen sang quet & ket noi lai...");
        isMeasuring = false;
        enterWifiConnectingState();
        return;
    }

    // 1. Poll /control?heartbeat=true TRƯỚC khi đẩy buffer để cập nhật control_epoch & nhận lệnh Wi-Fi kịp thời:
    //    - Khi TẮT ĐO: adaptive backoff 2s -> 5s -> 10s
    //    - Khi BẬT ĐO: vẫn kiểm tra nhẹ mỗi 10s để nhận lệnh Wi-Fi từ xa kịp thời
    unsigned long effectivePollInterval = isMeasuring ? ACTIVE_CONTROL_SYNC_MS : currentPollIntervalMs;
    if (now - lastControlPollMs >= effectivePollInterval) {
        lastControlPollMs = now;
        bool pollOk = pollDeviceControl();
        if (systemState != SystemState::ONLINE) {
            return;
        }
        now = millis();
        if (pollOk) {
            vpsFailStartMs = 0UL;
        } else {
            if (vpsFailStartMs == 0UL) {
                vpsFailStartMs = (now == 0UL) ? 1UL : now;
            }
            if (!isMeasuring && vpsFailStartMs > 0UL && (now - vpsFailStartMs >= VPS_UNREACHABLE_BLE_MS)) {
                Serial.println("[VPS] Khong ket noi duoc VPS trong 90s -> chuyen sang che do BLE Offline.");
                enterBleOfflineState();
                return;
            }
        }
    }

    // 2. Đẩy mẫu tồn trong SampleRingBuffer theo FIFO (có retry backoff khi lỗi HTTP)
    if (!sampleBuffer.isEmpty()) {
        if (rawRetryBackoffMs == 0UL || (now - lastRawSendAttemptMs >= rawRetryBackoffMs)) {
            flushOneBufferedSample();
            now = millis();
        }
    }

    // 3. Khi đang BẬT ĐO: đọc mẫu thô Modbus định kỳ theo sampleIntervalMs và đẩy vào ring buffer
    if (isMeasuring && !localEpochSamplingDone && (now - lastSampleMs >= sampleIntervalMs)) {
        lastSampleMs = now;
        SoilData sample = readModbusSingleSample();
        uint32_t capturedAt = static_cast<uint32_t>(millis());
        if (sample.isValid) {
            Serial.printf("[Mau Tho] Am: %.1f%% | Nhiet: %.1f*C | EC: %.0f us/cm | pH: %.1f | NPK: %.0f-%.0f-%.0f\n",
                          sample.moisture, sample.temperature, sample.ec, sample.ph,
                          sample.nitrogen, sample.phosphorus, sample.potassium);
            if (nextSampleSeq < UINT32_MAX) {
                nextSampleSeq++;
            }
            bool wasEmpty = sampleBuffer.isEmpty();
            sampleBuffer.push(sample, currentControlEpoch, nextSampleSeq, capturedAt);
            if (wasEmpty) {
                rawRetryBackoffMs = 0;
            }

            if (!isHardwareErrorReading(sample)) {
                consecutiveReadErrors = 0;
                if (validReadCount < UINT16_MAX) {
                    validReadCount++;
                }
            } else {
                if (consecutiveReadErrors < 255) {
                    consecutiveReadErrors++;
                }
                Serial.printf("[Canh bao] Mau doc duoc co cuc tri HARDWARE_ERROR (loi lien tiep=%u/%u)\n",
                              static_cast<unsigned>(consecutiveReadErrors),
                              static_cast<unsigned>(MAX_CONSECUTIVE_READ_ERRORS));
            }

            if (currentModeIsSingleBatch && validReadCount >= currentTargetSampleCount) {
                localEpochSamplingDone = true;
                isMeasuring = false;
                unsigned long finishTs = millis();
                singleBatchFinishedMs = (finishTs == 0UL) ? 1UL : finishTs;
                idlePollStreak = 0;
                currentPollIntervalMs = computeAdaptivePollInterval();
                Serial.printf("[Control] Da doc du %u mau hop le cho SINGLE_BATCH (epoch=%lu) -> dung doc tai cho, tiep tuc xa buffer.\n",
                              static_cast<unsigned>(validReadCount),
                              static_cast<unsigned long>(currentControlEpoch));
            } else if (consecutiveReadErrors >= MAX_CONSECUTIVE_READ_ERRORS) {
                if (currentModeIsSingleBatch) {
                    localEpochSamplingDone = true;
                    isMeasuring = false;
                    Serial.printf("[Canh bao] %u loi cam bien lien tiep o SINGLE_BATCH (epoch=%lu) -> dung doc cuc bo de tranh lap vo han!\n",
                                  static_cast<unsigned>(consecutiveReadErrors),
                                  static_cast<unsigned long>(currentControlEpoch));
                } else {
                    Serial.printf("[Canh bao] %u loi cam bien lien tiep o CONTINUOUS (epoch=%lu) -> giu trang thai do de tu khoi phuc khi cam bien on dinh.\n",
                                  static_cast<unsigned>(consecutiveReadErrors),
                                  static_cast<unsigned long>(currentControlEpoch));
                }
            }
        } else {
            if (consecutiveReadErrors < 255) {
                consecutiveReadErrors++;
            }
            Serial.printf("[Canh bao] Khong doc duoc mau RS485! Kiem tra nguon 12V/day A-B. (loi lien tiep=%u/%u)\n",
                          static_cast<unsigned>(consecutiveReadErrors),
                          static_cast<unsigned>(MAX_CONSECUTIVE_READ_ERRORS));
            if (consecutiveReadErrors >= MAX_CONSECUTIVE_READ_ERRORS && currentModeIsSingleBatch) {
                localEpochSamplingDone = true;
                isMeasuring = false;
                Serial.printf("[Canh bao] Mat ket noi cam bien RS485 qua %u lan lien tiep o SINGLE_BATCH (epoch=%lu) -> dung doc cuc bo!\n",
                              static_cast<unsigned>(MAX_CONSECUTIVE_READ_ERRORS),
                              static_cast<unsigned long>(currentControlEpoch));
            } else {
                if (consecutiveReadErrors >= MAX_CONSECUTIVE_READ_ERRORS) {
                    Serial.printf("[Canh bao] Mat ket noi cam bien RS485 qua %u lan lien tiep o CONTINUOUS (epoch=%lu) -> giu trang thai do de tu khoi phuc.\n",
                                  static_cast<unsigned>(consecutiveReadErrors),
                                  static_cast<unsigned long>(currentControlEpoch));
                }
                if (now - lastControlPollMs >= currentPollIntervalMs) {
                    lastControlPollMs = now;
                    bool pollOk = pollDeviceControl();
                    if (systemState != SystemState::ONLINE) {
                        return;
                    }
                    unsigned long postPollNow = millis();
                    if (pollOk) {
                        vpsFailStartMs = 0UL;
                    } else {
                        if (vpsFailStartMs == 0UL) {
                            vpsFailStartMs = (postPollNow == 0UL) ? 1UL : postPollNow;
                        }
                        if (!isMeasuring && vpsFailStartMs > 0UL && (postPollNow - vpsFailStartMs >= VPS_UNREACHABLE_BLE_MS)) {
                            Serial.println("[VPS] Khong ket noi duoc VPS trong 90s -> chuyen sang che do BLE Offline.");
                            enterBleOfflineState();
                        }
                    }
                    return;
                }
            }
        }
    }
}

// ================================================================
// XỬ LÝ NÚT BOOT (GPIO 0) & LED TRẠNG THÁI (GPIO 2) NON-BLOCKING
// ================================================================
void handleBootButton(unsigned long now) {
    if (!bootPressed && bootHasPendingClick && (now - bootLastShortReleaseMs > BOOT_DOUBLE_CLICK_GAP_MS)) {
        bootHasPendingClick = false;
    }

    bool rawLow = (digitalRead(BOOT_BUTTON_PIN) == LOW);
    if (rawLow != bootLastRawLow) {
        bootLastRawLow = rawLow;
        bootLastChangeMs = now;
    }

    if (now - bootLastChangeMs < BOOT_DEBOUNCE_MS) {
        return;
    }

    if (rawLow && !bootPressed) {
        bootPressed = true;
        bootPressStartMs = now;
        bootBleHintLogged = false;
        bootWipeTriggered = false;
    } else if (rawLow && bootPressed) {
        unsigned long heldMs = now - bootPressStartMs;
        if (!bootBleHintLogged && heldMs >= BOOT_BLE_HOLD_MS) {
            bootBleHintLogged = true;
            if (systemState == SystemState::BLE_OFFLINE) {
                Serial.println("[BOOT] Da giu 3s: tha nut de quay lai Wi-Fi Online (khoi dong lai sach RAM), hoac giu den 10s de xoa tat ca Wi-Fi.");
            } else {
                Serial.println("[BOOT] Da giu 3s: tha nut de chuyen sang BLE Offline, hoac giu den 10s de xoa tat ca Wi-Fi.");
            }
        }
        if (!bootWipeTriggered && heldMs >= BOOT_WIPE_HOLD_MS) {
            bootWipeTriggered = true;
            bootHasPendingClick = false;
            Serial.println("[BOOT] Da giu 10s -> XOA TOAN BO WI-FI NVS & mo Captive Portal!");
            if (bleOfflineService.isRunning()) {
                bleOfflineService.stop();
            }
            wifiStore.clearAll();
            WiFi.disconnect(false);
            enterPortalState();
        }
    } else if (!rawLow && bootPressed) {
        unsigned long heldMs = now - bootPressStartMs;
        bootPressed = false;
        if (bootWipeTriggered) {
            bootHasPendingClick = false;
            return;
        }

        if (heldMs >= BOOT_BLE_HOLD_MS) {
            bootHasPendingClick = false;
            if (systemState == SystemState::BLE_OFFLINE) {
                Serial.println("[BOOT] Quay lai che do Wi-Fi Online (dung BLE & ESP.restart)...");
                bleOfflineService.stop();
                delay(50);
                ESP.restart();
            } else {
                Serial.println("[BOOT] Chuyen sang che do BLE Offline (giu nguyen danh sach Wi-Fi da luu).");
                enterBleOfflineState();
            }
        } else if (heldMs < BOOT_SHORT_PRESS_MAX_MS) {
            if (bootHasPendingClick && (now - bootLastShortReleaseMs <= BOOT_DOUBLE_CLICK_GAP_MS)) {
                bootHasPendingClick = false;
                Serial.println("[BOOT] Nhan dup -> mo Captive Portal (giu nguyen danh sach Wi-Fi da luu).");
                enterPortalState();
            } else {
                bootHasPendingClick = true;
                bootLastShortReleaseMs = now;
            }
        } else {
            bootHasPendingClick = false;
        }
    }
}

void updateStatusLed(unsigned long now) {
    if (systemState == SystemState::ONLINE) {
        if (!ledLevel) {
            ledLevel = true;
            digitalWrite(STATUS_LED_PIN, HIGH);
        }
        return;
    }

    if (systemState == SystemState::BLE_OFFLINE) {
        bool bleConnected = bleOfflineService.isClientConnected();
        if (bleConnected != lastBleLedConnected) {
            lastBleLedConnected = bleConnected;
            lastLedToggleMs = now;
            bleLedCycleStartMs = now;
            ledLevel = true;
            digitalWrite(STATUS_LED_PIN, HIGH);
            return;
        }

        if (bleConnected) {
            if (now - lastLedToggleMs >= LED_BLE_CONNECTED_PULSE_MS) {
                lastLedToggleMs = now;
                ledLevel = !ledLevel;
                digitalWrite(STATUS_LED_PIN, ledLevel ? HIGH : LOW);
            }
        } else {
            unsigned long phaseMs = (now - bleLedCycleStartMs) % LED_BLE_IDLE_CYCLE_MS;
            bool desired = (phaseMs < LED_BLE_IDLE_PULSE_MS) ||
                           (phaseMs >= (LED_BLE_IDLE_PULSE_MS * 2UL) && phaseMs < (LED_BLE_IDLE_PULSE_MS * 3UL));
            if (desired != ledLevel) {
                ledLevel = desired;
                digitalWrite(STATUS_LED_PIN, ledLevel ? HIGH : LOW);
            }
        }
        return;
    }

    unsigned long blinkInterval = (systemState == SystemState::PORTAL)
        ? LED_BLINK_FAST_MS
        : LED_BLINK_SLOW_MS;

    if (now - lastLedToggleMs >= blinkInterval) {
        lastLedToggleMs = now;
        ledLevel = !ledLevel;
        digitalWrite(STATUS_LED_PIN, ledLevel ? HIGH : LOW);
    }
}

// ================================================================
// SETUP
// ================================================================
void setup() {
    pinMode(BOOT_BUTTON_PIN, INPUT_PULLUP);
    pinMode(STATUS_LED_PIN, OUTPUT);
    digitalWrite(STATUS_LED_PIN, LOW);

    Serial.begin(115200);
    delay(500);

    controlPollUrl = buildControlPollUrl(API_CONTROL_URL);
    apSsid = PortalProvisioner::buildApSsid();
#ifdef DEVICE_API_KEY
    deviceApiKey = DEVICE_API_KEY;
#else
    deviceApiKey = "";
#endif

    Serial.println("\n==========================================");
    Serial.println("  AI SMART SOIL SYSTEM - ESP32 NODE");
    Serial.println("  Control URL: " API_CONTROL_URL);
    Serial.println("  Raw URL:     " API_RAW_TELEMETRY_URL);
    Serial.printf("  Portal AP:   %s\n", apSsid.c_str());
    esp_reset_reason_t rst = esp_reset_reason();
    const char* rstName = "OTHER";
    if (rst == ESP_RST_POWERON) rstName = "POWERON";
    else if (rst == ESP_RST_BROWNOUT) rstName = "BROWNOUT (SUT NGUON 3.3V!)";
    else if (rst == ESP_RST_SW) rstName = "SW_RESET";
    else if (rst == ESP_RST_PANIC) rstName = "PANIC";
    else if (rst == ESP_RST_TASK_WDT || rst == ESP_RST_INT_WDT || rst == ESP_RST_WDT) rstName = "WATCHDOG";
    Serial.printf("  Reset cause: %s (%d)\n", rstName, static_cast<int>(rst));
    Serial.println("==========================================\n");

    // Khởi tạo Serial2 cho kết nối RS485 (RX2 = GPIO 16, TX2 = GPIO 17)
    Serial2.begin(RS485_BAUD, SERIAL_8N1, RS485_RX_PIN, RS485_TX_PIN);
    node.begin(SENSOR_SLAVE_ID, Serial2);
    Serial.println("[Hardware] RS485 Modbus RTU da san sang.");

    // Tắt ghi tự động vào NVS của WiFi SDK; WifiStore là nguồn sự thật duy nhất
    WiFi.persistent(false);
    WiFi.setAutoReconnect(false);

    // Khởi tạo kho NVS Wi-Fi & seed từ config.h nếu kho hoàn toàn trống
    wifiStore.begin();
    wifiStore.seedIfEmpty(WIFI_SSID, WIFI_PASSWORD);

    remoteProvisioner.begin(API_CONTROL_URL, deviceApiKey, apSsid);

    enterWifiConnectingState();
    Serial.println("[System] Khoi dong hoan tat. Mac dinh TAM DUNG, dang cho ket noi & lenh tu VPS...");
}

// ================================================================
// LOOP CHÍNH (100% NON-BLOCKING STATE MACHINE)
// ================================================================
void loop() {
    unsigned long now = millis();

    handleBootButton(now);
    updateStatusLed(now);

    switch (systemState) {
        case SystemState::WIFI_CONNECTING:
            stepWifiConnecting(now);
            break;

        case SystemState::ONLINE:
            stepOnline(now);
            break;

        case SystemState::PORTAL:
            portalProvisioner.loop();
            if (!portalProvisioner.isRunning()) {
                PortalResult res = portalProvisioner.getResult();
                if (res == PortalResult::CONNECTED_SAVED && WiFi.status() == WL_CONNECTED) {
                    enterOnlineState();
                } else {
                    enterWifiConnectingState();
                }
            }
            break;

        case SystemState::REMOTE_SWITCH: {
            RemoteActionOutcome outcome = remoteProvisioner.loop(wifiStore);
            if (outcome == RemoteActionOutcome::COMPLETED_ONLINE) {
                enterOnlineState();
            } else if (outcome == RemoteActionOutcome::NEED_RECONNECT_FALLBACK) {
                enterWifiConnectingState();
            }
            break;
        }

        case SystemState::BLE_OFFLINE:
            bleOfflineService.loop(now, readModbusSingleSample);
            break;
    }

    delay(systemState == SystemState::PORTAL ? 2 : 10);
}
