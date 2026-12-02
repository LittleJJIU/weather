"""Analysis-only Composer input, authoritative output, unchanged hard rejection."""
import json
import unittest
from app.services.inspection_agent.response_composer import ResponseComposer
from app.services.inspection_agent.request_control import RequestControl,OrchestrationLimits
from tests.fixtures.composer_compact_fixtures import inputs

class CoreComposerTest(unittest.TestCase):
    def compose(self,text,summary=''):
        data,base=inputs();observed=[]
        def complete(messages,*args,**kw):
            observed.append((json.loads(messages[0]['content']),kw))
            return {'content':json.dumps({'summary':summary,'sections':[{'title':'分析与建议',
                'content':text,'fact_refs':['alarm_result'],'source_refs':['source_1']}],
                'missing_parts':[]},ensure_ascii=False)},'mock'
        result=ResponseComposer(complete).compose(data,base,RequestControl(OrchestrationLimits()))
        self.assertEqual(len(observed),1)
        self.assertEqual(observed[0][1]['max_tokens'],800)
        self.assertEqual(observed[0][1]['timeout'],(3,12))
        return result,observed[0][0]

    def test_draft_summary_is_allowed_and_business_payload_is_not_a_report(self):
        result,payload=self.compose('参考巡检SOP草案，建议结合现场条件复测、排查风险并保留复核记录。')
        self.assertEqual(result.composer_mode,'llm')
        self.assertEqual(payload['facts'],{'alarm_result':{'rendered_by_server':True}})
        self.assertIn('alarm_result.total',payload['fact_values'])
        self.assertNotIn('2条危险裂缝告警',payload['agent_responses'][0]['content'])
        for value in ('ID=24','ID=26','最大宽度3.2px','最大宽度2.75px','平均宽度未知'):
            self.assertEqual(result.content.count(value),1)
        self.assertEqual(len(result.sources),2)
        self.assertIn('尚未正式批准',result.content)

    def test_correct_repeated_facts_do_not_override_or_duplicate_authority(self):
        result,_=self.compose('根据最近三天的查询结果，共发现2条危险裂缝告警。建议人工复核并留存资料。',summary='共2条危险裂缝告警。')
        self.assertEqual(result.composer_mode,'llm')
        self.assertEqual(result.content.count('2条危险裂缝告警'),1)
        self.assertEqual(result.content.count('ID=24'),1)

    def test_bad_summary_or_section_still_falls_back_to_correct_facts(self):
        for text,summary in (('共99条危险裂缝告警。',''),('建议人工复核。','共99条危险裂缝告警。'),
                             ('建议人工复核。已经完成图像检测。',''),('建议复核。必须立即封桥。','')):
            with self.subTest(text=text,summary=summary):
                result,_=self.compose(text,summary)
                self.assertEqual(result.composer_mode,'fallback')
                self.assertIn('共查询到2条危险裂缝告警',result.content)
                self.assertNotIn('99条',result.content)

    def test_detection_field_fragments_are_removed_after_full_validation(self):
        from tests.integration.test_inspection_phase5 import ComposerContractTest
        data,base=ComposerContractTest().inputs()
        text='检测结果显示图像中存在普通裂缝，平均宽度为3.33 px。建议复核边界。'
        response=ComposerContractTest().response(text)
        result=ResponseComposer(lambda *a,**k:(response,'mock')).compose(data,base,RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode,'llm')
        self.assertNotIn('检测结果显示图像中存在普通裂缝',result.content)
        self.assertNotIn('平均宽度为3.33',result.content)
        self.assertIn('平均宽度：3.33 px',result.content)
        self.assertIn('建议复核边界',result.content)
        wrong=ComposerContractTest().response('平均宽度为99 px，建议复核。')
        result=ResponseComposer(lambda *a,**k:(wrong,'mock')).compose(data,base,RequestControl(OrchestrationLimits()))
        self.assertEqual(result.composer_mode,'fallback')

    def test_unknown_mean_width_cannot_be_supplied_by_the_model(self):
        result,_=self.compose('告警ID=26，平均宽度为1px。')
        self.assertEqual(result.composer_mode,'fallback')
        self.assertIn('平均宽度未知',result.content)
