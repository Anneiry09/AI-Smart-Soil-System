from typing import Any, Dict, Optional, Tuple

TEST_ENVIRONMENT_TYPES = {
    "water_distilled",
    "water_mineral",
    "water_tap",
    "water_acid",
    "water_alkaline",
    "water_saline",
    "other_test",
}

ENVIRONMENT_DEFAULT_LABELS = {
    "field_production": "Đất trồng thực tế",
    "water_distilled": "Nước cất",
    "water_mineral": "Nước khoáng",
    "water_tap": "Nước máy",
    "water_acid": "Nước chanh / Axit",
    "water_alkaline": "Nước kiềm / Baking soda",
    "water_saline": "Nước muối",
    "air_idle": "Ngoài không khí",
    "other_test": "Môi trường thử nghiệm",
}


def classify_telemetry_quality(
    moisture: float,
    temperature: float,
    ec: float,
    ph: float,
    n: Optional[float],
    p: Optional[float],
    k: Optional[float],
    environment_type: Optional[str] = None,
) -> Tuple[str, bool]:
    """
    Phân loại chất lượng bản ghi cảm biến và quyết định có sạch để huấn luyện AI không.
    Trả về (data_quality, is_clean_for_training).
    """
    n_val = float(n or 0.0)
    p_val = float(p or 0.0)
    k_val = float(k or 0.0)

    # 1. Lỗi phần cứng / vượt dải vật lý RS485
    if (
        moisture < 0.0
        or moisture > 100.0
        or temperature <= -30.0
        or temperature > 80.0
        or ec < 0.0
        or ec >= 19000.0
        or ph < 0.0
        or ph >= 13.5
    ):
        return "HARDWARE_ERROR", False

    # 2. Cảm biến để ngoài không khí khô hoặc mất tải RS485
    if environment_type == "air_idle" or (moisture < 5.0 and ec == 0.0 and n_val == 0.0 and p_val == 0.0 and k_val == 0.0):
        return "AIR_IDLE", False

    # 3. Phiên test môi trường nước (nước máy, chanh, baking soda, muối)
    if environment_type in TEST_ENVIRONMENT_TYPES:
        return "TEST_ENV", False

    if moisture < 5.0:
        return "OUTLIER", False

    return "VALID", True


def apply_calibration(raw: Dict[str, Optional[float]], calibration_config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Áp dụng hệ số hiệu chuẩn lên số đo thô mà không ghi đè dữ liệu gốc.
    Luôn nhúng 'applied_config' để truy vết chính xác cấu hình đã dùng.
    """
    cfg = dict(calibration_config or {})
    m_off = float(cfg.get("moisture_offset", 0.0))
    t_off = float(cfg.get("temp_offset", 0.0))
    ph_off = float(cfg.get("ph_offset", 0.0))
    ec_scale = float(cfg.get("ec_scale", 1.0))

    moisture = round(max(0.0, min(100.0, float(raw["moisture"]) + m_off)), 2)
    temperature = round(float(raw["temperature"]) + t_off, 2)
    ph = round(max(0.0, min(14.0, float(raw["ph"]) + ph_off)), 2)
    ec = round(max(0.0, float(raw["ec"]) * ec_scale), 2)

    return {
        "moisture": moisture,
        "temperature": temperature,
        "ec": ec,
        "ph": ph,
        "nitrogen": round(float(raw["nitrogen"]), 2) if raw.get("nitrogen") is not None else None,
        "phosphorus": round(float(raw["phosphorus"]), 2) if raw.get("phosphorus") is not None else None,
        "potassium": round(float(raw["potassium"]), 2) if raw.get("potassium") is not None else None,
        "applied_config": cfg,
    }
