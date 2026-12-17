from typing import Any, Dict, Optional

ENVIRONMENT_DEFAULT_LABELS = {
    "field_production": "Đất trồng thực tế",
    "water_distilled": "Nước cất",
    "water_mineral": "Nước khoáng",
    "water_tap": "Nước máy",
    "water_acid": "Nước chanh / Axit",
    "water_alkaline": "Nước kiềm / Baking soda",
    "water_saline": "Nước muối",
    "air_idle": "Ngoài không khí",
    "other_test": "Mẫu thử nghiệm",
}


def resolve_is_field_soil(
    is_field_soil: Optional[bool] = None,
    environment_type: Optional[str] = None,
) -> bool:
    """
    Xác định mẫu có phải đất thực địa (được phép chạy AI) hay không.
    Whitelist nghiêm ngặt: chỉ 'field_production' trả True khi is_field_soil không được chỉ định rõ.
    """
    if is_field_soil is not None:
        return bool(is_field_soil)
    if environment_type is not None and environment_type.strip():
        return environment_type.strip().lower() == "field_production"
    return True


def classify_telemetry_quality(
    moisture: float,
    temperature: float,
    ec: float,
    ph: float,
    n: Optional[float],
    p: Optional[float],
    k: Optional[float],
    environment_type: Optional[str] = None,
) -> str:
    """
    Phân loại thuần chất lượng tín hiệu cảm biến:
    'HARDWARE_ERROR' | 'AIR_IDLE' | 'OUTLIER' | 'VALID'.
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
        return "HARDWARE_ERROR"

    # 2. Cảm biến để ngoài không khí khô hoặc mất tải RS485
    if environment_type == "air_idle" or (moisture < 5.0 and ec == 0.0 and n_val == 0.0 and p_val == 0.0 and k_val == 0.0):
        return "AIR_IDLE"

    if moisture < 5.0:
        return "OUTLIER"

    return "VALID"


def apply_calibration(raw: Dict[str, Optional[float]], calibration_config: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Áp dụng hệ số hiệu chuẩn lên số đo thô mà không ghi đè dữ liệu gốc.
    Luôn nhúng 'applied_config' để truy vết chính xác cấu hình đã dùng.
    """
    cfg = dict(calibration_config or {})
    m_off = float(cfg.get("moisture_offset", 0.0))
    t_off = float(cfg.get("temp_offset", 0.0))
    ph_off = float(cfg.get("ph_offset", 0.0))
    ph_scale = float(cfg.get("ph_scale", 1.0))
    ec_scale = float(cfg.get("ec_scale", 1.0))

    moisture = round(max(0.0, min(100.0, float(raw["moisture"]) + m_off)), 2)
    temperature = round(float(raw["temperature"]) + t_off, 2)
    ph = round(max(0.0, min(14.0, float(raw["ph"]) * ph_scale + ph_off)), 2)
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
