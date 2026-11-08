"""Authenticated Inspection conversations and durable server-owned chat history."""
import logging
from datetime import datetime
from typing import List, Literal, Optional
from types import SimpleNamespace

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response
from pydantic import BaseModel, Field, conlist, constr, root_validator, validator

from app.api.v1.auth import get_current_user, oauth2_scheme
from app.models.schemas import UserResponse
from app.core.database import get_db
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker
from app.services.inspection_agent.orchestrator import run_agent
from app.services.inspection_agent.titles import name_conversation
from app.services.inspection_agent.memory import (
    ArchiveUnavailable,
    ConversationRepository,
    InspectionMemoryManager,
    MemoryUnavailable,
    ProfileVersionConflict,
    conversation_data,
    database_errors,
    error,
    get_archive_store,
    get_memory_store,
    maintain_conversation,
)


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


class KnowledgeSource(BaseModel):
    document_id: constr(strict=True, min_length=1, max_length=256)
    chunk_id: constr(strict=True, min_length=1, max_length=256)
    title: constr(strict=True, min_length=1, max_length=300)
    section: constr(strict=True, max_length=500)

    @root_validator(pre=True)
    def normalize_legacy_identities(cls, values):
        # Accept the richer phase-three shape already stored in MySQL/Redis,
        # but expose only the four current public fields.
        values = dict(values or {})
        return {
            "document_id": values.get("document_id", values.get("documentId")),
            "chunk_id": values.get("chunk_id", values.get("chunkId")),
            "title": values.get("title"),
            "section": values.get("section", ""),
        }

    class Config:
        extra = "forbid"


class ChatResponse(BaseModel):
    message: str
    conversationId: str
    requestId: str
    model: str
    sources: List[KnowledgeSource] = Field(default_factory=list, max_items=5)


class ConversationCreate(BaseModel):
    title: constr(strict=True, strip_whitespace=True, min_length=1, max_length=80) = "新会话"

    class Config:
        extra = "forbid"


class ConversationRename(ConversationCreate):
    title: constr(strict=True, strip_whitespace=True, min_length=1, max_length=80)


class ConversationResponse(BaseModel):
    id: str
    title: str
    createdAt: datetime
    updatedAt: datetime
    messageCount: int


class ConversationList(BaseModel):
    items: List[ConversationResponse]
    total: int
    limit: int
    offset: int
    hasMore: bool


class MessageResponse(BaseModel):
    id: int
    sequence: int
    role: Literal["user", "assistant"]
    content: str
    createdAt: datetime
    clientRequestId: str
    sources: List[KnowledgeSource] = Field(default_factory=list, max_items=5)


class ConversationDetail(ConversationResponse):
    messages: List[MessageResponse]
    limit: int
    hasMore: bool
    nextBeforeSequence: Optional[int]


ProfileText = constr(strict=True, strip_whitespace=True, min_length=2, max_length=160)


class UserProfileData(BaseModel):
    preferences: conlist(ProfileText, max_items=20) = Field(default_factory=list)
    projectContext: conlist(ProfileText, max_items=20) = Field(default_factory=list)
    longTermNeeds: conlist(ProfileText, max_items=20) = Field(default_factory=list)

    class Config:
        extra = "forbid"


class UserProfileUpdate(UserProfileData):
    @root_validator(skip_on_failure=True)
    def contains_update(cls, values):
        if not any(values.get(field) for field in ('preferences', 'projectContext', 'longTermNeeds')):
            raise ValueError('at least one profile item is required')
        return values


class UserProfileResponse(BaseModel):
    profile: UserProfileData
    version: int
    updatedAt: Optional[datetime]
    sourceConversationId: Optional[str]
    sourceEndSequence: int


def inspection_identity(token: str = Depends(oauth2_scheme), db: Session = Depends(get_db)):
    with database_errors(db):
        return get_current_user(token, db)


def _profile_response(record):
    data = record.data if record is not None else {
        'preferences': [], 'project_context': [], 'long_term_needs': []}
    return {
        'profile': {
            'preferences': data['preferences'],
            'projectContext': data['project_context'],
            'longTermNeeds': data['long_term_needs'],
        },
        'version': record.version if record else 0,
        'updatedAt': record.updated_at if record else None,
        'sourceConversationId': (record.source_conversation_id or None) if record else None,
        'sourceEndSequence': record.source_end_sequence if record else 0,
    }


def _require_archive(archive):
    if not archive.enabled:
        raise error(503, 'inspection_long_term_memory_unavailable',
                    '长期记忆暂不可用，请联系管理员。')


@router.post("/conversations", response_model=ConversationResponse, status_code=201)
def create_conversation(body: Optional[ConversationCreate] = None,
                        current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    with database_errors(db):
        return conversation_data(ConversationRepository(db, current_user.id).create(body.title if body else "新会话"))


@router.get('/profile', response_model=UserProfileResponse)
def get_user_profile(current_user: UserResponse = Depends(inspection_identity),
                     archive=Depends(get_archive_store)):
    _require_archive(archive)
    try:
        return _profile_response(archive.profile(current_user.id))
    except ArchiveUnavailable:
        raise error(503, 'inspection_long_term_memory_unavailable',
                    '长期记忆暂不可用，请稍后重试。') from None


@router.patch('/profile', response_model=UserProfileResponse)
def update_user_profile(body: UserProfileUpdate,
                        current_user: UserResponse = Depends(inspection_identity),
                        archive=Depends(get_archive_store)):
    _require_archive(archive)
    supplied = {
        'preferences': body.preferences,
        'project_context': body.projectContext,
        'long_term_needs': body.longTermNeeds,
    }
    normalized = archive.normalize_profile(supplied)
    if any(len(normalized[key]) != len(supplied[key]) for key in supplied):
        raise error(422, 'profile_content_rejected',
                    '用户画像只能保存稳定的巡检偏好、项目背景和长期需求，不能包含凭据或临时告警数据。')
    try:
        return _profile_response(archive.update_profile(current_user.id, normalized))
    except ProfileVersionConflict:
        raise error(409, 'profile_version_conflict', '画像已更新，请重新读取后重试。') from None
    except ArchiveUnavailable:
        raise error(503, 'inspection_long_term_memory_unavailable',
                    '长期记忆暂不可用，请稍后重试。') from None


@router.delete('/profile', status_code=204, response_class=Response)
def delete_user_profile(current_user: UserResponse = Depends(inspection_identity),
                        archive=Depends(get_archive_store)):
    _require_archive(archive)
    try:
        archive.delete_profile(current_user.id)
    except ArchiveUnavailable:
        raise error(503, 'inspection_long_term_memory_unavailable',
                    '长期记忆暂不可用，请稍后重试。') from None
    return Response(status_code=204)


@router.get("/conversations", response_model=ConversationList)
def list_conversations(limit: int = Query(20, ge=1, le=100), offset: int = Query(0, ge=0),
                       current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    with database_errors(db):
        return ConversationRepository(db, current_user.id).list(limit, offset)


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
def get_conversation(conversation_id: OpaqueId, limit: int = Query(50, ge=1, le=100),
                     beforeSequence: Optional[int] = Query(None, ge=1),
                     current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    with database_errors(db):
        return ConversationRepository(db, current_user.id).detail(conversation_id, limit, beforeSequence)


@router.patch("/conversations/{conversation_id}", response_model=ConversationResponse)
def rename_conversation(conversation_id: OpaqueId, body: ConversationRename,
                        current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    with database_errors(db):
        return ConversationRepository(db, current_user.id).rename(conversation_id, body.title)


@router.delete("/conversations/{conversation_id}", status_code=204, response_class=Response)
def delete_conversation(conversation_id: OpaqueId, current_user: UserResponse = Depends(inspection_identity),
                        db: Session = Depends(get_db), store=Depends(get_memory_store),
                        archive=Depends(get_archive_store)):
    archive_status = 'disabled' if not archive.enabled else 'deleted'
    with database_errors(db):
        repo = ConversationRepository(db, current_user.id)
        memory = InspectionMemoryManager(repo, store, archive)
        with memory.session(current_user.id, conversation_id):
            repo.delete(conversation_id)  # Tombstone is durable BEFORE cache cleanup.
            try:
                store.clear(memory.keys)
            except MemoryUnavailable:
                memory.mode = 'mysql-fallback'
            if archive.enabled:
                try:
                    archive.delete_conversation(current_user.id, conversation_id)
                except ArchiveUnavailable:
                    # The SQL tombstone prevents stale archive recovery. The
                    # cleanup command can retry deletion after Chroma recovers.
                    archive_status = 'cleanup-pending'
    return Response(status_code=204, headers={
        'X-Inspection-Memory': memory.mode, 'X-Inspection-Archive': archive_status})


@router.post("/chat", response_model=ChatResponse)
def chat(body: ChatRequest, response: Response, background_tasks: BackgroundTasks,
         current_user: UserResponse = Depends(inspection_identity), token: str = Depends(oauth2_scheme),
         db: Session = Depends(get_db), store=Depends(get_memory_store), archive=Depends(get_archive_store)):
    with database_errors(db):
        repo = ConversationRepository(db, current_user.id)
        ident = repo.resolve(body.conversationId, body.clientRequestId, body.message)
        memory = InspectionMemoryManager(repo, store, archive)
        receipt = memory.replay(ident, body.clientRequestId, body.message)
        if receipt is not None:
            response.headers['X-Inspection-Memory'] = memory.mode
            return receipt
        with memory.session(current_user.id, ident):
            turn_id, receipt = repo.reserve(ident, body.clientRequestId, body.message)
            if receipt is not None:
                response.headers['X-Inspection-Memory'] = memory.mode
                return receipt
            initial = repo.owned(ident)
            needs_title = initial.message_count == 0 and initial.title_source == "pending"
            # Browser history is never imported into trusted memory or filters.
            # Context contains a Python-only resolution alongside model messages.
            try:
                messages = memory.get_context(current_user.id, ident, body.message)
                db.rollback()  # No SQL connection held during model/tool HTTP work.
                sources = []
                message, model = run_agent(
                    messages, body.clientRequestId, current_user, token, None, sources)
            except HTTPException as failure:
                memory.cache_turn(SimpleNamespace(**repo.failed(ident, turn_id, failure)))
                failure.headers = {**(failure.headers or {}), 'X-Inspection-Memory': memory.mode}
                raise
            except Exception:
                failure = error(500, "inspection_agent_error", "巡检问答执行失败，请联系管理员。", body.clientRequestId)
                memory.cache_turn(SimpleNamespace(**repo.failed(ident, turn_id, failure)))
                failure.headers = {'X-Inspection-Memory': memory.mode}
                raise failure from None
            result = ChatResponse(message=message, conversationId=ident,
                                  requestId=body.clientRequestId, model=model,
                                  sources=sources).dict()
            memory.commit_turn(ident, turn_id, result)
            if needs_title:
                try:
                    background_tasks.add_task(name_conversation, sessionmaker(bind=db.get_bind()),
                                              current_user.id, ident, turn_id)
                except Exception:
                    logging.getLogger(__name__).warning("Inspection title scheduling failed")
            if archive.enabled:
                background_tasks.add_task(
                    maintain_conversation, sessionmaker(bind=db.get_bind()),
                    current_user.id, ident, store, archive)
            response.headers['X-Inspection-Memory'] = memory.mode
            return result
