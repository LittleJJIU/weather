"""Independent intent-example retrieval with a local BGE/ngram fallback."""
from dataclasses import dataclass
import json
import math
from pathlib import Path
import threading
import time

from .intent_config import IntentRetrievalConfig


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

    def __new__(cls, config=None, examples_path=None, embedding_function=None):
        if config is not None or examples_path is not None or embedding_function is not None:
            return super().__new__(cls)
        key = 'default'
        with cls._instances_lock:
            if key not in cls._instances:
                cls._instances[key] = super().__new__(cls)
            return cls._instances[key]

    def __init__(self, config=None, examples_path=None, embedding_function=None):
        if getattr(self, '_initialized', False):
            return
        self.config = config or IntentRetrievalConfig.from_env()
        self.path = Path(examples_path or Path(__file__).with_name('intent_examples.json'))
        self._embedding = embedding_function
        self._examples = None
        self._vectors = None
        self._backend_failed = False
        self._lock = threading.RLock()
        self._initialized = True

    def _load_examples(self):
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

    def _ensure_vectors(self):
        if self._vectors is not None or self._backend_failed:
            return
        try:
            if self._embedding is None:
                from .memory.chroma_memory import ChineseEmbeddingFunction
                self._embedding = ChineseEmbeddingFunction(self.config.model_name, self.config.device)
                self._embedding.local_only = self.config.local_only
            started = time.monotonic()
            vectors = self._embedding([item['text'] for item in self._examples])
            if time.monotonic() - started > self.config.timeout_seconds:
                raise TimeoutError()
            if len(vectors) != len(self._examples) or not vectors:
                raise ValueError()
            dimension = len(vectors[0])
            normalized = []
            for vector in vectors:
                if len(vector) != dimension or not dimension or any(not math.isfinite(float(v)) for v in vector):
                    raise ValueError()
                norm = math.sqrt(sum(float(v) * float(v) for v in vector))
                if not math.isfinite(norm) or norm <= 0:
                    raise ValueError()
                normalized.append(tuple(float(v) / norm for v in vector))
            self._vectors = tuple(normalized)
        except Exception:
            self._backend_failed = True
            self._vectors = None

    def retrieve(self, message, top_k=None):
        with self._lock:
            self._load_examples()
            self._ensure_vectors()
            backend = 'bge-m3'
            scores = []
            if self._vectors is not None:
                try:
                    started = time.monotonic()
                    query = self._embedding([message])[0]
                    if time.monotonic() - started > self.config.timeout_seconds:
                        raise TimeoutError()
                    if len(query) != len(self._vectors[0]) or any(not math.isfinite(float(v)) for v in query):
                        raise ValueError()
                    norm = math.sqrt(sum(float(v) * float(v) for v in query))
                    query = [float(v) / norm for v in query]
                    scores = [sum(a * b for a, b in zip(query, vector)) for vector in self._vectors]
                except Exception:
                    self._backend_failed, self._vectors = True, None
            if self._vectors is None:
                backend = 'ngram'
                query = _ngrams(message)
                scores = [_jaccard(query, _ngrams(item['text'])) for item in self._examples]
            ranked = sorted(enumerate(scores), key=lambda pair: (-pair[1], self._examples[pair[0]]['id']))
            results = []
            for index, score in ranked[:top_k or self.config.top_k]:
                item = self._examples[index]
                results.append(RetrievedExample(item['id'], item['text'], item['primary_intent'],
                    tuple(item['secondary_intents']), max(0.0, min(1.0, float(score))), backend,
                    dict(item['entities']), tuple(item.get('knowledge_dependencies', ())), tuple(item['tags'])))
            return results
