from datetime import datetime
from typing import List, Literal, Optional

from pydantic import Field, conint, conlist, constr, validator

from app.agent.schemas import ChatResponse, Identifier, StrictModel, Text


EventId = conint(strict=True, ge=1, le=2147483647)
RunStatus = Literal["queued", "running", "cancel_requested", "cancelled", "completed",
                    "partial", "needs_evidence", "failed"]
Verdict = Literal["supports_alert", "contradicts_alert", "insufficient_evidence"]
FrameIndex = conint(strict=True, ge=1, le=600)


class InvestigationRequest(StrictModel):
    clientRequestId: Identifier
    eventId: EventId
    question: Text

    @validator("question")
    def nonblank_question(cls, value):
        if not value.strip():
            raise ValueError("question must not be blank")
        return value.strip()


class VisualObservation(StrictModel):
    detail: constr(strict=True, strip_whitespace=True, min_length=1, max_length=600)
    aspect: Literal["queue", "movement", "lane_use", "target", "other"] = "other"
    frames: conlist(FrameIndex, min_items=1, max_items=4, unique_items=True)


class VisualReport(StrictModel):
    verdict: Verdict
    summary: constr(strict=True, strip_whitespace=True, min_length=1, max_length=900)
    observations: conlist(VisualObservation, max_items=8)
    limitations: conlist(constr(strict=True, strip_whitespace=True, min_length=1, max_length=400), max_items=6)


class RuleDirection(StrictModel):
    label: str
    lane: str
    imageDirection: str
    start: List[float]
    end: List[float]


class InvestigationEvent(StrictModel):
    kind: str
    deviceId: Optional[str]
    recordedAt: Optional[str]
    ruleSource: Literal["event_snapshot", "current_reference", "unavailable"]
    ruleSnapshotId: Optional[str]
    directions: List[RuleDirection]


class InvestigationError(StrictModel):
    code: str
    message: str


class InvestigationRunResponse(StrictModel):
    id: str
    eventId: int
    question: str
    event: InvestigationEvent
    status: RunStatus
    stage: str
    createdAt: datetime
    updatedAt: datetime
    verdict: Optional[Verdict] = None
    result: Optional[ChatResponse] = None
    citedFrames: List[int] = Field(default_factory=list)
    error: Optional[InvestigationError] = None
