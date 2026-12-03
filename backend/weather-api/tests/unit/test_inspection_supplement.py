"""GeneralAgent, no-model fallback, and typed natural measurement contracts."""
import copy
import json
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch, MagicMock

from app.services.inspection_agent import execution, orchestrator
from app.services.inspection_agent.agent_schemas import AgentTask, AgentResult
from app.services.inspection_agent.business_agents import GeneralAgent, get_agent_registry
from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer
from app.services.inspection_agent.response_composer import deterministic_compose, ComposerInput, ResponseComposer
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
from app.services.inspection_agent.routing import GENERAL, KNOWLEDGE, INSPECTION, decide_routing
from tests.unit.test_inspection_routing import context_for, intent
from tests.integration.test_inspection_agent_tools import USER, final, call
from tests.integration.test_inspection_agent_rag_tool import PassBudget
import tests.integration.test_inspection_phase5 as phase5
import tests.unit.test_inspection_autonomous_answers as autonomy
from app.services.inspection_agent.perception_report import NOTICE

METRICS = dict(detected=True, type='普通裂缝', min_width_px=2., max_width_px=4., avg_width_px=3.,
               crack_pixels=10, width_unit='px', image_width=16, image_height=12)


def ledger(metrics=None, *, alarm=None):
    facts = [{'agent': 'perception_agent', 'metrics': METRICS if metrics is None else metrics}]
    if alarm is not None: facts.append({'agent': INSPECTION, 'data': alarm})
    return EvidenceLedger.build(SimpleNamespace(verified_facts=facts, verified_sources=(),
        execution_status=(('perception_agent', 'success'),), agent_results=(SimpleNamespace(agent_name='perception_agent'),)))


class GeneralAgentTest(unittest.TestCase):
    def test_registry_has_one_chat_owner_and_empty_tool_scope(self):
        registry = get_agent_registry()
        self.assertEqual(registry.intents['general_chat'], GENERAL)
        self.assertEqual(registry.intents['knowledge_query'], KNOWLEDGE)
        self.assertEqual(registry.profiles[GENERAL].tool_scope, ())
        self.assertTrue(registry.profiles[GENERAL].handoff_conditions)
        self.assertNotIn('general_chat', registry.profiles[KNOWLEDGE].input_contract.task_types)
        from app.services.inspection_agent.routing import RoutingDecision
        introduction = AgentResult(GENERAL, 'success', '系统支持由知识 Agent 按权限检索项目资料。')
        result = deterministic_compose(RoutingDecision(GENERAL), [introduction], '你能检索SOP吗？')
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.completion_diagnostics['evidence_gaps'], [])
        greeting = AgentResult(GENERAL, 'success', '祝你2026-11-10旅途顺利。')
        self.assertEqual(deterministic_compose(RoutingDecision(GENERAL), [greeting], '明天出差').status, 'success')
        software = AgentResult(KNOWLEDGE, 'success', '损坏的脚本必须立即修复。')
        self.assertEqual(deterministic_compose(RoutingDecision(KNOWLEDGE), [software], '修复脚本的建议').status, 'success')

    def test_chat_is_one_agent_one_model_no_tools_composer_or_memory_mutation(self):
        context = context_for('今天巡检结束了', '今天有点累')
        snapshot = copy.deepcopy(context)
        def complete(messages, *_args, **kwargs):
            self.assertEqual(kwargs['tools'], [])
            self.assertEqual(messages[-1]['content'], '今天有点累')
            self.assertIn('今天巡检结束了', str(messages))
            return final('先歇一会儿吧。想聊聊今天的事情吗？'), 'mock'
        with patch.object(execution, 'complete_turn', side_effect=complete) as model, \
                patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(execution, 'get_tool_runtime') as runtime, \
                patch.object(orchestrator, 'ResponseComposer', wraps=ResponseComposer) as composer:
            result = orchestrator.AgentOrchestrator(recognizer=SimpleNamespace(recognize=lambda *_a, **_k: intent('general_chat'))).run(
                '今天有点累', 'general', USER, 'token', context_loader=lambda: context)
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.routing.agent_names, (GENERAL,))
        self.assertEqual(result.composer_mode, 'deterministic')
        self.assertEqual(model.call_count, 1); runtime.assert_not_called(); composer.assert_called_once()
        self.assertEqual(context, snapshot)

    def test_unknown_and_failures_do_not_default_to_general(self):
        context = context_for('那个处理一下')
        self.assertEqual(decide_routing(intent('unknown'), '那个处理一下', context.query_resolution).agent_names, ())
        context = context_for('最近三天危险告警有多少')
        self.assertEqual(decide_routing(intent('general_chat'), context[-1]['content'], context.query_resolution).agent_names, ('general_agent',))

    def test_general_state_is_trusted_but_never_continues_an_image_task(self):
        from app.services.inspection_agent.task_context import execution_state, continuation_intent, validated_state
        value = SimpleNamespace(status='success', agent_results=(AgentResult(GENERAL, 'success', '你好'),))
        state = execution_state(value, intent('general_chat'), '你好')
        self.assertEqual(state['tasks'], [{'agent_name': GENERAL, 'task_type': 'general_chat', 'status': 'success', 'tools': []}])
        self.assertIsNotNone(validated_state(state))
        self.assertIsNone(continuation_intent(state, [{'kind': 'image', 'id': 'a' * 32}]))
        forged = copy.deepcopy(state); forged['tasks'][0]['tools'] = ['segment_crack_image']
        self.assertIsNone(validated_state(forged))

    def test_model_cannot_obtain_business_tool_or_return_fabricated_execution(self):
        with patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                patch.object(execution, 'get_tool_runtime') as runtime, \
                patch.object(execution, 'complete_turn', side_effect=[(call('{}', 'get_recent_alarms'), 'mock'),
                    (final('你好，我可以介绍系统能力。'), 'mock')]):
            result = GeneralAgent().run(context_for('你好'), 'scope', USER, 'token', task=AgentTask(task_type='general_chat'))
        runtime.assert_not_called()
        self.assertEqual(result.evidence['tool_executions'][0]['handler_executed'], False)
        for text in ['已调用 SegMAN 完成分割。', '我已查询到4条危险告警。', '我已检索项目知识库。', '已经保存告警。', '告警创建时间：2026-11-10。']:
            with self.subTest(text=text), patch.object(execution, 'TokenBudgetManager', return_value=PassBudget()), \
                    patch.object(execution, 'complete_turn', return_value=(final(text), 'mock')):
                result = GeneralAgent().run(context_for('你好'), 'fake', USER, 'token', task=AgentTask(task_type='general_chat'))
                self.assertEqual(result.status, 'failed')


class NaturalNumbersTest(unittest.TestCase):
    def test_valid_scalar_range_approximation_difference_and_percentage(self):
        valid = ['平均宽度约为 3.00 px。', '最小宽度为2.00像素。',
            '2.00～4.00 px', '2.00-4.00 px', '2.00 至 4.00 像素', '2.00 到 4.00 px', '2.00像素～4.00',
            '宽度范围为 2.00–4.00 px', '裂缝宽度介于 2.00～4.00 px，平均为 3.00 px。',
            '宽度介于 2.00 和 4.00 像素之间。', '最大宽度比平均宽度高 1.00 px。',
            '最大宽度与最小宽度相差2.00像素。', '平均宽度比最大宽度低1.00px。',
            '裂缝像素占图像总像素的约 5.21%。']
        for text in valid:
            with self.subTest(text=text):
                rendered = ledger().render_prose(text)
                self.assertTrue(rendered)
                self.assertNotIn('«', rendered)
        self.assertIn('3.00 px', ledger().render_prose('平均宽度约为3 px。'))

    def test_server_derived_slots_and_missing_inputs(self):
        value = ledger()
        self.assertEqual(value.verified_derived_facts['width_difference_px']['value'], 2)
        self.assertEqual(value.values()['segmentation_result.max_avg_difference_px'], '1.00 px')
        self.assertEqual(value.values()['segmentation_result.crack_pixel_ratio'], '5.21%')
        self.assertEqual(value.render_prose('{{segmentation_result.width_range_px}}'), '2.00～4.00 px')
        for changes in ({'image_width': None}, {'image_height': 0}, {'image_width': True}, {'image_width': 24000001}, {'crack_pixels': 200}):
            value = ledger({**METRICS, **changes})
            self.assertNotIn('crack_pixel_ratio', value.verified_derived_facts)
            with self.assertRaises(InconsistentAnswer): value.render_prose('裂缝像素占图像总像素的约5.21%。')
        value = ledger({'detected': False, 'type': '无裂缝'})
        self.assertEqual(value.verified_derived_facts, {})
        with self.assertRaises(InconsistentAnswer): value.render_prose('最大宽度比平均宽度高1px。')

    def test_incorrect_values_fields_units_and_unsupported_conclusions_rejected(self):
        invalid = ['1.00～4.00 px', '2.00～5.00 px', '4.00～2.00 px', '2.00～4.00 mm',
            '平均宽度范围为2.00～4.00 px', '长度介于2.00和4.00像素之间',
            '平均宽度为4.00px。', '最大宽度比平均宽度高2.00px。', '最大宽度比平均宽度低1.00px。',
            '平均宽度为3.00毫米。', '裂缝像素占图像总像素的约5.20%。',
            '裂缝像素数量为11。', '当前裂缝类型为危险裂缝。', '检测出2个裂缝。',
            '平均宽度为3.00px，因此必须立即维修。',
            '平均宽度为3.00px，工程危险等级为一级。',
            '未经标定，工程安全等级达到A级。', '平均宽度为3.00px，因此需要立即维修。',
            '根据SOP，超过3.00px必须立即维修。', '已经保存告警。', '已下发巡检任务。']
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(InconsistentAnswer): ledger().render_prose(text)

    def test_two_decimal_precision_never_widens_about_tolerance(self):
        value = ledger({**METRICS, 'avg_width_px': 3.333})
        self.assertIn('3.33 px', value.render_prose('平均宽度约为3.33px。'))
        with self.assertRaises(InconsistentAnswer): value.render_prose('平均宽度约为3.3px。')

    def test_references_cannot_bypass_field_comparison_or_unit_binding(self):
        value = ledger()
        valid = ['平均宽度约为{{segmentation_result.avg_width}}。',
                 '平均宽度约为{{segmentation_result.avg_width}}像素。',
                 '宽度介于{{segmentation_result.min_width}}和{{segmentation_result.max_width}}之间。',
                 '宽度介于{{segmentation_result.min_width}}像素和{{segmentation_result.max_width}}像素之间。',
                 '最大宽度比平均宽度高{{segmentation_result.max_avg_difference_px}}。',
                 '裂缝像素占图像总像素的约{{segmentation_result.crack_pixel_ratio}}。']
        for text in valid:
            with self.subTest(text=text): self.assertNotIn('{{', value.render_prose(text))
        invalid = ['宽度介于{{segmentation_result.max_width}}和{{segmentation_result.min_width}}之间。',
                   '宽度介于{{segmentation_result.min_width}}和{{segmentation_result.avg_width}}之间。',
                   '平均宽度约为{{segmentation_result.max_width}}。',
                   '平均为{{segmentation_result.min_width}}。',
                   '{{segmentation_result.pixels}}px', '{{segmentation_result.max_width}}%',
                   '最大宽度比平均宽度高{{segmentation_result.avg_width}}。',
                   '裂缝像素占图像总像素的约{{segmentation_result.max_width}}。']
        for text in invalid:
            with self.subTest(text=text), self.assertRaises(InconsistentAnswer): value.render_prose(text)

    def test_alarm_total_and_current_page_remain_distinct(self):
        alarm = dict(total=4, returned_count=1, type='DANGER', records=[{'id': 1}],
                     start_time='2026-11-07 00:00:00', end_time='2026-11-10 00:00:00')
        value = ledger(alarm=alarm)
        self.assertIn('4', value.render_prose('共4条危险告警，当前页返回1条记录。'))
        for text in ['共1条危险告警。', '当前页返回4条记录。', '共4条普通告警。', '本页返回{{alarm_result.total}}条记录。', '告警总数为{{alarm_result.returned_count}}。']:
            with self.subTest(text=text), self.assertRaises(InconsistentAnswer): value.render_prose(text)


class StructuredFallbackTest(unittest.TestCase):
    def inputs(self, knowledge_text='复核边界并保存复测记录。'):
        data, _ = phase5.ComposerContractTest().inputs()
        knowledge = replace(data.agent_results[1], content=knowledge_text)
        from app.services.inspection_agent.routing import RoutingDecision
        decision = RoutingDecision('perception_agent', supporting_agents=(KNOWLEDGE,), requires_perception=True)
        results = (data.agent_results[0], knowledge)
        base = deterministic_compose(decision, results)
        return ComposerInput.from_audited('解释检测结果', decision, results), base

    def test_exact_duplicate_advice_removed_distinct_advice_preserved(self):
        advice = '对照原图核对分割边界。'
        data, base = self.inputs('### 检查建议\n- ' + advice + '\n1. ' + advice + '\n### 空标题\n')
        self.assertEqual(base.content.count(advice), 1)
        self.assertNotIn('空标题', base.content)
        self.assertIn('**已验证业务事实**', base.content)
        self.assertIn('**分析与建议**', base.content)
        self.assertEqual(base.content.count(NOTICE), 1)
        _, base = self.inputs('对照原图核对分割边界。\n比较同尺度复测记录。')
        self.assertIn('对照原图核对分割边界。', base.content)
        self.assertIn('比较同尺度复测记录。', base.content)

    def test_alarm_totals_and_records_render_once_when_repeated_in_prose(self):
        from tests.integration.test_inspection_multi_agent import alarm_result
        from app.services.inspection_agent.routing import RoutingDecision
        value = alarm_result({'type': 'DANGER', 'start_time': '2026-11-07 00:00:00', 'end_time': '2026-11-10 00:00:00'})
        inspection = AgentResult(INSPECTION, 'success', '共4条危险告警。\n告警 ID：1', evidence={
            'alarm_query_succeeded': True, 'tool_executions': [{'name': 'get_recent_alarms', 'handler_executed': True,
            'alarm_query_succeeded': True, 'result': value}]})
        knowledge = AgentResult(KNOWLEDGE, 'success', '共4条危险告警。\n告警 ID：1\n一般可保留复核记录。')
        result = deterministic_compose(RoutingDecision(INSPECTION, supporting_agents=(KNOWLEDGE,), requires_alarm=True), [inspection, knowledge])
        self.assertEqual(result.status, 'success')
        self.assertEqual(result.content.count('4条'), 1)
        self.assertEqual(result.content.count('ID=1'), 1)
        self.assertNotIn('告警 ID', result.content)
        self.assertIn(value['start_time'], result.content)
        self.assertIn('保留复核记录', result.content)

    def test_duplicate_metrics_and_footer_appear_once(self):
        _, base = self.inputs('最小宽度：2.12 px，最大宽度：4.88 px，平均宽度：3.33 px。\n'
            '裂缝像素数量：123。\n' + NOTICE + '\n' + NOTICE + '\n一般可以保留复测记录。')
        self.assertEqual(base.status, 'success')
        for label in ('最小宽度', '最大宽度', '平均宽度', '裂缝像素数量'):
            # The analysis legitimately compares max and avg; count field lines only.
            self.assertEqual(base.content.count(label + '：'), 1)
        self.assertEqual(base.content.count(NOTICE), 1)
        self.assertNotIn('平均宽度为3.33 px', base.content)
        self.assertIn('一般可以保留复测记录', base.content)

    def test_timeout_invalid_facts_budget_exhaustion_preserve_success_without_extra_llm(self):
        data, base = self.inputs()
        self.assertEqual(base.status, 'success')
        for complete in [MagicMock(side_effect=TimeoutError()),
                MagicMock(return_value=(phase5.ComposerContractTest().response('最大宽度为999 px。'), 'mock'))]:
            control = RequestControl(OrchestrationLimits())
            result = ResponseComposer(complete).compose(data, base, control)
            self.assertEqual(result.composer_mode, 'fallback'); self.assertEqual(result.status, 'success')
            self.assertEqual(result.content, base.content); self.assertEqual(complete.call_count, 1)
            self.assertEqual(control.model_calls, 1)
        control = RequestControl(OrchestrationLimits(max_model_calls=1)); control.reserve_model()
        complete = MagicMock()
        result = ResponseComposer(complete).compose(data, base, control)
        complete.assert_not_called(); self.assertEqual(result.status, 'success')
        self.assertEqual(result.agent_results, base.agent_results)

    def test_partial_failure_long_text_and_authoritative_references_retained(self):
        data, base = autonomy.SourceEntailmentTest().inputs(approved=False)
        decision = base.routing
        if decision is None:
            from app.services.inspection_agent.routing import RoutingDecision
            decision = RoutingDecision('perception_agent', supporting_agents=(KNOWLEDGE,), requires_perception=True)
        result = deterministic_compose(decision, data.agent_results, '请结合SOP解释')
        self.assertEqual(result.status, 'degraded')
        self.assertEqual(result.sources, base.sources)
        self.assertIn('尚未正式批准', result.content)
        self.assertNotIn('知识状态 experimental', result.content)
        self.assertNotIn('审批状态 待审批草案', result.content)
        self.assertNotIn('原文：', result.content)
        self.assertEqual(result.agent_results[0].evidence, data.agent_results[0].evidence)
        failed = replace(data.agent_results[1], status='failed', content='', error_code='model_timeout')
        result = deterministic_compose(decision, [data.agent_results[0], failed])
        self.assertEqual(result.status, 'degraded')
        self.assertIn('知识部分处理失败', result.content)
        self.assertIn('平均宽度：3.33 px', result.content)
        result = deterministic_compose(decision, [replace(data.agent_results[0], status='failed'), failed])
        self.assertEqual(result.status, 'failed'); self.assertNotIn('3.33', result.content)
        self.assertIn('SegMAN 能力当前不可用', result.content)
        self.assertIn('知识部分处理失败', result.content)
        _, result = self.inputs(''.join('保留第' + str(i) + '号不同采集角度的复查记录。' for i in range(500)))
        self.assertLess(len(result.content), 5000)
        self.assertIn('较长的补充说明已省略', result.content)
        self.assertIn('平均宽度：3.33 px', result.content)

    def test_single_report_does_not_acquire_new_fallback_layout(self):
        data, _ = self.inputs()
        from app.services.inspection_agent.routing import RoutingDecision
        result = deterministic_compose(RoutingDecision('perception_agent', requires_perception=True), data.agent_results[:1])
        self.assertIn('**检测结论**', result.content)
        self.assertNotIn('**已验证业务事实**', result.content)
