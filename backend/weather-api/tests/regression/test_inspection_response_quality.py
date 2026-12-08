"""Presentation regressions: evidence requirements remain unchanged."""
import json
import unittest
from dataclasses import replace
from unittest.mock import Mock, patch
from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.response_composer import ComposerInput, ResponseComposer, deterministic_compose
from app.services.inspection_agent.answer_evidence import EvidenceLedger
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
from app.services.inspection_agent.routing import RoutingDecision, INSPECTION, KNOWLEDGE
from tests.integration.test_inspection_multi_agent import alarm_result
from tests.integration.test_inspection_agent_rag_tool import knowledge_result
from tests.fixtures.inspection_phase5_fixtures import FlowFixture


class ResponseQualityTest(unittest.TestCase):
    def inputs(self, *, draft=False, failed=False, count=2, text=None):
        raw = knowledge_result()
        chunk = raw['chunks'][0]
        chunk['content'] = '复核人员应保留同尺度复测记录并核对分割边界。' + '应记录现场变化并对照既有影像核对异常区域。' * 10
        if draft: chunk.update(knowledge_status='experimental', approval_status='待审批')
        raw['chunks'] = [{**chunk, 'chunk_id': 'chunk-'+str(i), 'section': '复核' + str(i)} for i in range(count)]
        raw['returned_count'] = count
        public = [{k: c[k] for k in ('document_id','chunk_id','title','section')} for c in raw['chunks']]
        knowledge = AgentResult(KNOWLEDGE, 'failed' if failed else 'success', text or
            '建议进行人工复核。一般建议开展人工复核。比较同尺度复测记录。保留带位置的复测记录。',
            sources=public, evidence={'knowledge_execution': {'state': 'FOUND'}, 'tool_executions': [
                {'name': 'search_inspection_knowledge', 'handler_executed': True, 'result': raw}]})
        value = alarm_result({'type':'DANGER','start_time':'2026-11-20 00:00:00','end_time':'2026-11-23 00:00:00'})
        value['records'][0].update(min_width_px=2.1, max_width_px=7.8, avg_width_px=None)
        inspection = AgentResult(INSPECTION, 'success', '建议进行人工复核。', evidence={
            'alarm_query_succeeded': True, 'tool_executions':[{'name':'get_recent_alarms', 'handler_executed':True,
                'alarm_query_succeeded':True, 'result':value}]})
        decision = RoutingDecision(INSPECTION, supporting_agents=(KNOWLEDGE,), requires_alarm=True)
        results = [inspection, knowledge]
        data = ComposerInput.from_audited('查询并结合项目SOP建议', decision, results)
        return data, deterministic_compose(decision, results, data.user_request), raw

    def compose(self, data, base, prose=None, invalid=False):
        model = Mock(return_value=({'content': 'invalid'} if invalid else {'content': json.dumps({
            'summary':'建议结合告警记录安排复核。', 'sections':[{'title':'建议', 'content':prose or '一般建议人工复核并保留复测记录。',
                'fact_refs':[], 'source_refs':list(EvidenceLedger.build(data).sources)}], 'missing_parts':[]}, ensure_ascii=False)}, 'mock'))
        result = ResponseComposer(model).compose(data, base, RequestControl(OrchestrationLimits()))
        self.assertEqual(model.call_count, 1)
        return result

    def test_multiple_chunks_same_document_sources_and_internal_evidence_retained(self):
        data, base, raw = self.inputs()
        self.assertEqual(len(data.verified_sources), 2)
        for result in (base, self.compose(data, base), self.compose(data, base, invalid=True)):
            self.assertEqual(len(result.sources), 2)
            self.assertEqual(set(result.sources[0]), {'document_id','chunk_id','title','section'})
            self.assertNotIn(raw['chunks'][0]['content'], result.content)
            self.assertNotIn('> 原文：', result.content)
            self.assertNotIn('chunk-0', result.content)
            for fact in ('4条危险裂缝告警','ID=1','2026-11-23 00:00:00','2.1px','7.8px','平均宽度未知'):
                self.assertIn(fact, result.content)
        self.assertEqual(self.compose(data, base).composer_mode, 'llm')
        self.assertEqual(self.compose(data, base, invalid=True).composer_mode, 'fallback')

    def test_conservative_synonyms_keep_distinct_qualified_advice(self):
        _, base, _ = self.inputs()
        self.assertEqual(base.content.count('人工复核'), 1)
        self.assertIn('比较同尺度复测记录', base.content)
        self.assertIn('保留带位置的复测记录', base.content)

    def test_tables_quotes_and_long_verbatim_prose_do_not_leak(self):
        data, base, raw = self.inputs()
        # Use an exact paragraph without sentence boundaries.
        chunk = raw['chunks'][0]['content']
        knowledge = replace(data.agent_results[1], content='### 原始资料\n> '+chunk+'\n|步骤|要求|\n|---|---|\n|复核|现场复测|\n一般建议保留复测记录。')
        result = deterministic_compose(base.routing, [data.agent_results[0], knowledge])
        self.assertNotIn('|', result.content)
        self.assertNotIn('> ', result.content)
        self.assertIn('保留复测记录', result.content)
        self.assertEqual(self.compose(data, base, prose=chunk).composer_mode, 'fallback')

    def test_failed_producer_cannot_promote_successful_rag_trace(self):
        data, base, raw = self.inputs(failed=True)
        self.assertFalse(data.verified_sources)
        self.assertFalse(base.sources)
        for result in (base, self.compose(data, base), self.compose(data, base, invalid=True)):
            self.assertEqual(result.status, 'degraded')
            self.assertIn('4条危险裂缝告警', result.content)
            self.assertIn('资料', result.content)
            self.assertIn('未', result.content)
            self.assertNotIn('参考依据', result.content)
            self.assertNotIn(raw['chunks'][0]['title'], result.content)
        def complete(messages, *a, **kw):
            payload = json.loads(messages[0]['content'])
            self.assertFalse(payload['sources'])
            self.assertEqual(payload['agent_responses'][1]['content'], '')
            return {'content':'invalid'}, 'mock'
        ResponseComposer(complete).compose(data, base, RequestControl(OrchestrationLimits()))

    def test_draft_not_promoted_and_unsupported_requirements_rejected(self):
        data, base, _ = self.inputs(draft=True)
        self.assertIn('草案', base.content)
        self.assertEqual(self.compose(data, base, '根据已批准的SOP，要求保留同尺度复测记录并核对分割边界。').composer_mode, 'fallback')
        data, base, _ = self.inputs()
        self.assertEqual(self.compose(data, base, 'SOP要求立即封桥。').composer_mode, 'fallback')
        for text in ('共99条危险裂缝告警。','告警 ID=999。','最大宽度为7.8毫米。'):
            self.assertEqual(self.compose(data, base, text).composer_mode, 'fallback')
        # Safe general paraphrase needs no relaxation of normative entailment.
        self.assertEqual(self.compose(data, base, '一般建议核对影像边界，留存可供后续比较的复测记录。').composer_mode, 'llm')

    def test_single_general_and_knowledge_use_zero_composer_calls(self):
        data, _, _ = self.inputs()
        for agent in (AgentResult('general_agent','success','你好。'), data.agent_results[1]):
            decision = RoutingDecision(agent.agent_name)
            packet = ComposerInput.from_audited('人工复核方法', decision, [agent])
            base = deterministic_compose(decision, [agent])
            model = Mock()
            result = ResponseComposer(model).compose(packet, base, RequestControl(OrchestrationLimits()))
            model.assert_not_called()
            self.assertEqual(result.composer_mode, 'single')
            self.assertNotIn('原文：', result.content)

    def test_no_source_sop_claim_rejected(self):
        data, base, _ = self.inputs(failed=True)
        self.assertEqual(self.compose(data, base, '根据项目SOP要求保留同尺度复测记录并核对分割边界。').composer_mode, 'fallback')

    def test_real_orchestration_empty_and_sequential_modes(self):
        for primary in ('alarm_query','perception_query'):
            for rag in ('found','empty'):
                for mode in ('normal','invalid'):
                    with self.subTest(primary=primary, rag=rag, mode=mode):
                        flow = FlowFixture(); flow.setUp()
                        try:
                            result, actual = flow.run_case({'message':'查询最近三天告警并根据SOP建议' if primary=='alarm_query' else '检测图片并根据SOP建议',
                                'primary_intent':primary,'secondary_intents':['knowledge_query'],
                                'attachments':'image' if primary=='perception_query' else 'none', 'rag':rag, 'composer':mode})
                            self.assertEqual(result.composer_mode, 'deterministic')
                            self.assertEqual(actual['composer_calls'],0)
                            self.assertEqual(bool(result.sources), rag=='found')
                            self.assertEqual(len(actual['handlers']), 2)
                            if rag=='empty': self.assertNotIn('没有任何相关规范', result.content)
                        finally: flow.doCleanups()

    def test_agent_failure_after_successful_rag_isolated_through_orchestrator(self):
        from tests.integration.test_inspection_agent_tools import final
        def fail_knowledge(content):
            if content.startswith('根据本轮真实资料'):
                raise RuntimeError('synthetic final generation failure after RAG')
            return final(content)
        flow = FlowFixture(); flow.setUp()
        try:
            with patch('tests.fixtures.inspection_phase5_fixtures.final', side_effect=fail_knowledge):
                result, actual = flow.run_case({'message':'查询最近三天危险裂缝告警并结合SOP建议',
                    'primary_intent':'alarm_query', 'secondary_intents':['knowledge_query'], 'rag':'found'})
            self.assertIn(('knowledge_agent','search_inspection_knowledge'), actual['handlers'])
            self.assertEqual(result.agent_results[1].status, 'failed')
            self.assertEqual(result.status, 'degraded')
            self.assertFalse(result.sources)
            self.assertIn('4条危险裂缝告警', result.content)
            self.assertEqual(result.user_message, '')
            self.assertEqual(result.completion_status, 'partial')
            self.assertIn('未能核实所需资料', result.content)
            self.assertNotIn('参考依据', result.content)
        finally: flow.doCleanups()

    def test_long_raw_paragraph_removed_before_sentence_split(self):
        data, base, raw = self.inputs()
        knowledge = replace(data.agent_results[1], content=raw['chunks'][0]['content'])
        result = deterministic_compose(base.routing, [data.agent_results[0], knowledge])
        self.assertNotIn(raw['chunks'][0]['content'], result.content)
        self.assertNotIn('应记录现场变化', result.content)

    def test_long_advice_does_not_trim_safety_limit(self):
        data, base, _ = self.inputs()
        knowledge = replace(data.agent_results[1], content='。'.join('保留第'+str(i)+'号角度的记录' for i in range(500))
            + '。未经标定不能将像素宽度换算为物理宽度。')
        result = deterministic_compose(base.routing, [data.agent_results[0], knowledge])
        self.assertIn('未经标定不能将像素宽度换算为物理宽度', result.content)

    def test_time_prefixed_pure_alarm_total_not_repeated(self):
        data, base, _ = self.inputs()
        inspection = replace(data.agent_results[0], content='最近三天共有 4 条危险裂缝告警。')
        result = deterministic_compose(base.routing, [inspection])
        self.assertEqual(result.content.count('4条危险裂缝告警'), 1)
        self.assertNotIn('最近三天共有', result.content)
