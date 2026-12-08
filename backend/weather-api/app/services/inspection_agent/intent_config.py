"""Environment-backed settings for intent retrieval and safe fallback."""
from dataclasses import dataclass
import os


def _integer(name, default, minimum, maximum):
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return min(maximum, max(minimum, value))


def _number(name, default, minimum=0.0, maximum=1.0):
    try:
        value = float(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        value = default
    return min(maximum, max(minimum, value))


@dataclass(frozen=True)
class IntentRetrievalConfig:
    model_name: str = 'BAAI/bge-m3'
    device: str = 'cpu'
    local_only: bool = True
    top_k: int = 5
    timeout_seconds: float = 3.0
    warmup_timeout_seconds: float = 90.0
    failure_threshold: int = 3
    recovery_seconds: float = 30.0
    max_concurrency: int = 1
    queue_capacity: int = 0
    embedding_joint_threshold: float = 0.80
    embedding_independent_threshold: float = 0.90
    category_margin: float = 0.10
    ngram_joint_threshold: float = 0.65

    @classmethod
    def from_env(cls):
        return cls(
            model_name=os.getenv('INSPECTION_INTENT_EMBEDDING_MODEL', 'BAAI/bge-m3').strip() or 'BAAI/bge-m3',
            device=os.getenv('INSPECTION_INTENT_EMBEDDING_DEVICE', 'cpu').strip() or 'cpu',
            local_only=os.getenv('INSPECTION_INTENT_EMBEDDING_LOCAL_ONLY', 'true').lower() == 'true',
            top_k=_integer('INSPECTION_INTENT_TOP_K', 5, 1, 10),
            timeout_seconds=_number('INSPECTION_INTENT_EMBEDDING_TIMEOUT_SECONDS', 3.0, 0.1, 30.0),
            warmup_timeout_seconds=_number(
                'INSPECTION_INTENT_EMBEDDING_WARMUP_TIMEOUT_SECONDS', 90.0, 1.0, 600.0),
            failure_threshold=_integer('INSPECTION_INTENT_EMBEDDING_FAILURE_THRESHOLD', 3, 1, 20),
            recovery_seconds=_number(
                'INSPECTION_INTENT_EMBEDDING_RECOVERY_SECONDS', 30.0, 0.1, 600.0),
            max_concurrency=_integer('INSPECTION_INTENT_EMBEDDING_MAX_CONCURRENCY', 1, 1, 4),
            queue_capacity=_integer('INSPECTION_INTENT_EMBEDDING_QUEUE_CAPACITY', 0, 0, 8),
            embedding_joint_threshold=_number('INSPECTION_INTENT_EMBEDDING_JOINT_THRESHOLD', 0.80),
            embedding_independent_threshold=_number('INSPECTION_INTENT_EMBEDDING_INDEPENDENT_THRESHOLD', 0.90),
            category_margin=_number('INSPECTION_INTENT_CATEGORY_MARGIN', 0.10),
            ngram_joint_threshold=_number('INSPECTION_INTENT_NGRAM_JOINT_THRESHOLD', 0.65),
        )
