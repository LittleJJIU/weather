"""Structured time semantics, context merge and planner trust-boundary tests."""
import json
import unittest
from datetime import datetime
from unittest.mock import patch

from app.services import inspection_llm
from app.services.inspection_agent.business_agents import get_agent_registry
from app.services.inspection_agent.execution_planner import ExecutionPlanner
from app.services.inspection_agent.intent_recognizer import IntentRecognizer
from app.services.inspection_agent.intent_schemas import IntentResult, ModelIntent, parse_model_intent
from app.services.inspection_agent.memory.manager import InspectionContext
from app.services.inspection_agent.query_context import QueryResolution, merge_query_context
from app.services.inspection_agent.time_ranges import SHANGHAI, ToolInputError, normalize_time_semantic

NOW = datetime(2026, 12, 1, 12, 0, 0, tzinfo=SHANGHAI)


def result(message, *, time=None, alarm_type=None, mode='unspecified', follow_up=False,
           updates=(), secondary=(), knowledge=None, dependencies=()):
    evidence = {'alarm_text': message if not follow_up else None,
                'follow_up_text': message if follow_up else None,
                'time_text': time.get('raw_text') if time and time.get('kind') != 'unspecified' else None,
                'alarm_type_text': message if mode != 'unspecified' else None,
                'knowledge_text': knowledge}
    return IntentResult(primary_intent='alarm_query', secondary_intents=list(secondary), confidence=.98,
        entities={'time_semantic': time or {'kind':'unspecified'}, 'alarm_type':alarm_type,
            'alarm_type_mode':mode, 'is_follow_up':follow_up, 'explicit_updates':list(updates),
            'evidence':{key:value for key,value in evidence.items() if value is not None}},
        reason='structured fixture', recognition_source='llm',
        analysis_required=bool(knowledge), knowledge_dependencies=list(dependencies),
        knowledge_requirement='project_sop' if knowledge and 'SOP' in knowledge else 'none')


class StructuredTimeRoutingTest(unittest.TestCase):
    def test_calendar_rolling_cross_year_and_leap_boundaries(self):
        cases = [
            ({'kind':'calendar','unit':'month','offset':0,'raw_text':'这个月'}, NOW,
             ('2026-12-01 00:00:00','2026-12-01 12:00:00')),
            ({'kind':'calendar','unit':'month','offset':-1,'raw_text':'上个月'}, NOW,
             ('2026-11-01 00:00:00','2026-11-30 23:59:59')),
            ({'kind':'calendar','unit':'week','offset':-1,'raw_text':'上周'}, NOW,
             ('2026-11-23 00:00:00','2026-11-29 23:59:59')),
            ({'kind':'calendar','unit':'day','offset':-2,'raw_text':'前天'}, NOW,
             ('2026-11-29 00:00:00','2026-11-29 23:59:59')),
            ({'kind':'rolling','unit':'week','amount':2,'raw_text':'最近两周'}, NOW,
             ('2026-11-17 12:00:00','2026-12-01 12:00:00')),
            ({'kind':'rolling','unit':'month','amount':1,'raw_text':'近一个月'}, NOW,
             ('2026-11-01 12:00:00','2026-12-01 12:00:00')),
            ({'kind':'calendar','unit':'year','offset':-1,'raw_text':'去年'},
             datetime(2025, 2, 15, 8, tzinfo=SHANGHAI),
             ('2024-01-01 00:00:00','2024-12-31 23:59:59')),
            ({'kind':'calendar','unit':'day','offset':-1,'raw_text':'昨天'},
             datetime(2024, 3, 1, 8, tzinfo=SHANGHAI),
             ('2024-02-29 00:00:00','2024-02-29 23:59:59')),
        ]
        for semantic, now, expected in cases:
            with self.subTest(semantic=semantic):
                if semantic['unit'] == 'year':
                    with self.assertRaisesRegex(ToolInputError, '90'):
                        normalize_time_semantic(semantic, now)
                    value = normalize_time_semantic(semantic, now, max_days=370)
                else:
                    value = normalize_time_semantic(semantic, now)
                self.assertEqual((value['start_time'],value['end_time']), expected)

    def test_current_queries_and_ninety_day_limit(self):
        cases = [
            ('这个月的危险裂缝告警', {'kind':'calendar','unit':'month','offset':0,'raw_text':'这个月'},
             'DANGER','specific',('2026-12-01 00:00:00','2026-12-01 12:00:00')),
            ('本月危险裂缝告警', {'kind':'calendar','unit':'month','offset':0,'raw_text':'本月'},
             'DANGER','specific',('2026-12-01 00:00:00','2026-12-01 12:00:00')),
            ('近一个月的危险裂缝告警', {'kind':'rolling','unit':'month','amount':1,'raw_text':'近一个月'},
             'DANGER','specific',('2026-11-01 12:00:00','2026-12-01 12:00:00')),
            ('上个月的普通裂缝', {'kind':'calendar','unit':'month','offset':-1,'raw_text':'上个月'},
             'NORMAL','specific',('2026-11-01 00:00:00','2026-11-30 23:59:59')),
        ]
        for message, semantic, alarm_type, mode, expected in cases:
            with self.subTest(message=message):
                intent = result(message,time=semantic,alarm_type=alarm_type,mode=mode,updates=('time','alarm_type'))
                resolution = merge_query_context(intent,message,None,NOW)
                self.assertIsNone(resolution.clarification)
                self.assertEqual((resolution.time_range['start_time'],resolution.time_range['end_time']),expected)
        too_long = result('最近91天的告警', time={'kind':'rolling','unit':'day','amount':91,'raw_text':'最近91天'},
                          updates=('time',))
        self.assertIn('90', merge_query_context(too_long,'最近91天的告警',None,NOW).clarification)

    def test_follow_up_merge_updates_only_explicit_fields(self):
        previous = merge_query_context(result('最近一周危险裂缝告警',
            time={'kind':'rolling','unit':'week','amount':1,'raw_text':'最近一周'},
            alarm_type='DANGER',mode='specific',updates=('time','alarm_type')),
            '最近一周危险裂缝告警',None,NOW)
        month = merge_query_context(result('本月的',time={'kind':'calendar','unit':'month','offset':0,'raw_text':'本月'},
            follow_up=True,updates=('time',)),'本月的',previous,NOW)
        self.assertEqual(month.alarm_type,'DANGER'); self.assertTrue(month.inherited_type)
        normal = merge_query_context(result('普通的呢',alarm_type='NORMAL',mode='specific',follow_up=True,
            updates=('alarm_type',)),'普通的呢',previous,NOW)
        self.assertEqual(normal.alarm_type,'NORMAL'); self.assertTrue(normal.inherited_time)
        all_types = merge_query_context(result('全部类型',mode='all',follow_up=True,
            updates=('alarm_type',)),'全部类型',previous,NOW)
        self.assertIsNone(all_types.alarm_type); self.assertEqual(all_types.alarm_type_mode,'all')
        no_history = merge_query_context(result('本月的',time={'kind':'calendar','unit':'month','offset':0,'raw_text':'本月'},
            follow_up=True,updates=('time',)),'本月的',None,NOW)
        self.assertIn('没有可信',no_history.clarification)

    def test_single_classifier_call_extracts_intent_and_time(self):
        message='这个月的危险裂缝告警'
        model = result(message,time={'kind':'calendar','unit':'month','offset':0,'raw_text':'这个月'},
            alarm_type='DANGER',mode='specific',updates=('time','alarm_type')).dict(exclude={'recognition_source'})
        with patch.object(inspection_llm,'_complete',return_value=({'content':json.dumps(model,ensure_ascii=False)},'mock')) as call:
            recognized=IntentRecognizer().recognize(message,now=NOW,
                context=InspectionContext([{'role':'user','content':message}],QueryResolution(message),
                                          previous_query_resolution=None))
        call.assert_called_once()
        self.assertEqual(recognized.entities.time_semantic.kind,'calendar')
        self.assertEqual(recognized.entities.alarm_type,'DANGER')

    def test_planner_uses_normalized_resolution_not_raw_regex(self):
        message='请把我刚才说的那段情况查出来'
        intent=result(message)
        resolution=merge_query_context(intent,message,None,NOW)
        plan=ExecutionPlanner(get_agent_registry()).plan(intent,message,resolution)
        self.assertEqual([task.task_type for task in plan.tasks],['alarm_query'])
        task_args=plan.tasks[0].argument_dict()
        self.assertEqual(task_args,resolution.time_range)
        self.assertNotIn('type',task_args)

    def test_ungrounded_fields_and_unauthorized_payload_are_rejected(self):
        bad = result('本月告警',time={'kind':'calendar','unit':'month','offset':0,'raw_text':'上个月'},
                     updates=('time',))
        self.assertIn('核对',merge_query_context(bad,'本月告警',None,NOW).clarification)
        payload=ModelIntent(primary_intent='alarm_query',secondary_intents=[],confidence=.9,
            entities={},reason='x').dict()
        payload['entities']['sql']='drop table alarms'
        with self.assertRaises(ValueError): parse_model_intent(json.dumps(payload,ensure_ascii=False))

    def test_bounded_completion_of_sparse_guided_json(self):
        sparse = {'primary_intent':'alarm_query','secondary_intents':[],'confidence':.95,
            'entities':{'time_semantic':{'kind':'rolling','unit':'month','amount':1},
                        'alarm_type_mode':'specific','document_id':'invented'},'reason':'x'}
        parsed = parse_model_intent(json.dumps(sparse,ensure_ascii=False),'近一个月的危险裂缝告警')
        self.assertEqual(parsed.entities.time_semantic.raw_text,'近一个月')
        self.assertEqual(parsed.entities.alarm_type,'DANGER')
        self.assertEqual(parsed.entities.explicit_updates,['time','alarm_type'])
        self.assertIsNone(parsed.entities.document_id)
        follow = {'primary_intent':'alarm_query','secondary_intents':[],'confidence':.95,
            'entities':{'time_semantic':{'kind':'calendar','unit':'month','offset':0,'raw_text':'本月'},
                        'alarm_type_mode':'specific','is_follow_up':True,'explicit_updates':['time']},'reason':'x'}
        parsed = parse_model_intent(json.dumps(follow,ensure_ascii=False),'本月的')
        self.assertEqual(parsed.entities.alarm_type_mode,'unspecified')
        self.assertEqual(parsed.entities.evidence.follow_up_text,'本月的')
        knowledge = {'primary_intent':'knowledge_query','secondary_intents':[],'confidence':.95,
            'entities':{'time_semantic':{'kind':'unspecified','raw_text':'危险裂缝应该怎么处理'},
                        'alarm_type_mode':'unspecified'},'reason':'x'}
        parsed = parse_model_intent(json.dumps(knowledge,ensure_ascii=False),'危险裂缝应该怎么处理')
        self.assertEqual(parsed.entities.time_semantic.kind,'unspecified')
        self.assertIsNone(parsed.entities.time_semantic.raw_text)


if __name__=='__main__': unittest.main()
