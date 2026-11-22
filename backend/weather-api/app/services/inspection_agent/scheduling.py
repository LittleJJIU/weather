"""Bounded process-wide orchestration workers, with no unbounded task queue."""
import threading
from concurrent.futures import ThreadPoolExecutor, TimeoutError
from functools import lru_cache

from .request_control import RequestLimitError, request_scope


class OrchestrationScheduler:
    def __init__(self):
        self._pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix='inspection-orchestration')
        self._slots = threading.BoundedSemaphore(2)

    def submit(self, control, function):
        control.check()
        if not self._slots.acquire(timeout=control.remaining()):
            raise RequestLimitError('orchestration_timeout')

        def work():
            with request_scope(control):
                control.check()
                return function()
        try:
            future = self._pool.submit(work)
        except Exception:
            self._slots.release()
            raise
        future.add_done_callback(lambda _: self._slots.release())
        return future

    @staticmethod
    def result(future, control):
        try:
            result = future.result(timeout=control.remaining())
        except TimeoutError:
            future.cancel()
            raise RequestLimitError('orchestration_timeout') from None
        control.check()
        return result


@lru_cache(maxsize=1)
def get_scheduler():
    return OrchestrationScheduler()
