import math
from datetime import datetime
from typing import Any, Dict, List, Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, field_validator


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
    boundary_source: str = "auto"
    boundary_locked: bool = False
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
    force: bool = False


class ManualBoundaryUpdate(BaseModel):
    coordinates: List[List[float]] = Field(..., min_length=3)
    boundary_locked: bool = True

    @field_validator("coordinates")
    @classmethod
    def validate_coordinates(cls, coords: List[List[float]]) -> List[List[float]]:
        validated: List[List[float]] = []
        for idx, pt in enumerate(coords):
            if not isinstance(pt, list) or len(pt) != 2:
                raise ValueError(f"Đỉnh #{idx + 1} phải có dạng [lon, lat].")
            lon = float(pt[0])
            lat = float(pt[1])
            if not (math.isfinite(lon) and math.isfinite(lat)):
                raise ValueError(f"Tọa độ tại đỉnh #{idx + 1} không hợp lệ.")
            if not (-180.0 <= lon <= 180.0):
                raise ValueError(f"Kinh độ (lon) tại đỉnh #{idx + 1} phải trong [-180, 180].")
            if not (-90.0 <= lat <= 90.0):
                raise ValueError(f"Vĩ độ (lat) tại đỉnh #{idx + 1} phải trong [-90, 90].")
            validated.append([lon, lat])
        return validated


class BoundaryLockUpdate(BaseModel):
    boundary_locked: bool


class WifiSavedNetworkItem(BaseModel):
    ssid: str = Field(..., min_length=1, max_length=64)
    rssi: Optional[int] = None
    is_connected: bool = False


class WifiStatusPayload(BaseModel):
    connected_ssid: Optional[str] = Field(None, max_length=64)
    rssi: Optional[int] = None
    ap_ssid: Optional[str] = Field(None, max_length=64)
    saved_networks: List[WifiSavedNetworkItem] = Field(default_factory=list)
    updated_at: Optional[str] = None


class WifiSyncRequest(BaseModel):
    connected_ssid: Optional[str] = Field(None, max_length=64)
    rssi: Optional[int] = None
    ap_ssid: Optional[str] = Field(None, max_length=64)
    saved_networks: List[WifiSavedNetworkItem] = Field(default_factory=list)


class WifiCommandCreate(BaseModel):
    action: Literal["add", "switch", "forget"]
    ssid: str = Field(..., min_length=1, max_length=64)
    password: Optional[str] = None
    confirm_disconnect: bool = False
    ttl_seconds: int = Field(default=600, ge=300, le=600)


class WifiCommandAckRequest(BaseModel):
    success: bool
    error_code: Optional[str] = Field(None, max_length=40)
    error_message: Optional[str] = Field(None, max_length=255)
    wifi_status: Optional[WifiSyncRequest] = None


class WifiCommandResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    action: str
    ssid: str
    confirm_disconnect: bool = False
    status: str
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    created_at: datetime
    expires_at: datetime
    acked_at: Optional[datetime] = None


class WifiOverviewResponse(BaseModel):
    device_id: str
    wifi_status: Optional[WifiStatusPayload] = None
    active_command: Optional[WifiCommandResponse] = None
    recent_commands: List[WifiCommandResponse] = Field(default_factory=list)
