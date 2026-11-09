"""Feature-gated orchestration alongside the unchanged legacy entry contract."""
import os
import logging
import json
import re
import threading
from collections import deque
from copy import deepcopy
from dataclasses import asdict, dataclass, field, replace

from app.services.inspection_llm import complete_turn, SYSTEM_PROMPT
from .token_budget import TokenBudgetManager
from .time_ranges import now_shanghai
from .query_context import requires_alarm_query, resolve_query_context
from .tool_registry import TOOLS, validate_arguments
from .tool_runtime import get_tool_runtime
from .execution import (
    MAX_MODEL_CALLS, AgentPolicy, ExecutionDependencies, execute_agent,
    KnowledgeState, KnowledgeExecution, KnowledgeExecutions, ToolContext,
    AgentLoopToolError, claims_knowledge_search, knowledge_reply_issue,
    is_query_progress, is_knowledge_progress,
)
from .agent_schemas import AgentResult, AgentTask
from .business_agents import KnowledgeAgent, InspectionAgent, PerceptionAgent
from .intent_recognizer import IntentRecognizer
from .memory.manager import InspectionContext
from .request_control import OrchestrationLimits, RequestControl, RequestLimitError
from .routing import RoutingDecision, decide_routing, resolve_routing_query, INSPECTION, KNOWLEDGE, PERCEPTION
from .scheduling import get_scheduler
from .tool_results import _collect_knowledge_sources
from .alarm_contract import TYPE_NAMES


def routing_enabled():
    return os.getenv('INSPECTION_MULTI_AGENT_ENABLED', '').strip().lower() == 'true'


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
    if (name == KNOWLEDGE and not sources and re.search(
            r'(?:根据|依据).{0,8}(?:SOP|项目规范)|(?:已核实|已生效|正式).{0,6}SOP', result.content, re.I)):
        return AgentResult(name, 'failed', '', error_code='knowledge_provenance_invalid', evidence=audit)
    return replace(result, sources=deepcopy(result.sources), evidence=audit)


def _alarm_content(inspection):
    """Render verified numbers/units directly; model prose cannot change them."""
    value = next(item['result'] for item in reversed(inspection.evidence['tool_executions'])
                 if item['name'] == 'get_recent_alarms' and item.get('alarm_query_succeeded'))
    kind = TYPE_NAMES.get(value.get('type'), '裂缝')
    lines = []
    if value.get('default_time_range_applied'):
        lines.append('您希望查询哪个时间范围？当前已按最近7天查询。')
    lines.append('查询范围：' + value['start_time'] + ' 至 ' + value['end_time'] + '（Asia/Shanghai）。')
    lines.append('共查询到' + str(value['total']) + '条' + kind + '告警。')
    for record in value['records']:
        fields = ['ID=' + str(record['id']), TYPE_NAMES.get(record.get('type_code'), kind), record['createTime']]
        if record.get('location_desc') is not None:
            fields.append('位置描述：' + record['location_desc'])
        if record.get('distance_m') is not None:
            fields.append('距巡检起点' + str(record['distance_m']) + '米')
        for key, label in (('min_width_px', '最小宽度'), ('max_width_px', '最大宽度'), ('avg_width_px', '平均宽度')):
            if key in record:
                fields.append(label + ('未知' if record[key] is None else str(record[key]) + 'px'))
        lines.append('；'.join(fields))
    if value['returned_count'] < value['total']:
        lines.append('本页返回' + str(value['returned_count']) + '条明细，总数以上述查询结果为准。')
    return '\n'.join(lines)


class AgentOrchestrator:
    def __init__(self, *, recognizer=None, limits=None, agents=None, scheduler=None):
        self.recognizer = recognizer or IntentRecognizer()
        self.limits = limits or OrchestrationLimits()
        self.agents = agents or {KNOWLEDGE: KnowledgeAgent(), INSPECTION: InspectionAgent(), PERCEPTION: PerceptionAgent()}
        self.scheduler = scheduler or get_scheduler()

    def run(self, message, request_id, user, token, *, context_loader, trace=None):
        """Load owned memory exactly once, then perform bounded read-only work.

        The caller owns the SQL reservation, idempotency receipt and one final
        history commit. context_loader must perform server ownership checks.
        """
        events = []
        control = RequestControl(self.limits)
        decision, resolution, results = None, None, []
        intent = None
        worker_events = {}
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
            future = self.scheduler.submit(control, lambda: self.recognizer.recognize(
                message, context=context, request_id=request_id))
            intent = self.scheduler.result(future, control)
            events.append({'event': 'intent', 'primary_intent': intent.primary_intent.value,
                           'secondary_intents': [item.value for item in intent.secondary_intents],
                           'confidence': intent.confidence, 'recognition_source': intent.recognition_source})
            decision = decide_routing(intent, message, resolution, context.attachments)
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
                    task = AgentTask(knowledge_only=name == KNOWLEDGE and (decision.requires_alarm or decision.requires_perception),
                                     inspection_only=name == INSPECTION and len(decision.agent_names) > 1,
                                     dependency_evidence=dependency or {})
                    return self.scheduler.submit(control, lambda: self.agents[name].run(
                        context, request_id, user, token, local_events, task=task))

                if decision.mode == 'parallel':
                    futures = {name: submit(name) for name in decision.agent_names}
                    for name, future in futures.items():
                        result = self.scheduler.result(future, control)
                        results.append(_audited_result(name, result, worker_events[name]))
                else:
                    dependency = None
                    for name in decision.agent_names:
                        if decision.dependencies and results and (
                                results[0].status not in {'success', 'degraded'}
                                or not (results[0].evidence.get('alarm_query_succeeded') or results[0].evidence.get('perception_succeeded'))):
                            results.append(AgentResult(name, 'failed', '', error_code='dependency_failed'))
                            break
                        result = self.scheduler.result(submit(name, dependency), control)
                        audited = _audited_result(name, result, worker_events[name])
                        results.append(audited)
                        if decision.dependencies:
                            dependency = {'alarm_queries': [item['result'] for item in audited.evidence.get('tool_executions', [])
                                if item['name'] == 'get_recent_alarms' and item.get('alarm_query_succeeded')]}
                            dependency['perception_results'] = [item['result'] for item in audited.evidence.get('tool_executions', [])
                                if item['name'] == 'segment_crack_image' and item['result'].get('success') is True]
                outcome = self._compose(decision, results, message=message)
        except RequestLimitError as error:
            if decision and any(item.agent_name == INSPECTION and item.status in {'success', 'degraded'}
                                and item.evidence.get('alarm_query_succeeded') for item in results):
                completed = {item.agent_name for item in results}
                results.extend(AgentResult(name, 'failed', '', error_code=error.code)
                               for name in decision.agent_names if name not in completed)
                outcome = self._compose(decision, results, message=message)
            else:
                outcome = OrchestrationResult('failed', '本次任务未能在执行限额内完成，请重试。', error_code=error.code,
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
                           'error_code': (_code(result.error_code) if result.error_code else '') if result else outcome.error_code})
            for item in list(local):
                if item['event'] == 'tool':
                    events.append({'event': 'tool_execution', 'agent_name': name,
                        'tool_name': item['name'] if item['name'] in TOOLS else 'unregistered_tool',
                        'success': item['result'].get('success') is True,
                        'handler_executed': item['handler_executed'], 'cached': item.get('cached', False),
                        'error_code': _code(item['result'].get('code')) if item['result'].get('success') is not True else ''})
        events.append({'event': 'final_result', 'status': outcome.status, 'error_code': outcome.error_code,
                       'model_calls': control.model_calls, 'sources_count': len(outcome.sources)})
        safe_trace = tuple(deepcopy(events))
        if trace is not None:
            trace.extend(deepcopy(events))
        with _TRACE_LOCK:
            _RECENT_TRACES.append(safe_trace)
        from .task_context import execution_state
        return replace(outcome, trace=safe_trace, query_resolution=resolution, task_state=execution_state(outcome, intent, message))

    @staticmethod
    def _compose(decision, results, *, message=''):
        by_name = {item.agent_name: item for item in results}
        inspection = by_name.get(INSPECTION)
        perception = by_name.get(PERCEPTION)
        if decision.requires_alarm and (not inspection or inspection.status not in {'success', 'degraded'}
                                       or not inspection.evidence.get('alarm_query_succeeded')):
            return OrchestrationResult('failed', '实时告警查询未完成，无法报告数量或明细，请重试。',
                error_code='alarm_query_incomplete', routing=decision, agent_results=tuple(results))
        if decision.requires_perception and (not perception or perception.status not in {'success', 'degraded'}
                                             or not perception.evidence.get('perception_succeeded')):
            return OrchestrationResult('failed', 'SegMAN 能力当前不可用，未取得可信分割结果；不能判断裂缝或报告宽度。',
                error_code='segmentation_unavailable', routing=decision, agent_results=tuple(results))
        if not any(item.status in {'success', 'degraded'} for item in results):
            return OrchestrationResult('failed', '任务处理失败，未能取得有效结果，请重试。',
                error_code=results[0].error_code if results else 'agent_execution_error',
                routing=decision, agent_results=tuple(results))
        sections, sources, degraded = [], [], False
        for result in results:
            if result.status not in {'success', 'degraded'}:
                sections.append('知识部分处理失败，未能核实项目资料；无法提供该部分结果。')
                degraded = True
                continue
            content = _alarm_content(result) if result.agent_name == INSPECTION and decision.requires_alarm else result.content
            if result.agent_name == PERCEPTION:
                item = next(item['result'] for item in reversed(result.evidence['tool_executions'])
                            if item['name'] == 'segment_crack_image' and item['result'].get('success') is True)
                metrics = item['metrics']
                from .perception_report import render_report
                content = render_report(metrics, result.content, message)
            if result.agent_name == KNOWLEDGE and decision.requires_alarm and re.search(
                    r'(?:告警|裂缝).{0,12}\d+\s*条|\d+\s*条.{0,8}(?:告警|裂缝)', content):
                sections.append('知识部分包含未经独立核实的告警统计，已略去；项目处置建议未能核实。')
                degraded = True
                continue
            if result.status == 'degraded':
                degraded = True
            sections.append(content)
            for source in result.sources:
                if source not in sources and len(sources) < 5:
                    sources.append(source)
        if not sections:
            return OrchestrationResult('failed', '任务未完成，请重试。', error_code='agent_execution_error', routing=decision)
        if decision.unsupported_intents:
            sections.append('部分请求尚未接入对应工具，未执行这些操作。')
            degraded = True
        return OrchestrationResult('degraded' if degraded else 'success', '\n\n'.join(sections), sources,
            '+'.join(dict.fromkeys(item.model for item in results if item.model)),
            'partial_failure' if degraded else '', decision, tuple(results))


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
