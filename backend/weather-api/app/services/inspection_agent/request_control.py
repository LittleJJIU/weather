"""Request-wide model budget/deadline, shared explicitly across worker threads."""
import math
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from .request_timing import RequestTimings, MODEL_STAGE


class RequestLimitError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(code)


@dataclass(frozen=True)
class OrchestrationLimits:
    max_model_calls: int = 7  # Recognition + at most 3 per business agent.
    max_concurrency: int = 2
    timeout_seconds: float = 60

    def __post_init__(self):
        if (type(self.max_model_calls) is not int or not 1 <= self.max_model_calls <= 7
                or type(self.max_concurrency) is not int or not 1 <= self.max_concurrency <= 2
                or type(self.timeout_seconds) not in (int, float)
                or not math.isfinite(self.timeout_seconds) or not 0 < self.timeout_seconds <= 180):
            raise ValueError('invalid orchestration limits')


class RequestControl:
    def __init__(self, limits, cancel_event=None):
        self.limits = limits
        self.cancel_event = cancel_event
        self.deadline = time.monotonic() + limits.timeout_seconds
        self._lock = threading.Lock()
        self._closed = False
        self.model_calls = 0
        self.timing = RequestTimings()

    def remaining(self):
        return max(0, self.deadline - time.monotonic())

    def check(self):
        with self._lock:
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise RequestLimitError('orchestration_cancelled')
            if self._closed or not self.remaining():
                raise RequestLimitError('orchestration_timeout')

    def reserve_model(self):
        with self._lock:
            if self.cancel_event is not None and self.cancel_event.is_set():
                raise RequestLimitError('orchestration_cancelled')
            if self._closed or not self.remaining():
                raise RequestLimitError('orchestration_timeout')
            if self.model_calls >= self.limits.max_model_calls:
                raise RequestLimitError('orchestration_model_limit')
            self.model_calls += 1

    def close(self):
        with self._lock:
            self._closed = True
            self.timing.freeze()


_CONTROL = ContextVar('inspection_request_control', default=None)


@contextmanager
def request_scope(control):
    token = _CONTROL.set(control)
    try:
        yield
    finally:
        _CONTROL.reset(token)


def check_request():
    control = _CONTROL.get()
    if control is not None:
        control.check()


def reserve_model_call():
    control = _CONTROL.get()
    if control is not None:
        control.reserve_model()
        control.timing.model_call(MODEL_STAGE.get())


def bounded_timeout(timeout):
    control = _CONTROL.get()
    if control is None:
        return timeout
    control.check()
    # Transport timeouts plus coordinator wait deadline bound synchronous work.
    remaining = max(0.001, control.remaining())
    return tuple(min(value, remaining) for value in timeout)


@contextmanager
def model_stage(stage):
    token = MODEL_STAGE.set(stage)
    try:
        yield
    finally:
        MODEL_STAGE.reset(token)


def current_timing():
    control = _CONTROL.get()
    return control.timing if control is not None else None


@contextmanager
def timing_phase(field):
    timing = current_timing()
    if timing is None:
        yield
    else:
        with timing.phase(field): yield


def timing_value(field, value):
    timing = current_timing()
    if timing is not None: timing.value(field, value)
