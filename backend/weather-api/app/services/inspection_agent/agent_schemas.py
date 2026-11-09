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
