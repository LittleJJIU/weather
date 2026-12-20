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
# `requires_alarm_query` remains re-exported for the legacy compatibility API;
# the normal planner path does not use it as semantic authority.
from .query_context import (QueryResolution, merge_query_context, requires_alarm_query,
                            resolve_query_context, upgrade_legacy_intent)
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


def failure_http_status(code):
    if code in {'orchestration_timeout','model_timeout'}: return 504
    if code in {'model_unavailable','model_config_error','model_busy','model_tools_unavailable'}: return 503
    if code=='model_request_rejected': return 422
    return 502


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
    execution_plan: object = None
    task_results: tuple = ()
    user_message: str = ''
    retryable: bool = False
    completion_status: str = 'completed'


# Private bounded diagnostics only. There is deliberately no user-facing API.
_RECENT_TRACES = deque(maxlen=64)
_TRACE_LOCK = threading.Lock()


def recent_orchestration_traces():
    with _TRACE_LOCK:
        return deepcopy(list(_RECENT_TRACES))


def _code(value):
    return value if isinstance(value, str) and re.fullmatch(r'[a-z][a-z0-9_]{0,63}', value) else 'agent_execution_error'


def _audited_result(name, result, events, *, task_type=''):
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
    if task_type == 'perception_query' or (not task_type and name == PERCEPTION):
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
        if task_type == 'alarm_query' or (not task_type and name == INSPECTION):
            live = [event for event in audit['tool_executions']
                    if event['name'] == 'get_recent_alarms' and event['handler_executed']
                    and not event.get('cached') and event['result'].get('success') is True]
            if not live: raise ValueError('missing live evidence')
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
        from .execution_planner import ExecutionPlanner
        from .execution import default_dependencies
        self.planner = resolver if hasattr(resolver, 'plan') else ExecutionPlanner(self.registry, getattr(resolver, 'tools', None))
        self.scheduler = scheduler or get_scheduler()

    def run(self, message, request_id, user, token, *, context_loader, trace=None, cancel_event=None):
        from .agent_schemas import TaskResult
        from .execution_plan import ExecutionPlan, TECHNICAL_TOOL_MAP, thaw
        from .task_audit import audit_technical
        from .agent_profile import ContractViolation
        from .request_control import request_scope
        events, worker_events, task_times, futures, completed, receipts = [], {}, {}, {}, {}, {}
        started = time.monotonic()
        control = RequestControl(self.limits, cancel_event)
        intent, decision, resolution, plan = None, None, None, ExecutionPlan()
        context = None
        composition_pending = False
        def failed(task, code, status='failed'):
            return TaskResult(task.agent_name, status, '', error_code=code, task_id=task.task_id, task_type=task.task_type)
        def audit(task, raw):
            if task.agent_name == 'technical_agent':
                if not isinstance(raw, TaskResult) or raw.task_id != task.task_id or raw.task_type != task.task_type or raw.agent_name != task.agent_name:
                    return failed(task, 'agent_result_invalid')
                if raw.status not in {'success','degraded'}: return raw
                try: value = audit_technical(task, receipts.get(task.task_id, ()))
                except (ValueError, TypeError, KeyError): return failed(task, 'technical_evidence_invalid')
            else:
                value = TaskResult.from_agent(task, _audited_result(task.agent_name, raw, worker_events[task.task_id], task_type=task.task_type))
            try:
                self.registry.profiles[task.agent_name].output_contract.validate(value, task.agent_name, task)
            except ContractViolation as error:
                return failed(task, error.code)
            return value
        def dependency_for(task):
            result = {'alarm_queries': [], 'perception_results': [], 'verified_results': []}
            for ref in task.depends_on:
                predecessor = completed[ref]
                audited = predecessor.as_agent()
                tools = [item['result'] for item in audited.evidence.get('tool_executions', ())
                         if item.get('result',{}).get('success') is True and (item.get('handler_executed') or item.get('cached'))]
                result['verified_results'].append({'task_id': ref, 'agent_name': predecessor.agent_name,
                    'task_type': predecessor.task_type, 'tool_results': tools})
                for item in audited.evidence.get('tool_executions', ()):
                    if item['name']=='get_recent_alarms' and audited.evidence.get('alarm_query_succeeded'):
                        result['alarm_queries'].append(item['result'])
                    if item['name']=='segment_crack_image' and audited.evidence.get('perception_succeeded'):
                        result['perception_results'].append(item['result'])
            return result
        def submit(task):
            from .agent_request_context import AgentRequestContext, dependency_summary
            dependency = dependency_for(task)
            entities = intent.entities.dict(exclude_none=True)
            from .answer_evidence import EvidenceLedger
            dependency_data = ComposerInput.from_audited(message, decision, [completed[ref] for ref in task.depends_on])
            catalog = EvidenceLedger.build(dependency_data).presentation_catalog()
            packet = AgentRequestContext(message, intent.primary_intent.value, tuple(v.value for v in intent.secondary_intents),
                entities, context, self.registry.profiles[task.agent_name], dependency_summary(dependency),
                tuple(dict.fromkeys(item.agent_name for item in plan.tasks)), task.task_id, task.task_type, catalog)
            assignment = AgentTask(knowledge_only=task.agent_name==KNOWLEDGE and any(t.tool_name for t in plan.tasks),
                dependency_evidence=dependency, task_type=task.task_type,
                required_evidence=tuple(next(t.task_type for t in plan.tasks if t.task_id==ref) for ref in task.depends_on),
                request_context=packet, structured_output=task.agent_name==KNOWLEDGE)
            local = worker_events.setdefault(task.task_id, [])
            receipt = receipts.setdefault(task.task_id, [])
            def work():
                task_times.setdefault(task.task_id,{})['started_ms'] = round((time.monotonic()-started)*1000,3)
                try:
                    with model_stage(task.agent_name):
                        if task.agent_name=='technical_agent':
                            return self.agents[task.agent_name].run(context, request_id, user, token, local, task=task, receipts=receipt,
                                dependencies=ExecutionDependencies(complete_turn, TokenBudgetManager, get_tool_runtime, now_shanghai, self.planner.tools, SYSTEM_PROMPT))
                        return self.agents[task.agent_name].run(context, request_id, user, token, local, task=assignment)
                finally:
                    task_times[task.task_id]['finished_ms'] = round((time.monotonic()-started)*1000,3)
            return self.scheduler.submit(control, work)
        def compose(*, force_deterministic=False):
            nonlocal composition_pending
            control.timing.value('composer_remaining_ms', round(control.remaining()*1000,3))
            ordered = tuple(completed[task.task_id] for task in plan.tasks if task.task_id in completed)
            active_plan = replace(plan, composition_mode='deterministic') if force_deterministic else plan
            def process():
                with request_scope(control), control.timing.phase('composer_ms'), model_stage('composer'):
                    return self.composer.process(active_plan, ordered, control, message=message, decision=decision)
            natural = [result for result in ordered if result.agent_name!='technical_agent'
                       and result.status in {'success','degraded'} and result.content.strip()]
            if active_plan.composition_mode=='synthesis' and len(natural)>=2:
                composition_pending=True
                return self.scheduler.result(self.scheduler.submit(control,process),control)
            return process()
        try:
            loaded = context_loader()
            if (not isinstance(loaded, InspectionContext) or not loaded or loaded[-1].get('role')!='user'
                    or loaded[-1].get('content')!=message): raise RequestLimitError('trusted_context_invalid')
            context = InspectionContext(deepcopy(list(loaded)), deepcopy(loaded.query_resolution),
                attachments=deepcopy(getattr(loaded,'attachments',())), attachment_chunks=deepcopy(getattr(loaded,'attachment_chunks',())),
                attachment_access=getattr(loaded,'attachment_access',None), task_state=deepcopy(getattr(loaded,'task_state',None)),
                previous_image_ids=getattr(loaded,'previous_image_ids',()),
                previous_query_resolution=deepcopy(getattr(loaded,'previous_query_resolution',None)))
            reference_time = now_shanghai()
            def recognize():
                with control.timing.phase('intent_ms'), model_stage('intent'):
                    return self.recognizer.recognize(message, context=context, request_id=request_id, now=reference_time)
            intent = self.scheduler.result(self.scheduler.submit(control,recognize),control)
            previous = getattr(context,'previous_query_resolution',None)
            intent = upgrade_legacy_intent(intent, message, previous, reference_time)
            if intent.recognition_source == 'llm':
                resolution = merge_query_context(intent, message, previous, reference_time)
            elif intent.recognition_source == 'rule_fastpath' and is_pure_greeting(message):
                resolution = QueryResolution(message)
            else:
                # Deterministic parsing is a bounded outage/input fallback, not
                # the normal semantic authority.
                resolution = resolve_query_context([{'role':'user','content':message}], reference_time, previous=previous)
            context.query_resolution = resolution
            recognized_entities = intent.entities
            if resolution.is_query:
                entity_values = intent.entities.dict()
                entity_values.update(
                    time_range=resolution.time_range,
                    alarm_type=resolution.alarm_type,
                    alarm_type_mode=resolution.alarm_type_mode,
                    inherited_time=resolution.inherited_time,
                    inherited_type=resolution.inherited_type,
                )
                intent = intent.copy(update={'entities': type(intent.entities)(**entity_values)})
            events.append({'event':'intent','primary_intent':intent.primary_intent.value,
                'secondary_intents':[v.value for v in intent.secondary_intents], 'confidence':intent.confidence,
                'recognition_source':intent.recognition_source,
                'is_follow_up':recognized_entities.is_follow_up,
                'alarm_type':recognized_entities.alarm_type,
                'alarm_type_mode':recognized_entities.alarm_type_mode})
            plan = self.planner.plan(intent,message,resolution,context.attachments)
            decision = self.planner.routing_projection(plan,intent)
            diagnostics = dict(getattr(context, 'intent_diagnostics', {}))
            diagnostics.update(final_intent=intent.primary_intent.value, final_agents=list(decision.agent_names),
                clarification_reason=(diagnostics.get('clarification_reason') or decision.reason) if decision.mode=='clarify' else None)
            logging.getLogger(__name__).info('inspection_routing %s', json.dumps(diagnostics, ensure_ascii=False))
            if decision.mode=='parallel' and self.limits.max_concurrency==1:
                decision=replace(decision,mode='sequential',reason='独立任务按本轮并发限额顺序执行。')
            events.append({'event':'execution_plan', **plan.summary()})
            route = asdict(decision);route.pop('attachment_metadata',None)
            events.append({'event':'routing',**route})
            if not plan.tasks:
                public_status = 'clarification' if decision.mode=='clarify' else 'unsupported'
                outcome=OrchestrationResult(public_status,
                    plan.clarification or '当前请求没有已接入的能力，未执行相关操作。',
                    model='inspection-context-resolver', routing=decision, composer_mode='deterministic',
                    completion_status=public_status)
            else:
                while len(completed)<len(plan.tasks):
                    control.check()
                    ready=[task for task in plan.tasks if task.task_id not in completed and set(task.depends_on)<=completed.keys()]
                    if not ready: raise RequestLimitError('orchestration_dependency_cycle')
                    futures={}
                    for task in ready[:self.limits.max_concurrency]:
                        predecessors=[completed[ref] for ref in task.depends_on]
                        if any(item.status not in {'success','degraded'} for item in predecessors):
                            completed[task.task_id]=failed(task,'dependency_failed');continue
                        actual_facts={fact.get('fact_type') for item in predecessors for fact in item.evidence.get('verified_facts',())}
                        if task.required_fact_types and not set(task.required_fact_types)<=actual_facts:
                            completed[task.task_id]=failed(task,'dependency_failed');continue
                        if task.condition=='alarm_nonempty':
                            alarms=[fact for item in predecessors for fact in item.evidence.get('verified_facts',()) if fact.get('fact_type')=='alarm_result']
                            if not alarms or alarms[0]['data']['total']<=0:
                                completed[task.task_id]=failed(task,'condition_not_met','skipped');continue
                        futures[task.task_id]=(task,submit(task))
                    for task_id,(task,future) in futures.items():
                        try: completed[task_id]=audit(task,self.scheduler.result(future,control))
                        except RequestLimitError: raise
                        except Exception: completed[task_id]=failed(task,'agent_execution_error')
                outcome=compose()
        except RequestLimitError as error:
            for task_id,(task,future) in futures.items():
                if task_id not in completed and future.done() and not future.cancelled():
                    try: completed[task_id]=audit(task,future.result(timeout=0))
                    except Exception: pass
            for task in plan.tasks:
                if task.task_id not in completed: completed[task.task_id]=failed(task,error.code)
            if any(item.status in {'success','degraded'} for item in completed.values()):
                outcome=compose(force_deterministic=True)
                outcome=replace(outcome,composer_mode='fallback' if composition_pending else 'deterministic_partial',
                    composer_fallback_reason=error.code if composition_pending else '',error_code=error.code,
                    content=('请求已取消；以下仅保留取消前已核实的结果。\n\n' if error.code=='orchestration_cancelled' else '')+outcome.content)
            else:
                outcome=OrchestrationResult('failed','本次请求已取消，未继续执行业务操作。' if error.code=='orchestration_cancelled'
                    else '本次任务未能在执行限额内完成，请重试。',error_code=error.code,routing=decision,
                    agent_results=tuple(completed.values()),composer_mode='deterministic_partial')
        except Exception:
            outcome=OrchestrationResult('failed','巡检任务处理失败，无法取得有效结果，请重试。',error_code='orchestration_error',routing=decision,
                                        agent_results=tuple(completed.values()),composer_mode='deterministic_partial')
        finally:
            control.close()
        results=outcome.agent_results
        agent_times={}
        for task in plan.tasks:
            result=next((item for item in results if getattr(item,'task_id','')==task.task_id),completed.get(task.task_id))
            span=dict(task_times.get(task.task_id,{}))
            if span:
                aggregate=agent_times.setdefault(task.agent_name,dict(span))
                aggregate['started_ms']=min(aggregate['started_ms'],span['started_ms'])
                if 'finished_ms' in span: aggregate['finished_ms']=max(aggregate.get('finished_ms',0),span['finished_ms'])
            events.append({'event':'task_execution','task_id':task.task_id,'task_type':task.task_type,'agent_name':task.agent_name,
                'status':result.status if result else 'failed','depends_on':list(task.depends_on),**span,
                'error_code':_code(result.error_code) if result and result.error_code else ''})
            events.append({'event':'agent_execution','task_id':task.task_id,'agent_name':task.agent_name,
                'status':result.status if result else 'failed',**span,'error_code':_code(result.error_code) if result and result.error_code else ''})
            for event in list(worker_events.get(task.task_id,())):
                if event.get('event')=='knowledge_tool_selection':events.append(deepcopy(event))
                if event.get('event')=='tool':
                    events.append({'event':'tool_execution','task_id':task.task_id,'agent_name':task.agent_name,
                        'tool_name':event['name'] if event['name'] in self.planner.tools else 'unregistered_tool',
                        'success':event['result'].get('success') is True,'handler_executed':event['handler_executed'],
                        'cached':event.get('cached',False),'error_code':_code(event['result'].get('code')) if event['result'].get('success') is not True else ''})
        events.append({'event':'composer','mode':outcome.composer_mode,'fallback_reason':outcome.composer_fallback_reason,
                       'completion_status':outcome.completion_status,
                       'completion':deepcopy(outcome.completion_diagnostics)})
        events.append({'event':'collaboration','primary_intent':intent.primary_intent.value if intent else None,
            'secondary_intents':[v.value for v in intent.secondary_intents] if intent else [],
            'primary_agent':decision.primary_agent if decision else None,'supporting_agents':list(decision.supporting_agents) if decision else [],
            'collaboration_reason':decision.collaboration_reason if decision else '', 'execution_mode':decision.mode if decision else '',
            'agents_status':{name: ('failed' if any(r.status=='failed' for r in results if r.agent_name==name) else 'degraded' if any(r.status=='degraded' for r in results if r.agent_name==name) else 'success') for name in dict.fromkeys(r.agent_name for r in results)},'composer_mode':outcome.composer_mode,'final_status':outcome.status})
        events.append({'event':'final_result','status':outcome.status,'completion_status':outcome.completion_status,
                       'error_code':outcome.error_code,'model_calls':control.model_calls,
                       'sources_count':len(outcome.sources),'duration_ms':round((time.monotonic()-started)*1000,3)})
        safe_trace=tuple(deepcopy(events))
        if trace is not None:trace.extend(deepcopy(events))
        with _TRACE_LOCK:_RECENT_TRACES.append(safe_trace)
        from .task_context import execution_state
        return replace(outcome,trace=safe_trace,query_resolution=resolution,execution_plan=plan,task_results=tuple(results),
            task_state=execution_state(outcome,intent,message),
            composer_diagnostics=control.timing.composer_snapshot(failed=outcome.composer_mode=='fallback',reason=outcome.composer_fallback_reason),
            timing=control.timing.snapshot(total_ms=events[-1]['duration_ms'],budget_calls=control.model_calls,
                                           request_started=started,agent_times=agent_times,task_times=task_times))

    @staticmethod
    def _compose(decision, results, *, message=''):
        from .response_composer import deterministic_compose
        return deterministic_compose(decision, results, message)


def run_legacy_agent(messages, request_id, user, token, trace=None, source_collector=None, cancel_event=None):
    # Explicit deprecated adapter for standalone loop callers and protocol tests.
    # HTTP chat uses run_agent below, which always invokes the task engine.
    from .request_control import request_scope
    control = RequestControl(OrchestrationLimits(), cancel_event)
    with request_scope(control):
        result = execute_agent(
            messages, request_id, user, token,
            AgentPolicy('inspection_compat', tuple(name for name in TOOLS if name in {'get_recent_alarms', 'search_inspection_knowledge'})),
            dependencies=ExecutionDependencies(complete_turn, TokenBudgetManager,
                                               get_tool_runtime, now_shanghai, TOOLS, SYSTEM_PROMPT),
            trace=trace, raise_errors=True)
    if source_collector is not None and result.evidence['knowledge_execution']['executions']:
        source_collector[:] = result.sources
    return result.content, result.model


# Coordinator reuses the one recognizer; it has no independent model loop.
CoordinatorAgent = AgentOrchestrator


def run_agent(messages, request_id, user, token, trace=None, source_collector=None, cancel_event=None):
    """Non-multi-agent API compatibility; execution still uses the task engine."""
    context = messages if isinstance(messages, InspectionContext) else InspectionContext(deepcopy(list(messages)), None)
    message = context[-1]['content'] if context else ''
    outcome = AgentOrchestrator().run(message, request_id, user, token,
        context_loader=lambda: context, trace=trace, cancel_event=cancel_event)
    if outcome.status == 'failed':
        from app.services.inspection_llm import fail
        code = outcome.error_code or 'orchestration_error'
        status = failure_http_status(code)
        fail(status, code, outcome.content, request_id)
    context.query_resolution = outcome.query_resolution
    context.orchestration_outcome = outcome
    if source_collector is not None and any(item.evidence.get('knowledge_execution',{}).get('executions') for item in outcome.task_results):
        source_collector[:] = outcome.sources
    model = outcome.model or ('inspection-context-resolver' if outcome.status=='clarification' else '')
    return outcome.content, model
