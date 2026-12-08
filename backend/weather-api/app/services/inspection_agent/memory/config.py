"""Inspection-only synchronous memory configuration; no Traffic/LazyRedis state."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class MemorySettings:
    ttl: int = 86400
    working_messages: int = 32
    recent_messages: int = 8
    context_chars: int = 5000
    compression_trigger: int = 15
    retained_turns: int = 4
    compression_batch_messages: int = 8
    summary_input_chars: int = 12000
    summary_target_chars: int = 800
    maintenance_rounds: int = 16
    episodic_candidates: int = 5
    episodic_injections: int = 3
    episodic_item_chars: int = 700
    profile_context_chars: int = 1200
    semantic_max_distance: float = 0.65
    profile_reconcile_candidates: int = 12
    receipt_limit: int = 64
    lock_seconds: float = 120
    renew_seconds: float = 40
    connect_timeout: float = 0.5
    socket_timeout: float = 1
    require_redis: bool = False

    def __post_init__(self):
        if (self.ttl < 1 or self.working_messages < 16 or self.working_messages % 2
                or self.recent_messages != 8 or self.context_chars < 4000 or self.receipt_limit < 1
                or self.compression_trigger != 15 or self.retained_turns != 4
                or self.compression_batch_messages < 2 or self.compression_batch_messages % 2
                or self.summary_input_chars < 4000 or not 200 <= self.summary_target_chars <= 1600
                or self.maintenance_rounds < 1
                or self.episodic_candidates != 5 or self.episodic_injections != 3
                or self.episodic_item_chars < 200 or self.profile_context_chars < 400
                or not 0 < self.semantic_max_distance <= 2
                or not 1 <= self.profile_reconcile_candidates <= 20
                or not 0 < self.renew_seconds < self.lock_seconds / 2
                or not 0 < self.connect_timeout <= 5 or not 0 < self.socket_timeout <= 5):
            raise ValueError('Invalid Inspection memory configuration')

    @classmethod
    def from_env(cls):
        return cls(
            ttl=int(os.getenv('INSPECTION_MEMORY_TTL', '86400')),
            working_messages=int(os.getenv('INSPECTION_MEMORY_WORKING_MESSAGES', '32')),
            compression_trigger=int(os.getenv('INSPECTION_MEMORY_COMPRESSION_TRIGGER', '15')),
            retained_turns=int(os.getenv('INSPECTION_MEMORY_RETAINED_TURNS', '4')),
            compression_batch_messages=int(os.getenv('INSPECTION_MEMORY_COMPRESSION_BATCH_MESSAGES', '8')),
            summary_input_chars=int(os.getenv('INSPECTION_MEMORY_SUMMARY_INPUT_CHARS', '12000')),
            summary_target_chars=int(os.getenv('INSPECTION_MEMORY_SUMMARY_TARGET_CHARS', '800')),
            maintenance_rounds=int(os.getenv('INSPECTION_MEMORY_MAINTENANCE_ROUNDS', '16')),
            episodic_candidates=int(os.getenv('INSPECTION_MEMORY_EPISODIC_CANDIDATES', '5')),
            episodic_injections=int(os.getenv('INSPECTION_MEMORY_EPISODIC_INJECTIONS', '3')),
            episodic_item_chars=int(os.getenv('INSPECTION_MEMORY_EPISODIC_ITEM_CHARS', '700')),
            profile_context_chars=int(os.getenv('INSPECTION_MEMORY_PROFILE_CONTEXT_CHARS', '1200')),
            semantic_max_distance=float(os.getenv('INSPECTION_MEMORY_SEMANTIC_MAX_DISTANCE', '0.65')),
            profile_reconcile_candidates=int(os.getenv('INSPECTION_PROFILE_RECONCILE_CANDIDATES', '12')),
            receipt_limit=int(os.getenv('INSPECTION_MEMORY_RECEIPTS', '64')),
            lock_seconds=float(os.getenv('INSPECTION_MEMORY_LOCK_SECONDS', '120')),
            renew_seconds=float(os.getenv('INSPECTION_MEMORY_RENEW_SECONDS', '40')),
            connect_timeout=float(os.getenv('INSPECTION_REDIS_CONNECT_TIMEOUT', '0.5')),
            socket_timeout=float(os.getenv('INSPECTION_REDIS_SOCKET_TIMEOUT', '1')),
            require_redis=os.getenv('INSPECTION_MEMORY_REQUIRE_REDIS', 'false').lower() == 'true',
        )


@dataclass(frozen=True)
class TokenBudgetSettings:
    model_window: int = 8192
    output_reserve: int = 1536
    safety_margin: int = 1024
    minimum_output: int = 512
    template_margin: int = 128
    summary_floor: int = 96
    maintenance_output: int = 1024

    @property
    def input_budget(self):
        return self.model_window - self.output_reserve - self.safety_margin

    def __post_init__(self):
        if (self.model_window < 2048 or self.output_reserve < self.minimum_output
                or self.safety_margin < self.template_margin or self.template_margin < 32
                or self.summary_floor < 32 or self.input_budget < 1024):
            raise ValueError('Invalid Inspection token budget configuration')
        if (self.maintenance_output < self.minimum_output
                or self.maintenance_output + self.safety_margin >= self.model_window):
            raise ValueError('Invalid Inspection maintenance token budget')

    @classmethod
    def from_env(cls):
        return cls(
            model_window=int(os.getenv('INSPECTION_TOKEN_MODEL_WINDOW', '8192')),
            output_reserve=int(os.getenv('INSPECTION_TOKEN_OUTPUT_RESERVE', '1536')),
            safety_margin=int(os.getenv('INSPECTION_TOKEN_SAFETY_MARGIN', '1024')),
            minimum_output=int(os.getenv('INSPECTION_TOKEN_MINIMUM_OUTPUT', '512')),
            template_margin=int(os.getenv('INSPECTION_TOKEN_TEMPLATE_MARGIN', '128')),
            summary_floor=int(os.getenv('INSPECTION_TOKEN_SUMMARY_FLOOR', '96')),
            maintenance_output=int(os.getenv('INSPECTION_TOKEN_MAINTENANCE_OUTPUT', '1024')),
        )
