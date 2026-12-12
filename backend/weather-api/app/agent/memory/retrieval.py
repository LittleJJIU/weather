"""Conversation-local BM25 and cosine search over verifiable transcript spans."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError
import hashlib
import logging
import math
import os
from pathlib import Path
import threading
import time

import numpy as np

from app.models.traffic_agent import TrafficChatTurn as Turn, TrafficConversation, TrafficMemoryVector as Vector
from app.services.inspection_agent.memory import ChineseEmbeddingFunction
from .summary import source_messages, source_spans, terms


log = logging.getLogger("traffic.agent.retrieval")
BUNDLED = Path(__file__).resolve().parents[5] / ".runtime/traffic-models/bge-small-zh-v1.5"


def _key(item):
    return item["turn_id"], item["role"], item["start"]


def _rank(question, spans, dense):
    """Fuse ranked lists without treating similarity as a probability."""
    query = terms(question)
    documents = [terms(item["text"]) for item in spans]
    df = Counter(word for words in documents for word in words & query)
    average = max(1, sum(map(len, documents)) / len(documents))
    lexical = {}
    for i, words in enumerate(documents):
        if not words & query:
            continue
        score = 0
        for word in words & query:
            tf = spans[i]["text"].lower().count(word)
            idf = math.log1p((len(documents) - df[word] + .5) / (df[word] + .5))
            score += idf * tf * 2.2 / (tf + 1.2 * (.25 + .75 * len(words) / average))
        lexical[i] = score
    combined = Counter()
    for results in (dense, lexical):
        for rank, index in enumerate(sorted(results, key=results.get, reverse=True)[:24]):
            combined[index] += 1 / (20 + rank)
    hits = []
    for i, _ in combined.most_common():
        item = spans[i]
        if any(hit["turn_id"] == item["turn_id"] and hit["role"] == item["role"] for hit in hits):
            continue
        hits.append({**item, "retrieval": {"cosine": dense.get(i), "bm25": round(lexical.get(i, 0), 4)}})
        if len(hits) == 6:
            break
    return hits


def _sources(sessions, owner, ident, through):
    spans = []
    with sessions() as db:
        rows = db.query(Turn).join(TrafficConversation).filter(
            TrafficConversation.owner_id == owner, TrafficConversation.deleted_at.is_(None),
            Turn.owner_id == owner, Turn.conversation_id == ident, Turn.id <= through,
            Turn.status == "completed").order_by(Turn.id.desc()).yield_per(32)
        for row in rows:
            for role, text, origin in source_messages(row):
                if text.strip():
                    spans.extend(source_spans(row, role, text, origin, full_text=True))
    return spans


def search(sessions, owner, ident, through, question, encoder, signature):
    spans = _sources(sessions, owner, ident, through)
    if not spans:
        return [], {"backend": "empty"}
    dense = {}
    try:
        with sessions() as db:
            cached = {(row.turn_id, row.role, row.offset): (row.fingerprint, row.embedding)
                      for row in db.query(Vector).filter_by(owner_id=owner, conversation_id=ident)
                      .filter(Vector.turn_id <= through)}
        fingerprints = [hashlib.sha256(
            f"{signature}:{item['source_sha256']}:{item['start']}:{item['end']}".encode()).hexdigest()
            for item in spans]
        missing = [i for i, item in enumerate(spans)
                   if cached.get(_key(item), (None,))[0] != fingerprints[i]]
        # Incremental backfill. All spans remain searchable by BM25 while catching up.
        batch = missing[:64]
        vectors = np.asarray(encoder([question, *(spans[i]["text"] for i in batch)]), dtype=np.float32)
        if (vectors.ndim != 2 or vectors.shape[0] != len(batch) + 1
                or not np.isfinite(vectors).all() or not 1 <= vectors.shape[1] <= 8192):
            raise ValueError("invalid embeddings")
        vectors /= np.maximum(np.linalg.norm(vectors, axis=1, keepdims=True), 1e-9)
        if batch:
            with sessions() as db:
                # Serialize with deletion. Do not resurrect derived data after a late model response.
                active = db.query(TrafficConversation).filter_by(
                    owner_id=owner, id=ident, deleted_at=None).with_for_update().first()
                if active is None:
                    return [], {"backend": "deleted"}
                for i, vector in zip(batch, vectors[1:]):
                    key = _key(spans[i])
                    data = vector.astype("<f2").tobytes()
                    db.merge(Vector(turn_id=key[0], role=key[1], offset=key[2], owner_id=owner,
                                    conversation_id=ident, fingerprint=fingerprints[i], embedding=data))
                    cached[key] = fingerprints[i], data
                db.commit()
        for i, item in enumerate(spans):
            fingerprint, data = cached.get(_key(item), (None, None))
            if fingerprint == fingerprints[i] and len(data) == vectors.shape[1] * 2:
                score = float(np.dot(vectors[0], np.frombuffer(data, dtype="<f2")))
                if math.isfinite(score) and score >= .42:
                    dense[i] = round(score, 4)
        info = {"backend": "hybrid", "signature": signature, "indexed": len(batch),
                "remaining": len(missing) - len(batch)}
    except Exception as exc:
        log.warning("traffic_embedding_fallback type=%s", type(exc).__name__)
        info = {"backend": "bm25"}
    return _rank(question, spans, dense), info


class SemanticMemory:
    """One bounded CPU worker. Slow startup never holds the conversation lease."""
    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="traffic-memory")
        self.slot = threading.BoundedSemaphore(1)
        self.encoder = None
        self.signature = None
        self.retry_at = 0
        self.status = "cold"

    def enabled(self):
        return os.getenv("TRAFFIC_SEMANTIC_MEMORY", "true").lower() in {"true", "1"}

    def _encode(self, texts):
        if time.monotonic() < self.retry_at:
            raise RuntimeError("embedding unavailable")
        try:
            return self.encoder(texts)
        except Exception:
            self.status = "fallback"
            self.retry_at = time.monotonic() + 60
            raise

    def _load(self):
        if self.encoder is None:
            model = os.getenv("TRAFFIC_EMBEDDING_MODEL") or (
                str(BUNDLED) if BUNDLED.is_dir() else os.getenv("INSPECTION_EMBEDDING_MODEL") or "BAAI/bge-small-zh-v1.5")
            encoder = ChineseEmbeddingFunction(model_name=model, device="cpu")
            encoder.local_only = True
            files = [Path(model) / f for f in ("model.safetensors", "pytorch_model.bin", "tokenizer.json", "config.json")]
            version = [f.stat().st_mtime_ns for f in files if f.is_file()]
            self.signature = hashlib.sha256(f"{model}:{version}".encode()).hexdigest()
            self.encoder = encoder

    def _warm(self):
        try:
            self._load()
            self._encode(["交通"])
            self.status = "ready"
        except Exception:
            self.status = "fallback"
            log.warning("traffic_embedding_warmup_unavailable")

    def _submit(self, function, *args):
        if not self.enabled() or not self.slot.acquire(blocking=False):
            return None
        future = self.executor.submit(function, *args)
        future.add_done_callback(lambda _: self.slot.release())
        return future

    def warm(self):
        self._submit(self._warm)

    def retrieve(self, sessions, owner, ident, memory):
        through = memory.summary.get("through_turn_id")
        if not through or not self.enabled():
            return
        try:
            self._load()
        except OSError:
            memory.retrieval = {"backend": "archive", "reason": "unavailable"}
            return
        future = self._submit(search, sessions, owner, ident, through, memory.question, self._encode, self.signature)
        if future is None:
            memory.retrieval = {"backend": "archive", "reason": "busy"}
            return
        try:
            memory.retrieved, memory.retrieval = future.result(timeout=2)
            if memory.retrieval["backend"] == "hybrid":
                self.status = "ready"
        except TimeoutError:
            memory.retrieval = {"backend": "archive", "reason": "timeout"}
        except Exception as exc:
            log.warning("traffic_retrieval_failed type=%s", type(exc).__name__)
            memory.retrieval = {"backend": "archive", "reason": "unavailable"}


semantic_memory = SemanticMemory()
