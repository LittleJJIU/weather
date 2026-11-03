"""Bounded model execution and optional driver telemetry, without new packages."""
import asyncio
import atexit
import heapq
import itertools
import logging
import subprocess
import sys
import threading
import time
from concurrent.futures import Future


class InferenceBusy(RuntimeError):
    pass


class InferenceAccessFilter(logging.Filter):
    """Quiet successful frame calls while retaining HTTP errors and other access."""
    def filter(self, record):
        args = record.args
        if isinstance(args, tuple) and len(args) >= 5:
            path, status = str(args[2]).split("?", 1)[0], args[4]
            if isinstance(status, int) and 200 <= status < 400:
                return not (path in {"/detect", "/detect/upload", "/detect/base64", "/detect/annotated", "/detect/visualize"}
                            or path.startswith("/v1/infer/"))
        return True


class InferenceExecutor:
    def __init__(self, max_pending=4):
        self.max_pending = max_pending
        self.condition = threading.Condition(threading.RLock())
        self.queue = []
        self.sequence = itertools.count()
        self.thread = None
        self.closed = False
        self.pending = 0
        self.normal_pending = 0

    def submit(self, operation, *args, _priority=1, **kwargs):
        with self.condition:
            # Leave one slot for live cameras in the default four-slot queue.
            normal_limit = self.max_pending - 1 if self.max_pending >= 3 else self.max_pending
            if self.closed or self.pending >= self.max_pending or (_priority > 0 and self.normal_pending >= normal_limit):
                raise InferenceBusy("推理队列已满，请稍后重试")
            future = Future()
            self.pending += 1
            if _priority > 0:
                self.normal_pending += 1
            future.add_done_callback(lambda finished: self._release(_priority))
            heapq.heappush(self.queue, (_priority, next(self.sequence), future, operation, args, kwargs))
            if self.thread is None:
                self.thread = threading.Thread(target=self._run, name="yolo-executor", daemon=True)
                self.thread.start()
            self.condition.notify_all()
            return future

    def _release(self, priority):
        with self.condition:
            self.pending -= 1
            if priority > 0:
                self.normal_pending -= 1

    def _run(self):
        realtime_streak = 0
        while True:
            with self.condition:
                while not self.queue and not self.closed:
                    self.condition.wait()
                if self.closed and not self.queue:
                    return
                # A waiting normal job is served after at most eight live jobs.
                if realtime_streak >= 8 and any(item[0] > 0 for item in self.queue):
                    index = min((i for i, item in enumerate(self.queue) if item[0] > 0), key=lambda i: self.queue[i][1])
                    job = self.queue.pop(index)
                    heapq.heapify(self.queue)
                else:
                    job = heapq.heappop(self.queue)
            priority, _, future, operation, args, kwargs = job
            realtime_streak = realtime_streak + 1 if priority == 0 else 0
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(operation(*args, **kwargs))
            except BaseException as exc:
                future.set_exception(exc)

    async def run(self, operation, *args, **kwargs):
        # Keep admission occupied until real execution finishes after disconnects.
        future = asyncio.wrap_future(self.submit(operation, *args, **kwargs))
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            # Retrieve a late exception without emitting raw worker failures.
            future.add_done_callback(lambda finished: finished.exception() if not finished.cancelled() else None)
            raise

    def close(self):
        with self.condition:
            self.closed = True
            for job in self.queue:
                job[2].cancel()
            self.queue.clear()
            self.condition.notify_all()


class GpuResources:
    """A cached best-effort driver query on the actual inference host."""
    def __init__(self):
        self.lock = threading.Lock()
        self.next_check = 0.
        self.value = {"available": False, "gpus": []}

    def snapshot(self):
        with self.lock:
            if time.monotonic() >= self.next_check:
                self.next_check = time.monotonic() + 10
                threading.Thread(target=self._refresh, name="gpu-telemetry", daemon=True).start()
            return self.value

    def _refresh(self):
        try:
            completed = subprocess.run(
                ["nvidia-smi", "--query-gpu=index,memory.total,memory.used,memory.free,utilization.gpu",
                 "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=2,
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            gpus = []
            if completed.returncode == 0:
                for line in completed.stdout.splitlines():
                    fields = [item.strip() for item in line.split(",")]
                    if len(fields) == 5:
                        try:
                            index, total, used, free, utilization = map(float, fields)
                            gpus.append({"index": int(index), "total_mb": total, "used_mb": used,
                                         "free_mb": free, "utilization_percent": utilization})
                        except ValueError:
                            continue
            value = {"available": bool(gpus), "gpus": gpus, "sampled_at": time.time()}
        except (OSError, subprocess.SubprocessError):
            value = {"available": False, "gpus": [], "sampled_at": time.time()}
        with self.lock:
            self.value = value


inference_executor = InferenceExecutor()
gpu_resources = GpuResources()
atexit.register(inference_executor.close)
