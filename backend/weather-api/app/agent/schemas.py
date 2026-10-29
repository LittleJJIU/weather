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
