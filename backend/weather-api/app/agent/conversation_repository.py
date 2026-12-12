"""Traffic conversation storage and fenced, time-bounded execution attempts."""
import hashlib
import json
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4

from sqlalchemy import and_, or_
from sqlalchemy.exc import IntegrityError, SQLAlchemyError

from app.core.database import SessionLocal
from app.llm.errors import AgentError
from app.models.traffic_agent import TrafficMemoryVector
from app.models.traffic_agent import TrafficChatTurn as Turn, TrafficContextSummary as Summary, TrafficConversation as Conversation
from .conversation_context import build_chat_context, recall_history, serialize_result, turn_task, verified_snapshot
from .conversation_contracts import ConversationDetail, ConversationSummary, SavedTurn
from .memory.task import RECORD_VERSION, legacy_state, saved_record
from .schemas import ChatRequest

PENDING = ("queued", "running", "waiting")
LEASE = timedelta(seconds=20)
MAX_ATTEMPTS = 2
MAX_PENDING = 24


def utcnow():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _epoch(value):
    return int(value.replace(tzinfo=timezone.utc).timestamp() * 1000)


def _from_epoch(value):
    return datetime.fromtimestamp(value / 1000, timezone.utc).replace(tzinfo=None)


def _summary(row):
    return ConversationSummary(id=row.id, title=row.title, createdAt=_epoch(row.created_at),
                               updatedAt=_epoch(row.updated_at))


def _turn(row):
    return SavedTurn(id=row.message_id, role=row.role, content=row.content, source=row.origin,
                     status="pending" if row.status in PENDING else "completed" if row.status == "completed" else "error",
                     createdAt=_epoch(row.created_at), updatedAt=_epoch(row.updated_at), requestId=row.request_id,
                     attachments=row.attachments or [],
                     investigationRunId=row.investigation_id, result=row.result, error=(row.error or {}).get("message"))


@dataclass(frozen=True)
class Attempt:
    id: int
    owner: int
    token: str
    body: ChatRequest
    deadline: datetime


class ConversationRepository:
    def __init__(self, sessions=SessionLocal, clock=utcnow):
        self.sessions = sessions
        self.clock = clock
        # Weather has one scheduler process. SQL still guards ownership, claims,
        # the conversation's active turn, and duplicate request IDs.
        self.admission = Lock()

    @staticmethod
    def _conversation(db, owner, ident, *, lock=False):
        query = db.query(Conversation).filter_by(id=ident, owner_id=owner, deleted_at=None)
        if lock:
            query = query.with_for_update()
        return query.one_or_none()

    @classmethod
    def _owned(cls, db, owner, ident, *, lock=False):
        row = cls._conversation(db, owner, ident, lock=lock)
        if row is None:
            raise AgentError("conversation_not_found", "会话不存在或无权访问。", 404)
        return row

    @staticmethod
    def _lookup(db, owner, request_id):
        return db.query(Turn).filter_by(owner_id=owner, request_id=request_id).one_or_none()

    @staticmethod
    def _fingerprint(body):
        # The context is rebuilt from committed messages. Browser observations are
        # captured on the first submission, so reconnects can reuse the same ID.
        data = body.dict(include={"conversationId", "messageId", "message", "attachmentIds", "investigationEventId"})
        if body.reasoningMode != "auto":
            data["reasoningMode"] = body.reasoningMode
        return hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()

    def _check_existing(self, db, owner, body, fingerprint):
        row = self._lookup(db, owner, body.clientRequestId)
        if row is not None:
            self._owned(db, owner, row.conversation_id)
            if row.fingerprint != fingerprint:
                raise AgentError("request_conflict", "该请求编号已用于另一条消息。", 409)
        return row

    def existing(self, owner, body):
        with self.sessions() as db:
            row = self._check_existing(db, owner, body, self._fingerprint(body))
            return _turn(row) if row is not None else None

    def reserve(self, owner, body, timeout, attachments):
        fingerprint = self._fingerprint(body)
        with self.admission, self.sessions() as db:
            row = self._check_existing(db, owner, body, fingerprint)
            if row is not None:
                return _turn(row)
            if db.query(Turn.id).filter(Turn.status.in_(PENDING)).count() >= MAX_PENDING:
                raise AgentError("queue_full", "Traffic 问答队列已满，请稍后重试。", 429)
            now = self.clock()
            ident = body.conversationId or uuid4().hex
            conversation = self._conversation(db, owner, ident)
            if conversation is None:
                if db.query(Conversation.id).filter_by(id=ident).first() is not None:
                    raise AgentError("conversation_not_found", "会话不存在或无权访问。", 404)
                conversation = Conversation(id=ident, owner_id=owner,
                                            title=body.conversationTitle or " ".join(body.message.split())[:28],
                                            created_at=now, updated_at=now)
                db.add(conversation)
                conversation.active_request = body.clientRequestId
                try:
                    db.flush()
                except IntegrityError:
                    db.rollback()
                    existing = self._check_existing(db, owner, body, fingerprint)
                    if existing is not None:
                        return _turn(existing)
                    raise AgentError("conversation_conflict", "会话已更新，请刷新后重试。", 409) from None
            else:
                changed = db.query(Conversation).filter_by(id=ident, owner_id=owner, active_request=None,
                                                           deleted_at=None).update({
                    "active_request": body.clientRequestId, "updated_at": now,
                }, synchronize_session=False)
                if not changed:
                    raise AgentError("conversation_busy", "该会话已有一条消息正在处理。", 409)
            message_id = body.messageId or body.clientRequestId
            older = db.query(Turn).filter_by(conversation_id=ident, message_id=message_id).filter(
                Turn.status != "superseded"
            ).first()
            if older is not None:
                if older.status != "failed" or older.origin != "traffic" or older.content != body.message:
                    raise AgentError("message_conflict", "该消息已保存，请使用新的消息编号。", 409)
                older.status = "superseded"
            payload = body.dict(exclude={"history", "situationScopes", "diagnosticDevices"})
            payload["conversationId"] = ident
            row = Turn(conversation_id=ident, owner_id=owner, request_id=body.clientRequestId,
                       message_id=message_id, content=body.message, fingerprint=fingerprint, payload=payload,
                       attachments=attachments, status="queued", stage="queued", deadline_at=now + timedelta(seconds=timeout),
                       created_at=now, updated_at=now)
            db.add(row)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = self._check_existing(db, owner, body, fingerprint)
                if existing is not None:
                    return _turn(existing)
                raise AgentError("conversation_conflict", "会话已更新，请刷新后重试。", 409) from None
            return _turn(row)

    def get(self, owner, request_id):
        with self.sessions() as db:
            row = self._lookup(db, owner, request_id)
            if row is None:
                raise AgentError("chat_request_not_found", "问答任务不存在或无权访问。", 404)
            self._owned(db, owner, row.conversation_id)
            return _turn(row), row.stage, row.error

    def list(self, owner, offset, limit):
        with self.sessions() as db:
            rows = db.query(Conversation).filter_by(owner_id=owner, deleted_at=None).order_by(
                Conversation.updated_at.desc(), Conversation.id.desc()).offset(offset).limit(limit).all()
            return [_summary(row) for row in rows]

    def detail(self, owner, ident, before, limit):
        with self.sessions() as db:
            conversation = self._owned(db, owner, ident)
            query = db.query(Turn).filter_by(conversation_id=ident, owner_id=owner).filter(Turn.status != "superseded")
            if before is not None:
                query = query.filter(Turn.id < before)
            rows = query.order_by(Turn.id.desc()).limit(limit + 1).all()
            page = rows[:limit]
            return ConversationDetail(**_summary(conversation).dict(), turns=[_turn(row) for row in reversed(page)],
                                      nextBefore=page[-1].id if len(rows) > limit else None)

    def memory(self, owner, ident):
        with self.sessions() as db:
            self._owned(db, owner, ident)
            last = db.query(Turn).filter_by(conversation_id=ident, owner_id=owner, status="completed").order_by(
                Turn.id.desc()).first()
            summary = db.query(Summary).filter_by(conversation_id=ident, owner_id=owner).one_or_none()
            record = saved_record(last.result) if last else None
            committed = db.query(Turn).filter_by(conversation_id=ident, owner_id=owner, status="completed")
            return {"activeTask": turn_task(last), "summary": verified_snapshot(committed, summary.snapshot) if summary else None,
                    "latestContext": record.get("context") if record else None}

    def memory_source(self, owner, ident, message_id):
        with self.sessions() as db:
            self._owned(db, owner, ident)
            row = db.query(Turn).filter_by(conversation_id=ident, owner_id=owner, message_id=message_id,
                                           status="completed").one_or_none()
            if row is None:
                raise AgentError("memory_source_not_found", "资料来源不存在或无权访问。", 404)
            record = saved_record(row.result) or {}
            return {"turn": _turn(row), "receipts": record.get("receipts", []), "context": record.get("context")}

    def _restore_task(self, owner, ident, before, message_id):
        try:
            with self.sessions() as db:
                self._owned(db, owner, ident)
                row = db.query(Turn).filter_by(owner_id=owner, conversation_id=ident, message_id=message_id,
                                               status="completed").filter(Turn.id < before).one_or_none()
                return turn_task(row) if row and saved_record(row.result) else None
        except SQLAlchemyError:
            raise AgentError("memory_unavailable", "历史任务暂时无法读取。", 503) from None

    def _recall(self, owner, ident, before, query, keywords=()):
        try:
            with self.sessions() as db:
                self._owned(db, owner, ident)
                return recall_history(db, owner, ident, before, query, keywords)
        except SQLAlchemyError:
            raise AgentError("memory_unavailable", "历史资料暂时不可查询，已保留当前会话和原始记录。", 503) from None

    def rename(self, owner, ident, title):
        with self.sessions() as db:
            row = self._owned(db, owner, ident, lock=True)
            row.title, row.updated_at = title, self.clock()
            db.commit()
            return _summary(row)

    def delete(self, owner, ident):
        with self.admission, self.sessions() as db:
            row = self._conversation(db, owner, ident, lock=True)
            now = self.clock()
            if row is None:
                previous = db.query(Conversation).filter_by(id=ident).one_or_none()
                if previous is not None:
                    if previous.owner_id != owner:
                        raise AgentError("conversation_not_found", "会话不存在或无权访问。", 404)
                # A new turn's POST may still be arriving. Reserve the deleted
                # identifier so a late request cannot recreate the conversation.
                else:
                    db.add(Conversation(id=ident, owner_id=owner, title="", created_at=now, updated_at=now, deleted_at=now))
            else:
                row.deleted_at, row.active_request, row.title = now, None, ""
            db.commit()
        with self.sessions() as db:
            db.query(Turn).filter_by(owner_id=owner, conversation_id=ident).update({
                "status": "failed", "stage": "finished", "attempt_id": None, "lease_until": None,
                "partial": None, "content": "", "payload": None, "attachments": None, "result": None, "error": None,
            }, synchronize_session=False)
            db.query(Summary).filter_by(owner_id=owner, conversation_id=ident).delete(synchronize_session=False)
            db.query(TrafficMemoryVector).filter_by(owner_id=owner, conversation_id=ident).delete(synchronize_session=False)
            db.commit()

    def import_history(self, owner, body):
        with self.admission, self.sessions() as db:
            existing = self._conversation(db, owner, body.id)
            if existing is not None:
                return _summary(existing)
            if db.query(Conversation.id).filter_by(id=body.id).first() is not None:
                raise AgentError("conversation_conflict", "该会话编号无法导入。", 409)
            now = self.clock()
            conversation = Conversation(id=body.id, owner_id=owner, title=body.title,
                                        created_at=_from_epoch(body.createdAt), updated_at=now)
            db.add(conversation)
            db.flush()
            db.add_all([Turn(conversation_id=body.id, owner_id=owner, message_id=item.id, role=item.role,
                             content=item.content, origin="imported", status="completed", stage="finished",
                             created_at=_from_epoch(item.createdAt), updated_at=now) for item in body.messages])
            db.commit()
            return _summary(conversation)

    @staticmethod
    def _finish(db, row, now, result=None, error=None):
        # A completed row, the assistant answer, and release of its conversation
        # are committed together. Keep the request record for stable idempotency.
        row.status = "completed" if result is not None else "failed"
        row.stage, row.updated_at = "finished", now
        if result is not None and row.investigation_id and not saved_record(result):
            previous = db.query(Turn).filter_by(owner_id=row.owner_id, conversation_id=row.conversation_id, status="completed").filter(
                Turn.id < row.id).order_by(Turn.id.desc()).first()
            prior = turn_task(previous)
            task = legacy_state(result, row.message_id, row.attachments or [])
            if prior.get("event", {}).get("id") == task.get("event", {}).get("id"):
                task = {**prior, **task}
            result = {**result, "_traffic_memory": {"version": RECORD_VERSION, "receipts": [], "task": {
                **task, "revision": prior.get("revision", 0) + 1, "updated_from": row.message_id,
            }}}
        row.result, row.error = result, error
        row.attempt_id = row.lease_until = row.partial = None
        # Raw browser observations and transient tool options are execution input.
        row.payload = None
        db.query(Conversation).filter_by(id=row.conversation_id, owner_id=row.owner_id,
                                         active_request=row.request_id, deleted_at=None).update({
            "active_request": None, "updated_at": now,
        }, synchronize_session=False)

    def ready(self):
        now = self.clock()
        with self.sessions() as db:
            expired_lease = and_(Turn.status == "running", Turn.lease_until <= now)
            expired = db.query(Turn).filter(Turn.status.in_(PENDING), or_(
                Turn.deadline_at <= now, and_(expired_lease, or_(Turn.attempts >= MAX_ATTEMPTS, Turn.partial.isnot(None))),
            )).with_for_update().all()
            for row in expired:
                saved = row.partial
                self._finish(db, row, now, result=saved, error=None if saved else {
                    "code": "chat_deadline", "message": "问答已达到时限或处理曾中断，请重试。",
                })
            db.commit()
            rows = db.query(Turn.id, Turn.owner_id).filter(
                or_(Turn.status == "queued", expired_lease), Turn.deadline_at > now
            ).order_by(Turn.id).limit(MAX_PENDING).all()
            waiting = db.query(Turn.id, Turn.owner_id, Turn.investigation_id, Turn.request_id).filter_by(status="waiting").limit(MAX_PENDING).all()
            return rows, waiting

    def claim(self, row_id, token=None):
        now = self.clock()
        token = token or uuid4().hex
        with self.sessions() as db:
            changed = db.query(Turn).filter(Turn.id == row_id, Turn.deadline_at > now, Turn.attempts < MAX_ATTEMPTS,
                                           or_(Turn.status == "queued", and_(Turn.status == "running", Turn.lease_until <= now))
                                           ).update({"status": "running", "stage": "preparing", "attempt_id": token,
                                                     "attempts": Turn.attempts + 1, "lease_until": now + LEASE},
                                                    synchronize_session=False)
            if not changed:
                return None
            row = db.query(Turn).filter_by(id=row_id, attempt_id=token).one()
            owner, ident = row.owner_id, row.conversation_id
            if self._conversation(db, owner, ident) is None:
                return None
            body = build_chat_context(db, row, lambda query, keywords: self._recall(owner, ident, row_id, query, keywords))
            body._memory.restore = lambda message_id: self._restore_task(owner, ident, row_id, message_id)
            attempt = Attempt(row.id, row.owner_id, token, body, row.deadline_at)
            db.commit()
            return attempt

    def renew(self, active):
        if not active:
            return
        now = self.clock()
        with self.sessions() as db:
            db.query(Turn).filter(Turn.status == "running", Turn.attempt_id.in_(active),
                                  Turn.deadline_at > now, Turn.lease_until > now).update(
                {"lease_until": now + LEASE}, synchronize_session=False
            )
            db.commit()

    def checkpoint(self, attempt, stage, partial=None):
        now = self.clock()
        with self.sessions() as db:
            fields = {"stage": stage, "updated_at": now}
            if partial is not None:
                fields["partial"] = serialize_result(partial)
            changed = db.query(Turn).filter_by(id=attempt.id, status="running", attempt_id=attempt.token).filter(
                Turn.lease_until > now, Turn.deadline_at > now
            ).update(fields, synchronize_session=False)
            db.commit()
            if not changed:
                raise AgentError("execution_interrupted", "问答执行权已失效。", 409)

    def finish(self, row_id, *, token=None, result=None, error=None, investigation=None):
        now = self.clock()
        with self.sessions() as db:
            query = db.query(Turn).filter_by(id=row_id)
            if token is not None:
                query = query.filter_by(status="running", attempt_id=token).filter(Turn.lease_until > now)
            else:
                query = query.filter_by(status="waiting")
            row = query.with_for_update().one_or_none()
            if row is None:
                return
            if now >= row.deadline_at:
                result, error = None, {"code": "chat_deadline", "message": "问答已达到处理时限。"}
                investigation = None
            if investigation is not None:
                row.investigation_id, row.status, row.stage = investigation, "waiting", "reviewing"
                row.attempt_id = row.lease_until = None
            else:
                payload = (serialize_result(result.copy(update={
                    "conversationId": row.conversation_id, "requestId": row.request_id,
                })) if result is not None else row.partial)
                self._finish(db, row, now, result=payload, error=None if payload else error)
            db.commit()
