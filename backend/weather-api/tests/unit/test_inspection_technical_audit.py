"""Task runtime receipts cannot be replaced by model claims or peer success."""
from dataclasses import replace
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from app.services.inspection_agent.agent_schemas import TaskResult
from app.services.inspection_agent.business_agents import TechnicalAgent
from app.services.inspection_agent.execution import ExecutionDependencies
from app.services.inspection_agent.execution_plan import ExecutionTask
from app.services.inspection_agent.task_audit import audit_technical,runtime_receipt,TechnicalReceipt
from app.services.inspection_agent.tool_registry import ALARM_TOOL,SEGMENT_TOOL
from app.services.inspection_agent.tool_runtime import ToolExecution
from app.services.inspection_agent.task_context import validated_state
from tests.integration.test_inspection_agent_tools import USER,NOW
from tests.unit.test_inspection_routing import context_for
from tests.integration.test_inspection_multi_agent import alarm_result
from tests.fixtures.inspection_phase5_fixtures import IMAGE
from tests.unit.test_inspection_unified_facts import METRICS

class TechnicalAuditTest(unittest.TestCase):
    def alarm(self):
        task=ExecutionTask('technical_agent','alarm_query','get_recent_alarms')
        args={'type':'DANGER','start_time':'2026-10-27 12:30:00','end_time':'2026-10-30 12:30:00','limit':5}
        return task,args,ToolExecution(alarm_result(args),handler_executed=True)

    def test_unsealed_and_other_task_receipts_cannot_prove_execution(self):
        task,args,result=self.alarm()
        for receipts in ([],[TechnicalReceipt(task.task_id,task.tool_name,args,result)],
                         [runtime_receipt(replace(task,task_id='task_other'),args,result)]):
            with self.assertRaises(ValueError):audit_technical(task,receipts)
        self.assertEqual(audit_technical(task,[runtime_receipt(task,args,result)]).status,'success')

    def test_cached_and_nonexecuted_business_results_cannot_prove_execution(self):
        task,args,result=self.alarm()
        for changes in ({'cached':True},{'handler_executed':False}):
            with self.assertRaises(ValueError):audit_technical(task,[runtime_receipt(task,args,replace(result,**changes))])

    def test_receipt_detaches_backend_mutable_result(self):
        task,args,result=self.alarm();receipt=runtime_receipt(task,args,result)
        result.result['total']=999
        self.assertEqual(audit_technical(task,[receipt]).evidence['verified_facts'][0]['data']['total'],4)

    def test_result_must_match_current_query_arguments(self):
        task,args,result=self.alarm()
        for key,value in (('type','NORMAL'),('start_time','2026-01-01 00:00:00'),('returned_count',0)):
            wrong=replace(result,result={**result.result,key:value})
            with self.assertRaises(ValueError):audit_technical(task,[runtime_receipt(task,args,wrong)])

    def test_wrong_current_image_in_result_cannot_be_trusted(self):
        task=ExecutionTask('technical_agent','perception_query','segment_crack_image',{'attachment_id':IMAGE['id']})
        value={'success':True,'result_id':'e'*32,'attachment_id':'a'*32,'overlay_attachment_id':'f'*32,
               'metrics':dict(METRICS),'result_url':'/api/v1/agent/inspection/perception-results/'+'e'*32}
        with self.assertRaises(ValueError):audit_technical(task,[runtime_receipt(task,task.argument_dict(),ToolExecution(value,True))])

    def test_wrong_and_historical_image_arguments_are_rejected_before_runtime(self):
        context=context_for('检测图片');context.attachments=(IMAGE,)
        for arguments in ({'attachment_id':'a'*32},{'attachment_id':IMAGE['id'],'url':'http://invalid'}):
            task=ExecutionTask('technical_agent','perception_query','segment_crack_image',arguments)
            with patch('app.services.inspection_llm._complete') as model,patch('app.services.inspection_agent.execution.get_tool_runtime') as runtime:
                result=TechnicalAgent().run(context,'audit',USER,'token',task=task)
            self.assertEqual(result.status,'failed');runtime.assert_not_called();model.assert_not_called()

    def test_bad_alarm_arguments_and_missing_identity_rejected_before_model_and_runtime(self):
        for user,args in ((USER,{'limit':0}),(SimpleNamespace(id=None),{})):
            context=context_for('查询告警');task=ExecutionTask('technical_agent','alarm_query','get_recent_alarms',args)
            with patch('app.services.inspection_llm._complete') as model,patch('app.services.inspection_agent.execution.get_tool_runtime') as runtime:
                result=TechnicalAgent().run(context,'audit',user,'token',task=task)
            self.assertEqual(result.status,'failed');runtime.assert_not_called();model.assert_not_called()

    def test_receipt_scope_rejects_other_task_tool(self):
        value={'version':1,'status':'success','tasks':[{'agent_name':'technical_agent','task_type':'alarm_query',
               'status':'success','tools':['segment_crack_image']}]}
        self.assertIsNone(validated_state(value))
        value['tasks'][0].update(agent_name='perception_agent',task_type='perception_query')
        self.assertIsNotNone(validated_state(value))
