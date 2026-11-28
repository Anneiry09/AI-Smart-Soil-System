from typing import List
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.security import generate_device_api_key, hash_api_key
from app.modules.farms.models import Device, Farm, Zone
from app.modules.farms.schemas import (
    DeviceCalibrationUpdate,
    DeviceRegisterRequest,
    DeviceResponse,
    FarmCreate,
    FarmResponse,
    ZoneCreate,
    ZoneResponse,
)

router = APIRouter(prefix="/farms", tags=["Farms & Devices"])


@router.get("/", response_model=List[FarmResponse], summary="Danh sách trang trại / vườn")
def list_farms(db: Session = Depends(get_db)):
    return db.query(Farm).order_by(Farm.id.asc()).all()


@router.post("/", response_model=FarmResponse, status_code=status.HTTP_201_CREATED, summary="Tạo vườn mới")
def create_farm(payload: FarmCreate, db: Session = Depends(get_db)):
    farm = Farm(**payload.model_dump())
    db.add(farm)
    db.commit()
    db.refresh(farm)
    return farm


@router.post("/{farm_id}/zones", response_model=ZoneResponse, status_code=status.HTTP_201_CREATED, summary="Tạo lô/khu vực trồng trong vườn")
def create_zone(farm_id: int, payload: ZoneCreate, db: Session = Depends(get_db)):
    farm = db.query(Farm).filter(Farm.id == farm_id).first()
    if not farm:
        raise HTTPException(status_code=404, detail="Không tìm thấy vườn")
    zone = Zone(farm_id=farm_id, **payload.model_dump())
    db.add(zone)
    db.commit()
    db.refresh(zone)
    return zone


@router.get("/{farm_id}/zones", response_model=List[ZoneResponse], summary="Danh sách lô/khu vực trong vườn")
def list_zones(farm_id: int, db: Session = Depends(get_db)):
    return db.query(Zone).filter(Zone.farm_id == farm_id).order_by(Zone.id.asc()).all()


@router.post("/devices", response_model=DeviceResponse, status_code=status.HTTP_201_CREATED, summary="Đăng ký hoặc cập nhật thiết bị ESP32")
def register_device(payload: DeviceRegisterRequest, db: Session = Depends(get_db)):
    if payload.zone_id is not None:
        zone = db.query(Zone).filter(Zone.id == payload.zone_id).first()
        if not zone:
            raise HTTPException(status_code=404, detail="Không tìm thấy khu vực (zone)")

    existing = db.query(Device).filter(Device.device_id == payload.device_id).first()
    plain_key = generate_device_api_key() if payload.issue_api_key else None

    if existing:
        existing.name = payload.name
        existing.zone_id = payload.zone_id
        if payload.firmware_version is not None:
            existing.firmware_version = payload.firmware_version
        if plain_key:
            existing.api_key_hash = hash_api_key(plain_key)
        db.commit()
        db.refresh(existing)
        resp = DeviceResponse.model_validate(existing)
        resp.plain_api_key = plain_key
        return resp

    device = Device(
        device_id=payload.device_id,
        name=payload.name,
        zone_id=payload.zone_id,
        firmware_version=payload.firmware_version,
        api_key_hash=hash_api_key(plain_key) if plain_key else None,
        calibration_config={},
    )
    db.add(device)
    db.commit()
    db.refresh(device)
    resp = DeviceResponse.model_validate(device)
    resp.plain_api_key = plain_key
    return resp


@router.get("/devices", response_model=List[DeviceResponse], summary="Danh sách thiết bị ESP32")
def list_devices(db: Session = Depends(get_db)):
    return db.query(Device).order_by(Device.id.asc()).all()


@router.patch("/devices/{device_id}/calibration", response_model=DeviceResponse, summary="Cập nhật hệ số hiệu chuẩn cảm biến")
def update_device_calibration(
    device_id: str,
    payload: DeviceCalibrationUpdate,
    db: Session = Depends(get_db),
):
    device = db.query(Device).filter(Device.device_id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Không tìm thấy thiết bị")

    new_cfg = dict(device.calibration_config or {})
    updates = payload.model_dump(exclude_none=True)
    new_cfg.update(updates)
    device.calibration_config = new_cfg
    db.commit()
    db.refresh(device)
    return device
