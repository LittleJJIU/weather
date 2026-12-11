from typing import List, Literal, Optional

from pydantic import Field, conint, constr, root_validator

from .schemas import Attachment, ChatResponse, Identifier, StrictModel

Title = constr(strict=True, strip_whitespace=True, min_length=1, max_length=80)
EpochMillis = conint(strict=True, ge=0, le=4_102_444_800_000)


class ConversationTitle(StrictModel):
    title: Title


class ImportedMessage(StrictModel):
    id: Identifier
    role: Literal["user", "assistant"]
    content: constr(strict=True, strip_whitespace=True, min_length=1, max_length=16000)
    createdAt: EpochMillis


class ConversationImport(ConversationTitle):
    id: Identifier
    createdAt: EpochMillis
    messages: List[ImportedMessage] = Field(default_factory=list, min_items=1, max_items=500)

    @root_validator(skip_on_failure=True)
    def bound_import(cls, values):
        messages = values["messages"]
        if len({item.id for item in messages}) != len(messages) or sum(len(item.content) for item in messages) > 240000:
            raise ValueError("invalid transcript size or duplicate message")
        return values


class ConversationSummary(ConversationTitle):
    id: Identifier
    createdAt: EpochMillis
    updatedAt: EpochMillis


class SavedTurn(StrictModel):
    id: Identifier
    role: Literal["user", "assistant"]
    content: str
    source: Literal["traffic", "imported"]
    status: Literal["pending", "completed", "error"]
    createdAt: EpochMillis
    requestId: Optional[Identifier] = None
    updatedAt: Optional[EpochMillis] = None
    investigationRunId: Optional[str] = None
    attachments: List[Attachment] = Field(default_factory=list)
    result: Optional[ChatResponse] = None
    error: Optional[str] = None


class ConversationDetail(ConversationSummary):
    turns: List[SavedTurn]
    nextBefore: Optional[int] = None
