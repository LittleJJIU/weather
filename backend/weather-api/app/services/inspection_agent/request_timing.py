"""Small request-local numeric diagnostics; no content, I/O or scheduling policy."""
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar

MODEL_STAGE = ContextVar('inspection_model_timing_stage', default='unattributed')
STAGES = frozenset({'intent','general_agent','inspection_agent','knowledge_agent','perception_agent',
                    'technical_agent','composer','rag_rewrite','rag_rerank','unattributed'})
DURATIONS = frozenset({'technical_agent_ms','technical_agent_model_ms','intent_ms','general_agent_ms','inspection_agent_ms','knowledge_agent_ms','perception_agent_ms',
    'general_agent_model_ms','inspection_agent_model_ms','knowledge_agent_model_ms','perception_agent_model_ms',
    'rag_total_ms','rag_rewrite_ms','rag_retrieval_ms','rag_rerank_ms','rag_rewrite_model_ms','rag_rerank_model_ms','composer_ms'})
VALUES = frozenset({'composer_remaining_ms','composer_input_chars','rag_rewrite_enabled','rag_rerank_enabled','rag_cached','rag_rewrite_succeeded','rag_rerank_succeeded'})


class RequestTimings:
    def __init__(self):
        self._lock = threading.Lock()
        self._active, self._elapsed, self._values, self._calls = {}, {}, {}, {}
        self.closed_at = None
        self._composer = {}

    @contextmanager
    def phase(self, field):
        if field not in DURATIONS:
            yield
            return
        key, started = object(), time.monotonic()
        with self._lock:
            if self.closed_at is None: self._active[key] = (field, started)
        try:
            yield
        finally:
            ended = time.monotonic()
            with self._lock:
                item = self._active.pop(key, None) if self.closed_at is None else None
                if item: self._elapsed[field] = self._elapsed.get(field, 0.0) + max(0.0, ended-started)*1000

    def value(self, field, value):
        if field not in VALUES: return
        with self._lock:
            if self.closed_at is None: self._values[field] = value

    def model_call(self, stage):
        if stage not in STAGES: stage = 'unattributed'
        with self._lock:
            if self.closed_at is None: self._calls[stage] = self._calls.get(stage, 0) + 1

    def composer_update(self, **values):
        # Only server-selected enums/counts are supplied by ResponseComposer.
        with self._lock:
            if self.closed_at is None:
                self._composer.update(values)

    def composer_snapshot(self, *, failed=False, reason=''):
        with self._lock:
            if not self._composer:
                return {}
            value = dict(self._composer)
        stage = value.pop('stage', None)
        value['failure_stage'] = stage if failed else None
        value['validation_code'] = ((reason if reason == 'composer_inconsistent_answer_invalid'
                                    else reason.removeprefix('composer_inconsistent_')) if failed else None)
        return value

    def freeze(self):
        with self._lock:
            if self.closed_at is None: self.closed_at = time.monotonic()

    def snapshot(self, *, total_ms, budget_calls, request_started, agent_times, task_times=None):
        with self._lock:
            stop = self.closed_at if self.closed_at is not None else time.monotonic()
            durations, incomplete = dict(self._elapsed), set()
            for field, started in self._active.values():
                durations[field] = durations.get(field, 0.0) + max(0.0, stop-started)*1000
                incomplete.add(field)
            cutoff = (stop-request_started)*1000
            # Reuse the existing worker timestamps; unfinished workers are censored at close.
            for name in ('technical_agent','general_agent','inspection_agent','knowledge_agent','perception_agent'):
                span = dict(agent_times.get(name, {}))
                if 'started_ms' not in span or span['started_ms'] > cutoff: continue
                field, end = name+'_ms', span.get('finished_ms')
                if end is None or end > cutoff: incomplete.add(field)
                durations[field] = max(0.0, min(end if end is not None else cutoff, cutoff)-span['started_ms'])
            values = {key: self._values.get(key) for key in VALUES}
            return {**{key: round(durations[key], 3) if key in durations else None for key in DURATIONS}, **values,
                    'task_ms': {key: round(max(0.0, min(span.get('finished_ms',cutoff),cutoff)-span['started_ms']),3) for key,span in (task_times or {}).items() if 'started_ms' in span},
                    'total_ms': total_ms, 'model_calls': sum(self._calls.values()), 'budget_model_calls': budget_calls,
                    'model_calls_by_stage': dict(self._calls), 'incomplete_stages': sorted(incomplete)}
