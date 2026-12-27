"""
Tầng 3: Crop-Stage Agronomy Engine (Phân tích Thổ nhưỡng theo Cây trồng × Giai đoạn Sinh trưởng).

Kết hợp trực tiếp đầu ra thủy lý nền đất từ Model 2B (FC, WP, AWC, kết cấu USDA)
với 7 chỉ số thực đo ESP32 và bối cảnh vụ mùa (crop_id × growth_stage) để:
- Quy đổi độ ẩm tuyệt đối (%) sang % nước hữu hiệu (PAW%) trên nền đất thực tế của lô vườn
- Đánh giá chi tiết 5 hạng mục theo đúng giai đoạn (Độ ẩm PAW, pH, EC, Nhiệt độ rễ, Xu hướng N-P-K)
- Sinh cảnh báo chuyên biệt theo giai đoạn (vd: dư Đạm + ẩm cao lúc phân hóa mầm hoa)
- Gợi ý chuyển giai đoạn nhẹ theo số ngày trồng (planted_at), không tự ghi đè lựa chọn của nông dân
"""

from __future__ import annotations

import json
import math
import re
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.modules.soil_ai.v2_engine import round_half_up

CANONICAL_GROWTH_STAGES: Tuple[str, ...] = (
    "fallow_prep",
    "seedling",
    "vegetative",
    "flowering",
    "fruiting",
    "pre_harvest",
    "post_harvest",
)

# Tuổi kinh doanh tối thiểu (năm) cho nhóm cây lâu năm (perennial_high_capex)
MIN_BEARING_YEARS_PERENNIAL: Dict[str, int] = {
    "durian": 4,
    "coconut": 5,
    "rubber": 5,
    "cinnamon": 5,
    "coffee_robusta": 3,
    "coffee_arabica": 3,
    "pepper": 3,
    "orange": 3,
    "grapefruitetc": 3,
    "mango": 3,
    "avocado": 3,
    "tea": 3,
    "cashew": 3,
}

# Ngưỡng trần độc tính phân bón (mg/kg) cho mẫu NPK phòng Lab trên mọi giai đoạn
LAB_NPK_TOXIC_THRESHOLDS: Dict[str, float] = {
    "n": 300.0,
    "p": 200.0,
    "k": 400.0,
}

DEFAULT_PROFILES_PATH = Path(__file__).resolve().parent / "crop_stage_profiles.json"

_STAGE_STATUS_LABELS_VI: Dict[str, str] = {
    "OPTIMAL": "Đạt chuẩn giai đoạn",
    "ATTENTION": "Cần điều chỉnh nhẹ",
    "RISK": "Rủi ro cho giai đoạn hiện tại",
}

_PARAM_STATUS_LABELS_VI: Dict[str, str] = {
    "OPTIMAL": "Tối ưu",
    "WARNING": "Cần lưu ý",
    "RISK": "Nguy cơ cao",
    "INFO": "Định hướng",
    "UNKNOWN": "Chưa đủ dữ liệu",
}

DEFAULT_CROP_TRAITS: Dict[str, Any] = {
    "water_regime": "upland_well_drained",
    "harvest_organ": "sweet_fruit",
    "ph_group": "neutral_slight_acid",
    "plant_form": "woody_perennial",
    "waterlogging_sensitive": False,
    "cold_sensitive": False,
    "upland_hill_crop": False,
}

_FAILED_METRIC_LABELS_VI: Dict[str, str] = {
    "moisture_paw": "độ ẩm đất",
    "ph": "độ chua pH",
    "ec": "độ mặn / EC",
    "temperature": "nhiệt độ tầng rễ",
    "npk_balance": "dinh dưỡng N-P-K",
}


_KB_PLACEHOLDER_RE = re.compile(r"\{(\w+)(?::\.(\d+)f)?\}")


def format_kb_template(template: Optional[str], variables: Dict[str, Any]) -> str:
    """Render KB template with half-up rounding for float placeholders (1:1 parity with JS)."""
    if not template:
        return ""

    def _repl(match: re.Match[str]) -> str:
        key = match.group(1)
        dec_str = match.group(2)
        val = variables.get(key)
        if dec_str is not None:
            dec = int(dec_str)
            num = round_half_up(float(val), dec)
            if num == 0.0:
                num = 0.0
            return f"{num:.{dec}f}"
        return "" if val is None else str(val)

    return _KB_PLACEHOLDER_RE.sub(_repl, str(template))


def _kb_matches(item: Dict[str, Any], context: Dict[str, Any]) -> bool:
    reqs = item.get("requires") or {}
    for k, allowed in reqs.items():
        if context.get(k) not in allowed:
            return False
    forb = item.get("forbidden") or {}
    for k, blocked in forb.items():
        if context.get(k) in blocked:
            return False
    return True


def _to_finite(val: Any) -> Optional[float]:
    if val is None:
        return None
    try:
        num = float(val)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def normalize_growth_stage(stage: Optional[str]) -> Optional[str]:
    if stage is None:
        return None
    cleaned = str(stage).strip().lower()
    if not cleaned:
        return None
    return cleaned if cleaned in CANONICAL_GROWTH_STAGES else None


class StageAgronomyAnalyzer:
    """Thread-safe deterministic Layer-3 agronomy engine backed by crop_stage_profiles.json."""

    _instance: Optional[StageAgronomyAnalyzer] = None
    _lock: threading.Lock = threading.Lock()

    def __init__(self, profiles_path: Optional[Path] = None) -> None:
        path = Path(profiles_path) if profiles_path is not None else DEFAULT_PROFILES_PATH
        raw = json.loads(path.read_text(encoding="utf-8"))
        self.version: str = str(raw.get("version", "stage-agronomy-v1.0"))
        self.npk_disclaimer_vi: str = str(raw.get("npk_disclaimer_vi", ""))
        self.stages: List[Dict[str, Any]] = list(raw["stages"])
        self.stage_meta_by_id: Dict[str, Dict[str, Any]] = {
            str(s["stage"]): s for s in self.stages
        }
        self.group_defaults: Dict[str, Dict[str, Any]] = dict(raw["group_defaults"])
        self.crop_overrides: Dict[str, Dict[str, Any]] = dict(raw["crop_overrides"])
        self.interventions: Dict[str, Dict[str, Any]] = dict(raw.get("interventions") or {})
        self.advisory_templates: List[Dict[str, Any]] = list(raw.get("advisory_templates") or [])
        self.vn_soil_subregions: List[Dict[str, Any]] = list(raw.get("vn_soil_subregions") or [])

    def resolve_vn_soil_subregion(
        self,
        *,
        lat: Optional[float],
        lon: Optional[float],
        elev_m: Optional[float],
        ph: float,
        ec: float,
    ) -> Optional[Dict[str, Any]]:
        """Tra cứu tiểu vùng thổ nhưỡng Việt Nam tất định (0 API call) từ `vn_soil_subregions`."""
        lat_f = _to_finite(lat)
        lon_f = _to_finite(lon)
        if lat_f is None or lon_f is None:
            return None
        elev_f = _to_finite(elev_m)
        for reg in self.vn_soil_subregions:
            if not (float(reg["lat_min"]) <= lat_f <= float(reg["lat_max"])):
                continue
            if not (float(reg["lon_min"]) <= lon_f <= float(reg["lon_max"])):
                continue
            if reg.get("elev_min") is not None:
                if elev_f is None or elev_f < float(reg["elev_min"]):
                    continue
            if reg.get("elev_max") is not None:
                if elev_f is None or elev_f > float(reg["elev_max"]):
                    continue
            if reg.get("ph_max") is not None and ph > float(reg["ph_max"]):
                continue
            if reg.get("ec_min") is not None and ec < float(reg["ec_min"]):
                continue
            return reg
        return None

    def resolve_crop_traits(self, crop_id: Optional[str]) -> Dict[str, Any]:
        """Trả hồ sơ 4 trục đặc tính cây trồng (+ cờ sinh lý địa hình/lạnh) cho 1 crop_id."""
        cid = str(crop_id).strip() if crop_id else ""
        crop_cfg = self.crop_overrides.get(cid, {})
        raw_traits = crop_cfg.get("traits") or {}
        return {**DEFAULT_CROP_TRAITS, **raw_traits}

    def select_intervention(self, intent: str, context: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """Chọn biện pháp can thiệp thỏa mãn 100% điều kiện `requires` và không vi phạm `forbidden` theo (diagnostic_facts, crop_traits, context)."""
        for key, item in self.interventions.items():
            if item.get("intent") != intent:
                continue
            if not _kb_matches(item, context):
                continue
            return {"id": key, **item}
        return None

    def render_intervention(
        self,
        intent: str,
        context: Dict[str, Any],
        variables: Dict[str, Any],
        *,
        severity: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Tra cứu và render một bước hành động từ bảng Structured KB `interventions` (< 0.1 ms)."""
        iv = self.select_intervention(intent, context)
        if iv is None:
            return None
        t_key = f"title_{severity}_vi" if severity else "title_vi"
        d_key = f"detail_{severity}_vi" if severity else "detail_vi"
        return {
            "id": iv["id"],
            "category": iv.get("category", "stage_care"),
            "priority": iv.get("priority", "THEO_DOI"),
            "priority_vi": iv.get("priority_vi", "Theo dõi"),
            "title": format_kb_template(iv.get(t_key), variables),
            "detail": format_kb_template(iv.get(d_key), variables),
        }

    def select_advisory_template(
        self,
        context: Dict[str, Any],
        intent: str = "target_crop_advisory",
    ) -> Optional[Dict[str, Any]]:
        """Chọn template lời khuyên cây đang trồng từ bảng `advisory_templates` theo (risk_level, recommendation_tier, diagnostic_facts)."""
        for item in self.advisory_templates:
            if item.get("intent") != intent:
                continue
            if not _kb_matches(item, context):
                continue
            return item
        return None

    def render_advisory(
        self,
        context: Dict[str, Any],
        variables: Dict[str, Any],
        intent: str = "target_crop_advisory",
    ) -> str:
        """Render lời khuyên cây đang trồng tất định từ `advisory_templates`."""
        tpl = self.select_advisory_template(context, intent=intent)
        if tpl is None:
            return ""
        return format_kb_template(tpl.get("template_vi"), variables)

    @classmethod
    def get_instance(cls) -> StageAgronomyAnalyzer:
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = cls()
        return cls._instance

    def list_stages(self, crop_id: Optional[str] = None) -> List[Dict[str, Any]]:
        """Trả danh mục 7 giai đoạn chuẩn (kèm cửa sổ ngày tham khảo nếu có crop_id)."""
        windows_by_stage: Dict[str, Dict[str, int]] = {}
        crop_key = str(crop_id).strip() if crop_id else ""
        if crop_key and crop_key in self.crop_overrides:
            for w in self.crop_overrides[crop_key].get("stage_day_windows", []):
                windows_by_stage[str(w["stage"])] = {
                    "min_day": int(w["min_day"]),
                    "max_day": int(w["max_day"]),
                }

        items: List[Dict[str, Any]] = []
        for s in self.stages:
            sid = str(s["stage"])
            entry = {
                "stage": sid,
                "order": int(s["order"]),
                "label_vi": str(s["label_vi"]),
                "short_label_vi": str(s["short_label_vi"]),
                "description_vi": str(s["description_vi"]),
                "icon": str(s.get("icon", "leaf")),
            }
            if sid in windows_by_stage:
                entry["day_window"] = windows_by_stage[sid]
            items.append(entry)
        return items

    def get_stage_meta(self, stage: str) -> Dict[str, Any]:
        return self.stage_meta_by_id.get(
            stage,
            {
                "stage": stage,
                "order": 0,
                "label_vi": stage,
                "short_label_vi": stage,
                "description_vi": "",
                "icon": "leaf",
            },
        )

    def resolve_stage_profile(self, crop_id: Optional[str], growth_stage: str) -> Dict[str, Any]:
        """Hợp nhất group_default + crop_override + stage_override cho 1 cặp (crop_id, growth_stage)."""
        cid = str(crop_id).strip() if crop_id else ""
        crop_cfg = self.crop_overrides.get(cid, {})
        group_name = str(crop_cfg.get("group_default", "perennial_fruit_tree"))
        group_cfg = self.group_defaults.get(group_name, self.group_defaults["perennial_fruit_tree"])
        stage_base = dict(group_cfg["stages"].get(growth_stage, group_cfg["stages"]["vegetative"]))
        stage_ov = dict((crop_cfg.get("stage_overrides") or {}).get(growth_stage, {}))

        ec_scale = float(crop_cfg.get("ec_scale", 1.0))
        ec_warn = round(float(stage_ov.get("ec_warn_us", stage_base["ec_warn_us"])) * ec_scale, 0)
        ec_max = round(float(stage_ov.get("ec_max_us", stage_base["ec_max_us"])) * ec_scale, 0)
        if ec_max <= ec_warn:
            ec_max = ec_warn + 300.0

        ph_min = float(stage_ov.get("ph_min", crop_cfg.get("ph_min", group_cfg["ph_min"])))
        ph_max = float(stage_ov.get("ph_max", crop_cfg.get("ph_max", group_cfg["ph_max"])))
        temp_min = float(stage_ov.get("temp_min", crop_cfg.get("temp_min", group_cfg["temp_min"])))
        temp_max = float(stage_ov.get("temp_max", crop_cfg.get("temp_max", group_cfg["temp_max"])))

        raw_n_max = stage_ov.get("n_max_mgkg", stage_base.get("n_max_mgkg"))
        n_max_mgkg = float(raw_n_max) if raw_n_max is not None else None

        return {
            "crop_id": cid or None,
            "crop_vi": str(crop_cfg.get("name_vi", cid or "Đất trống")),
            "group_default": group_name,
            "cycle_type": str(crop_cfg.get("cycle_type", "perennial")),
            "growth_stage": growth_stage,
            "paw_min_pct": float(stage_ov.get("paw_min_pct", stage_base["paw_min_pct"])),
            "paw_max_pct": float(stage_ov.get("paw_max_pct", stage_base["paw_max_pct"])),
            "allow_saturated_moisture": bool(
                stage_ov.get("allow_saturated_moisture", stage_base.get("allow_saturated_moisture", False))
            ),
            "ph_min": ph_min,
            "ph_max": ph_max,
            "ec_warn_us": ec_warn,
            "ec_max_us": ec_max,
            "temp_min": temp_min,
            "temp_max": temp_max,
            "npk_focus": str(stage_ov.get("npk_focus", stage_base["npk_focus"])),
            "high_n_risk": bool(stage_ov.get("high_n_risk", stage_base.get("high_n_risk", False))),
            "n_max_mgkg": n_max_mgkg,
            "care_focus_vi": str(stage_ov.get("care_focus_vi", stage_base["care_focus_vi"])),
            "traits": self.resolve_crop_traits(cid),
        }

    def suggest_stage_by_days(
        self,
        crop_id: Optional[str],
        current_stage: str,
        days_since_planting: Optional[int],
    ) -> Optional[Dict[str, Any]]:
        """Gợi ý nhẹ giai đoạn dựa trên ngày gieo trồng (chỉ cho cây có stage_day_windows; không tự ghi đè)."""
        if not crop_id or days_since_planting is None or days_since_planting < 0:
            return None
        crop_cfg = self.crop_overrides.get(str(crop_id).strip())
        if not crop_cfg:
            return None
        windows = crop_cfg.get("stage_day_windows")
        if not windows:
            return None

        matched_stage: Optional[str] = None
        for w in windows:
            if int(w["min_day"]) <= int(days_since_planting) <= int(w["max_day"]):
                matched_stage = str(w["stage"])
                break
        if matched_stage is None:
            last_w = windows[-1]
            if int(days_since_planting) > int(last_w["max_day"]):
                matched_stage = str(last_w["stage"])
            else:
                return None

        if matched_stage == current_stage:
            return None

        cur_order = int(self.get_stage_meta(current_stage).get("order", 0))
        next_order = int(self.get_stage_meta(matched_stage).get("order", 0))
        if next_order <= cur_order:
            return None

        next_meta = self.get_stage_meta(matched_stage)
        crop_vi = str(crop_cfg.get("name_vi", crop_id))
        return {
            "suggested_stage": matched_stage,
            "suggested_stage_vi": str(next_meta["label_vi"]),
            "days_since_planting": int(days_since_planting),
            "note_vi": (
                f"{crop_vi} đã trồng khoảng {days_since_planting} ngày — "
                f"thường bước sang giai đoạn «{next_meta['label_vi']}». "
                "Bạn kiểm tra thực tế ngoài vườn rồi bấm chuyển giai đoạn nếu phù hợp."
            ),
        }

    def check_planting_year_conflict(
        self,
        crop_id: Optional[str],
        current_stage: str,
        planting_year: Optional[int],
        current_year: Optional[int] = None,
    ) -> Tuple[Optional[int], Optional[Dict[str, Any]], Optional[str]]:
        """
        Kiểm tra xung đột 2 chiều theo Năm trồng (planting_year) cho cây lâu năm.
        Trả về (plant_age_years, stage_suggestion, soft_warning).
        - Cây ngắn ngày / luân canh: plant_age_years == 0 hợp lệ, không phát cảnh báo ngược.
        - Cây lâu năm: nếu plant_age_years < min_bearing_years nhưng chọn flowering/fruiting -> cảnh báo mềm + gợi ý đổi về seedling/vegetative.
        """
        if planting_year is None:
            return None, None, None
        cur_yr = int(current_year) if current_year is not None else datetime.now().year
        age_years = max(0, cur_yr - int(planting_year))
        cid = str(crop_id).strip() if crop_id else ""
        if not cid or cid not in MIN_BEARING_YEARS_PERENNIAL:
            return age_years, None, None
        min_bearing = int(MIN_BEARING_YEARS_PERENNIAL[cid])
        if age_years < min_bearing and current_stage in ("flowering", "fruiting"):
            crop_cfg = self.crop_overrides.get(cid, {})
            crop_vi = str(crop_cfg.get("name_vi", cid))
            cur_meta = self.get_stage_meta(current_stage)
            cur_stage_vi = str(cur_meta["label_vi"])
            sug_stage = "seedling" if age_years <= 1 else "vegetative"
            sug_meta = self.get_stage_meta(sug_stage)
            sug_stage_vi = str(sug_meta["label_vi"])
            note_vi = (
                f"Cảnh báo lệch tuổi cây: {crop_vi} trồng năm {planting_year} (mới {age_years} năm tuổi) "
                f"chưa vào tuổi kinh doanh (thường từ năm thứ {min_bearing}). "
                f"Áp dụng chế độ siết nước/hãm đạm của giai đoạn «{cur_stage_vi}» có thể làm suy cây con — "
                f"gợi ý chuyển sang giai đoạn «{sug_stage_vi}»."
            )
            warning_vi = (
                f"Xung đột tuổi cây: {crop_vi} mới {age_years} năm tuổi (trồng năm {planting_year}, tuổi kinh doanh từ năm thứ {min_bearing}) "
                f"nhưng đang chọn «{cur_stage_vi}» — tránh siết nước/hãm đạm làm suy cây con, nên chuyển sang «{sug_stage_vi}»."
            )
            suggestion = {
                "suggested_stage": sug_stage,
                "suggested_stage_vi": sug_stage_vi,
                "planting_year": int(planting_year),
                "plant_age_years": int(age_years),
                "min_bearing_years": min_bearing,
                "conflict_type": "AGE_TOO_YOUNG_FOR_REPRODUCTIVE_STAGE",
                "note_vi": note_vi,
            }
            return age_years, suggestion, warning_vi
        return age_years, None, None

    def analyze(
        self,
        *,
        crop_id: Optional[str],
        growth_stage: str,
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        n: Optional[float] = None,
        p: Optional[float] = None,
        k: Optional[float] = None,
        soil_hydraulics: Optional[Dict[str, Any]] = None,
        days_since_planting: Optional[int] = None,
        planting_year: Optional[int] = None,
        current_year: Optional[int] = None,
        npk_is_lab_verified: bool = False,
    ) -> Dict[str, Any]:
        """Chạy phân tích Tầng 3: ghép FC/WP/AWC (Model 2B) + 7 chỉ số cảm biến + hồ sơ cây × giai đoạn."""
        stage = normalize_growth_stage(growth_stage) or "vegetative"
        stage_meta = self.get_stage_meta(stage)
        prof = self.resolve_stage_profile(crop_id, stage)
        crop_vi = prof["crop_vi"]
        stage_vi = str(stage_meta["label_vi"])

        hyd = soil_hydraulics or {}
        wp = _to_finite(hyd.get("wp_vol_pct"))
        fc = _to_finite(hyd.get("fc_vol_pct"))
        if wp is None or fc is None or fc <= wp:
            wp = 15.0
            fc = 35.0
        awc = max(fc - wp, 1.0)
        usda_vi = str(hyd.get("usda_texture_vi") or "Nền đất canh tác")

        paw_min = prof["paw_min_pct"]
        paw_max = prof["paw_max_pct"]
        allow_sat = bool(prof["allow_saturated_moisture"])
        traits: Dict[str, Any] = dict(prof.get("traits") or DEFAULT_CROP_TRAITS)
        water_regime = str(traits.get("water_regime", "upland_well_drained"))
        harvest_organ = str(traits.get("harvest_organ", "sweet_fruit"))
        ph_group = str(traits.get("ph_group", "neutral_slight_acid"))
        is_flooded_paddy = water_regime == "flooded_paddy"

        target_m_min = round_half_up(max(5.0, min(95.0, wp + (paw_min / 100.0) * awc)), 1)
        target_m_max = round_half_up(
            min(95.0 if allow_sat else min(fc + 4.0, 85.0), max(target_m_min + 2.0, wp + (paw_max / 100.0) * awc)),
            1,
        )
        target_m_min_i = int(round_half_up(target_m_min, 0))
        target_m_max_i = int(round_half_up(target_m_max, 0))
        fc_i = int(round_half_up(fc, 0))
        paw_pct = round_half_up(((moisture - wp) / awc) * 100.0, 1)
        paw_pct_int = int(round_half_up(paw_pct, 0))
        target_moisture_label_vi = (
            f"Ngập nông / Bão hòa (≥ FC {fc_i}%, mục tiêu ≥ 55–85%)"
            if (is_flooded_paddy and allow_sat)
            else f"{target_m_min_i}–{target_m_max_i}% ({paw_min:.0f}–{paw_max:.0f}% AWC)"
        )

        # Priority Lock State [Fix #8 & G3-5]: khóa NPK khi chua cấp tính (cây không ưa chua), mặn vượt ngưỡng, HOẶC khô hạn dưới WP
        ph_min, ph_max = prof["ph_min"], prof["ph_max"]
        ec_warn, ec_max = prof["ec_warn_us"], prof["ec_max_us"]
        t_min, t_max = prof["temp_min"], prof["temp_max"]
        ph_acute_min = min(5.0, round_half_up(ph_min - 0.5, 2))
        is_acid_npk_lock = (ph < ph_acute_min) and (ph_group != "acidophilic")
        is_salinity_npk_lock = (
            (ec >= ec_max)
            or (not is_flooded_paddy and ec >= 2000.0)
            or (is_flooded_paddy and ec >= 3000.0)
        )
        is_drought_npk_lock = moisture < wp
        npk_locked = bool(is_acid_npk_lock or is_salinity_npk_lock or is_drought_npk_lock)
        lock_causes: List[str] = []
        lock_targets: List[str] = []
        npk_lock_reason_codes: List[str] = []
        lock_target_short: List[str] = []
        if is_drought_npk_lock:
            npk_lock_reason_codes.append("DROUGHT_BELOW_WP")
            lock_causes.append(f"độ ẩm dưới điểm héo ({moisture:.1f}% < WP {wp:.1f}%) khiến rễ không hút được dinh dưỡng và dễ cháy rễ")
            lock_targets.append(f"tưới phục hồi độ ẩm lên tối thiểu {target_m_min_i}%")
            lock_target_short.append(f"khôi phục độ ẩm >= {target_m_min_i}%")
        if is_acid_npk_lock:
            npk_lock_reason_codes.append("ACID_TOXICITY")
            lock_causes.append(f"đất chua nặng (pH {ph:.2f} < {ph_acute_min:.1f}) gây ngộ độc Al³⁺ và cố định Lân")
            lock_targets.append(f"bón vôi nâng pH >= {ph_min:.1f}")
            lock_target_short.append(f"xử lý pH >= {ph_min:.1f}")
        if is_salinity_npk_lock:
            npk_lock_reason_codes.append("SALINITY_EXCESS")
            lock_causes.append(f"đất nhiễm mặn / muối hòa tan cao (EC {ec:.0f} >= {ec_max:.0f} µS/cm)")
            lock_targets.append(f"rửa mặn đưa EC < {ec_warn:.0f} µS/cm")
            lock_target_short.append(f"rửa mặn EC < {ec_warn:.0f} µS/cm")
        if lock_causes:
            causes_txt = "; ".join(lock_causes)
            causes_txt = causes_txt[0].upper() + causes_txt[1:]
            npk_lock_reason_vi = (
                f"{causes_txt} — tạm khóa toàn bộ phân NPK vô cơ cho tới khi {', '.join(lock_targets)}."
            )
        else:
            npk_lock_reason_vi = None

        checks: List[Dict[str, Any]] = []
        warnings: List[str] = []
        actions: List[Dict[str, Any]] = []
        penalties = 0.0

        # 1. Độ ẩm theo PAW% (gắn chặt với FC/WP của Model 2B + dung sai biên ±0.3% + ngưỡng ngập theo nền đất)
        moisture_tol = 0.3
        if moisture < wp:
            m_status = "RISK"
            penalties += 32.0
            m_note = (
                f"Độ ẩm {moisture:.1f}% đang thấp hơn điểm héo ({wp:.1f}%) của nền {usda_vi.lower()} — "
                f"cây {crop_vi} ở giai đoạn {stage_vi.lower()} bị stress hạn nặng."
            )
            warnings.append(f"Thiếu nước nghiêm trọng cho {crop_vi} ({stage_vi}): độ ẩm {moisture:.1f}% < WP {wp:.1f}%.")
            drought_step = self.render_intervention(
                "drought",
                {**traits, "scope": "stage", "moisture_condition": "DROUGHT_BELOW_WP"},
                {
                    "moisture": moisture,
                    "wp": wp,
                    "target_m_min": target_m_min,
                    "target_m_max": target_m_max,
                    "usda_vi_lower": usda_vi.lower(),
                    "stage_vi": stage_vi.lower(),
                },
            )
            if drought_step is not None:
                actions.append({k: drought_step[k] for k in ("category", "priority", "priority_vi", "title", "detail")})
        elif moisture < target_m_min - moisture_tol:
            m_status = "WARNING"
            penalties += 15.0
            m_note = (
                f"Độ ẩm {moisture:.1f}% ({paw_pct_int}% AWC) thấp hơn mục tiêu {target_m_min_i}–{target_m_max_i}% "
                f"của {crop_vi} giai đoạn {stage_vi.lower()}."
            )
            actions.append(
                {
                    "category": "water_salinity",
                    "priority": "BOI_DUONG",
                    "priority_vi": "Chăm sóc",
                    "title": f"Bổ sung tưới đạt dải {target_m_min_i}–{target_m_max_i}%",
                    "detail": (
                        f"Giai đoạn {stage_vi.lower()} của {crop_vi} cần ẩm {target_m_min_i}–{target_m_max_i}% "
                        f"trên nền {usda_vi.lower()} (hiện tại {moisture:.1f}%). Tưới giữ ẩm đều, tránh để khô sốc."
                    ),
                }
            )
        elif moisture > target_m_max + moisture_tol:
            is_upland_waterlogged_risk = (not allow_sat) and (
                (water_regime == "upland_well_drained" and (moisture > fc + max(8.0, 0.35 * fc) or paw_pct >= 180.0))
                or moisture > max(fc + 12.0, 82.0)
                or moisture > 85.0
            )
            if is_upland_waterlogged_risk:
                m_status = "RISK"
                penalties += 28.0
                m_note = (
                    f"Độ ẩm {moisture:.1f}% vượt xa sức chứa ẩm đồng ruộng (FC {fc:.1f}%), "
                    f"nguy cơ ngạt rễ và nấm bệnh gốc cho {crop_vi}."
                )
                warnings.append(
                    f"Dư ẩm/ngập rễ giai đoạn {stage_vi}: độ ẩm {moisture:.1f}% vượt ngưỡng {target_m_max_i}%."
                )
                wl_step = self.render_intervention(
                    "waterlogging",
                    {**traits, "scope": "stage", "moisture_condition": "WATERLOGGED_RISK"},
                    {"moisture": moisture, "target_m_max": target_m_max, "crop_vi": crop_vi},
                )
                if wl_step is not None:
                    actions.append({k: wl_step[k] for k in ("category", "priority", "priority_vi", "title", "detail")})
                if stage == "pre_harvest":
                    pre_iv = self.select_intervention("pre_harvest_moisture", traits)
                    if pre_iv is not None:
                        pre_vars = {"moisture": moisture, "target_m_min": target_m_min, "target_m_max": target_m_max}
                        warnings.append(format_kb_template(pre_iv.get("warning_vi"), pre_vars))
                        actions.append(
                            {
                                "category": "pre_harvest_quality",
                                "priority": pre_iv.get("priority", "THEO_DOI"),
                                "priority_vi": pre_iv.get("priority_vi", "Điều chỉnh"),
                                "title": format_kb_template(pre_iv.get("title_vi"), pre_vars),
                                "detail": format_kb_template(pre_iv.get("detail_vi"), pre_vars),
                            }
                        )
            elif allow_sat and moisture <= 95.0:
                m_status = "OPTIMAL"
                m_note = (
                    f"Độ ẩm bão hòa/ngập nông ({moisture:.1f}%) phù hợp với đặc thù {crop_vi} giai đoạn {stage_vi.lower()}."
                )
            else:
                m_status = "WARNING"
                penalties += 14.0
                if stage == "flowering" and prof["high_n_risk"]:
                    m_note = (
                        f"Độ ẩm {moisture:.1f}% cao hơn ngưỡng siết/hãm ẩm ({target_m_min_i}–{target_m_max_i}%) "
                        f"khi {crop_vi} đang phân hóa mầm hoa."
                    )
                    warnings.append(
                        f"Độ ẩm cao ({moisture:.1f}% > {target_m_max_i}%) lúc {crop_vi} đang ra bông — dễ kích đọt non, nghẹn/rụng hoa."
                    )
                    actions.append(
                        {
                            "category": "water_salinity",
                            "priority": "THEO_DOI",
                            "priority_vi": "Điều chỉnh",
                            "title": f"Giảm tưới đưa độ ẩm về {target_m_min_i}–{target_m_max_i}% để giữ hoa",
                            "detail": (
                                f"Đất đang hơi ướt so với mục tiêu giai đoạn {stage_vi.lower()} của {crop_vi}. "
                                "Giãn chu kỳ tưới để hãm đi đọt non và tập trung dinh dưỡng nuôi mầm hoa."
                            ),
                        }
                    )
                elif stage == "pre_harvest":
                    m_note = (
                        f"Độ ẩm {moisture:.1f}% hơi cao so với giai đoạn gần thu hoạch ({target_m_min_i}–{target_m_max_i}%)."
                    )
                    pre_iv = self.select_intervention("pre_harvest_moisture", traits)
                    if pre_iv is not None:
                        pre_vars = {"moisture": moisture, "target_m_min": target_m_min, "target_m_max": target_m_max}
                        warnings.append(format_kb_template(pre_iv.get("warning_vi"), pre_vars))
                        actions.append(
                            {
                                "category": pre_iv.get("category", "water_salinity"),
                                "priority": pre_iv.get("priority", "THEO_DOI"),
                                "priority_vi": pre_iv.get("priority_vi", "Điều chỉnh"),
                                "title": format_kb_template(pre_iv.get("title_vi"), pre_vars),
                                "detail": format_kb_template(pre_iv.get("detail_vi"), pre_vars),
                            }
                        )
                    if traits.get("waterlogging_sensitive") and (hyd.get("moisture_status") == "EXCESS_WET" or moisture > fc):
                        rot_obj = "thối củ & ngạt rễ" if harvest_organ == "root_tuber" else "thối rễ (Phytophthora)"
                        actions.append(
                            {
                                "category": "drainage",
                                "priority": "KHAN_CAP" if moisture > fc + 4.0 else "THEO_DOI",
                                "priority_vi": "Khẩn cấp" if moisture > fc + 4.0 else "Điều chỉnh",
                                "title": f"Khơi rãnh thoát nước ngay để chống {rot_obj}",
                                "detail": (
                                    f"{crop_vi} thuộc nhóm kỵ úng trong khi độ ẩm ({moisture:.1f}%) đang vượt sức chứa ẩm FC ({fc:.1f}%). "
                                    f"Cần khơi thông mương rãnh thoát nước ngay để tránh {rot_obj}."
                                ),
                            }
                        )
                else:
                    m_note = (
                        f"Độ ẩm {moisture:.1f}% cao hơn mục tiêu {target_m_min_i}–{target_m_max_i}% (vượt FC {fc:.1f}%), nên giãn nhịp tưới và kiểm tra thoát nước."
                        if moisture > fc
                        else f"Độ ẩm {moisture:.1f}% hơi cao hơn mục tiêu {target_m_min_i}–{target_m_max_i}%, nên giãn nhịp tưới."
                    )
                    if moisture > fc:
                        rot_obj = "thối củ & ngạt rễ" if harvest_organ == "root_tuber" else "thối rễ (Phytophthora)"
                        ew_step = self.render_intervention(
                            "excess_wet_fc",
                            traits,
                            {
                                "crop_vi": crop_vi,
                                "moisture": moisture,
                                "fc": fc,
                                "usda_vi_lower": usda_vi.lower(),
                                "target_m_min": target_m_min,
                                "target_m_max": target_m_max,
                                "rot_obj": rot_obj,
                            },
                        )
                        if ew_step is not None:
                            actions.append({k: ew_step[k] for k in ("category", "priority", "priority_vi", "title", "detail")})
        else:
            m_status = "OPTIMAL"
            m_note = (
                f"Độ ẩm {moisture:.1f}% ({paw_pct_int}% AWC) nằm gọn trong dải tối ưu {target_m_min_i}–{target_m_max_i}% "
                f"trên nền {usda_vi.lower()}."
            )

        m_current_text = (
            f"{moisture:.1f}% (Ngập nông / Bão hòa)"
            if (is_flooded_paddy and allow_sat and moisture >= fc)
            else f"{moisture:.1f}% ({paw_pct_int}% AWC)"
        )
        if moisture < wp:
            moisture_condition = "DROUGHT_BELOW_WP"
        elif moisture < target_m_min - moisture_tol:
            moisture_condition = "DEFICIT"
        elif is_flooded_paddy and allow_sat and fc <= moisture <= 95.0:
            moisture_condition = "SATURATED_EXPECTED"
        elif moisture > target_m_max + moisture_tol:
            moisture_condition = "WATERLOGGED_RISK" if m_status == "RISK" else "EXCESS_WET"
        else:
            moisture_condition = "OPTIMAL"
        checks.append(
            {
                "key": "moisture_paw",
                "label_vi": "Độ ẩm theo nền đất (FC/WP)",
                "status": m_status,
                "status_vi": _PARAM_STATUS_LABELS_VI[m_status],
                "current_text": m_current_text,
                "target_text": target_moisture_label_vi,
                "note_vi": m_note,
            }
        )

        # 2. Độ chua pH theo ngưỡng riêng của cây
        if ph < ph_min - 0.6 or ph > ph_max + 0.6:
            ph_status = "RISK"
            ph_condition = "ACID_RISK" if ph < ph_min else "ALKALINE_RISK"
            penalties += 22.0
            ph_note = (
                f"pH {ph:.2f} lệch sâu khỏi dải thích hợp của {crop_vi} ({ph_min:.1f}–{ph_max:.1f}), làm khóa dinh dưỡng rễ."
            )
            warnings.append(f"pH {ph:.2f} ngoài ngưỡng chịu đựng của {crop_vi} ({ph_min:.1f}–{ph_max:.1f}).")
        elif ph < ph_min or ph > ph_max:
            ph_status = "WARNING"
            ph_condition = "ACID_WARNING" if ph < ph_min else "ALKALINE_WARNING"
            penalties += 10.0
            direction_vi = "chua hơn" if ph < ph_min else "kiềm hơn"
            ph_note = f"pH {ph:.2f} hơi {direction_vi} dải lý tưởng ({ph_min:.1f}–{ph_max:.1f}) của {crop_vi}."
            if ph < ph_min:
                ph_step = self.render_intervention(
                    "ph_acid_correction",
                    {**traits, "ph_context": "mild_stage"},
                    {"ph": ph, "ph_min": ph_min, "ph_max": ph_max, "crop_vi": crop_vi},
                )
                if ph_step is not None:
                    actions.append({k: ph_step[k] for k in ("category", "priority", "priority_vi", "title", "detail")})
        else:
            ph_status = "OPTIMAL"
            ph_condition = "OPTIMAL"
            ph_note = f"pH {ph:.2f} tối ưu cho bộ rễ {crop_vi} hấp thu khoáng chất."

        checks.append(
            {
                "key": "ph",
                "label_vi": f"Độ chua pH ({crop_vi})",
                "status": ph_status,
                "status_vi": _PARAM_STATUS_LABELS_VI[ph_status],
                "current_text": f"pH {ph:.2f}",
                "target_text": f"pH {ph_min:.1f}–{ph_max:.1f}",
                "note_vi": ph_note,
            }
        )

        # 3. Độ mặn / tổng muối hòa tan EC (tỉ lệ phạt theo FAO 29 + chọn phác đồ theo Crop Traits & moisture_condition)
        dry_ec_cutoff = max(15.0, wp)
        if ec >= ec_max:
            ec_status = "RISK"
            ec_condition = "SALINE_RISK"
            ec_ratio = ec / max(ec_max, 500.0)
            penalties += min(44.0, round_half_up(26.0 + max(0.0, ec_ratio - 1.0) * 18.0, 1))
            sal_iv = self.select_intervention("salinity_flush", {**traits, "moisture_condition": moisture_condition})
            ec_note = (
                f"EC = {ec:.0f} µS/cm vượt ngưỡng an toàn {ec_max:.0f} µS/cm ({ec_ratio:.2f}x) của {crop_vi} "
                f"giai đoạn {stage_vi.lower()} — nguy cơ cháy rễ, sốc muối và giảm năng suất mạnh."
            )
            warnings.append(
                f"Ngưỡng EC bị vượt ở giai đoạn {stage_vi}: {ec:.0f} µS/cm (tối đa {ec_max:.0f} µS/cm cho {crop_vi})."
            )
            if sal_iv is not None:
                actions.append(
                    {
                        "category": "salinity",
                        "priority": "KHAN_CAP",
                        "priority_vi": "Khẩn cấp",
                        "title": format_kb_template(
                            sal_iv["title_severe_vi"],
                            {"ec": ec, "ec_max": ec_max, "ec_warn": ec_warn, "crop_vi": crop_vi, "stage_vi": stage_vi.lower(), "moisture": moisture, "fc": fc},
                        ),
                        "detail": format_kb_template(
                            sal_iv["detail_severe_vi"],
                            {"ec": ec, "ec_max": ec_max, "ec_warn": ec_warn, "crop_vi": crop_vi, "stage_vi": stage_vi.lower(), "moisture": moisture, "fc": fc},
                        ),
                    }
                )
        elif ec >= ec_warn or (not is_flooded_paddy and ec > 1700.0):
            ec_status = "WARNING"
            ec_condition = "SALINE_WARNING"
            penalties += 12.0
            sal_iv = self.select_intervention("salinity_flush", {**traits, "moisture_condition": moisture_condition})
            if not is_flooded_paddy and moisture_condition in ("EXCESS_WET", "WATERLOGGED_RISK"):
                ec_note = (
                    f"EC = {ec:.0f} µS/cm đang tiệm cận giới hạn ({ec_max:.0f} µS/cm) trong khi đất đang dư ẩm (> FC {fc:.1f}%); "
                    "tạm ngưng phân vô cơ/KCl, ưu tiên khơi thoát nước ráo dưới FC rồi mới xả loãng nhẹ nếu EC vẫn cao (khi bón lại ưu tiên K2SO4 / SOP)."
                )
            elif not is_flooded_paddy:
                ec_note = (
                    f"EC = {ec:.0f} µS/cm đang tiệm cận giới hạn ({ec_max:.0f} µS/cm); "
                    "nên rửa loãng muối và tránh phân chỉ số muối cao (KCl), ưu tiên K2SO4 (SOP)."
                )
            else:
                ec_note = (
                    f"EC = {ec:.0f} µS/cm đang tiệm cận giới hạn ({ec_max:.0f} µS/cm); cần kiểm tra nguồn nước tưới và thau rửa mặn."
                )
            if sal_iv is not None:
                actions.append(
                    {
                        "category": "salinity",
                        "priority": "THEO_DOI",
                        "priority_vi": "Điều chỉnh",
                        "title": format_kb_template(
                            sal_iv["title_mild_vi"],
                            {"ec": ec, "ec_max": ec_max, "ec_warn": ec_warn, "crop_vi": crop_vi, "stage_vi": stage_vi.lower(), "moisture": moisture, "fc": fc},
                        ),
                        "detail": format_kb_template(
                            sal_iv["detail_mild_vi"],
                            {"ec": ec, "ec_max": ec_max, "ec_warn": ec_warn, "crop_vi": crop_vi, "stage_vi": stage_vi.lower(), "moisture": moisture, "fc": fc},
                        ),
                    }
                )
        elif 0 < ec < 200.0 and moisture < dry_ec_cutoff:
            # P1-2(a): Đất khô dưới max(15%, WP) -> Bulk EC dễ tụt ảo do màng nước gián đoạn; gắn WARNING (penalty = 0 để không phạt kép với hạn -32)
            ec_status = "WARNING"
            ec_condition = "LOW_MINERAL_DISSOLVED"
            ec_note = (
                f"EC = {ec:.0f} µS/cm rất thấp nhưng độ ẩm đất ({moisture:.1f}%) đang dưới ngưỡng khô ({dry_ec_cutoff:.1f}%), "
                "nguy cơ Bulk EC tụt ảo do màng nước đứt gãy. Cần tưới phục hồi độ ẩm ổn định rồi đo lại EC trước khi đánh giá thiếu khoáng."
            )
        elif 0 < ec < 200.0 and stage in ("seedling", "vegetative", "fruiting"):
            # P1-2(b): Đất đủ ẩm nhưng EC < 200 ở các giai đoạn sinh trưởng/tạo lực (loại trừ flowering/pre_harvest để bảo toàn G1A)
            ec_status = "WARNING"
            ec_condition = "LOW_MINERAL_DISSOLVED"
            penalties += 8.0
            ec_note = f"EC thấp ({ec:.0f} µS/cm) cho thấy dung dịch đất nghèo ion dinh dưỡng trong giai đoạn cần lực."
        else:
            ec_status = "OPTIMAL"
            ec_condition = "LOW_MINERAL_DISSOLVED" if 0 < ec < 200.0 else "OPTIMAL"
            ec_note = f"EC = {ec:.0f} µS/cm nằm trong dải an toàn (< {ec_warn:.0f} µS/cm) cho giai đoạn {stage_vi.lower()}."

        checks.append(
            {
                "key": "ec",
                "label_vi": "Độ mặn / Muối hòa tan (EC)",
                "status": ec_status,
                "status_vi": _PARAM_STATUS_LABELS_VI[ec_status],
                "current_text": f"{ec:.0f} µS/cm",
                "target_text": f"< {ec_warn:.0f} µS/cm (trần {ec_max:.0f})",
                "note_vi": ec_note,
            }
        )

        # 4. Nhiệt độ tầng rễ (chọn biện pháp qua bảng Intervention có requires/forbidden — tuyệt đối không rò rỉ tủ gốc sang flooded_paddy)
        t_dev = (t_min - temperature) if temperature < t_min else ((temperature - t_max) if temperature > t_max else 0.0)
        grain_booting_note = (
            " — nguy cơ cao gây lép hạt và suy giảm thụ phấn"
            if (harvest_organ == "grain_seed" and stage == "flowering")
            else ""
        )
        if t_dev >= 4.0:
            t_status = "RISK"
            is_hot = temperature > t_max
            thermal_condition = "HEAT_RISK" if is_hot else "COLD_RISK"
            penalties += 22.0
            th_iv = self.select_intervention("thermal_heat" if is_hot else "thermal_cold", traits)
            t_note = (
                f"Nhiệt độ đất {temperature:.1f}°C vượt ngưỡng chịu đựng ({t_min:.0f}–{t_max:.0f}°C) của {crop_vi}{grain_booting_note}."
            )
            if is_hot:
                warnings.append(
                    f"Sốc nhiệt nóng tầng rễ ({temperature:.1f}°C > {t_max:.0f}°C) cho {crop_vi} giai đoạn {stage_vi}{grain_booting_note}."
                )
            else:
                warnings.append(
                    f"Sốc lạnh tầng rễ ({temperature:.1f}°C < {t_min:.0f}°C) cho {crop_vi} giai đoạn {stage_vi}{grain_booting_note}."
                )
            if th_iv is not None:
                actions.append(
                    {
                        "category": "thermal",
                        "priority": "KHAN_CAP",
                        "priority_vi": "Khẩn cấp",
                        "title": th_iv["title_severe_vi"].format(
                            temp=temperature, t_min=t_min, t_max=t_max, crop_vi=crop_vi, stage_vi=stage_vi.lower()
                        ),
                        "detail": th_iv["detail_severe_vi"].format(
                            temp=temperature, t_min=t_min, t_max=t_max, crop_vi=crop_vi, stage_vi=stage_vi.lower()
                        ),
                    }
                )
        elif t_dev > 0.0:
            t_status = "WARNING"
            is_hot = temperature > t_max
            thermal_condition = "HEAT_WARNING" if is_hot else "COLD_WARNING"
            penalties += 12.0
            th_iv = self.select_intervention("thermal_heat" if is_hot else "thermal_cold", traits)
            dir_vi = "cao hơn" if is_hot else "thấp hơn"
            t_note = (
                f"Nhiệt độ đất {temperature:.1f}°C {dir_vi} dải tối ưu ({t_min:.0f}–{t_max:.0f}°C) của {crop_vi}{grain_booting_note}."
            )
            warnings.append(
                f"Nhiệt độ tầng rễ bất lợi ({temperature:.1f}°C, chuẩn {t_min:.0f}–{t_max:.0f}°C) cho {crop_vi} giai đoạn {stage_vi}{grain_booting_note}."
            )
            if th_iv is not None:
                actions.append(
                    {
                        "category": "thermal",
                        "priority": "THEO_DOI",
                        "priority_vi": "Điều chỉnh",
                        "title": th_iv["title_mild_vi"].format(
                            temp=temperature, t_min=t_min, t_max=t_max, crop_vi=crop_vi, stage_vi=stage_vi.lower()
                        ),
                        "detail": th_iv["detail_mild_vi"].format(
                            temp=temperature, t_min=t_min, t_max=t_max, crop_vi=crop_vi, stage_vi=stage_vi.lower()
                        ),
                    }
                )
        elif stage == "seedling" and temperature > max(28.0, t_max - 2.0):
            # P2-3: Độ nhạy nhiệt tầng rễ cây con (chỉ WARNING nhẹ -4 điểm, không nâng lên RISK)
            seedling_t_warn = max(28.0, t_max - 2.0)
            t_status = "WARNING"
            thermal_condition = "HEAT_WARNING"
            penalties += 4.0
            t_note = (
                f"Nhiệt độ tầng rễ {temperature:.1f}°C hơi ấm đối với bầu rễ non cây con {crop_vi} "
                f"(khuyến nghị giữ <= {seedling_t_warn:.0f}°C để rễ tơ phát triển ổn định)."
            )
            warnings.append(
                f"Tầng rễ cây con {crop_vi} hơi ấm ({temperature:.1f}°C > {seedling_t_warn:.0f}°C) — nên che mát/tủ gốc bảo vệ rễ non."
            )
            th_iv = self.select_intervention("thermal_heat", traits)
            if th_iv is not None:
                actions.append(
                    {
                        "category": "thermal",
                        "priority": "THEO_DOI",
                        "priority_vi": "Điều chỉnh",
                        "title": format_kb_template(
                            th_iv["title_mild_vi"],
                            {"temp": temperature, "t_min": t_min, "t_max": seedling_t_warn, "crop_vi": crop_vi, "stage_vi": stage_vi.lower()},
                        ),
                        "detail": format_kb_template(
                            th_iv["detail_mild_vi"],
                            {"temp": temperature, "t_min": t_min, "t_max": seedling_t_warn, "crop_vi": crop_vi, "stage_vi": stage_vi.lower()},
                        ),
                    }
                )
        else:
            t_status = "OPTIMAL"
            thermal_condition = "OPTIMAL"
            t_note = f"Nhiệt độ đất {temperature:.1f}°C thuận lợi cho rễ {crop_vi} hô hấp và hút khoáng."

        checks.append(
            {
                "key": "temperature",
                "label_vi": "Nhiệt độ tầng rễ",
                "status": t_status,
                "status_vi": _PARAM_STATUS_LABELS_VI[t_status],
                "current_text": f"{temperature:.1f}°C",
                "target_text": f"{t_min:.0f}–{t_max:.0f}°C",
                "note_vi": t_note,
            }
        )

        # 5. Định hướng dinh dưỡng giai đoạn (tách bạch RS485 nội suy vs NPK đo phòng Lab thật)
        n_val = _to_finite(n)
        p_val = _to_finite(p)
        k_val = _to_finite(k)
        has_lab_npk = (
            bool(npk_is_lab_verified)
            and n_val is not None
            and p_val is not None
            and k_val is not None
            and (n_val + p_val + k_val) > 0.0
        )
        npk_focus = prof["npk_focus"]
        n_max_mgkg = prof.get("n_max_mgkg")

        low_n_target = (
            (f"Ngưng hoàn toàn phân Đạm & phân hóa học (N <= {n_max_mgkg:.0f} mg/kg)" if n_max_mgkg else "Ngưng hoàn toàn phân Đạm & phân hóa học")
            if harvest_organ == "root_tuber"
            else (f"Ngưng Đạm (N <= {n_max_mgkg:.0f} mg/kg), giữ Kali sạch" if n_max_mgkg else "Ngưng Đạm (N), giữ Kali sạch")
        )
        focus_target_map = {
            "P_ROOT": "Ưu tiên Lân (P) kích rễ, Đạm vừa",
            "N_CANOPY": "Ưu tiên Đạm (N) + Lân cân đối",
            "PK_LOW_N": f"Tăng Lân (P) & Kali (K), hãm Đạm (N <= {n_max_mgkg:.0f} mg/kg)" if n_max_mgkg else "Tăng Lân (P) & Kali (K), hãm Đạm (N)",
            "K_FRUIT": (
                "Ưu tiên Kali (K) tạo củ và nuôi củ to, chắc"
                if harvest_organ == "root_tuber"
                else "Ưu tiên Kali (K) nuôi trái/hạt"
            ),
            "LOW_N_QUALITY": low_n_target,
            "PREP_ORGANIC": "Cải tạo nền + Hữu cơ hoai mục",
            "RECOVERY_BALANCED": "Hữu cơ + N-P-K cân đối phục hồi rễ",
        }
        npk_target_text = focus_target_map.get(npk_focus, "Hữu cơ + N-P-K cân đối")

        if npk_locked:
            # Priority Lock State (Fix #8): khi đất chua nặng (pH < 5.0 ở cây không ưa chua) hoặc nhiễm mặn cấp tính,
            # thẻ thứ 5 BẮT BUỘC chuyển sang trạng thái khóa (RISK / "Tạm khóa NPK") và KHÔNG khuyên bón NPK/Kali.
            if has_lab_npk:
                assert n_val is not None and p_val is not None and k_val is not None
                npk_current_text = f"Lab N:{n_val:.0f} • P:{p_val:.0f} • K:{k_val:.0f} mg/kg"
                toxic_parts_lk: List[str] = []
                if n_val > LAB_NPK_TOXIC_THRESHOLDS["n"]:
                    toxic_parts_lk.append(f"N={n_val:.0f} > {LAB_NPK_TOXIC_THRESHOLDS['n']:.0f}")
                if p_val > LAB_NPK_TOXIC_THRESHOLDS["p"]:
                    toxic_parts_lk.append(f"P={p_val:.0f} > {LAB_NPK_TOXIC_THRESHOLDS['p']:.0f}")
                if k_val > LAB_NPK_TOXIC_THRESHOLDS["k"]:
                    toxic_parts_lk.append(f"K={k_val:.0f} > {LAB_NPK_TOXIC_THRESHOLDS['k']:.0f}")
                if toxic_parts_lk:
                    penalties += 28.0
                    toxic_str = ", ".join(toxic_parts_lk)
                    npk_note = (
                        f"Tạm khóa NPK + Ngộ độc quá liều phân bón theo mẫu Lab ({toxic_str} mg/kg). "
                        f"{npk_lock_reason_vi}"
                    )
                    warnings.append(
                        f"Ngộ độc quá liều phân bón (Lab: {toxic_str} mg/kg) cho {crop_vi} giai đoạn {stage_vi}."
                    )
                else:
                    npk_note = str(npk_lock_reason_vi)
                npk_label_vi = "Cân đối N-P-K (Mẫu Lab xác thực)"
            else:
                soc_val = _to_finite(hyd.get("soc_gkg"))
                cec_val = _to_finite(hyd.get("cec_cmolkg"))
                soc_txt = f"SOC {soc_val:.1f} g/kg" if soc_val is not None else "Nền hữu cơ SoilGrids"
                cec_txt = f"CEC {cec_val:.1f}" if cec_val is not None else ""
                npk_current_text = f"EC {ec:.0f} µS/cm · {soc_txt}" + (f" · {cec_txt}" if cec_txt else "")
                npk_note = str(npk_lock_reason_vi)
                npk_label_vi = "Định hướng dinh dưỡng (EC & nền hữu cơ)"

            locked_target_text = (
                f"Tạm khóa bón phân NPK vô cơ cho tới khi {' và '.join(lock_target_short)}"
                if lock_target_short
                else "Tạm khóa bón phân NPK vô cơ cho tới khi khắc phục sự cố đất"
            )
            checks.append(
                {
                    "key": "npk_balance",
                    "label_vi": npk_label_vi,
                    "status": "RISK",
                    "status_vi": "Tạm khóa NPK",
                    "current_text": npk_current_text,
                    "target_text": locked_target_text,
                    "note_vi": npk_note,
                }
            )
        elif not has_lab_npk:
            # Mặc định cho thiết bị đo RS485 7-in-1: KHÔNG dùng N-P-K nội suy từ EC để chấm điểm hay cảnh báo giả
            soc_val = _to_finite(hyd.get("soc_gkg"))
            cec_val = _to_finite(hyd.get("cec_cmolkg"))
            soc_txt = f"SOC {soc_val:.1f} g/kg" if soc_val is not None else "Nền hữu cơ SoilGrids"
            cec_txt = f"CEC {cec_val:.1f}" if cec_val is not None else ""
            npk_current_text = f"EC {ec:.0f} µS/cm · {soc_txt}" + (f" · {cec_txt}" if cec_txt else "")
            if prof["high_n_risk"] and ec >= ec_warn:
                npk_status = "WARNING"
                penalties += 8.0
                npk_note = (
                    f"EC dung dịch đất đang cao ({ec:.0f} µS/cm) trong giai đoạn {stage_vi.lower()} — "
                    f"không bón thêm phân giàu Đạm (tránh kích đọt non rụng hoa/giảm chất lượng); "
                    "không dùng số N-P-K nội suy từ cảm biến RS485."
                )
                warnings.append(
                    f"Giai đoạn {stage_vi} ({crop_vi}): EC đang cao ({ec:.0f} µS/cm), tuyệt đối hạn chế bón thúc Đạm."
                )
            else:
                npk_status = "INFO"
                npk_note = (
                    f"Định hướng giai đoạn {stage_vi.lower()}: {prof['care_focus_vi']} "
                    "(Không chấm điểm từ N-P-K cảm biến RS485 do nội suy tuyến tính từ EC.)"
                )
            checks.append(
                {
                    "key": "npk_balance",
                    "label_vi": "Định hướng dinh dưỡng (EC & nền hữu cơ)",
                    "status": npk_status,
                    "status_vi": _PARAM_STATUS_LABELS_VI[npk_status],
                    "current_text": npk_current_text,
                    "target_text": npk_target_text,
                    "note_vi": npk_note,
                }
            )
        else:
            assert n_val is not None and p_val is not None and k_val is not None
            npk_current_text = f"Lab N:{n_val:.0f} • P:{p_val:.0f} • K:{k_val:.0f} mg/kg"
            npk_status = "OPTIMAL"

            # Kiểm tra trần độc tính phân bón cho MỌI giai đoạn khi dùng mẫu Lab thật (S3 / T10B)
            toxic_parts: List[str] = []
            if n_val > LAB_NPK_TOXIC_THRESHOLDS["n"]:
                toxic_parts.append(f"N={n_val:.0f} > {LAB_NPK_TOXIC_THRESHOLDS['n']:.0f}")
            if p_val > LAB_NPK_TOXIC_THRESHOLDS["p"]:
                toxic_parts.append(f"P={p_val:.0f} > {LAB_NPK_TOXIC_THRESHOLDS['p']:.0f}")
            if k_val > LAB_NPK_TOXIC_THRESHOLDS["k"]:
                toxic_parts.append(f"K={k_val:.0f} > {LAB_NPK_TOXIC_THRESHOLDS['k']:.0f}")

            if toxic_parts:
                npk_status = "RISK"
                penalties += 28.0
                toxic_str = ", ".join(toxic_parts)
                npk_note = (
                    f"Quá liều / ngộ độc phân bón theo mẫu Lab ({toxic_str} mg/kg) — "
                    f"nguy cơ cháy rễ và sốc áp suất thẩm thấu ở giai đoạn {stage_vi.lower()}."
                )
                warnings.append(
                    f"Ngộ độc quá liều phân bón (Lab: {toxic_str} mg/kg) cho {crop_vi} giai đoạn {stage_vi}."
                )
                actions.append(
                    {
                        "category": "npk_excess",
                        "priority": "KHAN_CAP",
                        "priority_vi": "Khẩn cấp",
                        "title": "Ngưng tuyệt đối mọi loại phân bón & xả loãng vùng rễ",
                        "detail": (
                            f"Hàm lượng dinh dưỡng Lab vượt trần độc tính ({toxic_str} mg/kg). "
                            "Ngưng bón phân hoàn toàn và xả nước rửa bớt muối phân khỏi tầng rễ."
                        ),
                    }
                )
            elif prof["high_n_risk"] and n_max_mgkg is not None and n_val > n_max_mgkg:
                # Chặn trần tuyệt đối N_max ở pha ra bông / gần thu hoạch (không phụ thuộc tỷ lệ K!)
                is_severe_n = n_val >= n_max_mgkg * 1.5
                npk_status = "RISK" if is_severe_n else "WARNING"
                penalties += 25.0 if is_severe_n else 14.0
                if stage == "flowering":
                    npk_note = (
                        f"Dư Đạm nghiêm trọng theo mẫu Lab (N = {n_val:.0f} mg/kg > trần {n_max_mgkg:.0f} mg/kg) "
                        f"ở pha {stage_vi.lower()} của {crop_vi} — nguy cơ rất cao kích đi đọt non, nghẹn/rụng bông!"
                    )
                    warnings.append(
                        f"Dư Đạm (N={n_val:.0f} > {n_max_mgkg:.0f} mg/kg) giai đoạn ra bông ({crop_vi}): nguy cơ đi đọt non làm rụng hoa!"
                    )
                    actions.append(
                        {
                            "category": "npk_excess",
                            "priority": "KHAN_CAP" if is_severe_n else "THEO_DOI",
                            "priority_vi": "Khẩn cấp" if is_severe_n else "Điều chỉnh",
                            "title": f"Ngưng tuyệt đối phân Đạm (N={n_val:.0f} > {n_max_mgkg:.0f}) — Chặn đọt & bổ sung Lân–Kali",
                            "detail": (
                                f"Hàm lượng Đạm đo phòng Lab ({n_val:.0f} mg/kg) vượt trần {n_max_mgkg:.0f} mg/kg của giai đoạn ra bông. "
                                "Ngưng hoàn toàn Urê/phân giàu Đạm, phun già lá bằng MKP (0-52-34) + Kali cao để ức chế đọt non và giữ mầm hoa."
                            ),
                        }
                    )
                else:
                    pre_n_iv = self.select_intervention("pre_harvest_high_n", traits)
                    pre_n_vars = {"n_val": n_val, "n_max": n_max_mgkg}
                    npk_note = format_kb_template(pre_n_iv.get("note_vi"), pre_n_vars) if pre_n_iv else ""
                    warnings.append(
                        f"Dư Đạm gần thu hoạch (N={n_val:.0f} > {n_max_mgkg:.0f} mg/kg) cho {crop_vi}."
                    )
                    if pre_n_iv is not None:
                        actions.append(
                            {
                                "category": pre_n_iv.get("category", "npk_excess"),
                                "priority": pre_n_iv.get("priority", "THEO_DOI"),
                                "priority_vi": pre_n_iv.get("priority_vi", "Điều chỉnh"),
                                "title": format_kb_template(pre_n_iv.get("title_vi"), pre_n_vars),
                                "detail": format_kb_template(pre_n_iv.get("detail_vi"), pre_n_vars),
                            }
                        )
            elif npk_focus == "P_ROOT":
                if p_val < 20.0:
                    npk_status = "WARNING"
                    penalties += 8.0
                    npk_note = f"Lân phòng Lab thấp (P={p_val:.0f} mg/kg) trong khi cây con cần Lân để phát triển bộ rễ."
                    actions.append(
                        {
                            "priority": "BOI_DUONG",
                            "priority_vi": "Dinh dưỡng",
                            "title": "Ưu tiên Lân dễ tiêu + Humic kích rễ cây con",
                            "detail": "Tưới loãng chế phẩm giàu Lân & Axit Humic để rễ tơ bén nhanh, tránh bón nhiều Đạm đơn.",
                        }
                    )
                else:
                    npk_note = "Hàm lượng N-P-K phòng Lab phù hợp cho giai đoạn cây con bén rễ."
            elif npk_focus == "N_CANOPY":
                if n_val < 45.0:
                    npk_status = "WARNING"
                    penalties += 9.0
                    npk_note = f"Đạm phòng Lab thấp (N={n_val:.0f} mg/kg) trong giai đoạn {crop_vi} cần phát triển thân lá."
                    actions.append(
                        {
                            "priority": "BOI_DUONG",
                            "priority_vi": "Dinh dưỡng",
                            "title": f"Bổ sung Đạm cân đối cho {crop_vi} giai đoạn thân lá",
                            "detail": "Kết hợp phân hữu cơ giàu đạm sinh học hoặc NPK thiên Đạm loãng khi đất đủ ẩm.",
                        }
                    )
                else:
                    npk_note = "Đạm & đa lượng phòng Lab đáp ứng tốt giai đoạn sinh trưởng thân lá."
            elif npk_focus == "PK_LOW_N":
                if p_val < 20.0 or k_val < 70.0:
                    npk_status = "WARNING"
                    penalties += 8.0
                    npk_note = f"Lân/Kali phòng Lab còn thấp (P:{p_val:.0f}, K:{k_val:.0f}) cho giai đoạn phân hóa mầm hoa."
                    actions.append(
                        {
                            "priority": "BOI_DUONG",
                            "priority_vi": "Dinh dưỡng",
                            "title": "Tăng cường Lân (P) và Kali (K) nuôi mầm hoa",
                            "detail": "Bổ sung phân giàu Lân–Kali (hàm lượng Đạm thấp) giúp bông khỏe và tăng tỷ lệ đậu trái.",
                        }
                    )
                else:
                    npk_note = f"N-P-K phòng Lab đạt chuẩn giai đoạn ra bông (N <= {n_max_mgkg:.0f} mg/kg)." if n_max_mgkg else "N-P-K phòng Lab phù hợp giai đoạn ra bông."
            elif npk_focus == "K_FRUIT":
                if k_val < 80.0:
                    npk_status = "WARNING"
                    penalties += 10.0
                    npk_note = f"Kali phòng Lab thấp (K={k_val:.0f} mg/kg) trong giai đoạn {crop_vi} đang nuôi trái/hạt."
                    k_step = self.render_intervention(
                        "k_fruit_low",
                        traits,
                        {"crop_vi": crop_vi, "stage_vi": stage_vi.lower()},
                    )
                    if k_step is not None:
                        actions.append({k: k_step[k] for k in ("priority", "priority_vi", "title", "detail")})
                else:
                    npk_note = "Kali & đa lượng phòng Lab khá tốt cho giai đoạn nuôi trái/làm hạt."
            else:
                if (n_val + p_val + k_val) < 120.0:
                    npk_status = "WARNING"
                    penalties += 8.0
                    npk_note = "Đất có dấu hiệu cạn dinh dưỡng sau vụ theo mẫu Lab, nên bồi bổ phân chuồng hoai mục + vi sinh."
                else:
                    npk_note = "Trữ lượng khoáng phòng Lab ổn định; duy trì hữu cơ tái tạo độ phì."

            checks.append(
                {
                    "key": "npk_balance",
                    "label_vi": "Cân đối N-P-K (Mẫu Lab xác thực)",
                    "status": npk_status,
                    "status_vi": _PARAM_STATUS_LABELS_VI[npk_status],
                    "current_text": npk_current_text,
                    "target_text": npk_target_text,
                    "note_vi": npk_note,
                }
            )

        # Đảm bảo luôn có ít nhất 1 bước định hướng cốt lõi của giai đoạn
        if not actions:
            actions.append(
                {
                    "category": "stage_care",
                    "priority": "THEO_DOI",
                    "priority_vi": "Duy trì",
                    "title": f"Duy trì chăm sóc chuẩn giai đoạn {stage_vi.lower()}",
                    "detail": prof["care_focus_vi"],
                }
            )
        elif len(actions) < 4:
            actions.append(
                {
                    "category": "stage_care",
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": f"Trọng tâm giai đoạn {stage_vi.lower()} ({crop_vi})",
                    "detail": prof["care_focus_vi"],
                }
            )

        numbered_actions: List[Dict[str, Any]] = []
        for idx, act in enumerate(actions[:4], start=1):
            numbered_actions.append({"step": idx, **act})

        stage_score = round_half_up(max(0.0, min(100.0, 100.0 - penalties)), 1)
        has_risk = any(c["status"] == "RISK" for c in checks)
        if has_risk or stage_score < 55.0:
            stage_status = "RISK"
        elif stage_score < 82.0 or any(c["status"] == "WARNING" for c in checks):
            stage_status = "ATTENTION"
        else:
            stage_status = "OPTIMAL"

        plant_age_years, year_suggestion, year_warning = self.check_planting_year_conflict(
            crop_id=crop_id,
            current_stage=stage,
            planting_year=planting_year,
            current_year=current_year,
        )
        if year_warning:
            warnings.append(year_warning)

        suggestion = year_suggestion if year_suggestion is not None else (
            self.suggest_stage_by_days(crop_id, stage, days_since_planting)
            if planting_year is None
            else None
        )

        failed_metrics = []
        for c in checks:
            if c["status"] in ("WARNING", "RISK"):
                if c["key"] == "ec" and ec_condition == "LOW_MINERAL_DISSOLVED":
                    metric_label_vi = "dinh dưỡng khoáng hòa tan thấp"
                else:
                    metric_label_vi = _FAILED_METRIC_LABELS_VI.get(c["key"], c["label_vi"])
                failed_metrics.append(
                    {
                        "key": c["key"],
                        "label_vi": metric_label_vi,
                        "status": c["status"],
                    }
                )

        sqi_f = _to_finite(hyd.get("sqi_score"))
        env_ctx = hyd.get("env_context") or {}
        ec_stress_cutoff = min(1500.0, ec_max)
        if ec >= ec_stress_cutoff or moisture < wp:
            soil_fertility_state = "STRESS_DEGRADED"
        elif sqi_f is not None and sqi_f < 45.0:
            soil_fertility_state = "LOW_SQI_POOR"
        elif 0 < ec < 250.0:
            soil_fertility_state = "HIGH_SQI_LOW_EC"
        elif sqi_f is not None and sqi_f >= 66.67:
            soil_fertility_state = "GOOD"
        else:
            soil_fertility_state = "MODERATE"

        diagnostic_facts = {
            "ec_condition": ec_condition,
            "moisture_condition": moisture_condition,
            "ph_condition": ph_condition,
            "thermal_condition": thermal_condition,
            "npk_locked": npk_locked,
            "npk_lock_reason_codes": npk_lock_reason_codes,
            "soil_fertility_state": soil_fertility_state,
            "soil_texture_source": str(env_ctx.get("texture_source") or "soilgrids_0p05"),
            "soil_texture_override": env_ctx.get("soil_texture_override"),
        }

        return {
            "analyzer_version": self.version,
            "crop_id": prof["crop_id"],
            "crop_vi": crop_vi,
            "crop_traits": traits,
            "growth_stage": stage,
            "growth_stage_vi": stage_vi,
            "growth_stage_short_vi": str(stage_meta["short_label_vi"]),
            "stage_score": stage_score,
            "stage_status": stage_status,
            "stage_status_vi": _STAGE_STATUS_LABELS_VI[stage_status],
            "care_focus_vi": prof["care_focus_vi"],
            "allow_saturated_moisture": allow_sat,
            "paw_pct": paw_pct,
            "target_moisture_min_pct": target_m_min,
            "target_moisture_max_pct": target_m_max,
            "target_moisture_label_vi": target_moisture_label_vi,
            "target_ph_min": prof["ph_min"],
            "target_ph_max": prof["ph_max"],
            "target_temp_min": t_min,
            "target_temp_max": t_max,
            "target_ec_warn_us": ec_warn,
            "target_ec_max_us": ec_max,
            "n_max_mgkg": n_max_mgkg,
            "npk_is_lab_verified": bool(has_lab_npk),
            "npk_locked": npk_locked,
            "npk_lock_reason_vi": npk_lock_reason_vi,
            "failed_metrics": failed_metrics,
            "diagnostic_facts": diagnostic_facts,
            "planting_year": int(planting_year) if planting_year is not None else None,
            "plant_age_years": plant_age_years,
            "days_since_planting": days_since_planting,
            "stage_suggestion": suggestion,
            "parameter_checks": checks,
            "stage_warnings": warnings,
            "recommended_actions": numbered_actions,
            "npk_disclaimer_vi": self.npk_disclaimer_vi,
        }
