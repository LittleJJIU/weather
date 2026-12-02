"""Business fact identity, availability, rendering and assertion scope."""
from copy import deepcopy
from dataclasses import replace
import json
import unittest

from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer, FACT_DESCRIPTORS
from app.services.inspection_agent.response_composer import ComposerInput, ResponseComposer, composer_json_schema, deterministic_compose
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
from app.services.inspection_agent.routing import INSPECTION, PERCEPTION, KNOWLEDGE, GENERAL, RoutingDecision
import tests.fixtures.composer_compact_fixtures as alarms
import tests.integration.test_inspection_phase5 as segmentation

METRICS = dict(detected=True, type='普通裂缝', min_width_px=2.0, max_width_px=4.0,
               avg_width_px=3.0, crack_pixels=10, width_unit='px', image_width=16, image_height=12)


def audited_inputs(alarm=True, segment=False, kind='DANGER', sources=False, question='解释本轮业务结果'):
    """Synthetic real tool evidence passed through the production handoff audit."""
    results = []
    alarm_input, _ = alarms.inputs()
    if alarm:
        original = alarm_input.agent_results[0]
        evidence = deepcopy(original.evidence)
        raw = evidence['tool_executions'][0]['result']
        raw.update(type=kind, total=4)
        for index, row in enumerate(raw['records']):
            row['type_code'] = kind or ('NORMAL' if index else 'DANGER')
        results.append(replace(original, content='建议核查原始记录并进行人工复核。', evidence=evidence))
    if segment:
        seg_input, _ = segmentation.ComposerContractTest().inputs()
        original = seg_input.agent_results[0]
        evidence = deepcopy(original.evidence)
        evidence['tool_executions'][0]['result']['metrics'] = dict(METRICS)
        results.append(replace(original, evidence=evidence))
    if not results:
        results.append(AgentResult(GENERAL, 'success', '一般知识可结合现场情况理解。'))
    knowledge = (replace(alarm_input.agent_results[1], content='参考巡检SOP草案，建议保留复测记录并复核边界。')
                 if sources else AgentResult(KNOWLEDGE, 'success', '建议结合原图人工复核。',
                     evidence={'knowledge_execution': {'state': 'NOT_SEARCHED'}}))
    results.append(knowledge)
    decision = RoutingDecision(results[0].agent_name, supporting_agents=tuple(r.agent_name for r in results[1:]),
                               requires_alarm=alarm, requires_perception=segment)
    return ComposerInput.from_audited(question, decision, results), deterministic_compose(decision, results, question)


class UnifiedFactsTest(unittest.TestCase):
    def setUp(self):
        self.data, self.base = audited_inputs()
        self.ledger = EvidenceLedger.build(self.data)

    def use(self, **kwargs):
        self.data, self.base = audited_inputs(**kwargs)
        self.ledger = EvidenceLedger.build(self.data)
        return self.ledger

    def compose(self, refs=(), content='建议对相关业务记录安排人工复核。', **extra):
        section = {'title': '分析与建议', 'content': content, 'fact_refs': list(self.ledger.facts),
                   'source_refs': [], 'facts_to_show': list(refs), 'comparisons': []}
        payload = {'summary': '', 'sections': [section], 'missing_parts': [], **extra}
        control = RequestControl(OrchestrationLimits())
        result = ResponseComposer(lambda *a, **kw: ({'content': json.dumps(payload, ensure_ascii=False)}, 'mock')).compose(
            self.data, self.base, control)
        self.assertEqual(control.model_calls, 1)
        return result

    def test_descriptor_catalog_has_all_six_types_and_independent_domains(self):
        catalog = self.use(segment=True).presentation_catalog()
        self.assertEqual({v['value_type'] for v in catalog.values()},
                         {'number', 'category', 'time', 'identifier', 'status', 'derived'})
        for ref, fact in catalog.items():
            self.assertEqual(fact['domain'], ref.split('.')[0])
            self.assertEqual(FACT_DESCRIPTORS[ref].key, ref)
        self.assertEqual(self.ledger.resolve_fact('alarm_result.type')[1], '危险裂缝')
        self.assertEqual(self.ledger.resolve_fact('segmentation_result.category')[1], '普通裂缝')

    def test_danger_alarm_only_no_image_fact_or_wrong_category_rejection(self):
        for text in ('当前查询已获取最近三天危险裂缝告警。', '本次查询已获取危险裂缝告警的总数量及时间范围。',
                     '当前危险裂缝告警可安排人工复核。', '当前检测到危险裂缝告警，建议核查记录。'):
            self.assertEqual(self.compose(['alarm_result.type', 'alarm_result.total'], text).composer_mode, 'llm')
        self.assertFalse(any(ref.startswith('segmentation_result.') for ref in self.ledger.presentation_catalog()))

    def test_normal_and_all_type_filters_have_distinct_server_labels(self):
        for kind, label in (('NORMAL', '普通裂缝'), (None, '全部类型')):
            ledger = self.use(kind=kind)
            self.assertEqual(ledger.render_fact_request('alarm_result.type'), '告警查询类型（筛选条件）：' + label)
            self.assertEqual(self.compose(['alarm_result.type']).composer_mode, 'llm')
        with self.assertRaises(InconsistentAnswer):
            self.ledger.render_prose('告警查询类型为危险裂缝。')
        with self.assertRaises(InconsistentAnswer):
            self.ledger.render_prose('所有告警都是危险裂缝。')

    def test_image_category_and_alarm_category_can_coexist(self):
        self.use(segment=True)
        result = self.compose(['alarm_result.type', 'segmentation_result.category'], content='')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertIn('危险裂缝告警', result.content)
        self.assertIn('系统像素宽度分级：普通裂缝', result.content)
        self.assertNotIn('图像检测类别：', result.content)  # Already authoritative.
        self.assertEqual(result.content.count('系统像素宽度分级：'), 1)
        self.ledger.render_prose('历史危险裂缝告警可供复核参考。当前图片检测类别为普通裂缝。')

    def test_image_only_catalog_never_contains_alarm_facts(self):
        self.use(alarm=False, segment=True)
        catalog = self.ledger.presentation_catalog()
        self.assertTrue(all(ref.startswith('segmentation_result.') for ref in catalog))
        result = self.compose(['segmentation_result.category', 'segmentation_result.max_width'])
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.content.count('最大宽度：4.00 px'), 1)

    def test_taxonomy_and_hypothetical_discussion_are_not_result_claims(self):
        texts = ['普通裂缝和危险裂缝有什么区别？', '裂缝类型可分为普通裂缝、危险裂缝和无裂缝。',
                 '当前讨论的危险裂缝需要结合现场情况理解。', '如果图片检测结果为危险裂缝，建议人工复核。',
                 '假设检测到危险裂缝，可先核对原图。', '当检测类别为无裂缝时，可检查采集条件。']
        for kwargs in ({'alarm': False}, {'alarm': True}, {'alarm': True, 'segment': True}):
            self.use(**kwargs)
            for text in texts:
                with self.subTest(kwargs=kwargs, text=text):
                    self.assertEqual(self.compose(content=text).composer_mode, 'llm')

    def test_totals_and_page_counts_are_typed_not_interchangeable(self):
        self.assertEqual(self.ledger.render_fact_request('alarm_result.total'), '告警总数：4条')
        self.assertEqual(self.ledger.render_fact_request('alarm_result.returned_count'), '当前页记录数：2条')
        for text in ('共2条危险裂缝告警。', '告警总数为{{alarm_result.returned_count}}。'):
            self.assertEqual(self.compose(['alarm_result.total'], text).composer_mode, 'fallback')

    def test_query_time_formatting_and_semantic_deduplication(self):
        self.assertEqual(self.ledger.render_fact_request('alarm_result.start_time'),
                         '查询开始时间：2026-11-20 00:00:00（Asia/Shanghai）')
        refs = ['alarm_result.total', 'alarm_result.returned_count', 'alarm_result.type',
                'alarm_result.start_time', 'alarm_result.end_time', 'alarm_result.query_status']
        result = self.compose(refs + refs, content='')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.content.count('2026-11-20 00:00:00'), 1)
        self.assertEqual(result.content.count('共查询到4条危险裂缝告警'), 1)
        self.assertNotIn('告警总数：', result.content)
        self.assertNotIn('告警查询状态：', result.content)

    def test_aware_query_times_are_localized_to_shanghai(self):
        value = self.ledger.facts['alarm_result']
        value.update(start_time='2026-11-19T16:00:00+00:00', end_time='2026-11-22T16:00:00+00:00')
        self.assertEqual(self.ledger.resolve_fact('alarm_result.start_time')[1], '2026-11-20 00:00:00')

    def test_status_identifier_and_pixels_come_from_server(self):
        self.use(alarm=False, segment=True)
        self.assertEqual(self.ledger.render_fact_request('segmentation_result.detected'), '图像检测状态：已检出裂缝标记')
        self.assertEqual(self.ledger.render_fact_request('segmentation_result.pixels'), '裂缝像素数量：10个像素')
        result = self.compose(['segmentation_result.result_id'] * 2)
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.content.count('检测结果编号：' + 'e' * 32), 1)
        self.assertEqual(self.ledger.render_fact_request('segmentation_result.category'), '图像检测类别：普通裂缝')

    def test_dynamic_schema_for_alarm_image_both_and_no_results(self):
        for alarm, segment in ((True, False), (False, True), (True, True), (False, False)):
            self.use(alarm=alarm, segment=segment)
            props = composer_json_schema(self.ledger)['properties']['sections']['items']['properties']
            fact_schema = props['facts_to_show']
            if not alarm and not segment:
                self.assertEqual(fact_schema['maxItems'], 0)
            else:
                self.assertEqual(set(fact_schema['items']['enum']), set(self.ledger.presentation_catalog()))
                self.assertEqual(any(ref.startswith('alarm_result.') for ref in fact_schema['items']['enum']), alarm)
                self.assertEqual(any(ref.startswith('segmentation_result.') for ref in fact_schema['items']['enum']), segment)
            self.assertEqual(props['comparisons']['maxItems'], 6 if segment else 0)

    def test_inactive_or_missing_domain_is_rejected_even_if_marked_seen(self):
        for ref in ('segmentation_result.category', 'segmentation_result.result_id'):
            with self.assertRaises(InconsistentAnswer): self.ledger.render_fact_requests([ref], [], {ref})
        self.use(alarm=False, segment=True)
        self.assertEqual(self.compose(['alarm_result.type']).composer_mode, 'fallback')
        self.use(segment=True)
        self.ledger.execution_status.update(inspection_agent='failed', perception_agent='failed')
        self.assertEqual(self.ledger.presentation_catalog(), {})
        for ref in ('alarm_result.total', 'segmentation_result.category'):
            with self.assertRaises(InconsistentAnswer): self.ledger.render_fact_requests([ref], [], {ref})

    def test_no_arbitrary_record_or_identity_can_be_selected(self):
        for ref in ('alarm_result.records.24.type', 'alarm_result.id.999', 'segmentation_result.result_id.fake'):
            self.assertEqual(self.compose([ref]).composer_mode, 'fallback')
        for text in ('告警ID=999。', '告警发生时间：2025-01-01 00:00:00。'):
            self.assertEqual(self.compose(['alarm_result.total'], text).composer_mode, 'fallback')

    def test_no_measurements_or_bad_values_appear_as_valid_choices(self):
        self.use(segment=True)
        segment = self.ledger.facts['segmentation_result']
        segment['metrics'] = {**METRICS, 'avg_width_px': None, 'image_width': None}
        catalog = self.ledger.presentation_catalog()
        self.assertNotIn('segmentation_result.avg_width', catalog)
        self.assertNotIn('segmentation_result.crack_pixel_ratio', catalog)
        props = composer_json_schema(self.ledger)['properties']['sections']['items']['properties']
        self.assertNotIn('segmentation_result.avg_width', props['comparisons']['items']['properties']['left']['enum'])
        self.assertIn('segmentation_result.max_width', catalog)
        self.assertIn('segmentation_result.width_difference_px', catalog)
        with self.assertRaises(InconsistentAnswer):
            self.ledger.render_fact_requests(['segmentation_result.avg_width'], [], set())
        self.assertEqual(self.ledger.render_fact_requests([], [{'type': 'width_difference',
            'left': 'segmentation_result.max_width', 'right': 'segmentation_result.min_width'}], set()),
            ['最大宽度比最小宽度高 2.00 px。'])
        segment['metrics'] = {**METRICS, 'avg_width_px': None, 'min_width_px': None, 'max_width_px': None}
        self.assertEqual(composer_json_schema(self.ledger)['properties']['sections']['items']['properties']['comparisons']['maxItems'], 0)
        for changes, ref in (({'total': True}, 'alarm_result.total'),
                             ({'type': 'NONE'}, 'alarm_result.type'),
                             ({'start_time': 'not a date'}, 'alarm_result.start_time')):
            original = dict(self.ledger.facts['alarm_result'])
            self.ledger.facts['alarm_result'].update(changes)
            self.assertNotIn(ref, self.ledger.presentation_catalog())
            with self.assertRaises(InconsistentAnswer): self.ledger.render_fact_requests([ref], [], {ref})
            self.ledger.facts['alarm_result'] = original
        segment['result_id'] = 'invented-id'
        self.assertNotIn('segmentation_result.result_id', self.ledger.presentation_catalog())

    def test_concrete_false_image_classification_is_still_rejected(self):
        for segment in (False, True):
            self.use(segment=segment)
            for text in ('本轮图片检测结果为危险裂缝。', '历史危险告警说明当前图片检测类别为危险裂缝。',
                         '检测结果为无裂缝。', '已经完成图像检测，检测类别为危险裂缝。',
                         '本轮检测结论为危险裂缝。', '图片检测为危险裂缝。', '本次检测到危险裂缝。'):
                with self.subTest(segment=segment, text=text):
                    self.assertEqual(self.compose(['alarm_result.type'], text).composer_mode, 'fallback')
        self.assertEqual(self.compose(['alarm_result.type'], '告警查询类型为普通裂缝。').composer_mode, 'fallback')

    def test_cross_domain_placeholders_cannot_mislabel_categories(self):
        self.use(segment=True)
        for text in ('检测类别为{{alarm_result.type}}。', '告警类型为{{segmentation_result.category}}。'):
            with self.assertRaises(InconsistentAnswer): self.ledger.render_prose(text)

    def test_empty_success_failure_and_unexecuted_are_distinct(self):
        self.ledger.facts['alarm_result'].update(total=0, returned_count=0, records=[])
        self.assertEqual(self.ledger.render_fact_request('alarm_result.total'), '告警总数：0条')
        self.assertEqual(self.ledger.render_fact_request('alarm_result.query_status'), '告警查询状态：查询成功')
        self.use(alarm=False)
        self.assertEqual(self.ledger.presentation_catalog(), {})
        for text in ('本次查询没有告警。', '已经完成告警查询。', '告警查询成功，共0条危险裂缝告警。'):
            self.assertEqual(self.compose(content=text).composer_mode, 'fallback')
        self.use()
        self.ledger.execution_status['inspection_agent'] = 'failed'
        with self.assertRaises(InconsistentAnswer): self.ledger.resolve_fact('alarm_result.total')

    def test_valid_structured_facts_do_not_license_fake_sources_or_approval(self):
        for text in ('根据虚构手册要求必须立即封桥。', '该SOP已经正式批准。', '已经保存告警。'):
            self.assertEqual(self.compose(['alarm_result.type'], text).composer_mode, 'fallback')
        section = {'title': '建议', 'content': '建议人工复核。', 'fact_refs': ['alarm_result'],
                   'source_refs': ['forged'], 'facts_to_show': ['alarm_result.type'], 'comparisons': []}
        self.assertEqual(self.compose(sections=[section]).composer_mode, 'fallback')

    def test_existing_numeric_arithmetic_is_unchanged(self):
        self.use(alarm=False, segment=True)
        result = self.ledger.render_fact_requests(['segmentation_result.crack_pixel_ratio'],
            [{'type': 'width_difference', 'left': 'segmentation_result.max_width', 'right': 'segmentation_result.avg_width'}], set())
        self.assertEqual(result, ['裂缝像素占比：5.21%', '最大宽度比平均宽度高 1.00 px。'])
