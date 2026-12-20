"""Authenticated Inspection conversations and durable server-owned chat history."""
import logging
import os
from datetime import datetime
from typing import List, Literal, Optional
from types import SimpleNamespace

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, conlist, constr, root_validator, validator

from app.api.v1.auth import get_current_user, oauth2_scheme
from app.models.schemas import UserResponse
from app.core.database import get_db
from sqlalchemy.orm import Session
from sqlalchemy.orm import sessionmaker
from app.services.inspection_agent.orchestrator import run_agent, AgentOrchestrator, routing_enabled, failure_http_status
from app.services.inspection_agent.chat_debug import ChatDebugSummary, build_debug_summary
from app.services.inspection_agent.titles import name_conversation
from app.services.inspection_agent.attachments import AttachmentManager, normalize_ids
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
    attachmentIds: List[str] = Field(default_factory=list, max_items=3)

    @validator('attachmentIds', pre=True)
    def normalized_attachments(cls, value):
        return normalize_ids(value)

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
    content: Optional[str] = None
    status: Literal['success', 'degraded', 'failed', 'clarification', 'unsupported'] = 'success'
    error_code: str = ''
    diagnostics: Optional[ChatDebugSummary] = None
    user_message: Optional[str] = None
    retryable: bool = False
    completion_status: Literal['completed', 'partial', 'unavailable', 'clarification', 'unsupported'] = 'completed'
    conversationId: str
    requestId: str
    model: str
    sources: List[KnowledgeSource] = Field(default_factory=list, max_items=5)
    attachments: List[dict] = Field(default_factory=list, max_items=12)
    debug: Optional[ChatDebugSummary] = None

    @root_validator(pre=True)
    def normalize_content(cls, values):
        values = dict(values or {})
        values.setdefault('content', values.get('message'))
        return values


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
    attachments: List[dict] = Field(default_factory=list)
    status: Optional[Literal['success', 'degraded', 'failed', 'clarification', 'unsupported']] = None
    error_code: str = ''
    user_message: Optional[str] = None
    retryable: bool = False
    completion_status: Literal['completed', 'partial', 'unavailable', 'clarification', 'unsupported'] = 'completed'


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
            AttachmentManager().retire_conversation(db, current_user.id, conversation_id)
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


@router.post('/attachments', status_code=201)
async def upload_attachment(request: Request, conversationId: Optional[OpaqueId] = None,
                            current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    import asyncio
    from urllib.parse import unquote
    name = request.headers.get('X-File-Name', '')
    if not name or len(name) > 2048:
        raise error(422, 'attachment_filename', '需要有效的附件文件名。')
    with database_errors(db):
        try:
            return await asyncio.wait_for(AttachmentManager().upload(db, current_user.id,
                unquote(name), request.stream(), conversationId), timeout=120)
        except asyncio.TimeoutError:
            raise error(408, 'attachment_timeout', '附件上传超时，请重新上传。') from None


@router.get('/attachments')
def list_attachments(conversationId: Optional[str] = None,
                     current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    from app.models.inspection import InspectionAttachment as Attachment, InspectionTurnAttachment as Link
    from datetime import datetime
    if conversationId: ConversationRepository(db, current_user.id).owned(conversationId)
    rows = db.query(Attachment).filter(Attachment.user_id == current_user.id,
        Attachment.conversation_id == conversationId, Attachment.is_deleted.is_(False),
        Attachment.expires_at > datetime.utcnow(), ~db.query(Link).filter(Link.attachment_id == Attachment.id).exists()
        ).order_by(Attachment.created_at).limit(100).all()
    return {'items': [AttachmentManager.metadata(row) for row in rows]}


@router.get('/attachments/{attachment_id}/content')
def attachment_content(attachment_id: str, current_user: UserResponse = Depends(inspection_identity),
                       db: Session = Depends(get_db)):
    row, path = AttachmentManager().resolve(db, current_user.id, attachment_id)
    return FileResponse(path, media_type=row.mime, filename=row.name, headers={
        'Cache-Control': 'private, no-store', 'X-Content-Type-Options': 'nosniff',
        'Content-Security-Policy': "sandbox; default-src 'none'"})


@router.get('/attachments/{attachment_id}/preview')
def attachment_preview(attachment_id: str, query: str = Query('', max_length=500),
                       current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    row, _ = AttachmentManager().resolve(db, current_user.id, attachment_id)
    from app.services.inspection_agent.attachments import query_tokens
    tokens = query_tokens(query)
    chunks = sorted(enumerate(row.chunks), key=lambda item: -sum(token in item[1].casefold() for token in tokens))[:6]
    return {'attachment': AttachmentManager.metadata(row), 'chunks': [
        {'index': index, 'text': text[:1200]} for index, text in chunks]}


@router.delete('/attachments/{attachment_id}', status_code=204, response_class=Response)
def delete_attachment(attachment_id: str, current_user: UserResponse = Depends(inspection_identity),
                      db: Session = Depends(get_db)):
    AttachmentManager().delete(db, current_user.id, attachment_id)
    return Response(status_code=204)


class AlarmSaveRequest(BaseModel):
    clientRequestId: OpaqueId

    class Config:
        extra = 'forbid'


class AlarmGrantRequest(AlarmSaveRequest):
    resultId: OpaqueId
    sha256: constr(strict=True, regex=r'^[a-f0-9]{64}\Z')
    type: str
    min_width: float
    max_width: float


@router.post('/internal/alarm-consume', include_in_schema=False)
def consume_alarm_grant(body: AlarmGrantRequest, request: Request,
                        current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    from app.services.inspection_agent.alarm_write import consume_grant
    with database_errors(db):
        return consume_grant(db, current_user, request.headers.get('X-Alarm-Grant', ''), body)


class AlarmSaveConfirmation(AlarmSaveRequest):
    confirmationToken: constr(strict=True, min_length=32, max_length=128)
    confirmed: bool

    @validator('confirmed', pre=True)
    def explicit_confirmation(cls, value):
        if value is not True: raise ValueError('explicit confirmation required')
        return value


@router.get('/perception-results/{result_id}')
def get_perception_result(result_id: str, current_user: UserResponse = Depends(inspection_identity),
                           db: Session = Depends(get_db)):
    from app.services.inspection_agent.alarm_write import owned_result
    row = owned_result(db, current_user.id, result_id)
    overlay, _ = AttachmentManager().resolve(db, current_user.id, row.overlay_attachment_id)
    return {'id': row.id, 'metrics': row.metrics, 'overlay': AttachmentManager.metadata(overlay)}


@router.post('/perception-results/{result_id}/alarm/prepare')
def prepare_alarm_save(result_id: str, body: AlarmSaveRequest,
                       current_user: UserResponse = Depends(inspection_identity), db: Session = Depends(get_db)):
    from app.services.inspection_agent.alarm_write import prepare_write
    with database_errors(db):
        return prepare_write(db, current_user, result_id, body.clientRequestId)


@router.post('/perception-results/{result_id}/alarm/confirm')
def confirm_alarm_save(result_id: str, body: AlarmSaveConfirmation,
                       current_user: UserResponse = Depends(inspection_identity), token: str = Depends(oauth2_scheme),
                       db: Session = Depends(get_db)):
    from app.services.inspection_agent.alarm_write import confirm_write
    with database_errors(db):
        return confirm_write(db, current_user, token, result_id, body.clientRequestId, body.confirmationToken)


@router.post("/chat", response_model=ChatResponse, response_model_exclude_unset=True)
def chat(body: ChatRequest, response: Response, background_tasks: BackgroundTasks,
         current_user: UserResponse = Depends(inspection_identity), token: str = Depends(oauth2_scheme),
         db: Session = Depends(get_db), store=Depends(get_memory_store), archive=Depends(get_archive_store)):
    with database_errors(db):
        repo = ConversationRepository(db, current_user.id)
        ident = repo.resolve(body.conversationId, body.clientRequestId, body.message)
        memory = InspectionMemoryManager(repo, store, archive)
        receipt = memory.replay(ident, body.clientRequestId, body.message, body.attachmentIds)
        if receipt is not None:
            response.headers['X-Inspection-Memory'] = memory.mode
            return receipt
        with memory.session(current_user.id, ident):
            lease_cancel = memory.lease.lost if memory.lease is not None else None
            turn_id, receipt = repo.reserve(ident, body.clientRequestId, body.message, body.attachmentIds)
            if receipt is not None:
                response.headers['X-Inspection-Memory'] = memory.mode
                return receipt
            initial = repo.owned(ident)
            needs_title = initial.message_count == 0 and initial.title_source == "pending"
            # Browser history is never imported into trusted memory or filters.
            # Context contains a Python-only resolution alongside model messages.
            try:
                def load_context():
                    context = memory.get_context(current_user.id, ident, body.message)
                    if body.attachmentIds:
                        from app.services.inspection_agent.perception import AttachmentAccess
                        context.attachments, context.attachment_chunks = AttachmentManager().context_data(
                            db, current_user.id, ident, body.attachmentIds, body.message)
                        context.attachment_access = AttachmentAccess(sessionmaker(bind=db.get_bind()),
                            current_user.id, ident, turn_id, body.attachmentIds)
                    db.rollback()  # No SQL connection held during model/tool HTTP work.
                    return context

                task_state = None
                outcome = None
                if routing_enabled():
                    outcome = AgentOrchestrator().run(
                        body.message, body.clientRequestId, current_user, token,
                        context_loader=load_context, cancel_event=lease_cancel)
                    if outcome.status == 'failed':
                        status = failure_http_status(outcome.error_code)
                        user_message = outcome.user_message or '本次请求未能完成，请稍后重新执行。'
                        failure = error(status, outcome.error_code, user_message, body.clientRequestId)
                        failure.detail.update(user_message=user_message,
                                              retryable=outcome.retryable or status >= 500)
                        raise failure
                    message, model, sources = outcome.content, outcome.model, outcome.sources
                    task_state = outcome.task_state
                    # Persist only the server parser's conditions, never model
                    # entities. This also preserves compound-query follow-ups.
                    memory.resolution = outcome.query_resolution
                else:
                    messages = load_context()
                    sources = []
                    if any(item['kind'] in {'image', 'video'} for item in messages.attachments):
                        raise error(503, 'perception_routing_disabled',
                            '附件已安全保存；图像检测需要管理员启用 Inspection 多 Agent 路由。当前未执行视觉推理。', body.clientRequestId)
                    message, model = run_agent(
                        messages, body.clientRequestId, current_user, token, None, sources,
                        cancel_event=lease_cancel)
                    outcome = getattr(messages, 'orchestration_outcome', None)
                    if outcome is not None:
                        task_state = outcome.task_state
                        memory.resolution = outcome.query_resolution
                # A lost Redis lease is a cooperative cancellation signal. SQL
                # remains authoritative: persist one failed turn and never
                # publish a success/cache snapshot from the stale owner.
                if lease_cancel is not None and lease_cancel.is_set():
                    raise error(failure_http_status('orchestration_cancelled'),
                        'orchestration_cancelled', '会话执行许可已失效，本次请求已取消，请重试。',
                        body.clientRequestId)
            except HTTPException as failure:
                memory.cache_turn(SimpleNamespace(**repo.failed(ident, turn_id, failure)))
                failure.headers = {**(failure.headers or {}), 'X-Inspection-Memory': memory.mode}
                raise
            except Exception:
                failure = error(500, "inspection_agent_error", "巡检问答执行失败，请联系管理员。", body.clientRequestId)
                memory.cache_turn(SimpleNamespace(**repo.failed(ident, turn_id, failure)))
                failure.headers = {'X-Inspection-Memory': memory.mode}
                raise failure from None
            attachment_metadata = AttachmentManager().for_turn(db, current_user.id, turn_id) if body.attachmentIds else []
            result = ChatResponse(message=message, content=message,
                                  status=outcome.status if outcome is not None else 'success',
                                  error_code=outcome.error_code if outcome is not None else '',
                                  # Internal degradation diagnostics remain in
                                  # traces/debug. A successful HTTP response is
                                  # represented by its answer and completion status,
                                  # not a second user-facing warning channel.
                                  user_message=None,
                                  retryable=outcome.retryable if outcome is not None else False,
                                  completion_status=getattr(outcome, 'completion_status', 'completed') if outcome is not None else 'completed',
                                  conversationId=ident,
                                  requestId=body.clientRequestId, model=model,
                                  sources=sources, **({'attachments': attachment_metadata} if body.attachmentIds else {})).dict(exclude_unset=True)
            if task_state is not None:
                memory.commit_turn(ident, turn_id, result, task_state=task_state,
                                   task_results=getattr(outcome, 'task_results', ()))
            else:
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
            if (os.getenv('INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED', 'false').strip().lower() == 'true'
                    and current_user.role == 'admin' and outcome is not None):
                try:
                    # commit_turn/cache_receipt may retain the business dict.
                    # Attach to a fresh copy only after the commit boundary.
                    diagnostics = build_debug_summary(outcome).dict()
                    result = {**result, 'diagnostics': diagnostics, 'debug': diagnostics}
                except Exception:
                    logging.getLogger(__name__).warning('Inspection chat debug summary unavailable')
            return result
