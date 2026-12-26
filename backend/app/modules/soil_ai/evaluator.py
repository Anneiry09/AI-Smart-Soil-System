"""
Module Đánh giá Sức khỏe Thổ nhưỡng và Khuyến nghị Cây trồng (Soil AI Evaluator).
Tích hợp 100% zero-pickle (artifacts/v2/):
- Lớp 0: Lọc lỗi phần cứng cảm biến RS485 & giá trị NaN/Infinity
- Model 2A (Sensor Guard v1.1 - XGBoost .ubj): Kiểm định chuỗi 10 mẫu thô phát hiện ngoài không khí / ngập nước / treo cảm biến
- Model 2B (Soil Quality & Pedotransfer v1.1 - XGBoost .ubj): Phân loại cơ giới USDA 12 lớp, thủy lý FC/WP/AWC/MADP, SQI (0-100) & TreeSHAP gốc
- Model 1 (Crop SDM v1.2 - 29 XGBoost .ubj): Gợi ý Top 5 cây trồng theo vùng sinh thái Việt Nam/Đông Nam Á (ghi đè pH thực địa)
- Đánh giá 4 Trụ cột Thổ nhưỡng (Lý tính, Hóa tính, Độ mặn, Dinh dưỡng), Soil Profile & Phác đồ hành động khử mâu thuẫn
"""

from __future__ import annotations
import os
import logging
import math
import threading
from datetime import datetime
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple
import numpy as np

from app.modules.soil_ai.stage_agronomy import (
    StageAgronomyAnalyzer,
    normalize_growth_stage,
)
from app.modules.soil_ai.v2_engine import SoilV2Engine, classify_sqi_tier, round_half_up

logger = logging.getLogger("soil_ai.evaluator")

V2_HEALTH_LABELS_VI: Dict[str, str] = {
    "KEM": "Đất kém dinh dưỡng – Cần cải tạo",
    "TRUNG_BINH": "Đất trung bình – Cần bổ sung cân đối",
    "TOT": "Đất phì nhiêu tốt",
}

SENSOR_GUARD_NOTES_VI: Dict[str, str] = {
    "VALID_SOIL": "Chỉ số cảm biến & chuỗi mẫu đất ổn định",
    "IN_AIR": "Cảnh báo Sensor Guard: Đầu dò nghi đang ở ngoài không khí / chưa cắm ngập đất",
    "WATER_OR_FAULT": "Cảnh báo Sensor Guard: Nghi ngập nước bão hòa hoặc lỗi tiếp xúc đầu dò",
    "DRIFT_OR_STUCK_SENSOR": "Cảnh báo Sensor Guard: Tín hiệu cảm biến bị đứng (stuck) hoặc trôi bất thường",
}

# Feature human-readable Vietnamese names
FEATURE_NAMES_VI: Dict[str, str] = {
    "n": "Hàm lượng Đạm (N)",
    "p": "Hàm lượng Lân (P)",
    "k": "Hàm lượng Kali (K)",
    "ph": "Độ chua pH",
    "ec": "Độ dẫn điện EC (độ mặn)",
    "moisture": "Độ ẩm đất",
    "temperature": "Nhiệt độ đất",
    "humidity": "Độ ẩm không khí",
    "rainfall": "Lượng mưa",
    "npk_total": "Tổng dinh dưỡng NPK",
    "n_p_ratio": "Tỉ lệ Đạm / Lân (N/P)",
    "n_k_ratio": "Tỉ lệ Đạm / Kali (N/K)",
    "p_k_ratio": "Tỉ lệ Lân / Kali (P/K)",
    "ph_dev_optimal": "Độ lệch pH so với chuẩn 6.5",
    "is_acidic_flag": "Chỉ dấu đất chua (pH < 6.0)",
    "ec_npk_ratio": "Tỉ lệ độ mặn EC / NPK",
}


class SoilAIEvaluator:
    _instance: Optional[SoilAIEvaluator] = None
    _lock: threading.Lock = threading.Lock()

    def __init__(self, artifacts_dir: Optional[str] = None):
        """Khởi tạo và nạp zero-pickle SoilV2Engine từ thư mục artifacts/v2/."""
        if artifacts_dir is None:
            artifacts_dir = os.path.join(os.path.dirname(__file__), "artifacts")
        self.artifacts_dir: str = artifacts_dir

        self.model_a: Any = None
        self.iforest: Any = None
        self.meta_a: Dict[str, Any] = {}

        self.model_b: Any = None
        self.meta_b: Dict[str, Any] = {}

        self.tree_explainer: Any = None
        self.v2_engine: Optional[SoilV2Engine] = None
        self._load_artifacts()

    @classmethod
    def get_instance(cls, artifacts_dir: Optional[str] = None) -> SoilAIEvaluator:
        """Singleton instance getter (thread-safe)."""
        if cls._instance is None:
            with cls._lock:
                if cls._instance is None:
                    cls._instance = SoilAIEvaluator(artifacts_dir)
        return cls._instance

    def _load_artifacts(self) -> None:
        """Nạp zero-pickle SoilV2Engine từ artifacts/v2/ (Model 1 v1.2 + Model 2 v1.1)."""
        base = Path(self.artifacts_dir)
        v2_dir = base if (base / "soil_data" / "metadata_soil_model.json").is_file() else (base / "v2")
        if not (
            (v2_dir / "soil_data" / "metadata_soil_model.json").is_file()
            and (v2_dir / "crop_sdm" / "metadata_crop_sdm.json").is_file()
        ):
            raise FileNotFoundError(
                f"Không tìm thấy bộ artifact zero-pickle v2 tại {v2_dir}. "
                "Vui lòng đảm bảo artifacts/v2/crop_sdm và artifacts/v2/soil_data đã được đóng gói."
            )

        self.v2_engine = SoilV2Engine.get_instance(v2_dir)
        # Backwards-compatible health/status attributes backed directly by zero-pickle v2 boosters
        self.model_a = self.v2_engine.sqi_field_booster
        self.model_b = self.v2_engine.crop_boosters
        self.iforest = self.v2_engine.sensor_guard_booster
        self.tree_explainer = "xgboost_pred_contribs"
        self.meta_a = {
            "model_version": self.v2_engine.soil_model_version,
            "classes": ["KEM", "TRUNG_BINH", "TOT"],
            "sensor_guard_classes": list(self.v2_engine.sensor_guard_classes),
            "label_vi": dict(V2_HEALTH_LABELS_VI),
        }
        self.meta_b = {
            "model_version": self.v2_engine.crop_model_version,
            "classes": list(self.v2_engine.crop_ids),
        }

    @staticmethod
    def _resolve_ph_bounds(stage_analysis: Optional[Dict[str, Any]] = None) -> Tuple[float, float, float, float]:
        """
        Nguồn chân lý duy nhất cho ngưỡng pH trên toàn bộ hệ thống (Banner, 4 Trụ cột, Soil Profile):
        Trả về (ph_opt_min, ph_opt_max, ph_acute_min, ph_acute_max).
        - Nếu có cây + giai đoạn (Tầng 3): dùng đúng dải tối ưu của cây đó.
        - Nếu là đất trống nhiệt đới VN: 5.5–7.0 là Tối ưu, < 5.0 hoặc > 7.8 là Nguy hiểm.
        """
        if stage_analysis is not None:
            opt_min = float(stage_analysis.get("target_ph_min", 5.5))
            opt_max = float(stage_analysis.get("target_ph_max", 7.0))
        else:
            opt_min, opt_max = 5.5, 7.0
        acute_min = min(5.0, round(opt_min - 0.5, 2))
        acute_max = max(7.8, round(opt_max + 0.6, 2))
        return opt_min, opt_max, acute_min, acute_max

    @staticmethod
    def check_hardware_error(
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        n: Optional[float] = None,
        p: Optional[float] = None,
        k: Optional[float] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Lớp 0: Lọc lỗi phần cứng RS485 và cảm biến vật lý (tập trung 4 kênh vật lý thật).
        """
        faults: List[str] = []
        required_channels = (
            ("Độ ẩm (moisture)", moisture),
            ("Nhiệt độ (temperature)", temperature),
            ("Độ dẫn điện (ec)", ec),
            ("Độ pH (ph)", ph),
        )
        optional_channels = (
            ("Đạm (N)", n),
            ("Lân (P)", p),
            ("Kali (K)", k),
        )
        for fname, fval in required_channels:
            try:
                num_val = float(fval)
            except (TypeError, ValueError):
                faults.append(f"{fname} không phải số hợp lệ")
                continue
            if not math.isfinite(num_val):
                faults.append(f"{fname} có giá trị không hữu hạn (NaN/Infinity)")
        for fname, fval in optional_channels:
            if fval is None:
                continue
            try:
                num_val = float(fval)
            except (TypeError, ValueError):
                faults.append(f"{fname} không phải số hợp lệ")
                continue
            if not math.isfinite(num_val):
                faults.append(f"{fname} có giá trị không hữu hạn (NaN/Infinity)")
        if faults:
            return {
                "is_hardware_error": True,
                "status": "HARDWARE_ERROR",
                "fault_reasons": faults,
                "message": "Phát hiện giá trị cảm biến không hợp lệ (NaN/Infinity). Dữ liệu không đủ điều kiện phân tích AI.",
            }

        if temperature < 0.0 or temperature > 55.0:
            faults.append(f"Nhiệt độ đất ngoài biên vật lý nông nghiệp ({temperature:g}°C; hợp lệ 0–55°C)")
        if ec > 8000.0:
            faults.append(f"Độ dẫn điện EC ngoài biên vật lý đất canh tác ({ec:g} > 8000 µS/cm)")
        if ph < 2.5 or ph > 10.5:
            faults.append(f"Độ pH ngoài biên vật lý đất nông nghiệp ({ph:g}; hợp lệ 2.5–10.5)")
        if moisture < 5.0:
            faults.append(f"Độ ẩm đất thấp bất thường hoặc chưa cắm que ({moisture:g}% < 5%)")
        all_zero_npk = (
            n is not None and p is not None and k is not None
            and float(n) == 0.0 and float(p) == 0.0 and float(k) == 0.0
        )
        if ec == 0 and (all_zero_npk or ph == 0):
            faults.append("Chỉ số EC và tín hiệu đầu dò đều bằng 0 (nghi ngờ đứt cáp RS485 hoặc mất nguồn)")

        if faults:
            return {
                "is_hardware_error": True,
                "status": "HARDWARE_ERROR",
                "fault_reasons": faults,
                "message": "Phát hiện lỗi phần cứng / cảm biến RS485. Dữ liệu không đủ điều kiện phân tích AI."
            }
        return None

    def _compute_influencing_factors(
        self,
        ph: float,
        ec: float,
        moisture: float,
        temperature: float,
        soil_hydraulics: Optional[Dict[str, Any]] = None,
        stage_analysis: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Tính đóng góp nông học bổ sung thuần túy từ 4 kênh vật lý thật (Ẩm, Nhiệt, pH, EC).
        KHÔNG sử dụng chỉ số N-P-K nội suy từ EC của cảm biến RS485.
        """
        candidates: List[Tuple[str, float, str]] = []
        ph_opt_min, ph_opt_max, ph_acute_min, ph_acute_max = self._resolve_ph_bounds(stage_analysis)

        # 1. EC (Độ mặn / ion khoáng hòa tan)
        if ec >= 2000.0:
            dev = -round((ec - 1000.0) / 800.0, 2)
            candidates.append(("ec", dev, "Tiêu cực (Độ mặn rất cao, kéo giảm điểm)"))
        elif ec >= 1500.0:
            dev = -round((ec - 1000.0) / 1000.0, 2)
            candidates.append(("ec", dev, "Tiêu cực (Độ mặn tăng cao)"))
        elif ec < 300.0 and ec > 0:
            dev = -round((300.0 - ec) / 300.0, 2)
            candidates.append(("ec", dev, "Tiêu cực (Đất nghèo ion khoáng hòa tan)"))
        else:
            candidates.append(("ec", +0.72, "Tích cực (Độ dẫn điện an toàn)"))

        # 2. pH (đồng bộ ngưỡng chuẩn duy nhất)
        ph_mid = 0.5 * (ph_opt_min + ph_opt_max)
        dev_ph = abs(ph - ph_mid)
        if ph < ph_acute_min:
            candidates.append(("ph", -round(dev_ph * 1.1, 2), "Tiêu cực (Đất chua mạnh/phèn, khóa rễ)"))
        elif ph < ph_opt_min:
            candidates.append(("ph", -round(dev_ph * 0.8, 2), "Tiêu cực (Đất hơi chua so với chuẩn)"))
        elif ph > ph_acute_max:
            candidates.append(("ph", -round(dev_ph * 1.1, 2), "Tiêu cực (Đất kiềm mạnh, kết tủa vi lượng)"))
        elif ph > ph_opt_max:
            candidates.append(("ph", -round(dev_ph * 0.8, 2), "Tiêu cực (Đất hơi kiềm)"))
        else:
            candidates.append(("ph", +0.85, "Tích cực (pH tối ưu cho hấp thu khoáng)"))

        # 3. Moisture (dùng ngưỡng FC/WP thật từ Model 2B hoặc mục tiêu Tầng 3)
        hyd = soil_hydraulics or {}
        wp = float(hyd.get("wp_vol_pct", 18.0))
        fc = float(hyd.get("fc_vol_pct", 36.0))
        allow_sat = bool((stage_analysis or {}).get("allow_saturated_moisture", False))
        if moisture < wp:
            candidates.append(("moisture", -round((wp - moisture + 5.0) / 15.0, 2), "Tiêu cực (Dưới điểm héo WP)"))
        elif (not allow_sat and moisture > max(fc + 15.0, 80.0)) or (allow_sat and moisture > 95.0):
            candidates.append(("moisture", -round((moisture - fc) / 25.0, 2), "Tiêu cực (Ngập úng vượt sức chứa ẩm FC)"))
        else:
            candidates.append(("moisture", +0.78, "Tích cực (Độ ẩm thuận lợi theo nền đất)"))

        # 4. Temperature
        if temperature > 35.0 or temperature < 15.0:
            candidates.append(("temperature", -0.65, "Tiêu cực (Nhiệt độ tầng rễ bất lợi)"))
        else:
            candidates.append(("temperature", +0.45, "Tích cực (Nhiệt độ tầng rễ ổn định)"))

        candidates.sort(key=lambda item: abs(item[1]), reverse=True)
        return [
            {
                "feature": feat,
                "name_vi": FEATURE_NAMES_VI.get(feat, feat),
                "shap_value": round(val, 2),
                "impact_weight": round(abs(val), 2),
                "direction": direction,
            }
            for feat, val, direction in candidates[:3]
        ]

    def evaluate_pillars(
        self,
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        soil_health_code: str,
        allow_saturated_moisture: bool = False,
        soil_hydraulics: Optional[Dict[str, Any]] = None,
        stage_analysis: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Đánh giá 4 trụ cột thổ nhưỡng đồng bộ 100% với Model 2B (FC/WP/SQI) và Tầng 3 (nếu có):
        1. Lý tính (tách riêng đánh giá Độ ẩm & Nhiệt độ — không trộn chuỗi gây hiểu nhầm)
        2. Hóa tính (pH theo 1 bộ ngưỡng chuẩn duy nhất)
        3. Độ mặn (EC theo giai đoạn hoặc chuẩn chung)
        4. Độ phì nền đất (SQI / SOC / CEC từ Model 2B & EC — KHÔNG dùng N-P-K giả nội suy)
        """
        pillars = []
        hyd = soil_hydraulics or {}
        wp = float(hyd.get("wp_vol_pct", 18.0))
        fc = float(hyd.get("fc_vol_pct", 36.0))
        madp = float(hyd.get("madp_vol_pct", wp + 0.5 * max(fc - wp, 1.0)))

        # 1. Trụ cột Lý tính (TÁCH RIÊNG Ẩm & Nhiệt)
        sev_rank = {"TOT": 0, "CANH_BAO": 1, "NGUY_HIEM": 2}
        if stage_analysis is not None:
            m_chk = next((c for c in stage_analysis.get("parameter_checks", []) if c["key"] == "moisture_paw"), None)
            t_min = float(stage_analysis.get("target_temp_min", 18.0))
            t_max = float(stage_analysis.get("target_temp_max", 33.0))
            if m_chk is not None:
                st_map = {"OPTIMAL": "TOT", "WARNING": "CANH_BAO", "RISK": "NGUY_HIEM"}
                m_status = st_map.get(m_chk["status"], "TOT")
                if m_status == "TOT":
                    m_part = f"Độ ẩm đạt chuẩn giai đoạn ({moisture:.1f}%)"
                elif moisture < float(stage_analysis.get("target_moisture_min_pct", wp)):
                    m_part = f"Độ ẩm thấp hơn mục tiêu giai đoạn ({moisture:.1f}%)"
                else:
                    m_part = f"Độ ẩm cao hơn mục tiêu giai đoạn ({moisture:.1f}%)"
            else:
                m_status, m_part = "TOT", f"Độ ẩm {moisture:.1f}%"
        else:
            t_min, t_max = 18.0, 33.0
            if moisture < wp:
                m_status = "NGUY_HIEM"
                m_part = f"Độ ẩm dưới điểm héo WP ({moisture:.1f}% < {wp:.1f}%)"
            elif (not allow_saturated_moisture and moisture > max(fc + 15.0, 80.0)) or (
                allow_saturated_moisture and moisture > 95.0
            ):
                m_status = "NGUY_HIEM"
                m_part = f"Đất ngập úng vượt xa sức chứa ẩm FC ({moisture:.1f}%)"
            elif moisture < madp:
                m_status = "CANH_BAO"
                m_part = f"Đất hơi thiếu ẩm (dưới ngưỡng tưới MADP {madp:.1f}%)"
            elif not allow_saturated_moisture and moisture > fc + 3.0:
                m_status = "CANH_BAO"
                m_part = f"Đất hơi dư ẩm (vượt sức chứa ẩm FC {fc:.1f}%)"
            else:
                m_status = "TOT"
                m_part = (
                    f"Độ ẩm ngập nông phù hợp ({moisture:.1f}%)"
                    if (allow_saturated_moisture and moisture > fc)
                    else f"Độ ẩm thuận lợi theo nền đất (FC {fc:.1f}%/WP {wp:.1f}%)"
                )

        if temperature < t_min - 4.0 or temperature > t_max + 4.0:
            t_status = "NGUY_HIEM"
            t_part = f"nhiệt độ tầng rễ bất lợi ({temperature:.1f}°C)"
        elif temperature < t_min:
            t_status = "CANH_BAO"
            t_part = f"nhiệt độ đất hơi thấp ({temperature:.1f}°C < {t_min:.0f}°C)"
        elif temperature > t_max:
            t_status = "CANH_BAO"
            t_part = f"nhiệt độ đất hơi cao ({temperature:.1f}°C > {t_max:.0f}°C)"
        else:
            t_status = "TOT"
            t_part = f"nhiệt độ đất ổn định ({temperature:.1f}°C)"

        phys_status = m_status if sev_rank[m_status] >= sev_rank[t_status] else t_status
        phys_status_vi = "Nguy hiểm" if phys_status == "NGUY_HIEM" else ("Cảnh báo" if phys_status == "CANH_BAO" else "Ổn định")
        phys_note = f"{m_part}; {t_part}"

        pillars.append({
            "key": "physical",
            "title": "Lý tính (Ẩm & Nhiệt)",
            "status": phys_status,
            "status_vi": phys_status_vi,
            "value_text": f"{moisture:.1f}% • {temperature:.1f}°C",
            "short_note": phys_note
        })

        # 2. Trụ cột Hóa tính (pH theo 1 ngưỡng chuẩn duy nhất)
        ph_opt_min, ph_opt_max, ph_acute_min, ph_acute_max = self._resolve_ph_bounds(stage_analysis)
        if ph < ph_acute_min or ph > ph_acute_max:
            chem_status = "NGUY_HIEM"
            chem_status_vi = "Nguy hiểm"
            chem_note = f"pH {ph:.2f} lệch sâu khỏi ngưỡng ({ph_opt_min:.1f}–{ph_opt_max:.1f}), khóa hấp thu dưỡng chất"
        elif ph < ph_opt_min or ph > ph_opt_max:
            chem_status = "CANH_BAO"
            chem_status_vi = "Cảnh báo"
            dir_vi = "hơi chua" if ph < ph_opt_min else "hơi kiềm"
            chem_note = f"Đất {dir_vi} so với dải tối ưu ({ph_opt_min:.1f}–{ph_opt_max:.1f})"
        else:
            chem_status = "TOT"
            chem_status_vi = "Ổn định"
            chem_note = f"pH tối ưu ({ph_opt_min:.1f}–{ph_opt_max:.1f}) cho rễ hấp thu khoáng chất"

        pillars.append({
            "key": "chemical_ph",
            "title": "Hóa tính (Độ pH)",
            "status": chem_status,
            "status_vi": chem_status_vi,
            "value_text": f"pH {ph:.2f}",
            "short_note": chem_note
        })

        # 3. Trụ cột Độ mặn (EC — đồng bộ ngưỡng Tầng 3 nếu có)
        ec_warn = float(stage_analysis.get("target_ec_warn_us", 1500.0)) if stage_analysis else 1500.0
        ec_max = float(stage_analysis.get("target_ec_max_us", 2000.0)) if stage_analysis else 2000.0
        if ec >= ec_max:
            ec_status = "NGUY_HIEM"
            ec_status_vi = "Nguy hiểm"
            ec_note = f"EC vượt ngưỡng an toàn ({ec_max:.0f} µS/cm), nguy cơ sốc muối & cháy rễ"
        elif ec >= ec_warn:
            ec_status = "CANH_BAO"
            ec_status_vi = "Cảnh báo"
            ec_note = f"Muối hòa tan tiệm cận trần ({ec_warn:.0f}–{ec_max:.0f} µS/cm), tránh bón phân đặc"
        elif 0 < ec < 250.0:
            ec_status = "CANH_BAO"
            ec_status_vi = "Cảnh báo"
            ec_note = "Độ dẫn điện thấp, dung dịch đất nghèo ion khoáng hòa tan"
        else:
            ec_status = "TOT"
            ec_status_vi = "Ổn định"
            ec_note = f"Độ dẫn điện an toàn (< {ec_warn:.0f} µS/cm), cây hút nước và khoáng thuận lợi"

        pillars.append({
            "key": "salinity_ec",
            "title": "Độ mặn (EC)",
            "status": ec_status,
            "status_vi": ec_status_vi,
            "value_text": f"{ec:.0f} µS/cm",
            "short_note": ec_note
        })

        # 4. Trụ cột Độ phì nền đất (CHỈ đánh giá theo SQI/SOC/CEC nền & áp lực muối EC — tách khỏi health_score tổng Tầng 3)
        sqi_val = hyd.get("sqi_score")
        soc_val = hyd.get("soc_gkg")
        cec_val = hyd.get("cec_cmolkg")
        if ec >= ec_max or ec > 1500.0:
            fert_status = "NGUY_HIEM"
            fert_status_vi = "Nguy hiểm"
            fert_note = (
                f"Tích tụ muối khoáng cao (EC {ec:.0f} µS/cm) gây cản trở rễ hấp thu dinh dưỡng dù nền hữu cơ còn tốt"
            )
        elif sqi_val is not None:
            sqi_f = float(sqi_val)
            tier_info = classify_sqi_tier(sqi_f)
            fert_status = tier_info["pillar_status"]
            fert_status_vi = tier_info["pillar_status_vi"]
            if fert_status == "TOT":
                fert_note = "Chất lượng nền đất (SQI/SOC/CEC) tốt cho giữ ẩm và trao đổi dinh dưỡng"
            elif fert_status == "CANH_BAO":
                fert_note = (
                    "Chất lượng nền đất (SQI) ở mức trung bình và dung dịch đất nghèo ion khoáng hòa tan"
                    if (0 < ec < 250.0)
                    else "Chất lượng nền đất (SQI) ở mức trung bình, nên bổ sung hữu cơ và cải tạo yếu tố giới hạn"
                )
            else:
                fert_note = "Chỉ số chất lượng nền đất SQI thấp (< 45/100), cần cải tạo nền hữu cơ và xử lý yếu tố giới hạn"
        elif 0 < ec < 250.0:
            fert_status = "CANH_BAO"
            fert_status_vi = "Cảnh báo"
            fert_note = "Độ dẫn điện thấp, dung dịch đất nghèo ion khoáng hòa tan"
        else:
            fert_status = "TOT"
            fert_status_vi = "Ổn định"
            fert_note = "Chất lượng nền đất (SQI/SOC/CEC) tốt cho giữ ẩm và trao đổi dinh dưỡng"

        if sqi_val is not None and soc_val is not None:
            fert_val_text = f"SQI {float(sqi_val):.0f}/100 • SOC {float(soc_val):.1f} g/kg"
            if cec_val is not None:
                fert_val_text += f" • CEC {float(cec_val):.1f}"
        else:
            fert_val_text = f"EC {ec:.0f} µS/cm"

        pillars.append({
            "key": "nutrition_npk",
            "title": "Độ phì nền (SQI & Hữu cơ)",
            "status": fert_status,
            "status_vi": fert_status_vi,
            "value_text": fert_val_text,
            "short_note": fert_note
        })

        return pillars

    def classify_soil_profile(
        self,
        moisture: float,
        ec: float,
        ph: float,
        soil_health_code: str,
        soil_hydraulics: Optional[Dict[str, Any]] = None,
        stage_analysis: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Gợi ý nhóm đặc tính thổ nhưỡng từ 4 kênh vật lý thật + Model 2B (KHÔNG dùng NPK RS485 nội suy).
        Phân loại badge pH theo thang hóa tính đất khách quan (Fix #5 & #6):
        <4.5 Chua nặng (Chua phèn nặng nếu vùng trũng elev_m <= 15m hoặc EC >= 1000) | 4.5-<5.5 Đất chua |
        5.5-<6.5 Đất chua nhẹ | 6.5-7.5 Đất trung tính | >7.5-8.0 Đất kiềm nhẹ | >8.0 Đất kiềm mạnh.
        """
        tags: List[str] = []
        warnings_list: List[str] = []
        hyd = soil_hydraulics or {}
        env_ctx = hyd.get("env_context") or {}
        elev_m = env_ctx.get("elev_m")
        wp = float(hyd.get("wp_vol_pct", 18.0))
        fc = float(hyd.get("fc_vol_pct", 36.0))
        sqi_val = hyd.get("sqi_score")
        npk_lab_ok = bool(stage_analysis and stage_analysis.get("npk_is_lab_verified"))
        allow_sat = bool((stage_analysis or {}).get("allow_saturated_moisture", False))
        stage_ec_max = (stage_analysis or {}).get("target_ec_max_us")
        ec_stress_cutoff = min(1500.0, float(stage_ec_max)) if stage_ec_max is not None else 1500.0

        if moisture < 15.0:
            warnings_list.append(
                f"Đất quá khô ({moisture:.1f}% < 15%), chỉ số EC dễ bị tụt ảo. "
                "Nên tưới ẩm nhẹ và chờ 5–10 phút rồi đo lại."
            )
        elif moisture > 85.0:
            warnings_list.append(
                f"Đất đang bão hòa nước ({moisture:.1f}% > 85%), nồng độ ion có thể bị pha loãng."
            )

        is_acid_sulfate_zone = (elev_m is not None and float(elev_m) <= 15.0) or (ec >= 1000.0)
        is_very_acidic = ph < 4.5
        is_acidic = 4.5 <= ph < 5.5
        is_mild_acidic = 5.5 <= ph < 6.5
        is_neutral = 6.5 <= ph <= 7.5
        is_alkaline_mild = 7.5 < ph <= 8.0
        is_alkaline_high = ph > 8.0

        is_saline = ec >= 2000.0
        is_high_salt = 1500.0 <= ec < 2000.0
        is_stress_degraded = (ec >= ec_stress_cutoff) or (moisture < wp)
        is_low_sqi = (not is_stress_degraded) and (
            (sqi_val is not None and float(sqi_val) < 45.0)
            or (sqi_val is None and soil_health_code == "KEM")
        )
        is_low_ec_solution = (
            (not is_stress_degraded)
            and (not is_low_sqi)
            and (0 < ec < 250.0)
            and not (npk_lab_ok and sqi_val is not None and float(sqi_val) >= 70.0)
        )

        if is_very_acidic:
            tags.append(
                f"Chua phèn nặng (pH {ph:.2f})" if is_acid_sulfate_zone else f"Chua nặng — Al³⁺ (pH {ph:.2f})"
            )
        elif is_acidic:
            tags.append(f"Đất chua (pH {ph:.2f})")
        elif is_mild_acidic:
            tags.append(f"Chua nhẹ (pH {ph:.2f})")
        elif is_alkaline_high:
            tags.append(f"Kiềm mạnh (pH {ph:.2f})")
        elif is_alkaline_mild:
            tags.append(f"Kiềm nhẹ (pH {ph:.2f})")

        if is_saline:
            tags.append(f"Nhiễm mặn / Dư muối ({ec:.0f} µS/cm)")
        elif is_high_salt:
            tags.append(f"Tích tụ muối khoáng cao ({ec:.0f} µS/cm)")

        if is_low_sqi:
            tags.append("Nghèo mùn / SQI thấp")
        elif is_low_ec_solution:
            tags.append("Dung dịch đất loãng khoáng hòa tan (EC thấp)")
        elif soil_health_code == "KEM" and is_stress_degraded:
            tags.append("Chất lượng đất suy giảm do stress mặn/hạn")
        if moisture < wp:
            tags.append(f"Khô hạn (< WP {wp:.0f}%)")
        elif (not allow_sat and moisture > max(fc + 15.0, 80.0)) or (allow_sat and moisture > 95.0):
            tags.append("Ngập úng")

        # Xếp loại nhóm đất chính theo hóa tính khách quan + mức ưu tiên rủi ro
        if is_very_acidic and is_saline:
            profile_code = "DAT_CHUA_MAN"
            profile_name = "Đất chua phèn mặn" if is_acid_sulfate_zone else "Đất chua nặng kèm nhiễm mặn"
            common_match = "Thường gặp ở đất phù sa ven biển, đất nhiễm phèn mặn hoặc tích tụ muối lâu ngày"
        elif is_very_acidic and is_acid_sulfate_zone:
            profile_code = "DAT_NGHI_PHEN"
            profile_name = "Đất chua phèn nặng"
            common_match = "Thường gặp ở vùng đất trũng đồng bằng (cao độ thấp) giàu tầng sinh phèn"
        elif is_saline:
            profile_code = "DAT_NHIEM_MAN"
            profile_name = "Đất nhiễm mặn / Dư thừa muối khoáng"
            common_match = "Thường gặp ở vùng xâm nhập mặn hoặc đất canh tác tích tụ muối phân hóa học"
        elif is_very_acidic:
            profile_code = "DAT_CHUA_MANH"
            profile_name = "Đất chua nặng (ngộ độc Al³⁺ & cố định Lân)"
            common_match = "Thường gặp ở đất đồi dốc, đất đỏ bazan hoặc đất xám bị rửa trôi kiềm lâu năm"
        elif is_alkaline_high:
            profile_code = "DAT_KIEM_CAO"
            profile_name = "Đất kiềm mạnh / Giàu vôi"
            common_match = "Thường gặp ở vùng đất đá vôi, đất khô hạn hoặc bón quá tay vôi/tro bếp"
        elif is_acidic:
            profile_code = "DAT_CHUA"
            profile_name = "Đất chua"
            common_match = "Phổ biến ở đất đồi trung du và đất đỏ bazan (phù hợp cây ưa chua như Chè, Dứa, Cao su; cần vôi hóa với cây ưa trung tính)"
        elif is_alkaline_mild:
            profile_code = "DAT_HOI_KIEM"
            profile_name = "Đất kiềm nhẹ"
            common_match = "Thường gặp ở đất phù sa giàu khoáng kiềm hoặc vùng ít mưa"
        elif is_mild_acidic and is_low_sqi:
            profile_code = "DAT_BAC_MAU_CHUA"
            profile_name = "Đất chua nhẹ – Bạc màu"
            common_match = "Thường gặp ở đất xám bạc màu, đất pha cát hoặc đất đồi nghèo mùn"
        elif is_mild_acidic:
            profile_code = "DAT_CHUA_NHE"
            profile_name = "Đất chua nhẹ"
            common_match = "Phổ biến ở đất đỏ bazan, đất phù sa cổ (thuận lợi cho đa số cây ăn trái và cây công nghiệp)"
        elif is_low_sqi:
            profile_code = "DAT_BAC_MAU"
            profile_name = "Đất bạc màu / Nghèo dinh dưỡng"
            common_match = "Thường gặp ở đất pha cát, thoát nước nhanh hoặc đất canh tác lâu chưa bồi bổ"
        elif is_neutral and (300.0 <= ec < 1500.0) and soil_health_code == "TOT":
            profile_code = "DAT_TRUNG_TINH_TOT"
            profile_name = "Đất trung tính – Giàu dinh dưỡng"
            common_match = "Tương đương nhóm đất thịt / đất phù sa màu mỡ, phù hợp đa số cây trồng"
        else:
            profile_code = "DAT_TRUNG_TINH_ON_DINH"
            profile_name = "Đất trung tính – Dinh dưỡng trung bình"
            common_match = "Đất canh tác phổ thông, chưa ghi nhận dấu hiệu chua mạnh hay nhiễm mặn"

        return {
            "profile_code": profile_code,
            "profile_name": profile_name,
            "common_match": common_match,
            "tags": tags,
            "measurement_warnings": warnings_list,
        }

    @staticmethod
    def _apply_physiological_post_filter(
        all_scored: List[Dict[str, Any]],
        *,
        ec: float,
        ph: float,
        env_context: Optional[Dict[str, Any]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Hậu xử lý sinh lý & địa hình/khí hậu (Biophysical Post-Filter) lên danh sách 29 cây của Model 1:
        - Điều chỉnh theo pH/EC thực đo từ `crop_stage_profiles.json`.
        - Điều chỉnh nhẹ theo đặc trưng thực từ `env_grid_vn_sea.npz` (`elev_m`, `bio6_c`, `bio12_mm`) + Crop Traits:
          * `waterlogging_sensitive` (Quế, Hồ tiêu, Sầu riêng, Bơ, Cà phê, Cao su, Chè) ở vùng trũng ẩm (`elev_m <= 15m` & `bio12 >= 1200mm`).
          * `cold_sensitive` (Thanh long, Dừa, Cao su, Điều) ở vùng mùa đông lạnh (`bio6_c < 15.0°C`).
        - Sắp xếp giảm dần đơn điệu theo `suitability_score` (`confidence_percent`) để `#1 >= #2 >= #3`.
        """
        analyzer = StageAgronomyAnalyzer.get_instance()
        env_c = env_context or {}
        elev_m = env_c.get("elev_m")
        bio6_c = env_c.get("bio6_c")
        bio12_mm = env_c.get("bio12_mm")
        adjusted_tuples: List[Tuple[float, float, float, str, Dict[str, Any]]] = []

        for item in all_scored:
            cid = str(item["crop_id"])
            raw_score = float(item.get("ecological_raw_score", item["suitability_score"]))
            prof = analyzer.resolve_stage_profile(cid, "vegetative")
            traits = prof.get("traits") or {}
            c_ph_min = float(prof["ph_min"])
            c_ph_max = float(prof["ph_max"])
            c_ec_warn = float(prof["ec_warn_us"])
            c_ec_max = float(prof["ec_max_us"])

            if c_ph_min <= ph <= c_ph_max:
                ph_factor = 1.0
            else:
                dist_ph = (c_ph_min - ph) if ph < c_ph_min else (ph - c_ph_max)
                ph_factor = max(0.25, 1.0 - 0.28 * dist_ph)

            if ec <= c_ec_warn:
                ec_factor = 1.0
            elif ec <= c_ec_max:
                ec_factor = 1.0 - 0.28 * ((ec - c_ec_warn) / max(c_ec_max - c_ec_warn, 1.0))
            else:
                ec_factor = max(0.20, 0.72 - 0.45 * ((ec - c_ec_max) / max(c_ec_max, 500.0)))

            # Hậu kiểm địa hình/khí hậu dựa trên biến thật của env_grid_vn_sea.npz (KHÔNG hardcode lat/lon)
            topo_factor = 1.0
            if (
                traits.get("waterlogging_sensitive")
                and elev_m is not None
                and float(elev_m) <= 15.0
                and (bio12_mm is None or float(bio12_mm) >= 1200.0)
            ):
                if traits.get("harvest_organ") != "sweet_fruit":
                    topo_factor = 0.45 + 0.55 * (max(0.0, float(elev_m)) / 15.0)
                else:
                    topo_factor = 0.55 + 0.45 * (max(0.0, float(elev_m)) / 15.0)

            cold_factor = 1.0
            if traits.get("cold_sensitive") and bio6_c is not None and float(bio6_c) < 15.0:
                cold_factor = max(0.35, 1.0 - 0.14 * (15.0 - float(bio6_c)))

            phys_factor = ph_factor * ec_factor * topo_factor * cold_factor
            adj_score = max(0.0, min(1.0, raw_score * phys_factor))
            thr = float(item["suitability_threshold"])
            if adj_score >= min(0.95, thr + 0.10):
                rec_tier = "HIGH_SUITABILITY"
                tier_vi = "Phù hợp rất tốt"
            elif adj_score >= thr:
                rec_tier = "MODERATE_SUITABILITY"
                tier_vi = "Phù hợp mức khá"
            else:
                rec_tier = "LOW_SUITABILITY"
                tier_vi = "Cần cải tạo đất thêm"
            recommended = bool(adj_score >= thr)
            margin = adj_score - thr

            updated = {
                **item,
                "ecological_raw_score": round_half_up(raw_score, 6),
                "suitability_score": round_half_up(adj_score, 6),
                "confidence_percent": round_half_up(adj_score * 100.0, 1),
                "suitability_margin": round_half_up(margin, 4),
                "recommended": recommended,
                "recommendation_tier": rec_tier,
                "tier_label_vi": tier_vi,
                "physiological_factor": round_half_up(phys_factor, 4),
            }
            adjusted_tuples.append(
                (adj_score, float(updated["ecological_lift"]), float(updated["probability"]), cid, updated)
            )

        # Sắp xếp giảm dần theo suitability_score (confidence_percent) -> đảm bảo #1 >= #2 >= #3
        adjusted_tuples.sort(key=lambda t: (-t[0], -t[1], -t[2], t[3]))
        return [entry[4] for entry in adjusted_tuples]

    @staticmethod
    def _build_target_crop_advisory(
        target_crop: Optional[Dict[str, Any]],
        *,
        risk_level: str,
        crop_prerequisite_note: Optional[str],
        stage_analysis: Optional[Dict[str, Any]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Đồng bộ advisory_vi của cây đang trồng [G2-3, G3-2]: phản ánh động failed_metrics ở cả MEDIUM lẫn HIGH/CRITICAL."""
        if target_crop is None:
            return None
        name_vi = str(target_crop["crop_vi"])
        pct = float(target_crop["confidence_percent"])
        raw_score = float(target_crop.get("ecological_raw_score", target_crop["suitability_score"]))
        raw_pct = round_half_up(raw_score * 100.0, 1)
        rec_tier = str(target_crop["recommendation_tier"])
        failed_labels = [
            str(m.get("label_vi"))
            for m in ((stage_analysis or {}).get("failed_metrics") or [])
            if m.get("label_vi")
        ]
        failed_str = ", ".join(failed_labels)

        if risk_level in ("HIGH", "CRITICAL"):
            if raw_score >= 0.55:
                advisory = (
                    f"Vùng khí hậu có tiềm năng sinh thái cho cây {name_vi} (nền sinh thái {raw_pct:.1f}%, "
                    f"sau điều chỉnh đất thực đo còn {pct:.1f}%), NHƯNG hiện đang có sự cố đất mức {risk_level}. "
                    "Ưu tiên xử lý khẩn cấp theo phác đồ bên dưới trước khi bón phân hay chăm sóc tiếp."
                )
            else:
                advisory = (
                    f"Vùng khí hậu hiện có mức phù hợp nền thấp cho cây {name_vi} (nền sinh thái {raw_pct:.1f}%, "
                    f"sau điều chỉnh đất thực đo còn {pct:.1f}%), đồng thời đang có sự cố đất mức {risk_level}. "
                    "Ưu tiên xử lý khẩn cấp theo phác đồ bên dưới trước khi bón phân hay chăm sóc tiếp."
                )
        elif failed_str:
            if rec_tier == "HIGH_SUITABILITY":
                advisory = (
                    f"Vùng đất phù hợp rất tốt cho cây {name_vi} ({pct:.1f}%), "
                    f"tuy nhiên hiện cần điều chỉnh {failed_str} theo phác đồ bên dưới trước khi chăm sóc tiếp."
                )
            elif rec_tier == "MODERATE_SUITABILITY":
                advisory = (
                    f"Đất hiện tại đạt mức khá cho cây {name_vi} ({pct:.1f}%), "
                    f"nhưng cần điều chỉnh {failed_str} theo phác đồ bên dưới."
                )
            else:
                advisory = (
                    f"Mức phù hợp hiện tại cho cây {name_vi} còn thấp ({pct:.1f}%). "
                    f"Ưu tiên xử lý {failed_str} theo phác đồ bên dưới trước khi bón phân đậm đặc."
                )
        elif rec_tier == "HIGH_SUITABILITY":
            advisory = (
                f"Điều kiện thổ nhưỡng hiện tại rất thuận lợi cho cây {name_vi} ({pct:.1f}%). "
                "Duy trì độ ẩm và chế độ bón phân cân đối."
            )
        elif rec_tier == "MODERATE_SUITABILITY":
            advisory = (
                f"Đất hiện tại đạt mức khá cho cây {name_vi} ({pct:.1f}%). "
                "Theo dõi thêm các chỉ số thổ nhưỡng và bổ sung hữu cơ định kỳ."
            )
        else:
            advisory = (
                f"Mức phù hợp hiện tại cho cây {name_vi} còn thấp ({pct:.1f}%). "
                "Ưu tiên cải tạo các yếu tố giới hạn thổ nhưỡng theo phác đồ bên dưới trước khi bón phân đậm đặc."
            )
        return {**target_crop, "advisory_vi": advisory}

    def synthesize_diagnosis_and_action_plan(
        self,
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        soil_health_code: str,
        health_score: float,
        soil_hydraulics: Optional[Dict[str, Any]] = None,
        stage_analysis: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Tầng Chẩn Đoán Tổng Hợp — Hazard Queue + Conflict Resolver (100% đồng bộ giữa Backend Python và Sandbox JS):
        - Dùng ngưỡng EC động của cây/giai đoạn (ec >= target_ec_max_us) thay vì ngưỡng cứng 2000.
        - Gom đồng thời mọi hiểm họa (salinity, drought, waterlogging, ph_acid, ph_alkaline, heat_stress, cold_stress, npk_excess)
          và giải quyết xung đột theo category (mỗi category tối đa 1 bước, không lặp bước tưới hay đá nhau giữa tưới/ngưng tưới).
        """
        hyd = soil_hydraulics or {}
        env_ctx = hyd.get("env_context") or {}
        elev_m = env_ctx.get("elev_m")
        wp = float(hyd.get("wp_vol_pct", 20.0))
        fc = float(hyd.get("fc_vol_pct", 36.0))
        ph_opt_min, ph_opt_max, ph_acute_min, ph_acute_max = self._resolve_ph_bounds(stage_analysis)
        allow_sat = bool((stage_analysis or {}).get("allow_saturated_moisture", False))
        analyzer = StageAgronomyAnalyzer.get_instance()
        traits = dict((stage_analysis or {}).get("crop_traits") or analyzer.resolve_crop_traits(None))
        is_flooded_paddy = traits.get("water_regime") == "flooded_paddy"
        is_acid_sulfate_zone = (elev_m is not None and float(elev_m) <= 15.0) or (ec >= 1000.0)
        crop_vi_ctx = str((stage_analysis or {}).get("crop_vi") or "cây trồng")
        stage_vi_ctx = str((stage_analysis or {}).get("growth_stage_vi") or "canh tác")

        ec_limit = float(stage_analysis["target_ec_max_us"]) if stage_analysis else 2000.0
        ec_warn = float(stage_analysis["target_ec_warn_us"]) if stage_analysis else 1500.0
        t_min = float(stage_analysis["target_temp_min"]) if stage_analysis else 18.0
        t_max = float(stage_analysis["target_temp_max"]) if stage_analysis else 33.0
        target_m_min = float(stage_analysis["target_moisture_min_pct"]) if stage_analysis else round_half_up(wp + 0.5 * max(fc - wp, 1.0), 1)
        target_m_max = float(stage_analysis["target_moisture_max_pct"]) if stage_analysis else round_half_up(fc, 1)

        has_salinity = (ec >= ec_limit) or (not is_flooded_paddy and ec >= 2000.0) or (is_flooded_paddy and ec >= 3000.0)
        has_severe_salinity = ec >= max(2500.0, ec_limit * 1.4)
        has_ph_acid = ph < ph_acute_min
        has_ph_alkaline = ph > ph_acute_max
        has_drought = moisture < wp
        has_waterlogging = (not allow_sat and moisture > max(fc + 15.0, 80.0)) or (allow_sat and moisture > 95.0)
        has_excess_wet_fc = (not allow_sat) and (moisture > fc + 5.0)
        has_heat_stress = temperature > max(35.0, t_max + 3.0) or (temperature - t_max >= 4.0)
        has_cold_stress = temperature < min(15.0, t_min - 4.0) or (t_min - temperature >= 4.0)
        npk_chk = next(
            (c for c in (stage_analysis or {}).get("parameter_checks", []) if c.get("key") == "npk_balance"),
            None,
        )
        has_npk_excess = bool(npk_chk and npk_chk.get("status") == "RISK" and not (stage_analysis or {}).get("npk_locked"))

        def add_thermal_intervention(severe: bool = True) -> None:
            intent = "thermal_heat" if has_heat_stress else "thermal_cold"
            iv = analyzer.select_intervention(intent, traits)
            if iv is None:
                return
            t_key = "title_severe_vi" if severe else "title_mild_vi"
            d_key = "detail_severe_vi" if severe else "detail_mild_vi"
            add_step(
                "thermal",
                "KHAN_CAP" if severe else "THEO_DOI",
                "Khẩn cấp" if severe else "Theo dõi",
                iv[t_key].format(temp=temperature, t_min=t_min, t_max=t_max, crop_vi=crop_vi_ctx, stage_vi=stage_vi_ctx.lower()),
                iv[d_key].format(temp=temperature, t_min=t_min, t_max=t_max, crop_vi=crop_vi_ctx, stage_vi=stage_vi_ctx.lower()),
            )

        active_hazards: List[str] = []
        if has_salinity:
            active_hazards.append("salinity")
        if has_ph_acid:
            active_hazards.append("ph_acid")
        if has_ph_alkaline:
            active_hazards.append("ph_alkaline")
        if has_drought:
            active_hazards.append("drought")
        if has_waterlogging:
            active_hazards.append("waterlogging")
        if has_heat_stress:
            active_hazards.append("heat_stress")
        if has_cold_stress:
            active_hazards.append("cold_stress")
        if has_npk_excess:
            active_hazards.append("npk_excess")

        # Hazard queue helper: mỗi category tối đa 1 bước, tránh trùng bước tưới hoặc mâu thuẫn tưới/ngưng tưới
        used_categories: set[str] = set()
        queued_steps: List[Dict[str, Any]] = []

        def add_step(category: str, priority: str, priority_vi: str, title: str, detail: str) -> None:
            if category in used_categories:
                return
            used_categories.add(category)
            queued_steps.append(
                {
                    "category": category,
                    "priority": priority,
                    "priority_vi": priority_vi,
                    "title": title,
                    "detail": detail,
                }
            )

        is_acute_emergency = any(
            h in active_hazards
            for h in ("salinity", "ph_acid", "ph_alkaline", "drought", "waterlogging", "heat_stress", "cold_stress")
        )

        crop_prerequisite_note: Optional[str] = None
        action_plan: List[Dict[str, Any]] = []

        if is_acute_emergency:
            # --- XÁC ĐỊNH MỨC RỦI RO & BANNER ĐA HIỂM HỌA ---
            is_multi_hazard = len(active_hazards) >= 2
            risk_level = "CRITICAL" if (has_severe_salinity or (ec >= 2000.0 and (has_waterlogging or has_ph_acid or has_heat_stress))) else "HIGH"

            if has_salinity and (has_waterlogging or has_excess_wet_fc):
                # COMBO: Mặn cao + Ngập/Dư ẩm (+ có thể kèm Phèn nặng T06 / Sốc nhiệt & Ngộ độc phân T10B)
                if has_ph_acid:
                    primary_risk = f"Đa hiểm họa: Phèn nặng (pH {ph:.2f}) + Nhiễm mặn (EC {ec:.0f} µS/cm) & Ẩm cao ({moisture:.1f}%)"
                    overall_title = "Cảnh Báo Khẩn: Đất Chua Phèn Nặng Kèm Nhiễm Mặn – Xả Mặn/Ém Phèn & Khóa Phân NPK"
                    overall_summary = (
                        f"Đất đang chịu đa hiểm họa đồng thời: độ chua phèn nặng (pH = {ph:.2f} < {ph_acute_min:.1f}), "
                        f"nhiễm mặn vượt trần chịu đựng (EC = {ec:.0f} >= {ec_limit:.0f} µS/cm) và độ ẩm cao ({moisture:.1f}% > FC {fc:.1f}%). "
                        f"Bắt buộc khơi thông thoát nước và xả rửa mặn/ém phèn theo đợt ngắn trước, khóa hoàn toàn phân vô cơ rồi mới bón vôi nâng pH lên {ph_opt_min:.1f}–{ph_opt_max:.1f}."
                    )
                    crop_prerequisite_note = (
                        f"⚠️ Điều kiện tiên quyết: Đất vừa chua phèn nặng (pH {ph:.2f}) vừa nhiễm mặn (EC {ec:.0f} µS/cm). "
                        f"Phải tiêu thoát nước ngập, xả mặn đưa EC < {ec_warn:.0f} µS/cm và nâng pH >= {ph_opt_min:.1f} trước khi bón phân hay canh tác."
                    )
                    add_step(
                        "water_salinity",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Khơi thông thoát nước ngập & tưới xả loãng mặn / ém phèn theo đợt ngắn",
                        (
                            f"Độ ẩm đang cao ({moisture:.1f}% > FC {fc:.1f}%) kèm EC {ec:.0f} µS/cm và pH {ph:.2f}. "
                            f"Khơi thông mương thoát nước ngập trước, sau đó xả rửa mặn/ém phèn từng đợt ngắn bằng nước ngọt có kiểm soát tiêu thoát để hạ EC dưới {ec_warn:.0f} µS/cm."
                        ),
                    )
                    add_step(
                        "npk_lock",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Tạm ngưng & khóa toàn bộ phân vô cơ / NPK tan nhanh",
                        "Không bón Urê, NPK hay phân hóa học lúc này vì vừa làm tăng áp suất muối cháy rễ vừa bị cố định Lân trong đất chua nặng.",
                    )
                    add_step(
                        "ph_correction",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        f"Bón vôi nông nghiệp nâng pH lên {ph_opt_min:.1f}–{ph_opt_max:.1f} sau khi hạ áp lực muối",
                        f"Sau khi nước ngập rút và áp lực muối giảm, rải vôi CaCO3 (250–350 kg/1000m²) hoặc Dolomite khử chua từ pH {ph:.2f} lên {ph_opt_min:.1f}–{ph_opt_max:.1f}.",
                    )
                    if has_heat_stress or has_cold_stress:
                        add_thermal_intervention(severe=True)
                    add_step(
                        "monitoring",
                        "THEO_DOI",
                        "Theo dõi",
                        f"Đo lại pH & EC sau 5–7 ngày (mục tiêu pH >= {ph_opt_min:.1f}, EC < {ec_warn:.0f} µS/cm)",
                        "Chỉ bón hữu cơ vi sinh và Lân nung chảy khi cả pH lẫn EC đã về ngưỡng an toàn.",
                    )
                else:
                    primary_risk = f"Đa hiểm họa: Nhiễm mặn (EC {ec:.0f} µS/cm) kèm Dư ẩm / Ngập úng ({moisture:.1f}%)"
                    overall_title = "Cảnh Báo Khẩn: Đất Nhiễm Mặn Kèm Ngập Úng – Thoát Nước & Xả Mặn Có Kiểm Soát"
                    overall_summary = (
                        f"Đất vừa nhiễm mặn (EC = {ec:.0f} >= {ec_limit:.0f} µS/cm) vừa quá ẩm/ngập úng ({moisture:.1f}% > FC {fc:.1f}%). "
                        f"Cần khơi thông mương thoát nước ngập trước rồi xả rửa mặn từng đợt ngắn có kiểm soát tiêu thoát để tránh ngạt rễ."
                    )
                    crop_prerequisite_note = (
                        f"⚠️ Điều kiện tiên quyết: Đất nhiễm mặn (EC {ec:.0f} µS/cm) kèm ngập úng ({moisture:.1f}%). "
                        f"Phải tiêu thoát nước ngập và xả mặn hạ EC < {ec_warn:.0f} µS/cm trước khi bón phân."
                    )
                    add_step(
                        "water_salinity",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Khơi thông mương thoát nước ngập trước, sau đó xả rửa mặn từng đợt ngắn",
                        (
                            f"Tránh tưới đẫm liên tục khi đất đang bão hòa ({moisture:.1f}%). "
                            f"Mở rãnh tiêu thoát nước ngập trước, sau đó rửa mặn theo từng đợt ngắn bằng nước ngọt có thoát đáy để hạ EC từ {ec:.0f} xuống < {ec_warn:.0f} µS/cm."
                        ),
                    )
                    add_step(
                        "npk_lock",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Tạm ngưng toàn bộ phân vô cơ & khoáng tan nhanh (tránh KCl, ưu tiên K2SO4 / SOP)" if not is_flooded_paddy else "Tạm ngưng toàn bộ phân vô cơ & khoáng tan nhanh",
                        (
                            "Ngưng bón mọi loại phân hóa học tan nhanh để tránh cộng hưởng sốc muối cháy rễ; khi EC ổn định trở lại, tránh phân chỉ số muối cao (KCl) và ưu tiên K2SO4 (SOP)."
                            if not is_flooded_paddy
                            else "Ngưng bón mọi loại phân hóa học tan nhanh để tránh cộng hưởng sốc muối cháy rễ."
                        ),
                    )
                    if has_ph_alkaline:
                        add_step(
                            "ph_correction",
                            "KHAN_CAP",
                            "Khẩn cấp",
                            "Hạ độ kiềm bằng phân gốc Axit & Hữu cơ (không bón vôi)",
                            f"pH {ph:.2f} đang kiềm cao; dùng hữu cơ sinh học hoặc phân gốc axit sau khi xả mặn.",
                        )
                    if has_heat_stress or has_cold_stress:
                        add_thermal_intervention(severe=True)
                    add_step(
                        "monitoring",
                        "THEO_DOI",
                        "Theo dõi",
                        f"Kiểm tra lại EC (< {ec_warn:.0f} µS/cm) & phòng nấm rễ Trichoderma",
                        "Theo dõi EC giảm về mức an toàn và tưới nấm đối kháng Trichoderma ngừa thối rễ sau úng.",
                    )

            elif has_drought:
                # COMBO: Hạn nặng dưới WP — tách động các vế theo đúng cờ lỗi thực tế [G2-2, G2-5, G3-4]
                if is_multi_hazard:
                    parts_vi = [f"Khô hạn dưới WP ({moisture:.1f}% < {wp:.1f}%)"]
                    stress_tags: List[str] = []
                    action_tags: List[str] = ["Cứu Ẩm"]
                    summary_actions: List[str] = [f"tưới cứu ẩm chia nhiều đợt nhỏ đưa độ ẩm về {target_m_min:.0f}–{target_m_max:.0f}%"]
                    if has_salinity:
                        parts_vi.append(f"EC cao ({ec:.0f} >= {ec_limit:.0f} µS/cm)")
                        stress_tags.append("Mặn")
                        action_tags.append("Rửa Mặn")
                        summary_actions.append("ngưng phân hóa học để rửa loãng muối")
                    if has_heat_stress:
                        parts_vi.append(f"Sốc nhiệt tầng rễ ({temperature:.1f}°C)")
                        stress_tags.append("Nhiệt")
                        action_tags.append("Giải Nhiệt")
                        summary_actions.append("giải nhiệt tầng rễ")
                    elif has_cold_stress:
                        parts_vi.append(f"Sốc lạnh tầng rễ ({temperature:.1f}°C)")
                        stress_tags.append("Lạnh")
                        action_tags.append("Giữ Ấm")
                        summary_actions.append("giữ ấm tầng rễ")
                    if has_ph_acid:
                        parts_vi.append(f"Chua mạnh (pH {ph:.2f})")
                        stress_tags.append("Chua")
                        action_tags.append("Khử Chua")
                        summary_actions.append("bón vôi khử chua")
                    if has_ph_alkaline:
                        parts_vi.append(f"Kiềm cao (pH {ph:.2f})")
                        stress_tags.append("Kiềm")
                        action_tags.append("Hạ Kiềm")
                        summary_actions.append("hạ độ kiềm đất")
                    primary_risk = "Đa hiểm họa: " + " + ".join(parts_vi)
                    stress_phrase = f"Stress {' / '.join(stress_tags)}" if stress_tags else "Rủi Ro Kép"
                    overall_title = f"Cảnh Báo Khẩn: Đất Khô Hạn Kèm {stress_phrase} – {' & '.join(action_tags)} Ngay"
                    overall_summary = (
                        f"Đất đang chịu stress kép: {'; '.join(parts_vi)}. "
                        f"Cần {', '.join(summary_actions)} ngay lập tức."
                    )
                else:
                    primary_risk = f"Khô hạn nghiêm trọng – Dưới điểm héo WP ({wp:.1f}%)"
                    overall_title = "Cảnh Báo: Đất Khô Hạn Dưới Điểm Héo – Cần Tưới Cấp Nước Khẩn Cấp"
                    overall_summary = (
                        f"Độ ẩm đất tụt xuống {moisture:.1f}%, thấp hơn điểm héo vĩnh viễn của nền đất (WP = {wp:.1f}%), "
                        f"làm tê liệt hoạt động rễ tơ. Cần kích hoạt ngay tưới giữ ẩm trước khi bón bất kỳ phân khoáng nào để tránh xót rễ."
                    )
                prereq_extras: List[str] = []
                if has_salinity:
                    prereq_extras.append("EC")
                if has_ph_acid or has_ph_alkaline:
                    prereq_extras.append("pH")
                if has_heat_stress or has_cold_stress:
                    prereq_extras.append("nhiệt độ")
                prereq_extra_clause = f" và ổn định {'/'.join(prereq_extras)}" if prereq_extras else ""
                target_m_min_i = int(round_half_up(target_m_min, 0))
                target_m_max_i = int(round_half_up(target_m_max, 0))
                crop_prerequisite_note = (
                    f"⚠️ Điều kiện tiên quyết: Độ ẩm đất dưới điểm héo ({moisture:.1f}% < WP {wp:.1f}%). "
                    f"Cần tưới ẩm lên tối thiểu {target_m_min_i}% (về dải {target_m_min_i}–{target_m_max_i}%){prereq_extra_clause} trước khi bón phân."
                )
                add_step(
                    "water_salinity",
                    "KHAN_CAP",
                    "Khẩn cấp",
                    f"Tưới cứu ẩm chia nhiều đợt nhỏ đưa độ ẩm về {target_m_min_i}–{target_m_max_i}%",
                    (
                        f"Độ ẩm hiện tại {moisture:.1f}% (< điểm héo WP {wp:.1f}%). "
                        f"Tưới nhỏ giọt / phun sương chia nhiều đợt nhỏ trong ngày để nước ngấm sâu 20–30 cm và phục hồi sức hút rễ."
                    ),
                )
                if has_salinity or has_npk_excess:
                    if has_salinity and not is_flooded_paddy:
                        add_step(
                            "npk_lock",
                            "KHAN_CAP",
                            "Khẩn cấp",
                            f"Ngưng phân hóa học & rửa loãng hạ EC < {ec_warn:.0f} µS/cm (tránh KCl, ưu tiên K2SO4 / SOP)",
                            (
                                f"EC hiện tại {ec:.0f} µS/cm vượt trần an toàn ({ec_limit:.0f} µS/cm) trong khi đất đang rất khô. "
                                "Tuyệt đối ngưng mọi phân hóa học tan nhanh, dùng nước ngọt pha loãng muối vùng rễ; "
                                "khi bón phân trở lại, tránh phân chỉ số muối cao như KCl (Kali clorua) và ưu tiên Kali sunfat K2SO4 (SOP)."
                            ),
                        )
                    elif has_salinity and is_flooded_paddy:
                        add_step(
                            "npk_lock",
                            "KHAN_CAP",
                            "Khẩn cấp",
                            f"Ngưng phân vô cơ & xả nước ngọt rửa mặn (ECw < 2000 µS/cm), bón gypsum & ưu tiên giống OM5451",
                            (
                                f"EC hiện tại {ec:.0f} µS/cm vượt trần an toàn ({ec_limit:.0f} µS/cm). "
                                "Ngưng phân hóa học tan nhanh, dẫn nước ngọt ECw < 2000 µS/cm rửa mặn kết hợp thạch cao (gypsum) và ưu tiên giống chịu mặn OM5451."
                            ),
                        )
                    else:
                        add_step(
                            "npk_lock",
                            "KHAN_CAP",
                            "Khẩn cấp",
                            f"Ngưng phân hóa học & tưới loãng hạ EC dưới {ec_warn:.0f} µS/cm",
                            (
                                f"EC hiện tại {ec:.0f} µS/cm vượt trần an toàn ({ec_limit:.0f} µS/cm) trong khi đất đang rất khô. "
                                "Tuyệt đối ngưng mọi phân hóa học tan nhanh và dùng nước ngọt pha loãng muối vùng rễ."
                            ),
                        )
                if has_heat_stress or has_cold_stress:
                    add_thermal_intervention(severe=True)
                elif not is_flooded_paddy:
                    add_step(
                        "thermal",
                        "THEO_DOI",
                        "Theo dõi",
                        "Phủ bổi rơm rạ giữ ẩm bề mặt luống",
                        "Che phủ quanh gốc bằng rơm rạ mục hoặc cỏ khô để giảm bốc thoát hơi nước.",
                    )
                if has_ph_acid:
                    add_step(
                        "ph_correction",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        f"Bón vôi bột nông nghiệp khử chua nâng pH lên {ph_opt_min:.1f}–{ph_opt_max:.1f}",
                        f"Rải vôi CaCO3 hoặc Dolomite kết hợp đợt tưới ẩm để vôi hòa tan, nâng pH từ {ph:.2f}.",
                    )
                elif has_ph_alkaline:
                    add_step(
                        "ph_correction",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Hạ độ kiềm bằng phân gốc Axit & Hữu cơ (không bón vôi)",
                        f"Dùng SA hoặc MAP kết hợp hữu cơ sinh học trung hòa kiềm từ pH {ph:.2f}.",
                    )
                add_step(
                    "recovery",
                    "BOI_DUONG",
                    "Bồi dưỡng",
                    "Chỉ bón phân hòa tan sau khi độ ẩm vượt ngưỡng WP và EC an toàn",
                    "Hòa loãng phân tưới sau khi độ ẩm đất đã phục hồi ổn định trong vùng nước hữu hiệu và EC về ngưỡng an toàn.",
                )

            elif has_salinity:
                # Mặn cao (không ngập/không hạn WP; chọn phác đồ theo Crop Traits: flooded_paddy vs upland)
                sal_iv = analyzer.select_intervention("salinity_flush", traits)
                primary_risk = f"Nhiễm mặn / Muối hòa tan cao (EC {ec:.0f} >= {ec_limit:.0f} µS/cm) – Nguy cơ cháy rễ & giảm năng suất"
                overall_title = "Cảnh Báo: Đất Nhiễm Mặn Cao – Cần Ưu Tiên Rửa Mặn Khẩn Cấp"
                overall_summary = (
                    f"Chỉ số độ dẫn điện EC tăng lên {ec:.0f} µS/cm (vượt ngưỡng an toàn {ec_limit:.0f} µS/cm của {crop_vi_ctx}), "
                    f"tạo áp suất thẩm thấu ngược khiến rễ cây mất nước và suy giảm năng suất mạnh. "
                    f"TUYỆT ĐỐI KHÔNG bón thêm phân hóa học lúc này; tập trung xả nước ngọt rửa mặn trước."
                )
                crop_prerequisite_note = (
                    f"⚠️ Điều kiện tiên quyết: Đất đang nhiễm mặn nghiêm trọng (EC = {ec:.0f} µS/cm). "
                    f"BẮT BUỘC xả rửa mặn đưa EC về dưới {ec_warn:.0f} µS/cm trước khi xuống giống hoặc bón phân."
                )
                if sal_iv is not None:
                    add_step(
                        "water_salinity",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        sal_iv["title_severe_vi"].format(
                            ec=ec, ec_max=ec_limit, ec_warn=ec_warn, crop_vi=crop_vi_ctx, stage_vi=stage_vi_ctx.lower()
                        ),
                        sal_iv["detail_severe_vi"].format(
                            ec=ec, ec_max=ec_limit, ec_warn=ec_warn, crop_vi=crop_vi_ctx, stage_vi=stage_vi_ctx.lower()
                        ),
                    )
                add_step(
                    "npk_lock",
                    "KHAN_CAP",
                    "Khẩn cấp",
                    "Tạm ngưng toàn bộ phân vô cơ & khoáng tan nhanh",
                    (
                        "Tuyệt đối không bón Urê, NPK hay phân chỉ số muối cao (KCl) vì sẽ làm tăng nồng độ ion muối gây cháy rễ; "
                        "khi EC ổn định trở lại, ưu tiên phân chỉ số muối thấp như K2SO4 (SOP)."
                        if not is_flooded_paddy
                        else "Tuyệt đối ngưng bón phân vô cơ tan nhanh khi ruộng đang nhiễm mặn để tránh cháy rễ non và sốc thẩm thấu."
                    ),
                )
                if has_ph_acid:
                    add_step(
                        "ph_correction",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        f"Bón vôi nâng pH lên {ph_opt_min:.1f}–{ph_opt_max:.1f} sau khi rửa mặn",
                        f"Sau khi xả muối, bón vôi CaCO3/Dolomite khử chua từ pH {ph:.2f}.",
                    )
                elif has_ph_alkaline:
                    add_step(
                        "ph_correction",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Hạ độ kiềm bằng hữu cơ & phân gốc Axit sau khi xả mặn",
                        f"pH {ph:.2f} kiềm cao; không bón vôi, dùng hữu cơ sinh học để trung hòa.",
                    )
                if has_heat_stress or has_cold_stress:
                    add_thermal_intervention(severe=True)
                add_step(
                    "monitoring",
                    "THEO_DOI",
                    "Theo dõi",
                    f"Kiểm tra hạ chỉ số EC mục tiêu (< {ec_warn:.0f} µS/cm)",
                    f"Đo lại cảm biến sau các lần xả nước; chỉ bón phân trở lại khi EC ổn định dưới {ec_warn:.0f} µS/cm.",
                )
                add_step(
                    "recovery",
                    "BOI_DUONG",
                    "Bồi dưỡng",
                    "Tái tạo sinh học bằng Axit Humic & Phân hữu cơ vi sinh",
                    "Sau khi xả mặn thành công, tưới Axit Humic/Fulvic và hữu cơ vi sinh phục hồi rễ tơ.",
                )

            elif has_ph_acid:
                acid_label = "Đất chua phèn nặng" if is_acid_sulfate_zone else "Đất chua nặng (ngộ độc Al³⁺ & cố định Lân)"
                primary_risk = f"{acid_label} – Cố định lân & khóa dinh dưỡng rễ cây"
                overall_title = f"Cảnh Báo: {acid_label} – Khóa Bón Phân NPK & Ưu Tiên Bón Vôi"
                overall_summary = (
                    f"Độ chua đất đang ở mức báo động (pH = {ph:.2f} < {ph_acute_min:.1f}), làm giải phóng độc tố nhôm/sắt tự do (Al³⁺) và ức chế rễ. "
                    f"Ở mức pH này, rễ cây bị nghẹt không thể hấp thụ được phân bón NPK (lân bị cố định hoàn toàn). "
                    f"Tạm khóa bón phân NPK vô cơ và tập trung bón vôi nông nghiệp nâng pH lên dải {ph_opt_min:.1f}–{ph_opt_max:.1f}."
                )
                crop_prerequisite_note = (
                    f"⚠️ Điều kiện tiên quyết: {acid_label} (pH = {ph:.2f}). "
                    f"Cần bón vôi nâng pH lên tối thiểu {ph_opt_min:.1f} và KHÔNG bón thúc phân hóa học NPK trước khi cải tạo pH."
                )
                if has_waterlogging:
                    add_step(
                        "water_salinity",
                        "KHAN_CAP",
                        "Khẩn cấp",
                        "Ngưng tưới & khơi thông thoát nước ngập trước khi bón vôi",
                        f"Độ ẩm {moisture:.1f}% đang ngập úng; cần tiêu thoát nước trước khi rải vôi khử chua.",
                    )
                add_step(
                    "ph_correction",
                    "KHAN_CAP",
                    "Khẩn cấp",
                    "Bón vôi bột nông nghiệp khử chua & Tưới ẩm hòa tan vôi",
                    (
                        f"Rải đều vôi nông nghiệp CaCO3 (250–350 kg/1000m²) hoặc Dolomite rồi tưới ẩm nhẹ "
                        f"để vôi thẩm thấu, nâng pH từ {ph:.2f} lên dải an toàn {ph_opt_min:.1f}–{ph_opt_max:.1f}."
                    ),
                )
                add_step(
                    "npk_lock",
                    "KHAN_CAP",
                    "Khẩn cấp",
                    f"Tạm khóa toàn bộ phân NPK vô cơ cho tới khi pH >= {ph_opt_min:.1f}",
                    "Không bón thúc phân NPK hóa học lúc này vì đất chua nặng sẽ cố định Lân, gây lãng phí và càng làm chua đất hơn.",
                )
                add_step(
                    "recovery",
                    "BOI_DUONG",
                    "Bồi dưỡng",
                    "Kiểm tra lại pH sau 7 ngày rồi mới bổ sung hữu cơ & Lân nung chảy",
                    "Khi pH đã nâng lên ổn định, sử dụng phân hữu cơ vi sinh hoai mục kết hợp Lân nung chảy để tái tạo hệ đệm đất.",
                )

            elif has_ph_alkaline:
                primary_risk = "Đất kiềm hóa cao – Kết tủa vi lượng & cản trở sinh trưởng"
                overall_title = "Cảnh Báo: Đất Kiềm Hóa Cao – Cần Hạ Độ Kiềm Thổ Nhưỡng"
                overall_summary = (
                    f"Độ pH đất đạt {ph:.2f} thuộc nhóm đất kiềm mạnh, gây kết tủa các khoáng vi lượng thiết yếu (Sắt, Kẽm, Mangan). "
                    f"Tuyệt đối không bón thêm vôi hay tro trấu. Cần sử dụng phân bón gốc axit hóa và phân hữu cơ để kéo giảm pH về dải cân bằng."
                )
                crop_prerequisite_note = (
                    f"⚠️ Điều kiện tiên quyết: pH đất kiềm cao ({ph:.2f}). "
                    f"Cần bổ sung vi lượng chelate và hạ độ kiềm trước khi trồng các loại cây mẫn cảm."
                )
                add_step(
                    "ph_correction",
                    "KHAN_CAP",
                    "Khẩn cấp",
                    "Hạ độ kiềm bằng phân bón gốc Axit & Hữu cơ",
                    "Sử dụng phân SA (Ammoni Sunfat) hoặc MAP kết hợp tưới phân hữu cơ sinh học để trung hòa môi trường kiềm.",
                )
                add_step(
                    "recovery",
                    "BOI_DUONG",
                    "Bồi dưỡng",
                    "Phun bổ sung vi lượng dạng Chelate qua lá",
                    "Vì rễ khó hút vi lượng trong đất kiềm, phun vi lượng tổng hợp dạng Chelate qua tán lá để chống vàng lá gân xanh cho cây.",
                )
                add_step(
                    "monitoring",
                    "THEO_DOI",
                    "Theo dõi",
                    "Kiểm soát nguồn nước tưới",
                    "Kiểm tra nguồn nước tưới giếng khoan xem có bị nhiễm vôi/nước cứng hay không để có biện pháp lắng lọc.",
                )

            elif has_waterlogging:
                primary_risk = "Ngập úng quá bão hòa – Nguy cơ ngạt rễ & nấm bệnh gốc"
                overall_title = "Cảnh Báo: Đất Quá Ẩm / Ngập Úng – Ưu Tiên Thoát Nước"
                overall_summary = (
                    f"Độ ẩm đất đạt {moisture:.1f}% vượt xa sức chứa ẩm đồng ruộng (FC {fc:.1f}%), đẩy không khí ra khỏi mao quản đất khiến rễ bị ngạt oxy. "
                    f"Nguy cơ bùng phát nấm Phytophthora gây thối rễ vàng lá. Cần ngưng tưới và khơi thông thoát nước ngay."
                )
                crop_prerequisite_note = (
                    "⚠️ Điều kiện tiên quyết: Đất đang thừa nước/úng rễ. Cần tiêu thoát nước tốt trước khi gieo trồng."
                )
                add_step(
                    "water_salinity",
                    "KHAN_CAP",
                    "Khẩn cấp",
                    "Ngưng tưới hoàn toàn & Khơi thông mương rãnh",
                    "Tạm dừng toàn bộ lịch tưới. Nạo vét rãnh thoát nước giữa các luống để hạ mực nước ngầm nhanh nhất.",
                )
                add_step(
                    "monitoring",
                    "THEO_DOI",
                    "Theo dõi",
                    "Phá váng mặt luống sau khi nước rút",
                    "Xới nhẹ phá lớp váng bùn trên bề mặt để đất thông thoáng, cung cấp lại oxy cho bộ rễ thở.",
                )
                add_step(
                    "recovery",
                    "BOI_DUONG",
                    "Bồi dưỡng",
                    "Tưới chế phẩm sinh học Trichoderma ngừa nấm rễ",
                    "Bổ sung nấm đối kháng Trichoderma tưới quanh vùng rễ để phòng trừ các loại nấm gây thối cổ rễ.",
                )

            else:
                # Sốc nhiệt nóng hoặc lạnh đơn lẻ (chọn biện pháp qua bảng Intervention theo Crop Traits)
                if has_heat_stress:
                    primary_risk = f"Sốc nhiệt tầng rễ ({temperature:.1f}°C > {t_max:.0f}°C)"
                    overall_title = (
                        "Cảnh Báo: Nhiệt Độ Tầng Rễ Quá Cao – Điều Tiết Nước Ruộng Hạ Nhiệt Ngay"
                        if is_flooded_paddy
                        else "Cảnh Báo: Nhiệt Độ Đất Quá Cao – Cần Giải Nhiệt Tầng Rễ Ngay"
                    )
                    overall_summary = (
                        f"Nhiệt độ tầng rễ đạt {temperature:.1f}°C vượt ngưỡng chịu nhiệt ({t_max:.0f}°C) của {crop_vi_ctx}, "
                        "làm suy rễ và tăng nguy cơ lép hạt/rối loạn sinh lý. "
                        + (
                            "Cần tháo bớt nước nóng và lưu thông nước mát vào ruộng kịp thời."
                            if is_flooded_paddy
                            else "Cần tủ gốc giữ mát, che nắng và phun sương hạ nhiệt kịp thời."
                        )
                    )
                    add_thermal_intervention(severe=True)
                else:
                    primary_risk = f"Nhiệt độ tầng rễ quá lạnh ({temperature:.1f}°C < {t_min:.0f}°C)"
                    overall_title = (
                        "Cảnh Báo: Nhiệt Độ Tầng Rễ Quá Lạnh – Giữ Mực Nước Ruộng Giữ Ấm"
                        if is_flooded_paddy
                        else "Cảnh Báo: Đất Quá Lạnh – Cần Tủ Gốc Giữ Ấm Tầng Rễ"
                    )
                    overall_summary = (
                        f"Nhiệt độ đất tụt xuống {temperature:.1f}°C (< {t_min:.0f}°C) làm giảm mạnh hoạt động rễ của {crop_vi_ctx}. "
                        + (
                            "Cần duy trì mực nước ruộng 5–8 cm làm lớp đệm giữ ấm vùng rễ và đòng."
                            if is_flooded_paddy
                            else "Cần tủ gốc giữ ấm và chỉ tưới lượng nhỏ vào buổi sáng có nắng."
                        )
                    )
                    add_thermal_intervention(severe=True)
                add_step(
                    "monitoring",
                    "THEO_DOI",
                    "Theo dõi",
                    "Theo dõi lại nhiệt độ đất và độ ẩm sau điều tiết",
                    "Đo lại nhiệt độ tầng rễ ở khung giờ trưa/sáng sớm để điều chỉnh kịp thời.",
                )

            action_plan = [{"step": idx, **{k: v for k, v in st.items() if k != "category"}} for idx, st in enumerate(queued_steps, start=1)]

        elif (0 < ec < 250.0) and (hyd.get("sqi_score") is not None and float(hyd["sqi_score"]) >= 45.0) and soil_health_code != "KEM":
            sqi_display = float(hyd["sqi_score"])
            primary_risk = f"Dung dịch đất loãng ion khoáng hòa tan (EC {ec:.0f} µS/cm)"
            risk_level = "MEDIUM"
            overall_title = "Nền Đất Ổn Định – Dung Dịch Loãng Khoáng Hòa Tan (EC Thấp)"
            overall_summary = (
                f"Nền hữu cơ và cấu trúc đất tốt (SQI {sqi_display:.0f}/100, pH {ph:.2f}, độ ẩm {moisture:.1f}%), "
                f"nhưng độ dẫn điện EC thấp ({ec:.0f} µS/cm) cho thấy nồng độ ion khoáng hòa tan hiện đang loãng. "
                f"Cần bổ sung phân khoáng cân đối chia nhiều đợt nhỏ theo nhu cầu giai đoạn của cây."
            )
            action_plan = [
                {
                    "step": 1,
                    "priority": "BOI_DUONG",
                    "priority_vi": "Bồi dưỡng",
                    "title": "Bổ sung phân khoáng cân đối chia nhiều đợt nhỏ",
                    "detail": (
                        f"EC dung dịch đất hiện thấp ({ec:.0f} µS/cm) trong khi nền hữu cơ vẫn tốt (SQI {sqi_display:.0f}/100). "
                        "Bón thúc khoáng cân đối theo chu kỳ cây trồng để nâng dần EC hòa tan lên dải 500–1200 µS/cm."
                    ),
                },
                {
                    "step": 2,
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": "Kiểm tra hấp thu qua chỉ số EC & quan sát tán lá",
                    "detail": "Sau khi bón phân, theo dõi lại EC và màu sắc tán lá thực tế để tinh chỉnh liều lượng chính xác.",
                },
            ]
        elif soil_health_code == "KEM" or (0 < ec < 250.0):
            primary_risk = "Đất nghèo ion khoáng hòa tan / Chỉ số chất lượng nền đất SQI thấp"
            risk_level = "MEDIUM"
            overall_title = "Đất Nghèo Độ Phì – Cần Cải Tạo Nền Hữu Cơ & Bổ Sung Khoáng"
            overall_summary = (
                f"Môi trường pH ({ph:.2f}) và độ ẩm ({moisture:.1f}%) trong ngưỡng an toàn, nhưng chất lượng nền đất SQI thấp "
                f"hoặc độ dẫn điện EC thấp ({ec:.0f} µS/cm) cho thấy dung dịch đất nghèo ion khoáng hòa tan. "
                f"Cần bồi bổ phân chuồng hoai mục và bón khoáng cân đối theo chu kỳ cây trồng."
            )
            crop_prerequisite_note = (
                "💡 Khuyến nghị: Đất đang nghèo khoáng hòa tan/mùn. Nên bón lót phân hữu cơ hoai mục trước khi xuống giống."
            )
            action_plan = [
                {
                    "step": 1,
                    "priority": "KHAN_CAP",
                    "priority_vi": "Khẩn cấp",
                    "title": "Bón lót phân chuồng ủ hoai & Phân vi sinh",
                    "detail": "Bón 1–2 tấn phân chuồng hoai mục/1000m² để làm giàu mùn hữu cơ (SOC) và nâng khả năng giữ dinh dưỡng (CEC).",
                },
                {
                    "step": 2,
                    "priority": "BOI_DUONG",
                    "priority_vi": "Bồi dưỡng",
                    "title": "Bổ sung phân khoáng cân đối theo nhu cầu cây trồng",
                    "detail": "Bón chia nhiều đợt nhỏ kết hợp theo dõi độ dẫn điện EC hòa tan tăng dần lên dải 500–1200 µS/cm.",
                },
                {
                    "step": 3,
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": "Kiểm tra hấp thu qua chỉ số EC & quan sát lá",
                    "detail": "Sau khi bón phân, theo dõi EC và màu sắc tán lá thực tế để điều chỉnh liều lượng chính xác.",
                },
            ]
        elif soil_health_code == "TRUNG_BINH" or health_score < 75.0:
            primary_risk = "Độ phì trung bình – Cần bổ sung hữu cơ & khoáng cân đối"
            risk_level = "LOW"
            overall_title = "Thổ Nhưỡng Ổn Định – Cần Bổ Sung Cân Đối Dinh Dưỡng"
            overall_summary = (
                f"Chất lượng đất nhìn chung ở mức ổn định (Ẩm độ {moisture:.1f}%, pH {ph:.2f}, EC {ec:.0f} µS/cm). "
                f"Môi trường đất thích hợp cho cây trồng sinh trưởng, chỉ cần bổ sung hữu cơ và bón thúc nhẹ định kỳ."
            )
            action_plan = [
                {
                    "step": 1,
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": "Duy trì chế độ tưới tiêu theo nền đất (FC/WP)",
                    "detail": f"Độ ẩm đất ({moisture:.1f}%) và nhiệt độ ({temperature:.1f}°C) đang trong dải thuận lợi. Tiếp tục tưới định kỳ theo nhu cầu nước của cây trồng.",
                },
                {
                    "step": 2,
                    "priority": "BOI_DUONG",
                    "priority_vi": "Bồi dưỡng",
                    "title": "Bón thúc dinh dưỡng & hữu cơ bổ sung",
                    "detail": f"EC hiện tại {ec:.0f} µS/cm trong ngưỡng an toàn. Kết hợp phân hữu cơ amino acid/vi sinh và bón thúc cân đối theo giai đoạn cây.",
                },
                {
                    "step": 3,
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": "Giám sát định kỳ trạng thái đất",
                    "detail": "Theo dõi diễn biến pH, EC và độ ẩm qua các đợt đo để can thiệp kịp thời.",
                },
            ]
        else:
            primary_risk = "Không có rủi ro (Thổ nhưỡng đạt chuẩn lý tưởng)"
            risk_level = "LOW"
            overall_title = "Thổ Nhưỡng Rất Tốt – Dải Sinh Trưởng Đạt Chuẩn Xuất Sắc"
            overall_summary = (
                f"Môi trường đất đạt chất lượng rất tốt với sự hài hòa giữa độ ẩm ({moisture:.1f}%), "
                f"độ chua tối ưu (pH {ph:.2f}) và độ dẫn điện an toàn ({ec:.0f} µS/cm). "
                f"Nền đất phì nhiêu thuận lợi cho bộ rễ phát triển mạnh mẽ."
            )
            action_plan = [
                {
                    "step": 1,
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": "Duy trì chế độ canh tác & tưới tiêu tối ưu",
                    "detail": f"Các chỉ số độ ẩm ({moisture:.1f}%) và EC ({ec:.0f} µS/cm) đều rất chuẩn. Duy trì quy trình tưới tiêu nhỏ giọt tự động hiện hành.",
                },
                {
                    "step": 2,
                    "priority": "BOI_DUONG",
                    "priority_vi": "Bồi dưỡng",
                    "title": "Bổ sung định kỳ phân hữu cơ sinh học duy trì độ phì",
                    "detail": "Bón dặm phân trùn quế hoặc phân hữu cơ vi sinh định kỳ để giữ gìn tầng mùn và hệ sinh thái đất màu mỡ lâu dài.",
                },
                {
                    "step": 3,
                    "priority": "THEO_DOI",
                    "priority_vi": "Theo dõi",
                    "title": "Tự tin triển khai các giống cây trồng năng suất cao",
                    "detail": "Đất đã sẵn sàng cho các nhóm cây trồng khuyến nghị đạt hiệu quả kinh tế cao nhất.",
                },
            ]

        # Cá nhân hóa chẩn đoán & phác đồ theo Cây trồng × Giai đoạn (Tầng 3) mà không gây lặp bước hay mâu thuẫn category
        if stage_analysis is not None:
            crop_vi = str(stage_analysis.get("crop_vi") or "cây trồng")
            stage_vi = str(stage_analysis.get("growth_stage_vi") or "")
            stage_status = str(stage_analysis.get("stage_status") or "OPTIMAL")
            stage_score = float(stage_analysis.get("stage_score", 80.0))
            stage_warnings = list(stage_analysis.get("stage_warnings") or [])
            stage_actions = list(stage_analysis.get("recommended_actions") or [])
            st_m_min = stage_analysis.get("target_moisture_min_pct")
            st_m_max = stage_analysis.get("target_moisture_max_pct")
            st_m_min_i = int(round_half_up(float(st_m_min), 0)) if st_m_min is not None else 0
            st_m_max_i = int(round_half_up(float(st_m_max), 0)) if st_m_max is not None else 0
            m_target_phrase = (
                str(stage_analysis["target_moisture_label_vi"])
                if (is_flooded_paddy and allow_sat and stage_analysis.get("target_moisture_label_vi"))
                else f"{st_m_min_i}–{st_m_max_i}%"
            )
            failed_labels = [str(m.get("label_vi")) for m in (stage_analysis.get("failed_metrics") or []) if m.get("label_vi")]
            dynamic_failed_phrase = (
                f"Cần xử lý {', '.join(failed_labels)} cho {crop_vi} ({stage_vi})"
                if failed_labels
                else f"Cần điều chỉnh điều kiện đất cho {crop_vi} ({stage_vi})"
            )

            if is_acute_emergency:
                overall_summary = (
                    f"{overall_summary} [Bối cảnh vụ mùa: {crop_vi} đang ở giai đoạn {stage_vi.lower()} — "
                    f"cần xử lý khẩn sự cố đất trước khi quay lại chăm sóc giai đoạn.]"
                )
                # Chỉ nối thêm tối đa 1 bước từ Tầng 3 nếu category chưa xuất hiện trong Hazard Queue (không lặp bước tưới hay xung đột!)
                for sa in stage_actions:
                    sa_cat = str(sa.get("category") or "stage_care")
                    if sa_cat in used_categories:
                        continue
                    if sa_cat == "salinity" and ("water_salinity" in used_categories or "npk_lock" in used_categories):
                        continue
                    if sa_cat == "npk_excess" and "npk_lock" in used_categories:
                        continue
                    follow_up = {
                        "step": len(action_plan) + 1,
                        "priority": "BOI_DUONG" if sa.get("priority") == "KHAN_CAP" else sa.get("priority", "THEO_DOI"),
                        "priority_vi": "Sau cấp cứu" if sa.get("priority") == "KHAN_CAP" else sa.get("priority_vi", "Theo dõi"),
                        "title": sa.get("title", ""),
                        "detail": sa.get("detail", ""),
                    }
                    action_plan.append(follow_up)
                    used_categories.add(sa_cat)
                    break
            else:
                if stage_status == "RISK":
                    primary_risk = stage_warnings[0] if stage_warnings else dynamic_failed_phrase
                    risk_level = "HIGH" if risk_level not in ("CRITICAL", "HIGH") else risk_level
                    overall_title = f"Cần Điều Chỉnh Ngay Cho {crop_vi} — Giai Đoạn {stage_vi}"
                    overall_summary = (
                        f"Điểm phù hợp giai đoạn {stage_vi.lower()} của {crop_vi} đạt {stage_score:.0f}/100. "
                        f"{' '.join(stage_warnings[:2])} "
                        f"Mục tiêu độ ẩm trên nền đất hiện tại là {m_target_phrase} (đang đo {moisture:.1f}%)."
                    ).strip()
                elif stage_status == "ATTENTION":
                    primary_risk = stage_warnings[0] if stage_warnings else dynamic_failed_phrase
                    if risk_level == "LOW":
                        risk_level = "MEDIUM"
                    overall_title = f"{crop_vi} ({stage_vi}) — Cần Tinh Chỉnh Nhẹ Điều Kiện Đất"
                    overall_summary = (
                        f"Đất tương đối ổn định nhưng còn chỉ số lệch nhẹ ({', '.join(failed_labels) if failed_labels else 'theo giai đoạn'}) "
                        f"so với chuẩn giai đoạn {stage_vi.lower()} của {crop_vi} (điểm giai đoạn {stage_score:.0f}/100; ẩm mục tiêu {m_target_phrase}). "
                        f"{stage_analysis.get('care_focus_vi', '')}"
                    ).strip()
                else:
                    risk_level = "LOW"
                    primary_risk = "Không có rủi ro (Thổ nhưỡng đạt chuẩn lý tưởng)"
                    crop_prerequisite_note = None
                    overall_title = f"{crop_vi} ({stage_vi}) — Thổ Nhưỡng Đạt Chuẩn Tốt"
                    overall_summary = (
                        f"Đất đang đáp ứng rất tốt giai đoạn {stage_vi.lower()} của {crop_vi} "
                        f"(điểm giai đoạn {stage_score:.0f}/100, ẩm {moisture:.1f}% đạt chuẩn {m_target_phrase}, pH {ph:.2f}, EC {ec:.0f} µS/cm). "
                        f"{stage_analysis.get('care_focus_vi', '')}"
                    ).strip()

                if stage_actions:
                    action_plan = [
                        {
                            "step": idx,
                            "priority": act.get("priority", "THEO_DOI"),
                            "priority_vi": act.get("priority_vi", "Theo dõi"),
                            "title": act.get("title", ""),
                            "detail": act.get("detail", ""),
                        }
                        for idx, act in enumerate(stage_actions, start=1)
                    ]

        # Ánh xạ action_plan sang định dạng recommendations cũ để tương thích ngược 100%
        legacy_recs = []
        for step in action_plan:
            category_name = (
                "Xử lý khẩn cấp" if step["priority"] == "KHAN_CAP"
                else ("Canh tác" if step["priority"] == "THEO_DOI" else "Bồi dưỡng")
            )
            legacy_recs.append({
                "category": category_name,
                "priority": "HIGH" if step["priority"] == "KHAN_CAP" else ("MEDIUM" if step["priority"] == "THEO_DOI" else "LOW"),
                "action": step["title"],
                "details": step["detail"]
            })

        return {
            "primary_risk": primary_risk,
            "risk_level": risk_level,
            "overall_title": overall_title,
            "overall_summary": overall_summary,
            "crop_prerequisite_note": crop_prerequisite_note,
            "action_plan": action_plan,
            "legacy_recommendations": legacy_recs
        }

    @staticmethod
    def _build_diagnostic_facts(
        *,
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        soil_hydraulics: Optional[Dict[str, Any]],
        stage_analysis: Optional[Dict[str, Any]],
    ) -> Dict[str, Any]:
        """Tầng 1 Fact Extraction tất định — dùng thẳng diagnostic_facts từ Tầng 3 hoặc tự suy xuất khi không có stage."""
        if stage_analysis is not None and isinstance(stage_analysis.get("diagnostic_facts"), dict):
            return dict(stage_analysis["diagnostic_facts"])
        hyd = soil_hydraulics or {}
        env_ctx = hyd.get("env_context") or {}
        wp = float(hyd.get("wp_vol_pct", 18.0))
        fc = float(hyd.get("fc_vol_pct", 36.0))
        madp = float(hyd.get("madp_vol_pct", wp + 0.5 * max(fc - wp, 5.0)))
        sqi_val = hyd.get("sqi_score")
        sqi_f = float(sqi_val) if sqi_val is not None else None

        if ec >= 2000.0:
            ec_condition = "SALINE_RISK"
        elif ec >= 1500.0:
            ec_condition = "SALINE_WARNING"
        elif 0 < ec < 200.0:
            ec_condition = "LOW_MINERAL_DISSOLVED"
        else:
            ec_condition = "OPTIMAL"

        if moisture < wp:
            moisture_condition = "DROUGHT_BELOW_WP"
        elif moisture < madp:
            moisture_condition = "DEFICIT"
        elif moisture > max(fc + 12.0, 82.0) or moisture > 85.0:
            moisture_condition = "WATERLOGGED_RISK"
        elif moisture > fc:
            moisture_condition = "EXCESS_WET"
        else:
            moisture_condition = "OPTIMAL"

        if ph < 4.5:
            ph_condition = "ACID_RISK"
        elif ph < 5.5:
            ph_condition = "ACID_WARNING"
        elif ph > 8.0:
            ph_condition = "ALKALINE_RISK"
        elif ph > 7.5:
            ph_condition = "ALKALINE_WARNING"
        else:
            ph_condition = "OPTIMAL"

        if temperature > 35.0:
            thermal_condition = "HEAT_RISK"
        elif temperature < 15.0:
            thermal_condition = "COLD_RISK"
        elif temperature > 32.0:
            thermal_condition = "HEAT_WARNING"
        elif temperature < 18.0:
            thermal_condition = "COLD_WARNING"
        else:
            thermal_condition = "OPTIMAL"

        lock_codes: List[str] = []
        if moisture < wp:
            lock_codes.append("DROUGHT_BELOW_WP")
        if ph < 5.0:
            lock_codes.append("ACID_TOXICITY")
        if ec >= 2000.0:
            lock_codes.append("SALINITY_EXCESS")

        if ec >= 1500.0 or moisture < wp:
            soil_fertility_state = "STRESS_DEGRADED"
        elif sqi_f is not None and sqi_f < 45.0:
            soil_fertility_state = "LOW_SQI_POOR"
        elif 0 < ec < 250.0:
            soil_fertility_state = "HIGH_SQI_LOW_EC"
        elif sqi_f is not None and sqi_f >= 66.67:
            soil_fertility_state = "GOOD"
        else:
            soil_fertility_state = "MODERATE"

        return {
            "ec_condition": ec_condition,
            "moisture_condition": moisture_condition,
            "ph_condition": ph_condition,
            "thermal_condition": thermal_condition,
            "npk_locked": bool(lock_codes),
            "npk_lock_reason_codes": lock_codes,
            "soil_fertility_state": soil_fertility_state,
            "soil_texture_source": str(env_ctx.get("texture_source") or "soilgrids_0p05"),
            "soil_texture_override": env_ctx.get("soil_texture_override"),
        }

    def evaluate(
        self,
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        n: Optional[float] = None,
        p: Optional[float] = None,
        k: Optional[float] = None,
        humidity: Optional[float] = None,
        rainfall: Optional[float] = None,
        analysis_meta: Optional[Dict[str, Any]] = None,
        latitude: Optional[float] = None,
        longitude: Optional[float] = None,
        raw_samples: Optional[List[Dict[str, float]]] = None,
        target_crop_id: Optional[str] = None,
        growth_stage: Optional[str] = None,
        season_context: Optional[Dict[str, Any]] = None,
        npk_is_lab_verified: bool = False,
        soil_texture_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Quy trình đánh giá toàn diện:
        1. Lớp 0: Lọc lỗi phần cứng RS485
        2. Model 2A (Sensor Guard v1.1)
        3. Model 2B (Soil Quality + Pedotransfer + TreeSHAP)
        4. Model 1 (Crop SDM v1.2 — 29 cây trồng)
        5. Tầng 3: Crop-Stage Agronomy Engine (nếu có vụ mùa / growth_stage)
        6. Đánh giá 4 trụ cột thổ nhưỡng, Soil Profile & Phác đồ hành động khử mâu thuẫn
        """
        # 1. Lớp 0: Kiểm tra lỗi cảm biến
        hw_err = self.check_hardware_error(
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            n=n,
            p=p,
            k=k
        )
        if hw_err is not None:
            return hw_err

        clean_meta = analysis_meta or {
            "sample_count": len(raw_samples) if raw_samples else 1,
            "analyzed_at": datetime.now().isoformat(),
            "aggregation": "direct"
        }

        result: Dict[str, Any] = {
            "is_hardware_error": False,
            "status": "SUCCESS",
            "analysis_meta": clean_meta,
            "telemetry_clean": {
                "moisture": moisture,
                "temperature": temperature,
                "ec": ec,
                "ph": ph,
                "n": n,
                "p": p,
                "k": k,
            }
        }

        if self.v2_engine is None or not self.v2_engine.is_ready:
            raise RuntimeError("SoilV2Engine chưa sẵn sàng để suy luận.")

        return self._evaluate_v2(
            result=result,
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            n=n,
            p=p,
            k=k,
            latitude=latitude,
            longitude=longitude,
            raw_samples=raw_samples,
            target_crop_id=target_crop_id,
            growth_stage=growth_stage,
            season_context=season_context,
            npk_is_lab_verified=npk_is_lab_verified,
            soil_texture_override=soil_texture_override,
        )

    def apply_stage_overlay(
        self,
        ai_eval_payload: Dict[str, Any],
        *,
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        n: Optional[float] = None,
        p: Optional[float] = None,
        k: Optional[float] = None,
        target_crop_id: Optional[str],
        growth_stage: Optional[str],
        season_context: Optional[Dict[str, Any]] = None,
        npk_is_lab_verified: bool = False,
    ) -> Dict[str, Any]:
        """
        Áp dụng (hoặc làm mới tức thì < 1ms) Tầng 3 Crop-Stage Agronomy lên kết quả AI đã có
        và đồng bộ lại toàn bộ 4 Trụ cột, Hồ sơ đất, Banner & Phác đồ hành động.
        """
        normalized_stage = normalize_growth_stage(growth_stage)
        soil_health = ai_eval_payload.get("soil_health") or {}
        soil_hydraulics = ai_eval_payload.get("soil_hydraulics") or {}
        health_score = float(soil_health.get("health_score") or 50.0)
        soil_health_code = str(soil_health.get("code") or "TRUNG_BINH")

        stage_analysis: Optional[Dict[str, Any]] = None
        if normalized_stage is not None and (target_crop_id or normalized_stage == "fallow_prep"):
            ctx = season_context or {}
            days_val = ctx.get("days_since_planting")
            year_val = ctx.get("planting_year")
            cur_year_val = ctx.get("current_year")
            stage_analysis = StageAgronomyAnalyzer.get_instance().analyze(
                crop_id=target_crop_id,
                growth_stage=normalized_stage,
                moisture=moisture,
                temperature=temperature,
                ec=ec,
                ph=ph,
                n=n,
                p=p,
                k=k,
                soil_hydraulics=soil_hydraulics,
                days_since_planting=int(days_val) if days_val is not None else None,
                planting_year=int(year_val) if year_val is not None else None,
                current_year=int(cur_year_val) if cur_year_val is not None else None,
                npk_is_lab_verified=npk_is_lab_verified,
            )

        ai_eval_payload["active_season"] = season_context if season_context and season_context.get("season_id") else None
        ai_eval_payload["stage_soil_analysis"] = stage_analysis

        allow_sat = bool((stage_analysis or {}).get("allow_saturated_moisture", False))

        # Đồng bộ Hero Score không phạt kép pH/EC + gỡ phần phạt pH nền cho cây ưa chua (acidophilic) khi pH đạt chuẩn cây:
        # - Khi có Tầng 3: Hero = min(sqi_for_crop, stage_score), vẫn giữ nguyên sqi_score gốc ở soil_hydraulics.
        # - Khi không có Tầng 3: sqi_score, chỉ phạt thêm biến động lực ngoài SQI (ẩm < WP/ngập hoặc sốc nhiệt).
        sqi_base = soil_hydraulics.get("sqi_score")
        if sqi_base is not None:
            if stage_analysis is not None:
                sqi_for_crop = float(sqi_base)
                st_traits = stage_analysis.get("crop_traits") or {}
                t_ph_min = float(stage_analysis.get("target_ph_min", 5.5))
                t_ph_max = float(stage_analysis.get("target_ph_max", 7.0))
                if st_traits.get("ph_group") == "acidophilic" and t_ph_min <= ph <= t_ph_max:
                    ph_shap = next(
                        (
                            float(x.get("shap_value", 0.0))
                            for x in (soil_hydraulics.get("shap_attributions") or [])
                            if x.get("feature") == "ph_h2o"
                        ),
                        0.0,
                    )
                    sqi_for_crop = float(np.clip(sqi_for_crop + max(0.0, -ph_shap), 0.0, 100.0))
                base_health_score = round_half_up(float(np.clip(sqi_for_crop, 0.0, 100.0)), 1)
                health_score = round_half_up(
                    float(np.clip(min(sqi_for_crop, float(stage_analysis["stage_score"])), 0.0, 100.0)),
                    1,
                )
            else:
                wp_v = float(soil_hydraulics.get("wp_vol_pct", 15.0))
                base_score = float(sqi_base)
                if moisture < wp_v or (not allow_sat and moisture > 85.0) or (allow_sat and moisture > 95.0):
                    base_score -= 15.0
                if temperature > 35.0 or temperature < 15.0:
                    base_score -= 15.0
                base_health_score = round_half_up(float(np.clip(base_score, 0.0, 100.0)), 1)
                health_score = base_health_score
            soil_health_code = classify_sqi_tier(health_score)["health_code"]
            wp_check = float(soil_hydraulics.get("wp_vol_pct", 15.0))
            has_acute_stress_label = (
                ec >= 1500.0
                or moisture < wp_check
                or ph < 5.0
                or ph > 8.0
                or temperature > 35.0
                or temperature < 15.0
                or bool(stage_analysis and stage_analysis.get("stage_status") == "RISK")
            )
            health_label_vi = (
                "Đất gặp rủi ro nghiêm trọng – Cần xử lý khẩn"
                if (soil_health_code == "KEM" and has_acute_stress_label)
                else V2_HEALTH_LABELS_VI[soil_health_code]
            )
            if isinstance(ai_eval_payload.get("soil_health"), dict):
                ai_eval_payload["soil_health"]["base_health_score"] = base_health_score
                ai_eval_payload["soil_health"]["health_score"] = health_score
                ai_eval_payload["soil_health"]["code"] = soil_health_code
                ai_eval_payload["soil_health"]["label_vi"] = health_label_vi

        ai_eval_payload["pillars"] = self.evaluate_pillars(
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            soil_health_code=soil_health_code,
            allow_saturated_moisture=allow_sat,
            soil_hydraulics=soil_hydraulics,
            stage_analysis=stage_analysis,
        )

        # Đồng bộ lại Soil Profile theo ngưỡng chuẩn duy nhất (giữ nguyên cảnh báo Sensor Guard nếu đã có)
        existing_warnings = list((ai_eval_payload.get("soil_profile") or {}).get("measurement_warnings") or [])
        sg_warnings = [w for w in existing_warnings if "Sensor Guard" in w]
        refreshed_profile = self.classify_soil_profile(
            moisture=moisture,
            ec=ec,
            ph=ph,
            soil_health_code=soil_health_code,
            soil_hydraulics=soil_hydraulics,
            stage_analysis=stage_analysis,
        )
        for sw in sg_warnings:
            if sw not in refreshed_profile["measurement_warnings"]:
                refreshed_profile["measurement_warnings"].append(sw)
        ai_eval_payload["soil_profile"] = refreshed_profile

        diagnosis = self.synthesize_diagnosis_and_action_plan(
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            soil_health_code=soil_health_code,
            health_score=health_score,
            soil_hydraulics=soil_hydraulics,
            stage_analysis=stage_analysis,
        )
        ai_eval_payload["primary_risk"] = diagnosis["primary_risk"]
        ai_eval_payload["risk_level"] = diagnosis["risk_level"]
        ai_eval_payload["overall_title"] = diagnosis["overall_title"]
        ai_eval_payload["overall_summary"] = diagnosis["overall_summary"]
        ai_eval_payload["crop_prerequisite_note"] = diagnosis["crop_prerequisite_note"]
        ai_eval_payload["action_plan"] = diagnosis["action_plan"]
        ai_eval_payload["recommendations"] = diagnosis["legacy_recommendations"]
        ai_eval_payload["diagnostic_facts"] = self._build_diagnostic_facts(
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            soil_hydraulics=soil_hydraulics,
            stage_analysis=stage_analysis,
        )

        # Đồng bộ target_crop_evaluation.advisory_vi động theo failed_metrics ở mọi mức (MEDIUM / HIGH / CRITICAL) [G2-3, G3-2]
        if ai_eval_payload.get("target_crop_evaluation") is not None:
            ai_eval_payload["target_crop_evaluation"] = self._build_target_crop_advisory(
                ai_eval_payload["target_crop_evaluation"],
                risk_level=diagnosis["risk_level"],
                crop_prerequisite_note=diagnosis["crop_prerequisite_note"],
                stage_analysis=stage_analysis,
            )
        return ai_eval_payload

    def _evaluate_v2(
        self,
        *,
        result: Dict[str, Any],
        moisture: float,
        temperature: float,
        ec: float,
        ph: float,
        n: Optional[float],
        p: Optional[float],
        k: Optional[float],
        latitude: Optional[float],
        longitude: Optional[float],
        raw_samples: Optional[List[Dict[str, float]]],
        target_crop_id: Optional[str] = None,
        growth_stage: Optional[str] = None,
        season_context: Optional[Dict[str, Any]] = None,
        npk_is_lab_verified: bool = False,
        soil_texture_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Đánh giá toàn diện bằng zero-pickle SoilV2Engine (Model 1 v1.2 + Model 2 v1.1 + Tầng 3 Giai đoạn)."""
        assert self.v2_engine is not None

        normalized_stage = normalize_growth_stage(growth_stage)
        stage_profile_preview = (
            StageAgronomyAnalyzer.get_instance().resolve_stage_profile(target_crop_id, normalized_stage)
            if normalized_stage is not None and (target_crop_id or normalized_stage == "fallow_prep")
            else None
        )
        allow_sat = bool((stage_profile_preview or {}).get("allow_saturated_moisture", False))

        # 2. Model 2A: Sensor Guard
        guard_window = (
            raw_samples
            if raw_samples
            else [{"moisture": moisture, "temperature": temperature, "ec_us": ec, "ph_raw": ph}]
        )
        sg = self.v2_engine.run_sensor_guard(guard_window)
        result["sensor_guard"] = sg

        guard_status = str(sg["status"])
        guard_conf = float(sg["confidence"])
        window_size = int(sg["window_size"])
        valid_prob = float(sg["probabilities"].get("VALID_SOIL", 0.0))

        # Single-sample inputs always have zero_var_channels == 4, so avoid false DRIFT_OR_STUCK_SENSOR
        # anomalies on physically normal direct inputs; flag anomalies strictly on real batches (>= 3)
        # or high-confidence IN_AIR / WATER_OR_FAULT predictions.
        if guard_status == "VALID_SOIL":
            is_anomaly = False
        elif window_size >= 3:
            is_anomaly = True
        else:
            is_anomaly = bool(
                guard_status in ("IN_AIR", "WATER_OR_FAULT") and guard_conf >= 0.80
            )

        result["anomaly_detection"] = {
            "is_anomaly": is_anomaly,
            "anomaly_score": round(float(1.0 - valid_prob), 4),
            "guard_status": guard_status,
            "note": (
                SENSOR_GUARD_NOTES_VI.get(guard_status, "Cảnh báo bất thường tín hiệu cảm biến")
                if is_anomaly
                else SENSOR_GUARD_NOTES_VI["VALID_SOIL"]
            ),
        }

        # 3. Model 2B: Soil Quality & Pedotransfer (SoilGrids fusion + optional field texture override + live ESP32)
        sq = self.v2_engine.predict_soil_quality(
            moisture=moisture,
            temperature=temperature,
            ec_us=ec,
            ph=ph,
            lat=latitude,
            lon=longitude,
            soil_texture_override=soil_texture_override,
        )

        # SMAF sqi_score (v1.2) đã phản ánh trực tiếp phạt pH & EC -> không trừ kép ở đây;
        # chỉ trừ thêm các biến động lực ngoài 8 biến SQI (ẩm < WP/ngập hoặc sốc nhiệt).
        score = float(sq["sqi_score"])
        if moisture < float(sq["wp_vol_pct"]) or (not allow_sat and moisture > 85.0) or (allow_sat and moisture > 95.0):
            score -= 15.0
        if temperature > 35.0 or temperature < 15.0:
            score -= 15.0
        health_score = round_half_up(float(np.clip(score, 0.0, 100.0)), 1)

        soil_health_code = classify_sqi_tier(health_score)["health_code"]
        soil_health_vi = (
            "Đất gặp rủi ro nghiêm trọng – Cần xử lý khẩn"
            if (soil_health_code == "KEM" and (ec >= 1500.0 or moisture < float(sq["wp_vol_pct"]) or ph < 5.0 or ph > 8.0 or temperature > 35.0 or temperature < 15.0))
            else V2_HEALTH_LABELS_VI[soil_health_code]
        )

        # D2: Trả thuần Top 5 TreeSHAP (không trộn _compute_influencing_factors gây song song ec_dsm/ec & ph_h2o/ph)
        all_shap = list(sq.get("shap_attributions", []))
        top_shap_factors: List[Dict[str, Any]] = [
            f for f in all_shap if abs(float(f.get("shap_value", 0.0))) > 1e-4
        ][:5]

        result["soil_health"] = {
            "code": soil_health_code,
            "label_vi": soil_health_vi,
            "base_health_score": health_score,
            "health_score": health_score,
            "model_version": self.v2_engine.soil_model_version,
        }
        result["shap_top_factors"] = top_shap_factors

        result["soil_hydraulics"] = {
            "usda_texture": sq["usda_texture"],
            "usda_texture_vi": sq["usda_texture_vi"],
            "fc_vol_pct": sq["fc_vol_pct"],
            "wp_vol_pct": sq["wp_vol_pct"],
            "awc_vol_pct": sq["awc_vol_pct"],
            "madp_vol_pct": sq["madp_vol_pct"],
            "moisture_status": sq["moisture_status"],
            "moisture_status_vi": sq["moisture_status_vi"],
            "sqi_score": sq["sqi_score"],
            "sqi_tier": sq["sqi_tier"],
            "sqi_field_pred": sq["sqi_field_pred"],
            "bdod_gcm3": sq["bdod_gcm3"],
            "soc_gkg": sq["soc_gkg"],
            "cec_cmolkg": sq["cec_cmolkg"],
            "env_context": sq["env_context"],
            "shap_attributions": all_shap,
        }

        # 4. Model 1: Crop SDM v1.2 + Hậu xử lý sinh lý (Physiological Post-Filter theo EC & pH thực đo)
        all_scored_raw = self.v2_engine._score_all_crops(
            lat=latitude,
            lon=longitude,
            ph_override=ph,
        )
        all_scored_adj = self._apply_physiological_post_filter(
            all_scored_raw,
            ec=ec,
            ph=ph,
            env_context=sq.get("env_context"),
        )
        result["crop_recommendations"] = [
            {**item, "rank": idx} for idx, item in enumerate(all_scored_adj[:5], start=1)
        ]
        perennial_adj = [c for c in all_scored_adj if c["risk_tier"] == "perennial_high_capex"]
        short_mid_adj = [c for c in all_scored_adj if c["risk_tier"] != "perennial_high_capex"]
        result["crop_recommendations_by_group"] = {
            "perennial_strategic": [{**item, "rank": idx} for idx, item in enumerate(perennial_adj[:3], start=1)],
            "short_mid_rotation": [{**item, "rank": idx} for idx, item in enumerate(short_mid_adj[:3], start=1)],
        }
        target_cid = str(target_crop_id).strip() if target_crop_id else None
        target_match = next((c for c in all_scored_adj if c["crop_id"] == target_cid), None) if target_cid else None
        result["target_crop_evaluation"] = (
            self._build_target_crop_advisory(target_match, risk_level="LOW", crop_prerequisite_note=None)
            if target_match is not None
            else None
        )
        result["model_b_version"] = self.v2_engine.crop_model_version

        # 5. Đánh giá Soil Profile & áp dụng Tầng 3 (Crop-Stage Agronomy + 4 trụ cột + Phác đồ)
        soil_profile = self.classify_soil_profile(
            moisture=moisture,
            ec=ec,
            ph=ph,
            soil_health_code=soil_health_code,
            soil_hydraulics=result["soil_hydraulics"],
        )
        if is_anomaly and window_size >= 3:
            soil_profile["measurement_warnings"].append(
                f"{SENSOR_GUARD_NOTES_VI.get(guard_status, 'Bất thường chuỗi đo cảm biến')} "
                f"(mẫu={window_size}, độ tin cậy={guard_conf * 100:.1f}%)."
            )
        result["soil_profile"] = soil_profile

        self.apply_stage_overlay(
            result,
            moisture=moisture,
            temperature=temperature,
            ec=ec,
            ph=ph,
            n=n,
            p=p,
            k=k,
            target_crop_id=target_crop_id,
            growth_stage=normalized_stage,
            season_context=season_context,
            npk_is_lab_verified=npk_is_lab_verified,
        )

        return result