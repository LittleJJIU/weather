"""Inspection chat only; conversation history remains in the user's browser."""
from typing import List, Literal, Optional
from uuid import uuid4

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, constr, root_validator, validator

from app.api.v1.auth import get_current_user, oauth2_scheme
from app.models.schemas import UserResponse
from app.services.inspection_agent.orchestrator import run_agent


router = APIRouter(prefix="/agent/inspection", tags=["inspection-agent"])
MAX_HISTORY_MESSAGES = 20
# The deployed Qwen3 instance has an 8192-token context. Leave space for the
# server prompt and completion; character limits are not exact token counts.
MAX_MESSAGE_CHARS = 4000
MAX_TOTAL_CHARS = 5000
MessageText = constr(strict=True, strip_whitespace=True, min_length=1, max_length=MAX_MESSAGE_CHARS)
OpaqueId = constr(strict=True, regex=r"^[A-Za-z0-9_-]{1,128}\Z")


class HistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: MessageText

    class Config:
        extra = "forbid"


class ChatRequest(BaseModel):
    message: MessageText
    history: List[HistoryMessage] = Field(default_factory=list, max_items=MAX_HISTORY_MESSAGES)
    conversationId: Optional[OpaqueId] = None
    clientRequestId: OpaqueId

    @validator("history", pre=True)
    def history_is_array(cls, value):
        if not isinstance(value, list):
            raise ValueError("history must be an array")
        return value

    @root_validator(skip_on_failure=True)
    def limit_total_length(cls, values):
        if len(values["message"]) + sum(len(item.content) for item in values["history"]) > MAX_TOTAL_CHARS:
            raise ValueError("message and history exceed the total character limit")
        return values

    class Config:
        extra = "forbid"  # Includes user_id, system prompts and client-supplied model settings.


class ChatResponse(BaseModel):
    message: str
    conversationId: str
    requestId: str
    model: str


@router.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest, current_user: UserResponse = Depends(get_current_user),
         token: str = Depends(oauth2_scheme)):
    # Identity is resolved by the existing login dependency. No frontend user_id
    # is accepted. This stateless adapter neither reads nor stores server chats;
    # conversationId is correlation metadata, never a resource authorization key.
    messages = [item.dict() for item in body.history]
    messages.append({"role": "user", "content": body.message})
    message, model = run_agent(messages, body.clientRequestId, current_user, token)
    return ChatResponse(
        message=message, conversationId=body.conversationId or str(uuid4()),
        requestId=body.clientRequestId, model=model,
    )
