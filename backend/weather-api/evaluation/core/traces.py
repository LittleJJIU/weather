"""Stage-aware traces distinguish incorrect results from stages never reached."""
from dataclasses import asdict, dataclass, field
from typing import Any, Dict, Optional


STAGE_STATES = {"not_reached", "executed", "failed", "blocked"}


@dataclass
class StageTrace:
    state: str = "not_reached"
    value: Any = None
    error: Optional[str] = None
    latency_ms: Optional[float] = None

    def __post_init__(self):
        if self.state not in STAGE_STATES:
            raise ValueError("invalid stage state")


@dataclass
class EvaluationTrace:
    case_id: str
    mode: str
    components: Dict[str, str]
    stages: Dict[str, StageTrace] = field(default_factory=dict)
    model_calls: list = field(default_factory=list)
    tool_calls: list = field(default_factory=list)
    agent_calls: list = field(default_factory=list)
    final_response: Optional[dict] = None
    elapsed_ms: Optional[float] = None

    def stage(self, name, state="executed", value=None, error=None, latency_ms=None):
        self.stages[name] = StageTrace(state, value, error, latency_ms)
        return self.stages[name]

    def first_error_stage(self):
        for name, stage in self.stages.items():
            if stage.state in {"failed", "blocked"}:
                return name
        return None

    def as_dict(self):
        return asdict(self)
