"""Redis-only TTL result cache. Cache failures always mean a miss."""
import hashlib
import json
import os
from dataclasses import asdict

from .rag.retrieval import RetrievalConfig

CACHE_NAMESPACE = 'inspection:tools:cache:v1:'


def retrieval_config_version():
    # Include defaults, schema/code generation and every retrieval/index setting.
    settings = {key: value for key, value in os.environ.items()
                if key.startswith(('INSPECTION_RAG_', 'INSPECTION_EMBEDDING_'))}
    settings.update({key: os.getenv(key, '') for key in
                     ('INSPECTION_CHROMA_PATH', 'INSPECTION_LLM_MODEL', 'INSPECTION_LLM_BASE_URL')})
    # Credentials are not query semantics and must never enter cache keys/values.
    settings = {key: value for key, value in settings.items() if not any(
        word in key for word in ('PASSWORD', 'SECRET', 'TOKEN', 'API_KEY'))}
    payload = ['retrieval-contract-v1', asdict(RetrievalConfig.from_env()), settings]
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


class ToolCache:
    def __init__(self, redis_client):
        self.client = redis_client

    @staticmethod
    def key(name, args, scope, revision, config_version):
        normalized = {'query': ' '.join(args['query'].split()), 'top_k': args['top_k']}
        digest = hashlib.sha256(json.dumps([name, normalized, config_version],
                                          sort_keys=True, ensure_ascii=False).encode()).hexdigest()
        return f'{CACHE_NAMESPACE}{scope}:{revision}:{name}:{digest}'

    def get(self, key):
        try:
            raw = self.client.get(key)
            if raw is None or len(raw) > 131072:
                return None
            return json.loads(raw)  # Fresh graph; no shared mutable cache objects.
        except Exception:
            return None

    def put(self, key, value, ttl):
        try:
            raw = json.dumps(value, ensure_ascii=False, allow_nan=False)
            if len(raw.encode()) <= 131072:
                self.client.set(key, raw, px=max(1, int(ttl * 1000)))
        except Exception:
            pass
