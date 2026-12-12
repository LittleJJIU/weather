"""Typed W2 request and measured result contracts."""
from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field, StrictBool, constr, validator


class SituationWindowInput(BaseModel):
    deviceId: constr(strict=True, strip_whitespace=True, min_length=1, max_length=50)
    start: datetime
    end: datetime

    class Config:
        extra = "forbid"

    @validator("start", "end", pre=True)
    def require_datetime(cls, value):
        if not isinstance(value, (str, datetime)):
            raise ValueError("expected an ISO date and time")
        return value


class SituationRequest(BaseModel):
    direct_answer: StrictBool = Field(False, description="只需评分、覆盖率、告警数或配对差值时设为 true，程序直接返回统计；解释趋势或原因时设为 false。")
    primary: SituationWindowInput
    comparison: Optional[SituationWindowInput] = None

    class Config:
        extra = "forbid"


class SituationDevice(BaseModel):
    id: str
    name: str


class SituationAlert(BaseModel):
    id: int
    timestamp: datetime
    occupancy: float
    slowRatio: float
    hasEvidence: bool


class SituationBucket(BaseModel):
    offsetMinutes: int
    durationMinutes: int
    sampledMinutes: int
    meanScore: Optional[float]


class SituationWindowResult(BaseModel):
    device: SituationDevice
    start: datetime
    end: datetime
    expectedMinutes: int
    sampledMinutes: int
    meanScore: Optional[float]
    latestSampleAt: Optional[datetime]
    alertCount: int
    alerts: List[SituationAlert]
    buckets: List[SituationBucket]


class SituationComparison(BaseModel):
    matchedMinutes: int
    primaryMean: Optional[float]
    comparisonMean: Optional[float]
    difference: Optional[float]


class SituationResult(BaseModel):
    timezone: str = "Asia/Shanghai"
    queriedAt: datetime
    primary: SituationWindowResult
    comparison: Optional[SituationWindowResult] = None
    scoreComparison: Optional[SituationComparison] = None
    notes: List[str]
