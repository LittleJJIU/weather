"""Business-agent results contain server-audited evidence, never authority."""
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class AgentResult:
    agent_name: str
    status: Literal['success', 'degraded', 'clarification', 'unsupported', 'failed']
    content: str
    sources: list = field(default_factory=list)
    evidence: dict = field(default_factory=dict)
    error_code: str = ''
    model: str = ''


@dataclass(frozen=True)
class AgentTask:
    """Server-only work assignment; never parsed from browser/model fields."""
    knowledge_only: bool = False
    inspection_only: bool = False
    dependency_evidence: dict = field(default_factory=dict)
    task_type: str = ''
    required_evidence: tuple = ()
    request_context: object = None
    structured_output: bool = False


@dataclass(frozen=True)
class TaskResult(AgentResult):
    """Immutable audited task result; an empty technical body is intentional."""
    task_id: str = ''
    task_type: str = ''

    def __post_init__(self):
        from .execution_plan import freeze
        if not self.task_id or not self.task_type: raise ValueError('missing task result identity')
        object.__setattr__(self, 'evidence', freeze(self.evidence))
        object.__setattr__(self, 'sources', tuple(freeze(item) for item in self.sources))

    @classmethod
    def from_agent(cls, task, result):
        from .execution_plan import thaw
        return cls(result.agent_name, result.status, result.content, thaw(result.sources), thaw(result.evidence),
                   result.error_code, result.model, task.task_id, task.task_type)

    def as_agent(self):
        from .execution_plan import thaw
        return AgentResult(self.agent_name, self.status, self.content, thaw(self.sources), thaw(self.evidence),
                           self.error_code, self.model)
