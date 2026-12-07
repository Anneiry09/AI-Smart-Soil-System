-- =============================================================================
-- AI SMART SOIL SYSTEM - MYSQL 8+ PRIMARY STORAGE SCHEMA
-- Hỗ trợ UTF8MB4 đầy đủ tiếng Việt có dấu & chống trùng lặp bằng record_uuid
-- =============================================================================

CREATE DATABASE IF NOT EXISTS smart_soil_db
  CHARACTER SET utf8mb4
  COLLATE utf8mb4_unicode_ci;

USE smart_soil_db;

-- 1. Bảng quản lý danh mục node ESP32
CREATE TABLE IF NOT EXISTS devices (
    device_id VARCHAR(50) NOT NULL,
    name VARCHAR(120) NOT NULL,
    farm_owner VARCHAR(120) NULL,
    location_name VARCHAR(180) NULL,
    crop_type VARCHAR(80) NULL,
    status VARCHAR(20) NOT NULL DEFAULT 'ONLINE',
    last_seen_at DATETIME NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (device_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 2. Bảng dữ liệu quan trắc thời gian thực 7-in-1 từ ESP32
CREATE TABLE IF NOT EXISTS telemetry_records (
    id INT NOT NULL AUTO_INCREMENT,
    record_uuid VARCHAR(64) NULL,
    device_id VARCHAR(50) NOT NULL,
    moisture DOUBLE NOT NULL,
    temperature DOUBLE NOT NULL,
    ec DOUBLE NOT NULL,
    ph DOUBLE NOT NULL,
    nitrogen DOUBLE NULL,
    phosphorus DOUBLE NULL,
    potassium DOUBLE NULL,
    quality_flag VARCHAR(24) NULL DEFAULT 'VALID',
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_telemetry_uuid (record_uuid),
    KEY idx_device_created_at (device_id, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 3. Bảng phiếu mẫu đo đa môi trường có ghi chú vườn/loại mẫu & tình trạng đất
CREATE TABLE IF NOT EXISTS measurement_samples (
    id INT NOT NULL AUTO_INCREMENT,
    record_uuid VARCHAR(64) NOT NULL,
    device_id VARCHAR(50) NOT NULL,
    farm_owner VARCHAR(150) NOT NULL,
    zone_name VARCHAR(150) NULL,
    point_label VARCHAR(120) NULL,
    latitude DOUBLE NULL,
    longitude DOUBLE NULL,
    gps_accuracy_m DOUBLE NULL,
    sample_type VARCHAR(32) NOT NULL COMMENT 'field_soil | test_soil | test_solution',
    environment_detail VARCHAR(180) NULL,
    moisture DOUBLE NOT NULL,
    temperature DOUBLE NOT NULL,
    ec DOUBLE NOT NULL,
    ph DOUBLE NOT NULL,
    nitrogen DOUBLE NULL,
    phosphorus DOUBLE NULL,
    potassium DOUBLE NULL,
    auto_condition_tags VARCHAR(255) NOT NULL DEFAULT '',
    confirmed_condition_tags VARCHAR(255) NULL,
    condition_summary VARCHAR(300) NOT NULL DEFAULT '',
    note TEXT NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    UNIQUE KEY uq_sample_uuid (record_uuid),
    KEY idx_sample_type_created (sample_type, created_at),
    KEY idx_sample_owner (farm_owner)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 4. Bảng nhật ký đồng bộ từ SQLite phụ (Offline) lên MySQL & SQL Server
CREATE TABLE IF NOT EXISTS sync_audit_logs (
    id INT NOT NULL AUTO_INCREMENT,
    sync_batch_id VARCHAR(64) NOT NULL,
    target_db VARCHAR(20) NOT NULL,
    records_synced INT NOT NULL DEFAULT 0,
    records_skipped INT NOT NULL DEFAULT 0,
    status VARCHAR(20) NOT NULL,
    error_message VARCHAR(500) NULL,
    synced_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_sync_target_time (target_db, synced_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

-- 5. Bảng mẫu hiệu chuẩn cảm biến đối chứng
CREATE TABLE IF NOT EXISTS calibration_samples (
    id INT NOT NULL AUTO_INCREMENT,
    device_id VARCHAR(50) NOT NULL,
    environment_type VARCHAR(40) NOT NULL,
    measured_ph DOUBLE NOT NULL,
    reference_ph DOUBLE NOT NULL,
    measured_ec DOUBLE NOT NULL,
    reference_ec DOUBLE NOT NULL,
    measured_moisture DOUBLE NULL,
    note VARCHAR(255) NULL,
    created_at DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (id),
    KEY idx_cal_device_env (device_id, environment_type)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
