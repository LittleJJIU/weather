"""Structured facts never depend on natural-language measurement grammar."""
import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer
from app.services.inspection_agent.numeric_facts import SegmentationFacts, InvalidMeasurement
from app.services.inspection_agent.response_composer import ResponseComposer, composer_json_schema
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
import tests.integration.test_inspection_phase5 as phase5

PREFIX = 'segmentation_result.'
MIN, MAX, AVG = (PREFIX + key + '_width' for key in ('min', 'max', 'avg'))
RATIO = PREFIX + 'crack_pixel_ratio'


def comparison(left=MAX, right=AVG, **extra):
    return {'type': 'width_difference', 'left': left, 'right': right, **extra}


class StructuredFactsTest(unittest.TestCase):
    def setUp(self):
        self.data, self.base = phase5.ComposerContractTest().inputs()
        self.metrics = {**self.data.verified_facts[0]['metrics'], 'min_width_px': 2.0,
                        'max_width_px': 4.0, 'avg_width_px': 3.0,
                        'crack_pixels': 10, 'image_width': 16, 'image_height': 12}
        self.set_metrics(self.metrics)

    def set_metrics(self, metrics):
        self.data = replace(self.data, verified_facts=({**self.data.verified_facts[0], 'metrics': metrics},))
        self.ledger = EvidenceLedger.build(self.data)

    def compose(self, facts=(), comparisons=(), text='建议结合原始图像人工复核标记边界。', **extra):
        section = {'title': '分析与建议', 'content': text, 'fact_refs': ['segmentation_result'],
                   'source_refs': [], 'facts_to_show': list(facts), 'comparisons': list(comparisons)}
        payload = {'summary': '', 'sections': [section], 'missing_parts': [], **extra}
        self.control = RequestControl(OrchestrationLimits())
        self.calls = []
        def complete(messages, *args, **kwargs):
            self.calls.append((json.loads(messages[0]['content']), kwargs))
            return {'content': json.dumps(payload, ensure_ascii=False)}, 'mock'
        return ResponseComposer(complete).compose(self.data, self.base, self.control)

    def test_individual_width_selection_is_typed_and_deduplicated_against_authority(self):
        typed = SegmentationFacts(self.metrics)
        for ref, expected in ((MAX, '最大宽度：4.00 px'), (AVG, '平均宽度：3.00 px'), (MIN, '最小宽度：2.00 px')):
            self.assertEqual(typed.render_fact_request(ref), expected)
            result = self.compose([ref, ref])
            self.assertEqual(result.composer_mode, 'llm')
            self.assertEqual(result.content.count(expected), 1)

    def test_difference_direction_equality_and_minimum(self):
        for request, expected in ((comparison(), '最大宽度比平均宽度高 1.00 px。'),
                                  (comparison(MAX, MIN), '最大宽度比最小宽度高 2.00 px。'),
                                  (comparison(AVG, MAX), '平均宽度比最大宽度低 1.00 px。')):
            result = self.compose(comparisons=[request])
            self.assertEqual(result.composer_mode, 'llm')
            self.assertIn(expected, result.content)
        self.set_metrics({**self.metrics, 'avg_width_px': 4.0})
        result = self.compose(comparisons=[comparison()])
        self.assertIn('最大宽度与平均宽度相等。', result.content)
        self.assertNotIn('高 0.00', result.content)

    def test_structured_path_never_passes_generated_numbers_through_ground(self):
        original = SegmentationFacts.ground
        def guard(typed, text, protect):
            if self.calls:  # Agent proposals are independently validated before the model call.
                self.assertNotIn('1.00', text)
                self.assertNotIn('5.21', text)
            return original(typed, text, protect)
        for text in ('建议对照原图人工复核。', '较宽区域可优先复查边界，并留存记录。',
                     '最大宽度与平均宽度描述不同的统计特征，建议结合原图复核。'):
            with patch.object(SegmentationFacts, 'ground', guard):
                result = self.compose([RATIO], [comparison()], text)
            self.assertEqual(result.composer_mode, 'llm')
            self.assertIn('1.00 px', result.content)
            self.assertIn('裂缝像素占比：5.21%', result.content)
            self.assertEqual(self.control.model_calls, 1)
            payload = self.calls[0][0]
            self.assertEqual(payload['fact_values'][MAX], {'rendered_by_server': True})
            self.assertEqual(payload['verified_derived_facts']['max_avg_difference_px'],
                             {'unit': 'px', 'precision': 2})
            self.assertNotIn('1.00', payload['agent_responses'][0]['content'])

    def test_derived_slots_and_reverse_requests_deduplicate_across_sections(self):
        section = {'title': '补充', 'content': '', 'fact_refs': [], 'source_refs': [],
                   'facts_to_show': [PREFIX + 'max_avg_difference_px'],
                   'comparisons': [comparison(), comparison(AVG, MAX)]}
        result = self.compose(sections=[section, section])
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.content.count('1.00 px'), 1)

    def test_comparison_alone_is_useful_synthesis(self):
        result = self.compose(comparisons=[comparison()], text='')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertIn('1.00 px', result.content)
        result = self.compose([MAX], text='')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertEqual(result.content.count('最大宽度：4.00 px'), 1)

    def test_closed_dynamic_schema(self):
        schema = composer_json_schema(self.ledger)
        props = schema['properties']['sections']['items']['properties']
        self.assertEqual(set(props), {'title', 'content', 'fact_refs', 'source_refs', 'facts_to_show', 'comparisons'})
        self.assertIn(MAX, props['facts_to_show']['items']['enum'])
        self.assertIn(RATIO, props['facts_to_show']['items']['enum'])
        self.assertFalse(props['comparisons']['items']['additionalProperties'])
        self.assertEqual(props['comparisons']['items']['properties']['type']['enum'], ['width_difference'])
        self.set_metrics({**self.metrics, 'image_width': None})
        self.assertNotIn(RATIO, self.ledger.presentation_catalog())
        self.data = replace(self.data, verified_facts=())
        empty = composer_json_schema(EvidenceLedger.build(self.data))['properties']['sections']['items']['properties']
        self.assertEqual(empty['facts_to_show']['maxItems'], 0)
        self.assertEqual(empty['comparisons']['maxItems'], 0)

    def test_unknown_fields_operators_literals_and_malformed_arrays_fail(self):
        for facts, comparisons in ((['unknown'], []), ([{'field': MAX, 'value': 4}], []),
                ([], [comparison(type='ratio')]), ([], [comparison(result=1)]),
                ([], [comparison(left='unknown')]), ([], [comparison(left=MAX, right=MAX)]),
                ([], [comparison(left=[])]), ([], [None]), ([MAX] * 13, []),
                ([], [comparison()] * 7)):
            with self.subTest(facts=facts, comparisons=comparisons):
                result = self.compose(facts, comparisons)
                self.assertEqual(result.composer_mode, 'fallback')
                self.assertEqual(result.content, self.base.content)
                self.assertNotEqual(result.composer_fallback_reason, 'composer_output_invalid_or_unavailable')
        for facts, comparisons in ((None, []), ([], {})):
            with self.assertRaises(InconsistentAnswer):
                self.ledger.render_fact_requests(facts, comparisons, set())

    def test_unknown_mean_wrong_units_missing_dimensions_and_bad_types_fail(self):
        for key, value, ref, requests in (
                ('avg_width_px', None, AVG, [comparison()]),
                ('width_unit', 'mm', MAX, [comparison()]),
                ('max_width_px', True, MAX, [comparison()]),
                ('max_width_px', float('nan'), MAX, [comparison()]),
                ('avg_width_px', '3', AVG, [comparison()]),
                ('image_width', None, RATIO, []), ('image_height', 0, RATIO, []),
                ('crack_pixels', 999, RATIO, [])):
            with self.subTest(key=key, value=value):
                self.set_metrics({**self.metrics, key: value})
                with self.assertRaises(InconsistentAnswer):
                    self.ledger.render_fact_requests([ref], requests, set())

    def test_no_executed_detection_cannot_request_measurements(self):
        self.ledger.execution_status['perception_agent'] = 'failed'
        with self.assertRaises(InconsistentAnswer):
            self.ledger.render_fact_requests([MAX], [comparison()], set())
        self.assertEqual(self.ledger.presentation_catalog(), {})
        failed = replace(self.data.agent_results[0], status='failed', content='')
        self.data = replace(self.data, verified_facts=(),
                            agent_results=(failed, self.data.agent_results[1]),
                            execution_status=(('perception_agent', 'failed'), ('knowledge_agent', 'success')))
        result = self.compose([MAX], [comparison()])
        self.assertEqual(result.composer_mode, 'fallback')
        self.assertEqual(result.content, self.base.content)

    def test_structured_requests_do_not_hide_unsafe_free_text(self):
        for text in ('最大宽度为99px。', '本次共检测出三条裂缝。', '最大宽度为4mm。',
                     '已经保存告警。', '根据伪造手册要求必须立即封桥。', '该SOP已正式批准。',
                     '如需进一步分析，可联系知识 Agent 获取专业支持。',
                     '最大宽度为4.00像素，平均宽度为3.00像素，二者差值为1.00像素。'):
            with self.subTest(text=text):
                result = self.compose([MAX], [comparison()], text)
                self.assertEqual(result.composer_mode, 'fallback')
                self.assertEqual(result.content, self.base.content)
        for field, value in (('summary', '最大宽度为99px。'), ('missing_parts', ['平均宽度为99px。'])):
            result = self.compose([MAX], [comparison()], **{field: value})
            self.assertEqual(result.composer_mode, 'fallback')
        bad = {'title': '最大宽度为99px。', 'content': '', 'fact_refs': [], 'source_refs': [],
               'facts_to_show': [MAX], 'comparisons': [comparison()]}
        self.assertEqual(self.compose(sections=[bad]).composer_mode, 'fallback')

    def test_even_correct_free_text_numbers_cannot_duplicate_structured_values(self):
        for text in ('最大宽度比平均宽度高1.00 px，建议人工复核。',
                     '最大宽度为4.00 px，建议复核。',
                     '最大宽度为{{segmentation_result.max_width}}，建议复核。'):
            result = self.compose([MAX], [comparison()], text)
            self.assertEqual(result.composer_mode, 'fallback')
            self.assertEqual(result.composer_fallback_reason, 'composer_inconsistent_free_text_business_value')
            self.assertEqual(result.content, self.base.content)

    def test_ordinary_list_numbers_are_not_current_business_values(self):
        result = self.compose(comparisons=[comparison()], text='建议按步骤1复核原图，按步骤2保留记录。')
        self.assertEqual(result.composer_mode, 'llm')
        self.assertIn('步骤1复核原图', result.content)

    def test_rag_paraphrase_and_alarm_count_guard_remain(self):
        from tests.fixtures.composer_compact_fixtures import inputs
        self.data, self.base = inputs()
        section = {'title': '复核建议', 'content': '参考巡检SOP草案，建议结合现场条件复测并保留记录。',
                   'fact_refs': ['alarm_result'], 'source_refs': ['source_1'],
                   'facts_to_show': [], 'comparisons': []}
        result = self.compose(sections=[section])
        self.assertEqual(result.composer_mode, 'llm')
        section['content'] = '检测到2处独立裂缝。'
        self.assertEqual(self.compose(sections=[section]).composer_mode, 'fallback')
        section['content'] = '建议对照原图人工复核。'
        section['source_refs'] = ['invented_source']
        self.assertEqual(self.compose(sections=[section]).composer_mode, 'fallback')

    def test_single_agent_keeps_existing_server_report_and_call_budget(self):
        self.data = replace(self.data, agent_results=self.data.agent_results[:1])
        result = self.compose([MAX], [comparison()])
        self.assertEqual(result.composer_mode, 'single')
        self.assertEqual(self.control.model_calls, 0)
        self.assertEqual(result.content, self.base.content)

    def test_deterministic_fallback_also_rejects_internal_agent_names(self):
        from app.services.inspection_agent.response_composer import deterministic_compose
        from app.services.inspection_agent.routing import RoutingDecision
        results = (self.data.agent_results[0], replace(self.data.agent_results[1],
                   content='建议联系 Knowledge Agent 获取专业支持。'))
        decision = RoutingDecision('perception_agent', supporting_agents=('knowledge_agent',), requires_perception=True)
        base = deterministic_compose(decision, results)
        self.assertNotIn('Agent', base.content)
        self.assertIn('最大宽度：', base.content)
        self.assertEqual(base.status, 'degraded')
