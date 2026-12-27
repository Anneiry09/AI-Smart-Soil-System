import copy
from datetime import datetime, timezone
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from fastapi.responses import JSONResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.core.database import get_db
from app.modules.auth.dependencies import assert_zone_owner, get_current_user
from app.modules.auth.models import User
from app.modules.farms.models import CropSeason, Device, Zone
from app.modules.farms.seasons_service import (
    build_season_context_dict,
    get_active_season_for_zone,
)
from app.modules.recommendations.schemas import (
    AIEvaluationHistoryItem,
    CareActionCreate,
    CareActionResponse,
)
from app.modules.recommendations.service import (
    build_initial_gemini_meta,
    compute_ai_evaluation_for_device,
    is_gemini_pending_stale,
    resolve_farm_coords,
    run_and_persist_gemini_for_evaluation,
)
from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.models import AIEvaluation, CareAction
from app.modules.soil_ai.v2_engine import resolve_soil_texture_preset
from app.modules.soil_ai.weather_service import get_weather_by_coords
from app.modules.telemetry.models import TelemetryRecord

router = APIRouter(prefix="/recommendations", tags=["Recommendations"])


# Các static routes (/care-actions) đặt TRƯỚC dynamic route /{device_id}
@router.post(
    "/care-actions",
    response_model=CareActionResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Ghi nhận nhật ký chăm sóc thực tế (tưới nước, bón vôi, rửa mặn...)",
)
def create_care_action(
    payload: CareActionCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_zone_owner(db, payload.zone_id, current_user)
    if payload.evaluation_id is not None:
        eval_row = (
            db.query(AIEvaluation)
            .filter(AIEvaluation.id == payload.evaluation_id)
            .first()
        )
        if eval_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy bản ghi đánh giá AI.",
            )
        if eval_row.owner_user_id != current_user.id:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Bạn không có quyền gắn nhật ký chăm sóc với đánh giá AI của tài khoản khác.",
            )

    resolved_season_id = payload.season_id
    if resolved_season_id is not None:
        season_row = (
            db.query(CropSeason)
            .filter(
                CropSeason.id == resolved_season_id,
                CropSeason.zone_id == payload.zone_id,
                CropSeason.owner_user_id == current_user.id,
            )
            .first()
        )
        if season_row is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Không tìm thấy vụ mùa hợp lệ cho lô vườn này.",
            )
    else:
        active_season = get_active_season_for_zone(
            db, payload.zone_id, owner_user_id=current_user.id
        )
        if active_season is not None:
            resolved_season_id = active_season.id

    action_data = payload.model_dump()
    action_data["season_id"] = resolved_season_id
    action = CareAction(**action_data)
    db.add(action)
    db.commit()
    db.refresh(action)
    return action


@router.get(
    "/care-actions/{zone_id}",
    response_model=List[CareActionResponse],
    summary="Lấy lịch sử nhật ký chăm sóc của một khu vực",
)
def list_care_actions(
    zone_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    assert_zone_owner(db, zone_id, current_user)
    return (
        db.query(CareAction)
        .filter(CareAction.zone_id == zone_id)
        .order_by(desc(CareAction.performed_at))
        .limit(50)
        .all()
    )


@router.post(
    "/{evaluation_id}/gemini-analyze",
    status_code=status.HTTP_202_ACCEPTED,
    summary="Kích hoạt hoặc thử phân tích lại bản ghi đánh giá AI bằng Gemini AI",
)
def trigger_gemini_analysis_for_evaluation(
    evaluation_id: int,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    eval_row = (
        db.query(AIEvaluation)
        .filter(AIEvaluation.id == evaluation_id)
        .first()
    )
    if eval_row is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Không tìm thấy bản ghi đánh giá AI.",
        )
    if eval_row.owner_user_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Bạn không có quyền chạy phân tích Gemini cho bản ghi của tài khoản khác.",
        )
    if not settings.gemini_ai_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Gemini AI hiện chưa được bật hoặc chưa cấu hình GEMINI_API_KEY trên máy chủ.",
        )

    snap = dict(eval_row.payload_snapshot or {})
    existing_meta = snap.get("gemini_meta") if isinstance(snap.get("gemini_meta"), dict) else None
    now_dt = datetime.now(timezone.utc)

    if existing_meta:
        existing_status = str(existing_meta.get("status") or "").upper()
        if existing_status == "PENDING" and not is_gemini_pending_stale(existing_meta, now=now_dt):
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Gemini AI đang xử lý bản ghi này, vui lòng chờ vài giây.",
            )
        raw_ts = existing_meta.get("updated_at")
        if raw_ts and existing_status != "PENDING":
            try:
                last_dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                if last_dt.tzinfo is None:
                    last_dt = last_dt.replace(tzinfo=timezone.utc)
                elapsed = (now_dt - last_dt).total_seconds()
                if 0 <= elapsed < settings.GEMINI_RETRY_COOLDOWN_SECONDS:
                    wait_s = max(1, int(settings.GEMINI_RETRY_COOLDOWN_SECONDS - elapsed))
                    raise HTTPException(
                        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                        detail=f"Vui lòng chờ khoảng {wait_s} giây trước khi yêu cầu Gemini phân tích lại.",
                    )
            except ValueError:
                pass

    pending_meta = build_initial_gemini_meta(enabled=True)
    snap["gemini_meta"] = pending_meta
    eval_row.payload_snapshot = snap
    flag_modified(eval_row, "payload_snapshot")
    db.commit()

    background_tasks.add_task(
        run_and_persist_gemini_for_evaluation,
        eval_row.id,
        db.get_bind(),
        True,
    )
    return {
        "evaluation_id": eval_row.id,
        "gemini_meta": pending_meta,
        "message": "Đã gửi yêu cầu phân tích tới Gemini AI.",
    }


@router.get(
    "/{device_id}/history",
    response_model=List[AIEvaluationHistoryItem],
    summary="Lấy lịch sử các bản ghi chẩn đoán AI đã lưu của người dùng",
)
def get_ai_evaluation_history(
    device_id: str,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    return (
        db.query(AIEvaluation)
        .filter(
            AIEvaluation.device_id == device_id,
            AIEvaluation.owner_user_id == current_user.id,
        )
        .order_by(desc(AIEvaluation.created_at), desc(AIEvaluation.id))
        .limit(50)
        .all()
    )


@router.get(
    "/{device_id}",
    summary="Lấy chẩn đoán & khuyến nghị AI mới nhất của người dùng (ưu tiên snapshot đã lưu)",
)
def get_recommendations_for_device(
    device_id: str,
    zone_id: Optional[int] = Query(None, description="Lọc theo lô vườn để AI phân tích theo cây đang trồng của lô"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """
    Endpoint chỉ đọc (không mutate DB):
    - Cô lập hoàn toàn theo owner_user_id == current_user.id và is_field_soil == True.
    - Nếu thiết bị hiện không thuộc quyền sở hữu của current_user thì báo is_online=False, OFFLINE.
    """
    selected_zone: Optional[Zone] = None
    if zone_id is not None:
        selected_zone = assert_zone_owner(db, zone_id, current_user)

    record_query = db.query(TelemetryRecord).filter(
        TelemetryRecord.device_id == device_id,
        TelemetryRecord.owner_user_id == current_user.id,
        TelemetryRecord.is_field_soil.is_(True),
    )
    if zone_id is not None:
        zone_latest = (
            record_query.filter(TelemetryRecord.zone_id == zone_id)
            .order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id))
            .first()
        )
        latest_record = zone_latest or record_query.order_by(
            desc(TelemetryRecord.created_at), desc(TelemetryRecord.id)
        ).first()
    else:
        latest_record = record_query.order_by(
            desc(TelemetryRecord.created_at), desc(TelemetryRecord.id)
        ).first()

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

    device = db.query(Device).filter(Device.device_id == device_id).first()
    currently_owns_device = (
        device is not None
        and bool(device.is_active)
        and device.owner_user_id == current_user.id
    )
    if currently_owns_device:
        hb_online = False
        if device.last_seen_at is not None:
            ls = device.last_seen_at
            if ls.tzinfo is None:
                ls = ls.replace(tzinfo=timezone.utc)
            hb_online = abs((now_dt - ls).total_seconds()) < 15.0
        is_online = bool(hb_online or age_seconds <= 60.0)
        device_status = "ONLINE" if is_online else "OFFLINE"
    else:
        is_online = False
        device_status = "OFFLINE"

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
        lat, lon = resolve_farm_coords(db, device_id, owner_user_id=current_user.id)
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

    # Ưu tiên đọc đúng snapshot của latest_record (đảm bảo 100% đồng bộ giữa số đo thực tế, AI Nội bộ & Gemini)
    latest_eval = (
        db.query(AIEvaluation)
        .filter(
            AIEvaluation.telemetry_id == latest_record.id,
            AIEvaluation.owner_user_id == current_user.id,
        )
        .order_by(desc(AIEvaluation.created_at), desc(AIEvaluation.id))
        .first()
    )
    if latest_eval is None and zone_id is None:
        latest_eval = (
            db.query(AIEvaluation)
            .filter(
                AIEvaluation.device_id == device_id,
                AIEvaluation.owner_user_id == current_user.id,
            )
            .order_by(desc(AIEvaluation.created_at), desc(AIEvaluation.id))
            .first()
        )
    if latest_eval and latest_eval.payload_snapshot:
        snap = latest_eval.payload_snapshot
        snap_weather = snap.get("weather")
        lat_for_crop: Optional[float] = (
            float(latest_record.latitude) if latest_record.latitude is not None else None
        )
        lon_for_crop: Optional[float] = (
            float(latest_record.longitude) if latest_record.longitude is not None else None
        )
        if not snap_weather:
            lat_f, lon_f = resolve_farm_coords(db, device_id, owner_user_id=current_user.id)
            snap_weather = get_weather_by_coords(lat_f, lon_f)
            if lat_for_crop is None:
                lat_for_crop, lon_for_crop = lat_f, lon_f

        ai_eval_payload = copy.deepcopy(snap.get("ai_evaluation") or {})
        active_zone = selected_zone
        if active_zone is None and latest_record.zone_id is not None:
            active_zone = db.query(Zone).filter(Zone.id == latest_record.zone_id).first()
        if active_zone is not None and not ai_eval_payload.get("is_hardware_error"):
            evaluator = SoilAIEvaluator.get_instance()
            active_season = get_active_season_for_zone(
                db, active_zone.id, owner_user_id=current_user.id
            )
            effective_crop_id = (
                active_season.crop_id if active_season is not None else active_zone.crop_type
            )
            snap_tel = snap.get("telemetry") or {}
            t_moist = float(snap_tel.get("moisture", latest_record.moisture))
            t_temp = float(snap_tel.get("temperature", latest_record.temperature))
            t_ec = float(snap_tel.get("ec", latest_record.ec))
            t_ph = float(snap_tel.get("ph", latest_record.ph))
            t_n = snap_tel.get("nitrogen", latest_record.nitrogen)
            t_p = snap_tel.get("phosphorus", latest_record.phosphorus)
            t_k = snap_tel.get("potassium", latest_record.potassium)

            if lat_for_crop is None or lon_for_crop is None:
                lat_for_crop, lon_for_crop = resolve_farm_coords(
                    db, device_id, owner_user_id=current_user.id
                )

            hydraulics_refreshed = False
            if evaluator.v2_engine is not None and evaluator.v2_engine.is_ready:
                existing_hyd = (
                    ai_eval_payload.get("soil_hydraulics")
                    if isinstance(ai_eval_payload.get("soil_hydraulics"), dict)
                    else None
                )
                existing_env = (
                    existing_hyd.get("env_context")
                    if existing_hyd is not None and isinstance(existing_hyd.get("env_context"), dict)
                    else {}
                )
                resolved_zone_preset = resolve_soil_texture_preset(active_zone.soil_type)
                desired_override_id = (
                    resolved_zone_preset[0] if resolved_zone_preset is not None else None
                )
                resolved_snap_preset = resolve_soil_texture_preset(
                    existing_env.get("soil_texture_override")
                )
                snap_override_id = (
                    resolved_snap_preset[0] if resolved_snap_preset is not None else None
                )

                if desired_override_id != snap_override_id:
                    sq = evaluator.v2_engine.predict_soil_quality(
                        moisture=t_moist,
                        temperature=t_temp,
                        ec_us=t_ec,
                        ph=t_ph,
                        lat=lat_for_crop,
                        lon=lon_for_crop,
                        soil_texture_override=desired_override_id,
                    )
                    all_shap = list(sq.get("shap_attributions", []))
                    ai_eval_payload["shap_top_factors"] = [
                        f for f in all_shap if abs(float(f.get("shap_value", 0.0))) > 1e-4
                    ][:5]
                    ai_eval_payload["soil_hydraulics"] = {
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
                    if not isinstance(ai_eval_payload.get("soil_health"), dict):
                        ai_eval_payload["soil_health"] = {
                            "model_version": evaluator.v2_engine.soil_model_version,
                        }
                    hydraulics_refreshed = True

                ai_eval_payload["target_crop_evaluation"] = (
                    evaluator.v2_engine.evaluate_target_crop(
                        crop_id=effective_crop_id,
                        lat=lat_for_crop,
                        lon=lon_for_crop,
                        ph_override=t_ph,
                    )
                )

            if active_season is not None:
                evaluator.apply_stage_overlay(
                    ai_eval_payload,
                    moisture=t_moist,
                    temperature=t_temp,
                    ec=t_ec,
                    ph=t_ph,
                    n=float(t_n) if t_n is not None else None,
                    p=float(t_p) if t_p is not None else None,
                    k=float(t_k) if t_k is not None else None,
                    target_crop_id=active_season.crop_id,
                    growth_stage=active_season.current_stage,
                    season_context=build_season_context_dict(active_season),
                )
            elif hydraulics_refreshed:
                evaluator.apply_stage_overlay(
                    ai_eval_payload,
                    moisture=t_moist,
                    temperature=t_temp,
                    ec=t_ec,
                    ph=t_ph,
                    n=float(t_n) if t_n is not None else None,
                    p=float(t_p) if t_p is not None else None,
                    k=float(t_k) if t_k is not None else None,
                    target_crop_id=active_zone.crop_type,
                    growth_stage=None,
                    season_context=None,
                )
            else:
                ai_eval_payload["active_season"] = None
                ai_eval_payload["stage_soil_analysis"] = None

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
            "ai_evaluation": ai_eval_payload,
            "gemini_meta": snap.get("gemini_meta"),
            "gemini_evaluation": snap.get("gemini_evaluation"),
        }

    # Read-only fallback nếu chưa có snapshot nào trong DB
    computed = compute_ai_evaluation_for_device(
        db,
        device_id,
        owner_user_id=current_user.id,
        zone_id=zone_id,
        telemetry_id=latest_record.id,
    )
    if not computed:
        lat, lon = resolve_farm_coords(db, device_id, owner_user_id=current_user.id)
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
        "gemini_meta": None,
        "gemini_evaluation": None,
    }
