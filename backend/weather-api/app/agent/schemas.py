from typing import List, Literal, Optional

from pydantic import BaseModel, Field, constr, root_validator, validator

Identifier = constr(strict=True, regex=r"^[A-Za-z0-9_-]{1,80}$")
Text = constr(strict=True, min_length=1, max_length=4000)


class StrictModel(BaseModel):
    class Config:
        extra = "forbid"


class HistoryMessage(StrictModel):
    role: Literal["user", "assistant"]
    content: Text


class ChatRequest(StrictModel):
    workspace: Literal["traffic"] = "traffic"
    clientRequestId: Identifier
    conversationId: Optional[Identifier] = None
    message: Text
    history: List[HistoryMessage] = Field(default_factory=list, max_items=12)
    attachmentIds: List[Identifier] = Field(default_factory=list, max_items=3)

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
    conversationId: str
    requestId: str
    message: str
    agentType: str = "traffic"
    model: str
    toolsUsed: List[str]
    latencyMs: int
    truncated: bool = False
    warning: Optional[str] = None
    evidence: List[MediaEvidence] = Field(default_factory=list)
