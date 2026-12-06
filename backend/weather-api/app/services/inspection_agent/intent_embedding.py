"""Bounded intent-example embedding retrieval with circuit-breaker fallback."""
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
import json
import math
from pathlib import Path
import threading
import time

from .circuit_breaker import BreakerConfig, CircuitBreaker
from .intent_config import IntentRetrievalConfig

INTENT_BREAKER_NAME = 'intent_embedding'
INTENT_BREAKER_NAMESPACE = 'inspection:intent:breaker:v1:'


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
        if any(value is not None for value in
               (config, examples_path, embedding_function, breaker, redis_client)):
            return super().__new__(cls)
        with cls._instances_lock:
            if 'default' not in cls._instances:
                cls._instances['default'] = super().__new__(cls)
            return cls._instances['default']

    def __init__(self, config=None, examples_path=None, embedding_function=None,
                 breaker=None, redis_client=None):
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
        self._data_lock = threading.RLock()
        self._model_lock = threading.Lock()
        self._stats_lock = threading.Lock()
        self._pool = ThreadPoolExecutor(max_workers=self.config.max_concurrency,
                                        thread_name_prefix='intent-embedding')
        capacity = self.config.max_concurrency + self.config.queue_capacity
        self._slots = threading.BoundedSemaphore(capacity)
        self._closed = False
        self._warmup_started = False
        self._warmup_status = 'not_started'
        self._stats = dict(total=0, fallbacks=0, timeouts=0, recoveries=0,
                           total_latency_ms=0.0, backend='ngram')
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

    def _calculate(self, texts):
        values = self._embedding_function()(list(texts))
        if len(values) != len(texts):
            raise RuntimeError('embedding returned the wrong vector count')
        return self._normalize(values)

    def _run(self, texts, timeout_seconds):
        """Return (vectors, diagnostic). Capacity lives until real work ends."""
        started = time.monotonic()
        # HALF_OPEN ownership must cover the actual operation budget. Warmup
        # intentionally has a much longer deadline than a normal query.
        breaker_config = BreakerConfig(
            failure_threshold=self.breaker_config.failure_threshold,
            recovery_seconds=self.breaker_config.recovery_seconds,
            timeout_seconds=timeout_seconds)
        permit = self.breaker.acquire(INTENT_BREAKER_NAME, breaker_config)
        diagnostic = {'circuit_breaker_state': permit.state,
                      'circuit_breaker_backend': permit.backend, 'outcome': 'rejected'}
        if not permit.allowed:
            return None, {**diagnostic, 'latency_ms': 0.0}
        if self._closed or not self._slots.acquire(blocking=False):
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'neutral')
            return None, {**diagnostic, 'outcome': 'busy',
                          'latency_ms': (time.monotonic() - started) * 1000}
        try:
            future = self._pool.submit(self._calculate, tuple(texts))
            future.add_done_callback(lambda _: self._slots.release())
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
        except Exception:
            self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'failure')
            return None, {**diagnostic, 'outcome': 'failure',
                          'latency_ms': (time.monotonic() - started) * 1000}
        self.breaker.record(INTENT_BREAKER_NAME, breaker_config, permit, 'success')
        return vectors, {**diagnostic, 'outcome': 'success',
                         'recovered': permit.state == 'HALF_OPEN',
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

    def retrieve_with_diagnostics(self, message, top_k=None):
        self._load_examples()
        backend, operation = 'ngram', {'outcome': 'input_error', 'latency_ms': 0.0}
        scores = None
        if isinstance(message, str) and message.strip() and not any(
                0xD800 <= ord(character) <= 0xDFFF for character in message):
            with self._data_lock:
                cached_vectors = self._vectors
            if cached_vectors is None:
                texts = [item['text'] for item in self._examples] + [message]
                vectors, operation = self._run(texts, self.config.timeout_seconds)
                if vectors is not None:
                    candidate_vectors, query = vectors[:-1], vectors[-1]
                    with self._data_lock:
                        if self._vectors is None:
                            self._vectors = candidate_vectors
                        cached_vectors = self._vectors
                    if len(query) == len(cached_vectors[0]):
                        scores = [sum(a * b for a, b in zip(query, vector))
                                  for vector in cached_vectors]
            else:
                vectors, operation = self._run([message], self.config.timeout_seconds)
                if vectors is not None and len(vectors[0]) == len(cached_vectors[0]):
                    scores = [sum(a * b for a, b in zip(vectors[0], vector))
                              for vector in cached_vectors]
        if scores is not None:
            backend = 'bge-m3'
        else:
            query = _ngrams(message)
            scores = [_jaccard(query, _ngrams(item['text'])) for item in self._examples]
        results = self._rank(scores, backend, top_k)
        breaker = self.breaker.snapshot(INTENT_BREAKER_NAME)
        with self._stats_lock:
            self._stats['total'] += 1
            self._stats['fallbacks'] += int(backend == 'ngram')
            self._stats['timeouts'] += int(operation.get('outcome') == 'timeout')
            self._stats['recoveries'] += int(operation.get('recovered', False))
            self._stats['total_latency_ms'] += operation.get('latency_ms', 0.0)
            self._stats['backend'] = backend
            aggregate = dict(self._stats)
            warmup = self._warmup_status
        diagnostic = {
            'embedding_backend': backend,
            'embedding_latency_ms': round(operation.get('latency_ms', 0.0), 3),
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

    def warmup(self):
        with self._stats_lock:
            self._warmup_status = 'running'
        try:
            self._load_examples()
            with self._data_lock:
                ready = self._vectors is not None
            if ready:
                status = 'ready'
            else:
                vectors, diagnostic = self._run(
                    [item['text'] for item in self._examples], self.config.warmup_timeout_seconds)
                if vectors is not None:
                    with self._data_lock:
                        self._vectors = vectors
                    status = 'ready'
                elif diagnostic['outcome'] == 'timeout':
                    status = 'timeout'
                    with self._stats_lock:
                        self._stats['timeouts'] += 1
                else:
                    status = 'failed'
        except Exception:
            status = 'failed'
        with self._stats_lock:
            self._warmup_status = status
        return status == 'ready'

    def start_warmup(self):
        """Start initialization without delaying API service startup."""
        with self._stats_lock:
            if self._warmup_started:
                return False
            self._warmup_started = True
            self._warmup_status = 'scheduled'
        threading.Thread(target=self.warmup, name='intent-embedding-warmup', daemon=True).start()
        return True

    def stats(self):
        breaker = self.breaker.snapshot(INTENT_BREAKER_NAME)
        with self._stats_lock:
            values = dict(self._stats)
            warmup = self._warmup_status
        return {'embedding_backend': values['backend'],
                'embedding_latency_ms': values['total_latency_ms'] / max(1, values['total']),
                'circuit_breaker_state': breaker['state'], 'failure_count': breaker['failures'],
                'timeout_count': values['timeouts'],
                'fallback_rate': values['fallbacks'] / max(1, values['total']),
                'recovery_count': values['recoveries'], 'warmup_status': warmup}

    def close(self):
        self._closed = True
        self._pool.shutdown(wait=False, cancel_futures=True)
