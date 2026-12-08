"""Compact answers and safe, distinguishable Composer failure diagnostics."""
import json
import unittest
from dataclasses import replace
from unittest.mock import Mock
import requests
from fastapi import HTTPException
from app.services.inspection_agent import response_composer as composer
from app.services.inspection_agent.answer_evidence import EvidenceLedger, InconsistentAnswer
from app.services.inspection_agent.chat_debug import build_debug_summary
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
from tests.fixtures.composer_compact_fixtures import inputs, ADVICE


def response(text=ADVICE):
    return {'content':json.dumps({'summary':'以下综合已取得的告警结果。','sections':[
        {'title':'建议','content':text,'fact_refs':[],'source_refs':['source_1','source_2']}], 'missing_parts':[]}, ensure_ascii=False)}


class CompactComposerTest(unittest.TestCase):
    def compose(self, reply=None, error=None, control=None):
        data, base = inputs()
        model = Mock(side_effect=error, return_value=(reply or response(), 'mock'))
        result = composer.ResponseComposer(model).compose(data, base, control or RequestControl(OrchestrationLimits()))
        return result, model

    def test_llm_and_fallback_share_short_advice_and_complete_facts(self):
        data, base = inputs()
        llm, _ = self.compose()
        fallback, _ = self.compose({'content':'invalid json'})
        for result in (base, llm, fallback):
            with self.subTest(mode=result.composer_mode):
                for text in ('2条危险裂缝告警','ID=24','ID=26','2026-11-22 10:12:00','2026-11-20 09:35:00',
                             '1.5px','3.2px','1.2px','2.75px','平均宽度未知'):
                    self.assertIn(text, result.content)
                self.assertEqual(result.sources, base.sources)
                advice = result.content.split('\n\n')[1]
                self.assertLessEqual(advice.count('。'), 3)
                self.assertEqual(len(advice.splitlines()), 3)
                self.assertTrue(all(line.endswith('。') for line in advice.splitlines()))
                self.assertLess(result.content.index('未经标定不能'), result.content.index('参考：'))
                self.assertNotIn('告警分级不能直接作为结构安全结论', result.content)
                self.assertEqual(len(result.content.split('\n\n')), 3)
                self.assertTrue(result.content.split('参考：', 1)[1].endswith('。'))
                self.assertNotIn('\n', result.content.split('参考：', 1)[1])
                self.assertEqual(advice.count('人工复核'), 1)
                self.assertEqual(advice.count('相关资料'), 1)
                self.assertEqual(advice.count('负责人'), 1)
                self.assertIn('原始图像与告警位置', advice)
                self.assertIn('未经标定不能', result.content)
                self.assertNotIn('未完成部分', result.content)
                self.assertEqual(result.content.count('草案'), 1)
                self.assertNotIn('本轮未取得已批准', result.content)
                self.assertNotIn(data.verified_sources[0]['content'], result.content)
                self.assertLess(len(result.content), 550)
        self.assertEqual(llm.composer_mode, 'llm')
        self.assertEqual(fallback.composer_fallback_reason, 'composer_json_invalid')
        advice, _ = composer._compact_advice(['建议进行人工复核。','联系项目负责人安排人工复核。'], EvidenceLedger.build(data))
        self.assertEqual(''.join(advice).count('人工复核'), 1)
        self.assertIn('联系项目负责人开展人工复核', ''.join(advice))

    def test_failure_categories_and_no_retry(self):
        cases = [({'content':'{'}, None, 'composer_json_invalid'),
                 (None, TimeoutError('PRIVATE_TIMEOUT'), 'composer_model_timeout'),
                 (None, requests.Timeout('PRIVATE_REQUEST'), 'composer_model_timeout'),
                 (None, HTTPException(504, {'code':'model_timeout','message':'PRIVATE'}), 'composer_model_timeout'),
                 (None, HTTPException(503, {'code':'model_unavailable','message':'PRIVATE'}), 'composer_model_unavailable'),
                 (response('共99条危险裂缝告警。'), None, 'composer_inconsistent_wrong_alarm_total'),
                 (response('SOP要求立即封桥。'), None, 'composer_inconsistent_unsupported_project_requirement'),
                 (None, InconsistentAnswer('private_secret'), 'composer_inconsistent_answer_invalid'),
                 (None, HTTPException(502, {'code':'private_secret','message':'PRIVATE_BODY'}), 'composer_output_invalid_or_unavailable'),
                 (None, RuntimeError('PRIVATE_BODY'), 'composer_output_invalid_or_unavailable')]
        for reply, error, reason in cases:
            with self.subTest(reason=reason):
                control = RequestControl(OrchestrationLimits())
                result, model = self.compose(reply, error, control)
                self.assertEqual(result.composer_mode, 'fallback')
                self.assertEqual(result.composer_fallback_reason, reason)
                self.assertEqual(build_debug_summary(result).composer_fallback_reason, reason)
                self.assertNotIn('PRIVATE', build_debug_summary(result).json())
                self.assertEqual(model.call_count, 1)
                self.assertEqual(control.model_calls, 1)
        control = RequestControl(OrchestrationLimits(max_model_calls=1)); control.reserve_model()
        result, model = self.compose(control=control)
        model.assert_not_called()
        self.assertEqual(result.composer_fallback_reason, 'orchestration_model_limit')
        self.assertEqual(build_debug_summary(result).composer_fallback_reason, 'orchestration_model_limit')
        control = RequestControl(OrchestrationLimits()); control.deadline = 0
        result, model = self.compose(control=control)
        model.assert_not_called()
        self.assertEqual(result.composer_fallback_reason, 'orchestration_timeout')

    def test_debug_allowlist_rejects_even_identifier_shaped_secrets(self):
        _, base = inputs()
        for code in ('private_secret', 'token_in_model_body', 'composer_inconsistent_private_secret', 'https://secret', {'bad':'value'}):
            result = replace(base, composer_mode='fallback', composer_fallback_reason=code)
            debug = build_debug_summary(result)
            self.assertEqual(debug.composer_fallback_reason, 'composer_output_invalid_or_unavailable')
        self.assertEqual(build_debug_summary(replace(base, composer_mode='llm', composer_fallback_reason='orchestration_model_limit')).composer_fallback_reason, '')

    def test_actual_failure_and_safety_are_not_trimmed(self):
        data, base = inputs()
        failed = replace(data.agent_results[1], status='failed', content='untrusted', error_code='agent_execution_error')
        result = composer.deterministic_compose(base.routing, [data.agent_results[0],failed], data.user_request)
        self.assertNotIn('**未完成部分**', result.content)
        self.assertEqual(result.content.count('未能核实所需资料'), 1)
        self.assertEqual(result.completion_status, 'partial')
        self.assertFalse(result.sources)
        self.assertIn('ID=26', result.content)
        self.assertIn('未经标定不能', result.content)

    def test_invalid_extra_sentence_still_audited_before_compaction(self):
        result, _ = self.compose(response(ADVICE+'共999条危险裂缝告警。'))
        self.assertEqual(result.composer_fallback_reason, 'composer_inconsistent_wrong_alarm_total')

    def test_overlapping_review_checklists_become_one_evidence_driven_chain(self):
        data, base = inputs()
        text = ('核查真实来源：核查图像是否来自真实采集，排除演示数据、历史回放或未注明时间的素材。'
                '分割真实性：检查裂缝分割是否与实际裂缝的几何形状一致，排除光照、阴影、纹理等误检因素。'
                '核对原始图像与告警位置，排除误检和重复记录。'
                '人工复核：所有危险裂缝告警必须人工复核。'
                '保留相关资料并联系项目负责人安排人工复核。')
        results = [replace(result, content=text) for result in data.agent_results]
        result = composer.deterministic_compose(base.routing, results, data.user_request)
        advice = result.content.split('\n\n')[1]
        self.assertEqual(advice, '建议优先核查原始图像与告警位置，排除误检或重复记录，保留相关资料并联系项目负责人开展人工复核。')
        self.assertEqual(advice.count('人工复核'), 1)
        self.assertEqual(advice.count('误检'), 1)
        self.assertEqual(advice.count('核查'), 1)
        self.assertEqual(result.sources, base.sources)
        self.assertIn('参考：巡检 SOP 第 7.1、7.2 节（草案，尚未正式批准）。', result.content)
        self.assertNotIn('原文', result.content)
        self.assertNotIn('所有危险裂缝告警必须', result.content)

    def test_conditions_negation_and_specific_review_records_are_not_generalized(self):
        data, _ = inputs()
        ledger = EvidenceLedger.build(data)
        for text in ('如果出现持续扩展，应联系负责人。', '不要联系项目负责人。',
                     '比较同尺度复测记录。', '保留带位置的复测记录。'):
            advice, safety = composer._compact_advice([text], ledger)
            self.assertIn(text, advice+safety)
        for text in ('仅联系已授权的负责人。', '联系学校负责人。', '不联系项目负责人。'):
            # Qualified contacts cannot become an unconditional project contact.
            self.assertFalse(composer._workflow_actions(text))

    def test_unspecified_review_steps_are_not_invented(self):
        data, _ = inputs()
        ledger = EvidenceLedger.build(data)
        advice, _ = composer._compact_advice(['建议保留相关资料。'], ledger)
        self.assertEqual(advice, ['建议保留相关资料。'])
        self.assertNotIn('人工复核', ''.join(advice))
        self.assertNotIn('负责人', ''.join(advice))
        advice, _ = composer._compact_advice(['联系指定业务负责人。'], ledger)
        self.assertEqual(advice, ['建议联系指定业务负责人。'])
