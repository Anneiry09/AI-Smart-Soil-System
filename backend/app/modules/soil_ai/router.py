from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field, FiniteFloat, field_validator

from app.core.config import settings
from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.gemini_client import GeminiSoilAnalyzer, GeminiSoilInput
from app.modules.soil_ai.stage_agronomy import (
    CANONICAL_GROWTH_STAGES,
    StageAgronomyAnalyzer,
    normalize_growth_stage,
)
from app.modules.soil_ai.v2_engine import load_soil_texture_presets

router = APIRouter(prefix="/soil-ai", tags=["Soil AI Evaluation"])


class RawSampleItem(BaseModel):
    moisture: FiniteFloat = Field(..., description="Độ ẩm đất (%)")
    temperature: FiniteFloat = Field(..., description="Nhiệt độ đất (°C)")
    ec: FiniteFloat = Field(..., description="Độ dẫn điện EC (uS/cm)")
    ph: FiniteFloat = Field(..., description="Độ chua pH (0-14)")


class SoilEvaluationRequest(BaseModel):
    moisture: FiniteFloat = Field(..., description="Độ ẩm đất (%)", examples=[45.0])
    temperature: FiniteFloat = Field(..., description="Nhiệt độ đất (°C)", examples=[28.5])
    ec: FiniteFloat = Field(..., description="Độ dẫn điện EC (uS/cm)", examples=[720.0])
    ph: FiniteFloat = Field(..., description="Độ chua pH (0-14)", examples=[6.5])
    nitrogen: Optional[FiniteFloat] = Field(None, description="Đạm N (ppm — cảm biến RS485 nội suy từ EC, không dùng chấm điểm AI trừ khi bật npk_is_lab_verified)", examples=[60.0])
    phosphorus: Optional[FiniteFloat] = Field(None, description="Lân P (ppm — tùy chọn)", examples=[28.0])
    potassium: Optional[FiniteFloat] = Field(None, description="Kali K (ppm — tùy chọn)", examples=[95.0])
    npk_is_lab_verified: bool = Field(
        False,
        description="Bật true CHỈ khi N-P-K là kết quả phân tích phòng Lab thực tế (mặc định false cho que đo RS485 7-in-1)",
    )
    humidity: Optional[FiniteFloat] = Field(None, description="Độ ẩm không khí (%)", examples=[75.0])
    rainfall: Optional[FiniteFloat] = Field(None, description="Lượng mưa (mm)", examples=[150.0])
    latitude: Optional[FiniteFloat] = Field(None, ge=-90.0, le=90.0, description="Vĩ độ GPS tại điểm đo", examples=[11.94])
    longitude: Optional[FiniteFloat] = Field(None, ge=-180.0, le=180.0, description="Kinh độ GPS tại điểm đo", examples=[108.45])
    raw_samples: Optional[List[RawSampleItem]] = Field(
        None,
        max_length=50,
        description="Chuỗi mẫu thô (1..15 mẫu, tối đa 50) dùng cho Model 2A Sensor Guard",
    )
    target_crop_id: Optional[str] = Field(
        None,
        max_length=60,
        description="Mã cây đang trồng thuộc danh mục 29 cây chuẩn AI (để trống nếu là đất trống)",
    )
    growth_stage: Optional[str] = Field(
        None,
        max_length=30,
        description="Giai đoạn sinh trưởng hiện tại (fallow_prep | seedling | vegetative | flowering | fruiting | pre_harvest | post_harvest)",
    )
    planting_year: Optional[int] = Field(
        None,
        ge=1970,
        description="Năm trồng cây (tùy chọn, vd: 2022; không vượt quá năm hiện tại)",
    )
    days_since_planting: Optional[int] = Field(
        None,
        ge=0,
        le=20000,
        description="Số ngày kể từ lúc xuống giống (tương thích ngược; ưu tiên planting_year nếu truyền cả hai)",
    )
    soil_texture_override: Optional[str] = Field(
        None,
        max_length=60,
        description="Ghi đè loại đất thực địa tùy chọn (vd: sand, loamy_sand, sandy_loam, loam, red_basalt, alluvial_clay, acid_sulfate hoặc tiếng Việt tương đương)",
    )
    include_gemini: bool = Field(
        False,
        description="Bật true để chạy song song phân tích độc lập từ Gemini AI (mặc định false để giữ độ trễ ~15 ms)",
    )

    @field_validator("planting_year")
    @classmethod
    def validate_planting_year_not_in_future(cls, v: Optional[int]) -> Optional[int]:
        if v is not None:
            cur_year = datetime.now().year
            if v > cur_year:
                raise ValueError(f"Năm trồng ({v}) không được vượt quá năm hiện tại ({cur_year}).")
        return v

@router.post(
    "/evaluate",
    summary="Đánh giá sức khỏe đất và gợi ý cây trồng thời gian thực",
    response_description="Kết quả phân tích AI và khuyến nghị nông học"
)
def evaluate_soil(
    payload: SoilEvaluationRequest,
    current_user: User = Depends(get_current_user),
):
    """
    Endpoint tiếp nhận dữ liệu 7 chỉ số đất (kèm GPS & chuỗi mẫu thô tùy chọn) để:
    1. Lọc lỗi phần cứng RS485 (Lớp 0)
    2. Kiểm định chuỗi cảm biến bằng Model 2A Sensor Guard (`soil-guard-sqi-v1.1`)
    3. Hợp nhất SoilGrids + Pedotransfer (FC/WP/AWC/MADP) + SQI & TreeSHAP (Model 2B)
    4. Gợi ý Top 5 cây trồng theo vùng sinh thái (Model 1 `crop-sdm-v1.2`, 29 cây)
    5. Đánh giá 4 trụ cột thổ nhưỡng, Soil Profile & Phác đồ hành động
    """
    evaluator = SoilAIEvaluator.get_instance()
    raw_samples_dicts = (
        [
            {
                "moisture": s.moisture,
                "temperature": s.temperature,
                "ec_us": s.ec,
                "ph_raw": s.ph,
            }
            for s in payload.raw_samples
        ]
        if payload.raw_samples
        else None
    )
    analysis_meta = {
        "sample_count": len(raw_samples_dicts) if raw_samples_dicts else 1,
        "analyzed_at": datetime.now().isoformat(),
        "aggregation": "raw_batch_input" if raw_samples_dicts else "direct_input",
    }
    normalized_stage: Optional[str] = None
    if payload.growth_stage is not None and payload.growth_stage.strip():
        normalized_stage = normalize_growth_stage(payload.growth_stage)
        if normalized_stage is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Giai đoạn '{payload.growth_stage}' không hợp lệ. Các mã chuẩn: {', '.join(CANONICAL_GROWTH_STAGES)}.",
            )

    season_context_data: dict = {}
    if payload.planting_year is not None:
        season_context_data["planting_year"] = payload.planting_year
    if payload.days_since_planting is not None:
        season_context_data["days_since_planting"] = payload.days_since_planting
    season_context = season_context_data or None

    result = evaluator.evaluate(
        moisture=payload.moisture,
        temperature=payload.temperature,
        ec=payload.ec,
        ph=payload.ph,
        n=payload.nitrogen,
        p=payload.phosphorus,
        k=payload.potassium,
        humidity=payload.humidity,
        rainfall=payload.rainfall,
        analysis_meta=analysis_meta,
        latitude=payload.latitude,
        longitude=payload.longitude,
        raw_samples=raw_samples_dicts,
        target_crop_id=payload.target_crop_id,
        growth_stage=normalized_stage,
        season_context=season_context,
        npk_is_lab_verified=payload.npk_is_lab_verified,
        soil_texture_override=payload.soil_texture_override,
    )

    if payload.include_gemini and not result.get("is_hardware_error"):
        now_iso = datetime.now(timezone.utc).isoformat()
        if not settings.gemini_ai_enabled:
            result["gemini_meta"] = {
                "status": "DISABLED",
                "model": None,
                "updated_at": now_iso,
                "latency_ms": None,
                "error": "Gemini AI hiện chưa được bật trên máy chủ.",
            }
            result["gemini_evaluation"] = None
        else:
            stage_analyzer = StageAgronomyAnalyzer.get_instance()
            crop_meta = (
                stage_analyzer.crops.get(payload.target_crop_id)
                if payload.target_crop_id
                else None
            )
            stage_meta = (
                stage_analyzer.stage_catalog.get(normalized_stage)
                if normalized_stage
                else None
            )
            weather_dict = (
                {
                    "temperature": payload.temperature,
                    "humidity": payload.humidity,
                    "rainfall": payload.rainfall,
                }
                if (payload.humidity is not None or payload.rainfall is not None)
                else None
            )
            g_inp = GeminiSoilInput(
                moisture=payload.moisture,
                temperature=payload.temperature,
                ec=payload.ec,
                ph=payload.ph,
                nitrogen=payload.nitrogen,
                phosphorus=payload.phosphorus,
                potassium=payload.potassium,
                npk_is_lab_verified=payload.npk_is_lab_verified,
                latitude=payload.latitude,
                longitude=payload.longitude,
                weather=weather_dict,
                target_crop_id=payload.target_crop_id,
                target_crop_vi=crop_meta.get("name_vi") if isinstance(crop_meta, dict) else None,
                growth_stage=normalized_stage,
                growth_stage_vi=stage_meta.get("label_vi") if isinstance(stage_meta, dict) else None,
                days_since_planting=payload.days_since_planting,
                planting_year=payload.planting_year,
                soil_texture_override=payload.soil_texture_override,
                sample_count=len(raw_samples_dicts) if raw_samples_dicts else 1,
                measured_at=now_iso,
            )
            outcome = GeminiSoilAnalyzer.from_settings().analyze(g_inp)
            result["gemini_meta"] = {
                "status": "COMPLETED" if outcome.ok else "FAILED",
                "model": outcome.model_used,
                "updated_at": datetime.now(timezone.utc).isoformat(),
                "latency_ms": outcome.latency_ms,
                "error": outcome.error_message,
            }
            result["gemini_evaluation"] = outcome.evaluation if outcome.ok else None

    return result


@router.get(
    "/stages",
    summary="Danh mục 7 giai đoạn sinh trưởng chuẩn (kèm mốc ngày tham khảo và 7 preset loại đất VN)",
)
def list_growth_stages(
    crop_id: Optional[str] = Query(None, description="Mã cây trồng (tùy chọn) để lấy thêm mốc ngày tham khảo"),
    current_user: User = Depends(get_current_user),
):
    analyzer = StageAgronomyAnalyzer.get_instance()
    presets_raw = load_soil_texture_presets()
    soil_texture_presets = [
        {
            "id": pid,
            "label_vi": str(pdata.get("label_vi", pid)),
            "aliases": list(pdata.get("aliases") or []),
            "sand_pct": float(pdata.get("sand_pct", 0.0)),
            "clay_pct": float(pdata.get("clay_pct", 0.0)),
            "silt_pct": float(pdata.get("silt_pct", 0.0)),
        }
        for pid, pdata in presets_raw.items()
    ]
    return {
        "version": analyzer.version,
        "stages": analyzer.list_stages(crop_id=crop_id),
        "npk_disclaimer_vi": analyzer.npk_disclaimer_vi,
        "soil_texture_presets": soil_texture_presets,
    }


@router.get(
    "/crops",
    summary="Danh mục 29 cây trồng chuẩn mà hệ thống AI hỗ trợ phân tích",
)
def list_supported_crops(
    current_user: User = Depends(get_current_user),
):
    evaluator = SoilAIEvaluator.get_instance()
    crops = (
        evaluator.v2_engine.list_supported_crops()
        if evaluator.v2_engine is not None and evaluator.v2_engine.is_ready
        else []
    )
    return {"crops": crops}

@router.get(
    "/health",
    summary="Kiểm tra trạng thái nạp các model AI"
)
def get_ai_status():
    evaluator = SoilAIEvaluator.get_instance()
    v2_ready = bool(evaluator.v2_engine is not None and evaluator.v2_engine.is_ready)
    return {
        "status": "online",
        "model_a_loaded": evaluator.model_a is not None,
        "model_b_loaded": evaluator.model_b is not None,
        "anomaly_iforest_loaded": evaluator.iforest is not None,
        "tree_shap_ready": evaluator.tree_explainer is not None,
        "model_a_classes": evaluator.meta_a.get("classes", []),
        "model_b_supported_crops_count": len(evaluator.meta_b.get("classes", [])),
        "engine_version": "v2" if v2_ready else "v1-legacy",
        "model_a_version": evaluator.meta_a.get("model_version"),
        "model_b_version": evaluator.meta_b.get("model_version"),
        "zero_pickle": v2_ready,
        "env_grid_cells": evaluator.v2_engine.env_grid.n_cells if v2_ready else 0,
    }
