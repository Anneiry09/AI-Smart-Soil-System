-- =============================================================================
-- AI SMART SOIL SYSTEM - MICROSOFT SQL SERVER (T-SQL) PRIMARY STORAGE SCHEMA
-- Hỗ trợ NVARCHAR tiếng Việt có dấu & chống trùng lặp bằng record_uuid
-- =============================================================================

IF DB_ID(N'smart_soil_db') IS NULL
BEGIN
    CREATE DATABASE smart_soil_db;
END
GO

USE smart_soil_db;
GO

IF OBJECT_ID(N'dbo.devices', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.devices (
        device_id NVARCHAR(50) NOT NULL PRIMARY KEY,
        name NVARCHAR(120) NOT NULL,
        farm_owner NVARCHAR(120) NULL,
        location_name NVARCHAR(180) NULL,
        crop_type NVARCHAR(80) NULL,
        status NVARCHAR(20) NOT NULL DEFAULT N'ONLINE',
        last_seen_at DATETIME2 NULL,
        created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
END
GO

IF OBJECT_ID(N'dbo.telemetry_records', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.telemetry_records (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        record_uuid NVARCHAR(64) NULL UNIQUE,
        device_id NVARCHAR(50) NOT NULL,
        moisture FLOAT NOT NULL,
        temperature FLOAT NOT NULL,
        ec FLOAT NOT NULL,
        ph FLOAT NOT NULL,
        nitrogen FLOAT NULL,
        phosphorus FLOAT NULL,
        potassium FLOAT NULL,
        quality_flag NVARCHAR(24) NULL DEFAULT N'VALID',
        created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
    CREATE INDEX idx_device_created_at ON dbo.telemetry_records (device_id, created_at DESC);
END
GO

IF OBJECT_ID(N'dbo.measurement_samples', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.measurement_samples (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        record_uuid NVARCHAR(64) NOT NULL UNIQUE,
        device_id NVARCHAR(50) NOT NULL,
        farm_owner NVARCHAR(150) NOT NULL,
        zone_name NVARCHAR(150) NULL,
        point_label NVARCHAR(120) NULL,
        latitude FLOAT NULL,
        longitude FLOAT NULL,
        gps_accuracy_m FLOAT NULL,
        sample_type NVARCHAR(32) NOT NULL,
        environment_detail NVARCHAR(180) NULL,
        moisture FLOAT NOT NULL,
        temperature FLOAT NOT NULL,
        ec FLOAT NOT NULL,
        ph FLOAT NOT NULL,
        nitrogen FLOAT NULL,
        phosphorus FLOAT NULL,
        potassium FLOAT NULL,
        auto_condition_tags NVARCHAR(255) NOT NULL DEFAULT N'',
        confirmed_condition_tags NVARCHAR(255) NULL,
        condition_summary NVARCHAR(300) NOT NULL DEFAULT N'',
        note NVARCHAR(MAX) NULL,
        created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
    CREATE INDEX idx_sample_type_created ON dbo.measurement_samples (sample_type, created_at DESC);
    CREATE INDEX idx_sample_owner ON dbo.measurement_samples (farm_owner);
END
GO

IF OBJECT_ID(N'dbo.sync_audit_logs', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.sync_audit_logs (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        sync_batch_id NVARCHAR(64) NOT NULL,
        target_db NVARCHAR(20) NOT NULL,
        records_synced INT NOT NULL DEFAULT 0,
        records_skipped INT NOT NULL DEFAULT 0,
        status NVARCHAR(20) NOT NULL,
        error_message NVARCHAR(500) NULL,
        synced_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
    CREATE INDEX idx_sync_target_time ON dbo.sync_audit_logs (target_db, synced_at DESC);
END
GO

IF OBJECT_ID(N'dbo.calibration_samples', N'U') IS NULL
BEGIN
    CREATE TABLE dbo.calibration_samples (
        id INT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        device_id NVARCHAR(50) NOT NULL,
        environment_type NVARCHAR(40) NOT NULL,
        measured_ph FLOAT NOT NULL,
        reference_ph FLOAT NOT NULL,
        measured_ec FLOAT NOT NULL,
        reference_ec FLOAT NOT NULL,
        measured_moisture FLOAT NULL,
        note NVARCHAR(255) NULL,
        created_at DATETIME2 NOT NULL DEFAULT SYSUTCDATETIME()
    );
    CREATE INDEX idx_cal_device_env ON dbo.calibration_samples (device_id, environment_type);
END
GO
