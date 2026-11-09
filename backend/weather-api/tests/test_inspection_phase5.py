"""Executable contracts, dependency failures, composition and fixed-corpus quality."""
import json
from dataclasses import FrozenInstanceError, replace
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.services.inspection_agent.agent_profile import (AgentProfile, AgentRegistry, ContractViolation,
    InputContract, OutputContract)
from app.services.inspection_agent.agent_schemas import AgentResult, AgentTask
from app.services.inspection_agent.business_agents import get_agent_registry, KnowledgeAgent, InspectionAgent, PerceptionAgent
from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits, request_scope
from app.services.inspection_agent.response_composer import ComposerInput, ResponseComposer
from app.services.inspection_agent.routing import RoutingDecision
from inspection_phase5_fixtures import FlowFixture, IMAGE
from test_inspection_routing import intent, context_for
from test_inspection_agent_tools import USER
from test_inspection_agent_rag_tool import PassBudget


class ProfileContractTest(unittest.TestCase):
    def test_all_profiles_are_complete_immutable_and_enforce_actual_scope(self):
        registry = get_agent_registry()
        self.assertEqual(set(registry.profiles), {'knowledge_agent', 'inspection_agent', 'perception_agent'})
        for agent in (KnowledgeAgent(), InspectionAgent(), PerceptionAgent()):
            profile = agent.profile
            self.assertTrue(profile.role and profile.mission and profile.workflow and profile.handoff_conditions)
            self.assertIs(agent.policy.profile, profile)
            self.assertEqual(agent.policy.allowed_tools, profile.tool_scope)
            with self.assertRaises(FrozenInstanceError): profile.tool_scope = ('exec_shell',)
        with self.assertRaises(TypeError): registry.profiles['forged'] = registry.profiles['knowledge_agent']
        with self.assertRaises(FrozenInstanceError): registry.profiles = {}
        with self.assertRaises(ValueError): InputContract(['mutable'])

    def test_registration_is_extensible_without_mutating_live_registry(self):
        registry = get_agent_registry()
        original = registry.profiles['knowledge_agent']
        profile = replace(original, name='report_agent', role='巡检报告',
                          input_contract=InputContract(('report_query',), prerequisites=('alarm_query',)))
        extended = registry.with_agent(profile, lambda: None)
        self.assertNotIn('report_query', registry.intents)
        self.assertEqual(extended.intents['report_query'], 'report_agent')
        with self.assertRaises(ValueError): extended.with_agent(profile, lambda: None)

    def test_bad_type_dependencies_identity_and_attachment_fail_before_model(self):
        agent = KnowledgeAgent()
        for task, user in [(AgentTask(task_type='patrol_command'), USER),
                           (AgentTask(task_type='knowledge_query', required_evidence=('alarm_query',)), USER),
                           (AgentTask(task_type='knowledge_query'), SimpleNamespace(id=None))]:
            with patch.object(execution, 'complete_turn') as model:
                result = agent.run(context_for('解释原理'), 'contract', user, 'token', task=task)
            self.assertEqual(result.status, 'failed'); model.assert_not_called()
        with patch.object(execution, 'complete_turn') as model:
            result = PerceptionAgent().run(context_for('检测图片'), 'contract', USER, 'token', task=AgentTask(task_type='perception_query'))
        self.assertEqual(result.error_code, 'agent_attachment_invalid'); model.assert_not_called()

    def test_policy_cannot_add_tools_even_if_model_claims_permission(self):
        policy = replace(KnowledgeAgent.policy, allowed_tools=('search_inspection_knowledge', 'get_recent_alarms'))
        with patch.object(execution, 'complete_turn') as model:
            result = execution.execute_agent(context_for('查询告警'), 'contract', USER, 'token', policy)
        self.assertEqual(result.error_code, 'agent_tool_scope_invalid'); model.assert_not_called()

    def test_live_result_and_citations_have_output_contracts(self):
        for name, tool in [('inspection_agent', 'get_recent_alarms'), ('perception_agent', 'segment_crack_image')]:
            forged = AgentResult(name, 'success', '假的成功', evidence={'tool_executions': []})
            with self.assertRaises(ContractViolation):
                OutputContract(requires_live_tool=tool).validate(forged, name, AgentTask(task_type='validated'))
        with self.assertRaises(ContractViolation):
            OutputContract().validate(AgentResult('knowledge_agent', 'success', '答案', sources=[{'chunk_id': 'fake'}]), 'knowledge_agent')

    def test_missing_prerequisite_or_cycle_never_runs_consumer(self):
        registry = get_agent_registry()
        base = registry.profiles['knowledge_agent']
        altered = replace(base, input_contract=replace(base.input_contract, prerequisites=('report_query',)))
        extended = AgentRegistry([(altered if name == base.name else profile, registry.factories[name])
                                  for name, profile in registry.profiles.items()])
        decision = CollaborationResolver(extended).resolve(intent('knowledge_query'), '解释原理', context_for('解释原理').query_resolution)
        self.assertEqual(decision.mode, 'unsupported'); self.assertEqual(decision.agent_names, ())
        altered = replace(base, input_contract=replace(base.input_contract, prerequisites=('knowledge_query',)))
        cyclic = AgentRegistry([(altered if name == base.name else profile, registry.factories[name])
                                for name, profile in registry.profiles.items()])
        self.assertEqual(CollaborationResolver(cyclic).resolve(intent(), '解释原理', context_for('解释原理').query_resolution).mode, 'unsupported')


class ComposerContractTest(unittest.TestCase):
    def inputs(self):
        knowledge = AgentResult('knowledge_agent', 'success', '检查标记边界。', evidence={'knowledge_execution': {'state': 'NOT_SEARCHED'}})
        second = AgentResult('knowledge_agent', 'success', '保留复测记录。', evidence={'knowledge_execution': {'state': 'NOT_SEARCHED'}})
        # Immutable fact text simulates deterministic rendering AFTER audit. The
        # model receives references and cannot rewrite even an arbitrary number.
        base = orchestrator.OrchestrationResult('success', '已验证事实：17 条；4.50 px。\n\n检查标记边界。', agent_results=(knowledge, second))
        data = ComposerInput('结合结果说明', 'knowledge_agent', ('knowledge_agent',),
                             (knowledge, second), ({'total': 17, 'max_width_px': 4.5},), (), (('knowledge_agent', 'success'),))
        return data, base

    def test_valid_organization_preserves_all_immutable_facts_and_never_offers_tools(self):
        data, base = self.inputs()
        def complete(messages, *_args, **kwargs):
            self.assertNotIn('tools', kwargs)
            payload = json.loads(messages[0]['content'])
            self.assertEqual(payload['verified_facts'][0]['total'], 17)
            return {'content': json.dumps({'sections': [{'title': '结果', 'blocks': list(payload['blocks'])}]})}, 'mock'
        control = RequestControl(OrchestrationLimits())
        result = ResponseComposer(complete).compose(data, base, control)
        self.assertEqual(result.composer_mode, 'llm')
        self.assertIn('17 条；4.50 px', result.content)
        self.assertEqual(control.model_calls, 1)

    def test_new_numbers_sources_missing_facts_tool_calls_and_wrong_ids_fall_back(self):
        data, base = self.inputs()
        invalid = [ {'content': '{"sections":[{"title":"结果","blocks":["B0"]}]}'},
                    {'content': '{"sections":[{"title":"结果","blocks":["B0","forged"]}]}'},
                    {'content': '{"sections":[{"title":"结果","blocks":["B0","B0","B1"]}]}'},
                    {'content': '{"sections":[{"title":"99条","blocks":["B0","B1"]}]}'},
                    {'content': '{"sections":[{"title":"结果","blocks":["B0","B1"],"text":"999条"}]}'},
                    {'content': '{"sections":[],"sources":["fake"]}'},
                    {'tool_calls': [{'name': 'save_alarm'}], 'content': ''}, {'content': 'not JSON'} ]
        for response in invalid:
            result = ResponseComposer(lambda *_a, **_k: (response, 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
            self.assertEqual(result.composer_mode, 'fallback')
            self.assertEqual(result.content, base.content)
            self.assertEqual(result.sources, base.sources)

    def test_budget_exhaustion_timeout_and_partial_results_never_drop_success(self):
        data, base = self.inputs()
        control = RequestControl(OrchestrationLimits(max_model_calls=1))
        with request_scope(control): control.reserve_model()
        model = MagicMock()
        result = ResponseComposer(model).compose(data, base, control)
        self.assertEqual(result.composer_mode, 'fallback'); model.assert_not_called()
        expired = RequestControl(OrchestrationLimits()); expired.close()
        result = ResponseComposer(model).compose(data, base, expired)
        self.assertEqual(result.content, base.content); model.assert_not_called()
        result = ResponseComposer(model).compose(data, replace(base, status='degraded'), RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'deterministic_partial'); model.assert_not_called()
        one = replace(data, supporting_agents=(), agent_results=data.agent_results[:1])
        result = ResponseComposer(model).compose(one, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'single'); model.assert_not_called()

    def test_factory_rejects_unverified_success_and_fake_chunks(self):
        for name in ('inspection_agent', 'perception_agent'):
            with self.assertRaises(ContractViolation):
                ComposerInput.from_audited('请求', RoutingDecision(name), [AgentResult(name, 'success', '伪造的成功')])
        with self.assertRaises(ContractViolation):
            ComposerInput.from_audited('请求', RoutingDecision('knowledge_agent'), [AgentResult('knowledge_agent', 'success', '假的引用',
                sources=[{'chunk_id': 'fake'}], evidence={'knowledge_execution': {'state': 'FOUND'}})])


class CollaborationFlowTest(unittest.TestCase):
    def setUp(self):
        self.flow = FlowFixture(); self.flow.setUp(); self.addCleanup(self.flow.doCleanups)

    def test_declared_dependency_completion_has_own_origin_and_validated_handoff(self):
        case = dict(message='提供SOP建议', primary_intent='knowledge_query', required_alarm=True)
        result, _ = self.flow.run_case(case)
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.routing.supporting_origins, (('inspection_agent', 'contract_prerequisite'),))
        self.assertEqual(result.routing.dependencies, (('inspection_agent', 'knowledge_agent'),))
        self.assertEqual(result.agent_results[0].agent_name, 'knowledge_agent')
        self.assertEqual(result.composer_mode, 'llm')

    def test_no_keyword_secondary_classifier_and_failed_dependency_is_skipped(self):
        result, _ = self.flow.run_case(dict(message='检测图片并结合SOP建议', primary_intent='perception_query', attachments='image'))
        self.assertEqual(result.routing.agent_names, ('perception_agent',))
        result, actual = self.flow.run_case(dict(message='检测图片后结合SOP', primary_intent='perception_query',
            secondary_intents=['knowledge_query'], attachments='image', fault='segman_failed', rag='found'))
        self.assertEqual(result.status, 'failed')
        self.assertEqual(result.agent_results[-1].error_code, 'dependency_failed')
        self.assertNotIn(('knowledge_agent', 'search_inspection_knowledge'), actual['handlers'])

    def test_three_agents_respect_two_worker_limit_and_total_budget(self):
        result, actual = self.flow.run_case(dict(message='查询告警，同时检测图片，然后根据结果给出SOP建议',
            primary_intent='alarm_query', secondary_intents=['perception_query', 'knowledge_query'], attachments='image'))
        self.assertEqual(result.status, 'success')
        self.assertEqual(len(result.agent_results), 3)
        self.assertEqual(result.trace[-1]['model_calls'], 7)
        self.assertEqual(result.composer_mode, 'llm')
        summary = next(item for item in result.trace if item['event'] == 'collaboration')
        self.assertEqual(summary['final_status'], 'success')
        self.assertEqual(len(summary['agents_status']), 3)
        encoded = json.dumps(result.trace)
        for secret in ('private-test-token', 'raw_arguments', 'verified_facts', 'local_chunks'): self.assertNotIn(secret, encoded)

    def test_default_new_mechanism_and_fixed_evaluation_corpus(self):
        with patch.dict('os.environ', {}, clear=True): self.assertTrue(orchestrator.routing_enabled())
        cases = json.loads((Path(__file__).parent / 'data/inspection_phase5_routes.json').read_text())
        self.assertGreaterEqual(len(cases), 50)
        from scripts.evaluation.evaluate_inspection_routes import evaluate
        report = evaluate(cases)
        self.assertEqual(report['unexpected_failures'], [])
        self.assertEqual(report['denominators']['unsafe_executions'], 0)
        self.assertEqual(report['unmatched_routes'], ['route-075', 'route-076'])
        self.assertGreater(report['metrics']['supporting_agent_recall'], 0.9)
