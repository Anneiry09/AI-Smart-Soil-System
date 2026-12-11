from datetime import datetime, timezone
from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import JSONResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import require_admin_auth
from app.modules.farms.models import Zone
from app.modules.recommendations.schemas import (
    AIEvaluationHistoryItem,
    CareActionCreate,
    CareActionResponse,
)
from app.modules.recommendations.service import (
    compute_ai_evaluation_for_device,
    resolve_farm_coords,
)
from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.models import AIEvaluation, CareAction
from app.modules.soil_ai.weather_service import get_weather_by_coords
from app.modules.telemetry.models import TelemetryRecord

router = APIRouter(prefix="/recommendations", tags=["Recommendations"])


# Các static routes (/care-actions) đặt TRƯỚC dynamic route /{device_id}
@router.post(
    "/care-actions",
    response_model=CareActionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ghi nhận nhật ký chăm sóc thực tế (tưới nước, bón vôi, rửa mặn...)",
    dependencies=[Depends(require_admin_auth)],
)
def create_care_action(payload: CareActionCreate, db: Session = Depends(get_db)):
    zone = db.query(Zone).filter(Zone.id == payload.zone_id).first()
    if not zone:
        raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")
    action = CareAction(**payload.model_dump())
    db.add(action)
    db.commit()
    db.refresh(action)
    return action


@router.get(
    "/care-actions/{zone_id}",
    response_model=List[CareActionResponse],
    summary="Lấy lịch sử nhật ký chăm sóc của một khu vực",
)
def list_care_actions(zone_id: int, db: Session = Depends(get_db)):
    return (
        db.query(CareAction)
        .filter(CareAction.zone_id == zone_id)
        .order_by(desc(CareAction.performed_at))
        .limit(50)
        .all()
    )


@router.get(
    "/{device_id}/history",
    response_model=List[AIEvaluationHistoryItem],
    summary="Lấy lịch sử các bản ghi chẩn đoán AI đã lưu",
)
def get_ai_evaluation_history(device_id: str, db: Session = Depends(get_db)):
    return (
        db.query(AIEvaluation)
        .filter(AIEvaluation.device_id == device_id)
        .order_by(desc(AIEvaluation.created_at))
        .limit(50)
        .all()
    )


@router.get(
    "/{device_id}",
    summary="Lấy chẩn đoán & khuyến nghị AI mới nhất (chỉ đọc, ưu tiên snapshot đã lưu)",
)
def get_recommendations_for_device(device_id: str, db: Session = Depends(get_db)):
    """
    Endpoint chỉ đọc (không mutate DB):
    - Kiểm tra trạng thái ONLINE / OFFLINE (< 60s) theo bản ghi telemetry mới nhất.
    - Kiểm tra lỗi phần cứng Lớp 0 trên bản ghi mới nhất.
    - Ưu tiên đọc snapshot AIEvaluation mới nhất; chỉ tính fallback read-only nếu chưa có snapshot.
    """
    latest_record = (
        db.query(TelemetryRecord)
        .filter(TelemetryRecord.device_id == device_id)
        .order_by(desc(TelemetryRecord.created_at))
        .first()
    )

    if not latest_record:
        return JSONResponse(
            status_code=200,
            content={
                "status": "NO_DATA",
                "data": None,
                "message": f"Chưa có dữ liệu đo đạc nào cho thiết bị '{device_id}'",
                "device_id": device_id,
                "is_online": False,
            },
        )

    now_dt = datetime.now(timezone.utc)
    rec_time = latest_record.created_at
    if rec_time:
        if rec_time.tzinfo is None:
            rec_time = rec_time.replace(tzinfo=timezone.utc)
        age_seconds = abs((now_dt - rec_time).total_seconds())
    else:
        age_seconds = 999999.0

    is_online = bool(age_seconds <= 60.0)
    device_status = "ONLINE" if is_online else "OFFLINE"

    latest_err = SoilAIEvaluator.check_hardware_error(
        moisture=float(latest_record.moisture),
        temperature=float(latest_record.temperature),
        ec=float(latest_record.ec),
        ph=float(latest_record.ph),
        n=float(latest_record.nitrogen or 0.0),
        p=float(latest_record.phosphorus or 0.0),
        k=float(latest_record.potassium or 0.0),
    )
    if latest_err is not None:
        lat, lon = resolve_farm_coords(db, device_id)
        weather = get_weather_by_coords(lat, lon)
        return {
            "device_id": device_id,
            "measured_at": str(latest_record.created_at),
            "is_online": is_online,
            "device_status": device_status,
            "last_seen_seconds": round(age_seconds, 1),
            "sample_count": 0,
            "weather": weather,
            "telemetry": {
                "moisture": latest_record.moisture,
                "temperature": latest_record.temperature,
                "ec": latest_record.ec,
                "ph": latest_record.ph,
                "nitrogen": latest_record.nitrogen,
                "phosphorus": latest_record.phosphorus,
                "potassium": latest_record.potassium,
            },
            "ai_evaluation": latest_err,
        }

    # Ưu tiên đọc snapshot đã được BackgroundTasks lưu vào ai_evaluations
    latest_eval = (
        db.query(AIEvaluation)
        .filter(AIEvaluation.device_id == device_id)
        .order_by(desc(AIEvaluation.created_at))
        .first()
    )
    if latest_eval and latest_eval.payload_snapshot:
        snap = latest_eval.payload_snapshot
        snap_weather = snap.get("weather")
        if not snap_weather:
            lat, lon = resolve_farm_coords(db, device_id)
            snap_weather = get_weather_by_coords(lat, lon)
        return {
            "evaluation_id": latest_eval.id,
            "device_id": device_id,
            "measured_at": str(latest_record.created_at),
            "is_online": is_online,
            "device_status": device_status,
            "last_seen_seconds": round(age_seconds, 1),
            "sample_count": snap.get("sample_count", 1),
            "weather": snap_weather,
            "telemetry": snap.get("telemetry"),
            "ai_evaluation": snap.get("ai_evaluation"),
        }

    # Read-only fallback nếu chưa có snapshot nào trong DB
    computed = compute_ai_evaluation_for_device(db, device_id)
    if not computed:
        lat, lon = resolve_farm_coords(db, device_id)
        weather = get_weather_by_coords(lat, lon)
        return {
            "device_id": device_id,
            "measured_at": str(latest_record.created_at),
            "is_online": is_online,
            "device_status": device_status,
            "last_seen_seconds": round(age_seconds, 1),
            "sample_count": 0,
            "weather": weather,
            "telemetry": {
                "moisture": latest_record.moisture,
                "temperature": latest_record.temperature,
                "ec": latest_record.ec,
                "ph": latest_record.ph,
                "nitrogen": latest_record.nitrogen,
                "phosphorus": latest_record.phosphorus,
                "potassium": latest_record.potassium,
            },
            "ai_evaluation": latest_err,
        }

    return {
        "evaluation_id": None,
        "device_id": device_id,
        "measured_at": str(latest_record.created_at),
        "is_online": is_online,
        "device_status": device_status,
        "last_seen_seconds": round(age_seconds, 1),
        "sample_count": computed["sample_count"],
        "weather": computed["weather"],
        "telemetry": computed["telemetry"],
        "ai_evaluation": computed["ai_evaluation"],
    }
