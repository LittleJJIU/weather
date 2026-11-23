"""HTTP-only projection of audited orchestration evidence; never a receipt."""
import re
from typing import Dict, List, Literal, Optional

from pydantic import BaseModel, StrictBool, confloat

from .orchestrator import OrchestrationResult
from .intent_schemas import IntentType, RecognitionSource
from .response_composer import safe_composer_reason

AgentName = Literal['general_agent', 'inspection_agent', 'knowledge_agent', 'perception_agent']
AgentStatus = Literal['success', 'degraded', 'clarification', 'unsupported', 'failed', 'skipped']
ToolName = Literal['get_recent_alarms', 'search_inspection_knowledge', 'segment_crack_image', 'unregistered_tool']
KnowledgeState = Literal['FOUND', 'EMPTY', 'FAILED', 'NOT_SEARCHED']


class DiagnosticModel(BaseModel):
    class Config:
        extra = 'forbid'


class ToolExecutionSummary(DiagnosticModel):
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


class RoutingDebugSummary(DiagnosticModel):
    primary_agent: Optional[AgentName]
    supporting_agents: List[AgentName]
    supporting_origins: Dict[AgentName, Literal[
        'llm_primary', 'llm_secondary', 'context_inheritance', 'rule_fastpath',
        'rule_fallback', 'server_realtime_guard', 'server_private_document_scope', 'contract_prerequisite']]


class ChatDebugSummary(DiagnosticModel):
    primary_agent: Optional[AgentName]
    supporting_agents: List[AgentName]
    execution_mode: Literal['single', 'parallel', 'sequential', 'clarify', 'unsupported']
    agent_statuses: Dict[AgentName, AgentStatus]
    tools_used: List[ToolName]
    tool_executions: List[ToolExecutionSummary]
    composer_mode: Literal['single', 'llm', 'fallback', 'deterministic_partial']
    composer_fallback_reason: str = ''
    knowledge_state: Optional[KnowledgeState]
    intent: Optional[IntentDebugSummary] = None
    routing: RoutingDebugSummary


def build_debug_summary(outcome: OrchestrationResult) -> ChatDebugSummary:
    """Copy only named diagnostic fields, never raw model/tool/user payloads.

    Unknown enum values invalidate the summary; the HTTP boundary omits it on
    failure. Error codes are identifiers, never arbitrary upstream messages.
    """
    if not isinstance(outcome, OrchestrationResult) or outcome.routing is None:
        raise ValueError('missing orchestration result')
    statuses = {item.agent_name: item.status for item in outcome.agent_results}
    executions = []
    for event in outcome.trace:
        if event.get('event') == 'agent_execution':
            statuses[event['agent_name']] = event['status']
        elif event.get('event') == 'tool_execution':
            code = event.get('error_code', '')
            code = code if isinstance(code, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}|', code) else 'tool_execution_error'
            executions.append(ToolExecutionSummary(
                agent_name=event['agent_name'], tool_name=event['tool_name'],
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
    return ChatDebugSummary(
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
