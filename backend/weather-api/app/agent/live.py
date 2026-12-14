"""Transient answer previews. SQL remains authoritative for completion and recovery."""
import asyncio
import json
import threading
import time

from sqlalchemy.exc import SQLAlchemyError

from app.llm.errors import AgentError
from .presentation import public_preview


class LiveTurn:
    def __init__(self):
        self.lock = threading.Lock()
        self.steps = []
        self.text = ""

    def step(self, stage):
        with self.lock:
            if not self.steps or self.steps[-1] != stage:
                self.steps.append(stage)
            self.text = ""

    def preview(self, text):
        with self.lock:
            self.text = public_preview(text)

    def snapshot(self):
        with self.lock:
            return {"steps": list(self.steps), "text": self.text}


async def live_events(jobs, owner, request_id, job):
    """Stream a transient view until the committed status changes."""
    previous = None
    refresh = time.monotonic() + 1
    heartbeat = time.monotonic() + 5
    while job.status == "running":
        now = time.monotonic()
        if now >= refresh:
            try:
                job = await asyncio.to_thread(jobs.get, owner, request_id)
            except (AgentError, SQLAlchemyError):
                # The conversation may have been deleted during a subscription.
                # Close the preview and let the authenticated status request report it.
                return
            refresh = now + 1
            if job.status != "running":
                break
        view = jobs.snapshot(owner, request_id)
        if job.stage == "reviewing":
            view["steps"] = ["reviewing", *jobs.review_steps(owner, request_id)]
        if view != previous:
            yield "data: " + json.dumps(view, ensure_ascii=False) + "\n\n"
            previous = view
        if now >= heartbeat:
            yield ": keepalive\n\n"
            heartbeat = now + 5
        await asyncio.sleep(.12)
    yield 'data: {"done":true}\n\n'
