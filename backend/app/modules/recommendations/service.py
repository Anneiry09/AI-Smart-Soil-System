import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
import numpy as np
from sqlalchemy import desc
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.orm.attributes import flag_modified

from app.core.config import settings
from app.modules.farms.models import CropSeason, Device, Farm, Zone
from app.modules.farms.seasons_service import (
    build_season_context_dict,
    get_active_season_for_zone,
    resolve_season_for_timestamp,
)
from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.gemini_client import GeminiSoilAnalyzer, GeminiSoilInput
from app.modules.soil_ai.models import AIEvaluation
from app.modules.soil_ai.stage_agronomy import StageAgronomyAnalyzer
from app.modules.soil_ai.weather_service import DEFAULT_LATITUDE, DEFAULT_LONGITUDE, get_weather_by_coords
from app.modules.telemetry.models import RawTelemetryRecord, TelemetryRecord

logger = logging.getLogger("recommendations.service")


def _gemini_stale_pending_seconds() -> int:
    return max(45, int(settings.GEMINI_TIMEOUT_SECONDS * 2))


def build_initial_gemini_meta(enabled: Optional[bool] = None) -> Dict[str, Any]:
    """Khởi tạo metadata trạng thái Gemini để lưu trong AIEvaluation.payload_snapshot."""
    is_enabled = settings.gemini_ai_enabled if enabled is None else bool(enabled)
    return {
        "status": "PENDING" if is_enabled else "DISABLED",
        "model": settings.GEMINI_MODEL if is_enabled else None,
        "updated_at": datetime.now(timezone.utc).isoformat(),
        "latency_ms": None,
        "error": None,
    }


def is_gemini_pending_stale(
    meta: Optional[Dict[str, Any]],
    now: Optional[datetime] = None,
) -> bool:
    """Trả về True nếu trạng thái PENDING đã quá ngưỡng timeout (vd sau khi VPS restart)."""
    if not isinstance(meta, dict):
        return False
    if str(meta.get("status") or "").upper() != "PENDING":
        return False
    raw_ts = meta.get("updated_at")
    if not raw_ts:
        return True
    try:
        dt = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return True
    ref_now = now or datetime.now(timezone.utc)
    return (ref_now - dt).total_seconds() >= _gemini_stale_pending_seconds()


def resolve_farm_coords(
    db: Session,
    device_id: str,
    owner_user_id: Optional[int] = None,
) -> Tuple[float, float]:
    """Lấy tọa độ GPS của vườn gắn với thiết bị/người sở hữu (nếu có), ngược lại dùng mặc định."""
    device = db.query(Device).filter(Device.device_id == device_id).first()

    if owner_user_id is not None:
        if (
            device is not None
            and device.owner_user_id == owner_user_id
            and device.zone_id is not None
        ):
            zone = db.query(Zone).filter(Zone.id == device.zone_id).first()
            if zone is not None:
                farm = (
                    db.query(Farm)
                    .filter(
                        Farm.id == zone.farm_id,
                        Farm.owner_user_id == owner_user_id,
                    )
                    .first()
                )
                if farm is not None and farm.latitude is not None and farm.longitude is not None:
                    return float(farm.latitude), float(farm.longitude)

        rec_farm = (
            db.query(Farm)
            .join(Zone, Zone.farm_id == Farm.id)
            .join(TelemetryRecord, TelemetryRecord.zone_id == Zone.id)
            .filter(
                TelemetryRecord.device_id == device_id,
                TelemetryRecord.owner_user_id == owner_user_id,
                Farm.owner_user_id == owner_user_id,
                Farm.latitude.is_not(None),
                Farm.longitude.is_not(None),
            )
            .order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id))
            .first()
        )
        if rec_farm is not None:
            return float(rec_farm.latitude), float(rec_farm.longitude)

        fallback_farm = (
            db.query(Farm)
            .filter(
                Farm.owner_user_id == owner_user_id,
                Farm.latitude.is_not(None),
                Farm.longitude.is_not(None),
            )
            .order_by(Farm.id.asc())
            .first()
        )
        if fallback_farm is not None:
            return float(fallback_farm.latitude), float(fallback_farm.longitude)

        return DEFAULT_LATITUDE, DEFAULT_LONGITUDE

    if device and device.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == device.zone_id).first()
        if zone:
            farm = db.query(Farm).filter(Farm.id == zone.farm_id).first()
            if (
                farm
                and farm.latitude is not None
                and farm.longitude is not None
                and (device.owner_user_id is None or farm.owner_user_id == device.owner_user_id)
            ):
                return float(farm.latitude), float(farm.longitude)
    return DEFAULT_LATITUDE, DEFAULT_LONGITUDE


def _load_raw_batch_samples(db: Session, median_record_id: int) -> List[Dict[str, float]]:
    """Tải tối đa 15 mẫu thô thuộc 1 bản ghi trung vị (theo thứ tự thời gian/id tăng dần) cho Sensor Guard."""
    rows = (
        db.query(RawTelemetryRecord)
        .filter(RawTelemetryRecord.median_record_id == median_record_id)
        .order_by(RawTelemetryRecord.id.asc())
        .limit(15)
        .all()
    )
    return [
        {
            "moisture": float(r.moisture),
            "temperature": float(r.temperature),
            "ec_us": float(r.ec),
            "ph_raw": float(r.ph),
        }
        for r in rows
    ]


def _extract_metric_values(record: TelemetryRecord) -> Dict[str, float]:
    """Ưu tiên đọc giá trị đã hiệu chuẩn (nếu có), fallback về raw."""
    cal = record.calibrated_data or {}
    return {
        "moisture": float(cal.get("moisture", record.moisture)),
        "temperature": float(cal.get("temperature", record.temperature)),
        "ec": float(cal.get("ec", record.ec)),
        "ph": float(cal.get("ph", record.ph)),
        "nitrogen": float(cal.get("nitrogen") if cal.get("nitrogen") is not None else (record.nitrogen or 0.0)),
        "phosphorus": float(cal.get("phosphorus") if cal.get("phosphorus") is not None else (record.phosphorus or 0.0)),
        "potassium": float(cal.get("potassium") if cal.get("potassium") is not None else (record.potassium or 0.0)),
    }


def compute_ai_evaluation_for_device(
    db: Session,
    device_id: str,
    owner_user_id: Optional[int] = None,
    zone_id: Optional[int] = None,
    telemetry_id: Optional[int] = None,
) -> Optional[Dict[str, Any]]:
    """Chấm AI trực tiếp trên bản ghi trung vị đất thực địa hợp lệ mới nhất (chế độ chỉ đọc)."""
    query = db.query(TelemetryRecord).filter(
        TelemetryRecord.device_id == device_id,
        TelemetryRecord.is_field_soil.is_(True),
        TelemetryRecord.data_quality == "VALID",
    )
    if owner_user_id is not None:
        query = query.filter(TelemetryRecord.owner_user_id == owner_user_id)
    if telemetry_id is not None:
        query = query.filter(TelemetryRecord.id == telemetry_id)
    elif zone_id is not None:
        query = query.filter(TelemetryRecord.zone_id == zone_id)

    recent_records = (
        query.order_by(desc(TelemetryRecord.created_at), desc(TelemetryRecord.id))
        .limit(10)
        .all()
    )
    if not recent_records:
        return None

    latest_valid: Optional[TelemetryRecord] = None
    latest_vals: Optional[Dict[str, float]] = None
    for r in recent_records:
        vals = _extract_metric_values(r)
        err = SoilAIEvaluator.check_hardware_error(
            moisture=vals["moisture"],
            temperature=vals["temperature"],
            ec=vals["ec"],
            ph=vals["ph"],
            n=vals["nitrogen"],
            p=vals["phosphorus"],
            k=vals["potassium"],
        )
        if err is None and r.data_quality == "VALID":
            latest_valid = r
            latest_vals = vals
            break

    if latest_valid is None or latest_vals is None:
        return None

    if latest_valid.latitude is not None and latest_valid.longitude is not None:
        lat, lon = float(latest_valid.latitude), float(latest_valid.longitude)
    else:
        lat, lon = resolve_farm_coords(db, device_id, owner_user_id=owner_user_id)
    weather = get_weather_by_coords(lat, lon)
    raw_samples = _load_raw_batch_samples(db, latest_valid.id)

    m_med = latest_vals["moisture"]
    t_med = latest_vals["temperature"]
    ec_med = latest_vals["ec"]
    ph_med = latest_vals["ph"]
    n_med = latest_vals["nitrogen"]
    p_med = latest_vals["phosphorus"]
    k_med = latest_vals["potassium"]

    sample_count = int(latest_valid.sample_count or 1)
    analysis_meta = {
        "device_id": device_id,
        "sample_count": sample_count,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "aggregation": "latest_median_batch",
        "weather_source": weather.get("source", "open-meteo-live"),
    }

    target_crop_id: Optional[str] = None
    soil_texture_override: Optional[str] = None
    effective_zone_id = latest_valid.zone_id if latest_valid.zone_id is not None else zone_id
    zone_row: Optional[Zone] = (
        db.query(Zone).filter(Zone.id == effective_zone_id).first()
        if effective_zone_id is not None
        else None
    )
    if zone_row is not None and zone_row.soil_type:
        soil_texture_override = zone_row.soil_type

    active_season: Optional[CropSeason] = None
    if latest_valid.season_id is not None:
        active_season = (
            db.query(CropSeason)
            .filter(CropSeason.id == latest_valid.season_id)
            .first()
        )
    if active_season is None and effective_zone_id is not None:
        active_season = get_active_season_for_zone(
            db, effective_zone_id, owner_user_id=owner_user_id
        )
    if active_season is not None:
        target_crop_id = active_season.crop_id
    elif zone_row is not None:
        target_crop_id = zone_row.crop_type

    growth_stage = active_season.current_stage if active_season is not None else None
    season_context = (
        build_season_context_dict(active_season)
        if active_season is not None
        else None
    )

    evaluator = SoilAIEvaluator.get_instance()
    ai_result = evaluator.evaluate(
        moisture=m_med,
        temperature=t_med,
        ec=ec_med,
        ph=ph_med,
        n=n_med,
        p=p_med,
        k=k_med,
        humidity=weather.get("humidity"),
        rainfall=weather.get("rainfall"),
        analysis_meta=analysis_meta,
        latitude=lat,
        longitude=lon,
        raw_samples=raw_samples or None,
        target_crop_id=target_crop_id,
        growth_stage=growth_stage,
        season_context=season_context,
        soil_texture_override=soil_texture_override,
    )

    return {
        "telemetry_id": latest_valid.id,
        "season_id": active_season.id if active_season is not None else None,
        "growth_stage": growth_stage,
        "sample_count": sample_count,
        "weather": weather,
        "telemetry": {
            "moisture": round(m_med, 1),
            "temperature": round(t_med, 1),
            "ec": round(ec_med, 1),
            "ph": round(ph_med, 2),
            "nitrogen": round(n_med, 1),
            "phosphorus": round(p_med, 1),
            "potassium": round(k_med, 1),
        },
        "ai_evaluation": ai_result,
    }


def run_and_persist_ai_evaluation(
    telemetry_id: int,
    device_id: str,
    db_bind: Any,
    owner_user_id: Optional[int] = None,
) -> None:
    """
    Background task chạy sau khi POST /telemetry/ ghi nhận bản ghi VALID.
    Tính và lưu snapshot vào bảng ai_evaluations theo đúng owner_user_id.
    """
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=db_bind)
    with SessionFactory() as db:
        try:
            effective_owner_id = owner_user_id
            if effective_owner_id is None:
                rec_row = (
                    db.query(TelemetryRecord.owner_user_id)
                    .filter(TelemetryRecord.id == telemetry_id)
                    .first()
                )
                if rec_row is not None:
                    effective_owner_id = rec_row[0]

            computed = compute_ai_evaluation_for_device(
                db,
                device_id,
                owner_user_id=effective_owner_id,
                telemetry_id=telemetry_id,
            )
            if not computed:
                return

            ai_res = computed["ai_evaluation"]
            if ai_res.get("is_hardware_error"):
                return

            soil_health = ai_res.get("soil_health") or {}
            soil_profile = ai_res.get("soil_profile") or {}
            anomaly = ai_res.get("anomaly_detection") or {}

            computed["gemini_meta"] = build_initial_gemini_meta()
            computed["gemini_evaluation"] = None

            eval_row = AIEvaluation(
                telemetry_id=telemetry_id,
                device_id=device_id,
                owner_user_id=effective_owner_id,
                season_id=computed.get("season_id"),
                growth_stage=computed.get("growth_stage"),
                model_a_version=soil_health.get("model_version"),
                model_b_version=ai_res.get("model_b_version", "rf-crop-v1.0"),
                health_code=str(soil_health.get("code", "UNKNOWN")),
                health_score=soil_health.get("health_score"),
                soil_profile_code=soil_profile.get("profile_code"),
                risk_level=ai_res.get("risk_level"),
                is_anomaly=bool(anomaly.get("is_anomaly", False)),
                weather_snapshot=computed["weather"],
                shap_explanation=ai_res.get("shap_top_factors") or soil_health.get("top_influencing_factors"),
                recommended_crops=ai_res.get("crop_recommendations"),
                action_plan=ai_res.get("action_plan"),
                payload_snapshot=computed,
            )
            db.add(eval_row)
            db.commit()
            db.refresh(eval_row)
            eval_id = eval_row.id
        except Exception as exc:
            logger.warning("Background AI evaluation failed for telemetry %s: %s", telemetry_id, exc)
            db.rollback()
            return

    if settings.gemini_ai_enabled:
        run_and_persist_gemini_for_evaluation(eval_id, db_bind, force=False)


def compute_ai_evaluation_for_single_record(
    db: Session,
    record: TelemetryRecord,
    weather_cache: Optional[Dict[Tuple[float, float], Dict[str, Any]]] = None,
) -> Optional[Dict[str, Any]]:
    """Chạy SoilAIEvaluator độc lập cho đúng 1 bản ghi trung vị (dùng cho đồng bộ BLE offline & backfill bản đồ)."""
    if record.is_field_soil is not True or record.data_quality != "VALID":
        return None

    vals = _extract_metric_values(record)
    err = SoilAIEvaluator.check_hardware_error(
        moisture=vals["moisture"],
        temperature=vals["temperature"],
        ec=vals["ec"],
        ph=vals["ph"],
        n=vals["nitrogen"],
        p=vals["phosphorus"],
        k=vals["potassium"],
    )
    if err is not None:
        return None

    if record.latitude is not None and record.longitude is not None:
        lat, lon = float(record.latitude), float(record.longitude)
    else:
        lat, lon = resolve_farm_coords(
            db,
            record.device_id,
            owner_user_id=record.owner_user_id,
        )

    cache_key = (round(lat, 2), round(lon, 2))
    if weather_cache is not None and cache_key in weather_cache:
        weather = weather_cache[cache_key]
    else:
        weather = get_weather_by_coords(lat, lon)
        if weather_cache is not None:
            weather_cache[cache_key] = weather

    analysis_meta = {
        "device_id": record.device_id,
        "sample_count": 1,
        "analyzed_at": datetime.now(timezone.utc).isoformat(),
        "aggregation": "single_median_record_offline",
        "weather_source": weather.get("source", "open-meteo-live"),
    }

    raw_samples = _load_raw_batch_samples(db, record.id)

    target_crop_id: Optional[str] = None
    soil_texture_override: Optional[str] = None
    zone_row: Optional[Zone] = (
        db.query(Zone).filter(Zone.id == record.zone_id).first()
        if record.zone_id is not None
        else None
    )
    if zone_row is not None and zone_row.soil_type:
        soil_texture_override = zone_row.soil_type

    matched_season: Optional[CropSeason] = None
    if record.season_id is not None:
        matched_season = (
            db.query(CropSeason)
            .filter(CropSeason.id == record.season_id)
            .first()
        )
    if matched_season is None and record.zone_id is not None:
        matched_season = resolve_season_for_timestamp(
            db,
            record.zone_id,
            record.created_at,
            owner_user_id=record.owner_user_id,
        )
    if matched_season is not None:
        target_crop_id = matched_season.crop_id
    elif zone_row is not None:
        target_crop_id = zone_row.crop_type

    growth_stage = matched_season.current_stage if matched_season is not None else None
    season_context = (
        build_season_context_dict(matched_season, ref_time=record.created_at)
        if matched_season is not None
        else None
    )

    evaluator = SoilAIEvaluator.get_instance()
    ai_result = evaluator.evaluate(
        moisture=vals["moisture"],
        temperature=vals["temperature"],
        ec=vals["ec"],
        ph=vals["ph"],
        n=vals["nitrogen"],
        p=vals["phosphorus"],
        k=vals["potassium"],
        humidity=weather.get("humidity"),
        rainfall=weather.get("rainfall"),
        analysis_meta=analysis_meta,
        latitude=lat,
        longitude=lon,
        raw_samples=raw_samples or None,
        target_crop_id=target_crop_id,
        growth_stage=growth_stage,
        season_context=season_context,
        soil_texture_override=soil_texture_override,
    )

    return {
        "telemetry_id": record.id,
        "season_id": matched_season.id if matched_season is not None else None,
        "growth_stage": growth_stage,
        "sample_count": 1,
        "weather": weather,
        "telemetry": {
            "moisture": round(vals["moisture"], 1),
            "temperature": round(vals["temperature"], 1),
            "ec": round(vals["ec"], 1),
            "ph": round(vals["ph"], 2),
            "nitrogen": round(vals["nitrogen"], 1),
            "phosphorus": round(vals["phosphorus"], 1),
            "potassium": round(vals["potassium"], 1),
        },
        "ai_evaluation": ai_result,
    }


def evaluate_and_persist_single_record_ai_in_session(
    db: Session,
    record: TelemetryRecord,
    weather_cache: Optional[Dict[Tuple[float, float], Dict[str, Any]]] = None,
) -> Optional[AIEvaluation]:
    """
    Chạy và lưu AIEvaluation ngay trong session hiện tại (idempotent theo telemetry_id),
    giữ đúng thời điểm đo gốc (record.created_at) để không ghi đè chẩn đoán Online mới hơn.
    """
    existing = (
        db.query(AIEvaluation)
        .filter(AIEvaluation.telemetry_id == record.id)
        .order_by(desc(AIEvaluation.created_at), desc(AIEvaluation.id))
        .first()
    )
    if existing is not None:
        return existing

    computed = compute_ai_evaluation_for_single_record(
        db,
        record,
        weather_cache=weather_cache,
    )
    if not computed:
        return None

    ai_res = computed["ai_evaluation"]
    if ai_res.get("is_hardware_error"):
        return None

    soil_health = ai_res.get("soil_health") or {}
    soil_profile = ai_res.get("soil_profile") or {}
    anomaly = ai_res.get("anomaly_detection") or {}

    eval_created_at = record.created_at
    if eval_created_at is None:
        eval_created_at = datetime.now(timezone.utc)
    elif eval_created_at.tzinfo is None:
        eval_created_at = eval_created_at.replace(tzinfo=timezone.utc)

    computed["gemini_meta"] = build_initial_gemini_meta()
    computed["gemini_evaluation"] = None

    eval_row = AIEvaluation(
        telemetry_id=record.id,
        device_id=record.device_id,
        owner_user_id=record.owner_user_id,
        season_id=computed.get("season_id"),
        growth_stage=computed.get("growth_stage"),
        model_a_version=soil_health.get("model_version"),
        model_b_version=ai_res.get("model_b_version", "rf-crop-v1.0"),
        health_code=str(soil_health.get("code", "UNKNOWN")),
        health_score=soil_health.get("health_score"),
        soil_profile_code=soil_profile.get("profile_code"),
        risk_level=ai_res.get("risk_level"),
        is_anomaly=bool(anomaly.get("is_anomaly", False)),
        weather_snapshot=computed["weather"],
        shap_explanation=ai_res.get("shap_top_factors") or soil_health.get("top_influencing_factors"),
        recommended_crops=ai_res.get("crop_recommendations"),
        action_plan=ai_res.get("action_plan"),
        payload_snapshot=computed,
        created_at=eval_created_at,
    )
    db.add(eval_row)
    db.commit()
    db.refresh(eval_row)
    return eval_row


def evaluate_and_persist_single_record_ai(
    telemetry_id: int,
    device_id: str,
    db_bind: Any,
    owner_user_id: int,
    weather_cache: Optional[Dict[Tuple[float, float], Dict[str, Any]]] = None,
) -> bool:
    """
    Chạy và lưu AIEvaluation cho 1 bản ghi offline đơn lẻ theo thời điểm đo gốc (record.created_at),
    giúp batch offline đồng bộ trễ không ghi đè chẩn đoán Online mới hơn.
    """
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=db_bind)
    with SessionFactory() as db:
        try:
            record = (
                db.query(TelemetryRecord)
                .filter(
                    TelemetryRecord.id == telemetry_id,
                    TelemetryRecord.device_id == device_id,
                    TelemetryRecord.owner_user_id == owner_user_id,
                )
                .first()
            )
            if record is None:
                return False

            eval_row = evaluate_and_persist_single_record_ai_in_session(
                db,
                record,
                weather_cache=weather_cache,
            )
            return eval_row is not None
        except Exception as exc:
            logger.warning("Offline single-record AI evaluation failed for telemetry %s: %s", telemetry_id, exc)
            db.rollback()
            return False


def run_sequential_offline_ai_evaluations(
    items: List[Tuple[int, str, int]],
    db_bind: Any,
) -> None:
    """Chạy tuần tự các lượt đánh giá AI đơn điểm trên 1 luồng để bảo vệ CPU trên VPS."""
    weather_cache: Dict[Tuple[float, float], Dict[str, Any]] = {}
    for telemetry_id, device_id, owner_user_id in items:
        evaluate_and_persist_single_record_ai(
            telemetry_id=telemetry_id,
            device_id=device_id,
            db_bind=db_bind,
            owner_user_id=owner_user_id,
            weather_cache=weather_cache,
        )


def _build_gemini_input_for_evaluation(
    db: Session,
    eval_row: AIEvaluation,
) -> Optional[GeminiSoilInput]:
    """Thu thập dữ liệu đầu vào thực địa ĐỘC LẬP 100% (không đọc ai_evaluation nội bộ)."""
    snap = eval_row.payload_snapshot or {}
    snap_tel = snap.get("telemetry") if isinstance(snap.get("telemetry"), dict) else {}

    record: Optional[TelemetryRecord] = None
    if eval_row.telemetry_id is not None:
        record = (
            db.query(TelemetryRecord)
            .filter(TelemetryRecord.id == eval_row.telemetry_id)
            .first()
        )

    if record is not None:
        cal = record.calibrated_data if isinstance(record.calibrated_data, dict) else {}
        moisture = float(cal.get("moisture") if cal.get("moisture") is not None else record.moisture)
        temperature = float(cal.get("temperature") if cal.get("temperature") is not None else record.temperature)
        ec = float(cal.get("ec") if cal.get("ec") is not None else record.ec)
        ph = float(cal.get("ph") if cal.get("ph") is not None else record.ph)
        n_val = cal.get("nitrogen") if record.nitrogen is not None else None
        p_val = cal.get("phosphorus") if record.phosphorus is not None else None
        k_val = cal.get("potassium") if record.potassium is not None else None
        nitrogen = float(n_val) if n_val is not None else (float(record.nitrogen) if record.nitrogen is not None else None)
        phosphorus = float(p_val) if p_val is not None else (float(record.phosphorus) if record.phosphorus is not None else None)
        potassium = float(k_val) if k_val is not None else (float(record.potassium) if record.potassium is not None else None)
        lat = float(record.latitude) if record.latitude is not None else None
        lon = float(record.longitude) if record.longitude is not None else None
        measured_at = record.created_at.isoformat() if record.created_at is not None else None
        zone_id = record.zone_id
    elif snap_tel:
        moisture = float(snap_tel.get("moisture", 0.0))
        temperature = float(snap_tel.get("temperature", 0.0))
        ec = float(snap_tel.get("ec", 0.0))
        ph = float(snap_tel.get("ph", 7.0))
        nitrogen = float(snap_tel["nitrogen"]) if snap_tel.get("nitrogen") is not None else None
        phosphorus = float(snap_tel["phosphorus"]) if snap_tel.get("phosphorus") is not None else None
        potassium = float(snap_tel["potassium"]) if snap_tel.get("potassium") is not None else None
        lat, lon = None, None
        measured_at = eval_row.created_at.isoformat() if eval_row.created_at is not None else None
        zone_id = None
    else:
        return None

    if lat is None or lon is None:
        lat, lon = resolve_farm_coords(
            db,
            eval_row.device_id,
            owner_user_id=eval_row.owner_user_id,
        )

    zone_row: Optional[Zone] = (
        db.query(Zone).filter(Zone.id == zone_id).first() if zone_id is not None else None
    )
    season_row: Optional[CropSeason] = (
        db.query(CropSeason).filter(CropSeason.id == eval_row.season_id).first()
        if eval_row.season_id is not None
        else None
    )
    if season_row is None and zone_row is not None:
        season_row = get_active_season_for_zone(
            db, zone_row.id, owner_user_id=eval_row.owner_user_id
        )

    target_crop_id: Optional[str] = (
        season_row.crop_id
        if season_row is not None
        else (zone_row.crop_type if zone_row is not None else None)
    )
    growth_stage = (
        eval_row.growth_stage
        or (season_row.current_stage if season_row is not None else None)
    )
    soil_texture_override = (
        zone_row.soil_type if zone_row is not None and zone_row.soil_type else None
    )

    days_since_planting: Optional[int] = None
    planting_year: Optional[int] = None
    if season_row is not None and season_row.planted_at is not None:
        planted_dt = season_row.planted_at
        if planted_dt.tzinfo is None:
            planted_dt = planted_dt.replace(tzinfo=timezone.utc)
        planting_year = planted_dt.year
        ref_dt = (
            record.created_at
            if record is not None and record.created_at is not None
            else datetime.now(timezone.utc)
        )
        if ref_dt.tzinfo is None:
            ref_dt = ref_dt.replace(tzinfo=timezone.utc)
        days_since_planting = max(0, (ref_dt - planted_dt).days)

    target_crop_vi: Optional[str] = None
    growth_stage_vi: Optional[str] = None
    try:
        stage_analyzer = StageAgronomyAnalyzer.get_instance()
        if target_crop_id:
            crop_meta = stage_analyzer.crops.get(target_crop_id)
            if isinstance(crop_meta, dict):
                target_crop_vi = crop_meta.get("name_vi")
        if growth_stage:
            st_meta = stage_analyzer.stage_catalog.get(growth_stage)
            if isinstance(st_meta, dict):
                growth_stage_vi = st_meta.get("label_vi")
    except Exception:
        pass

    weather = snap.get("weather") if isinstance(snap.get("weather"), dict) else eval_row.weather_snapshot
    return GeminiSoilInput(
        moisture=moisture,
        temperature=temperature,
        ec=ec,
        ph=ph,
        nitrogen=nitrogen,
        phosphorus=phosphorus,
        potassium=potassium,
        npk_is_lab_verified=False,
        latitude=lat,
        longitude=lon,
        weather=weather,
        target_crop_id=target_crop_id,
        target_crop_vi=target_crop_vi,
        growth_stage=growth_stage,
        growth_stage_vi=growth_stage_vi,
        days_since_planting=days_since_planting,
        planting_year=planting_year,
        soil_texture_override=soil_texture_override,
        sample_count=int(snap.get("sample_count") or 1),
        measured_at=measured_at,
    )


def run_and_persist_gemini_for_evaluation(
    evaluation_id: int,
    db_bind: Any,
    force: bool = False,
) -> str:
    """
    Chạy phân tích Gemini AI cho 1 AIEvaluation đã lưu và cập nhật trực tiếp vào
    payload_snapshot['gemini_evaluation'] + payload_snapshot['gemini_meta'] (flag_modified).
    """
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=db_bind)
    with SessionFactory() as db:
        try:
            eval_row = (
                db.query(AIEvaluation)
                .filter(AIEvaluation.id == evaluation_id)
                .first()
            )
            if eval_row is None:
                return "SKIPPED"

            snap = dict(eval_row.payload_snapshot or {})
            existing_meta = snap.get("gemini_meta") if isinstance(snap.get("gemini_meta"), dict) else None
            existing_status = str((existing_meta or {}).get("status") or "").upper()

            if not settings.gemini_ai_enabled:
                snap["gemini_meta"] = build_initial_gemini_meta(enabled=False)
                eval_row.payload_snapshot = snap
                flag_modified(eval_row, "payload_snapshot")
                db.commit()
                return "DISABLED"

            if not force and existing_status == "COMPLETED" and isinstance(snap.get("gemini_evaluation"), dict):
                return "SKIPPED"

            gemini_input = _build_gemini_input_for_evaluation(db, eval_row)
            if gemini_input is None:
                snap["gemini_meta"] = {
                    "status": "FAILED",
                    "model": settings.GEMINI_MODEL,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                    "latency_ms": 0,
                    "error": "Thiếu dữ liệu cảm biến nguồn để chạy Gemini AI.",
                }
                eval_row.payload_snapshot = snap
                flag_modified(eval_row, "payload_snapshot")
                db.commit()
                return "FAILED"

            outcome = GeminiSoilAnalyzer.from_settings(bypass_cache=bool(force)).analyze(gemini_input)
            now_iso = datetime.now(timezone.utc).isoformat()
            if outcome.ok and outcome.evaluation is not None:
                snap["gemini_evaluation"] = outcome.evaluation
                snap["gemini_meta"] = {
                    "status": "COMPLETED",
                    "model": outcome.model_used,
                    "updated_at": now_iso,
                    "latency_ms": outcome.latency_ms,
                    "error": None,
                    "from_cache": bool(outcome.from_cache),
                }
                final_status = "COMPLETED"
            else:
                snap["gemini_evaluation"] = None
                snap["gemini_meta"] = {
                    "status": "FAILED",
                    "model": outcome.model_used,
                    "updated_at": now_iso,
                    "latency_ms": outcome.latency_ms,
                    "error": outcome.error_message or "Không thể phân tích bằng Gemini AI.",
                    "rate_limited": bool(outcome.rate_limited),
                }
                final_status = "RATE_LIMITED" if outcome.rate_limited else "FAILED"

            eval_row.payload_snapshot = snap
            flag_modified(eval_row, "payload_snapshot")
            db.commit()
            return final_status
        except Exception as exc:
            logger.warning("Gemini evaluation persistence failed for eval %s: %s", evaluation_id, exc)
            db.rollback()
            return "FAILED"


def run_sequential_gemini_evaluations(
    evaluation_ids: List[int],
    db_bind: Any,
) -> None:
    """Chạy tuần tự Gemini cho danh sách lô đồng bộ offline để tránh nghẽn VPS và rate-limit."""
    seen: set[int] = set()
    for eval_id in evaluation_ids:
        if eval_id in seen:
            continue
        seen.add(eval_id)
        try:
            res_status = run_and_persist_gemini_for_evaluation(eval_id, db_bind, force=False)
            if res_status == "RATE_LIMITED":
                logger.info("Stopping sequential Gemini batch early after HTTP 429 rate-limit guard.")
                break
        except Exception as exc:  # pragma: no cover - defensive guard
            logger.warning("Sequential Gemini task failed for eval %s: %s", eval_id, exc)
