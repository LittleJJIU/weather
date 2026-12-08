"""Layered intent recognition, retrieval and grounding regression tests."""
import json
import unittest
from datetime import datetime
from unittest.mock import patch

from app.services import inspection_llm
from app.services.inspection_agent.business_agents import get_agent_registry
from app.services.inspection_agent.execution_planner import ExecutionPlanner
from app.services.inspection_agent.intent_config import IntentRetrievalConfig
from app.services.inspection_agent.intent_embedding import IntentExampleRetriever
from app.services.inspection_agent.intent_pattern import fast_match
from app.services.inspection_agent.intent_recognizer import IntentRecognizer
from app.services.inspection_agent.intent_schemas import IntentEntities, IntentEvidence, ModelIntent
from app.services.inspection_agent.intent_validator import validate_model_intent
from app.services.inspection_agent.memory.manager import InspectionContext
from app.services.inspection_agent.query_context import QueryResolution
from app.services.inspection_agent.time_ranges import SHANGHAI

NOW = datetime(2026, 11, 8, 12, 0, tzinfo=SHANGHAI)


def response(primary='general_chat', confidence=0.9, entities=None):
    data = {'primary_intent': primary, 'secondary_intents': [], 'confidence': confidence,
            'entities': entities or {}, 'reason': '当前请求语义明确。'}
    return {'content': json.dumps(data, ensure_ascii=False)}, 'intent-model'


class FailingEmbedding:
    def __call__(self, _):
        raise RuntimeError('model unavailable')


class IntentLayerTest(unittest.TestCase):
    def test_alarm_fast_path_skips_llm(self):
        with patch.object(inspection_llm, '_complete') as model:
            result = IntentRecognizer().recognize('查询最近三天的裂缝告警', now=NOW)
        self.assertEqual(result.primary_intent.value, 'alarm_query')
        self.assertEqual(result.recognition_source, 'rule_fastpath')
        self.assertIsNone(result.entities.alarm_type)
        model.assert_not_called()

    def test_fast_path_rejects_negative_and_compound_requests(self):
        self.assertIsNone(fast_match('不要查询最近三天告警', now=NOW))
        self.assertIsNone(fast_match('查询最近三天告警，同时解释裂缝原理', now=NOW))

    def test_ngram_backend_when_bge_is_unavailable(self):
        retriever = IntentExampleRetriever(IntentRetrievalConfig(), embedding_function=FailingEmbedding())
        hits = retriever.retrieve('检测这张图片是否有裂缝')
        self.assertTrue(hits)
        self.assertEqual(hits[0].backend, 'ngram')
        self.assertEqual(hits[0].primary_intent, 'perception_query')

    def test_dynamic_examples_and_exact_six_history_messages(self):
        turns = []
        for index in range(4):
            turns.extend(({'role': 'user', 'content': '旧问题' + str(index)},
                          {'role': 'assistant', 'content': '旧回答' + str(index)}))
        turns.append({'role': 'user', 'content': '解释 Python 生成器'})
        context = InspectionContext(turns, QueryResolution('解释 Python 生成器'))
        with patch.object(inspection_llm, '_complete', return_value=response()) as model:
            IntentRecognizer().recognize('解释 Python 生成器', context=context, now=NOW)
        payload = json.loads(model.call_args.args[0][0]['content'])
        self.assertEqual(len(payload['history']), 6)
        self.assertNotIn({'role': 'user', 'content': '解释 Python 生成器'}, payload['history'])
        self.assertEqual(len(payload['retrieved_examples']), 5)

    def test_alarm_type_evidence_cannot_invent_danger(self):
        intent = ModelIntent(primary_intent='alarm_query', secondary_intents=[], confidence=0.9,
            entities=IntentEntities(alarm_type='DANGER', alarm_type_mode='specific',
                evidence=IntentEvidence(alarm_text='裂缝告警', alarm_type_text='裂缝告警')),
            reason='模型分类')
        outcome = validate_model_intent(intent, '最近一个月的裂缝告警', now=NOW)
        self.assertEqual(outcome.status, 'untrusted')

    def test_patrol_query_is_recognized_but_not_executable(self):
        with patch.object(inspection_llm, '_complete', return_value=response('patrol_query', entities={
                'device_id': 'go1-01', 'evidence': {'patrol_text': '查询 go1-01 的巡检任务'}})):
            intent = IntentRecognizer().recognize('查询 go1-01 的巡检任务', now=NOW)
        self.assertEqual(intent.primary_intent.value, 'patrol_query')
        plan = ExecutionPlanner(get_agent_registry()).plan(
            intent, '查询 go1-01 的巡检任务', QueryResolution('查询 go1-01 的巡检任务'))
        self.assertEqual(plan.unsupported_intents, ('patrol_query',))
        self.assertFalse(plan.tasks)


if __name__ == '__main__':
    unittest.main()
