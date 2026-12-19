from datetime import datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel, ConfigDict, Field


class DeviceClaimRequest(BaseModel):
    claim_code: str = Field(..., min_length=1, max_length=255)
    device_id: Optional[str] = Field(None, max_length=50)


class OwnedDeviceResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    device_id: str
    name: str
    zone_id: Optional[int] = None
    firmware_version: Optional[str] = None
    deployment_mode: str = "PORTABLE"
    latitude: Optional[float] = None
    longitude: Optional[float] = None
    is_measuring: bool = False
    is_active: bool = True
    is_online: bool = False
    last_seen_at: Optional[datetime] = None
    claimed_at: Optional[datetime] = None
    calibration_config: Dict[str, Any] = Field(default_factory=dict)


class MyDevicesSummaryResponse(BaseModel):
    devices: List[OwnedDeviceResponse]
    has_historical_data: bool
    historical_farm_count: int
    historical_record_count: int


class DeviceUnbindResponse(BaseModel):
    status: str = "unbound"
    device_id: str
    message: str
