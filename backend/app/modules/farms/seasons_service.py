"""Service quản lý vòng đời đa vụ mùa (crop_seasons), lịch sử giai đoạn và so sánh diễn biến đất giữa các vụ."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from fastapi import HTTPException, status
from sqlalchemy import desc, func
from sqlalchemy.orm import Session

from app.modules.auth.models import User
from app.modules.farms.models import CropSeason, Zone
from app.modules.soil_ai.evaluator import SoilAIEvaluator
from app.modules.soil_ai.models import AIEvaluation
from app.modules.soil_ai.stage_agronomy import (
    CANONICAL_GROWTH_STAGES,
    StageAgronomyAnalyzer,
    normalize_growth_stage,
)
from app.modules.telemetry.models import TelemetryRecord


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _ensure_utc(dt: Optional[datetime]) -> Optional[datetime]:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def compute_days_since_planting(
    planted_at: Optional[datetime],
    ref_time: Optional[datetime] = None,
) -> Optional[int]:
    planted_utc = _ensure_utc(planted_at)
    if planted_utc is None:
        return None
    now_utc = _ensure_utc(ref_time) or _utcnow()
    delta_days = int((now_utc - planted_utc).total_seconds() // 86400)
    return max(0, delta_days)


def validate_crop_id(crop_id: str) -> str:
    cleaned = str(crop_id or "").strip()
    if not cleaned:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Mã loại cây (crop_id) không được để trống.",
        )
    evaluator = SoilAIEvaluator.get_instance()
    supported = (
        set(evaluator.v2_engine.crop_ids)
        if evaluator.v2_engine is not None and evaluator.v2_engine.is_ready
        else set()
    )
    if supported and cleaned not in supported:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Loại cây '{cleaned}' không nằm trong danh mục 29 cây chuẩn AI.",
        )
    return cleaned


def validate_growth_stage(stage: str) -> str:
    normalized = normalize_growth_stage(stage)
    if normalized is None:
        allowed = ", ".join(CANONICAL_GROWTH_STAGES)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Giai đoạn '{stage}' không hợp lệ. Các mã chuẩn: {allowed}.",
        )
    return normalized


def _crop_name_vi(crop_id: str) -> str:
    analyzer = StageAgronomyAnalyzer.get_instance()
    cfg = analyzer.crop_overrides.get(crop_id)
    if cfg and cfg.get("name_vi"):
        return str(cfg["name_vi"])
    evaluator = SoilAIEvaluator.get_instance()
    if evaluator.v2_engine is not None and crop_id in evaluator.v2_engine.crop_meta_by_id:
        return str(evaluator.v2_engine.crop_meta_by_id[crop_id].get("name_vi", crop_id))
    return crop_id


def _close_last_history_entry(history: List[Dict[str, Any]], closed_at: datetime) -> List[Dict[str, Any]]:
    updated = [dict(item) for item in (history or []) if isinstance(item, dict)]
    if updated and updated[-1].get("ended_at") is None:
        updated[-1]["ended_at"] = closed_at.isoformat()
    return updated


def serialize_season_summary(
    season: CropSeason,
    ref_time: Optional[datetime] = None,
) -> Dict[str, Any]:
    analyzer = StageAgronomyAnalyzer.get_instance()
    stage_meta = analyzer.get_stage_meta(season.current_stage)
    days = compute_days_since_planting(season.planted_at, ref_time=ref_time)
    suggestion = (
        analyzer.suggest_stage_by_days(season.crop_id, season.current_stage, days)
        if season.status == "ACTIVE"
        else None
    )
    planted_utc = _ensure_utc(season.planted_at)
    planting_year = planted_utc.year if planted_utc is not None else None
    return {
        "id": season.id,
        "zone_id": season.zone_id,
        "crop_id": season.crop_id,
        "crop_vi": _crop_name_vi(season.crop_id),
        "season_name": season.season_name,
        "variety": season.variety,
        "status": season.status,
        "current_stage": season.current_stage,
        "current_stage_vi": str(stage_meta["label_vi"]),
        "current_stage_short_vi": str(stage_meta["short_label_vi"]),
        "planted_at": season.planted_at,
        "planting_year": planting_year,
        "expected_harvest_at": season.expected_harvest_at,
        "stage_started_at": season.stage_started_at,
        "ended_at": season.ended_at,
        "days_since_planting": days,
        "stage_suggestion": suggestion,
    }


def serialize_season_detail(
    season: CropSeason,
    *,
    sample_count: int = 0,
    avg_health_score: Optional[float] = None,
    ref_time: Optional[datetime] = None,
) -> Dict[str, Any]:
    summary = serialize_season_summary(season, ref_time=ref_time)
    summary.update(
        {
            "stage_history": list(season.stage_history or []),
            "yield_kg": season.yield_kg,
            "yield_unit": season.yield_unit or "kg",
            "notes": season.notes,
            "sample_count": int(sample_count),
            "avg_health_score": round(float(avg_health_score), 1) if avg_health_score is not None else None,
            "created_at": season.created_at,
            "updated_at": season.updated_at,
        }
    )
    return summary


def build_season_context_dict(
    season: CropSeason,
    ref_time: Optional[datetime] = None,
) -> Dict[str, Any]:
    summary = serialize_season_summary(season, ref_time=ref_time)
    return {
        "season_id": summary["id"],
        "zone_id": summary["zone_id"],
        "crop_id": summary["crop_id"],
        "crop_vi": summary["crop_vi"],
        "season_name": summary["season_name"],
        "variety": summary["variety"],
        "status": summary["status"],
        "current_stage": summary["current_stage"],
        "current_stage_vi": summary["current_stage_vi"],
        "current_stage_short_vi": summary["current_stage_short_vi"],
        "planted_at": season.planted_at.isoformat() if season.planted_at else None,
        "planting_year": summary["planting_year"],
        "expected_harvest_at": season.expected_harvest_at.isoformat() if season.expected_harvest_at else None,
        "stage_started_at": season.stage_started_at.isoformat() if season.stage_started_at else None,
        "days_since_planting": summary["days_since_planting"],
        "stage_suggestion": summary["stage_suggestion"],
    }


def get_active_season_for_zone(
    db: Session,
    zone_id: Optional[int],
    owner_user_id: Optional[int] = None,
) -> Optional[CropSeason]:
    if zone_id is None:
        return None
    q = db.query(CropSeason).filter(
        CropSeason.zone_id == zone_id,
        CropSeason.status == "ACTIVE",
    )
    if owner_user_id is not None:
        q = q.filter(CropSeason.owner_user_id == owner_user_id)
    return q.first()


def get_active_seasons_map(
    db: Session,
    zone_ids: List[int],
    owner_user_id: Optional[int] = None,
) -> Dict[int, CropSeason]:
    if not zone_ids:
        return {}
    q = db.query(CropSeason).filter(
        CropSeason.zone_id.in_(zone_ids),
        CropSeason.status == "ACTIVE",
    )
    if owner_user_id is not None:
        q = q.filter(CropSeason.owner_user_id == owner_user_id)
    return {s.zone_id: s for s in q.all()}


def resolve_season_for_timestamp(
    db: Session,
    zone_id: Optional[int],
    measured_at: Optional[datetime],
    owner_user_id: Optional[int] = None,
) -> Optional[CropSeason]:
    """
    Tìm đúng vụ mùa tương ứng với thời điểm đo `measured_at` của một lô đất:
    1. Ưu tiên vụ mà `measured_at` nằm trong khoảng `[start_bound, ended_at]` (quan trọng cho đồng bộ BLE offline từ vụ cũ).
    2. Nếu không rơi vào vụ đã kết thúc nào, trả về vụ đang `ACTIVE` hiện tại (nếu có).
    """
    if zone_id is None:
        return None

    q = db.query(CropSeason).filter(CropSeason.zone_id == zone_id)
    if owner_user_id is not None:
        q = q.filter(CropSeason.owner_user_id == owner_user_id)
    seasons = q.order_by(desc(CropSeason.created_at), desc(CropSeason.id)).all()
    if not seasons:
        return None

    ts = _ensure_utc(measured_at)
    if ts is not None:
        grace = timedelta(minutes=10)
        for s in seasons:
            if s.status == "CANCELLED":
                continue
            start_candidates = [dt for dt in (_ensure_utc(s.planted_at), _ensure_utc(s.created_at)) if dt is not None]
            start_bound = min(start_candidates) - grace if start_candidates else None
            end_bound = _ensure_utc(s.ended_at)
            if start_bound is not None and ts < start_bound:
                continue
            if end_bound is not None and ts > end_bound + grace:
                continue
            return s

    for s in seasons:
        if s.status == "ACTIVE":
            return s
    return None


def resolve_season_id_for_timestamp(
    db: Session,
    zone_id: Optional[int],
    measured_at: Optional[datetime],
    owner_user_id: Optional[int] = None,
) -> Optional[int]:
    season = resolve_season_for_timestamp(db, zone_id, measured_at, owner_user_id=owner_user_id)
    return int(season.id) if season is not None else None


def start_crop_season(
    db: Session,
    zone: Zone,
    current_user: User,
    *,
    crop_id: str,
    season_name: Optional[str] = None,
    variety: Optional[str] = None,
    current_stage: str = "seedling",
    planted_at: Optional[datetime] = None,
    expected_harvest_at: Optional[datetime] = None,
    notes: Optional[str] = None,
    close_existing: bool = False,
) -> CropSeason:
    now = _utcnow()
    valid_crop = validate_crop_id(crop_id)
    valid_stage = validate_growth_stage(current_stage)

    # Khóa dòng Zone để ngăn race condition mở 2 vụ ACTIVE song song
    locked_zone = db.query(Zone).filter(Zone.id == zone.id).with_for_update().first()
    if locked_zone is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy lô vườn.")

    existing_active = (
        db.query(CropSeason)
        .filter(CropSeason.zone_id == locked_zone.id, CropSeason.status == "ACTIVE")
        .with_for_update()
        .first()
    )
    if existing_active is not None:
        if not close_existing:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=(
                    f"Lô '{locked_zone.name}' đang có vụ mùa hoạt động «{existing_active.season_name}». "
                    "Hãy kết thúc vụ hiện tại trước hoặc truyền close_existing=true."
                ),
            )
        existing_active.status = "COMPLETED"
        existing_active.ended_at = now
        existing_active.stage_history = _close_last_history_entry(existing_active.stage_history, now)
        existing_active.updated_at = now
        db.flush()

    actor_label = (current_user.full_name or current_user.email or f"user#{current_user.id}").strip()
    clean_name = (season_name or "").strip() or f"Vụ {_crop_name_vi(valid_crop)} {now.year}"
    clean_variety = (variety or "").strip() or None
    clean_notes = (notes or "").strip() or None
    planted_utc = _ensure_utc(planted_at)
    harvest_utc = _ensure_utc(expected_harvest_at)

    initial_history = [
        {
            "stage": valid_stage,
            "started_at": now.isoformat(),
            "ended_at": None,
            "note": "Bắt đầu vụ mùa",
            "changed_by": actor_label,
        }
    ]

    season = CropSeason(
        zone_id=locked_zone.id,
        owner_user_id=current_user.id,
        crop_id=valid_crop,
        season_name=clean_name[:120],
        variety=clean_variety[:100] if clean_variety else None,
        status="ACTIVE",
        current_stage=valid_stage,
        planted_at=planted_utc,
        expected_harvest_at=harvest_utc,
        stage_started_at=now,
        stage_history=initial_history,
        notes=clean_notes,
        created_at=now,
        updated_at=now,
    )
    locked_zone.crop_type = valid_crop
    db.add(season)
    db.commit()
    db.refresh(season)
    return season


def update_crop_season(
    db: Session,
    zone: Zone,
    season_id: int,
    current_user: User,
    *,
    fields_set: set[str],
    season_name: Optional[str] = None,
    variety: Optional[str] = None,
    planted_at: Optional[datetime] = None,
    expected_harvest_at: Optional[datetime] = None,
    notes: Optional[str] = None,
) -> CropSeason:
    season = (
        db.query(CropSeason)
        .filter(
            CropSeason.id == season_id,
            CropSeason.zone_id == zone.id,
            CropSeason.owner_user_id == current_user.id,
        )
        .first()
    )
    if season is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy vụ mùa.")

    if "season_name" in fields_set and season_name is not None:
        cleaned = season_name.strip()
        if cleaned:
            season.season_name = cleaned[:120]
    if "variety" in fields_set:
        season.variety = (variety.strip()[:100] if variety and variety.strip() else None)
    if "planted_at" in fields_set:
        season.planted_at = _ensure_utc(planted_at)
    if "expected_harvest_at" in fields_set:
        season.expected_harvest_at = _ensure_utc(expected_harvest_at)
    if "notes" in fields_set:
        season.notes = (notes.strip() if notes and notes.strip() else None)
    season.updated_at = _utcnow()

    db.commit()
    db.refresh(season)
    return season


def transition_season_stage(
    db: Session,
    zone: Zone,
    season_id: int,
    current_user: User,
    *,
    new_stage: str,
    note: Optional[str] = None,
) -> CropSeason:
    valid_stage = validate_growth_stage(new_stage)
    season = (
        db.query(CropSeason)
        .filter(
            CropSeason.id == season_id,
            CropSeason.zone_id == zone.id,
            CropSeason.owner_user_id == current_user.id,
        )
        .with_for_update()
        .first()
    )
    if season is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy vụ mùa.")
    if season.status != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Chỉ được chuyển giai đoạn cho vụ mùa đang hoạt động (ACTIVE).",
        )

    now = _utcnow()
    actor_label = (current_user.full_name or current_user.email or f"user#{current_user.id}").strip()
    clean_note = (note or "").strip() or None

    if season.current_stage == valid_stage:
        if clean_note:
            history = [dict(item) for item in (season.stage_history or []) if isinstance(item, dict)]
            if history:
                history[-1]["note"] = clean_note
                season.stage_history = history
                season.updated_at = now
                db.commit()
                db.refresh(season)
        return season

    history = _close_last_history_entry(season.stage_history, now)
    history.append(
        {
            "stage": valid_stage,
            "started_at": now.isoformat(),
            "ended_at": None,
            "note": clean_note,
            "changed_by": actor_label,
        }
    )
    season.current_stage = valid_stage
    season.stage_started_at = now
    season.stage_history = history
    season.updated_at = now

    db.commit()
    db.refresh(season)
    return season


def complete_crop_season(
    db: Session,
    zone: Zone,
    season_id: int,
    current_user: User,
    *,
    final_status: str = "COMPLETED",
    yield_kg: Optional[float] = None,
    yield_unit: str = "kg",
    notes: Optional[str] = None,
    clear_zone_crop: bool = False,
) -> CropSeason:
    if final_status not in ("COMPLETED", "CANCELLED"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Trạng thái kết thúc vụ chỉ chấp nhận COMPLETED hoặc CANCELLED.",
        )

    season = (
        db.query(CropSeason)
        .filter(
            CropSeason.id == season_id,
            CropSeason.zone_id == zone.id,
            CropSeason.owner_user_id == current_user.id,
        )
        .with_for_update()
        .first()
    )
    if season is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Không tìm thấy vụ mùa.")
    if season.status != "ACTIVE":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Vụ mùa này đã được kết thúc trước đó.",
        )

    now = _utcnow()
    season.status = final_status
    season.ended_at = now
    season.stage_history = _close_last_history_entry(season.stage_history, now)
    if yield_kg is not None:
        season.yield_kg = float(yield_kg)
    if yield_unit and yield_unit.strip():
        season.yield_unit = yield_unit.strip()[:20]
    if notes is not None and notes.strip():
        season.notes = (f"{season.notes}\n{notes.strip()}" if season.notes else notes.strip())
    season.updated_at = now

    if clear_zone_crop:
        locked_zone = db.query(Zone).filter(Zone.id == zone.id).with_for_update().first()
        if locked_zone is not None:
            locked_zone.crop_type = None

    db.commit()
    db.refresh(season)
    return season


def sync_zone_crop_change_with_season(
    db: Session,
    zone: Zone,
    current_user: User,
    new_crop_type: Optional[str],
) -> None:
    """
    Giữ đồng bộ giữa `zone.crop_type` (luồng PATCH /zones/{id} cũ) và vụ mùa đang `ACTIVE`:
    - Nếu chuyển về Đất trống (None): tự động đóng vụ ACTIVE (nếu có).
    - Nếu đổi sang cây khác trên lô đang có vụ ACTIVE: đóng vụ cũ & mở vụ mới ở giai đoạn `seedling`.
    - Nếu chưa có vụ ACTIVE: không tự đoán giai đoạn để tránh sinh lời khuyên sai.
    """
    active = (
        db.query(CropSeason)
        .filter(
            CropSeason.zone_id == zone.id,
            CropSeason.owner_user_id == current_user.id,
            CropSeason.status == "ACTIVE",
        )
        .with_for_update()
        .first()
    )
    if active is None:
        return

    now = _utcnow()
    if new_crop_type is None:
        active.status = "COMPLETED"
        active.ended_at = now
        active.stage_history = _close_last_history_entry(active.stage_history, now)
        auto_note = "Tự động đóng vụ khi chuyển lô về Đất trống."
        active.notes = f"{active.notes}\n{auto_note}" if active.notes else auto_note
        active.updated_at = now
        db.flush()
        return

    if active.crop_id != new_crop_type:
        active.status = "COMPLETED"
        active.ended_at = now
        active.stage_history = _close_last_history_entry(active.stage_history, now)
        auto_note = f"Tự động đóng vụ khi đổi cây sang {_crop_name_vi(new_crop_type)}."
        active.notes = f"{active.notes}\n{auto_note}" if active.notes else auto_note
        active.updated_at = now
        db.flush()

        actor_label = (current_user.full_name or current_user.email or f"user#{current_user.id}").strip()
        new_season = CropSeason(
            zone_id=zone.id,
            owner_user_id=current_user.id,
            crop_id=new_crop_type,
            season_name=f"Vụ {_crop_name_vi(new_crop_type)} {now.year}",
            status="ACTIVE",
            current_stage="seedling",
            stage_started_at=now,
            stage_history=[
                {
                    "stage": "seedling",
                    "started_at": now.isoformat(),
                    "ended_at": None,
                    "note": "Tự động mở vụ mới khi đổi loại cây",
                    "changed_by": actor_label,
                }
            ],
            created_at=now,
            updated_at=now,
        )
        db.add(new_season)
        db.flush()


def list_zone_seasons_with_stats(
    db: Session,
    zone: Zone,
    current_user: User,
) -> List[Dict[str, Any]]:
    seasons = (
        db.query(CropSeason)
        .filter(
            CropSeason.zone_id == zone.id,
            CropSeason.owner_user_id == current_user.id,
        )
        .order_by(desc(CropSeason.created_at), desc(CropSeason.id))
        .all()
    )
    if not seasons:
        return []

    season_ids = [s.id for s in seasons]
    tel_counts = dict(
        db.query(TelemetryRecord.season_id, func.count(TelemetryRecord.id))
        .filter(
            TelemetryRecord.season_id.in_(season_ids),
            TelemetryRecord.owner_user_id == current_user.id,
            TelemetryRecord.is_field_soil.is_(True),
            TelemetryRecord.data_quality == "VALID",
        )
        .group_by(TelemetryRecord.season_id)
        .all()
    )
    ai_avgs = dict(
        db.query(AIEvaluation.season_id, func.avg(AIEvaluation.health_score))
        .filter(
            AIEvaluation.season_id.in_(season_ids),
            AIEvaluation.owner_user_id == current_user.id,
            AIEvaluation.health_score.is_not(None),
        )
        .group_by(AIEvaluation.season_id)
        .all()
    )

    return [
        serialize_season_detail(
            s,
            sample_count=int(tel_counts.get(s.id, 0) or 0),
            avg_health_score=ai_avgs.get(s.id),
        )
        for s in seasons
    ]


def _round_opt(val: Any, digits: int = 2) -> Optional[float]:
    if val is None:
        return None
    return round(float(val), digits)


def compare_zone_seasons(
    db: Session,
    zone: Zone,
    current_user: User,
    limit: int = 6,
) -> Dict[str, Any]:
    seasons = (
        db.query(CropSeason)
        .filter(
            CropSeason.zone_id == zone.id,
            CropSeason.owner_user_id == current_user.id,
            CropSeason.status != "CANCELLED",
        )
        .order_by(desc(CropSeason.created_at), desc(CropSeason.id))
        .limit(limit)
        .all()
    )

    season_ids = [s.id for s in seasons]
    tel_stats: Dict[int, Any] = {}
    ai_stats: Dict[int, Any] = {}

    if season_ids:
        for row in (
            db.query(
                TelemetryRecord.season_id,
                func.count(TelemetryRecord.id).label("cnt"),
                func.avg(TelemetryRecord.moisture).label("avg_moisture"),
                func.avg(TelemetryRecord.temperature).label("avg_temperature"),
                func.avg(TelemetryRecord.ph).label("avg_ph"),
                func.avg(TelemetryRecord.ec).label("avg_ec"),
                func.avg(TelemetryRecord.nitrogen).label("avg_n"),
                func.avg(TelemetryRecord.phosphorus).label("avg_p"),
                func.avg(TelemetryRecord.potassium).label("avg_k"),
            )
            .filter(
                TelemetryRecord.season_id.in_(season_ids),
                TelemetryRecord.owner_user_id == current_user.id,
                TelemetryRecord.is_field_soil.is_(True),
                TelemetryRecord.data_quality == "VALID",
            )
            .group_by(TelemetryRecord.season_id)
            .all()
        ):
            tel_stats[int(row.season_id)] = row

        for row in (
            db.query(
                AIEvaluation.season_id,
                func.avg(AIEvaluation.health_score).label("avg_health_score"),
            )
            .filter(
                AIEvaluation.season_id.in_(season_ids),
                AIEvaluation.owner_user_id == current_user.id,
                AIEvaluation.health_score.is_not(None),
            )
            .group_by(AIEvaluation.season_id)
            .all()
        ):
            ai_stats[int(row.season_id)] = row

    analyzer = StageAgronomyAnalyzer.get_instance()
    items: List[Dict[str, Any]] = []
    for s in seasons:
        ts = tel_stats.get(s.id)
        ais = ai_stats.get(s.id)
        stage_meta = analyzer.get_stage_meta(s.current_stage)
        items.append(
            {
                "season_id": s.id,
                "season_name": s.season_name,
                "crop_id": s.crop_id,
                "crop_vi": _crop_name_vi(s.crop_id),
                "variety": s.variety,
                "status": s.status,
                "current_stage": s.current_stage,
                "current_stage_vi": str(stage_meta["label_vi"]),
                "planted_at": s.planted_at,
                "ended_at": s.ended_at,
                "yield_kg": s.yield_kg,
                "yield_unit": s.yield_unit or "kg",
                "sample_count": int(ts.cnt) if ts is not None else 0,
                "avg_moisture": _round_opt(ts.avg_moisture, 1) if ts is not None else None,
                "avg_temperature": _round_opt(ts.avg_temperature, 1) if ts is not None else None,
                "avg_ph": _round_opt(ts.avg_ph, 2) if ts is not None else None,
                "avg_ec": _round_opt(ts.avg_ec, 1) if ts is not None else None,
                "avg_n": _round_opt(ts.avg_n, 1) if ts is not None else None,
                "avg_p": _round_opt(ts.avg_p, 1) if ts is not None else None,
                "avg_k": _round_opt(ts.avg_k, 1) if ts is not None else None,
                "avg_health_score": _round_opt(ais.avg_health_score, 1) if ais is not None else None,
            }
        )

    deltas_vs_previous: Optional[Dict[str, Any]] = None
    trend_notes_vi: List[str] = []
    measured_items = [it for it in items if it["sample_count"] > 0]
    if len(measured_items) >= 2:
        latest_it, prev_it = measured_items[0], measured_items[1]
        d_ph = (
            round(latest_it["avg_ph"] - prev_it["avg_ph"], 2)
            if latest_it["avg_ph"] is not None and prev_it["avg_ph"] is not None
            else None
        )
        d_ec = (
            round(latest_it["avg_ec"] - prev_it["avg_ec"], 1)
            if latest_it["avg_ec"] is not None and prev_it["avg_ec"] is not None
            else None
        )
        d_moist = (
            round(latest_it["avg_moisture"] - prev_it["avg_moisture"], 1)
            if latest_it["avg_moisture"] is not None and prev_it["avg_moisture"] is not None
            else None
        )
        d_health = (
            round(latest_it["avg_health_score"] - prev_it["avg_health_score"], 1)
            if latest_it["avg_health_score"] is not None and prev_it["avg_health_score"] is not None
            else None
        )
        d_yield = (
            round(latest_it["yield_kg"] - prev_it["yield_kg"], 1)
            if latest_it["yield_kg"] is not None and prev_it["yield_kg"] is not None
            else None
        )

        if d_ph is not None:
            if d_ph <= -0.3:
                trend_notes_vi.append(
                    f"Độ chua pH giảm {abs(d_ph):.2f} so với vụ «{prev_it['season_name']}» — đất có xu hướng chua hóa, nên cân nhắc bón vôi đầu vụ."
                )
            elif d_ph >= 0.3:
                trend_notes_vi.append(
                    f"Độ pH cải thiện +{d_ph:.2f} so với vụ «{prev_it['season_name']}»."
                )
        if d_ec is not None:
            if d_ec >= 300.0:
                trend_notes_vi.append(
                    f"Độ mặn/muối EC tăng +{d_ec:.0f} µS/cm so với vụ trước — chú ý dấu hiệu tích tụ muối khoáng hoặc bón thừa phân vô cơ."
                )
            elif d_ec <= -300.0:
                trend_notes_vi.append(
                    f"Độ dẫn điện EC giảm {abs(d_ec):.0f} µS/cm so với vụ trước (xả mặn/cân bằng muối tốt hơn)."
                )
        if d_health is not None:
            if d_health >= 5.0:
                trend_notes_vi.append(
                    f"Điểm sức khỏe đất trung bình tăng +{d_health:.1f} điểm so với vụ trước."
                )
            elif d_health <= -5.0:
                trend_notes_vi.append(
                    f"Điểm sức khỏe đất trung bình giảm {abs(d_health):.1f} điểm so với vụ trước — cần bồi bổ hữu cơ phục hồi đất."
                )
        if not trend_notes_vi:
            trend_notes_vi.append(
                f"Chỉ số đất giữa «{latest_it['season_name']}» và «{prev_it['season_name']}» nhìn chung ổn định."
            )

        deltas_vs_previous = {
            "latest_season_id": latest_it["season_id"],
            "latest_season_name": latest_it["season_name"],
            "previous_season_id": prev_it["season_id"],
            "previous_season_name": prev_it["season_name"],
            "delta_ph": d_ph,
            "delta_ec": d_ec,
            "delta_moisture": d_moist,
            "delta_health_score": d_health,
            "delta_yield_kg": d_yield,
        }

    return {
        "zone_id": zone.id,
        "zone_name": zone.name,
        "season_count": len(items),
        "seasons": items,
        "deltas_vs_previous": deltas_vs_previous,
        "trend_notes_vi": trend_notes_vi,
    }
