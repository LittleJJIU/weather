"""Routing is advisory; realtime evidence and tool permissions remain mandatory."""
import re
from dataclasses import dataclass
from typing import Literal, Optional

from .intent_schemas import IntentType
from .task_context import visual_cancelled
from .query_context import QueryResolution, requires_alarm_query, resolve_query_context
from .intent_recognizer import _classification_resolution, _NON_REQUEST, _DOCUMENT, _PERCEPTION

TECHNICAL = 'technical_agent'
GENERAL = 'general_agent'
KNOWLEDGE = 'knowledge_agent'
INSPECTION = 'inspection_agent'
PERCEPTION = 'perception_agent'
FILE_REFERENCE = r'附件|文件|文档|CSV|PDF|表格|上传|这份|图片|照片'


@dataclass(frozen=True)
class RoutingDecision:
    primary_agent: Optional[str]
    supporting_agents: tuple = ()
    mode: Literal['single', 'parallel', 'sequential', 'clarify', 'unsupported'] = 'single'
    requires_alarm: bool = False
    dependencies: tuple = ()
    unsupported_intents: tuple = ()
    reason: str = ''
    confidence: float = 0
    requires_perception: bool = False
    attachment_metadata: tuple = ()
    task_intents: tuple = ()
    supporting_origins: tuple = ()
    task_origins: tuple = ()
    collaboration_reason: str = ''

    @property
    def agent_names(self):
        return ((self.primary_agent,) if self.primary_agent else ()) + self.supporting_agents


def resolve_routing_query(context, message, now):
    """Independently bind realtime requirements, even if intent is misclassified.

    Only current positive user clauses and the server-owned resolution can seed
    conditions. Compound SOP wording must not erase its data subquestion.
    """
    resolution = context.query_resolution or resolve_query_context(context, now)
    resolution = _classification_resolution(message, resolution, now)
    has_files = bool(getattr(context, 'attachments', ()))
    file_scoped = has_files and bool(re.search(FILE_REFERENCE, message, re.I))
    if file_scoped: resolution = QueryResolution(message)
    clauses = re.split(r'[，,。；;！？?!\n]|并且|同时|然后|并(?=按|根据|依据|查询|查|统计|列出|检测|分割)|(?=按照\s*SOP)', message, flags=re.I)
    for clause in clauses:
        if has_files and re.search(FILE_REFERENCE, clause, re.I) and not re.search(r'实时|数据库|系统(?:中|里|的)', clause):
            continue  # Counts in private documents/images are not realtime alarm totals.
        if re.search(_NON_REQUEST, clause):
            continue
        if re.search(_DOCUMENT + '|' + _PERCEPTION, clause, re.I) and not re.search(r'告警|报警', clause):
            continue
        direct = requires_alarm_query(clause)
        explicit_count = re.search(r'(?:告警|报警|裂缝).*(?:有多少|多少条|几条|明细|列表)|(?:查询|列出|统计).*(?:告警|报警)', clause)
        if direct or (explicit_count and not re.search(r'如何|怎么|是什么|原理|定义', clause)):
            candidate = resolve_query_context([{'role': 'user', 'content': clause}], now)
            if candidate.is_query and not resolution.is_query:
                resolution = candidate
            if not resolution.is_query:
                resolution = QueryResolution(clause, is_query=True)
    return resolution


def decide_routing(intent, message, resolution, attachments=()):
    from .business_agents import get_agent_registry
    from .collaboration_resolver import CollaborationResolver
    return CollaborationResolver(get_agent_registry()).resolve(intent, message, resolution, attachments)
