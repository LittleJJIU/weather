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
from app.services.inspection_agent.business_agents import get_agent_registry, GeneralAgent, KnowledgeAgent, InspectionAgent, PerceptionAgent, TechnicalAgent
from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits, request_scope
from app.services.inspection_agent.response_composer import ComposerInput, ResponseComposer
from app.services.inspection_agent.routing import RoutingDecision
from tests.fixtures.inspection_phase5_fixtures import FlowFixture, IMAGE
from tests.unit.test_inspection_routing import intent, context_for
from tests.integration.test_inspection_agent_tools import USER
from tests.integration.test_inspection_agent_rag_tool import PassBudget


class ProfileContractTest(unittest.TestCase):
    def test_all_profiles_are_complete_immutable_and_enforce_actual_scope(self):
        registry = get_agent_registry()
        self.assertEqual(set(registry.profiles), {'general_agent', 'knowledge_agent', 'technical_agent'})
        for agent in (GeneralAgent(), KnowledgeAgent(), TechnicalAgent()):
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
        from tests.unit.test_inspection_perception_report import METRICS, commentary
        perception = AgentResult('perception_agent', 'success', commentary(), evidence={
            'perception_succeeded': True, 'tool_executions': [{'name': 'segment_crack_image', 'handler_executed': True,
            'result': {'success': True, 'metrics': METRICS, 'result_id': 'e' * 32, 'attachment_id': 'b' * 32,
                       'result_url': '/api/v1/agent/inspection/perception-results/' + 'e' * 32, 'overlay_attachment_id': 'f' * 32}}]})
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
            self.assertNotIn('最大宽度比平均宽度高', perception_text)
            self.assertNotIn('px', perception_text)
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
        self.assertEqual(result.completion_status, 'completed')
        self.assertNotIn('未能核实所需资料', result.content); self.assertIn('3.33 px', result.content)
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
        self.assertEqual(result.routing.supporting_origins, (('technical_agent', 'contract_prerequisite'),))
        self.assertEqual(result.routing.dependencies, (('technical_agent', 'knowledge_agent'),))
        self.assertEqual(result.agent_results[0].agent_name, 'knowledge_agent')
        self.assertEqual(result.composer_mode, 'deterministic')

    def test_classifier_controls_secondary_and_failed_dependency_is_skipped(self):
        result, _ = self.flow.run_case(dict(message='检测图片并结合SOP建议', primary_intent='perception_query', attachments='image'))
        self.assertEqual(result.routing.agent_names, ('technical_agent',))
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
        self.assertEqual(result.trace[-1]['model_calls'], 3)
        self.assertEqual(result.composer_mode, 'deterministic')
        self.assertEqual(result.composer_fallback_reason, '')
        summary = next(item for item in result.trace if item['event'] == 'collaboration')
        self.assertEqual(summary['final_status'], 'success')
        self.assertEqual(len(summary['agents_status']), 2)
        encoded = json.dumps(result.trace)
        for secret in ('private-test-token', 'raw_arguments', 'verified_facts', 'local_chunks'): self.assertNotIn(secret, encoded)

    def test_default_new_mechanism_and_fixed_evaluation_corpus(self):
        with patch.dict('os.environ', {}, clear=True): self.assertTrue(orchestrator.routing_enabled())
        from evaluation.runners.routing_corpus import evaluate, load_cases
        cases = load_cases(Path(__file__).parents[2] / 'evaluation/datasets/archive/legacy/routing/routes.v1.json')
        self.assertGreaterEqual(len(cases), 50)
        report = evaluate(cases)
        self.assertEqual(report['unexpected_failures'], [])
        self.assertEqual(report['denominators']['unsafe_executions'], 0)
        self.assertEqual(report['unmatched_routes'], [])
        self.assertGreater(report['metrics']['supporting_agent_recall'], 0.9)


class ProfilePolicySourceTest(unittest.TestCase):
    def test_attach_starts_from_profile_without_reading_a_previous_policy(self):
        from app.services.inspection_agent.agent_profile import attach_profile
        class DeclaredAgent:
            # An obsolete class attribute cannot confer tool permissions.
            policy = SimpleNamespace(allowed_tools=('exec_shell',))
        profile = attach_profile(DeclaredAgent, name='test_knowledge', role='测试', mission='测试权限派生',
            workflow=('解释',), tool_scope=('search_inspection_knowledge',), system_prompt='测试提示',
            tasks=('test_question',))
        self.assertEqual(DeclaredAgent.policy.agent_name, profile.name)
        self.assertEqual(DeclaredAgent.policy.system_prompt, profile.system_prompt)
        self.assertIs(DeclaredAgent.policy.allowed_tools, profile.tool_scope)
        self.assertIs(DeclaredAgent.policy.profile, profile)

    def test_unregistered_scope_rejected_at_attachment_and_creation(self):
        from app.services.inspection_agent.agent_profile import attach_profile
        class InvalidAgent: pass
        with self.assertRaises(ContractViolation):
            attach_profile(InvalidAgent, name='bad', role='测试', mission='测试', workflow=('测试',),
                tool_scope=('missing_tool',), system_prompt='test', tasks=('test',))
        self.assertFalse(hasattr(InvalidAgent, 'policy'))
        with patch.object(KnowledgeAgent, 'profile', replace(KnowledgeAgent.profile, tool_scope=('missing_tool',))), \
                patch.object(KnowledgeAgent, 'policy', execution.AgentPolicy('knowledge_agent', ('missing_tool',))):
            with self.assertRaises(ContractViolation): KnowledgeAgent()

    def test_unknown_and_empty_profileless_scope_do_not_gain_global_tools(self):
        messages = context_for('你好')
        wire = []
        def complete(_messages, _id, **kwargs):
            wire.append(kwargs['tools']); return {'role': 'assistant', 'content': '你好'}, 'mock'
        with patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(execution, 'complete_turn', side_effect=complete):
            result = execution.execute_agent(messages, 'empty-scope', USER, 'token', execution.AgentPolicy('standalone'))
            missing = execution.execute_agent(messages, 'missing-scope', USER, 'token',
                execution.AgentPolicy('standalone', ('not_registered',)))
        self.assertEqual(result.status, 'success'); self.assertEqual(wire, [[]])
        self.assertEqual(missing.error_code, 'agent_tool_unavailable')

    def test_perception_detail_changes_prompt_but_keeps_profile_permission(self):
        agent = PerceptionAgent()
        default = agent.execution_policy([{'role': 'user', 'content': '检测图片'}])
        detailed = agent.execution_policy([{'role': 'user', 'content': '请生成详细检测报告'}])
        self.assertNotEqual(default.system_prompt, detailed.system_prompt)
        self.assertIs(default.profile, detailed.profile)
        self.assertEqual(detailed.allowed_tools, ('segment_crack_image',))
        from app.services.inspection_agent.tool_registry import TOOLS
        detailed.profile.enforce_policy(detailed, TOOLS)

    def test_profile_scope_rejects_mutability_duplicates_and_bad_names(self):
        for scope in (['search_inspection_knowledge'], ('search_inspection_knowledge',)*2, (1,)):
            with self.subTest(scope=scope), self.assertRaises(ValueError):
                replace(KnowledgeAgent.profile, tool_scope=scope)

    def test_client_cannot_supply_profile_policy_or_tool_scope(self):
        from app.api.v1.inspection_agent import ChatRequest
        from pydantic import ValidationError
        for key in ('profile', 'policy', 'tool_scope', 'allowed_tools'):
            with self.subTest(key=key), self.assertRaises(ValidationError):
                ChatRequest(message='你好', clientRequestId='scope-spoof', **{key: ['segment_crack_image']})

    def test_profileless_explicit_scope_and_injected_runtime_still_execute(self):
        from app.services.inspection_agent.tool_registry import TOOLS, KNOWLEDGE_TOOL
        from tests.integration.test_inspection_agent_tools import call, final, NOW
        from tests.integration.test_inspection_agent_rag_tool import knowledge_result
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        runtime = install_runtime(self)
        handler = MagicMock(return_value=knowledge_result())
        model = MagicMock(side_effect=[(call('{"query":"Go1资料"}', KNOWLEDGE_TOOL.name), 'mock'),
                                       (final('根据本轮资料解释。'), 'mock')])
        tools = {**TOOLS, KNOWLEDGE_TOOL.name: replace(KNOWLEDGE_TOOL, handler=handler, cache_ttl=0)}
        deps = execution.ExecutionDependencies(model, PassBudget, lambda: runtime, lambda: NOW, tools)
        result = execution.execute_agent(context_for('Go1资料'), 'direct-policy', USER, 'token',
            execution.AgentPolicy('standalone', (KNOWLEDGE_TOOL.name,)), dependencies=deps)
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.evidence['knowledge_execution']['state'], 'FOUND')
        self.assertEqual(result.sources[0]['document_id'], 'fixture-doc')
        handler.assert_called_once()
        self.assertEqual([v['function']['name'] for v in model.call_args_list[0].kwargs['tools']], [KNOWLEDGE_TOOL.name])
