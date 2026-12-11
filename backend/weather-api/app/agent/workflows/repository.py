"""Weather SQL is the authority for W1 submission, ownership, and execution."""
from datetime import datetime, timedelta, timezone
from threading import Lock
from uuid import uuid4

from sqlalchemy import and_, func, or_
from sqlalchemy.exc import IntegrityError

from app.core.database import SessionLocal
from app.llm.errors import AgentError
from app.models.traffic_agent import TrafficInvestigationRun as Run
from .contracts import InvestigationRunResponse


ACTIVE = ("queued", "running", "cancel_requested")
LEASE = timedelta(seconds=30)
MAX_ATTEMPTS = 2
MAX_WAIT = timedelta(minutes=30)
MAX_PENDING = 12


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _expired(now):
    return and_(Run.status == "running", Run.lease_until <= now)


def _snapshot(run, *, detail=True):
    saved = run.result or {}
    return InvestigationRunResponse(
        id=run.id, eventId=run.event_id, question=run.question, event=run.event,
        status=run.status, stage=run.stage, error=run.error,
        createdAt=run.created_at.replace(tzinfo=timezone.utc),
        updatedAt=run.updated_at.replace(tzinfo=timezone.utc),
        result=saved.get("review") if detail else None, verdict=saved.get("verdict"),
        citedFrames=saved.get("citedFrames", []) if detail else [],
    )


class InvestigationRepository:
    def __init__(self, sessions=SessionLocal):
        self.sessions = sessions
        self.submitting = Lock()

    @staticmethod
    def _existing(db, owner_id, request):
        row = db.query(Run).filter_by(owner_id=owner_id, request_id=request.clientRequestId).first()
        if row and (row.request_id != request.clientRequestId or row.event_id != request.eventId
                    or row.question != request.question):
            raise AgentError("request_conflict", "该请求编号已用于其他复核内容。", 409)
        return row

    def existing(self, owner_id, request):
        with self.sessions() as db:
            row = self._existing(db, owner_id, request)
            return _snapshot(row) if row else None

    def enqueue(self, owner_id, request, source, policy):
        # Weather has one API process. Serialize the capacity check locally;
        # SQL still enforces request uniqueness and fences worker attempts.
        with self.submitting, self.sessions() as db:
            existing = self._existing(db, owner_id, request)
            if existing:
                return _snapshot(existing)
            pending = db.query(Run.id).filter(Run.status.in_(ACTIVE))
            if pending.count() >= MAX_PENDING or pending.filter(Run.owner_id == owner_id).count() >= 2:
                raise AgentError("queue_full", "事件复核队列已满，请等待现有任务完成。", 429)
            now = _now()
            run = Run(id=uuid4().hex, owner_id=owner_id, request_id=request.clientRequestId,
                      event_id=request.eventId, question=request.question, event=source.event.dict(),
                      evidence_digest=source.digest, video_digest=source.video_digest, policy=policy,
                      status="queued", stage="queued", created_at=now, updated_at=now)
            db.add(run)
            try:
                db.commit()
            except IntegrityError:
                db.rollback()
                existing = self._existing(db, owner_id, request)
                if existing:
                    return _snapshot(existing)
                raise
            return _snapshot(run)

    @staticmethod
    def _owned(db, owner_id, run_id):
        row = db.query(Run).filter_by(id=run_id, owner_id=owner_id).first()
        if row is None:
            raise AgentError("investigation_not_found", "复核不存在或无权访问。", 404)
        return row

    def get(self, owner_id, run_id):
        with self.sessions() as db:
            return _snapshot(self._owned(db, owner_id, run_id))

    def list(self, owner_id, offset, limit):
        with self.sessions() as db:
            runs = db.query(Run).filter_by(owner_id=owner_id).order_by(Run.created_at.desc(), Run.id.desc())
            return [_snapshot(run, detail=False) for run in runs.offset(offset).limit(limit)]

    def evidence_reference(self, owner_id, run_id):
        with self.sessions() as db:
            row = self._owned(db, owner_id, run_id)
            return row.event_id, row.video_digest

    def cancel(self, owner_id, run_id):
        with self.sessions() as db:
            query = db.query(Run).filter_by(id=run_id, owner_id=owner_id)
            now = _now()
            query.filter_by(status="queued").update(
                {"status": "cancelled", "stage": "finished", "updated_at": now}, synchronize_session=False)
            query.filter_by(status="running").update(
                {"status": "cancel_requested", "updated_at": now}, synchronize_session=False)
            db.commit()
            return _snapshot(self._owned(db, owner_id, run_id))

    def ready(self, live_attempts):
        now = _now()
        with self.sessions() as db:
            if live_attempts:
                db.query(Run).filter(Run.attempt_id.in_(live_attempts), Run.status.in_(("running", "cancel_requested")),
                                     Run.lease_until > now).update({"lease_until": now + LEASE}, synchronize_session=False)
            db.query(Run).filter(Run.status == "cancel_requested", Run.lease_until <= now).update(
                {"status": "cancelled", "stage": "finished", "attempt_id": None, "lease_until": None,
                 "updated_at": now}, synchronize_session=False)
            expired = or_(and_(Run.status == "queued", Run.created_at <= now - MAX_WAIT),
                          and_(_expired(now), Run.attempts >= MAX_ATTEMPTS))
            db.query(Run).filter(expired).update(
                {"status": "failed", "stage": "finished", "attempt_id": None, "lease_until": None,
                 "error": {"code": "interrupted", "message": "复核等待过久或服务曾中断，请重新复核。"},
                 "updated_at": now}, synchronize_session=False)
            db.commit()
            return db.query(Run.id, Run.owner_id).filter(or_(Run.status == "queued", _expired(now))).order_by(
                Run.created_at, Run.id).limit(MAX_PENDING).all()

    def claim(self, run_id, attempt_id):
        now = _now()
        with self.sessions() as db:
            updated = db.query(Run).filter(Run.id == run_id, Run.attempts < MAX_ATTEMPTS,
                                          or_(Run.status == "queued", _expired(now))).update(
                {"status": "running", "stage": "preparing", "attempt_id": attempt_id,
                 "attempts": Run.attempts + 1, "lease_until": now + LEASE,
                 "started_at": func.coalesce(Run.started_at, now), "updated_at": now},
                synchronize_session=False)
            db.commit()
            if not updated:
                return None
            row = db.query(Run).filter_by(id=run_id, attempt_id=attempt_id).one_or_none()
            if row:
                db.expunge(row)
            return row

    @staticmethod
    def _attempt(db, run_id, attempt_id, now):
        return db.query(Run).filter(Run.id == run_id, Run.attempt_id == attempt_id, Run.lease_until > now)

    def checkpoint(self, run_id, attempt_id, stage):
        now = _now()
        with self.sessions() as db:
            updated = self._attempt(db, run_id, attempt_id, now).filter_by(status="running").update(
                {"stage": stage, "updated_at": now}, synchronize_session=False)
            db.commit()
        if not updated:
            raise AgentError("investigation_interrupted", "复核已取消或执行权已失效。", 409)

    def finish(self, run_id, attempt_id, values):
        now = _now()
        with self.sessions() as db:
            query = self._attempt(db, run_id, attempt_id, now)
            terminal = {"updated_at": now, "stage": "finished", "attempt_id": None, "lease_until": None}
            query.filter_by(status="running").update({**values, **terminal}, synchronize_session=False)
            query.filter_by(status="cancel_requested").update(
                {**terminal, "status": "cancelled"}, synchronize_session=False)
            db.commit()


repository = InvestigationRepository()
