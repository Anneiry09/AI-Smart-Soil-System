from datetime import datetime
from typing import Any, Dict, List, Optional
from pydantic import BaseModel, ConfigDict, Field


class CareActionCreate(BaseModel):
    zone_id: int
    season_id: Optional[int] = None
    evaluation_id: Optional[int] = None
    action_type: str = Field(..., min_length=1, max_length=40)
    dosage_note: str = Field(..., min_length=1)
    performed_by: Optional[str] = Field(None, max_length=80)


class CareActionResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    zone_id: int
    season_id: Optional[int] = None
    evaluation_id: Optional[int]
    action_type: str
    dosage_note: str
    performed_by: Optional[str]
    performed_at: datetime


class AIEvaluationHistoryItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    telemetry_id: Optional[int]
    device_id: str
    season_id: Optional[int] = None
    growth_stage: Optional[str] = None
    model_a_version: Optional[str]
    model_b_version: Optional[str]
    health_code: str
    health_score: Optional[float]
    soil_profile_code: Optional[str]
    risk_level: Optional[str]
    is_anomaly: bool
    weather_snapshot: Optional[Dict[str, Any]]
    recommended_crops: Optional[List[Dict[str, Any]]]
    action_plan: Optional[List[Dict[str, Any]]]
    created_at: datetime
