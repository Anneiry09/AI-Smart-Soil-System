from datetime import datetime
from typing import Optional
from pydantic import BaseModel, Field


class MapCheckinRequest(BaseModel):
    device_id: str = Field(..., min_length=1, max_length=50)
    latitude: float = Field(..., ge=-90.0, le=90.0)
    longitude: float = Field(..., ge=-180.0, le=180.0)
    location_accuracy_m: Optional[float] = Field(None, ge=0.0)
    location_label: Optional[str] = Field(None, max_length=100)
    location_source: str = Field(default="web_gps", max_length=30)
    located_at: Optional[datetime] = None
    attach_to_latest: bool = Field(
        default=False,
        description="Nếu True, gắn ngay tọa độ vào bản ghi telemetry mới nhất chưa có tọa độ",
    )
    one_shot: bool = Field(
        default=True,
        description="Nếu True, chỉ gắn cho đúng 1 bản ghi rồi tự hủy để tránh dính vĩnh viễn vào các bản ghi sau",
    )
    zone_id: Optional[int] = None


class MapCheckinResponse(BaseModel):
    status: str = "ok"
    device_id: str
    latitude: float
    longitude: float
    location_accuracy_m: Optional[float]
    location_label: Optional[str]
    location_source: str
    located_at: datetime
    attached_record_id: Optional[int] = None
