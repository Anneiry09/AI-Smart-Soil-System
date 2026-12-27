"""
Gemini Structured Outputs Client cho phân tích thổ nhưỡng độc lập song song với Soil AI v2.
- Chỉ nhận dữ liệu thực địa độc lập (7-in-1 cảm biến, GPS, thời tiết, cây/giai đoạn, loại đất user chọn).
- KHÔNG nhận kết quả hay điểm số từ Soil AI nội bộ để đảm bảo so sánh khách quan.
- Bắt buộc gắn cảnh báo N/P/K từ cảm biến RS485 là giá trị nội suy theo EC, độ chính xác thấp.
- Dùng httpx REST thuần (nhẹ RAM cho VPS 4 GB) và gửi API key qua header x-goog-api-key.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import logging
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

from app.core.config import settings

logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta/models"

RS485_NPK_DISCLAIMER_VI = (
    "Lưu ý: Chỉ số N-P-K từ cảm biến RS485 7-in-1 là giá trị nội suy gián tiếp theo EC, "
    "độ chính xác thấp — chỉ dùng tham khảo, không dùng để định lượng phân bón cứng."
)

VALID_RISK_LEVELS = {"LOW", "MEDIUM", "HIGH", "CRITICAL"}
VALID_PILLAR_STATUSES = {"TOT", "CANH_BAO", "NGUY_HIEM"}
VALID_ACTION_PRIORITIES = {"KHAN_CAP", "CHAM_SOC", "THEO_DOI"}
VALID_STAGE_STATUSES = {"OPTIMAL", "ATTENTION", "RISK"}
VALID_CHECK_STATUSES = {"OPTIMAL", "WARNING", "RISK"}

SYSTEM_INSTRUCTION_VI = (
    "Bạn là chuyên gia nông học và thổ nhưỡng Việt Nam. Hãy phân tích mẫu đất hoàn toàn độc lập "
    "dựa trên dữ liệu cảm biến, vị trí GPS, thời tiết và thông tin cây trồng/giai đoạn được cung cấp, "
    "trả về JSON đúng schema yêu cầu bằng tiếng Việt ngắn gọn, rõ ràng cho nông dân.\n"
    "QUY TẮC BẮT BUỘC:\n"
    "1. Khi `npk_reliability` là `rs485_ec_interpolated_low_accuracy`, các chỉ số N, P, K từ cảm biến RS485 "
    "CHỈ LÀ NỘI SUY từ độ dẫn điện EC, KHÔNG có độ chính xác như phân tích phòng thí nghiệm: "
    "TUYỆT ĐỐI không kết luận chắc chắn thiếu/thừa N-P-K nặng và không kê liều lượng phân bón cứng chỉ dựa vào N-P-K cảm biến; "
    "hãy ưu tiên đánh giá Độ ẩm, Nhiệt độ, pH, EC, điều kiện khí hậu/GPS và yêu cầu sinh lý của cây trồng.\n"
    "2. Khi N, P hoặc K là `null`, coi như chưa đo được (KHÔNG coi là bằng 0 mg/kg).\n"
    "3. Chấm `health_score` (0–100) khách quan, nhất quán với `risk_level` (`LOW`/`MEDIUM`/`HIGH`/`CRITICAL`), "
    "cung cấp 4 trụ cột (`physical`, `chemical_ph`, `salinity_ec`, `nutrition_npk`), tối đa 5 gợi ý cây trồng phù hợp vùng địa lý, "
    "và 2–4 bước `action_plan` có thứ tự ưu tiên rõ ràng (`KHAN_CAP`/`CHAM_SOC`/`THEO_DOI`).\n"
    "4. Nếu có `target_crop` thì điền `target_crop_evaluation`; nếu có `growth_stage` thì điền `stage_soil_analysis` "
    "gồm các thẻ kiểm tra độ ẩm, pH, EC, nhiệt độ và cân đối dinh dưỡng theo đúng giai đoạn."
)

GEMINI_RESPONSE_SCHEMA: Dict[str, Any] = {
    "type": "OBJECT",
    "properties": {
        "health_score": {"type": "NUMBER"},
        "health_code": {"type": "STRING"},
        "health_label_vi": {"type": "STRING"},
        "risk_level": {"type": "STRING", "enum": ["LOW", "MEDIUM", "HIGH", "CRITICAL"]},
        "primary_risk": {"type": "STRING"},
        "overall_title": {"type": "STRING"},
        "overall_summary": {"type": "STRING"},
        "crop_prerequisite_note": {"type": "STRING", "nullable": True},
        "soil_profile": {
            "type": "OBJECT",
            "properties": {
                "profile_code": {"type": "STRING"},
                "profile_name": {"type": "STRING"},
                "common_match": {"type": "STRING"},
                "tags": {"type": "ARRAY", "items": {"type": "STRING"}},
                "measurement_warnings": {"type": "ARRAY", "items": {"type": "STRING"}},
            },
            "required": ["profile_code", "profile_name", "common_match", "tags", "measurement_warnings"],
        },
        "pillars": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "key": {"type": "STRING"},
                    "title": {"type": "STRING"},
                    "value_text": {"type": "STRING"},
                    "status": {"type": "STRING", "enum": ["TOT", "CANH_BAO", "NGUY_HIEM"]},
                    "status_vi": {"type": "STRING"},
                    "short_note": {"type": "STRING"},
                },
                "required": ["key", "title", "value_text", "status", "status_vi", "short_note"],
            },
        },
        "crop_recommendations": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "crop_vi": {"type": "STRING"},
                    "crop_en": {"type": "STRING"},
                    "confidence_percent": {"type": "NUMBER"},
                },
                "required": ["crop_vi", "crop_en", "confidence_percent"],
            },
        },
        "action_plan": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {
                    "step": {"type": "INTEGER"},
                    "priority": {"type": "STRING", "enum": ["KHAN_CAP", "CHAM_SOC", "THEO_DOI"]},
                    "priority_vi": {"type": "STRING"},
                    "title": {"type": "STRING"},
                    "detail": {"type": "STRING"},
                },
                "required": ["step", "priority", "priority_vi", "title", "detail"],
            },
        },
        "target_crop_evaluation": {
            "type": "OBJECT",
            "nullable": True,
            "properties": {
                "crop_id": {"type": "STRING"},
                "crop_vi": {"type": "STRING"},
                "confidence_percent": {"type": "NUMBER"},
                "recommended": {"type": "BOOLEAN"},
                "recommendation_tier": {"type": "STRING"},
                "tier_label_vi": {"type": "STRING"},
                "advisory_vi": {"type": "STRING"},
            },
            "required": [
                "crop_id",
                "crop_vi",
                "confidence_percent",
                "recommended",
                "recommendation_tier",
                "tier_label_vi",
                "advisory_vi",
            ],
        },
        "stage_soil_analysis": {
            "type": "OBJECT",
            "nullable": True,
            "properties": {
                "growth_stage": {"type": "STRING"},
                "growth_stage_vi": {"type": "STRING"},
                "stage_score": {"type": "NUMBER"},
                "stage_status": {"type": "STRING", "enum": ["OPTIMAL", "ATTENTION", "RISK"]},
                "stage_status_vi": {"type": "STRING"},
                "stage_warnings": {"type": "ARRAY", "items": {"type": "STRING"}},
                "npk_disclaimer_vi": {"type": "STRING", "nullable": True},
                "parameter_checks": {
                    "type": "ARRAY",
                    "items": {
                        "type": "OBJECT",
                        "properties": {
                            "key": {"type": "STRING"},
                            "label_vi": {"type": "STRING"},
                            "current_text": {"type": "STRING"},
                            "target_text": {"type": "STRING"},
                            "status": {"type": "STRING", "enum": ["OPTIMAL", "WARNING", "RISK"]},
                            "status_vi": {"type": "STRING"},
                            "note_vi": {"type": "STRING"},
                        },
                        "required": [
                            "key",
                            "label_vi",
                            "current_text",
                            "target_text",
                            "status",
                            "status_vi",
                            "note_vi",
                        ],
                    },
                },
            },
            "required": [
                "growth_stage",
                "growth_stage_vi",
                "stage_score",
                "stage_status",
                "stage_status_vi",
                "stage_warnings",
                "parameter_checks",
            ],
        },
    },
    "required": [
        "health_score",
        "health_code",
        "health_label_vi",
        "risk_level",
        "primary_risk",
        "overall_title",
        "overall_summary",
        "soil_profile",
        "pillars",
        "crop_recommendations",
        "action_plan",
    ],
}


@dataclass(frozen=True)
class GeminiSoilInput:
    moisture: float
    temperature: float
    ec: float
    ph: float
    nitrogen: Optional[float] = None
    phosphorus: Optional[float] = None
    potassium: Optional[float] = None
    npk_is_lab_verified: bool = False
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    weather: Optional[Dict[str, Any]] = None
    target_crop_id: Optional[str] = None
    target_crop_vi: Optional[str] = None
    growth_stage: Optional[str] = None
    growth_stage_vi: Optional[str] = None
    days_since_planting: Optional[int] = None
    planting_year: Optional[int] = None
    soil_texture_override: Optional[str] = None
    sample_count: int = 1
    measured_at: Optional[str] = None


@dataclass(frozen=True)
class GeminiAnalysisOutcome:
    ok: bool
    model_used: str
    latency_ms: int
    evaluation: Optional[Dict[str, Any]]
    error_message: Optional[str] = None
    rate_limited: bool = False
    from_cache: bool = False


_GEMINI_GUARD_LOCK = threading.Lock()
_GEMINI_CACHE: "OrderedDict[str, Tuple[float, GeminiAnalysisOutcome]]" = OrderedDict()
_GEMINI_CACHE_MAX_SIZE = 64
_GEMINI_CACHE_TTL_SECONDS = 1800.0
_GEMINI_429_COOLDOWN_UNTIL: float = 0.0
_GEMINI_DEFAULT_429_COOLDOWN_SECONDS = 60.0


def reset_gemini_runtime_guards() -> None:
    """Đặt lại cache TTL và bộ đếm cooldown 429 (dùng cho kiểm thử đơn vị offline)."""
    global _GEMINI_429_COOLDOWN_UNTIL
    with _GEMINI_GUARD_LOCK:
        _GEMINI_CACHE.clear()
        _GEMINI_429_COOLDOWN_UNTIL = 0.0


def get_gemini_rate_limit_remaining_seconds(now_mono: Optional[float] = None) -> float:
    now = time.monotonic() if now_mono is None else float(now_mono)
    with _GEMINI_GUARD_LOCK:
        return max(0.0, _GEMINI_429_COOLDOWN_UNTIL - now)


def _compute_gemini_cache_key(primary_model: str, user_payload: Dict[str, Any]) -> str:
    stable = dict(user_payload)
    stable.pop("measured_at", None)
    raw = json.dumps({"model": primary_model, "payload": stable}, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse_retry_after_seconds(headers: Any) -> float:
    raw = headers.get("retry-after") if hasattr(headers, "get") else None
    if raw is not None:
        try:
            val = float(str(raw).strip())
            if val > 0:
                return max(5.0, min(300.0, val))
        except ValueError:
            pass
    return _GEMINI_DEFAULT_429_COOLDOWN_SECONDS


def _clamp_float(val: Any, lo: float, hi: float, default: float) -> float:
    try:
        num = float(val)
    except (TypeError, ValueError):
        return default
    if num != num:  # NaN check
        return default
    return round(max(lo, min(hi, num)), 2)


def build_gemini_user_payload(inp: GeminiSoilInput) -> Dict[str, Any]:
    """Đóng gói dữ liệu đầu vào thực địa độc lập 100% (không chứa bất kỳ kết quả AI nội bộ nào)."""
    weather_clean: Optional[Dict[str, Any]] = None
    if isinstance(inp.weather, dict):
        weather_clean = {
            "location": inp.weather.get("location"),
            "temperature_c": inp.weather.get("temperature"),
            "humidity_pct": inp.weather.get("humidity"),
            "rainfall_mm": inp.weather.get("rainfall"),
        }

    return {
        "sensor_readings": {
            "moisture_pct": round(float(inp.moisture), 2),
            "temperature_c": round(float(inp.temperature), 2),
            "ec_us_cm": round(float(inp.ec), 2),
            "ph": round(float(inp.ph), 2),
            "nitrogen_mg_kg": round(float(inp.nitrogen), 2) if inp.nitrogen is not None else None,
            "phosphorus_mg_kg": round(float(inp.phosphorus), 2) if inp.phosphorus is not None else None,
            "potassium_mg_kg": round(float(inp.potassium), 2) if inp.potassium is not None else None,
        },
        "npk_reliability": (
            "lab_verified" if inp.npk_is_lab_verified else "rs485_ec_interpolated_low_accuracy"
        ),
        "npk_warning_note": (
            None
            if inp.npk_is_lab_verified
            else RS485_NPK_DISCLAIMER_VI
        ),
        "location": {
            "latitude": round(float(inp.latitude), 6) if inp.latitude is not None else None,
            "longitude": round(float(inp.longitude), 6) if inp.longitude is not None else None,
        },
        "weather": weather_clean,
        "crop_context": {
            "target_crop_id": inp.target_crop_id,
            "target_crop_vi": inp.target_crop_vi,
            "growth_stage": inp.growth_stage,
            "growth_stage_vi": inp.growth_stage_vi,
            "days_since_planting": inp.days_since_planting,
            "planting_year": inp.planting_year,
            "user_declared_soil_type": inp.soil_texture_override,
        },
        "sample_count": int(inp.sample_count or 1),
        "measured_at": inp.measured_at,
    }


def normalize_gemini_evaluation(
    raw: Dict[str, Any],
    inp: GeminiSoilInput,
    model_used: str,
) -> Dict[str, Any]:
    """Chuẩn hóa JSON từ Gemini sang đúng hợp đồng ai_evaluation mà Mobile & Web đang dùng."""
    score = _clamp_float(raw.get("health_score"), 0.0, 100.0, 50.0)
    risk_raw = str(raw.get("risk_level") or "MEDIUM").strip().upper()
    risk_level = risk_raw if risk_raw in VALID_RISK_LEVELS else "MEDIUM"

    health_code = str(raw.get("health_code") or "").strip().upper()
    if not health_code:
        health_code = "GOOD" if score >= 75 else ("WARNING" if score >= 45 else "CRITICAL")
    health_label_vi = str(raw.get("health_label_vi") or "").strip() or (
        "Đất khỏe" if score >= 75 else ("Cần lưu ý" if score >= 45 else "Cần cải tạo")
    )

    raw_profile = raw.get("soil_profile") if isinstance(raw.get("soil_profile"), dict) else {}
    warnings = [
        str(w).strip()
        for w in (raw_profile.get("measurement_warnings") or [])
        if str(w).strip()
    ]
    if not inp.npk_is_lab_verified and not any("nội suy" in w.lower() for w in warnings):
        warnings.append(RS485_NPK_DISCLAIMER_VI)

    soil_profile = {
        "profile_code": str(raw_profile.get("profile_code") or "DAT_TRUNG_TINH_ON_DINH").strip(),
        "profile_name": str(raw_profile.get("profile_name") or "Hồ sơ đất (Gemini AI)").strip(),
        "common_match": str(raw_profile.get("common_match") or "").strip(),
        "tags": [str(t).strip() for t in (raw_profile.get("tags") or []) if str(t).strip()][:6],
        "measurement_warnings": warnings,
    }

    pillars: List[Dict[str, Any]] = []
    for idx, p in enumerate(raw.get("pillars") or []):
        if not isinstance(p, dict):
            continue
        p_status = str(p.get("status") or "TOT").strip().upper()
        if p_status not in VALID_PILLAR_STATUSES:
            p_status = "CANH_BAO"
        pillars.append(
            {
                "key": str(p.get("key") or f"pillar_{idx + 1}").strip(),
                "title": str(p.get("title") or "Chỉ số").strip(),
                "value_text": str(p.get("value_text") or "--").strip(),
                "status": p_status,
                "status_vi": str(p.get("status_vi") or "Theo dõi").strip(),
                "short_note": str(p.get("short_note") or "").strip(),
            }
        )

    crops: List[Dict[str, Any]] = []
    for c in (raw.get("crop_recommendations") or [])[:5]:
        if not isinstance(c, dict):
            continue
        conf_pct = _clamp_float(c.get("confidence_percent"), 0.0, 100.0, 50.0)
        crops.append(
            {
                "crop_vi": str(c.get("crop_vi") or "").strip() or "Cây trồng phù hợp",
                "crop_en": str(c.get("crop_en") or "").strip(),
                "confidence": round(conf_pct / 100.0, 4),
                "confidence_percent": conf_pct,
            }
        )
    crops.sort(key=lambda item: item["confidence_percent"], reverse=True)

    action_plan: List[Dict[str, Any]] = []
    for idx, step_item in enumerate((raw.get("action_plan") or [])[:6], start=1):
        if not isinstance(step_item, dict):
            continue
        prio = str(step_item.get("priority") or "CHAM_SOC").strip().upper()
        if prio not in VALID_ACTION_PRIORITIES:
            prio = "CHAM_SOC"
        prio_vi_default = {
            "KHAN_CAP": "Khẩn cấp",
            "CHAM_SOC": "Chăm sóc",
            "THEO_DOI": "Theo dõi",
        }[prio]
        action_plan.append(
            {
                "step": int(step_item.get("step") or idx),
                "priority": prio,
                "priority_vi": str(step_item.get("priority_vi") or prio_vi_default).strip(),
                "title": str(step_item.get("title") or f"Bước {idx}").strip(),
                "detail": str(step_item.get("detail") or "").strip(),
            }
        )

    target_crop_eval: Optional[Dict[str, Any]] = None
    raw_tc = raw.get("target_crop_evaluation")
    if isinstance(raw_tc, dict) and (raw_tc.get("crop_id") or inp.target_crop_id):
        tc_pct = _clamp_float(raw_tc.get("confidence_percent"), 0.0, 100.0, 50.0)
        target_crop_eval = {
            "crop_id": str(raw_tc.get("crop_id") or inp.target_crop_id or "").strip(),
            "crop_vi": str(raw_tc.get("crop_vi") or inp.target_crop_vi or inp.target_crop_id or "").strip(),
            "suitability_score": round(tc_pct / 100.0, 4),
            "confidence_percent": tc_pct,
            "recommended": bool(raw_tc.get("recommended", tc_pct >= 55.0)),
            "recommendation_tier": str(raw_tc.get("recommendation_tier") or "MODERATE_SUITABILITY").strip(),
            "tier_label_vi": str(raw_tc.get("tier_label_vi") or "Phù hợp trung bình").strip(),
            "advisory_vi": str(raw_tc.get("advisory_vi") or "").strip(),
        }

    stage_analysis: Optional[Dict[str, Any]] = None
    raw_stage = raw.get("stage_soil_analysis")
    if isinstance(raw_stage, dict) and (raw_stage.get("growth_stage") or inp.growth_stage):
        st_status = str(raw_stage.get("stage_status") or "ATTENTION").strip().upper()
        if st_status not in VALID_STAGE_STATUSES:
            st_status = "ATTENTION"
        st_score = _clamp_float(raw_stage.get("stage_score"), 0.0, 100.0, score)
        checks: List[Dict[str, Any]] = []
        for chk in (raw_stage.get("parameter_checks") or [])[:6]:
            if not isinstance(chk, dict):
                continue
            chk_st = str(chk.get("status") or "WARNING").strip().upper()
            if chk_st not in VALID_CHECK_STATUSES:
                chk_st = "WARNING"
            checks.append(
                {
                    "key": str(chk.get("key") or "param").strip(),
                    "label_vi": str(chk.get("label_vi") or "Thông số").strip(),
                    "current_text": str(chk.get("current_text") or "--").strip(),
                    "target_text": str(chk.get("target_text") or "--").strip(),
                    "status": chk_st,
                    "status_vi": str(chk.get("status_vi") or "Theo dõi").strip(),
                    "note_vi": str(chk.get("note_vi") or "").strip(),
                }
            )
        disclaimer = str(raw_stage.get("npk_disclaimer_vi") or "").strip()
        if not inp.npk_is_lab_verified and "nội suy" not in disclaimer.lower():
            disclaimer = RS485_NPK_DISCLAIMER_VI
        stage_analysis = {
            "crop_id": inp.target_crop_id or "",
            "crop_vi": inp.target_crop_vi or (target_crop_eval["crop_vi"] if target_crop_eval else ""),
            "growth_stage": str(raw_stage.get("growth_stage") or inp.growth_stage or "").strip(),
            "growth_stage_vi": str(raw_stage.get("growth_stage_vi") or inp.growth_stage_vi or inp.growth_stage or "").strip(),
            "stage_score": st_score,
            "stage_status": st_status,
            "stage_status_vi": str(raw_stage.get("stage_status_vi") or "Đang theo dõi").strip(),
            "days_since_planting": inp.days_since_planting,
            "stage_warnings": [
                str(w).strip() for w in (raw_stage.get("stage_warnings") or []) if str(w).strip()
            ],
            "parameter_checks": checks,
            "npk_disclaimer_vi": disclaimer,
        }

    return {
        "provider": "gemini",
        "model_version": model_used,
        "is_hardware_error": False,
        "overall_title": str(raw.get("overall_title") or "Phân tích đất từ Gemini AI").strip(),
        "overall_summary": str(raw.get("overall_summary") or "").strip(),
        "primary_risk": str(raw.get("primary_risk") or health_label_vi).strip(),
        "risk_level": risk_level,
        "crop_prerequisite_note": (
            str(raw.get("crop_prerequisite_note")).strip()
            if raw.get("crop_prerequisite_note")
            else None
        ),
        "soil_health": {
            "health_score": score,
            "code": health_code,
            "label_vi": health_label_vi,
            "model_version": model_used,
        },
        "soil_profile": soil_profile,
        "pillars": pillars,
        "crop_recommendations": crops,
        "action_plan": action_plan,
        "target_crop_evaluation": target_crop_eval,
        "stage_soil_analysis": stage_analysis,
        "analysis_meta": {
            "provider": "gemini",
            "model": model_used,
            "sample_count": int(inp.sample_count or 1),
            "analyzed_at": datetime.now(timezone.utc).isoformat(),
            "npk_is_lab_verified": bool(inp.npk_is_lab_verified),
        },
    }


def _extract_candidate_text(body: Dict[str, Any]) -> str:
    candidates = body.get("candidates")
    if not isinstance(candidates, list) or not candidates:
        raise ValueError("Gemini không trả về ứng viên nội dung nào.")
    content = candidates[0].get("content") if isinstance(candidates[0], dict) else None
    parts = content.get("parts") if isinstance(content, dict) else None
    if not isinstance(parts, list) or not parts:
        raise ValueError("Phản hồi Gemini rỗng.")
    text_chunks = [
        str(p.get("text", ""))
        for p in parts
        if isinstance(p, dict) and p.get("text") and not p.get("thought")
    ]
    combined = "".join(text_chunks).strip()
    if not combined:
        raise ValueError("Không trích xuất được nội dung JSON từ Gemini.")
    return combined


class GeminiSoilAnalyzer:
    """Client gọi Gemini REST API với Structured Outputs và fallback model khi 404."""

    def __init__(
        self,
        api_key: str,
        primary_model: str = "gemini-3-flash-preview",
        fallback_model: str = "gemini-2.5-flash",
        timeout_seconds: float = 20.0,
        transport: Optional[httpx.BaseTransport] = None,
        bypass_cache: bool = False,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.primary_model = (primary_model or "gemini-3-flash-preview").strip()
        self.fallback_model = (fallback_model or "gemini-2.5-flash").strip()
        self.timeout_seconds = max(1.0, float(timeout_seconds or 20.0))
        self.transport = transport
        self.bypass_cache = bool(bypass_cache)

    @classmethod
    def from_settings(cls, *, bypass_cache: bool = False) -> "GeminiSoilAnalyzer":
        return cls(
            api_key=settings.GEMINI_API_KEY,
            primary_model=settings.GEMINI_MODEL,
            fallback_model=settings.GEMINI_FALLBACK_MODEL,
            timeout_seconds=settings.GEMINI_TIMEOUT_SECONDS,
            bypass_cache=bypass_cache,
        )

    def _sanitize_error(self, message: str) -> str:
        if self.api_key and self.api_key in message:
            message = message.replace(self.api_key, "***")
        return message[:240]

    def _build_request_body(
        self,
        inp: GeminiSoilInput,
        model_name: Optional[str] = None,
        user_payload: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        payload = user_payload if user_payload is not None else build_gemini_user_payload(inp)
        prompt_text = (
            "Hãy phân tích mẫu đất thực địa sau và trả về JSON theo đúng schema quy định:\n"
            + json.dumps(payload, ensure_ascii=False)
        )
        gen_cfg: Dict[str, Any] = {
            "responseMimeType": "application/json",
            "responseSchema": GEMINI_RESPONSE_SCHEMA,
        }
        if (model_name or self.primary_model) != "gemini-helium":
            gen_cfg["temperature"] = 0.2
        return {
            "system_instruction": {"parts": [{"text": SYSTEM_INSTRUCTION_VI}]},
            "contents": [{"role": "user", "parts": [{"text": prompt_text}]}],
            "generationConfig": gen_cfg,
        }

    def analyze(self, inp: GeminiSoilInput, *, bypass_cache: bool = False) -> GeminiAnalysisOutcome:
        global _GEMINI_429_COOLDOWN_UNTIL

        if not self.api_key:
            return GeminiAnalysisOutcome(
                ok=False,
                model_used=self.primary_model,
                latency_ms=0,
                evaluation=None,
                error_message="Chưa cấu hình GEMINI_API_KEY trên máy chủ.",
            )

        user_payload = build_gemini_user_payload(inp)
        cache_key = _compute_gemini_cache_key(self.primary_model, user_payload)
        now_mono = time.monotonic()

        if not (bypass_cache or self.bypass_cache):
            with _GEMINI_GUARD_LOCK:
                cached = _GEMINI_CACHE.get(cache_key)
                if cached is not None:
                    exp_ts, cached_outcome = cached
                    if now_mono < exp_ts:
                        _GEMINI_CACHE.move_to_end(cache_key)
                        return GeminiAnalysisOutcome(
                            ok=cached_outcome.ok,
                            model_used=cached_outcome.model_used,
                            latency_ms=0,
                            evaluation=json.loads(json.dumps(cached_outcome.evaluation)) if cached_outcome.evaluation is not None else None,
                            error_message=cached_outcome.error_message,
                            rate_limited=False,
                            from_cache=True,
                        )
                    _GEMINI_CACHE.pop(cache_key, None)

        rem_cooldown = get_gemini_rate_limit_remaining_seconds(now_mono)
        if rem_cooldown > 0.0:
            wait_s = max(1, int(round(rem_cooldown)))
            return GeminiAnalysisOutcome(
                ok=False,
                model_used=self.primary_model,
                latency_ms=0,
                evaluation=None,
                error_message=(
                    f"Gemini AI tạm nghỉ chống quá tải 429 (còn ~{wait_s}s). "
                    "Hệ thống giữ nguyên kết quả Soil AI v2 cục bộ."
                ),
                rate_limited=True,
                from_cache=False,
            )

        models_to_try = [self.primary_model]
        if self.fallback_model and self.fallback_model != self.primary_model:
            models_to_try.append(self.fallback_model)

        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key,
        }
        started = time.perf_counter()
        last_model = self.primary_model
        last_error = "Không thể kết nối tới Gemini AI."
        hit_rate_limit = False

        try:
            with httpx.Client(
                timeout=self.timeout_seconds,
                transport=self.transport,
            ) as client:
                for idx, model_name in enumerate(models_to_try):
                    last_model = model_name
                    request_body = self._build_request_body(
                        inp,
                        model_name=model_name,
                        user_payload=user_payload,
                    )
                    url = f"{GEMINI_API_BASE}/{model_name}:generateContent"
                    try:
                        resp = client.post(url, headers=headers, json=request_body)
                    except httpx.TimeoutException:
                        last_error = "Quá thời gian chờ phản hồi từ Gemini AI."
                        break
                    except httpx.HTTPError as exc:
                        last_error = self._sanitize_error(
                            f"Lỗi kết nối tới Gemini AI: {type(exc).__name__}"
                        )
                        break

                    if resp.status_code == 404 and idx + 1 < len(models_to_try):
                        logger.info(
                            "Gemini model '%s' returned 404; falling back to '%s'",
                            model_name,
                            models_to_try[idx + 1],
                        )
                        continue

                    if resp.status_code == 429:
                        retry_s = _parse_retry_after_seconds(resp.headers)
                        with _GEMINI_GUARD_LOCK:
                            _GEMINI_429_COOLDOWN_UNTIL = max(
                                _GEMINI_429_COOLDOWN_UNTIL,
                                time.monotonic() + retry_s,
                            )
                        hit_rate_limit = True
                        last_error = (
                            f"Gemini AI tạm thời chạm giới hạn lưu lượng (429, tạm dừng ~{int(round(retry_s))}s). "
                            "Hệ thống giữ nguyên kết quả Soil AI v2 cục bộ."
                        )
                        break

                    if resp.status_code >= 400:
                        last_error = f"Gemini AI trả về lỗi HTTP {resp.status_code}."
                        break

                    try:
                        body = resp.json()
                        raw_text = _extract_candidate_text(body)
                        parsed = json.loads(raw_text)
                        if not isinstance(parsed, dict):
                            raise ValueError("JSON trả về không phải object.")
                        normalized = normalize_gemini_evaluation(parsed, inp, model_used=model_name)
                    except (ValueError, KeyError, TypeError) as exc:
                        last_error = self._sanitize_error(
                            f"Phản hồi Gemini AI không đúng định dạng dữ liệu: {exc}"
                        )
                        break

                    latency_ms = int((time.perf_counter() - started) * 1000)
                    outcome = GeminiAnalysisOutcome(
                        ok=True,
                        model_used=model_name,
                        latency_ms=latency_ms,
                        evaluation=normalized,
                        error_message=None,
                        rate_limited=False,
                        from_cache=False,
                    )
                    with _GEMINI_GUARD_LOCK:
                        _GEMINI_CACHE[cache_key] = (time.monotonic() + _GEMINI_CACHE_TTL_SECONDS, outcome)
                        _GEMINI_CACHE.move_to_end(cache_key)
                        while len(_GEMINI_CACHE) > _GEMINI_CACHE_MAX_SIZE:
                            _GEMINI_CACHE.popitem(last=False)
                    return outcome
        except Exception as exc:  # pragma: no cover - defensive guard
            last_error = self._sanitize_error(f"Lỗi không mong muốn khi gọi Gemini AI: {type(exc).__name__}")

        latency_ms = int((time.perf_counter() - started) * 1000)
        return GeminiAnalysisOutcome(
            ok=False,
            model_used=last_model,
            latency_ms=latency_ms,
            evaluation=None,
            error_message=last_error,
            rate_limited=hit_rate_limit,
            from_cache=False,
        )
