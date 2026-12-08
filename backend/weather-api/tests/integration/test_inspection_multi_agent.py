"""Actual shared loops/runtime, bounded orchestration and authenticated SQL API."""
import copy
import json
import threading
import time
import unittest
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from unittest.mock import MagicMock, patch

from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.business_agents import TechnicalAgent as InspectionAgent, KnowledgeAgent
from app.services.inspection_agent.intent_recognizer import IntentRecognizer
from app.services.inspection_agent.prompts import GENERAL_SYSTEM_PROMPT, INSPECTION_SYSTEM_PROMPT
from app.services.inspection_agent.request_control import (
    OrchestrationLimits, RequestControl, request_scope, reserve_model_call, bounded_timeout,
)
from app.services.inspection_agent.routing import GENERAL, KNOWLEDGE, TECHNICAL as INSPECTION
from app.services.inspection_agent.scheduling import OrchestrationScheduler
from app.services.inspection_agent.tool_registry import ALARM_TOOL, KNOWLEDGE_TOOL
from app.services.inspection_agent.tools.knowledge import KnowledgeToolError
from tests.integration.test_inspection_agent_rag_tool import PassBudget, knowledge_result
from tests.integration.test_inspection_agent_tools import NOW, USER, call, final
from tests.unit.test_inspection_routing import intent, context_for

COMPOUND = '最近三天危险告警有多少，同时解释裂缝分割原理'
ALARM_ANSWER = '最近三天有4条危险裂缝告警。'
GENERAL_ADVICE = '项目 SOP 未能核实。一般可安排专业人员复核。'


def alarm_result(args):
    return {'success': True, 'source': 'synthetic-not-production', **args,
            'total': 4, 'returned_count': 1, 'records': [
                {'id': 1, 'type_code': args.get('type') or 'DANGER', 'createTime': args['end_time']}]}


class MultiAgentTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.runtime = install_runtime(self)
        self.alarm = MagicMock(side_effect=lambda _context, args: alarm_result(args))
        self.knowledge = MagicMock(return_value=knowledge_result())
        self.registry = {ALARM_TOOL.name: replace(ALARM_TOOL, handler=self.alarm),
                         KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=self.knowledge, cache_ttl=0)}
        for mock in (patch.object(execution, 'get_tool_runtime', return_value=self.runtime),
                     patch.object(execution, 'TOOLS', self.registry),
                     patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()),
                     patch.object(execution, 'now_shanghai', return_value=NOW),
                     patch.object(orchestrator, 'now_shanghai', return_value=NOW)):
            mock.start()
            self.addCleanup(mock.stop)
        self.requests = []
        self.context_ids = []
        from app.services.inspection_agent.response_composer import ResponseComposer
        composer = ResponseComposer(lambda *a, **k: (_ for _ in ()).throw(AssertionError('unexpected synthesis')))
        mock = patch.object(orchestrator, 'ResponseComposer', return_value=composer)
        mock.start(); self.addCleanup(mock.stop)

    def run_chain(self, question, queues, recognized=None, *, limits=None, context=None, agents=None, model_hook=None):
        queues = {key: deque(value) for key, value in queues.items()}
        lock = threading.Lock()
        self.requests = []

        def complete(messages, request_id, **kwargs):
            name = (INSPECTION if kwargs['system_prompt'] == INSPECTION_SYSTEM_PROMPT else
                    GENERAL if kwargs['system_prompt'] == GENERAL_SYSTEM_PROMPT else KNOWLEDGE)
            with lock:
                self.requests.append((name, copy.deepcopy(list(messages))))
                reply = queues[name].popleft()
            if model_hook:
                model_hook(name, messages)
            if isinstance(reply, Exception):
                raise reply
            return reply, 'fixture-qwen'

        def recognize(message, **kwargs):
            reserve_model_call()
            self.context_ids.append(id(kwargs['context']))
            return recognized or intent('alarm_query', ['knowledge_query'])

        loader = MagicMock(return_value=context or context_for(question))
        recognizer = MagicMock(spec=IntentRecognizer)
        recognizer.recognize.side_effect = recognize
        with patch.object(execution, 'complete_turn', side_effect=complete):
            result = orchestrator.AgentOrchestrator(recognizer=recognizer, limits=limits, agents=agents).run(
                question, 'multi-test', USER, 'private-test-token', context_loader=loader)
        loader.assert_called_once_with()
        return result

    @staticmethod
    def knowledge_call(ident='k1'):
        return call('{"query":"巡检SOP"}', KNOWLEDGE_TOOL.name, ident)

    def test_single_chat_runs_only_general(self):
        result = self.run_chain('你好', {GENERAL: [final('你好')]}, intent('general_chat'))
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.content, '你好')
        self.assertEqual([name for name, _ in self.requests], [GENERAL])
        self.alarm.assert_not_called()
        self.assertEqual(result.trace[-1]['model_calls'], 2)

    def test_single_alarm_intent_requires_real_success(self):
        result = self.run_chain('最近三天危险告警有多少',
            {INSPECTION: [call(), final(ALARM_ANSWER)]}, intent('alarm_query'))
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.routing.agent_names, (INSPECTION,))
        self.assertTrue(result.agent_results[0].evidence['verified_facts'])
        self.alarm.assert_called_once()

    def test_parallel_tasks_share_one_context_and_real_sources(self):
        raw = knowledge_result()
        raw['chunks'][0]['content'] = '可提供人工复核建议。'
        self.knowledge.return_value = raw
        barrier = threading.Barrier(2)
        seen_contexts = []

        class ObservedKnowledge(KnowledgeAgent):
            def run(inner, context, *args, **kwargs):
                seen_contexts.append(id(context))
                return super().run(context, *args, **kwargs)

        class ObservedInspection(InspectionAgent):
            def run(inner, context, *args, **kwargs):
                seen_contexts.append(id(context))
                return super().run(context, *args, **kwargs)

        original_alarm = self.alarm.side_effect
        def synchronized_alarm(context, args):
            barrier.wait(timeout=2)
            return original_alarm(context,args)
        self.alarm.side_effect = synchronized_alarm

        def rendezvous(name, messages):
            if not any(item.get('role') == 'tool' for item in messages):
                barrier.wait(timeout=2)

        context = context_for(COMPOUND)
        original = copy.deepcopy(context)
        result = self.run_chain(COMPOUND, {
            INSPECTION: [call(), final(ALARM_ANSWER)],
            KNOWLEDGE: [self.knowledge_call(), final('根据本轮资料，可提供人工复核建议。')]},
            context=context, agents={KNOWLEDGE: ObservedKnowledge(), INSPECTION: ObservedInspection()},
            model_hook=rendezvous)
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.routing.mode, 'parallel')
        self.assertEqual(len(set([*seen_contexts, *self.context_ids])), 1)
        self.assertEqual(context, original)
        self.assertEqual(len(result.sources), 1)
        self.assertIn('4条危险裂缝告警', result.content)
        self.assertEqual(result.trace[-1]['model_calls'], 3)
        self.assertEqual({item['event'] for item in result.trace}, {
            'intent', 'routing', 'execution_plan', 'task_execution', 'agent_execution', 'tool_execution', 'composer', 'collaboration', 'final_result', 'knowledge_tool_selection'})

    def test_dependent_task_waits_and_receives_only_fresh_audited_evidence(self):
        alarm_finished = threading.Event()
        captured = []
        question = '先查询最近三天危险告警，再根据查询结果逐条说明 SOP 处置建议'

        def hook(name, messages):
            if self.alarm.called: alarm_finished.set()
            if name == KNOWLEDGE:
                self.assertTrue(alarm_finished.is_set())
                tasks = [item['content'] for item in messages if getattr(item, 'kind', '') == 'agent_task']
                captured.extend(tasks)

        result = self.run_chain(question, {
            INSPECTION: [call(), final(ALARM_ANSWER)], KNOWLEDGE: [final(GENERAL_ADVICE)]}, model_hook=hook)
        self.assertEqual(result.status, 'degraded')
        self.assertIn('项目处置要求尚未核实', result.content)
        self.assertEqual(result.routing.mode, 'sequential')
        self.assertIn('"total": 4', captured[0])
        self.assertNotIn('synthetic-not-production', captured[0])
        self.assertIn('verified_dependency_results', captured[0])
        self.assertEqual([name for name, _ in self.requests], [KNOWLEDGE])

    def test_dependent_task_is_skipped_when_alarm_fails(self):
        self.alarm.side_effect = None
        self.alarm.return_value = {'success': False, 'code': 'alarm_forbidden'}
        result = self.run_chain('先查询最近三天告警，再根据查询结果逐条说明 SOP', {
            INSPECTION: [call(), final('历史有9999条'), final('没有告警')], KNOWLEDGE: []})
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'alarm_forbidden')
        self.assertEqual(result.agent_results[-1].error_code, 'dependency_failed')
        self.assertNotIn('9999', result.content)
        self.knowledge.assert_not_called()

    def test_parallel_alarm_failure_preserves_successful_rag_without_faking_alarm(self):
        raw = knowledge_result()
        raw['chunks'][0]['content'] = '先人工复核。'
        self.knowledge.return_value = raw
        self.alarm.side_effect = None
        self.alarm.return_value = {'success': False, 'code': 'alarm_timeout'}
        result = self.run_chain(COMPOUND, {
            INSPECTION: [call(), final('有9999条'), final('没有告警')],
            KNOWLEDGE: [self.knowledge_call(), final('根据资料先人工复核。')]})
        self.assertEqual(result.status, 'degraded')
        self.assertEqual(result.error_code, 'alarm_timeout')
        self.assertNotIn('9999', result.content)
        self.assertEqual(len(result.sources), 1)
        self.assertIn('根据资料先人工复核', result.content)

    def test_rag_failure_is_disclosed_degradation_and_keeps_real_alarm(self):
        self.knowledge.side_effect = KnowledgeToolError('knowledge_unavailable', '知识库不可用')
        result = self.run_chain(COMPOUND, {
            INSPECTION: [call(), final(ALARM_ANSWER)],
            KNOWLEDGE: [self.knowledge_call(), final('知识库不可用，未能核实项目资料。一般建议人工复核。')]})
        self.assertEqual(result.status, 'degraded')
        self.assertEqual(result.error_code, 'knowledge_unavailable')
        self.assertIn('4条危险裂缝告警', result.content)
        self.assertIn('未能核实', result.content)
        self.assertEqual(result.sources, [])
        self.assertEqual(result.agent_results[1].status, 'degraded')
        self.assertEqual(result.agent_results[1].evidence['knowledge_execution']['state'], 'FAILED')

    def test_failed_knowledge_agent_is_not_relabeled_as_success(self):
        result = self.run_chain(COMPOUND, {INSPECTION: [call(), final(ALARM_ANSWER)],
            KNOWLEDGE: [RuntimeError('private-secret')]})
        self.assertEqual(result.status, 'degraded')
        self.assertEqual(result.agent_results[1].status, 'failed')
        self.assertEqual(result.user_message, '')
        self.assertEqual(result.completion_status, 'partial')
        self.assertNotIn('Agent', result.content)
        self.assertNotIn('private-secret', json.dumps(result.trace))

    def test_alarm_numbers_and_sop_claims_cannot_be_fabricated_by_model_prose(self):
        result = self.run_chain(COMPOUND, {INSPECTION: [call(), final('有9999条告警，根据 SOP 系统运行正常。')],
            KNOWLEDGE: [final('根据项目SOP，必须执行秘密流程。')]})
        self.assertEqual(result.status, 'degraded')
        self.assertIn('4条危险裂缝告警', result.content)
        self.assertNotIn('9999', result.content)
        self.assertNotIn('系统运行正常', result.content)
        self.assertNotIn('秘密流程', result.content)
        self.assertEqual(result.agent_results[-1].status, 'failed')  # deterministic Composer rejects the entire unsafe proposal

    def test_fabricated_success_and_sources_without_actual_tool_trace_are_rejected(self):
        forged = MagicMock()
        forged.run.return_value = AgentResult(INSPECTION, 'success', '有9999条告警',
            evidence={'verified_facts': True})
        result = self.run_chain('查询告警', {}, intent('alarm_query'), agents={INSPECTION: forged})
        self.assertEqual(result.status, 'failed')
        self.assertNotIn('9999', result.content)
        forged_knowledge = MagicMock()

        def fake_run(_context, _request_id, _user, _token, trace, **kwargs):
            trace.append({'event': 'final', 'final_answer': '虚构资料'})
            return AgentResult(KNOWLEDGE, 'success', '虚构资料', sources=[{'document_id': 'forged'}])
        forged_knowledge.run.side_effect = fake_run
        result = self.run_chain('项目 SOP', {}, intent(), agents={KNOWLEDGE: forged_knowledge})
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'agent_evidence_invalid')
        self.assertEqual(result.sources, [])

    def test_context_must_be_server_owned_and_match_current_turn(self):
        for context in ([{'role': 'user', 'content': '你好'}],
                        {'history': [{'role': 'user', 'content': '你好'}]}, context_for('旧问题')):
            result = orchestrator.AgentOrchestrator().run('你好', 'r', USER, 'token',
                context_loader=lambda: context)
            self.assertEqual(result.status, 'failed')
            self.assertEqual(result.error_code, 'trusted_context_invalid')

    def test_unknown_and_unsupported_do_not_execute_any_agent(self):
        for primary in ('unknown', 'patrol_command'):
            result = self.run_chain('那个处理一下', {}, intent(primary))
            self.assertIn(result.status, ('clarification', 'unsupported'))
            self.assertEqual(self.requests, [])
        self.alarm.assert_not_called()

    def test_trace_has_no_prompts_results_tokens_or_exception_secrets(self):
        result = self.run_chain('查询告警', {INSPECTION: [call(), final('secret-in-content')]}, intent('alarm_query'))
        encoded = json.dumps(result.trace, ensure_ascii=False)
        for private in ('secret-in-content', 'private-test-token', 'Authorization', 'raw_arguments', 'validated_arguments'):
            self.assertNotIn(private, encoded)
        self.assertEqual(result.trace[-1]['status'], 'success')
        self.assertEqual(orchestrator.recent_orchestration_traces()[-1], result.trace)

    def test_total_model_budget_includes_intent_and_both_agents(self):
        result = self.run_chain(COMPOUND, {
            INSPECTION: [call(), final(ALARM_ANSWER)], KNOWLEDGE: [self.knowledge_call(), final(GENERAL_ADVICE)]},
            limits=OrchestrationLimits(max_model_calls=2, max_concurrency=1))
        self.assertEqual(result.trace[-1]['model_calls'], 2)
        self.assertEqual(len(self.requests), 1)
        self.assertEqual(result.status, 'degraded')
        self.assertEqual(result.agent_results[1].error_code, 'orchestration_model_limit')
        self.knowledge.assert_called_once()

    def test_per_agent_maximum_and_global_maximum_are_both_bounded(self):
        result = self.run_chain(COMPOUND, {
            INSPECTION: [call(ident='a1'), call(ident='a2'), call(ident='a3')],
            KNOWLEDGE: [self.knowledge_call('k1'), self.knowledge_call('k2'), self.knowledge_call('k3')]})
        self.assertEqual(result.trace[-1]['model_calls'], 4)
        self.assertEqual(self.alarm.call_count, 1)
        self.assertEqual(self.knowledge.call_count, 2)
        self.assertEqual(result.status, 'degraded')

    def test_timeout_returns_without_waiting_for_stuck_worker_and_stops_further_tools(self):
        started, release = threading.Event(), threading.Event()

        def block(name, messages):
            started.set()
            release.wait(timeout=2)
        self.alarm.side_effect = lambda *args: (block(None,None), alarm_result(args[1]))[1]
        before = time.monotonic()
        try:
            result = self.run_chain('查询告警', {INSPECTION: [call(), final(ALARM_ANSWER)]}, intent('alarm_query'),
                limits=OrchestrationLimits(timeout_seconds=0.08), model_hook=block)
            self.assertLess(time.monotonic() - before, 0.8)
            self.assertTrue(started.is_set())
            self.assertEqual(result.error_code, 'orchestration_timeout')
            self.assertEqual(result.status, 'failed')
        finally:
            release.set()
        # Drain the bounded scheduler with a following request, rather than a sleep.
        self.run_chain('你好', {GENERAL: [final('你好')]}, intent('general_chat'))
        self.alarm.assert_called_once()

    def test_no_agent_success_yields_failed_not_degraded(self):
        result = self.run_chain('你好', {GENERAL: [RuntimeError('secret')]}, intent('general_chat'))
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.error_code, 'agent_execution_error')

    def test_knowledge_timeout_can_degrade_after_verified_alarm_completion(self):
        release = threading.Event()
        def block(name, messages):
            if name == KNOWLEDGE:
                release.wait(timeout=2)
        try:
            result = self.run_chain(COMPOUND, {INSPECTION: [call(), final(ALARM_ANSWER)],
                KNOWLEDGE: [final(GENERAL_ADVICE)]}, limits=OrchestrationLimits(timeout_seconds=0.15), model_hook=block)
            self.assertEqual(result.status, 'degraded')
            self.assertIn('4条危险裂缝告警', result.content)
            self.assertEqual(result.agent_results[-1].error_code, 'orchestration_timeout')
        finally:
            release.set()

    def test_scheduler_has_bounded_running_capacity_and_no_unbounded_queue(self):
        from app.services.inspection_agent.request_control import RequestLimitError
        scheduler = OrchestrationScheduler()
        release, both_started = threading.Event(), threading.Barrier(3)
        def work():
            both_started.wait(timeout=2)
            release.wait(timeout=2)
        control = RequestControl(OrchestrationLimits(timeout_seconds=2))
        futures = []
        try:
            futures = [scheduler.submit(control, work) for _ in range(2)]
            both_started.wait(timeout=2)
            with self.assertRaises(RequestLimitError):
                scheduler.submit(RequestControl(OrchestrationLimits(timeout_seconds=0.03)), lambda: None)
            self.assertEqual(len(scheduler._pool._threads), 2)
        finally:
            release.set()
            for future in futures:
                future.result(timeout=2)
            scheduler._pool.shutdown(wait=True)

    def test_clamped_transport_timeout_and_context_scope_reset(self):
        default = (3, 100)
        with request_scope(RequestControl(OrchestrationLimits(timeout_seconds=0.1))):
            bounded = bounded_timeout(default)
            self.assertLessEqual(max(bounded), 0.1)
        self.assertEqual(bounded_timeout(default), default)


class RoutingPersistenceTest(unittest.TestCase):
    def setUp(self):
        import tests.integration.test_inspection_conversations as fixtures
        self.fixture = fixtures.InspectionConversationsTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def run_api(self, *, alarm_failure=False, question='你好', recognized=None, queues=None, request_id='route-id', ident=None, extra=None):
        from app.api.v1 import inspection_agent as api
        original = api.InspectionMemoryManager.get_context
        recognizer = MagicMock()
        recognizer.recognize.return_value = recognized or intent('general_chat')
        coordinator = orchestrator.AgentOrchestrator(recognizer=recognizer)
        scripts = {name: deque(replies) for name, replies in (queues or {GENERAL: [final('最终回复')]}).items()}

        def complete(messages, request_id, **kwargs):
            name = (INSPECTION if kwargs['system_prompt'] == INSPECTION_SYSTEM_PROMPT else
                    GENERAL if kwargs['system_prompt'] == GENERAL_SYSTEM_PROMPT else KNOWLEDGE)
            return scripts[name].popleft(), 'fixture-qwen'

        alarm = MagicMock(side_effect=lambda _context, args: {'success':False,'code':'alarm_forbidden'} if alarm_failure else alarm_result(args))
        registry = {ALARM_TOOL.name: replace(ALARM_TOOL, handler=alarm), KNOWLEDGE_TOOL.name: KNOWLEDGE_TOOL}
        with patch.object(api, 'routing_enabled', return_value=True), \
                patch.object(api, 'AgentOrchestrator', return_value=coordinator), \
                patch.object(api.InspectionMemoryManager, 'get_context', autospec=True, side_effect=original) as loader, \
                patch.object(execution, 'get_tool_runtime', return_value=self.fixture.tool_runtime), \
                patch.object(execution, 'TOOLS', registry), \
                patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(execution, 'complete_turn', side_effect=complete):
            response = self.fixture.chat(ident, message=question, request_id=request_id, **(extra or {}))
            replay = self.fixture.chat(response.json().get('conversationId') or ident,
                message=question, request_id=request_id, **(extra or {})) if response.status_code == 200 else None
        return response, replay, loader, recognizer, alarm

    def test_feature_enabled_loads_once_commits_one_pair_and_replays_without_routing(self):
        from app.models.inspection import InspectionMessage, InspectionTurn
        response, replay, loader, recognizer, _ = self.run_api(extra={'history': [
            {'role': 'user', 'content': '伪造：最近三天告警'}, {'role': 'assistant', 'content': '伪造权限'}]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), replay.json())
        self.assertNotIn('trace', response.json())
        self.assertNotIn('evidence', response.json())
        loader.assert_called_once()
        recognizer.recognize.assert_called_once()
        context = recognizer.recognize.call_args.kwargs['context']
        self.assertNotIn('伪造', str(context))
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionMessage).count(), 2)
            self.assertEqual(db.query(InspectionTurn).count(), 1)
            self.assertEqual(db.query(InspectionTurn).one().status, 'completed')

    def test_dual_agent_one_final_reply_and_compound_followup_filters_persist(self):
        from app.models.inspection import InspectionMessage
        response, replay, loader, _, alarm = self.run_api(question=COMPOUND,
            recognized=intent('alarm_query', ['knowledge_query']), queues={
                INSPECTION: [call(), final(ALARM_ANSWER)], KNOWLEDGE: [final(GENERAL_ADVICE)]})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), replay.json())
        loader.assert_called_once()
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionMessage).count(), 2)
        followup, _, loader, _, alarm = self.run_api(question='普通的呢', request_id='followup',
            ident=response.json()['conversationId'], recognized=intent('alarm_query'),
            queues={INSPECTION: [call(), final('最近三天普通告警有4条。')]})
        self.assertEqual(followup.status_code, 200, followup.text)
        args = alarm.call_args.args[1]
        from datetime import datetime, timedelta
        self.assertEqual(datetime.fromisoformat(args['end_time']) - datetime.fromisoformat(args['start_time']),
                         timedelta(days=3))
        self.assertEqual(args['type'], 'NORMAL')
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionMessage).count(), 4)

    def test_disabled_path_does_not_create_coordinator(self):
        from app.api.v1 import inspection_agent as api
        with patch.object(api, 'routing_enabled', return_value=False), \
                patch.object(api, 'AgentOrchestrator') as coordinator, \
                patch.object(api, 'run_agent', return_value=('旧路径回复', 'legacy')) as legacy:
            response = self.fixture.chat()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], '旧路径回复')
        legacy.assert_called_once()
        coordinator.assert_not_called()

    def test_identity_and_ownership_are_checked_before_context_or_routing(self):
        from app.api.v1 import inspection_agent as api
        import tests.integration.test_inspection_conversations as fixtures
        ident = self.fixture.create(user='b')
        with patch.object(api, 'AgentOrchestrator') as coordinator, \
                patch.object(api, 'routing_enabled', return_value=True):
            denied = self.fixture.chat(ident)
            anonymous = self.fixture.client.post(fixtures.ROOT + '/chat',
                json={'message': '查询告警', 'clientRequestId': 'unauth'})
        self.assertEqual(denied.status_code, 404)
        self.assertEqual(anonymous.status_code, 401)
        coordinator.assert_not_called()

    def test_alarm_failure_preserves_failed_turn_contract_without_fabricated_messages(self):
        from app.models.inspection import InspectionMessage, InspectionTurn
        ident = self.fixture.create()
        response, _, loader, _, alarm = self.run_api(ident=ident, question='最近三天告警有多少',
            recognized=intent('alarm_query'), alarm_failure=True, queues={INSPECTION: [final('有9999条')] * 3})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()['detail']['code'], 'alarm_forbidden')
        self.assertNotIn('9999', response.text)
        loader.assert_called_once()
        alarm.assert_called_once()
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionMessage).count(), 0)
            self.assertEqual(db.query(InspectionTurn).one().status, 'failed')

    def test_concurrent_same_request_id_never_launches_duplicate_routing(self):
        from app.api.v1 import inspection_agent as api
        from app.models.inspection import InspectionMessage, InspectionTurn
        ident = self.fixture.create()
        entered, release = threading.Event(), threading.Event()
        recognizer = MagicMock()
        recognizer.recognize.return_value = intent('general_chat')
        coordinator = orchestrator.AgentOrchestrator(recognizer=recognizer)
        def complete(*args, **kwargs):
            entered.set()
            release.wait(timeout=4)
            return final('唯一最终回复'), 'fixture-qwen'
        with patch.object(api, 'routing_enabled', return_value=True), \
                patch.object(api, 'AgentOrchestrator', return_value=coordinator), \
                patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(execution, 'complete_turn', side_effect=complete) as model, \
                ThreadPoolExecutor(max_workers=1) as caller:
            first = caller.submit(self.fixture.chat, ident, request_id='concurrent-route')
            try:
                self.assertTrue(entered.wait(timeout=3))
                second = self.fixture.chat(ident, request_id='concurrent-route')
                self.assertEqual(second.status_code, 409)
            finally:
                release.set()
            completed = first.result(timeout=4)
            replay = self.fixture.chat(ident, request_id='concurrent-route')
        self.assertEqual(completed.status_code, 200, completed.text)
        self.assertEqual(completed.json(), replay.json())
        model.assert_called_once()
        recognizer.recognize.assert_called_once()
        with self.fixture.sessions() as db:
            self.assertEqual(db.query(InspectionMessage).count(), 2)
            self.assertEqual(db.query(InspectionTurn).count(), 1)


if __name__ == '__main__':
    unittest.main()
