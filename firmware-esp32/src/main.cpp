#include <Arduino.h>
#include <WiFi.h>
#include <HTTPClient.h>
#include <ArduinoJson.h>
#include <ModbusMaster.h>
#include <algorithm>
#include "config.h"

// Khởi tạo đối tượng ModbusMaster
ModbusMaster node;

// Trạng thái điều khiển từ xa (HTTP Polling + Piggyback)
bool isMeasuring = false; // Mặc định TẮT khi cắm nguồn để không gửi rác
unsigned long sampleIntervalMs = RAW_SEND_INTERVAL_MS;
unsigned long pollIntervalMs = CONTROL_POLL_INTERVAL_MS;

// Cấu trúc dữ liệu đo đạc cảm biến đất
struct SoilData {
    float moisture;     // Độ ẩm đất (%)
    float temperature;  // Nhiệt độ đất (°C)
    float ec;           // Độ dẫn điện (us/cm)
    float ph;           // Độ pH
    float nitrogen;     // Nitơ (mg/kg)
    float phosphorus;   // Photpho (mg/kg)
    float potassium;    // Kali (mg/kg)
    int sampleCount;    // Số mẫu hợp lệ dùng để tính trung vị
    bool isValid;       // Trạng thái đọc thành công
};

// ================================================================
// HÀM QUẢN LÝ KẾT NỐI WI-FI (Tự động kết nối lại khi mất sóng)
// ================================================================
void ensureWiFiConnected() {
    if (WiFi.status() == WL_CONNECTED) return;

    Serial.print("[Wi-Fi] Dang ket noi toi SSID: ");
    Serial.println(WIFI_SSID);

    WiFi.mode(WIFI_STA);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);

    unsigned long startAttempt = millis();
    // Chờ tối đa 15 giây
    while (WiFi.status() != WL_CONNECTED && millis() - startAttempt < 15000) {
        delay(500);
        Serial.print(".");
    }

    if (WiFi.status() == WL_CONNECTED) {
        Serial.println("\n[Wi-Fi] Ket noi THANH CONG!");
        Serial.print("[Wi-Fi] IP Local ESP32: ");
        Serial.println(WiFi.localIP());
    } else {
        Serial.println("\n[Wi-Fi] Ket noi that bai, se thu lai o chu ky sau.");
    }
}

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
        // Không đủ mẫu hợp lệ
        filtered.sampleCount = validCount;
        filtered.isValid = false;
        return filtered;
    }

    // Sắp xếp các mảng mẫu theo thứ tự tăng dần
    std::sort(moistArr, moistArr + validCount);
    std::sort(tempArr,  tempArr  + validCount);
    std::sort(ecArr,    ecArr    + validCount);
    std::sort(phArr,    phArr    + validCount);
    std::sort(nArr,     nArr     + validCount);
    std::sort(pArr,     pArr     + validCount);
    std::sort(kArr,     kArr     + validCount);

    // Tính trung vị chuẩn cho cả số mẫu chẵn (10 mẫu) và số mẫu lẻ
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
// HÀM ĐÓNG GÓI JSON & GỬI HTTP POST LÊN MÁY CHỦ VPS
// ================================================================
bool sendTelemetryToServer(const SoilData& data) {
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[HTTP] Khong the gui: Wi-Fi chua ket noi!");
        return false;
    }

    // Đóng gói JSON payload bằng ArduinoJson v7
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
    http.setTimeout(5000); // Timeout 5s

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
// HTTP POLLING: ĐỌC LỆNH BẬT/TẮT TỪ VPS (Khi đang tạm dừng)
// ================================================================
bool pollDeviceControl() {
    if (WiFi.status() != WL_CONNECTED) {
        isMeasuring = false;
        return false;
    }

    HTTPClient http;
    http.begin(API_CONTROL_URL);
    attachDeviceKeyHeader(http);
    http.setTimeout(4000);

    int httpCode = http.GET();
    if (httpCode == 200) {
        String body = http.getString();
        JsonDocument respDoc;
        DeserializationError err = deserializeJson(respDoc, body);
        if (!err) {
            bool nextState = respDoc["is_measuring"] | false;
            sampleIntervalMs = respDoc["sample_interval_ms"] | RAW_SEND_INTERVAL_MS;
            pollIntervalMs = respDoc["poll_interval_ms"] | CONTROL_POLL_INTERVAL_MS;
            const char* modeStr = respDoc["mode"] | "OFF";
            if (nextState != isMeasuring) {
                Serial.printf("[Control] Chuyen trang thai -> %s (mode=%s, interval=%lums)\n",
                              nextState ? "BAT DO" : "TAM DUNG", modeStr, sampleIntervalMs);
            }
            isMeasuring = nextState;
            http.end();
            return true;
        }
        Serial.println("[Control] Loi parse JSON phan hoi /control");
    } else {
        Serial.printf("[Control] Khong doc duoc /control (Ma %d) -> giu TAM DUNG\n", httpCode);
    }

    isMeasuring = false;
    http.end();
    return false;
}

// ================================================================
// GỬI 1 MẪU ĐO THÔ LÊN VPS + ĐỌC LỆNH PIGGYBACK (should_measure)
// ================================================================
bool sendRawSampleToServer(const SoilData& sample) {
    if (WiFi.status() != WL_CONNECTED) {
        Serial.println("[HTTP] Khong the gui mau tho: Wi-Fi chua ket noi!");
        isMeasuring = false;
        return false;
    }

    JsonDocument doc;
    doc["device_id"]   = DEVICE_ID;
    doc["moisture"]    = sample.moisture;
    doc["temperature"] = sample.temperature;
    doc["ec"]          = sample.ec;
    doc["ph"]          = sample.ph;
    doc["nitrogen"]    = sample.nitrogen;
    doc["phosphorus"]  = sample.phosphorus;
    doc["potassium"]   = sample.potassium;

    String jsonPayload;
    serializeJson(doc, jsonPayload);

    HTTPClient http;
    http.begin(API_RAW_TELEMETRY_URL);
    attachDeviceKeyHeader(http);
    http.addHeader("Content-Type", "application/json");
    http.setTimeout(5000);

    Serial.print("[RAW HTTP] Gui mau tho: ");
    Serial.println(jsonPayload);

    int httpCode = http.POST(jsonPayload);
    bool isSuccess = false;
    if (httpCode == 200 || httpCode == 201) {
        String response = http.getString();
        JsonDocument respDoc;
        DeserializationError err = deserializeJson(respDoc, response);
        if (!err) {
            isMeasuring = respDoc["should_measure"] | false;
            sampleIntervalMs = respDoc["sample_interval_ms"] | RAW_SEND_INTERVAL_MS;
            int rawId = respDoc["raw_record_id"] | 0;
            int medId = respDoc["median_record_id"] | 0;
            int prog = respDoc["batch_progress"] | 0;
            int bSize = respDoc["batch_size"] | 10;
            Serial.printf("[RAW HTTP] OK (raw=#%d, lo=%d/%d, TV=#%d, tiep_tuc=%s)\n",
                          rawId, prog, bSize, medId, isMeasuring ? "CO" : "TAT");
            isSuccess = true;
        } else {
            Serial.printf("[RAW HTTP] Ma %d nhung loi JSON: %s\n", httpCode, response.c_str());
        }
    } else {
        Serial.printf("[RAW HTTP] Loi gui mau tho (Ma %d: %s) -> dong bo lai /control\n",
                      httpCode, http.errorToString(httpCode).c_str());
        isMeasuring = false; // Vòng sau poll /control để đồng bộ lại trạng thái
    }

    http.end();
    return isSuccess;
}

// ================================================================
// SETUP
// ================================================================
void setup() {
    Serial.begin(115200);
    delay(1000);

    Serial.println("\n==========================================");
    Serial.println("  AI SMART SOIL SYSTEM - ESP32 NODE");
    Serial.println("  Control URL: " API_CONTROL_URL);
    Serial.println("  Raw URL:     " API_RAW_TELEMETRY_URL);
    Serial.println("==========================================\n");

    // Khởi tạo Serial2 cho kết nối RS485
    // RX2 = GPIO 16, TX2 = GPIO 17
    Serial2.begin(RS485_BAUD, SERIAL_8N1, RS485_RX_PIN, RS485_TX_PIN);
    node.begin(SENSOR_SLAVE_ID, Serial2);
    Serial.println("[Hardware] RS485 Modbus RTU da san sang (RX: 16, TX: 17).");

    // Kết nối Wi-Fi
    ensureWiFiConnected();

    Serial.println("[System] Khoi dong hoan tat. Mac dinh TAM DUNG, dang cho lenh tu VPS...");
}

// ================================================================
// LOOP CHÍNH (HTTP Polling khi tắt + Gửi mẫu thô 1s/lần khi bật)
// ================================================================
void loop() {
    ensureWiFiConnected();
    if (WiFi.status() != WL_CONNECTED) {
        isMeasuring = false;
        delay(pollIntervalMs);
        return;
    }

    // 1. Khi đang TẮT: chỉ poll nhẹ /control mỗi 2s, tuyệt đối không gửi rác
    if (!isMeasuring) {
        pollDeviceControl();
        if (!isMeasuring) {
            Serial.println("[Control] Dang TAM DUNG (cho lenh bat tu Web/App)...");
            delay(pollIntervalMs);
            return;
        }
    }

    // 2. Khi đang BẬT: đọc 1 mẫu thô Modbus và gửi lên /api/v1/telemetry/raw
    SoilData sample = readModbusSingleSample();
    if (sample.isValid) {
        Serial.printf("[Mau Tho] Am: %.1f%% | Nhiet: %.1f*C | EC: %.0f us/cm | pH: %.1f | NPK: %.0f-%.0f-%.0f\n",
                      sample.moisture, sample.temperature, sample.ec, sample.ph,
                      sample.nitrogen, sample.phosphorus, sample.potassium);
        sendRawSampleToServer(sample);
    } else {
        Serial.println("[Canh bao] Khong doc duoc mau RS485! Kiem tra nguon 12V/day A-B.");
        // Vẫn kiểm tra /control để kịp nhận lệnh TẮT nếu cảm biến đang bị tháo
        pollDeviceControl();
    }

    delay(sampleIntervalMs);
}
