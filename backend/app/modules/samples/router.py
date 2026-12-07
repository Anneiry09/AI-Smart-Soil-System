import csv
import io
import uuid
from datetime import datetime
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import StreamingResponse
from sqlalchemy import desc
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import active_primary_key, get_db
from app.core.storage_manager import storage_manager
from app.modules.samples.classifier import SAMPLE_TYPES_META, classify_sample_conditions
from app.modules.samples.schemas import (
    MeasurementSampleCreate,
    MeasurementSampleResponse,
    MeasurementSampleUpdate,
)
from app.modules.samples.spatial import (
    build_zone_health_summary,
    compute_centroid,
    compute_convex_hull,
    compute_point_severity,
    compute_polygon_area_m2,
)
from app.modules.telemetry.models import MeasurementSample, TelemetryRecord

router = APIRouter(prefix="/samples", tags=["Multi-Environment Samples & Notes"])


def _split_tags(raw: Optional[str]) -> List[str]:
    if not raw:
        return []
    return [t.strip() for t in raw.split(",") if t.strip()]


def _to_response(sample: MeasurementSample, sync_res: Optional[dict] = None) -> MeasurementSampleResponse:
    type_meta = SAMPLE_TYPES_META.get(sample.sample_type, {"label": sample.sample_type})
    return MeasurementSampleResponse(
        id=sample.id,
        record_uuid=sample.record_uuid,
        device_id=sample.device_id,
        farm_owner=sample.farm_owner,
        zone_name=sample.zone_name,
        point_label=sample.point_label,
        latitude=sample.latitude,
        longitude=sample.longitude,
        gps_accuracy_m=sample.gps_accuracy_m,
        sample_type=sample.sample_type,
        sample_type_label=type_meta["label"],
        environment_detail=sample.environment_detail,
        moisture=sample.moisture,
        temperature=sample.temperature,
        ec=sample.ec,
        ph=sample.ph,
        nitrogen=sample.nitrogen,
        phosphorus=sample.phosphorus,
        potassium=sample.potassium,
        auto_condition_tags=_split_tags(sample.auto_condition_tags),
        confirmed_condition_tags=_split_tags(sample.confirmed_condition_tags),
        condition_summary=sample.condition_summary,
        note=sample.note,
        created_at=sample.created_at,
        storage_sync_result=sync_res,
    )


@router.get(
    "/types",
    summary="Danh sách các loại môi trường mẫu đo (Đất vườn thật, Đất test, Dung dịch test)",
)
def get_sample_types():
    return {
        "sample_types": SAMPLE_TYPES_META,
        "example_condition_tags": [
            "Đất mặn",
            "Đất chua",
            "Đất chua nặng (phèn)",
            "Đất kiềm",
            "Đất khô",
            "Đất úng / rất ướt",
            "Nghèo dinh dưỡng",
            "Đất tốt / Cân bằng",
            "Dung dịch chua (axit)",
            "Dung dịch trung tính",
            "Dung dịch kiềm (NaOH/bazơ)",
        ],
    }


@router.post(
    "/record",
    response_model=MeasurementSampleResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Lưu mẫu đo đa môi trường kèm ghi chú vườn/loại mẫu và tự động gắn nhãn tình trạng",
)
def record_measurement_sample(
    payload: MeasurementSampleCreate,
    db: Session = Depends(get_db),
):
    moisture = payload.moisture
    temperature = payload.temperature
    ec = payload.ec
    ph = payload.ph
    nitrogen = payload.nitrogen
    phosphorus = payload.phosphorus
    potassium = payload.potassium

    if any(v is None for v in (moisture, temperature, ec, ph)):
        latest = (
            db.query(TelemetryRecord)
            .filter(TelemetryRecord.device_id == payload.device_id)
            .order_by(desc(TelemetryRecord.created_at))
            .first()
        )
        if not latest:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Chưa có dữ liệu đo nào từ thiết bị. Vui lòng gửi kèm các chỉ số moisture, temperature, ec, ph.",
            )
        moisture = moisture if moisture is not None else latest.moisture
        temperature = temperature if temperature is not None else latest.temperature
        ec = ec if ec is not None else latest.ec
        ph = ph if ph is not None else latest.ph
        nitrogen = nitrogen if nitrogen is not None else latest.nitrogen
        phosphorus = phosphorus if phosphorus is not None else latest.phosphorus
        potassium = potassium if potassium is not None else latest.potassium

    auto_tags, summary = classify_sample_conditions(
        sample_type=payload.sample_type,
        moisture=float(moisture),
        temperature=float(temperature),
        ec=float(ec),
        ph=float(ph),
    )

    rec_uuid = str(uuid.uuid4())
    now_dt = datetime.utcnow()
    auto_tags_str = ", ".join(auto_tags)
    confirmed_str = (
        ", ".join(t.strip() for t in payload.confirmed_condition_tags if t.strip())
        if payload.confirmed_condition_tags
        else auto_tags_str
    )

    effective_zone = (
        payload.zone_name.strip()
        if payload.zone_name and payload.zone_name.strip()
        else payload.farm_owner.strip()
    )
    point_lbl = (
        payload.point_label.strip()
        if payload.point_label and payload.point_label.strip()
        else None
    )
    lat_val = round(float(payload.latitude), 7) if payload.latitude is not None else None
    lng_val = round(float(payload.longitude), 7) if payload.longitude is not None else None
    acc_val = round(float(payload.gps_accuracy_m), 2) if payload.gps_accuracy_m is not None else None

    sample = MeasurementSample(
        record_uuid=rec_uuid,
        device_id=payload.device_id,
        farm_owner=payload.farm_owner.strip(),
        zone_name=effective_zone,
        point_label=point_lbl,
        latitude=lat_val,
        longitude=lng_val,
        gps_accuracy_m=acc_val,
        sample_type=payload.sample_type,
        environment_detail=payload.environment_detail.strip() if payload.environment_detail else None,
        moisture=round(float(moisture), 2),
        temperature=round(float(temperature), 2),
        ec=round(float(ec), 2),
        ph=round(float(ph), 2),
        nitrogen=round(float(nitrogen), 2) if nitrogen is not None else None,
        phosphorus=round(float(phosphorus), 2) if phosphorus is not None else None,
        potassium=round(float(potassium), 2) if potassium is not None else None,
        auto_condition_tags=auto_tags_str,
        confirmed_condition_tags=confirmed_str,
        condition_summary=summary,
        note=payload.note.strip() if payload.note else None,
        created_at=now_dt,
    )
    db.add(sample)
    db.commit()
    db.refresh(sample)

    # Ghi kép đồng thời vào MySQL + SQL Server khi bật ENABLE_DUAL_DB=true
    dual_res = {"dual_db_enabled": False}
    if settings.ENABLE_DUAL_DB:
        dual_res = storage_manager.persist_dual_with_offline_fallback(
            record_type="measurement_sample",
            already_written_target=active_primary_key,
            payload={
                "record_uuid": rec_uuid,
                "device_id": sample.device_id,
                "farm_owner": sample.farm_owner,
                "zone_name": sample.zone_name,
                "point_label": sample.point_label,
                "latitude": sample.latitude,
                "longitude": sample.longitude,
                "gps_accuracy_m": sample.gps_accuracy_m,
                "sample_type": sample.sample_type,
                "environment_detail": sample.environment_detail,
                "moisture": sample.moisture,
                "temperature": sample.temperature,
                "ec": sample.ec,
                "ph": sample.ph,
                "nitrogen": sample.nitrogen,
                "phosphorus": sample.phosphorus,
                "potassium": sample.potassium,
                "auto_condition_tags": sample.auto_condition_tags,
                "confirmed_condition_tags": sample.confirmed_condition_tags,
                "condition_summary": sample.condition_summary,
                "note": sample.note,
                "created_at": now_dt.isoformat(),
            },
        )

    return _to_response(sample, sync_res=dual_res)


@router.patch(
    "/{sample_id}",
    response_model=MeasurementSampleResponse,
    summary="Cập nhật ghi chú / nhãn tình trạng sau đo cho 1 mẫu",
)
def update_sample_note(
    sample_id: int,
    payload: MeasurementSampleUpdate,
    db: Session = Depends(get_db),
):
    sample = db.query(MeasurementSample).filter(MeasurementSample.id == sample_id).first()
    if not sample:
        raise HTTPException(status_code=404, detail="Không tìm thấy mẫu đo này")

    if payload.farm_owner is not None:
        sample.farm_owner = payload.farm_owner.strip()
    if payload.zone_name is not None:
        sample.zone_name = payload.zone_name.strip()
    if payload.point_label is not None:
        sample.point_label = payload.point_label.strip()
    if payload.latitude is not None:
        sample.latitude = round(float(payload.latitude), 7)
    if payload.longitude is not None:
        sample.longitude = round(float(payload.longitude), 7)
    if payload.gps_accuracy_m is not None:
        sample.gps_accuracy_m = round(float(payload.gps_accuracy_m), 2)
    if payload.sample_type is not None:
        sample.sample_type = payload.sample_type
    if payload.environment_detail is not None:
        sample.environment_detail = payload.environment_detail.strip()
    if payload.confirmed_condition_tags is not None:
        sample.confirmed_condition_tags = ", ".join(
            t.strip() for t in payload.confirmed_condition_tags if t.strip()
        )
    if payload.note is not None:
        sample.note = payload.note.strip()

    db.commit()
    db.refresh(sample)
    return _to_response(sample)


@router.get(
    "/",
    response_model=List[MeasurementSampleResponse],
    summary="Tra cứu danh sách mẫu đo theo vườn, loại mẫu hoặc tình trạng",
)
def list_measurement_samples(
    sample_type: Optional[str] = Query(None, description="Lọc: field_soil | test_soil | test_solution"),
    farm_owner: Optional[str] = Query(None, description="Tìm theo tên vườn / chủ vườn"),
    condition: Optional[str] = Query(None, description="Tìm theo nhãn tình trạng (vd: Đất mặn, Đất chua)"),
    limit: int = Query(100, ge=1, le=1000),
    db: Session = Depends(get_db),
):
    query = db.query(MeasurementSample)
    if sample_type:
        query = query.filter(MeasurementSample.sample_type == sample_type)
    if farm_owner:
        query = query.filter(MeasurementSample.farm_owner.ilike(f"%{farm_owner}%"))
    if condition:
        query = query.filter(
            (MeasurementSample.auto_condition_tags.ilike(f"%{condition}%"))
            | (MeasurementSample.confirmed_condition_tags.ilike(f"%{condition}%"))
        )

    rows = query.order_by(desc(MeasurementSample.created_at)).limit(limit).all()
    return [_to_response(r) for r in rows]


@router.get(
    "/summary",
    summary="Thống kê chính xác tổng số mẫu đo (tách biệt đất vườn thật, đất test, dung dịch test & tình trạng)",
)
def get_samples_summary(db: Session = Depends(get_db)):
    rows = db.query(MeasurementSample).all()
    by_type = {"field_soil": 0, "test_soil": 0, "test_solution": 0}
    by_condition: dict[str, int] = {}
    by_owner: dict[str, int] = {}

    for r in rows:
        by_type[r.sample_type] = by_type.get(r.sample_type, 0) + 1
        by_owner[r.farm_owner] = by_owner.get(r.farm_owner, 0) + 1
        tags = _split_tags(r.confirmed_condition_tags or r.auto_condition_tags)
        for tag in tags:
            by_condition[tag] = by_condition.get(tag, 0) + 1

    return {
        "total_samples": len(rows),
        "by_sample_type": {
            k: {
                "label": SAMPLE_TYPES_META.get(k, {"label": k})["label"],
                "count": v,
            }
            for k, v in by_type.items()
        },
        "by_condition": by_condition,
        "by_farm_owner": by_owner,
    }


@router.get(
    "/export-csv",
    summary="Xuất tập dữ liệu mẫu đo có đầy đủ ghi chú vườn, loại môi trường và nhãn tình trạng ra CSV",
)
def export_samples_csv(
    sample_type: Optional[str] = Query(None, description="Lọc xuất riêng: field_soil | test_soil | test_solution"),
    db: Session = Depends(get_db),
):
    query = db.query(MeasurementSample).order_by(MeasurementSample.created_at.asc())
    if sample_type:
        query = query.filter(MeasurementSample.sample_type == sample_type)
    rows = query.all()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        "id",
        "record_uuid",
        "device_id",
        "farm_owner",
        "zone_name",
        "point_label",
        "latitude",
        "longitude",
        "gps_accuracy_m",
        "sample_type",
        "environment_detail",
        "moisture",
        "temperature",
        "ec",
        "ph",
        "nitrogen",
        "phosphorus",
        "potassium",
        "auto_condition_tags",
        "confirmed_condition_tags",
        "condition_summary",
        "note",
        "created_at",
    ])
    for r in rows:
        writer.writerow([
            r.id,
            r.record_uuid,
            r.device_id,
            r.farm_owner,
            r.zone_name or r.farm_owner,
            r.point_label or "",
            r.latitude if r.latitude is not None else "",
            r.longitude if r.longitude is not None else "",
            r.gps_accuracy_m if r.gps_accuracy_m is not None else "",
            r.sample_type,
            r.environment_detail or "",
            r.moisture,
            r.temperature,
            r.ec,
            r.ph,
            r.nitrogen,
            r.phosphorus,
            r.potassium,
            r.auto_condition_tags,
            r.confirmed_condition_tags or "",
            r.condition_summary,
            r.note or "",
            r.created_at,
        ])

    output.seek(0)
    filename = f"labeled_soil_samples_{sample_type or 'all'}.csv"
    return StreamingResponse(
        iter([output.getvalue()]),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={filename}"},
    )


@router.get(
    "/zones/map",
    summary="Gom nhóm các điểm đo có GPS theo từng khu vực để tự động vẽ đa giác & bản đồ thổ nhưỡng",
)
def get_zones_spatial_map(
    zone_name: Optional[str] = Query(None, description="Lọc riêng 1 khu vực đo"),
    sample_type: Optional[str] = Query(None, description="Lọc theo loại mẫu"),
    db: Session = Depends(get_db),
):
    query = db.query(MeasurementSample).filter(
        MeasurementSample.latitude.isnot(None),
        MeasurementSample.longitude.isnot(None),
    )
    if sample_type:
        query = query.filter(MeasurementSample.sample_type == sample_type)

    rows = query.order_by(MeasurementSample.created_at.asc()).all()
    grouped: dict[str, list[MeasurementSample]] = {}
    for r in rows:
        zname = (r.zone_name or r.farm_owner or "Khu vực mặc định").strip()
        if zone_name and zone_name.strip().lower() not in zname.lower():
            continue
        grouped.setdefault(zname, []).append(r)

    zones_out = []
    total_geo_points = 0

    for zname, items in grouped.items():
        coords = [(float(i.latitude), float(i.longitude)) for i in items]
        hull = compute_convex_hull(coords)
        centroid = compute_centroid(coords)
        area_m2 = compute_polygon_area_m2(hull) if len(hull) >= 3 else 0.0

        points_data = []
        for idx, item in enumerate(items, start=1):
            sev_score, sev_level = compute_point_severity(
                ph=float(item.ph),
                ec=float(item.ec),
                moisture=float(item.moisture),
                sample_type=item.sample_type,
            )
            tags = _split_tags(item.confirmed_condition_tags or item.auto_condition_tags)
            type_meta = SAMPLE_TYPES_META.get(item.sample_type, {"label": item.sample_type})
            points_data.append(
                {
                    "id": item.id,
                    "record_uuid": item.record_uuid,
                    "device_id": item.device_id,
                    "farm_owner": item.farm_owner,
                    "zone_name": zname,
                    "point_label": item.point_label or f"Điểm #{idx}",
                    "latitude": float(item.latitude),
                    "longitude": float(item.longitude),
                    "gps_accuracy_m": item.gps_accuracy_m,
                    "sample_type": item.sample_type,
                    "sample_type_label": type_meta["label"],
                    "environment_detail": item.environment_detail,
                    "moisture": item.moisture,
                    "temperature": item.temperature,
                    "ec": item.ec,
                    "ph": item.ph,
                    "nitrogen": item.nitrogen,
                    "phosphorus": item.phosphorus,
                    "potassium": item.potassium,
                    "tags": tags,
                    "condition_summary": item.condition_summary,
                    "note": item.note,
                    "severity_score": sev_score,
                    "severity_level": sev_level,
                    "created_at": item.created_at.isoformat() if item.created_at else None,
                }
            )

        total_geo_points += len(points_data)
        health_status, hotspot = build_zone_health_summary(points_data)

        def _avg(vals: list[Optional[float]]) -> Optional[float]:
            clean = [float(v) for v in vals if v is not None]
            return round(sum(clean) / len(clean), 2) if clean else None

        zones_out.append(
            {
                "zone_name": zname,
                "farm_owners": sorted({i.farm_owner for i in items}),
                "point_count": len(points_data),
                "has_polygon": len(hull) >= 3,
                "area_m2": area_m2,
                "centroid": centroid,
                "boundary_polygon": hull,
                "health_status": health_status,
                "hotspot_point": hotspot,
                "avg_metrics": {
                    "ph": _avg([i.ph for i in items]),
                    "ec": _avg([i.ec for i in items]),
                    "moisture": _avg([i.moisture for i in items]),
                    "temperature": _avg([i.temperature for i in items]),
                    "nitrogen": _avg([i.nitrogen for i in items]),
                    "phosphorus": _avg([i.phosphorus for i in items]),
                    "potassium": _avg([i.potassium for i in items]),
                },
                "points": points_data,
            }
        )

    zones_out.sort(key=lambda z: z["point_count"], reverse=True)
    return {
        "total_zones": len(zones_out),
        "total_geo_points": total_geo_points,
        "zones": zones_out,
    }


@router.post(
    "/zones/seed-demo",
    status_code=status.HTTP_201_CREATED,
    summary="Tạo nhanh bộ 6 điểm đo GPS mẫu cho 1 khu vực vườn để trình diễn bản đồ đa giác & bản đồ nhiệt",
)
def seed_demo_zone_points(
    zone_name: str = Query("Lô A2 - Vườn Sầu Riêng Đồng Nai"),
    base_lat: float = Query(10.9465, ge=-90.0, le=90.0),
    base_lng: float = Query(107.0185, ge=-180.0, le=180.0),
    force: bool = Query(False, description="Tạo thêm ngay cả khi khu vực đã có điểm đo"),
    db: Session = Depends(get_db),
):
    existing_count = (
        db.query(MeasurementSample)
        .filter(
            MeasurementSample.zone_name == zone_name,
            MeasurementSample.latitude.isnot(None),
            MeasurementSample.longitude.isnot(None),
        )
        .count()
    )
    if existing_count >= 5 and not force:
        return {
            "status": "ALREADY_EXISTS",
            "zone_name": zone_name,
            "existing_points": existing_count,
            "message": f"Khu vực '{zone_name}' đã có sẵn {existing_count} điểm đo GPS.",
        }

    # Lưới 6 điểm cắm thực tế quanh 1 lô vườn ~50m x 40m có sự phân hóa rõ rệt giữa các góc
    demo_points = [
        {
            "point_label": "Điểm #1 - Góc Đông Bắc (Chua & Mặn nhẹ)",
            "lat": base_lat + 0.00024,
            "lng": base_lng + 0.00028,
            "moisture": 36.5,
            "temperature": 30.2,
            "ec": 1620.0,
            "ph": 4.9,
            "nitrogen": 42.0,
            "phosphorus": 19.0,
            "potassium": 68.0,
            "note": "Góc đất trũng đọng phân, EC cao và pH chua cần xả rửa cục bộ.",
        },
        {
            "point_label": "Điểm #2 - Góc Tây Bắc (Đất cân bằng tốt)",
            "lat": base_lat + 0.00026,
            "lng": base_lng - 0.00025,
            "moisture": 54.2,
            "temperature": 27.4,
            "ec": 640.0,
            "ph": 6.4,
            "nitrogen": 74.0,
            "phosphorus": 38.0,
            "potassium": 112.0,
            "note": "Khu vực cây phát triển tốt, tơi xốp và giữ ẩm ổn định.",
        },
        {
            "point_label": "Điểm #3 - Trung Tâm Lô A2 (Đất tốt)",
            "lat": base_lat + 0.00002,
            "lng": base_lng + 0.00001,
            "moisture": 51.0,
            "temperature": 27.9,
            "ec": 710.0,
            "ph": 6.2,
            "nitrogen": 68.0,
            "phosphorus": 34.0,
            "potassium": 105.0,
            "note": "Vị trí giữa vườn sát trạm cảm biến chính ESP32_SOIL_01.",
        },
        {
            "point_label": "Điểm #4 - Cạnh Đông (Hơi chua)",
            "lat": base_lat - 0.00006,
            "lng": base_lng + 0.00031,
            "moisture": 46.8,
            "temperature": 28.6,
            "ec": 1120.0,
            "ph": 5.3,
            "nitrogen": 55.0,
            "phosphorus": 26.0,
            "potassium": 88.0,
            "note": "Khu vực gần rìa mương thoát nước, pH có xu hướng giảm.",
        },
        {
            "point_label": "Điểm #5 - Góc Tây Nam (Đất khô thiếu ẩm)",
            "lat": base_lat - 0.00025,
            "lng": base_lng - 0.00027,
            "moisture": 23.4,
            "temperature": 31.8,
            "ec": 540.0,
            "ph": 6.5,
            "nitrogen": 58.0,
            "phosphorus": 30.0,
            "potassium": 92.0,
            "note": "Nắng chiếu trực tiếp buổi chiều, béc tưới yếu làm đất khô nhanh.",
        },
        {
            "point_label": "Điểm #6 - Góc Đông Nam (Đất khá tốt)",
            "lat": base_lat - 0.00022,
            "lng": base_lng + 0.00024,
            "moisture": 48.5,
            "temperature": 28.1,
            "ec": 790.0,
            "ph": 6.1,
            "nitrogen": 65.0,
            "phosphorus": 32.0,
            "potassium": 98.0,
            "note": "Độ ẩm và dinh dưỡng đạt ngưỡng an toàn cho cây ăn trái.",
        },
    ]

    created_ids = []
    for p in demo_points:
        auto_tags, summary = classify_sample_conditions(
            sample_type="field_soil",
            moisture=p["moisture"],
            temperature=p["temperature"],
            ec=p["ec"],
            ph=p["ph"],
        )
        rec_uuid = str(uuid.uuid4())
        now_dt = datetime.utcnow()
        auto_tags_str = ", ".join(auto_tags)

        sample = MeasurementSample(
            record_uuid=rec_uuid,
            device_id="ESP32_SOIL_01",
            farm_owner=zone_name,
            zone_name=zone_name,
            point_label=p["point_label"],
            latitude=round(p["lat"], 7),
            longitude=round(p["lng"], 7),
            gps_accuracy_m=3.5,
            sample_type="field_soil",
            environment_detail="Đất vườn sầu riêng tầng rễ mặt (20cm)",
            moisture=p["moisture"],
            temperature=p["temperature"],
            ec=p["ec"],
            ph=p["ph"],
            nitrogen=p["nitrogen"],
            phosphorus=p["phosphorus"],
            potassium=p["potassium"],
            auto_condition_tags=auto_tags_str,
            confirmed_condition_tags=auto_tags_str,
            condition_summary=summary,
            note=p["note"],
            created_at=now_dt,
        )
        db.add(sample)
        db.commit()
        db.refresh(sample)
        created_ids.append(sample.id)

        if settings.ENABLE_DUAL_DB:
            storage_manager.persist_dual_with_offline_fallback(
                record_type="measurement_sample",
                already_written_target=active_primary_key,
                payload={
                    "record_uuid": rec_uuid,
                    "device_id": sample.device_id,
                    "farm_owner": sample.farm_owner,
                    "zone_name": sample.zone_name,
                    "point_label": sample.point_label,
                    "latitude": sample.latitude,
                    "longitude": sample.longitude,
                    "gps_accuracy_m": sample.gps_accuracy_m,
                    "sample_type": sample.sample_type,
                    "environment_detail": sample.environment_detail,
                    "moisture": sample.moisture,
                    "temperature": sample.temperature,
                    "ec": sample.ec,
                    "ph": sample.ph,
                    "nitrogen": sample.nitrogen,
                    "phosphorus": sample.phosphorus,
                    "potassium": sample.potassium,
                    "auto_condition_tags": sample.auto_condition_tags,
                    "confirmed_condition_tags": sample.confirmed_condition_tags,
                    "condition_summary": sample.condition_summary,
                    "note": sample.note,
                    "created_at": now_dt.isoformat(),
                },
            )

    return {
        "status": "CREATED",
        "zone_name": zone_name,
        "created_count": len(created_ids),
        "sample_ids": created_ids,
    }
