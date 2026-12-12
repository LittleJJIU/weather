"""Input and result contracts for the Traffic diagnostic tool."""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, confloat, conint, constr, root_validator, validator


MAX_CAMERAS = 4
CameraId = constr(strict=True, strip_whitespace=True, min_length=1, max_length=100)
Stage = Literal["capture", "inference", "preview", "rules", "event_store", "traffic_stats", "congestion_sample"]
Severity = Literal["problem", "warning", "info", "ok"]


class BrowserFrame(BaseModel):
    device_id: CameraId
    view: Literal["dashboard", "monitor"]
    generation: constr(strict=True, regex=r"^[a-f0-9]{32}$")
    frame_id: conint(strict=True, ge=1, le=2**53 - 1)
    captured_at: confloat(ge=0, le=4_102_444_800)
    observed_at: confloat(ge=0, le=4_102_444_800)
    counts: dict[constr(strict=True, min_length=1, max_length=40), conint(strict=True, ge=0, le=10000)]
    enabled: bool

    class Config:
        extra = "forbid"

    @validator("counts")
    def bounded_counts(cls, counts):
        if len(counts) > 32:
            raise ValueError("超出浏览器观测类别上限")
        return counts


class DiagnosticRequest(BaseModel):
    direct_answer: StrictBool = Field(False, description="只需检查链路状态和下一步建议时设为 true，需看图或推理时设为 false。")
    devices: List[CameraId] = Field(default_factory=list, max_items=MAX_CAMERAS)
    focus: Literal["overall", "capture", "detection", "display", "rules", "storage"] = "overall"
    target_class: Optional[constr(strict=True, strip_whitespace=True, min_length=1, max_length=32)] = None
    recent_minutes: int = Field(15, ge=1, le=120)
    start: Optional[datetime] = None
    end: Optional[datetime] = None
    include_timeline: bool = False
    include_records: bool = True
    visual: Literal["none", "matched", "preview"] = "none"

    class Config:
        extra = "forbid"

    @root_validator(skip_on_failure=True)
    def coherent_scope(cls, values):
        if (values["start"] is None) != (values["end"] is None):
            raise ValueError("历史起止时间须同时提供")
        if values["visual"] != "none" and (len(values["devices"]) != 1 or values["start"] is not None):
            raise ValueError("画面查询只支持单个摄像头的当前画面")
        if values["start"] is not None and not values["include_records"]:
            raise ValueError("历史排障需要核对时段内的数据库记录")
        return values


class Finding(BaseModel):
    stage: Stage
    code: str
    severity: Severity
    message: str


class Transition(BaseModel):
    stage: Stage
    status: str
    at: datetime


class FrameReference(BaseModel):
    device_id: str
    generation: str
    frame_id: int
    captured_at: datetime
    kind: Literal["matched", "preview"]
    preview_id: Optional[str] = None


class CameraDiagnostic(BaseModel):
    id: str
    name: str
    configured_status: str
    configured_model: str
    ai_enabled: bool
    runtime_model: Optional[str] = None
    source: Optional[str] = None
    generation: Optional[str] = None
    observed_since: Optional[datetime] = None
    timeline_start: Optional[datetime] = None
    omitted_transitions: int = 0
    timeline: List[Transition] = Field(default_factory=list)
    findings: List[Finding]
    stages: dict = Field(default_factory=dict)
    configuration: dict = Field(default_factory=dict)
    scheduler: Optional[dict] = None
    websocket: dict = Field(default_factory=dict)
    browser: Optional[dict] = None
    persisted: dict = Field(default_factory=dict)


class DiagnosticReport(BaseModel):
    checked_at: datetime
    start: datetime
    end: datetime
    historical: bool
    focus: str
    target_class: Optional[str] = None
    camera_count: int
    omitted_cameras: int
    cameras: List[CameraDiagnostic]
    visual_status: Literal["not_requested", "attached", "unavailable", "limit", "gateway_unavailable"]
    visual: Optional[FrameReference] = None
