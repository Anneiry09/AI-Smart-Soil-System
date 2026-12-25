from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, FiniteFloat

from app.modules.auth.dependencies import get_current_user
from app.modules.auth.models import User
from app.modules.soil_ai.evaluator import SoilAIEvaluator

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
    nitrogen: FiniteFloat = Field(..., description="Đạm N (ppm)", examples=[60.0])
    phosphorus: FiniteFloat = Field(..., description="Lân P (ppm)", examples=[28.0])
    potassium: FiniteFloat = Field(..., description="Kali K (ppm)", examples=[95.0])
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
    )
    return result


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
