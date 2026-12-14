"""Dispatch persisted Traffic turns through the existing bounded workers."""
import asyncio
import logging
import time
import threading
from typing import Literal, Optional
from uuid import uuid4

from pydantic import BaseModel
from sqlalchemy.exc import SQLAlchemyError

from app.llm.client import LLMClient
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.models import User
from .conversation_repository import ConversationRepository
from .media import media_store
from .live import LiveTurn
from .memory.retrieval import semantic_memory
from .registry import ToolContext, traffic_permissions
from .runtime import runtime
from .schemas import ChatResponse
from .service import TrafficAgent
from .tools.traffic import build_traffic_registry
from .workflows.contracts import InvestigationRequest
from .workflows.investigation import enqueue_investigation
from .workflows.repository import ACTIVE, repository as investigations

log = logging.getLogger("uvicorn.error.agent.chat")


class JobError(BaseModel):
    code: str
    message: str


class ChatJobView(BaseModel):
    requestId: str
    status: Literal["running", "completed", "failed"]
    stage: Literal["queued", "preparing", "model", "tools", "answer", "reviewing", "finished"]
    result: Optional[ChatResponse] = None
    error: Optional[JobError] = None


class ChatJobs:
    def __init__(self, worker, rows, *, store=media_store, load_config=LLMConfig.from_env, review_repository=investigations):
        self.worker = worker
        self.rows = rows
        self.store = store
        self.load_config = load_config
        self.reviews = review_repository
        self.loop = None
        self.active = {}
        self.live = {}
        self.live_lock = threading.Lock()
        self.review_progress = {}

    def snapshot(self, owner, request_id):
        with self.live_lock:
            live = self.live.get((owner, request_id))
            return live.snapshot() if live else {"steps": [], "text": ""}

    def review_steps(self, owner, request_id):
        with self.live_lock:
            return list(self.review_progress.get((owner, request_id), []))

    def start(self):
        if self.loop is None:
            try:
                if self.load_config().enabled:
                    semantic_memory.warm()
            except AgentError:
                log.warning("traffic_embedding_warmup_skipped")
            self.loop = asyncio.create_task(self._dispatch())

    async def close(self):
        if self.loop is not None:
            self.loop.cancel()
            await asyncio.gather(self.loop, return_exceptions=True)
            self.loop = None

    async def _dispatch(self):
        while True:
            try:
                await asyncio.to_thread(self.tick)
            except Exception as exc:
                log.warning("chat_dispatch_failed type=%s", type(exc).__name__)
            await asyncio.sleep(1)

    @staticmethod
    def _view(turn, stage, error):
        return ChatJobView(requestId=turn.requestId,
                           status={"pending": "running", "completed": "completed", "error": "failed"}[turn.status],
                           stage=stage, result=turn.result, error=error)

    def submit(self, owner, body, timeout):
        if self.rows.existing(owner, body) is None:
            attachments = [self.store.resolve(owner, ident)[0].dict() for ident in body.attachmentIds]
            if body.investigationEventId and (not attachments or attachments[0]["kind"] != "video"):
                raise AgentError("investigation_video_required", "该事件没有可用于后台复核的录像。", 422)
            self.rows.reserve(owner, body, timeout, attachments)
        return self.get(owner, body.clientRequestId)

    def get(self, owner, request_id):
        return self._view(*self.rows.get(owner, request_id))

    def tick(self):
        self.active = {row_id: pair for row_id, pair in self.active.items() if not pair[1].done()}
        self.rows.renew([token for token, _ in self.active.values()])
        candidates, waiting = self.rows.ready()
        reviews = {}
        for row_id, owner, review_id, request_id in waiting:
            try:
                current = self.reviews.get(owner, review_id)
                if current.status in ACTIVE:
                    key = (owner, request_id)
                    stages = self.review_steps(*key)
                    if not stages or stages[-1] != current.stage:
                        stages.append(current.stage)
                    reviews[key] = stages[-16:]
                    continue
                result = current.result
                if result is not None:
                    result = result.copy(update={"investigationRunId": current.id, "citedFrames": current.citedFrames})
                self.rows.finish(row_id, result=result, error=(
                    current.error or {"code": "investigation_incomplete", "message": "事件复核没有生成结果。"}
                ) if result is None else None)
            except AgentError as exc:
                self.rows.finish(row_id, error={"code": exc.code, "message": exc.message})
            except SQLAlchemyError:
                log.warning("chat_review_lookup_failed turn=%s", row_id)
        with self.live_lock:
            self.review_progress = reviews
        for row_id, owner in candidates:
            if len(self.active) >= self.worker.MAX_CONCURRENT:
                break
            if row_id in self.active:
                continue
            try:
                # Claim inside the admitted worker so a full model pool does not
                # consume a durable attempt or hold a lease for an idle worker.
                token = uuid4().hex
                future = self.worker.submit(owner, lambda rid=row_id, tid=token: self._execute(rid, tid))
                self.active[row_id] = (token, future)
            except AgentError as exc:
                if exc.code not in {"busy", "rate_limited", "unavailable"}:
                    log.warning("chat_admission_failed turn=%s code=%s", row_id, exc.code)

    def _execute(self, row_id, token):
        try:
            attempt = self.rows.claim(row_id, token)
        except SQLAlchemyError:
            log.warning("chat_claim_failed turn=%s", row_id)
            return
        if attempt is None:
            return
        started = time.monotonic()
        error = result = review_id = None
        live = LiveTurn()
        key = (attempt.owner, attempt.body.clientRequestId)
        with self.live_lock:
            self.live[key] = live
        try:
            config = self.load_config()
            config.require_enabled()
            with self.rows.sessions() as db:
                owner = db.query(User).filter_by(id=attempt.owner, is_active=True).first()
                if owner is None or owner.role not in config.allowed_roles:
                    raise AgentError("permission_denied", "问答账号的权限已变更。", 403)
            body = attempt.body
            body._live = live
            live.step("preparing")
            if body.investigationEventId:
                run = enqueue_investigation(attempt.owner, InvestigationRequest(
                    clientRequestId=body.clientRequestId, eventId=body.investigationEventId, question=body.message,
                ), config, store=self.store, repository=self.reviews)
                review_id = run.id
            else:
                if body._memory and body._memory.summary and not body.attachmentIds:
                    live.step("retrieving")
                    semantic_memory.retrieve(self.rows.sessions, attempt.owner, body.conversationId, body._memory)
                remaining = (attempt.deadline - self.rows.clock()).total_seconds()
                if remaining <= 0:
                    raise AgentError("chat_deadline", "问答已达到处理时限。", 504)
                context = ToolContext(attempt.owner, traffic_permissions(owner.role), body.clientRequestId,
                                      browser_frames=tuple(body.diagnosticBrowserFrames))
                agent = TrafficAgent(LLMClient(config), build_traffic_registry(), media_store=self.store)

                def checkpoint(stage, partial=None):
                    live.step(stage)
                    self.rows.checkpoint(attempt, stage, partial)

                result = agent.chat(body, context, deadline=time.monotonic() + remaining, progress=checkpoint)
        except AgentError as exc:
            error = {"code": exc.code, "message": exc.message}
        except SQLAlchemyError:
            log.warning("chat_storage_error turn=%s", row_id)
            # A database outage leaves the lease to expire instead of losing the accepted request.
            return
        except Exception:
            error = {"code": "internal_error", "message": "Traffic 问答处理失败，请稍后重试。"}
        finally:
            with self.live_lock:
                if self.live.get(key) is live:
                    del self.live[key]
        try:
            self.rows.finish(row_id, token=attempt.token, result=result, error=error, investigation=review_id)
        except SQLAlchemyError:
            log.warning("chat_commit_error turn=%s", row_id)
        log.info("chat_turn turn=%s request_id=%s outcome=%s duration_ms=%s", row_id, attempt.body.clientRequestId,
                 error["code"] if error else "ok", int((time.monotonic() - started) * 1000))


conversation_repository = ConversationRepository()
chat_jobs = ChatJobs(runtime, conversation_repository)
