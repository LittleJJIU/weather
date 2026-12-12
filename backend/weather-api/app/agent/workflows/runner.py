"""Dispatch W1 through the same bounded runtime as interactive Traffic chat."""
import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from starlette.concurrency import run_in_threadpool

from app.agent.conversation_context import bound_review_task
from app.agent.media import media_store
from app.agent.runtime import runtime
from app.llm.config import LLMConfig
from app.llm.errors import AgentError
from app.models.models import User
from .investigation import bind_evidence, enabled, investigate, policy
from .repository import repository


log = logging.getLogger("traffic.agent.investigation")
EVIDENCE_ERRORS = {"attachment_not_found", "evidence_unavailable", "evidence_changed", "unsafe_evidence",
                   "video_required", "no_frames", "invalid_attachment"}


class InvestigationRunner:
    def __init__(self, runs=repository, agent_runtime=runtime, store=media_store,
                 load_config=LLMConfig.from_env, execute=investigate):
        self.runs = runs
        self.runtime = agent_runtime
        self.store = store
        self.load_config = load_config
        self.execute = execute
        self.loop = None
        self.active = {}

    def start(self):
        if enabled() and self.loop is None:
            self.loop = asyncio.create_task(self._dispatch())

    async def close(self):
        if self.loop is None:
            return
        self.loop.cancel()
        await asyncio.gather(self.loop, return_exceptions=True)
        self.loop = None
        tasks = [task for _, task in self.active.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.active.clear()

    async def _dispatch(self):
        while True:
            self.active = {run_id: entry for run_id, entry in self.active.items() if not entry[1].done()}
            try:
                candidates = await run_in_threadpool(self.runs.ready, [attempt for attempt, _ in self.active.values()])
                for run_id, owner_id in candidates:
                    if len(self.active) >= self.runtime.MAX_CONCURRENT:
                        break
                    if run_id not in self.active:
                        attempt = uuid4().hex
                        task = asyncio.create_task(self._run(owner_id, run_id, attempt))
                        self.active[run_id] = (attempt, task)
            except Exception as exc:
                log.warning("investigation_dispatch_error type=%s", type(exc).__name__)
                await asyncio.sleep(5)
                continue
            await asyncio.sleep(2)

    async def _run(self, owner_id, run_id, attempt):
        try:
            await self.runtime.run(owner_id, lambda: self._execute(run_id, attempt))
        except AgentError as exc:
            # Admission errors leave the row pending. Interactive model calls
            # and another run for this owner retain their current slot.
            if exc.code not in {"busy", "rate_limited", "unavailable"}:
                log.warning("investigation_runtime_error run_id=%s code=%s", run_id, exc.code)
        except Exception as exc:
            log.warning("investigation_worker_error run_id=%s type=%s", run_id, type(exc).__name__)

    def _execute(self, run_id, attempt):
        run = self.runs.claim(run_id, attempt)
        if run is None:
            return
        started = time.monotonic()

        def checkpoint(stage):
            self.runs.checkpoint(run_id, attempt, stage)

        try:
            config = self.load_config()
            config.require_enabled()
            with self.runs.sessions() as db:
                owner = db.query(User).filter_by(id=run.owner_id).first()
                if owner is None or not owner.is_active or owner.role not in config.allowed_roles:
                    raise AgentError("permission_denied", "复核账号的权限已变更。", 403)
            if run.policy != policy(config):
                raise AgentError("policy_changed", "模型或采样配置已变化，请重新提交复核。", 409)
            expires_at = run.started_at.replace(tzinfo=timezone.utc) + timedelta(seconds=config.review_timeout_seconds)
            remaining = (expires_at - datetime.now(timezone.utc)).total_seconds()
            if remaining <= 0:
                raise AgentError("timeout", "复核已达到执行时限，请重新复核。", 504)
            deadline = time.monotonic() + remaining
            source = bind_evidence(self.store, run.owner_id, run.event_id, deadline)
            if source.digest != run.evidence_digest:
                raise AgentError("evidence_changed", "录像、原目标或规则已变化，请重新提交复核。", 409)
            checkpoint("preparing")
            fields = bound_review_task(self.runs.sessions, run.owner_id, run.request_id, run.event_id)
            options = {"task_context": fields} if fields else {}
            result = self.execute(run, source, config, self.store, started, deadline, checkpoint, **options)
        except AgentError as exc:
            status = "needs_evidence" if exc.code in EVIDENCE_ERRORS else "failed"
            result = {"status": status, "error": {"code": exc.code, "message": exc.message}}
        except Exception as exc:
            log.warning("investigation_failed run_id=%s type=%s", run_id, type(exc).__name__)
            result = {"status": "failed", "error": {"code": "internal_error", "message": "事件复核失败，请重新复核。"}}
        self.runs.finish(run_id, attempt, result)


runner = InvestigationRunner()
