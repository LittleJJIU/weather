"""Dedicated bounded workers keep model I/O away from video and ASGI loops."""
import asyncio
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor

from app.llm.errors import AgentError


class AgentRuntime:
    MAX_CONCURRENT = 2
    REQUESTS_PER_MINUTE = 10

    def __init__(self):
        # Threads are started only on the first chat request.
        self.executor = ThreadPoolExecutor(max_workers=self.MAX_CONCURRENT, thread_name_prefix="traffic-agent")
        self.lock = threading.Lock()
        self.active = set()
        self.recent = {}

    def submit(self, user_id, operation):
        now = time.monotonic()
        with self.lock:
            self.recent = {key: dates for key, dates in self.recent.items() if dates and dates[-1] > now - 60}
            if user_id in self.active or len(self.active) >= self.MAX_CONCURRENT:
                raise AgentError("busy", "已有请求正在处理，请等待完成后再发送。", 429)
            if user_id not in self.recent and len(self.recent) >= 1024:
                raise AgentError("rate_limited", "请求过于频繁，请稍后重试。", 429)
            dates = self.recent.setdefault(user_id, deque())
            while dates and dates[0] <= now - 60:
                dates.popleft()
            if len(dates) >= self.REQUESTS_PER_MINUTE:
                raise AgentError("rate_limited", "请求过于频繁，请稍后重试。", 429)
            self.active.add(user_id)
            dates.append(now)

        def work():
            try:
                return operation()
            finally:
                with self.lock:
                    self.active.discard(user_id)

        try:
            return self.executor.submit(work)
        except RuntimeError:
            with self.lock:
                self.active.discard(user_id)
            raise AgentError("unavailable", "智能体服务暂时不可用。", 503) from None

    async def run(self, user_id, operation):
        future = self.submit(user_id, operation)
        # Client cancellation must not free admission while blocking I/O is
        # still running, nor enqueue unbounded background requests.
        return await asyncio.shield(asyncio.wrap_future(future))


runtime = AgentRuntime()
