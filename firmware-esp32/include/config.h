#ifndef CONFIG_H
#define CONFIG_H

// ==========================================
// 1. Cấu hình Mạng Wi-Fi
// ==========================================
// Hãy điền tên Wi-Fi (SSID) của bạn vào đây (vd: Tên Wi-Fi nhà hoặc điểm phát sóng 4G điện thoại)
#define WIFI_SSID           "KKH"
#define WIFI_PASSWORD       "khoakimhue"

// ==========================================
// 2. Cấu hình Backend Server (VPS wiservices)
// ==========================================
#define DEVICE_ID                "ESP32_SOIL_01"
#define API_SERVER_URL           "http://smartsoil.duckdns.org/api/v1/telemetry/"
#define API_RAW_TELEMETRY_URL    "http://smartsoil.duckdns.org/api/v1/telemetry/raw"
#define API_CONTROL_URL          "http://smartsoil.duckdns.org/api/v1/farms/devices/" DEVICE_ID "/control"

// ==========================================
// 3. Cấu hình Phần cứng RS485 & Cảm biến
// ==========================================
// ESP32 DOIT DEVKIT V1 kết nối module HW-0519
#define RS485_RX_PIN        16      // ESP32 GPIO 16 (RX2) -> Module RS485 TXD
#define RS485_TX_PIN        17      // ESP32 GPIO 17 (TX2) -> Module RS485 RXD
#define RS485_BAUD          9600    // Tốc độ Baud mặc định cảm biến đất

#define SENSOR_SLAVE_ID     1       // Modbus Slave ID mặc định (0x01)

// ==========================================
// 4. Cấu hình Bộ lọc trung vị, HTTP Polling & Chu kỳ gửi
// ==========================================
#define MEDIAN_SAMPLE_SIZE       10      // Số mẫu đọc liên tiếp để lọc trung vị (legacy)
#define SAMPLE_DELAY_MS          150     // Khoảng cách giữa các lần đọc mẫu (ms)
#define SEND_INTERVAL_MS         5000    // Chu kỳ gửi cũ (legacy)
#define CONTROL_POLL_INTERVAL_MS 2000    // Chu kỳ poll lệnh bật/tắt khi đang tạm dừng (2s)
#define RAW_SEND_INTERVAL_MS     1000    // Chu kỳ gửi từng mẫu thô khi đang đo (1s)

#endif // CONFIG_H
