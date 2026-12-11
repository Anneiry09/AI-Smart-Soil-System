from datetime import datetime
from typing import Any, Dict, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field


class FarmCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    location: Optional[str] = Field(None, max_length=255)
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)
    area_ha: Optional[float] = Field(None, gt=0.0)


class FarmResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    location: Optional[str]
    latitude: Optional[float]
    longitude: Optional[float]
    area_ha: Optional[float]
    created_at: datetime


class ZoneCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    crop_type: Optional[str] = Field(None, max_length=60)
    soil_type: Optional[str] = Field(None, max_length=60)
    notes: Optional[str] = None


class ZoneResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    farm_id: int
    name: str
    crop_type: Optional[str]
    soil_type: Optional[str]
    notes: Optional[str]
    boundary_geojson: Optional[Dict[str, Any]] = None
    area_m2: Optional[float] = None
    created_at: datetime


class ZoneWithFarmResponse(ZoneResponse):
    farm_name: str


class DeviceRegisterRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    name: str = Field(..., min_length=1, max_length=100)
    zone_id: Optional[int] = None
    firmware_version: Optional[str] = Field(None, max_length=30)
    issue_api_key: bool = False


class DeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    zone_id: Optional[int]
    name: str
    firmware_version: Optional[str]
    calibration_config: Dict[str, Any]
    deployment_mode: str = "PORTABLE"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    location_updated_at: Optional[datetime] = None
    is_active: bool
    last_seen_at: Optional[datetime]
    created_at: datetime
    plain_api_key: Optional[str] = None


class DeviceCalibrationUpdate(BaseModel):
    moisture_offset: Optional[float] = None
    temp_offset: Optional[float] = None
    ph_offset: Optional[float] = None
    ec_scale: Optional[float] = Field(None, gt=0.0)


class DeviceLocationUpdate(BaseModel):
    deployment_mode: Literal["PORTABLE", "FIXED"] = "FIXED"
    latitude: Optional[float] = Field(None, ge=-90.0, le=90.0)
    longitude: Optional[float] = Field(None, ge=-180.0, le=180.0)
    zone_id: Optional[int] = None


class BoundaryRebuildRequest(BaseModel):
    mode: Literal["ordered", "convex_hull"] = "ordered"
