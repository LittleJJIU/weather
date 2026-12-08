"""Bounded intent-example embedding retrieval with circuit-breaker fallback."""
from concurrent.futures import CancelledError, ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
import hashlib
import json
import math
from pathlib import Path
import threading
import time

from .circuit_breaker import BreakerConfig, CircuitBreaker
from .intent_config import IntentRetrievalConfig

INTENT_BREAKER_NAME = 'intent_embedding'
INTENT_BREAKER_NAMESPACE = 'inspection:intent:breaker:v1:'


class _DimensionMismatch(RuntimeError):
    pass


@dataclass(frozen=True)
class RetrievedExample:
    example_id: str
    text: str
    primary_intent: str
    secondary_intents: tuple
    similarity: float
    backend: str
    entities: dict
    knowledge_dependencies: tuple
    tags: tuple

    def prompt_value(self):
        return {'id': self.example_id, 'text': self.text,
                'primary_intent': self.primary_intent,
                'secondary_intents': list(self.secondary_intents),
                'entities': self.entities,
                'knowledge_dependencies': list(self.knowledge_dependencies),
                'tags': list(self.tags)}


def _ngrams(text):
    compact = ''.join(str(text).lower().split())
    values = set()
    for size in (2, 3):
        values.update(compact[index:index + size] for index in range(max(0, len(compact) - size + 1)))
    return values or {compact}


def _jaccard(left, right):
    union = left | right
    return len(left & right) / len(union) if union else 0.0


class IntentExampleRetriever:
    _instances = {}
    _instances_lock = threading.Lock()

    def __new__(cls, config=None, examples_path=None, embedding_function=None,
                breaker=None, redis_client=None):
        explicit = any(value is not None for value in
                       (config, examples_path, embedding_function, breaker, redis_client))
        if explicit:
            instance = super().__new__(cls)
            instance._initialization_lock = threading.Lock()
            return instance
        with cls._instances_lock:
            instance = cls._instances.get('default')
            if instance is None or getattr(instance, '_closed', False):
                instance = super().__new__(cls)
                instance._initialization_lock = threading.Lock()
                cls._instances['default'] = instance
            return instance

    def __init__(self, config=None, examples_path=None, embedding_function=None,
                 breaker=None, redis_client=None):
        with self._initialization_lock:
            if getattr(self, '_initialized', False):
                return
            self.config = config or IntentRetrievalConfig.from_env()
            self.path = Path(examples_path or Path(__file__).with_name('intent_examples.json'))
            self._embedding = embedding_function
            if breaker is None:
                if redis_client is None and embedding_function is None:
                    try:
                        from .memory import get_memory_store
                        redis_client = get_memory_store().client
                    except Exception:
                        redis_client = None
                breaker = CircuitBreaker(redis_client, namespace=INTENT_BREAKER_NAMESPACE)
            self.breaker = breaker
            self.breaker_config = BreakerConfig(
                failure_threshold=self.config.failure_threshold,
                recovery_seconds=self.config.recovery_seconds,
                timeout_seconds=self.config.timeout_seconds)
            self._examples = None
            self._vectors = None
            self._vector_signature = None
            self._data_lock = threading.RLock()
            self._model_lock = threading.Lock()
            self._stats_lock = threading.Lock()
            self._lifecycle_lock = threading.Lock()
            self._futures_lock = threading.Lock()
            self._futures = set()
            self._pool = ThreadPoolExecutor(max_workers=self.config.max_concurrency,
                                            thread_name_prefix='intent-embedding')
            capacity = self.config.max_concurrency + self.config.queue_capacity
            self._slots = threading.BoundedSemaphore(capacity)
            self._closed = False
            self._epoch = 0
            self._close_event = threading.Event()
            self._warmup_status = 'not_started'
            self._next_warmup_at = 0.0
            self._retry_scheduled = False
            self._stats = dict(total=0, fallbacks=0, timeouts=0, recoveries=0,
                               total_latency_ms=0.0, backend='ngram')
            self._operation_events = []
            self._pending_warmup_events = []
            self._initialized = True

    def _load_examples(self):
        with self._data_lock:
            if self._examples is not None:
                return
            raw = json.loads(self.path.read_text(encoding='utf-8'))
            allowed = {'general_chat','alarm_query','patrol_query','perception_query','knowledge_query',
                       'document_analysis','device_query','report_query','patrol_command','unknown'}
            seen, checked = set(), []
            for item in raw:
                required = {'id','text','primary_intent','secondary_intents','entities','tags'}
                if not isinstance(item, dict) or not required <= set(item) or item['id'] in seen:
                    raise ValueError('invalid intent example library')
                if (not isinstance(item['text'], str) or not item['text'].strip()
                        or item['primary_intent'] not in allowed
                        or not isinstance(item['secondary_intents'], list)
                        or any(value not in allowed for value in item['secondary_intents'])
                        or not isinstance(item['entities'], dict) or not isinstance(item['tags'], list)):
                    raise ValueError('invalid intent example')
                seen.add(item['id'])
                checked.append(item)
            self._examples = tuple(checked)

    def _signature(self):
        content = json.dumps([(item['id'], item['text']) for item in self._examples],
                             ensure_ascii=False, separators=(',', ':'))
        return (self.config.model_name, hashlib.sha256(content.encode('utf-8')).hexdigest())

    def _embedding_function(self):
        with self._model_lock:
            if self._embedding is None:
                from .memory.chroma_memory import ChineseEmbeddingFunction
                self._embedding = ChineseEmbeddingFunction(self.config.model_name, self.config.device)
                self._embedding.local_only = self.config.local_only
            return self._embedding

    @staticmethod
    def _normalize(vectors):
        if not vectors:
            raise RuntimeError('embedding returned no vectors')
        dimension = len(vectors[0])
        normalized = []
        for vector in vectors:
            if len(vector) != dimension or not dimension or any(
                    not math.isfinite(float(value)) for value in vector):
                raise RuntimeError('embedding returned invalid vectors')
            norm = math.sqrt(sum(float(value) * float(value) for value in vector))
            if not math.isfinite(norm) or norm <= 0:
                raise RuntimeError('embedding returned invalid vector norm')
            normalized.append(tuple(float(value) / norm for value in vector))
        return tuple(normalized)

    def _calculate(self, texts, expected_dimension=None):
        values = self._embedding_function()(list(texts))
        if len(values) != len(texts):
            raise RuntimeError('embedding returned the wrong vector count')
        normalized = self._normalize(values)
        if expected_dimension is not None and len(normalized[0]) != expected_dimension:
            raise _DimensionMismatch('query and cached example dimensions differ')
        return normalized

    def _active_epoch(self):
        with self._lifecycle_lock:
            return None if self._closed else self._epoch

    def _run(self, texts, timeout_seconds, expected_dimension=None):
        """Execute within a real caller deadline; running work is not force-killed."""
        started = time.monotonic()
        epoch = self._active_epoch()
        if epoch is None:
            return None, {'outcome': 'busy', 'latency_ms': 0.0, 'recovered': False}
        breaker_config = BreakerConfig(
            failure_threshold=self.breaker_config.failure_threshold,
            recovery_seconds=self.breaker_config.recovery_seconds,
            timeout_seconds=timeout_seconds)
        permit = self.breaker.acquire(INTENT_BREAKER_NAME, breaker_config)
        diagnostic = {'circuit_breaker_state': permit.state,
                      'circuit_breaker_backend': permit.backend, 'recovered': False}
        if not permit.allowed:
            return None, {**diagnostic, 'outcome': 'circuit_open', 'latency_ms': 0.0}
        if not self._slots.acquire(blocking=False):
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'neutral')
            return None, {**diagnostic, 'outcome': 'busy',
                          'latency_ms': (time.monotonic() - started) * 1000}
        try:
            future = self._pool.submit(self._calculate, tuple(texts), expected_dimension)
            with self._futures_lock:
                self._futures.add(future)

            def completed(done):
                with self._futures_lock:
                    self._futures.discard(done)
                self._slots.release()
            future.add_done_callback(completed)
        except Exception:
            self._slots.release()
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'neutral')
            return None, {**diagnostic, 'outcome': 'busy',
                          'latency_ms': (time.monotonic() - started) * 1000}
        try:
            vectors = future.result(timeout=timeout_seconds)
        except FutureTimeout:
            future.cancel()
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'failure')
            return None, {**diagnostic, 'outcome': 'timeout',
                          'latency_ms': (time.monotonic() - started) * 1000}
        except _DimensionMismatch:
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'failure')
            return None, {**diagnostic, 'outcome': 'dimension_mismatch',
                          'latency_ms': (time.monotonic() - started) * 1000}
        except CancelledError:
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'neutral')
            return None, {**diagnostic, 'outcome': 'busy',
                          'latency_ms': (time.monotonic() - started) * 1000}
        except Exception:
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'failure')
            return None, {**diagnostic, 'outcome': 'failure',
                          'latency_ms': (time.monotonic() - started) * 1000}
        with self._lifecycle_lock:
            publishable = not self._closed and self._epoch == epoch
        if not publishable:
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'neutral')
            return None, {**diagnostic, 'outcome': 'busy',
                          'latency_ms': (time.monotonic() - started) * 1000}
        self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'success')
        return vectors, {**diagnostic, 'outcome': 'success',
                         'recovered': permit.state == 'HALF_OPEN', 'epoch': epoch,
                         'latency_ms': (time.monotonic() - started) * 1000}

    def _rank(self, scores, backend, top_k):
        ranked = sorted(enumerate(scores), key=lambda pair: (-pair[1], self._examples[pair[0]]['id']))
        results = []
        for index, score in ranked[:top_k or self.config.top_k]:
            item = self._examples[index]
            results.append(RetrievedExample(item['id'], item['text'], item['primary_intent'],
                tuple(item['secondary_intents']), max(0.0, min(1.0, float(score))), backend,
                dict(item['entities']), tuple(item.get('knowledge_dependencies', ())), tuple(item['tags'])))
        return results

    def _remember_event(self, operation, diagnostic):
        event = {'embedding_operation': operation,
                 'embedding_backend': diagnostic.get('backend'),
                 'embedding_outcome': diagnostic.get('outcome', 'failure'),
                 'embedding_latency_ms': round(diagnostic.get('latency_ms', 0.0), 3),
                 'embedding_timed_out': diagnostic.get('outcome') == 'timeout',
                 'embedding_fallback_used': operation == 'query' and diagnostic.get('backend') == 'ngram',
                 'embedding_recovered': bool(diagnostic.get('recovered', False)),
                 'circuit_breaker_state': diagnostic.get('circuit_breaker_state'),
                 'warmup_status': diagnostic.get('warmup_status')}
        with self._stats_lock:
            self._operation_events.append(event)
            del self._operation_events[:-100]
            if operation == 'warmup':
                self._pending_warmup_events.append(dict(event))
        return event

    def retrieve_with_diagnostics(self, message, top_k=None):
        self._load_examples()
        operation = {'outcome': 'input_error', 'latency_ms': 0.0, 'recovered': False}
        scores, backend = None, 'ngram'
        valid_input = isinstance(message, str) and message.strip() and not any(
            0xD800 <= ord(character) <= 0xDFFF for character in message)
        if valid_input:
            signature = self._signature()
            with self._data_lock:
                if self._vector_signature != signature:
                    self._vectors = None
                    self._vector_signature = None
                cached_vectors = self._vectors
                cached_signature = self._vector_signature
            if cached_vectors is None:
                breaker = self.breaker.snapshot(INTENT_BREAKER_NAME)
                with self._stats_lock:
                    warmup_status = self._warmup_status
                operation['outcome'] = ('circuit_open' if breaker['state'] == 'OPEN'
                                        and warmup_status not in {'scheduled', 'running'}
                                        else 'warmup_pending')
                self.start_warmup()
            else:
                vectors, operation = self._run(
                    [message], self.config.timeout_seconds, len(cached_vectors[0]))
                if vectors is not None:
                    scores = [sum(a * b for a, b in zip(vectors[0], vector))
                              for vector in cached_vectors]
                elif operation['outcome'] == 'dimension_mismatch':
                    with self._data_lock:
                        if self._vectors is cached_vectors and self._vector_signature == cached_signature:
                            self._vectors = None
                            self._vector_signature = None
                    with self._stats_lock:
                        self._warmup_status = 'failed'
                        self._next_warmup_at = 0.0
                    self.start_warmup()
        if scores is not None:
            backend = 'bge-m3'
        else:
            query = _ngrams(message)
            scores = [_jaccard(query, _ngrams(item['text'])) for item in self._examples]
        operation['backend'] = backend
        results = self._rank(scores, backend, top_k)
        breaker = self.breaker.snapshot(INTENT_BREAKER_NAME)
        with self._stats_lock:
            self._stats['total'] += 1
            self._stats['fallbacks'] += int(backend == 'ngram')
            self._stats['timeouts'] += int(operation['outcome'] == 'timeout')
            self._stats['recoveries'] += int(operation.get('recovered', False))
            self._stats['total_latency_ms'] += operation.get('latency_ms', 0.0)
            self._stats['backend'] = backend
            aggregate = dict(self._stats)
            warmup = self._warmup_status
        operation.update(circuit_breaker_state=breaker['state'], warmup_status=warmup)
        event = self._remember_event('query', operation)
        with self._stats_lock:
            warmup_events = list(self._pending_warmup_events)
            self._pending_warmup_events.clear()
        diagnostic = {
            'embedding_backend': backend,
            'embedding_latency_ms': event['embedding_latency_ms'],
            'embedding_outcome': event['embedding_outcome'],
            'embedding_timed_out': event['embedding_timed_out'],
            'embedding_fallback_used': event['embedding_fallback_used'],
            'embedding_recovered': event['embedding_recovered'],
            'embedding_operation': 'query',
            'embedding_events': warmup_events,
            'circuit_breaker_state': breaker['state'],
            'failure_count': breaker['failures'],
            'timeout_count': aggregate['timeouts'],
            'fallback_rate': aggregate['fallbacks'] / max(1, aggregate['total']),
            'recovery_count': aggregate['recoveries'],
            'warmup_status': warmup,
        }
        return results, diagnostic

    def retrieve(self, message, top_k=None):
        return self.retrieve_with_diagnostics(message, top_k)[0]

    def _schedule_retry(self):
        with self._stats_lock:
            if self._retry_scheduled or self._closed:
                return
            self._retry_scheduled = True
            delay = max(0.0, self._next_warmup_at - time.monotonic())

        def retry():
            self._close_event.wait(delay)
            with self._stats_lock:
                self._retry_scheduled = False
            if not self._close_event.is_set():
                self.start_warmup()
        threading.Thread(target=retry, name='intent-embedding-retry', daemon=True).start()

    def warmup(self):
        with self._stats_lock:
            if self._warmup_status == 'running' or self._closed:
                return False
            if self._warmup_status != 'scheduled' and time.monotonic() < self._next_warmup_at:
                return False
            self._warmup_status = 'running'
        operation = {'outcome': 'failure', 'latency_ms': 0.0, 'recovered': False}
        try:
            self._load_examples()
            signature = self._signature()
            with self._data_lock:
                ready = self._vectors is not None and self._vector_signature == signature
            if ready:
                operation['outcome'] = 'success'
                status = 'ready'
            else:
                vectors, operation = self._run(
                    [item['text'] for item in self._examples], self.config.warmup_timeout_seconds)
                if vectors is not None:
                    epoch = operation.get('epoch')
                    with self._lifecycle_lock:
                        publishable = not self._closed and self._epoch == epoch
                    if publishable:
                        with self._data_lock:
                            if self._signature() == signature:
                                self._vectors = vectors
                                self._vector_signature = signature
                            else:
                                publishable = False
                    status = 'ready' if publishable else 'failed'
                elif operation['outcome'] == 'timeout':
                    status = 'timeout'
                else:
                    status = 'failed'
        except Exception:
            status = 'failed'
        with self._stats_lock:
            if self._closed:
                return False
            self._warmup_status = status
            self._stats['timeouts'] += int(operation.get('outcome') == 'timeout')
            self._stats['recoveries'] += int(operation.get('recovered', False))
            if status in {'failed', 'timeout'}:
                self._next_warmup_at = time.monotonic() + self.config.recovery_seconds
        breaker = self.breaker.snapshot(INTENT_BREAKER_NAME)
        self._remember_event('warmup', {**operation, 'backend': 'bge-m3',
            'circuit_breaker_state': breaker['state'], 'warmup_status': status})
        if status in {'failed', 'timeout'}:
            self._schedule_retry()
        return status == 'ready'

    def start_warmup(self):
        """Schedule one initialization/recovery attempt without blocking a request."""
        if self._active_epoch() is None:
            return False
        with self._data_lock:
            if self._vectors is not None and self._vector_signature == self._signature():
                return False
        with self._stats_lock:
            if self._warmup_status in {'scheduled', 'running'}:
                return False
            if time.monotonic() < self._next_warmup_at:
                return False
            self._warmup_status = 'scheduled'
        threading.Thread(target=self.warmup, name='intent-embedding-warmup', daemon=True).start()
        return True

    def stats(self):
        breaker = self.breaker.snapshot(INTENT_BREAKER_NAME)
        with self._stats_lock:
            values = dict(self._stats)
            warmup = self._warmup_status
            events = list(self._operation_events)
        return {'embedding_backend': values['backend'],
                'embedding_latency_ms': values['total_latency_ms'] / max(1, values['total']),
                'circuit_breaker_state': breaker['state'], 'failure_count': breaker['failures'],
                'timeout_count': values['timeouts'],
                'fallback_rate': values['fallbacks'] / max(1, values['total']),
                'recovery_count': values['recoveries'], 'warmup_status': warmup,
                'operation_events': events}

    def close(self):
        """Stop accepting work and cancel queued tasks; running inference may finish later."""
        with self._lifecycle_lock:
            if self._closed:
                return False
            self._closed = True
            self._epoch += 1
            self._close_event.set()
        with self._futures_lock:
            futures = list(self._futures)
        for future in futures:
            future.cancel()
        self._pool.shutdown(wait=False, cancel_futures=True)
        with type(self)._instances_lock:
            if type(self)._instances.get('default') is self:
                type(self)._instances.pop('default', None)
        return True
