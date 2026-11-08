"""Synchronous tool boundary: safe cache, breaker, bounded deadlines and statistics."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from contextvars import copy_context

from .circuit_breaker import CircuitBreaker
from .knowledge_revision import SQLRevisionStore, knowledge_scope
from .tool_cache import ToolCache, retrieval_config_version
from .tool_results import validate_result
from .time_ranges import ToolInputError
from .tools.alarms import AlarmToolError
from .tools.knowledge import KnowledgeToolError
from .request_control import RequestLimitError

STATS_NAMESPACE = 'inspection:tools:stats:v1:'
INFRASTRUCTURE_CODES = frozenset({
    'alarm_timeout', 'alarm_unavailable', 'alarm_service_error', 'alarm_invalid_response',
    'alarm_tool_error', 'knowledge_unavailable', 'knowledge_invalid_response', 'knowledge_tool_error',
    'tool_timeout',
    'segmentation_unavailable', 'segmentation_invalid_response',
})


@dataclass(frozen=True)
class ToolExecution:
    result: dict
    handler_executed: bool = False
    cached: bool = False
    latency_ms: float = 0
    breaker_backend: str = ''


class ToolRuntime:
    def __init__(self, redis_client=None, revisions=None, config_version=None, workers=8):
        self.cache = ToolCache(redis_client)
        self.breaker = CircuitBreaker(redis_client)
        self.revisions = revisions or SQLRevisionStore(knowledge_scope())
        self.config_version = config_version or retrieval_config_version
        self.workers = workers
        self._pool_lock, self._pools, self._closed = threading.Lock(), {}, False
        self._stats_lock, self._stats = threading.Lock(), {}

    def _pool(self, name):
        # A stalled knowledge backend must not consume live-alarm capacity.
        with self._pool_lock:
            if self._closed:
                raise RuntimeError('Tool runtime closed')
            if name not in self._pools:
                self._pools[name] = (ThreadPoolExecutor(max_workers=self.workers,
                                                      thread_name_prefix='inspection-' + name),
                                     threading.BoundedSemaphore(self.workers))
            return self._pools[name]

    def close(self):
        with self._pool_lock:
            self._closed = True
            for executor, _ in self._pools.values():
                executor.shutdown(wait=False, cancel_futures=True)

    def _snapshot(self):
        try:
            return self.revisions.snapshot()
        except Exception:
            return None  # No authoritative version -> never use/write a cache.

    def _record(self, name, execution):
        deltas = {'total': 1, 'success': int(execution.result.get('success') is True),
                  'failed': int(execution.result.get('success') is not True),
                  'cache_hits': int(execution.cached), 'handler_calls': int(execution.handler_executed),
                  'rejected': int(execution.result.get('code') == 'tool_circuit_open'),
                  'total_latency_ms': execution.latency_ms}
        with self._stats_lock:
            stats = self._stats.setdefault(name, {key: 0 for key in deltas})
            for key, value in deltas.items(): stats[key] += value
        try:
            with self.cache.client.pipeline(transaction=True) as pipeline:
                for key, value in deltas.items():
                    pipeline.hincrbyfloat(STATS_NAMESPACE + name, key, value)
                pipeline.execute()
        except Exception:
            pass

    def stats(self, name, shared=True):
        if shared:
            try:
                raw = self.cache.client.hgetall(STATS_NAMESPACE + name)
                if raw:
                    stats = {(key.decode() if isinstance(key, bytes) else key): float(value)
                             for key, value in raw.items()}
                    stats['scope'] = 'redis'
                    stats['avg_latency_ms'] = stats['total_latency_ms'] / stats['total']
                    return stats
            except Exception:
                pass
        with self._stats_lock:
            stats = dict(self._stats.get(name, {}))
        stats['scope'] = 'process'
        stats['avg_latency_ms'] = stats.get('total_latency_ms', 0) / max(1, stats.get('total', 0))
        return stats

    def execute(self, spec, context, args):
        start = time.monotonic()
        def finish(result, executed=False, cached=False, backend=''):
            execution = ToolExecution(result, executed, cached, (time.monotonic() - start) * 1000, backend)
            self._record(spec.name, execution)
            return execution
        def failed(code, message, executed=False, backend=''):
            return finish({'success': False, 'code': code, 'error': message}, executed, backend=backend)

        # Fail closed for cache policy: even an accidental nonzero alarm TTL
        # cannot enable caching of user-scoped live data.
        cacheable = spec.name == 'search_inspection_knowledge' and spec.cache_ttl > 0
        snapshot, key = None, None
        if cacheable:
            snapshot = self._snapshot()
            if snapshot and snapshot[1]:
                return failed('knowledge_updating', '知识库更新中，暂时无法核实项目资料。')
            if snapshot:
                try:
                    key = self.cache.key(spec.name, args, self.revisions.scope, snapshot[0], self.config_version())
                except Exception:
                    key = None
                if key:
                    value = self.cache.get(key)
                    try:
                        validate_result(spec.name, value)
                    except Exception:
                        value = None
                    if value is not None and value['success'] and value.get('found'):
                        if self._snapshot() != snapshot:
                            return failed('knowledge_revision_changed', '知识库版本已变化，未能核实本次项目资料。')
                        return finish(value, cached=True)
        permit = self.breaker.acquire(spec.name, spec)
        if not permit.allowed:
            return failed('tool_circuit_open', '工具暂时熔断，无法取得有效数据，请稍后重试。', backend=permit.backend)
        try:
            executor, slots = self._pool(spec.name)
        except RuntimeError:
            self.breaker.record(spec.name, spec, permit, 'neutral')
            return failed('tool_runtime_busy', '工具执行暂不可用。', backend=permit.backend)
        if not slots.acquire(blocking=False):
            self.breaker.record(spec.name, spec, permit, 'neutral')
            return failed('tool_runtime_busy', '工具执行繁忙，暂时无法取得有效数据。', backend=permit.backend)
        executed = False
        try:
            # Carry the request deadline into tool workers without recreating
            # runtime/cache/breaker instances or changing their shared state.
            execution_context = copy_context()
            future = executor.submit(execution_context.run, spec.handler, context, deepcopy(args))
            executed = True
            # Release capacity only when the real synchronous work ends, even
            # after the caller timed out. Late results never publish cache/stats.
            future.add_done_callback(lambda _: slots.release())
        except Exception:
            slots.release()
            self.breaker.record(spec.name, spec, permit, 'neutral')
            return failed('tool_runtime_busy', '工具执行暂不可用。', backend=permit.backend)
        try:
            result = future.result(timeout=spec.timeout_seconds)
            validate_result(spec.name, result)
        except FutureTimeout:
            future.cancel()
            result = {'success': False, 'code': 'tool_timeout', 'error': '工具执行超时，无法取得有效数据。'}
        except (AlarmToolError, KnowledgeToolError) as exc:
            result = {'success': False, 'code': exc.code, 'error': exc.message}
        except ToolInputError as exc:
            result = {'success': False, 'code': 'invalid_tool_arguments', 'error': str(exc)}
        except RequestLimitError as exc:
            result = {'success': False, 'code': exc.code, 'error': '本次请求已结束或超过执行限额。'}
        except Exception:
            code = ('knowledge_invalid_response' if spec.name == 'search_inspection_knowledge' else
                    'segmentation_invalid_response' if spec.name == 'segment_crack_image' else 'alarm_tool_error')
            result = {'success': False, 'code': code, 'error': '工具返回无效结果，无法取得有效数据。'}
        outcome = ('success' if result['success'] else
                   'failure' if result.get('code') in INFRASTRUCTURE_CODES else 'neutral')
        self.breaker.record(spec.name, spec, permit, outcome)
        if snapshot:
            current = self._snapshot()
            if current != snapshot:
                # Do not attach stale chunks/sources after an overlapping update.
                return failed('knowledge_revision_changed', '知识库版本已变化，未能核实本次项目资料。',
                              executed, permit.backend)
            if key and result['success'] and result.get('found'):
                self.cache.put(key, result, spec.cache_ttl)
        return finish(deepcopy(result), executed, backend=permit.backend)


@lru_cache(maxsize=1)
def get_tool_runtime():
    # Reuse the existing Inspection Redis connection/config; keys are isolated.
    from .memory import get_memory_store
    try:
        client = get_memory_store().client
    except Exception:
        client = None
    return ToolRuntime(client)
