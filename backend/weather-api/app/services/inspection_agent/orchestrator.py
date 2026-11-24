"""Registered agent contracts, audited collaboration and fact-preserving synthesis."""
import os
import logging
import json
import re
import threading
import time
from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace

from app.services.inspection_llm import complete_turn, SYSTEM_PROMPT
from .token_budget import TokenBudgetManager
from .time_ranges import now_shanghai
from .query_context import QueryResolution, requires_alarm_query, resolve_query_context
from .tool_registry import TOOLS, validate_arguments
from .tool_runtime import get_tool_runtime
from .execution import (
    MAX_MODEL_CALLS, AgentPolicy, ExecutionDependencies, execute_agent,
    KnowledgeState, KnowledgeExecution, KnowledgeExecutions, ToolContext,
    AgentLoopToolError, claims_knowledge_search, knowledge_reply_issue,
    is_query_progress, is_knowledge_progress,
)
from .agent_schemas import AgentResult, AgentTask
from .business_agents import KnowledgeAgent, InspectionAgent, PerceptionAgent, get_agent_registry
from .collaboration_resolver import CollaborationResolver
from .response_composer import ResponseComposer, ComposerInput
from .intent_recognizer import IntentRecognizer, is_pure_greeting
from .memory.manager import InspectionContext
from .request_control import OrchestrationLimits, RequestControl, RequestLimitError, model_stage
from .routing import RoutingDecision, decide_routing, resolve_routing_query, INSPECTION, KNOWLEDGE, PERCEPTION
from .scheduling import get_scheduler
from .tool_results import _collect_knowledge_sources
from .alarm_contract import TYPE_NAMES


def routing_enabled():
    return os.getenv('INSPECTION_MULTI_AGENT_ENABLED', 'true').strip().lower() == 'true'


@dataclass(frozen=True)
class OrchestrationResult:
    status: str
    content: str
    sources: list = field(default_factory=list)
    model: str = ''
    error_code: str = ''
    routing: object = None
    agent_results: tuple = ()
    trace: tuple = ()
    query_resolution: object = None
    task_state: object = None
    composer_mode: str = 'single'
    composer_fallback_reason: str = ''
    completion_diagnostics: dict = field(default_factory=dict)
    timing: dict = field(default_factory=dict)
    composer_diagnostics: dict = field(default_factory=dict)


# Private bounded diagnostics only. There is deliberately no user-facing API.
_RECENT_TRACES = deque(maxlen=64)
_TRACE_LOCK = threading.Lock()


def recent_orchestration_traces():
    with _TRACE_LOCK:
        return deepcopy(list(_RECENT_TRACES))


def _code(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}', value) else 'agent_execution_error'


def _audited_result(name, result, events):
    """Rebuild evidence from this worker's execution trace, not model claims."""
    from .execution import _evidence
    if (not isinstance(result, AgentResult) or result.agent_name != name
            or result.status not in {'success', 'degraded', 'clarification', 'unsupported', 'failed'}):
        return AgentResult(name, 'failed', '', error_code='agent_result_invalid')
    if result.status not in {'success', 'degraded'}:
        return replace(result, content='', sources=[], error_code=_code(result.error_code))
    final = next((event for event in reversed(events) if event['event'] == 'final'), None)
    if not final or final['final_answer'] != result.content or not isinstance(result.content, str) or not result.content.strip():
        return AgentResult(name, 'failed', '', error_code='agent_result_invalid')
    audit = _evidence(events)
    if name == PERCEPTION:
        from .tool_results import validate_result
        try:
            perception = [item for item in audit['tool_executions'] if item['name'] == 'segment_crack_image'
                          and item['handler_executed'] and not item.get('cached') and item['result'].get('success') is True]
            if not perception: raise ValueError('missing perception evidence')
            for item in perception: validate_result('segment_crack_image', item['result'])
            audit['perception_succeeded'] = True
        except (ValueError, KeyError, TypeError):
            return AgentResult(name, 'failed', '', error_code='segmentation_invalid_response')
    sources, chunk_ids = [], {}
    try:
        for event in audit['tool_executions']:
            if (event['name'] == 'search_inspection_knowledge'
                    and (event['handler_executed'] or event.get('cached')) and event['result'].get('success') is True):
                _collect_knowledge_sources(deepcopy(event['result']), sources, chunk_ids)
        if any(item not in sources for item in result.sources):
            raise ValueError('unverified sources')
        if name == INSPECTION:
            live = [event for event in audit['tool_executions']
                    if event['name'] == 'get_recent_alarms' and event['handler_executed']
                    and not event.get('cached') and event['result'].get('success') is True]
            audit['alarm_query_succeeded'] = False
            for event in live:
                value, args = event['result'], event['validated_arguments']
                if (type(value.get('total')) is not int or value['total'] < 0
                        or not isinstance(value.get('records'), list)
                        or type(value.get('returned_count')) is not int
                        or value['returned_count'] != len(value['records'])
                        or value['total'] < value['returned_count']
                        or (value['total'] > 0 and not value['records'])
                        or value['returned_count'] > args.get('limit', 5)
                        or any(value.get(key) != args.get(key) for key in ('type', 'start_time', 'end_time'))):
                    raise ValueError('invalid live evidence')
                audit['alarm_query_succeeded'] = True
    except (ValueError, TypeError, KeyError, AttributeError):
        return AgentResult(name, 'failed', '', error_code='agent_evidence_invalid')
    return replace(result, sources=deepcopy(result.sources), evidence=audit)


from .response_composer import _alarm_content


class AgentOrchestrator:
    def __init__(self, *, recognizer=None, limits=None, agents=None, scheduler=None, registry=None, resolver=None, composer=None):
        self.recognizer = recognizer or IntentRecognizer()
        self.limits = limits or OrchestrationLimits()
        self.registry = registry or get_agent_registry()
        self.agents = agents if agents is not None else self.registry.create_agents()
        self.resolver = resolver or CollaborationResolver(self.registry)
        self.composer = composer or ResponseComposer()
        self.scheduler = scheduler or get_scheduler()

    def run(self, message, request_id, user, token, *, context_loader, trace=None, cancel_event=None):
        """Load owned memory exactly once, then perform bounded read-only work.

        The caller owns the SQL reservation, idempotency receipt and one final
        history commit. context_loader must perform server ownership checks.
        """
        events = []
        started = time.monotonic()
        control = RequestControl(self.limits, cancel_event)
        decision, resolution, results = None, None, []
        intent = None
        worker_events = {}
        execution_times = {}
        futures = {}
        try:
            loaded = context_loader()  # SQL stays in the calling thread.
            if (not isinstance(loaded, InspectionContext) or not loaded
                    or loaded[-1].get('role') != 'user' or loaded[-1].get('content') != message):
                raise RequestLimitError('trusted_context_invalid')
            context = InspectionContext(deepcopy(list(loaded)), deepcopy(loaded.query_resolution),
                attachments=deepcopy(getattr(loaded, 'attachments', ())),
                attachment_chunks=deepcopy(getattr(loaded, 'attachment_chunks', ())),
                attachment_access=getattr(loaded, 'attachment_access', None),
                task_state=deepcopy(getattr(loaded, 'task_state', None)),
                previous_image_ids=getattr(loaded, 'previous_image_ids', ()))
            resolution = resolve_routing_query(context, message, now_shanghai())
            context.query_resolution = resolution
            def recognize():
                with control.timing.phase('intent_ms'), model_stage('intent'):
                    return self.recognizer.recognize(message, context=context, request_id=request_id)
            future = self.scheduler.submit(control, recognize)
            intent = self.scheduler.result(future, control)
            events.append({'event': 'intent', 'primary_intent': intent.primary_intent.value,
                           'secondary_intents': [item.value for item in intent.secondary_intents],
                           'confidence': intent.confidence, 'recognition_source': intent.recognition_source})
            if intent.recognition_source == 'rule_fastpath' and is_pure_greeting(message):
                # A greeting cannot revive stale alarm filters supplied by memory.
                resolution = QueryResolution(message)
                context.query_resolution = resolution
            decision = self.resolver.resolve(intent, message, resolution, context.attachments)
            diagnostics = dict(getattr(context, 'intent_diagnostics', {}))
            diagnostics.update(final_intent=intent.primary_intent.value, final_agents=list(decision.agent_names),
                clarification_reason=(diagnostics.get('clarification_reason') or decision.reason)
                if decision.mode == 'clarify' else None)
            logging.getLogger(__name__).info('inspection_routing %s', json.dumps(diagnostics, ensure_ascii=False))

            if decision.mode == 'parallel' and self.limits.max_concurrency == 1:
                decision = replace(decision, mode='sequential', reason='本次并发限制为1，独立任务顺序执行。')
            routing_trace = asdict(decision)
            routing_trace.pop('attachment_metadata', None)
            events.append({'event': 'routing', **routing_trace})
            if not decision.agent_names:
                outcome = OrchestrationResult('clarification' if decision.mode == 'clarify' else 'unsupported',
                    resolution.clarification or (decision.reason if decision.mode == 'clarify'
                                                 else '当前不支持该请求，未执行相关操作。'), routing=decision)
            else:
                def submit(name, dependency=None):
                    local_events = worker_events.setdefault(name, [])
                    from .agent_request_context import AgentRequestContext, dependency_summary
                    entities = intent.entities.dict(exclude_none=True)
                    entities['attachment_ids'] = [item['id'] for item in context.attachments]
                    if resolution.is_query:
                        entities.update(time_range=resolution.time_range, alarm_type=resolution.alarm_type)
                    request_context = AgentRequestContext(message, intent.primary_intent.value,
                        tuple(item.value for item in intent.secondary_intents), entities, context,
                        self.registry.profiles[name], dependency_summary(dependency or {}), decision.agent_names)
                    task = AgentTask(knowledge_only=name == KNOWLEDGE and (decision.requires_alarm or decision.requires_perception),
                                     inspection_only=name == INSPECTION and len(decision.agent_names) > 1,
                                     dependency_evidence=dependency or {}, request_context=request_context,
                                     task_type=dict(decision.task_intents).get(name, ''),
                                     required_evidence=tuple(dict(decision.task_intents).get(before, '')
                                         for before, after in decision.dependencies if after == name))
                    def work():
                        execution_times.setdefault(name, {})['started_ms'] = round((time.monotonic() - started) * 1000, 3)
                        try:
                            with model_stage(name):
                                return self.agents[name].run(context, request_id, user, token, local_events, task=task)
                        finally:
                            execution_times[name]['finished_ms'] = round((time.monotonic() - started) * 1000, 3)
                    return self.scheduler.submit(control, work)

                pending = list(decision.agent_names)
                completed = {}
                while pending:
                    ready = [name for name in pending if all(before in completed
                             for before, after in decision.dependencies if after == name)]
                    if not ready: raise RequestLimitError('orchestration_dependency_cycle')
                    if decision.mode != 'parallel' and not decision.dependencies: ready = ready[:1]
                    ready = ready[:self.limits.max_concurrency]
                    futures = {}
                    for name in ready:
                        predecessors = [completed[before] for before, after in decision.dependencies if after == name]
                        if any(item.status not in {'success', 'degraded'} or not (
                                item.evidence.get('alarm_query_succeeded') or item.evidence.get('perception_succeeded')
                                or item.sources or any(execution.get('result', {}).get('success') is True
                                    and (execution.get('handler_executed') or execution.get('cached'))
                                    for execution in item.evidence.get('tool_executions', [])))
                                for item in predecessors):
                            completed[name] = AgentResult(name, 'failed', '', error_code='dependency_failed')
                            continue
                        dependency = {'alarm_queries': [], 'perception_results': [], 'verified_results': []}
                        for predecessor in predecessors:
                            dependency['verified_results'].append({'agent_name': predecessor.agent_name,
                                'task_type': dict(decision.task_intents).get(predecessor.agent_name, ''),
                                'tool_results': [execution['result'] for execution in predecessor.evidence.get('tool_executions', [])
                                    if execution.get('result', {}).get('success') is True
                                    and (execution.get('handler_executed') or execution.get('cached'))]})
                            for execution in predecessor.evidence.get('tool_executions', []):
                                if execution['name'] == 'get_recent_alarms' and execution.get('alarm_query_succeeded'):
                                    dependency['alarm_queries'].append(execution['result'])
                                if execution['name'] == 'segment_crack_image' and execution['result'].get('success') is True:
                                    dependency['perception_results'].append(execution['result'])
                        futures[name] = submit(name, dependency)
                    for name, future in futures.items():
                        try:
                            raw = self.scheduler.result(future, control)
                            audited = _audited_result(name, raw, worker_events[name])
                        except RequestLimitError:
                            raise
                        except Exception:
                            audited = AgentResult(name, 'failed', '', error_code='agent_execution_error')
                        from .agent_profile import ContractViolation
                        try:
                            self.registry.profiles[name].output_contract.validate(audited, name)
                        except ContractViolation as failure:
                            audited = AgentResult(name, 'failed', '', error_code=failure.code)
                        completed[name] = audited
                        results = [completed[item] for item in decision.agent_names if item in completed]
                    pending = [name for name in pending if name not in completed]
                    results = [completed[name] for name in decision.agent_names if name in completed]
                outcome = self._compose(decision, results, message=message)
                if len(results) > 1:
                    data = ComposerInput.from_audited(message, decision, results)
                    try:
                        base_outcome = outcome
                        def compose():
                            if not any(item.status in {'success', 'degraded'} for item in results):
                                return self.composer.compose(data, base_outcome, control)
                            control.timing.value('composer_remaining_ms', round(control.remaining()*1000, 3))
                            with control.timing.phase('composer_ms'), model_stage('composer'):
                                return self.composer.compose(data, base_outcome, control)
                        future = self.scheduler.submit(control, compose)
                        outcome = self.scheduler.result(future, control)
                    except RequestLimitError as failure:
                        outcome = replace(outcome, composer_mode='fallback', composer_fallback_reason=failure.code)

        except RequestLimitError as error:
            known = {item.agent_name for item in results}
            for name, future in futures.items():
                if name not in known and future.done() and not future.cancelled():
                    try:
                        result = _audited_result(name, future.result(timeout=0), worker_events.get(name, []))
                        results.append(result)
                    except Exception:
                        pass
            if decision and any(item.status in {'success', 'degraded'} for item in results):
                completed = {item.agent_name for item in results}
                results.extend(AgentResult(name, 'failed', '', error_code=error.code)
                               for name in decision.agent_names if name not in completed)
                outcome = self._compose(decision, results, message=message)
                if error.code == 'orchestration_cancelled':
                    outcome = replace(outcome, content='请求已取消；以下仅保留取消前已核实的结果。\n\n' + outcome.content,
                                      error_code=error.code, composer_mode='deterministic_partial')
            else:
                message_text = ('本次请求已取消，未继续执行业务操作。' if error.code == 'orchestration_cancelled'
                                else '本次任务未能在执行限额内完成，请重试。')
                outcome = OrchestrationResult('failed', message_text, error_code=error.code,
                                              routing=decision, agent_results=tuple(results))
        except Exception:
            outcome = OrchestrationResult('failed', '巡检任务处理失败，无法取得有效结果，请重试。',
                                          error_code='orchestration_error', routing=decision, agent_results=tuple(results))
        finally:
            control.close()  # Late worker completions cannot launch more work or write memory.
        for name in dict.fromkeys([*(decision.agent_names if decision else ()), *worker_events]):
            local = worker_events.get(name, [])
            result = next((item for item in results if item.agent_name == name), None)
            events.append({'event': 'agent_execution', 'agent_name': name,
                           'status': ('skipped' if result and result.error_code == 'dependency_failed'
                                      else result.status if result else 'failed'),
                           **execution_times.get(name, {}),
                           'error_code': (_code(result.error_code) if result.error_code else '') if result else outcome.error_code})
            for item in list(local):
                if item['event'] == 'knowledge_tool_selection':
                    events.append(deepcopy(item))
                if item['event'] == 'tool':
                    events.append({'event': 'tool_execution', 'agent_name': name,
                        'tool_name': item['name'] if item['name'] in TOOLS else 'unregistered_tool',
                        'success': item['result'].get('success') is True,
                        'handler_executed': item['handler_executed'], 'cached': item.get('cached', False),
                        'error_code': _code(item['result'].get('code')) if item['result'].get('success') is not True else ''})
        events.append({'event': 'composer', 'mode': outcome.composer_mode, 'fallback_reason': outcome.composer_fallback_reason,
                       'completion': deepcopy(outcome.completion_diagnostics)})
        events.append({'event': 'collaboration', 'primary_intent': intent.primary_intent.value if intent else None,
            'secondary_intents': [item.value for item in intent.secondary_intents] if intent else [],
            'primary_agent': decision.primary_agent if decision else None,
            'supporting_agents': list(decision.supporting_agents) if decision else [],
            'collaboration_reason': decision.collaboration_reason if decision else '',
            'execution_mode': decision.mode if decision else '',
            'agents_status': {item.agent_name: item.status for item in results},
            'composer_mode': outcome.composer_mode, 'final_status': outcome.status})
        events.append({'event': 'final_result', 'status': outcome.status, 'error_code': outcome.error_code,
                       'model_calls': control.model_calls, 'sources_count': len(outcome.sources),
                       'duration_ms': round((time.monotonic() - started) * 1000, 3)})
        safe_trace = tuple(deepcopy(events))
        if trace is not None:
            trace.extend(deepcopy(events))
        with _TRACE_LOCK:
            _RECENT_TRACES.append(safe_trace)
        from .task_context import execution_state
        return replace(outcome, trace=safe_trace, query_resolution=resolution, task_state=execution_state(outcome, intent, message),
            composer_diagnostics=control.timing.composer_snapshot(failed=outcome.composer_mode == 'fallback', reason=outcome.composer_fallback_reason),
            timing=control.timing.snapshot(total_ms=events[-1]['duration_ms'], budget_calls=control.model_calls,
                                           request_started=started, agent_times=execution_times))

    @staticmethod
    def _compose(decision, results, *, message=''):
        from .response_composer import deterministic_compose
        return deterministic_compose(decision, results, message)


def run_agent(messages, request_id, user, token, trace=None, source_collector=None):
    # Preserve the public tuple/error/source collector contract and legacy
    # dependency seams. All execution now lives in the shared implementation.
    result = execute_agent(
        messages, request_id, user, token,
        AgentPolicy('inspection_compat', tuple(name for name in TOOLS if name in {'get_recent_alarms', 'search_inspection_knowledge'})),
        dependencies=ExecutionDependencies(complete_turn, TokenBudgetManager,
                                           get_tool_runtime, now_shanghai, TOOLS, SYSTEM_PROMPT),
        trace=trace, raise_errors=True)
    if source_collector is not None and result.evidence['knowledge_execution']['executions']:
        source_collector[:] = result.sources
    return result.content, result.model
