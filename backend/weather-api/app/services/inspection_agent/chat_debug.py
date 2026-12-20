"""HTTP-only projection of audited orchestration evidence; never a receipt."""
import re
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, Field, StrictBool, confloat, conint, validator

from .orchestrator import OrchestrationResult
from .intent_schemas import IntentTimeRange, IntentType, RecognitionSource
from .request_timing import DURATIONS
from .response_composer import safe_composer_reason, SAFE_COMPOSER_REASONS, _INCONSISTENCY_CODES

AgentName = Literal['general_agent', 'inspection_agent', 'knowledge_agent', 'perception_agent', 'technical_agent']
AgentStatus = Literal['success', 'degraded', 'clarification', 'unsupported', 'failed', 'skipped']
ToolName = Literal['get_recent_alarms', 'search_inspection_knowledge', 'segment_crack_image', 'unregistered_tool']
KnowledgeState = Literal['FOUND', 'EMPTY', 'FAILED', 'NOT_SEARCHED']


class DiagnosticModel(BaseModel):
    class Config:
        extra = 'forbid'


class ToolExecutionSummary(DiagnosticModel):
    task_id: Optional[str] = None
    agent_name: AgentName
    tool_name: ToolName
    success: StrictBool
    handler_executed: StrictBool
    cached: StrictBool
    error_code: str


class IntentDebugSummary(DiagnosticModel):
    primary: IntentType
    secondary: List[IntentType]
    recognition_source: RecognitionSource
    confidence: confloat(strict=True, ge=0, le=1, allow_inf_nan=False)


class IntentEntitySummary(DiagnosticModel):
    is_follow_up: StrictBool
    alarm_type: Optional[Literal['NORMAL', 'DANGER']]
    alarm_type_mode: Literal['unspecified', 'specific', 'all']


class QueryDebugSummary(DiagnosticModel):
    time_range: Optional[IntentTimeRange]
    alarm_type: Optional[Literal['NORMAL', 'DANGER']]
    alarm_type_mode: Literal['unspecified', 'specific', 'all']
    inherited_time: StrictBool
    inherited_type: StrictBool


class RoutingDebugSummary(DiagnosticModel):
    primary_agent: Optional[AgentName]
    supporting_agents: List[AgentName]
    supporting_origins: Dict[AgentName, Literal[
        'llm_primary', 'llm_secondary', 'context_inheritance', 'rule_fastpath',
        'rule_fallback', 'embedding_fallback', 'hybrid_fallback', 'server_realtime_guard',
        'server_private_document_scope', 'contract_prerequisite']]


Milliseconds = confloat(strict=True, ge=0, allow_inf_nan=False)


class TimingDebugSummary(DiagnosticModel):
    total_ms: Optional[Milliseconds] = None
    technical_agent_ms: Optional[Milliseconds] = None
    technical_agent_model_ms: Optional[Milliseconds] = None
    task_ms: Dict[str, Milliseconds] = Field(default_factory=dict)
    intent_ms: Optional[Milliseconds] = None
    general_agent_ms: Optional[Milliseconds] = None
    inspection_agent_ms: Optional[Milliseconds] = None
    knowledge_agent_ms: Optional[Milliseconds] = None
    perception_agent_ms: Optional[Milliseconds] = None
    general_agent_model_ms: Optional[Milliseconds] = None
    inspection_agent_model_ms: Optional[Milliseconds] = None
    knowledge_agent_model_ms: Optional[Milliseconds] = None
    perception_agent_model_ms: Optional[Milliseconds] = None
    rag_total_ms: Optional[Milliseconds] = None
    rag_rewrite_ms: Optional[Milliseconds] = None
    rag_retrieval_ms: Optional[Milliseconds] = None
    rag_rerank_ms: Optional[Milliseconds] = None
    rag_rewrite_model_ms: Optional[Milliseconds] = None
    rag_rerank_model_ms: Optional[Milliseconds] = None
    composer_remaining_ms: Optional[Milliseconds] = None
    composer_ms: Optional[Milliseconds] = None
    composer_input_chars: Optional[conint(strict=True, ge=0)] = None
    rag_rewrite_enabled: Optional[StrictBool] = None
    rag_rerank_enabled: Optional[StrictBool] = None
    rag_cached: Optional[StrictBool] = None
    rag_rewrite_succeeded: Optional[StrictBool] = None
    rag_rerank_succeeded: Optional[StrictBool] = None
    model_calls: conint(strict=True, ge=0)
    budget_model_calls: conint(strict=True, ge=0)
    model_calls_by_stage: Dict[Literal['intent','general_agent','inspection_agent','knowledge_agent',
        'perception_agent','technical_agent','composer','rag_rewrite','rag_rerank','unattributed'], conint(strict=True, ge=0)]
    incomplete_stages: List[str]

    @validator('incomplete_stages', each_item=True)
    def known_stage(cls, value):
        if value not in DURATIONS: raise ValueError('unknown timing stage')
        return value


class ComposerDebugSummary(DiagnosticModel):
    failure_stage: Optional[Literal['model_request','model_response','json_parse','schema','references',
        'summary','structured_facts','section_title','section_content','missing_parts','result_construction']]
    validation_code: Optional[str]
    section_index: Optional[conint(strict=True, ge=0, le=7)]
    fact_ref_count: Optional[conint(strict=True, ge=0)]
    source_ref_count: Optional[conint(strict=True, ge=0)]
    source_scope: Optional[Literal['no_sources','reference_only','approved_available']] = None
    model_called: StrictBool
    input_chars: Optional[conint(strict=True, ge=0)]
    output_chars: Optional[conint(strict=True, ge=0)]

    @validator('validation_code')
    def safe_code(cls, value):
        if value is not None and value not in SAFE_COMPOSER_REASONS and value not in _INCONSISTENCY_CODES:
            raise ValueError('unknown composer validation code')
        return value


class TaskDebugSummary(DiagnosticModel):
    task_id: str
    task_type: IntentType
    agent_name: AgentName
    status: AgentStatus
    depends_on: List[str]


class ChatDebugSummary(DiagnosticModel):
    tasks: List[TaskDebugSummary] = Field(default_factory=list)
    primary_agent: Optional[AgentName]
    supporting_agents: List[AgentName]
    execution_mode: Literal['single', 'parallel', 'sequential', 'clarify', 'unsupported']
    agent_statuses: Dict[AgentName, AgentStatus]
    tools_used: List[ToolName]
    tool_executions: List[ToolExecutionSummary]
    composer_mode: Literal['single', 'deterministic', 'llm', 'fallback', 'deterministic_partial']
    composer_fallback_reason: str = ''
    knowledge_state: Optional[KnowledgeState]
    intent: Optional[IntentDebugSummary] = None
    intent_entities: Optional[IntentEntitySummary] = None
    final_query: Optional[QueryDebugSummary] = None
    routing: RoutingDebugSummary
    timing: Optional[TimingDebugSummary] = None
    composer_diagnostics: Optional[ComposerDebugSummary] = None


def build_debug_summary(outcome: OrchestrationResult) -> ChatDebugSummary:
    """Copy only named diagnostic fields, never raw model/tool/user payloads.

    Unknown enum values invalidate the summary; the HTTP boundary omits it on
    failure. Error codes are identifiers, never arbitrary upstream messages.
    """
    if not isinstance(outcome, OrchestrationResult) or outcome.routing is None:
        raise ValueError('missing orchestration result')
    statuses = {}
    for item in outcome.agent_results:
        previous = statuses.get(item.agent_name)
        statuses[item.agent_name] = item.status if previous is None or previous==item.status else (
            'success' if {previous,item.status} <= {'success','skipped'} else 'degraded')
    tasks = []
    executions = []
    for event in outcome.trace:
        if event.get('event') == 'task_execution':
            tasks.append(TaskDebugSummary(**{key:event[key] for key in ('task_id','task_type','agent_name','status','depends_on')}))
        if event.get('event') == 'agent_execution' and not event.get('task_id'):
            statuses[event['agent_name']] = event['status']
        elif event.get('event') == 'tool_execution':
            code = event.get('error_code', '')
            code = code if isinstance(code, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}|', code) else 'tool_execution_error'
            executions.append(ToolExecutionSummary(
                task_id=event.get('task_id'), agent_name=event['agent_name'], tool_name=event['tool_name'],
                success=event['success'], handler_executed=event['handler_executed'],
                cached=event.get('cached', False), error_code=code))
    used = list(dict.fromkeys(item.tool_name for item in executions
                             if item.tool_name != 'unregistered_tool'
                             and (item.handler_executed or (item.cached and item.success))))
    knowledge = next((item for item in outcome.agent_results if item.agent_name == 'knowledge_agent'), None)
    state = None
    if knowledge is not None:
        state = knowledge.evidence.get('knowledge_execution', {}).get('state', 'NOT_SEARCHED')
    elif 'knowledge_agent' in statuses:
        state = 'NOT_SEARCHED'
    recognized = next((event for event in outcome.trace if event.get('event') == 'intent'), None)
    intent = (IntentDebugSummary(primary=recognized['primary_intent'], secondary=recognized['secondary_intents'],
        recognition_source=recognized['recognition_source'], confidence=recognized['confidence']) if recognized else None)
    entities = None
    if recognized and 'is_follow_up' in recognized:
        entities = IntentEntitySummary(is_follow_up=recognized['is_follow_up'],
            alarm_type=recognized['alarm_type'], alarm_type_mode=recognized['alarm_type_mode'])
    query = outcome.query_resolution
    final_query = None
    if query and query.is_query and not query.clarification:
        final_query = QueryDebugSummary(time_range=query.time_range, alarm_type=query.alarm_type,
            alarm_type_mode=query.alarm_type_mode, inherited_time=query.inherited_time,
            inherited_type=query.inherited_type)
    return ChatDebugSummary(
        tasks=tasks, intent_entities=entities, final_query=final_query,
        timing=TimingDebugSummary(**outcome.timing) if outcome.timing else None,
        composer_diagnostics=ComposerDebugSummary(**outcome.composer_diagnostics) if outcome.composer_diagnostics else None,
        intent=intent, routing=RoutingDebugSummary(primary_agent=outcome.routing.primary_agent,
            supporting_agents=list(outcome.routing.supporting_agents),
            supporting_origins=dict(outcome.routing.supporting_origins)),
        primary_agent=outcome.routing.primary_agent,
        supporting_agents=list(outcome.routing.supporting_agents),
        execution_mode=outcome.routing.mode, agent_statuses=statuses,
        tools_used=used, tool_executions=executions,
        composer_mode=outcome.composer_mode, knowledge_state=state,
        composer_fallback_reason=(safe_composer_reason(outcome.composer_fallback_reason)
                                  if outcome.composer_mode == 'fallback' else ''))
