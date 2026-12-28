"""
Zero-Pickle Production Inference Engine (v2) for AI Smart Soil System.

Integrates:
- Model 1 (`crop-sdm-v1.2`): 29-crop ecological Species Distribution Model (XGBoost .ubj bundle)
- Model 2A (`soil-guard-sqi-v1.1` Sensor Guard): 4-class batch sensor anomaly detector (.ubj)
- Model 2B (`soil-guard-sqi-v1.1` Soil Quality & Pedotransfer):
  - USDA texture classification + Field Capacity (FC) & Wilting Point (WP) pedotransfer (.ubj)
  - Data-driven PCA + symmetric empirical quantile Soil Quality Index (SQI)
  - Field-to-Lab SQI regressor (.ubj) with native XGBoost TreeSHAP (`pred_contribs=True`)
- `EnvGridLookup`: 45,857-cell 0.05° Vietnam/SEA WorldClim + SoilGrids lookup (`env_grid_vn_sea.npz`)

Self-contained: pure `numpy` + `xgboost` + Python stdlib (zero pickle/joblib/sklearn/pandas).
Every XGBoost Booster enforces `nthread=1` for predictable latency on small VPS hosts.
"""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import unicodedata
import zipfile
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import xgboost as xgb

logger = logging.getLogger("soil_ai.v2_engine")

DEFAULT_V2_DIR = Path(__file__).resolve().parent / "artifacts" / "v2"
DEFAULT_STAGE_PROFILES_PATH = Path(__file__).resolve().parent / "crop_stage_profiles.json"

_SOIL_TEXTURE_PRESETS_LOCK = threading.Lock()
_SOIL_TEXTURE_PRESETS_CACHE: Optional[Dict[str, Dict[str, Any]]] = None
_SOIL_TEXTURE_ALIAS_INDEX: Optional[Dict[str, str]] = None


def _normalize_texture_token(raw: str) -> str:
    txt = str(raw).strip().replace("đ", "d").replace("Đ", "d")
    txt = unicodedata.normalize("NFD", txt)
    txt = "".join(ch for ch in txt if unicodedata.category(ch) != "Mn")
    txt = re.sub(r"[^a-zA-Z0-9]+", " ", txt.lower()).strip()
    return txt


def load_soil_texture_presets() -> Dict[str, Dict[str, Any]]:
    global _SOIL_TEXTURE_PRESETS_CACHE, _SOIL_TEXTURE_ALIAS_INDEX
    if _SOIL_TEXTURE_PRESETS_CACHE is not None:
        return _SOIL_TEXTURE_PRESETS_CACHE
    with _SOIL_TEXTURE_PRESETS_LOCK:
        if _SOIL_TEXTURE_PRESETS_CACHE is None:
            raw = json.loads(DEFAULT_STAGE_PROFILES_PATH.read_text(encoding="utf-8"))
            presets = dict(raw.get("soil_texture_presets") or {})
            alias_idx: Dict[str, str] = {}
            for pid, pdata in presets.items():
                alias_idx[_normalize_texture_token(pid)] = pid
                if pdata.get("label_vi"):
                    alias_idx[_normalize_texture_token(str(pdata["label_vi"]))] = pid
                for alias in pdata.get("aliases") or []:
                    alias_idx[_normalize_texture_token(str(alias))] = pid
            _SOIL_TEXTURE_PRESETS_CACHE = presets
            _SOIL_TEXTURE_ALIAS_INDEX = alias_idx
    return _SOIL_TEXTURE_PRESETS_CACHE


def resolve_soil_texture_preset(override: Optional[str]) -> Optional[Tuple[str, Dict[str, Any]]]:
    """Chuẩn hóa mã hoặc tên tiếng Việt loại đất thực địa về (preset_id, preset_dict); trả None nếu không khớp."""
    if override is None:
        return None
    token = _normalize_texture_token(str(override))
    if not token:
        return None
    presets = load_soil_texture_presets()
    assert _SOIL_TEXTURE_ALIAS_INDEX is not None
    pid = _SOIL_TEXTURE_ALIAS_INDEX.get(token)
    if pid is None:
        return None
    return pid, presets[pid]

BATCH_FEATURE_COLS: Tuple[str, ...] = (
    "moisture_med",
    "temp_med",
    "ec_med",
    "ph_med",
    "moisture_std",
    "temp_std",
    "ec_std",
    "ph_std",
    "moisture_iqr",
    "ec_iqr",
    "moisture_drift",
    "ec_drift",
    "ph_drift",
    "max_repeat_ratio_moist",
    "max_repeat_ratio_ec",
    "zero_var_channels",
    "ec_log",
    "ec_per_moisture",
    "moist_sat_margin",
    "window_size",
)

SENSOR_GUARD_CLASSES: Tuple[str, ...] = (
    "VALID_SOIL",
    "IN_AIR",
    "WATER_OR_FAULT",
    "DRIFT_OR_STUCK_SENSOR",
)

USDA_TEXTURE_VI: Dict[str, str] = {
    "clay": "Đất sét",
    "silty_clay": "Đất sét thịt mịn",
    "sandy_clay": "Đất sét pha cát",
    "clay_loam": "Đất thịt pha sét",
    "silty_clay_loam": "Đất thịt sét mịn",
    "sandy_clay_loam": "Đất thịt sét pha cát",
    "loam": "Đất thịt trung bình",
    "silt_loam": "Đất thịt pha bột mịn",
    "silt": "Đất bột mịn (phù sa mịn)",
    "sandy_loam": "Đất thịt pha cát",
    "loamy_sand": "Đất cát pha thịt",
    "sand": "Đất cát",
    "unknown": "Chưa xác định kết cấu",
}

MOISTURE_STATUS_VI: Dict[str, str] = {
    "DROUGHT_STRESS": "Hạn nặng (dưới điểm héo vĩnh viễn)",
    "WATER_DEFICIT": "Thiếu ẩm (dưới ngưỡng tưới MADP)",
    "OPTIMAL": "Độ ẩm tối ưu (trong vùng nước hữu hiệu)",
    "EXCESS_WET": "Dư ẩm / Bão hòa (vượt sức chứa ẩm đồng ruộng)",
}

SQI_FEATURE_NAMES_VI: Dict[str, str] = {
    "ph_h2o": "Độ chua pH thực đo",
    "ec_dsm": "Độ dẫn điện EC (độ mặn)",
    "clay_pct": "Tỉ lệ sét (SoilGrids)",
    "sand_pct": "Tỉ lệ cát (SoilGrids)",
    "silt_pct": "Tỉ lệ thịt/bột (SoilGrids)",
    "soc_gkg": "Hàm lượng hữu cơ SOC (SoilGrids)",
    "cec_cmolkg": "Khả năng trao đổi cation CEC",
    "bdod_gcm3": "Dung trọng đất (độ chặt)",
}

DEFAULT_GROUP_SUITABILITY_THRESHOLDS: Dict[str, float] = {
    "perennial_high_capex": 0.68,
    "staple_mid_cycle": 0.65,
    "short_cycle_veg": 0.60,
}

CROP_RISK_TIER_MAP: Dict[str, str] = {
    # perennial_high_capex (13 crops)
    "coffee_arabica": "perennial_high_capex",
    "coffee_robusta": "perennial_high_capex",
    "durian": "perennial_high_capex",
    "avocado": "perennial_high_capex",
    "rubber": "perennial_high_capex",
    "cashew": "perennial_high_capex",
    "coconut": "perennial_high_capex",
    "tea": "perennial_high_capex",
    "pepper": "perennial_high_capex",
    "mango": "perennial_high_capex",
    "cinnamon": "perennial_high_capex",
    "orange": "perennial_high_capex",
    "grapefruitetc": "perennial_high_capex",
    # staple_mid_cycle (8 crops)
    "rice": "staple_mid_cycle",
    "maize": "staple_mid_cycle",
    "cassava": "staple_mid_cycle",
    "sugarcane": "staple_mid_cycle",
    "groundnut": "staple_mid_cycle",
    "banana": "staple_mid_cycle",
    "pineapple": "staple_mid_cycle",
    "dragon_fruit": "staple_mid_cycle",
    # short_cycle_veg (8 crops)
    "sweetpotato": "short_cycle_veg",
    "onion": "short_cycle_veg",
    "watermelon": "short_cycle_veg",
    "pimento": "short_cycle_veg",
    "cabbage": "short_cycle_veg",
    "potato": "short_cycle_veg",
    "cauliflower": "short_cycle_veg",
    "cucumberetc": "short_cycle_veg",
}

_SOILGRIDS_ALIAS_MAP: Dict[str, str] = {
    "soil_ph": "ph_h2o",
    "soil_clay_pct": "clay_pct",
    "soil_sand_pct": "sand_pct",
    "soil_silt_pct": "silt_pct",
    "soil_soc_gkg": "soc_gkg",
    "soil_cec_cmolkg": "cec_cmolkg",
    "soil_bdod_gcm3": "bdod_gcm3",
}


def round_half_up(val: float, ndigits: int = 1) -> float:
    """Deterministic round-half-up matching JS Math.round(v * 10**d) / 10**d (eliminates D4 banker's rounding drift)."""
    num = float(val)
    if not math.isfinite(num):
        return 0.0
    quant = Decimal("1") if ndigits <= 0 else Decimal("0." + "0" * (ndigits - 1) + "1")
    return float(Decimal(f"{num:.10f}").quantize(quant, rounding=ROUND_HALF_UP))


def classify_sqi_tier(
    score: float,
    low_cutoff: float = 45.0,
    high_cutoff: float = 70.0,
) -> Dict[str, str]:
    """Single source of truth for SQI / soil health tier classification [G3-3].

    Rounds to 1 decimal place consistently before comparing against cutoffs [45.0, 70.0]
    so `soil_hydraulics.sqi_tier`, `soil_health.code`, and `pillars[nutrition_npk].status`
    never disagree around boundary values (e.g. 69.76 -> 69.8 < 70.0).
    """
    s = round_half_up(float(score), 1)
    if s < low_cutoff:
        return {"sqi_tier": "LOW", "health_code": "KEM", "pillar_status": "NGUY_HIEM", "pillar_status_vi": "Nguy hiểm"}
    if s < high_cutoff:
        return {"sqi_tier": "MODERATE", "health_code": "TRUNG_BINH", "pillar_status": "CANH_BAO", "pillar_status_vi": "Cảnh báo"}
    return {"sqi_tier": "HIGH", "health_code": "TOT", "pillar_status": "TOT", "pillar_status_vi": "Ổn định"}


def _to_finite_float(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0088
    phi1 = math.radians(lat1)
    phi2 = math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi * 0.5) ** 2 + math.cos(phi1) * math.cos(phi2) * (math.sin(dlambda * 0.5) ** 2)
    return float(2.0 * r * math.asin(min(1.0, math.sqrt(max(0.0, a)))))


def get_crop_risk_tier(crop_id: str) -> str:
    return CROP_RISK_TIER_MAP.get(str(crop_id), "staple_mid_cycle")


def classify_usda_texture(
    clay_pct: float,
    sand_pct: float,
    silt_pct: float,
    tolerance: float = 5.0,
) -> str:
    """Classify soil texture into the 12 standard USDA classes (1-to-1 with ai-pipeline)."""
    clay = _to_finite_float(clay_pct)
    sand = _to_finite_float(sand_pct)
    silt = _to_finite_float(silt_pct)
    if clay is None or sand is None or silt is None:
        return "unknown"
    if clay < 0.0 or sand < 0.0 or silt < 0.0:
        return "unknown"

    total = clay + sand + silt
    if total <= 0.0 or abs(total - 100.0) > float(tolerance):
        return "unknown"

    scale = 100.0 / total
    c = clay * scale
    sa = sand * scale
    si = silt * scale

    if c >= 40.0:
        if si >= 40.0:
            return "silty_clay"
        if sa > 45.0:
            return "sandy_clay"
        return "clay"

    if c >= 35.0:
        if sa > 45.0:
            return "sandy_clay"
        if sa > 20.0:
            return "clay_loam"
        return "silty_clay_loam"

    if c >= 27.0:
        if sa > 45.0:
            return "sandy_clay_loam"
        if sa > 20.0:
            return "clay_loam"
        return "silty_clay_loam"

    if c >= 20.0:
        if si >= 50.0:
            return "silt_loam"
        if si >= 28.0:
            return "loam"
        return "sandy_clay_loam"

    if c >= 12.0:
        if si >= 50.0:
            return "silt_loam"
        if si + 2.0 * c < 30.0:
            return "loamy_sand"
        if sa > 52.0:
            return "sandy_loam"
        return "loam"

    if c >= 7.0:
        if si >= 80.0:
            return "silt"
        if si >= 50.0:
            return "silt_loam"
        if si + 1.5 * c < 15.0:
            return "sand"
        if si + 2.0 * c < 30.0:
            return "loamy_sand"
        if sa > 52.0:
            return "sandy_loam"
        return "loam"

    # 0 <= c < 7
    if si >= 80.0:
        return "silt"
    if si >= 50.0:
        return "silt_loam"
    if si + 1.5 * c < 15.0:
        return "sand"
    if si + 2.0 * c < 30.0:
        return "loamy_sand"
    return "sandy_loam"


def _channel_stats(arr: np.ndarray) -> Tuple[float, float, float, float, float]:
    """Return (median, std, iqr, drift, max_repeat_ratio) for a 1D numeric array."""
    finite = arr[np.isfinite(arr)]
    if finite.size == 0:
        return 0.0, 0.0, 0.0, 0.0, 1.0

    med = float(np.median(finite))
    std = float(np.std(finite, ddof=0))
    if std < 1e-12:
        std = 0.0
    q25, q75 = np.percentile(finite, [25.0, 75.0])
    iqr = float(q75 - q25)
    if iqr < 1e-12:
        iqr = 0.0
    drift = float(finite[-1] - finite[0]) if finite.size >= 2 else 0.0
    if abs(drift) < 1e-12:
        drift = 0.0

    rounded = np.round(finite, 4)
    _, counts = np.unique(rounded, return_counts=True)
    max_repeat_ratio = float(counts.max() / finite.size)
    return med, std, iqr, drift, max_repeat_ratio


def _extract_channel_value(sample: Dict[str, Any], aliases: Tuple[str, ...]) -> float:
    for key in aliases:
        if key in sample:
            val = _to_finite_float(sample[key])
            if val is not None:
                return val
    return float("nan")


def extract_batch_features(raw_samples: List[Dict[str, float]]) -> Dict[str, float]:
    """Extract the exact 20 Sensor Guard batch features from a 1..N-sample window."""
    if not raw_samples:
        raise ValueError("raw_samples must contain at least 1 sample")

    n = len(raw_samples)
    moist = np.empty(n, dtype=np.float64)
    temp = np.empty(n, dtype=np.float64)
    ec = np.empty(n, dtype=np.float64)
    ph = np.empty(n, dtype=np.float64)

    for i, s in enumerate(raw_samples):
        moist[i] = _extract_channel_value(s, ("moisture", "soil_moisture", "vwc"))
        temp[i] = _extract_channel_value(s, ("temperature", "temp"))
        ec[i] = _extract_channel_value(s, ("ec_us", "ec"))
        ph[i] = _extract_channel_value(s, ("ph_raw", "ph"))

    m_med, m_std, m_iqr, m_drift, m_rep = _channel_stats(moist)
    t_med, t_std, _, _, _ = _channel_stats(temp)
    e_med, e_std, e_iqr, e_drift, e_rep = _channel_stats(ec)
    p_med, p_std, _, p_drift, _ = _channel_stats(ph)

    zero_var = float(sum(1 for s in (m_std, t_std, e_std, p_std) if s == 0.0))
    ec_log = float(math.log1p(max(0.0, e_med)))
    ec_per_moisture = float(e_med / max(m_med, 1.0))
    moist_sat_margin = float(100.0 - m_med)

    return {
        "moisture_med": m_med,
        "temp_med": t_med,
        "ec_med": e_med,
        "ph_med": p_med,
        "moisture_std": m_std,
        "temp_std": t_std,
        "ec_std": e_std,
        "ph_std": p_std,
        "moisture_iqr": m_iqr,
        "ec_iqr": e_iqr,
        "moisture_drift": m_drift,
        "ec_drift": e_drift,
        "ph_drift": p_drift,
        "max_repeat_ratio_moist": m_rep,
        "max_repeat_ratio_ec": e_rep,
        "zero_var_channels": zero_var,
        "ec_log": ec_log,
        "ec_per_moisture": ec_per_moisture,
        "moist_sat_margin": moist_sat_margin,
        "window_size": float(n),
    }


def transform_data_driven_sqi_row(
    row: Dict[str, float],
    sqi_model: Dict[str, Any],
) -> float:
    """Pure-numpy symmetric mid-rank empirical quantile SQI bounded [0.0, 100.0]."""
    feature_cols: List[str] = list(sqi_model["feature_cols"])
    train_medians: Dict[str, Any] = sqi_model["train_medians"]
    train_means: Dict[str, Any] = sqi_model["train_means"]
    train_stds: Dict[str, Any] = sqi_model["train_stds"]
    composite_weights = np.asarray(sqi_model["composite_weights"], dtype=np.float64)

    x = np.empty(len(feature_cols), dtype=np.float64)
    means = np.empty(len(feature_cols), dtype=np.float64)
    stds = np.empty(len(feature_cols), dtype=np.float64)

    for j, col in enumerate(feature_cols):
        val = _to_finite_float(row.get(col))
        if val is None:
            val = float(train_medians[col])
        x[j] = val
        means[j] = float(train_means[col])
        s = float(train_stds[col])
        stds[j] = s if (math.isfinite(s) and s > 1e-12) else 1.0

    z = (x - means) / stds
    raw_score = float(np.dot(z, composite_weights))

    q_probs = np.asarray(sqi_model["quantile_probs"], dtype=np.float64)
    q_vals = np.asarray(sqi_model["quantile_values"], dtype=np.float64)
    if q_vals.size == 0 or float(q_vals[-1] - q_vals[0]) <= 1e-12:
        return 50.0

    p_right = float(np.interp(raw_score, q_vals, q_probs))
    p_left = float(np.interp(-raw_score, -q_vals[::-1], q_probs[::-1]))
    score = 0.5 * (p_left + p_right) * 100.0
    if not math.isfinite(score):
        return 50.0
    return float(np.clip(score, 0.0, 100.0))


class EnvGridLookup:
    """Fast vectorized nearest-cell lookup over the 0.05° Vietnam/SEA WorldClim + SoilGrids grid."""

    def __init__(self, npz_path: Path) -> None:
        if not npz_path.is_file():
            raise FileNotFoundError(f"Missing environment grid archive: {npz_path}")
        with np.load(npz_path, allow_pickle=False) as data:
            self.lons: np.ndarray = np.asarray(data["lons"], dtype=np.float32)
            self.lats: np.ndarray = np.asarray(data["lats"], dtype=np.float32)
            self._lons64: np.ndarray = self.lons.astype(np.float64)
            self._lats64: np.ndarray = self.lats.astype(np.float64)
            self.features: np.ndarray = np.asarray(data["features"], dtype=np.float32)
            self.feature_cols: List[str] = [str(c) for c in data["feature_cols"].tolist()]
        self.n_cells: int = int(self.lats.shape[0])

    def lookup(
        self,
        lat: Optional[float],
        lon: Optional[float],
        max_dist_km: float = 150.0,
    ) -> Tuple[Dict[str, float], Dict[str, Any]]:
        lat_f = _to_finite_float(lat)
        lon_f = _to_finite_float(lon)
        if (
            lat_f is None
            or lon_f is None
            or lat_f < -90.0
            or lat_f > 90.0
            or lon_f < -180.0
            or lon_f > 180.0
            or self.n_cells == 0
        ):
            return {}, {"source": "train_medians_fallback", "distance_km": None}

        # Đồng nhất phép tính khoảng cách bằng float64 + tie-breaker (grid_lat, grid_lon) nhỏ hơn khi chênh < 1e-12
        cos_lat = math.cos(math.radians(lat_f))
        dlon = (self._lons64 - lon_f) * cos_lat
        dlat = self._lats64 - lat_f
        dist2 = dlon * dlon + dlat * dlat
        min_d2 = float(np.min(dist2))
        tied = np.where(np.abs(dist2 - min_d2) < 1e-12)[0]
        if tied.size == 1:
            idx = int(tied[0])
        else:
            idx = int(min(tied.tolist(), key=lambda i: (float(self._lats64[i]), float(self._lons64[i]))))

        grid_lat = float(self._lats64[idx])
        grid_lon = float(self._lons64[idx])
        dist_km = _haversine_km(lat_f, lon_f, grid_lat, grid_lon)
        if dist_km > float(max_dist_km):
            return {}, {"source": "train_medians_fallback", "distance_km": None}

        row_vals = self.features[idx]
        env_dict: Dict[str, float] = {}
        for j, col in enumerate(self.feature_cols):
            val = float(row_vals[j])
            if math.isfinite(val):
                env_dict[col] = val

        meta: Dict[str, Any] = {
            "source": "env_grid_vn_sea",
            "grid_lat": round_half_up(grid_lat, 5),
            "grid_lon": round_half_up(grid_lon, 5),
            "distance_km": round_half_up(dist_km, 2),
        }
        if "elev_m" in env_dict:
            meta["elev_m"] = round_half_up(env_dict["elev_m"], 1)
        if "bio6" in env_dict:
            meta["bio6_c"] = round_half_up(env_dict["bio6"], 1)
        if "bio12" in env_dict:
            meta["bio12_mm"] = round_half_up(env_dict["bio12"], 0)
        return env_dict, meta


def saxton_rawls_2006_fc_wp_scalar(
    sand_pct: float,
    clay_pct: float,
    silt_pct: float,
    soc_gkg: float,
) -> Tuple[float, float]:
    """Saxton & Rawls (2006) volumetric FC (33 kPa) & WP (1500 kPa) in %.

    Enforces physical guardrails:
      - Normalizes sand + clay + silt -> 100%
      - Clamps OM% = min(8.0, 0.1724 * soc_gkg) to avoid polynomial blowup on high-SOC Delta/peat soils.
    """
    sand = max(0.0, min(100.0, float(sand_pct)))
    clay = max(0.0, min(100.0, float(clay_pct)))
    silt = max(0.0, min(100.0, float(silt_pct)))
    total = sand + clay + silt
    if total > 1e-6:
        S = sand / total
        C = clay / total
    else:
        S, C = 0.40, 0.25
    om = max(0.0, min(8.0, 0.1724 * float(soc_gkg)))

    t1500t = (
        -0.024 * S
        + 0.487 * C
        + 0.006 * om
        + 0.005 * (S * om)
        - 0.013 * (C * om)
        + 0.068 * (S * C)
        + 0.031
    )
    t1500 = t1500t + (0.14 * t1500t - 0.02)
    wp = max(1.0, min(65.0, 100.0 * t1500))

    t33t = (
        -0.251 * S
        + 0.195 * C
        + 0.011 * om
        + 0.006 * (S * om)
        - 0.027 * (C * om)
        + 0.452 * (S * C)
        + 0.299
    )
    t33 = t33t + (1.283 * t33t * t33t - 0.374 * t33t - 0.015)
    fc = max(2.0, min(72.0, 100.0 * t33))
    if fc < wp + 1.0:
        fc = wp + 1.0
    return fc, wp


def _load_ubj_booster(path: Path) -> xgb.Booster:
    if not path.is_file():
        raise FileNotFoundError(f"Missing XGBoost UBJ model artifact: {path}")
    booster = xgb.Booster()
    booster.load_model(str(path))
    booster.set_param({"nthread": 1})
    return booster


def _row_to_matrix(
    row: Dict[str, float],
    feature_cols: List[str],
    train_medians: Dict[str, float],
) -> np.ndarray:
    arr = np.empty((1, len(feature_cols)), dtype=np.float32)
    for j, col in enumerate(feature_cols):
        val = _to_finite_float(row.get(col))
        if val is None:
            med = _to_finite_float(train_medians.get(col, 0.0))
            val = med if med is not None else 0.0
        arr[0, j] = np.float32(val)
    return arr


class SoilV2Engine:
    """Thread-safe zero-pickle production engine for Model 1 (Crop SDM) + Model 2 (Sensor Guard & SQI)."""

    _instances: Dict[Path, SoilV2Engine] = {}
    _lock: threading.Lock = threading.Lock()

    def __init__(self, v2_dir: Optional[Path] = None) -> None:
        self.v2_dir: Path = Path(v2_dir) if v2_dir is not None else DEFAULT_V2_DIR
        self.is_ready: bool = False

        # 1. Environment Grid Lookup
        self.env_grid: EnvGridLookup = EnvGridLookup(self.v2_dir / "env_grid_vn_sea.npz")

        # 2. Model 1: Crop SDM (29 .ubj boosters in zip)
        crop_dir = self.v2_dir / "crop_sdm"
        crop_meta = json.loads((crop_dir / "metadata_crop_sdm.json").read_text(encoding="utf-8"))
        self.crop_model_version: str = str(crop_meta.get("model_version", "crop-sdm-v1.2"))
        self.crop_suitability_formula: str = str(crop_meta.get("suitability_formula", "legacy_ratio"))
        self.crop_feature_cols: List[str] = list(crop_meta["feature_cols"])
        self.crop_train_medians: Dict[str, float] = {
            str(k): float(v) for k, v in crop_meta["train_medians"].items()
        }
        self.crops: List[Dict[str, Any]] = list(crop_meta["crops"])
        self.crop_ids: List[str] = [str(c["crop_id"]) for c in self.crops]
        self.crop_meta_by_id: Dict[str, Dict[str, Any]] = {str(c["crop_id"]): c for c in self.crops}
        self.crop_thresholds: Dict[str, float] = {
            str(k): float(v) for k, v in crop_meta.get("thresholds", {}).items()
        }
        merged_group_thr = dict(DEFAULT_GROUP_SUITABILITY_THRESHOLDS)
        for k, v in (crop_meta.get("group_suitability_thresholds") or {}).items():
            merged_group_thr[str(k)] = float(v)
        self.group_suitability_thresholds: Dict[str, float] = merged_group_thr

        zip_path = crop_dir / "model_crop_sdm_xgb_bundle.zip"
        if not zip_path.is_file():
            raise FileNotFoundError(f"Missing Crop SDM XGBoost bundle: {zip_path}")
        self.crop_boosters: Dict[str, Optional[xgb.Booster]] = {}
        with zipfile.ZipFile(zip_path, "r") as zf:
            available = set(zf.namelist())
            for cid in self.crop_ids:
                member = f"{cid}.ubj"
                if member in available:
                    booster = xgb.Booster()
                    booster.load_model(bytearray(zf.read(member)))
                    booster.set_param({"nthread": 1})
                    self.crop_boosters[cid] = booster
                else:
                    self.crop_boosters[cid] = None

        # 3. Model 2: Sensor Guard + Soil Quality + Pedotransfer
        soil_dir = self.v2_dir / "soil_data"
        soil_meta = json.loads((soil_dir / "metadata_soil_model.json").read_text(encoding="utf-8"))
        self.soil_model_version: str = str(soil_meta.get("model_version", "soil-guard-sqi-v1.1"))
        sg_meta = soil_meta.get("sensor_guard", {})
        sq_meta = soil_meta.get("soil_quality", {})
        artifacts = soil_meta.get("artifacts", {})

        self.sensor_guard_classes: Tuple[str, ...] = tuple(
            str(c) for c in sg_meta.get("classes", SENSOR_GUARD_CLASSES)
        )
        self.sensor_guard_feature_cols: List[str] = list(
            sg_meta.get("feature_cols", BATCH_FEATURE_COLS)
        )
        self.sensor_guard_train_medians: Dict[str, float] = {
            str(k): float(v) for k, v in sg_meta.get("train_medians", {}).items()
        }
        self.sensor_guard_booster: xgb.Booster = _load_ubj_booster(
            soil_dir / str(artifacts.get("sensor_guard_xgb", "model_sensor_guard_xgb.ubj"))
        )

        self.pedotransfer_mode: str = str(sq_meta.get("pedotransfer_mode", "direct_7f"))
        self.pedotransfer_feature_cols: List[str] = list(sq_meta["pedotransfer_feature_cols"])
        self.pedotransfer_fc_train_medians: Dict[str, float] = {
            str(k): float(v) for k, v in sq_meta["pedotransfer_fc_train_medians"].items()
        }
        self.pedotransfer_wp_train_medians: Dict[str, float] = {
            str(k): float(v) for k, v in sq_meta["pedotransfer_wp_train_medians"].items()
        }
        self.pedotransfer_fc_booster: xgb.Booster = _load_ubj_booster(
            soil_dir / str(artifacts.get("pedotransfer_fc_xgb", "model_pedotransfer_fc_xgb.ubj"))
        )
        self.pedotransfer_wp_booster: xgb.Booster = _load_ubj_booster(
            soil_dir / str(artifacts.get("pedotransfer_wp_xgb", "model_pedotransfer_wp_xgb.ubj"))
        )

        self.sqi_field_feature_cols: List[str] = list(sq_meta["sqi_field_feature_cols"])
        self.sqi_field_train_medians: Dict[str, float] = {
            str(k): float(v) for k, v in sq_meta["sqi_field_train_medians"].items()
        }
        self.sqi_field_booster: xgb.Booster = _load_ubj_booster(
            soil_dir / str(artifacts.get("sqi_field_xgb", "model_sqi_field_xgb.ubj"))
        )

        self.sqi_model: Dict[str, Any] = dict(sq_meta["sqi_model"])
        self.pedotransfer_by_texture: Dict[str, Dict[str, Any]] = dict(
            sq_meta.get("pedotransfer_by_texture", {})
        )
        raw_cutoffs = sq_meta.get("sqi_tier_cutoffs", [33.33, 66.67])
        c0, c1 = float(raw_cutoffs[0]), float(raw_cutoffs[1])
        self.sqi_tier_cutoffs: Tuple[float, float] = (min(c0, c1), max(c0, c1))

        # Cold-start warm-up under cls._lock so XGBoost C++ LearnerImpl::Configure()
        # completes deterministically before concurrent FastAPI sync-threadpool requests.
        self._warmup_boosters()
        self.xgboost_version: str = str(getattr(xgb, "__version__", "unknown"))
        self.runtime_verified: bool = False
        self._verify_runtime_compatibility()
        self.runtime_verified = True

        self.is_ready = True
        logger.info(
            "Loaded zero-pickle SoilV2Engine (%s, %s, xgboost=%s, %d crops, %d env grid cells)",
            self.soil_model_version,
            self.crop_model_version,
            self.xgboost_version,
            len(self.crop_ids),
            self.env_grid.n_cells,
        )

    def _verify_runtime_compatibility(self) -> None:
        """Fail-fast if XGBoost runtime < 3.0 or serialized .ubj base_score silently drifts."""
        ver_str = self.xgboost_version
        major_match = re.match(r"^(\d+)", ver_str)
        major = int(major_match.group(1)) if major_match else 0
        if major < 3:
            raise RuntimeError(
                f"Incompatible xgboost runtime {ver_str}: production .ubj models were trained with "
                "XGBoost 3.x (vector base_score format) and silently degrade on 2.x. "
                "Upgrade via: pip install --upgrade 'xgboost>=3.0.0,<4.0.0'"
            )
        probe = self.predict_soil_quality(
            moisture=30.0,
            temperature=30.0,
            ec_us=488.0,
            ph=6.1,
            lat=10.88,
            lon=106.751,
        )
        fc_v = float(probe.get("fc_vol_pct", 0.0))
        sqi_v = float(probe.get("sqi_score", 0.0))
        if not (25.0 <= fc_v <= 45.0) or sqi_v < 70.0:
            raise RuntimeError(
                f"SoilV2Engine startup sanity check failed (xgboost={ver_str}): "
                f"expected clay_loam probe FC in [25, 45]% and SQI >= 70, got FC={fc_v:.2f}%, SQI={sqi_v:.2f}. "
                "Verify xgboost version and model artifacts."
            )

    def _warmup_boosters(self) -> None:
        """Run 1-row warm-up predictions on all loaded boosters while holding singleton lock."""
        sg_x = np.zeros((1, len(self.sensor_guard_feature_cols)), dtype=np.float32)
        self.sensor_guard_booster.inplace_predict(sg_x)

        pt_ncols = len(self.pedotransfer_feature_cols) + (
            1 if self.pedotransfer_mode == "sr06_prior_monotonic_8f" else 0
        )
        pt_x = np.zeros((1, pt_ncols), dtype=np.float32)
        self.pedotransfer_fc_booster.inplace_predict(pt_x)
        self.pedotransfer_wp_booster.inplace_predict(pt_x)

        sqi_x = np.zeros((1, len(self.sqi_field_feature_cols)), dtype=np.float32)
        self.sqi_field_booster.inplace_predict(sqi_x)
        sqi_dmat = xgb.DMatrix(sqi_x, feature_names=self.sqi_field_feature_cols, nthread=1)
        self.sqi_field_booster.predict(sqi_dmat, pred_contribs=True)

        crop_x = np.zeros((1, len(self.crop_feature_cols)), dtype=np.float32)
        for booster in self.crop_boosters.values():
            if booster is not None:
                booster.inplace_predict(crop_x)

    @classmethod
    def get_instance(cls, v2_dir: Optional[Path] = None) -> SoilV2Engine:
        resolved = (Path(v2_dir) if v2_dir is not None else DEFAULT_V2_DIR).resolve()
        inst = cls._instances.get(resolved)
        if inst is None:
            with cls._lock:
                inst = cls._instances.get(resolved)
                if inst is None:
                    inst = cls(resolved)
                    cls._instances[resolved] = inst
        return inst

    def run_sensor_guard(self, raw_samples: List[Dict[str, float]]) -> Dict[str, Any]:
        """Run Model 2A (4-class batch Sensor Guard) on 1..N raw sensor samples."""
        feat_row = extract_batch_features(raw_samples)
        X_arr = _row_to_matrix(
            feat_row,
            self.sensor_guard_feature_cols,
            self.sensor_guard_train_medians,
        )
        n_classes = len(self.sensor_guard_classes)
        raw_pred = np.asarray(
            self.sensor_guard_booster.inplace_predict(X_arr),
            dtype=np.float32,
        ).reshape(1, n_classes)[0]

        probs = np.where(np.isfinite(raw_pred), raw_pred, np.float32(0.0))
        probs = np.clip(probs, np.float32(0.0), None)
        total = float(probs.sum())
        if total > 1e-12:
            probs = probs / np.float32(total)
        else:
            probs = np.full(n_classes, np.float32(1.0 / n_classes), dtype=np.float32)

        probabilities = {
            cls: round(float(probs[i]), 6) for i, cls in enumerate(self.sensor_guard_classes)
        }
        best_idx = int(np.argmax(probs))
        status = str(self.sensor_guard_classes[best_idx])
        confidence = round(float(probs[best_idx]), 6)
        window_size = max(1, int(round(float(feat_row["window_size"]))))

        return {
            "status": status,
            "is_valid_soil": bool(status == "VALID_SOIL"),
            "confidence": confidence,
            "probabilities": probabilities,
            "window_size": window_size,
            "is_single_sample_fallback": bool(window_size == 1),
            "batch_medians": {
                "moisture_med": round(float(feat_row["moisture_med"]), 4),
                "temp_med": round(float(feat_row["temp_med"]), 4),
                "ec_med": round(float(feat_row["ec_med"]), 4),
                "ph_med": round(float(feat_row["ph_med"]), 4),
            },
            "model_version": self.soil_model_version,
        }

    def predict_soil_quality(
        self,
        moisture: float,
        temperature: float,
        ec_us: float,
        ph: float,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        soil_texture_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Run Model 2B (SoilGrids fusion + optional field texture override + Pedotransfer FC/WP + SMAF SQI + TreeSHAP)."""
        env_vals, env_meta_raw = self.env_grid.lookup(lat, lon)
        env_meta = dict(env_meta_raw)

        row: Dict[str, float] = {}
        for k, v in env_vals.items():
            row[k] = v
            canonical = _SOILGRIDS_ALIAS_MAP.get(k)
            if canonical is not None:
                row[canonical] = v

        resolved_preset = resolve_soil_texture_preset(soil_texture_override)
        if resolved_preset is not None:
            preset_id, preset = resolved_preset
            row["sand_pct"] = float(preset["sand_pct"])
            row["clay_pct"] = float(preset["clay_pct"])
            row["silt_pct"] = float(preset["silt_pct"])
            row["bdod_gcm3"] = float(preset["bdod_gcm3"])
            cur_soc = _to_finite_float(row.get("soc_gkg"))
            soc_cap = _to_finite_float(preset.get("soc_max_gkg"))
            if cur_soc is not None and soc_cap is not None:
                row["soc_gkg"] = min(cur_soc, soc_cap)
            elif preset.get("soc_gkg") is not None:
                row["soc_gkg"] = float(preset["soc_gkg"])
            cur_cec = _to_finite_float(row.get("cec_cmolkg"))
            cec_cap = _to_finite_float(preset.get("cec_max_cmolkg"))
            if cur_cec is not None and cec_cap is not None:
                row["cec_cmolkg"] = min(cur_cec, cec_cap)
            elif preset.get("cec_cmolkg") is not None:
                row["cec_cmolkg"] = float(preset["cec_cmolkg"])
            env_meta["texture_source"] = "field_override"
            env_meta["soil_texture_override"] = preset_id

        # Live ESP32 overrides (pH and EC converted uS/cm -> dS/m)
        row["ph_h2o"] = float(ph)
        row["ec_dsm"] = float(ec_us) / 1000.0
        row["moisture_pct"] = float(moisture)

        usda_texture = classify_usda_texture(
            row.get("clay_pct", float("nan")),
            row.get("sand_pct", float("nan")),
            row.get("silt_pct", float("nan")),
        )
        usda_texture_vi = USDA_TEXTURE_VI.get(usda_texture, USDA_TEXTURE_VI["unknown"])

        X_fc_base = _row_to_matrix(row, self.pedotransfer_feature_cols, self.pedotransfer_fc_train_medians)
        X_wp_base = _row_to_matrix(row, self.pedotransfer_feature_cols, self.pedotransfer_wp_train_medians)
        if self.pedotransfer_mode == "sr06_prior_monotonic_8f":
            sr_fc, _ = saxton_rawls_2006_fc_wp_scalar(
                float(X_fc_base[0, 1]), float(X_fc_base[0, 0]), float(X_fc_base[0, 2]), float(X_fc_base[0, 3])
            )
            _, sr_wp = saxton_rawls_2006_fc_wp_scalar(
                float(X_wp_base[0, 1]), float(X_wp_base[0, 0]), float(X_wp_base[0, 2]), float(X_wp_base[0, 3])
            )
            X_fc = np.concatenate([X_fc_base, np.array([[sr_fc]], dtype=np.float32)], axis=1)
            X_wp = np.concatenate([X_wp_base, np.array([[sr_wp]], dtype=np.float32)], axis=1)
        else:
            X_fc = X_fc_base
            X_wp = X_wp_base

        fc_raw = float(np.asarray(self.pedotransfer_fc_booster.inplace_predict(X_fc)).ravel()[0])
        wp_raw = float(np.asarray(self.pedotransfer_wp_booster.inplace_predict(X_wp)).ravel()[0])

        wp_val = float(np.clip(wp_raw if math.isfinite(wp_raw) else 15.0, 1.0, 74.0))
        fc_val = float(np.clip(fc_raw if math.isfinite(fc_raw) else 30.0, 1.0, 75.0))
        if fc_val < wp_val + 1.0:
            if wp_val + 1.0 <= 75.0:
                fc_val = wp_val + 1.0
            else:
                fc_val = 75.0
                wp_val = 74.0

        awc_val = float(fc_val - wp_val)
        madp_val = float(wp_val + 0.5 * awc_val)

        moisture_f = _to_finite_float(moisture)
        if moisture_f is None:
            moisture_status = "UNKNOWN"
            moisture_status_vi = "Không xác định"
        elif moisture_f < wp_val:
            moisture_status = "DROUGHT_STRESS"
            moisture_status_vi = MOISTURE_STATUS_VI[moisture_status]
        elif moisture_f < madp_val:
            moisture_status = "WATER_DEFICIT"
            moisture_status_vi = MOISTURE_STATUS_VI[moisture_status]
        elif moisture_f <= fc_val:
            moisture_status = "OPTIMAL"
            moisture_status_vi = MOISTURE_STATUS_VI[moisture_status]
        else:
            moisture_status = "EXCESS_WET"
            moisture_status_vi = MOISTURE_STATUS_VI[moisture_status]

        X_field = _row_to_matrix(row, self.sqi_field_feature_cols, self.sqi_field_train_medians)
        sqi_field_raw = float(np.asarray(self.sqi_field_booster.inplace_predict(X_field)).ravel()[0])
        sqi_method = str(self.sqi_model.get("method", ""))
        if sqi_method == "smaf_nonlinear_xgb_v2":
            sqi_field_pred = float(
                np.clip(sqi_field_raw if math.isfinite(sqi_field_raw) else 50.0, 0.0, 100.0)
            )
            sqi_score = sqi_field_pred
        else:
            row_for_sqi = dict(row)
            row_for_sqi["fc_vol_pct"] = fc_val
            row_for_sqi["wp_vol_pct"] = wp_val
            sqi_score = transform_data_driven_sqi_row(row_for_sqi, self.sqi_model)
            sqi_field_pred = float(
                np.clip(sqi_field_raw if math.isfinite(sqi_field_raw) else sqi_score, 0.0, 100.0)
            )

        low_hi, mod_hi = self.sqi_tier_cutoffs
        sqi_tier = classify_sqi_tier(sqi_score, low_cutoff=low_hi, high_cutoff=mod_hi)["sqi_tier"]

        # Native XGBoost TreeSHAP attributions (no `shap` library dependency required)
        shap_attributions: List[Dict[str, Any]] = []
        try:
            dmat = xgb.DMatrix(X_field, feature_names=self.sqi_field_feature_cols, nthread=1)
            contribs = np.asarray(
                self.sqi_field_booster.predict(dmat, pred_contribs=True),
                dtype=np.float64,
            )[0, :-1]  # drop bias term at last index
            order = np.argsort(np.abs(contribs))[::-1]
            for idx in order:
                feat = self.sqi_field_feature_cols[int(idx)]
                val = float(contribs[int(idx)])
                if not math.isfinite(val):
                    continue
                shap_attributions.append(
                    {
                        "feature": feat,
                        "name_vi": SQI_FEATURE_NAMES_VI.get(feat, feat),
                        "shap_value": round(val, 4),
                        "direction": (
                            "Tích cực (nâng chỉ số SQI)"
                            if val >= 0.0
                            else "Tiêu cực (kéo giảm chỉ số SQI)"
                        ),
                        "impact_weight": round(abs(val), 4),
                    }
                )
        except Exception as exc:
            logger.debug("XGBoost native pred_contribs failed: %s", exc)

        bdod_val = _to_finite_float(row.get("bdod_gcm3"))
        soc_val = _to_finite_float(row.get("soc_gkg"))
        cec_val = _to_finite_float(row.get("cec_cmolkg"))

        return {
            "usda_texture": usda_texture,
            "usda_texture_vi": usda_texture_vi,
            "fc_vol_pct": round_half_up(fc_val, 2),
            "wp_vol_pct": round_half_up(wp_val, 2),
            "awc_vol_pct": round_half_up(awc_val, 2),
            "madp_vol_pct": round_half_up(madp_val, 2),
            "moisture_status": moisture_status,
            "moisture_status_vi": moisture_status_vi,
            "sqi_score": round_half_up(sqi_score, 2),
            "sqi_field_pred": round_half_up(sqi_field_pred, 2),
            "sqi_tier": sqi_tier,
            "bdod_gcm3": round_half_up(bdod_val, 3) if bdod_val is not None else round_half_up(self.sqi_field_train_medians["bdod_gcm3"], 3),
            "soc_gkg": round_half_up(soc_val, 2) if soc_val is not None else round_half_up(self.sqi_field_train_medians["soc_gkg"], 2),
            "cec_cmolkg": round_half_up(cec_val, 2) if cec_val is not None else round_half_up(self.sqi_field_train_medians["cec_cmolkg"], 2),
            "env_context": env_meta,
            "shap_attributions": shap_attributions,
            "model_version": self.soil_model_version,
        }

    def _score_all_crops(
        self,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        ph_override: Optional[float] = None,
    ) -> List[Dict[str, Any]]:
        """Score all 29 Model 1 crops and sort by threshold-calibrated suitability margin."""
        env_vals, _ = self.env_grid.lookup(lat, lon)
        row = dict(env_vals)
        ph_val = _to_finite_float(ph_override)
        if ph_val is not None:
            row["soil_ph"] = ph_val

        X_arr = _row_to_matrix(row, self.crop_feature_cols, self.crop_train_medians)

        scored: List[Tuple[int, float, float, float, str, Dict[str, Any]]] = []
        for cid in self.crop_ids:
            meta = self.crop_meta_by_id[cid]
            booster = self.crop_boosters.get(cid)
            if booster is None:
                prob = float(meta.get("fallback_prob", 0.0))
            else:
                raw_pred = float(np.asarray(booster.inplace_predict(X_arr), dtype=np.float32).ravel()[0])
                prob = float(np.clip(raw_pred if math.isfinite(raw_pred) else 0.0, 0.0, 1.0))

            prior = float(meta.get("train_prior", meta.get("fallback_prob", 0.0)))
            if self.crop_suitability_formula == "exact_bayes_clamped":
                p_c = max(1e-4, min(0.999, prob))
                pi_c = max(0.01, min(0.95, prior))
                num = p_c * (1.0 - pi_c)
                denom = num + (1.0 - p_c) * pi_c
                suitability = (num / denom) if denom > 0.0 else 0.0
            else:
                denom = prob + prior
                suitability = (prob / denom) if denom > 0.0 else 0.0
            lift = prob / max(prior, 1e-4)

            risk_tier = get_crop_risk_tier(cid)
            suitability_threshold = float(
                self.group_suitability_thresholds.get(
                    risk_tier,
                    DEFAULT_GROUP_SUITABILITY_THRESHOLDS["staple_mid_cycle"],
                )
            )
            if suitability >= min(0.95, suitability_threshold + 0.10):
                recommendation_tier = "HIGH_SUITABILITY"
            elif suitability >= suitability_threshold:
                recommendation_tier = "MODERATE_SUITABILITY"
            else:
                recommendation_tier = "LOW_SUITABILITY"
            recommended = bool(suitability >= suitability_threshold)
            name_vi = str(meta.get("name_vi", cid))
            label_source = str(meta.get("label_source") or meta.get("label_strategy", "unknown"))
            margin = suitability - suitability_threshold

            item = {
                # Backwards-compatible v1.0 keys (Flutter/Web)
                "crop_en": cid,
                "crop_vi": name_vi,
                "probability": round_half_up(prob, 6),
                "confidence_percent": round_half_up(suitability * 100.0, 1),
                # Rich Crop SDM v1.2 keys
                "crop_id": cid,
                "group": str(meta.get("group", "unknown")),
                "suitability_score": round_half_up(suitability, 6),
                "ecological_raw_score": round_half_up(suitability, 6),
                "ecological_lift": round_half_up(lift, 4),
                "prior": round_half_up(prior, 6),
                "risk_tier": risk_tier,
                "suitability_threshold": round_half_up(suitability_threshold, 4),
                "suitability_margin": round_half_up(margin, 4),
                "recommended": recommended,
                "recommendation_tier": recommendation_tier,
                "label_source": label_source,
            }
            scored.append((suitability, lift, prob, cid, item))

        # Sắp xếp giảm dần trực tiếp theo suitability_score (confidence_percent) để #1 >= #2 >= #3 đơn điệu
        scored.sort(key=lambda t: (-t[0], -t[1], -t[2], t[3]))
        return [entry[4] for entry in scored]

    def recommend_crops(
        self,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        ph_override: Optional[float] = None,
        top_k: int = 5,
    ) -> List[Dict[str, Any]]:
        """Run Model 1 (`crop-sdm-v1.2`) across all 29 crops and return top-K suitability rankings."""
        all_scored = self._score_all_crops(lat=lat, lon=lon, ph_override=ph_override)
        limit = max(0, min(int(top_k), len(all_scored)))
        return [
            {**item, "rank": rank_idx}
            for rank_idx, item in enumerate(all_scored[:limit], start=1)
        ]

    def recommend_crops_grouped(
        self,
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        ph_override: Optional[float] = None,
        top_k_per_group: int = 3,
    ) -> Dict[str, List[Dict[str, Any]]]:
        """Tách gợi ý thành 2 nhóm thực tế: Top K Cây dài ngày/Chủ lực và Top K Cây ngắn–trung ngày/Luân canh."""
        all_scored = self._score_all_crops(lat=lat, lon=lon, ph_override=ph_override)
        perennial = [c for c in all_scored if c["risk_tier"] == "perennial_high_capex"]
        short_mid = [c for c in all_scored if c["risk_tier"] != "perennial_high_capex"]
        k = max(1, int(top_k_per_group))
        return {
            "perennial_strategic": [
                {**item, "rank": idx} for idx, item in enumerate(perennial[:k], start=1)
            ],
            "short_mid_rotation": [
                {**item, "rank": idx} for idx, item in enumerate(short_mid[:k], start=1)
            ],
        }

    def list_supported_crops(self) -> List[Dict[str, Any]]:
        """Trả về danh mục 29 cây trồng chuẩn mà Model 1 (Crop SDM v1.2) hỗ trợ."""
        items: List[Dict[str, Any]] = []
        for cid in self.crop_ids:
            meta = self.crop_meta_by_id[cid]
            risk_tier = get_crop_risk_tier(cid)
            items.append(
                {
                    "crop_id": cid,
                    "name_vi": str(meta.get("name_vi", cid)),
                    "group": str(meta.get("group", "unknown")),
                    "risk_tier": risk_tier,
                    "is_perennial": risk_tier == "perennial_high_capex",
                }
            )
        return items

    def evaluate_target_crop(
        self,
        crop_id: Optional[str],
        lat: Optional[float] = None,
        lon: Optional[float] = None,
        ph_override: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """Đánh giá mức độ phù hợp của vùng đất hiện tại cho đúng 1 loại cây đang trồng."""
        if not crop_id:
            return None
        cid = str(crop_id).strip()
        if cid not in self.crop_meta_by_id:
            return None

        env_vals, _ = self.env_grid.lookup(lat, lon)
        row = dict(env_vals)
        ph_val = _to_finite_float(ph_override)
        if ph_val is not None:
            row["soil_ph"] = ph_val

        X_arr = _row_to_matrix(row, self.crop_feature_cols, self.crop_train_medians)
        meta = self.crop_meta_by_id[cid]
        booster = self.crop_boosters.get(cid)
        if booster is None:
            prob = float(meta.get("fallback_prob", 0.0))
        else:
            raw_pred = float(
                np.asarray(booster.inplace_predict(X_arr), dtype=np.float32).ravel()[0]
            )
            prob = float(np.clip(raw_pred if math.isfinite(raw_pred) else 0.0, 0.0, 1.0))

        prior = float(meta.get("train_prior", meta.get("fallback_prob", 0.0)))
        denom = prob + prior
        suitability = (prob / denom) if denom > 0.0 else 0.0
        lift = prob / max(prior, 1e-4)

        risk_tier = get_crop_risk_tier(cid)
        suitability_threshold = float(
            self.group_suitability_thresholds.get(
                risk_tier,
                DEFAULT_GROUP_SUITABILITY_THRESHOLDS["staple_mid_cycle"],
            )
        )
        if suitability >= min(0.95, suitability_threshold + 0.10):
            recommendation_tier = "HIGH_SUITABILITY"
            tier_label_vi = "Phù hợp rất tốt"
        elif suitability >= suitability_threshold:
            recommendation_tier = "MODERATE_SUITABILITY"
            tier_label_vi = "Phù hợp mức khá"
        else:
            recommendation_tier = "LOW_SUITABILITY"
            tier_label_vi = "Cần cải tạo đất thêm"

        name_vi = str(meta.get("name_vi", cid))
        pct = round_half_up(suitability * 100.0, 1)
        if recommendation_tier == "HIGH_SUITABILITY":
            advisory_vi = (
                f"Điều kiện thổ nhưỡng hiện tại rất thuận lợi cho cây {name_vi} ({pct}%). "
                "Duy trì độ ẩm và chế độ bón phân cân đối."
            )
        elif recommendation_tier == "MODERATE_SUITABILITY":
            advisory_vi = (
                f"Đất hiện tại đạt mức khá cho cây {name_vi} ({pct}%). "
                "Theo dõi thêm độ chua pH, độ ẩm và bổ sung hữu cơ định kỳ."
            )
        else:
            advisory_vi = (
                f"Mức phù hợp hiện tại cho cây {name_vi} còn thấp ({pct}%). "
                "Ưu tiên xử lý pH, độ mặn/ẩm theo phác đồ bên dưới trước khi bón phân đậm đặc."
            )

        return {
            "crop_id": cid,
            "crop_vi": name_vi,
            "group": str(meta.get("group", "unknown")),
            "probability": round_half_up(prob, 6),
            "suitability_score": round_half_up(suitability, 6),
            "ecological_raw_score": round_half_up(suitability, 6),
            "confidence_percent": pct,
            "ecological_lift": round_half_up(lift, 4),
            "risk_tier": risk_tier,
            "suitability_threshold": round_half_up(suitability_threshold, 4),
            "recommended": bool(suitability >= suitability_threshold),
            "recommendation_tier": recommendation_tier,
            "tier_label_vi": tier_label_vi,
            "advisory_vi": advisory_vi,
        }
