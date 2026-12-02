"""Full-question domain autonomy plus substantive evidence/approval protection."""
import copy
import json
import unittest
from dataclasses import replace
from unittest.mock import patch
from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.agent_request_context import AgentRequestContext, dependency_summary
from app.services.inspection_agent.agent_schemas import AgentTask, AgentResult
from app.services.inspection_agent.business_agents import KnowledgeAgent
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
from app.services.inspection_agent.response_composer import ComposerInput, ResponseComposer, deterministic_compose
from app.services.inspection_agent.routing import RoutingDecision
import tests.integration.test_inspection_phase5 as phase5
from tests.unit.test_inspection_routing import context_for
from tests.integration.test_inspection_agent_tools import USER, final
from tests.integration.test_inspection_agent_rag_tool import PassBudget, knowledge_result
from tests.unit.test_inspection_perception_report import METRICS


class DomainAutonomyTest(unittest.TestCase):
    def test_general_chat_is_not_censored_by_current_image_measurement_guards(self):
        knowledge = AgentResult('knowledge_agent', 'success', '1米等于100厘米。裂缝类型可分为普通裂缝和危险裂缝。')
        result = deterministic_compose(RoutingDecision('knowledge_agent'), [knowledge], '单位换算和裂缝类型的常识')
        self.assertEqual(result.status, 'success')
        self.assertIn('1米等于100厘米', result.content)
        self.assertIn('普通裂缝和危险裂缝', result.content)

    def test_full_original_question_profile_intents_and_trusted_history_reach_model(self):
        question = '检测这张图片，并根据检测结果结合SOP提出建议'
        context = context_for('先介绍裂缝分割原理', question)
        original = copy.deepcopy(context)
        data = {'perception_results': [{'result_id': 'e' * 32, 'attachment_id': 'b' * 32,
                'overlay_attachment_id': 'f' * 32, 'metrics': METRICS, 'secret_trace': 'never-forward'}]}
        profile = KnowledgeAgent().profile
        packet = AgentRequestContext(question, 'perception_query', ('knowledge_query',), {'attachment_ids': ['b' * 32]},
                                     context, profile, dependency_summary(data))
        captured = []
        def complete(messages, *_args, **kwargs):
            captured.extend(messages)
            self.assertEqual({t['function']['name'] for t in kwargs['tools']}, {'search_inspection_knowledge'})
            return final('平均宽度为3.33 px，可结合最大宽度判断复核重点；一般建议保留记录。项目SOP尚未核实。'), 'mock'
        with patch.object(execution, 'complete_turn', side_effect=complete), patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()):
            result = KnowledgeAgent().run(context, 'autonomy', USER, 'private-token', task=AgentTask(
                knowledge_only=True, task_type='knowledge_query', dependency_evidence=data, request_context=packet))
        self.assertEqual(result.status, 'success')
        self.assertEqual(captured[-1]['content'], question)
        role = json.loads(next(m['content'].split('\n', 1)[1] for m in captured if getattr(m, 'kind', '') == 'agent_task'))
        self.assertEqual(role['primary_intent'], 'perception_query')
        self.assertEqual(role['secondary_intents'], ['knowledge_query'])
        self.assertEqual(role['agent_profile']['tool_scope'], ['search_inspection_knowledge'])
        self.assertEqual(role['verified_dependency_results']['perception_results'][0]['metrics']['avg_width_px'], METRICS['avg_width_px'])
        self.assertNotIn('never-forward', json.dumps(role))
        self.assertEqual(context, original)
        self.assertIn('先介绍裂缝分割原理', str(captured))
        for phrase in ['仅完成服务端分配的子任务', '其他任务已交其他 Agent', '不报告或复述告警数量']:
            self.assertNotIn(phrase, str(captured))

    def test_knowledge_may_repeat_verified_metrics_and_suggestions(self):
        data, _base = phase5.ComposerContractTest().inputs()
        perception = data.agent_results[0]
        knowledge = replace(data.agent_results[1], content='平均宽度为3.33 px，可结合最大宽度比较；复核标记边界。')
        result = deterministic_compose(RoutingDecision('perception_agent', supporting_agents=('knowledge_agent',), requires_perception=True), [perception, knowledge])
        self.assertEqual(result.status, 'success')
        self.assertIn('可结合最大宽度比较', result.content)

    def test_verified_predecessor_query_is_not_mistaken_for_rag_provenance(self):
        from tests.integration.test_inspection_multi_agent import alarm_result
        value = alarm_result({'type': 'DANGER', 'start_time': '2026-11-06 00:00:00', 'end_time': '2026-11-09 00:00:00'})
        question = '查询告警并解释筛选范围'
        task = AgentTask(knowledge_only=True, task_type='knowledge_query', dependency_evidence={'alarm_queries': [value]})
        trace = []
        with patch.object(execution, 'complete_turn', return_value=(final('根据本次查询结果，有4条危险裂缝告警，一般可先复核记录。'), 'mock')) as model, \
                patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()):
            result = KnowledgeAgent().run(context_for(question), 'verified-handoff', USER, 'private-token', trace, task=task)
        self.assertEqual(result.status, 'success'); self.assertEqual(model.call_count, 1)
        self.assertEqual(result.evidence['knowledge_execution']['state'], 'NOT_SEARCHED')
        self.assertNotIn('knowledge_provenance_rejected', [item['event'] for item in trace])

    def test_pending_peer_query_does_not_claim_rag_or_supply_execution_evidence(self):
        from app.services.inspection_agent.execution import KnowledgeExecutions, knowledge_reply_issue
        knowledge = KnowledgeExecutions()
        self.assertIsNone(knowledge_reply_issue('根据本次查询结果说明告警筛选条件。', knowledge, business_query_context=True))
        self.assertIsNotNone(knowledge_reply_issue('根据检索到的知识文档，必须封桥。', knowledge, business_query_context=True))
        self.assertEqual(knowledge.state.value, 'NOT_SEARCHED')

    def test_verified_alarm_explanation_and_overlapping_answers_are_not_failed(self):
        from tests.fixtures.inspection_phase5_fixtures import FlowFixture
        flow = FlowFixture(); flow.setUp(); self.addCleanup(flow.doCleanups)
        result, _ = flow.run_case({'message': '根据本次告警结果解释筛选范围', 'primary_intent': 'knowledge_query',
            'required_alarm': True, 'knowledge_answer': '本次查询到4条裂缝告警，该总数对应当前筛选条件。'})
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.composer_mode, 'deterministic')
        self.assertIn('4条', result.content)
        self.assertTrue(all(item.status == 'success' for item in result.agent_results))

    def test_discussion_does_not_authorize_claiming_someone_elses_tool_execution(self):
        from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer
        from tests.integration.test_inspection_multi_agent import alarm_result
        data, _ = phase5.ComposerContractTest().inputs()
        data = replace(data, verified_facts=(*data.verified_facts, {'agent': 'inspection_agent',
            'data': alarm_result({'type': 'DANGER', 'start_time': '2026-11-06 00:00:00', 'end_time': '2026-11-09 00:00:00'})}))
        ledger = EvidenceLedger.build(data)
        with self.assertRaises(InconsistentAnswer):
            ledger.render_prose('我已查询告警，得到4条危险裂缝告警。', speaker='knowledge_agent')
        self.assertIn('4', ledger.render_prose('本轮可信结果包含4条危险裂缝告警。', speaker='knowledge_agent'))


class SourceEntailmentTest(unittest.TestCase):
    def inputs(self, approved=True):
        data, base = phase5.ComposerContractTest().inputs()
        source = knowledge_result()['chunks'][0]
        source.update(title='巡检SOP（合成测试资料）', doc_type='sop', content='复核人员应保留同尺度复测记录并核对分割边界。', approval_status='已批准' if approved else '待审批草案',
                      knowledge_status='verified' if approved else 'experimental')
        public = {key: source[key] for key in ('document_id', 'chunk_id', 'title', 'section')}
        knowledge = AgentResult('knowledge_agent', 'success', '一般建议保留复测记录。', sources=[public], evidence={
            'knowledge_execution': {'state': 'FOUND'}, 'tool_executions': [{'name': 'search_inspection_knowledge',
                'handler_executed': True, 'result': {**knowledge_result(), 'chunks': [source]}}]})
        data = ComposerInput.from_audited('检测后根据SOP建议', RoutingDecision('perception_agent'), [data.agent_results[0], knowledge])
        base = replace(base, sources=[public], agent_results=data.agent_results)
        return data, base

    def compose(self, data, base, text):
        response = phase5.ComposerContractTest().response(sections=[{'title': '处理建议', 'content': text,
            'fact_refs': ['segmentation_result'], 'source_refs': ['source_1']}])
        return ResponseComposer(lambda *_a, **_k: (response, 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))

    def test_sop_advice_is_natural_but_high_risk_needs_actual_support(self):
        data, base = self.inputs()
        result = self.compose(data, base, 'SOP要求保留同尺度复测记录并核对分割边界。')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.sources, base.sources)
        self.assertNotIn('原文：', result.content)
        self.assertIn('SOP要求保留同尺度复测记录并核对分割边界', result.content)
        result = self.compose(data, base, 'SOP要求立即封桥并向全市发布警报。')
        self.assertEqual(result.composer_mode, 'fallback')

    def test_experimental_or_draft_source_cannot_be_promoted_to_approved_sop(self):
        data, base = self.inputs(approved=False)
        result = self.compose(data, base, '根据已批准的SOP，要求保留同尺度复测记录并核对分割边界。')
        self.assertEqual(result.composer_mode, 'fallback')
        result = self.compose(data, base, '一般建议保留复测记录，正式项目SOP尚未核实。')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.status, 'degraded')
        self.assertIn('尚未正式批准', result.content)
        self.assertIn('approved_project_source', result.completion_diagnostics['evidence_gaps'])
        self.assertEqual(result.completion_diagnostics['semantic_completeness'], 'unverified')

    def test_missing_part_claim_can_lower_completeness_never_upgrade_evidence(self):
        data, base = self.inputs()
        response = phase5.ComposerContractTest().response(missing_parts=['文档未说明复测周期，需要另行核实。'])
        result = ResponseComposer(lambda *_a, **_k: (response, 'mock')).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(result.status, 'degraded')
        self.assertEqual(result.completion_diagnostics['model_missing_parts_count'], 1)
