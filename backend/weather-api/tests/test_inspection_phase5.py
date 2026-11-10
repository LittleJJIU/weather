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
from app.services.inspection_agent.business_agents import get_agent_registry, GeneralAgent, KnowledgeAgent, InspectionAgent, PerceptionAgent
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
        self.assertEqual(set(registry.profiles), {'general_agent', 'knowledge_agent', 'inspection_agent', 'perception_agent'})
        for agent in (GeneralAgent(), KnowledgeAgent(), InspectionAgent(), PerceptionAgent()):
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
        from test_inspection_perception_report import METRICS, commentary
        perception = AgentResult('perception_agent', 'success', commentary(), evidence={
            'perception_succeeded': True, 'tool_executions': [{'name': 'segment_crack_image', 'handler_executed': True,
            'result': {'success': True, 'metrics': METRICS, 'result_id': 'e' * 32, 'overlay_attachment_id': 'f' * 32}}]})
        knowledge = AgentResult('knowledge_agent', 'success', '复核标记边界，保留复测记录。', evidence={'knowledge_execution': {'state': 'NOT_SEARCHED'}})
        decision = RoutingDecision('perception_agent', supporting_agents=('knowledge_agent',), requires_perception=True)
        results = (perception, knowledge)
        data = ComposerInput.from_audited('结合结果说明', decision, results)
        return data, orchestrator.AgentOrchestrator._compose(decision, results)

    def response(self, text='综合指标可优先复核局部较宽区域，并保留复测记录。', **extra):
        payload = {'summary': '检测与后续复核可结合起来理解。', 'sections': [{'title': '综合解读与复核',
            'content': text, 'fact_refs': ['segmentation_result'], 'source_refs': []}], 'missing_parts': []}
        payload.update(extra)
        return {'content': json.dumps(payload, ensure_ascii=False)}

    def test_free_rewrite_deduplicates_and_preserves_authoritative_metrics(self):
        data, base = self.inputs()
        def complete(messages, *_args, **kwargs):
            self.assertNotIn('tools', kwargs)
            payload = json.loads(messages[0]['content'])
            self.assertNotIn('blocks', payload)
            perception_text = payload['agent_responses'][0]['content']
            self.assertIn('最大宽度比平均宽度高', perception_text)
            self.assertNotIn('{{width_comparison}}', perception_text)
            self.assertNotIn('{{area_summary}}', perception_text)
            self.assertIn('segmentation_result', payload['facts'])
            return self.response(), 'mock'
        control = RequestControl(OrchestrationLimits())
        result = ResponseComposer(complete).compose(data, base, control)
        self.assertEqual(result.composer_mode, 'llm')
        self.assertIn('综合指标可优先复核', result.content)
        self.assertNotIn('综合指标可优先复核', base.content)
        self.assertEqual(result.content.count('保留复测记录'), 1)
        for fact in ['平均宽度：3.33 px', '最小宽度：2.12 px', '裂缝像素数量：123', '模型：']:
            self.assertIn(fact, result.content)
        self.assertEqual(control.model_calls, 1)
        self.assertEqual(result.agent_results, base.agent_results)

    def test_fact_id_alone_cannot_license_wrong_claim_and_model_tools_rejected(self):
        data, base = self.inputs()
        bad = ['最大宽度为999 px。', '未找到项目SOP。', '未达到需要立即处理的标准。', '平均宽度为3.33毫米。', '本次检测出九条裂缝。', '检测出5个裂缝。', '裂缝位置：左上角。', '结构安全等级为A级。',
               '裂缝像素数量为999。', '当前裂缝类型为无裂缝。', '本次裂缝位于桥梁左侧。',
               '宽度相当于两毫米。', '已保存告警。', '我已经观察原图。',
               '根据项目SOP必须立即封桥。', 'SOP未要求现场复核。', '根据项目规定必须立即封桥。', '按照项目要求的格式进行报告。', '尚未标定但已保存告警。', '最大宽度为{{segmentation_result.max_width}}，最小宽度为«\ue000»。', '最大宽度为{{segmentation_result.min_width}}。']
        responses = [self.response(text) for text in bad] + [
            self.response(sections=[{'title': '结果', 'content': '一般可复核。', 'fact_refs': ['forged'], 'source_refs': []}]),
            self.response(sections=[{'title': '结果', 'content': '一般可复核。', 'fact_refs': [], 'source_refs': ['fake']}]),
            {'content': 'not JSON'}, {'content': '{}', 'tool_calls': [{'name': 'save_alarm'}]}]
        for response in responses:
            with self.subTest(response=response):
                result = ResponseComposer(lambda *_a, **_k: (response, 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
                self.assertEqual(result.composer_mode, 'fallback')
                self.assertEqual(result.content, base.content)
                self.assertEqual(result.sources, base.sources)

    def test_verified_cross_metrics_allowed_and_typed_fields_rendered(self):
        data, base = self.inputs()
        for text in ['平均宽度为3.33 px，可结合最大宽度比较局部差异。',
                     '最大宽度为{{segmentation_result.max_width}}，一般建议保留复测记录。']:
            result = ResponseComposer(lambda *_a, **_k: (self.response(text), 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
            self.assertEqual(result.composer_mode, 'llm')
            self.assertNotIn('{{', result.content)

    def test_gateway_escaped_whitespace_is_lexical_only_and_json_stays_strict(self):
        from app.services.inspection_agent.response_composer import _json_whitespace
        data, base = self.inputs()
        response = self.response()
        response['content'] = response['content'].replace('{', '{\\n', 1)
        result = ResponseComposer(lambda *_a, **_k: (response, 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(json.loads(_json_whitespace(r'{\n"text":"line\nnext"}'))['text'], 'line\nnext')
        for content in ['{"summary":"a","summary":"b"}', '{} trailing', '{\\q"summary":"a"}']:
            result = ResponseComposer(lambda *_a, **_k: ({'content': content}, 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
            self.assertEqual(result.composer_mode, 'fallback')

    def test_no_crack_report_keeps_widths_not_applicable(self):
        data, base = self.inputs()
        metrics = {**data.verified_facts[0]['metrics'], 'detected': False, 'type': '无裂缝', 'crack_pixels': 0,
                   'min_width_px': 0, 'max_width_px': 0, 'avg_width_px': 0}
        facts = ({**data.verified_facts[0], 'metrics': metrics},)
        data = replace(data, verified_facts=facts)
        result = ResponseComposer(lambda *_a, **_k: (self.response('本次未检出裂缝标记区域，一般可核对采集清晰度。'), 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'llm')
        self.assertIn('宽度统计：不适用', result.content)
        self.assertNotIn('0.00 px', result.content)
        result = ResponseComposer(lambda *_a, **_k: (self.response('平均宽度为0.00 px。'), 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'fallback')

    def test_budget_timeout_and_single_never_add_model_calls(self):
        data, base = self.inputs()
        control = RequestControl(OrchestrationLimits(max_model_calls=1))
        with request_scope(control): control.reserve_model()
        model = MagicMock()
        result = ResponseComposer(model).compose(data, base, control)
        self.assertEqual(result.composer_mode, 'fallback'); model.assert_not_called()
        expired = RequestControl(OrchestrationLimits()); expired.close()
        result = ResponseComposer(model).compose(data, base, expired)
        self.assertEqual(result.content, base.content); model.assert_not_called()
        one = replace(data, supporting_agents=(), agent_results=data.agent_results[:1])
        result = ResponseComposer(model).compose(one, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'single'); model.assert_not_called()

    def test_partial_failure_is_integrated_once_without_false_success(self):
        data, base = self.inputs()
        failed = replace(data.agent_results[-1], status='failed', content='', error_code='model_failed')
        data = replace(data, agent_results=(data.agent_results[0], failed), execution_status=(('perception_agent', 'success'), ('knowledge_agent', 'failed')))
        base = replace(base, status='degraded')
        result = ResponseComposer(lambda *_a, **_k: (self.response(), 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'llm'); self.assertEqual(result.status, 'degraded')
        self.assertIn('知识任务未完成', result.content); self.assertIn('3.33 px', result.content)
        result = ResponseComposer(lambda *_a, **_k: (self.response('所有任务全部成功。'), 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode, 'fallback')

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
        case = dict(message='提供SOP建议', primary_intent='knowledge_query', required_alarm=True, rag='found')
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
            primary_intent='alarm_query', secondary_intents=['perception_query', 'knowledge_query'], attachments='image', rag='found'))
        self.assertEqual(result.status, 'success')
        self.assertEqual(len(result.agent_results), 3)
        self.assertEqual(result.trace[-1]['model_calls'], 7)
        self.assertEqual(result.composer_mode, 'fallback')
        self.assertEqual(result.composer_fallback_reason, 'orchestration_model_limit')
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
