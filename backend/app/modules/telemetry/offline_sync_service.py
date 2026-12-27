import logging
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple

import numpy as np
from fastapi import BackgroundTasks
from sqlalchemy import desc, func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.modules.auth.models import User
from app.modules.farms.boundary_service import auto_rebuild_zone_boundary_if_unlocked
from app.modules.farms.models import Device, Farm, Zone
from app.modules.farms.seasons_service import resolve_season_id_for_timestamp
from app.modules.recommendations.service import (
    evaluate_and_persist_single_record_ai_in_session,
    run_sequential_gemini_evaluations,
)
from app.modules.soil_ai.models import AIEvaluation
from app.modules.telemetry.control_service import (
    MAX_AUTO_GPS_ACCURACY_M,
    _median_optional,
    _normalize_utc,
)
from app.modules.telemetry.models import RawTelemetryRecord, SoilBatch, TelemetryRecord
from app.modules.telemetry.quality import apply_calibration, classify_telemetry_quality
from app.modules.telemetry.schemas import (
    OfflineBatchSyncItem,
    OfflineSyncItemResult,
    OfflineSyncRequest,
    OfflineSyncResponse,
)

logger = logging.getLogger(__name__)


def _extract_ai_sync_fields(
    eval_row: Optional[AIEvaluation],
) -> Tuple[Optional[float], Optional[str], Optional[str]]:
    if eval_row is None:
        return None, None, None
    ai_eval = (eval_row.payload_snapshot or {}).get("ai_evaluation") or {}
    soil_health = ai_eval.get("soil_health") or {}
    title = (
        ai_eval.get("overall_title")
        or soil_health.get("label_vi")
        or eval_row.health_code
    )
    return (
        eval_row.health_score,
        eval_row.health_code,
        str(title) if title else None,
    )


def _resolve_existing_batch_result(
    db: Session,
    existing: SoilBatch,
    current_user: User,
    batch_uuid: str,
) -> OfflineSyncItemResult:
    if existing.owner_user_id == current_user.id:
        existing_quality: Optional[str] = None
        ai_score: Optional[float] = None
        ai_code: Optional[str] = None
        ai_title: Optional[str] = None
        if existing.telemetry_record_id is not None:
            row = (
                db.query(TelemetryRecord.data_quality)
                .filter(TelemetryRecord.id == existing.telemetry_record_id)
                .first()
            )
            if row is not None:
                existing_quality = row[0]
            eval_row = (
                db.query(AIEvaluation)
                .filter(AIEvaluation.telemetry_id == existing.telemetry_record_id)
                .order_by(desc(AIEvaluation.created_at), desc(AIEvaluation.id))
                .first()
            )
            ai_score, ai_code, ai_title = _extract_ai_sync_fields(eval_row)
        return OfflineSyncItemResult(
            client_batch_uuid=batch_uuid,
            status="DUPLICATE_IGNORED",
            batch_id=existing.id,
            telemetry_record_id=existing.telemetry_record_id,
            data_quality=existing_quality,
            location_status=existing.location_status,
            ai_health_score=ai_score,
            ai_health_code=ai_code,
            ai_overall_title=ai_title,
            message="Lô đo đã được đồng bộ trước đó.",
        )

    return OfflineSyncItemResult(
        client_batch_uuid=batch_uuid,
        status="REJECTED_OWNERSHIP",
        batch_id=None,
        telemetry_record_id=None,
        data_quality=None,
        location_status=None,
        message="Bạn không có quyền đồng bộ mã lô này.",
    )


def _resolve_offline_batch_quality(
    med_raw: Dict[str, Optional[float]],
    all_hw_error: bool,
    environment_type: Optional[str] = None,
) -> str:
    if all_hw_error:
        return "HARDWARE_ERROR"
    return classify_telemetry_quality(
        moisture=float(med_raw["moisture"] or 0.0),
        temperature=float(med_raw["temperature"] or 0.0),
        ec=float(med_raw["ec"] or 0.0),
        ph=float(med_raw["ph"] or 0.0),
        n=med_raw.get("nitrogen"),
        p=med_raw.get("phosphorus"),
        k=med_raw.get("potassium"),
        environment_type=environment_type,
    )


def _sync_single_offline_batch(
    db: Session,
    item: OfflineBatchSyncItem,
    current_user: User,
    weather_cache: Optional[Dict[Tuple[float, float], Dict[str, Any]]] = None,
    gemini_eval_ids: Optional[List[int]] = None,
) -> OfflineSyncItemResult:
    now = datetime.now(timezone.utc)
    batch_uuid = item.client_batch_uuid
    measured_at_utc = _normalize_utc(item.measured_at)

    try:
        # 1. Kiểm tra idempotency theo client_batch_uuid
        existing = (
            db.query(SoilBatch)
            .filter(SoilBatch.client_batch_uuid == batch_uuid)
            .first()
        )
        if existing is not None:
            return _resolve_existing_batch_result(db, existing, current_user, batch_uuid)

        # 2. Khóa Device (SELECT ... FOR UPDATE) và xác thực quyền sở hữu
        device = (
            db.query(Device)
            .filter(Device.device_id == item.device_id)
            .with_for_update()
            .first()
        )
        if device is None or not device.is_active or device.owner_user_id != current_user.id:
            db.rollback()
            return OfflineSyncItemResult(
                client_batch_uuid=batch_uuid,
                status="REJECTED_OWNERSHIP",
                message="Thiết bị không tồn tại, đã bị khóa hoặc không thuộc quyền sở hữu của bạn.",
            )

        # 3. Xác thực quyền sở hữu Zone (nếu có)
        resolved_zone_id: Optional[int] = None
        if item.zone_id is not None:
            zone_q = (
                db.query(Zone)
                .join(Farm, Zone.farm_id == Farm.id)
                .filter(
                    Zone.id == item.zone_id,
                    Farm.owner_user_id == current_user.id,
                )
            )
            if item.farm_id is not None:
                zone_q = zone_q.filter(Zone.farm_id == item.farm_id)
            zone = zone_q.first()
            if zone is None:
                db.rollback()
                return OfflineSyncItemResult(
                    client_batch_uuid=batch_uuid,
                    status="REJECTED_ZONE",
                    message="Khu vực (zone) không hợp lệ hoặc không thuộc quyền sở hữu của bạn.",
                )
            resolved_zone_id = zone.id

        # 4. Cấp phát batch_seq trong control_epoch = 0 (tuyệt đối không đụng control_epoch / is_measuring của Device)
        max_seq = (
            db.query(func.max(SoilBatch.batch_seq))
            .filter(
                SoilBatch.device_id == device.device_id,
                SoilBatch.control_epoch == 0,
            )
            .scalar()
        )
        next_batch_seq = (int(max_seq) + 1) if max_seq is not None else 0

        # 5. Chính sách môi trường & phân loại từng mẫu thô
        is_field_soil = True
        env_type = "field_production"
        env_label = (item.environment_label or "").strip() or "Đất trồng thực tế"

        prepared_rows: List[Dict[str, Any]] = []
        for s in item.raw_samples:
            m = round(float(s.moisture), 2)
            t = round(float(s.temperature), 2)
            ec = round(float(s.ec), 2)
            ph = round(float(s.ph), 2)
            n = round(float(s.nitrogen), 2) if s.nitrogen is not None else None
            p = round(float(s.phosphorus), 2) if s.phosphorus is not None else None
            k = round(float(s.potassium), 2) if s.potassium is not None else None
            dq = classify_telemetry_quality(
                moisture=m,
                temperature=t,
                ec=ec,
                ph=ph,
                n=n,
                p=p,
                k=k,
                environment_type=env_type,
            )
            row_measured_at = (
                _normalize_utc(s.captured_at) if s.captured_at is not None else measured_at_utc
            )
            prepared_rows.append(
                {
                    "moisture": m,
                    "temperature": t,
                    "ec": ec,
                    "ph": ph,
                    "nitrogen": n,
                    "phosphorus": p,
                    "potassium": k,
                    "data_quality": dq,
                    "measured_at": row_measured_at,
                }
            )

        non_hw_rows = [r for r in prepared_rows if r["data_quality"] != "HARDWARE_ERROR"]
        all_hw_error = len(non_hw_rows) == 0
        used_rows = prepared_rows if all_hw_error else non_hw_rows

        med_raw = {
            "moisture": round(float(np.median([r["moisture"] for r in used_rows])), 2),
            "temperature": round(float(np.median([r["temperature"] for r in used_rows])), 2),
            "ec": round(float(np.median([r["ec"] for r in used_rows])), 2),
            "ph": round(float(np.median([r["ph"] for r in used_rows])), 2),
            "nitrogen": _median_optional([r["nitrogen"] for r in used_rows]),
            "phosphorus": _median_optional([r["phosphorus"] for r in used_rows]),
            "potassium": _median_optional([r["potassium"] for r in used_rows]),
        }
        batch_quality = _resolve_offline_batch_quality(
            med_raw,
            all_hw_error,
            environment_type=env_type,
        )
        calibrated = apply_calibration(med_raw, device.calibration_config)

        # 6. Chốt vị trí theo ngưỡng GNSS thống nhất (<= 25m hoặc manual_pin)
        has_coords = item.latitude is not None and item.longitude is not None
        acc_ok = item.accuracy_m is not None and item.accuracy_m <= MAX_AUTO_GPS_ACCURACY_M
        cleaned_point_label = (item.point_label or "").strip()

        if has_coords and (item.coord_source == "manual_pin" or acc_ok):
            location_status = "CONFIRMED"
            batch_lat: Optional[float] = round(float(item.latitude), 7)
            batch_lon: Optional[float] = round(float(item.longitude), 7)
            batch_acc: Optional[float] = item.accuracy_m
            batch_coord_source: Optional[str] = item.coord_source or "gps_filtered"
            is_pinned_point = True
            located_at: Optional[datetime] = measured_at_utc
            point_label: Optional[str] = cleaned_point_label[:60] if cleaned_point_label else None
            location_label: Optional[str] = (
                cleaned_point_label[:100] if cleaned_point_label else env_label[:100]
            )
        else:
            location_status = "UNLOCATED"
            batch_lat = None
            batch_lon = None
            batch_acc = None
            batch_coord_source = None
            is_pinned_point = False
            located_at = None
            point_label = cleaned_point_label[:60] if cleaned_point_label else None
            location_label = cleaned_point_label[:100] if cleaned_point_label else None

        row_times = [r["measured_at"] for r in prepared_rows]
        started_at = min(row_times)
        completed_at = max(row_times)

        resolved_season_id = resolve_season_id_for_timestamp(
            db, resolved_zone_id, measured_at_utc, owner_user_id=current_user.id
        )

        # 7. Ghi SoilBatch, TelemetryRecord và toàn bộ RawTelemetryRecord
        batch = SoilBatch(
            device_id=device.device_id,
            owner_user_id=current_user.id,
            control_epoch=0,
            batch_seq=next_batch_seq,
            client_batch_uuid=batch_uuid,
            ingestion_source="OFFLINE_BLE",
            mode="SINGLE_BATCH",
            zone_id=resolved_zone_id,
            season_id=resolved_season_id,
            session_id=None,
            sample_status="READY",
            location_status=location_status,
            lat=batch_lat,
            lon=batch_lon,
            accuracy_m=batch_acc,
            coord_source=batch_coord_source,
            started_at=started_at,
            completed_at=completed_at,
        )
        db.add(batch)
        db.flush()

        median_rec = TelemetryRecord(
            device_id=device.device_id,
            owner_user_id=current_user.id,
            session_id=None,
            zone_id=resolved_zone_id,
            season_id=resolved_season_id,
            moisture=med_raw["moisture"],
            temperature=med_raw["temperature"],
            ec=med_raw["ec"],
            ph=med_raw["ph"],
            nitrogen=med_raw["nitrogen"],
            phosphorus=med_raw["phosphorus"],
            potassium=med_raw["potassium"],
            calibrated_data=calibrated,
            data_quality=batch_quality,
            is_field_soil=is_field_soil,
            latitude=batch_lat,
            longitude=batch_lon,
            gps_accuracy_m=batch_acc,
            location_accuracy_m=batch_acc,
            is_pinned_point=is_pinned_point,
            point_label=point_label,
            location_label=location_label,
            location_source=batch_coord_source,
            located_at=located_at,
            sample_count=len(used_rows),
            environment_label=env_label,
            created_at=measured_at_utc,
        )
        db.add(median_rec)
        db.flush()

        raw_orm_rows = [
            RawTelemetryRecord(
                device_id=device.device_id,
                owner_user_id=current_user.id,
                session_id=None,
                batch_id=batch.id,
                control_epoch=0,
                batch_seq=next_batch_seq,
                moisture=r["moisture"],
                temperature=r["temperature"],
                ec=r["ec"],
                ph=r["ph"],
                nitrogen=r["nitrogen"],
                phosphorus=r["phosphorus"],
                potassium=r["potassium"],
                data_quality=r["data_quality"],
                is_field_soil=is_field_soil,
                sample_seq=None,
                environment_label=env_label,
                median_record_id=median_rec.id,
                measured_at=r["measured_at"],
                received_at=now,
                created_at=r["measured_at"],
            )
            for r in prepared_rows
        ]
        db.add_all(raw_orm_rows)
        db.flush()

        batch.telemetry_record_id = median_rec.id
        median_rec.raw_start_id = min(r.id for r in raw_orm_rows)
        median_rec.raw_end_id = max(r.id for r in raw_orm_rows)

        if (
            location_status == "CONFIRMED"
            and resolved_zone_id is not None
            and batch_quality != "HARDWARE_ERROR"
        ):
            auto_rebuild_zone_boundary_if_unlocked(db, resolved_zone_id)

        db.commit()

        ai_score: Optional[float] = None
        ai_code: Optional[str] = None
        ai_title: Optional[str] = None
        if batch_quality == "VALID" and is_field_soil:
            try:
                eval_row = evaluate_and_persist_single_record_ai_in_session(
                    db,
                    median_rec,
                    weather_cache=weather_cache,
                )
                ai_score, ai_code, ai_title = _extract_ai_sync_fields(eval_row)
                if eval_row is not None and gemini_eval_ids is not None:
                    gemini_eval_ids.append(eval_row.id)
            except Exception as ai_exc:
                logger.warning(
                    "Synchronous offline AI evaluation failed for telemetry %s (batch %s already committed): %s",
                    median_rec.id,
                    batch.id,
                    ai_exc,
                )
                db.rollback()

        return OfflineSyncItemResult(
            client_batch_uuid=batch_uuid,
            status="SYNCED",
            batch_id=batch.id,
            telemetry_record_id=median_rec.id,
            data_quality=batch_quality,
            location_status=location_status,
            ai_health_score=ai_score,
            ai_health_code=ai_code,
            ai_overall_title=ai_title,
            message="Đồng bộ lô đo offline thành công.",
        )

    except IntegrityError as exc:
        db.rollback()
        existing = (
            db.query(SoilBatch)
            .filter(SoilBatch.client_batch_uuid == batch_uuid)
            .first()
        )
        if existing is not None:
            return _resolve_existing_batch_result(db, existing, current_user, batch_uuid)
        logger.warning("Offline sync IntegrityError for batch %s: %s", batch_uuid, exc)
        return OfflineSyncItemResult(
            client_batch_uuid=batch_uuid,
            status="FAILED",
            message="Lỗi ràng buộc dữ liệu khi đồng bộ lô đo.",
        )
    except Exception as exc:
        db.rollback()
        logger.warning("Offline sync failed for batch %s: %s", batch_uuid, exc)
        return OfflineSyncItemResult(
            client_batch_uuid=batch_uuid,
            status="FAILED",
            message="Lỗi hệ thống khi đồng bộ lô đo.",
        )


def sync_offline_batches(
    db: Session,
    payload: OfflineSyncRequest,
    current_user: User,
    background_tasks: BackgroundTasks,
) -> OfflineSyncResponse:
    """Đồng bộ idempotent danh sách lô đo BLE offline theo đúng thứ tự thời gian đo và chấm AI ngay."""
    indexed = list(enumerate(payload.batches))
    indexed.sort(key=lambda pair: (_normalize_utc(pair[1].measured_at), pair[0]))

    results_by_idx: List[Optional[OfflineSyncItemResult]] = [None] * len(payload.batches)
    weather_cache: Dict[Tuple[float, float], Dict[str, Any]] = {}
    gemini_eval_ids: List[int] = []

    for orig_idx, item in indexed:
        results_by_idx[orig_idx] = _sync_single_offline_batch(
            db,
            item,
            current_user,
            weather_cache=weather_cache,
            gemini_eval_ids=gemini_eval_ids,
        )

    if settings.gemini_ai_enabled and gemini_eval_ids:
        background_tasks.add_task(
            run_sequential_gemini_evaluations,
            list(gemini_eval_ids),
            db.get_bind(),
        )

    ordered_results: List[OfflineSyncItemResult] = [r for r in results_by_idx if r is not None]
    synced = sum(1 for r in ordered_results if r.status == "SYNCED")
    duplicates = sum(1 for r in ordered_results if r.status == "DUPLICATE_IGNORED")
    rejected = sum(1 for r in ordered_results if r.status in ("REJECTED_OWNERSHIP", "REJECTED_ZONE"))
    failed = sum(1 for r in ordered_results if r.status == "FAILED")

    return OfflineSyncResponse(
        total=len(ordered_results),
        synced=synced,
        duplicates=duplicates,
        rejected=rejected,
        failed=failed,
        results=ordered_results,
    )
