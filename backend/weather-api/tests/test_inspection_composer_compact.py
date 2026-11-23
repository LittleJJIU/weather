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
from composer_compact_fixtures import inputs, ADVICE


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
                advice = result.content.split('**处理建议**\n\n')[1].split('\n\n')[0]
                self.assertLessEqual(advice.count('。'), 3)
                self.assertEqual(len(advice.splitlines()), 3)
                self.assertTrue(all(line.endswith('。') for line in advice.splitlines()))
                self.assertLess(result.content.index('未经标定不能'), result.content.index('参考：'))
                self.assertLess(result.content.index('告警分级不能'), result.content.index('参考：'))
                self.assertTrue(result.content.split('参考：', 1)[1].endswith('。'))
                self.assertNotIn('\n', result.content.split('参考：', 1)[1])
                self.assertEqual(advice.count('人工复核'), 1)
                self.assertEqual(advice.count('相关资料'), 1)
                self.assertEqual(advice.count('负责人'), 1)
                self.assertIn('原始图像与告警位置', advice)
                self.assertIn('未经标定不能', result.content)
                self.assertNotIn('未完成部分', result.content)
                self.assertEqual(result.content.count('草案参考'), 1)
                self.assertNotIn('本轮未取得已批准', result.content)
                self.assertNotIn(data.verified_sources[0]['content'], result.content)
                self.assertLess(len(result.content), 550)
        self.assertEqual(llm.composer_mode, 'llm')
        self.assertEqual(fallback.composer_fallback_reason, 'composer_json_invalid')
        advice, _ = composer._compact_advice(['建议进行人工复核。','联系项目负责人安排人工复核。'], EvidenceLedger.build(data))
        self.assertEqual(''.join(advice).count('人工复核'), 1)
        self.assertIn('联系项目负责人安排人工复核', ''.join(advice))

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
        self.assertIn('**未完成部分**', result.content)
        self.assertEqual(result.content.count('知识部分处理失败'), 1)
        self.assertFalse(result.sources)
        self.assertIn('ID=26', result.content)
        self.assertIn('未经标定不能', result.content)

    def test_invalid_extra_sentence_still_audited_before_compaction(self):
        result, _ = self.compose(response(ADVICE+'共999条危险裂缝告警。'))
        self.assertEqual(result.composer_fallback_reason, 'composer_inconsistent_wrong_alarm_total')
