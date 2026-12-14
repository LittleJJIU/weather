from typing import List, Literal, Optional

from pydantic import BaseModel, Field, PrivateAttr, constr, root_validator, validator

from app.agent.workflows.situation_contracts import SituationRequest, SituationResult
from app.agent.workflows.diagnostic_contracts import BrowserFrame, CameraId, DiagnosticReport

Identifier = constr(strict=True, regex=r"^[A-Za-z0-9_-]{1,80}$")
Text = constr(strict=True, min_length=1, max_length=4000)


class StrictModel(BaseModel):
    class Config:
        extra = "forbid"


class HistoryMessage(StrictModel):
    role: Literal["user", "assistant"]
    content: Text


class ChatRequest(StrictModel):
    _memory = PrivateAttr(default=None)
    _live = PrivateAttr(default=None)

    reasoningMode: Literal["auto", "fast", "deep"] = "auto"
    workspace: Literal["traffic"] = "traffic"
    clientRequestId: Identifier
    conversationId: Optional[Identifier] = None
    conversationTitle: Optional[constr(strict=True, strip_whitespace=True, min_length=1, max_length=80)] = None
    messageId: Optional[Identifier] = None
    investigationEventId: Optional[int] = Field(None, ge=1, le=2147483647)
    message: Text
    history: List[HistoryMessage] = Field(default_factory=list, max_items=12)
    attachmentIds: List[Identifier] = Field(default_factory=list, max_items=3)
    situationScopes: List[SituationRequest] = Field(default_factory=list, max_items=4)
    diagnosticDevices: List[CameraId] = Field(default_factory=list, max_items=4)
    diagnosticBrowserFrames: List[BrowserFrame] = Field(default_factory=list, max_items=4)

    @validator("attachmentIds")
    def unique_attachments(cls, value):
        if len(set(value)) != len(value):
            raise ValueError("duplicate attachments")
        return value

    @validator("message")
    def nonblank_message(cls, value):
        if not value.strip():
            raise ValueError("message must not be blank")
        return value.strip()

    @root_validator
    def bounded_history(cls, values):
        if sum(len(m.content) for m in values.get("history", [])) > 16000:
            raise ValueError("history exceeds 16000 characters")
        event_id = values.get("investigationEventId")
        if event_id is not None and values.get("attachmentIds") != [f"event-{event_id}"]:
            raise ValueError("investigation must retain its original event attachment")
        return values


class Attachment(StrictModel):
    id: Identifier
    name: constr(strict=True, min_length=1, max_length=120)
    kind: Literal["video", "image", "text"]
    size: int
    source: Literal["upload", "event"] = "upload"
    eventId: Optional[int] = None


class EvidenceFrame(StrictModel):
    index: int
    timestampSeconds: float
    sourceFrameIndex: Optional[int] = None


class MediaEvidence(Attachment):
    durationSeconds: Optional[float] = None
    frames: List[EvidenceFrame] = Field(default_factory=list)
    note: str
    sampleStride: Optional[int] = None
    ruleSource: Optional[str] = None
    ruleSnapshotId: Optional[str] = None
    analyzedFrameCount: int = 0
    windowStartSeconds: Optional[float] = None
    windowEndSeconds: Optional[float] = None


class ChatResponse(BaseModel):
    _memory_record = PrivateAttr(default=None)

    conversationId: str
    requestId: str
    message: str
    agentType: str = "traffic"
    model: str
    modelInvoked: bool = True
    toolsUsed: List[str]
    latencyMs: int
    truncated: bool = False
    warning: Optional[str] = None
    evidence: List[MediaEvidence] = Field(default_factory=list)
    situations: List[SituationResult] = Field(default_factory=list)
    pageLinks: List[str] = Field(default_factory=list)
    trafficDiagnostics: List[DiagnosticReport] = Field(default_factory=list)
    investigationRunId: Optional[str] = None
    citedFrames: List[int] = Field(default_factory=list)
