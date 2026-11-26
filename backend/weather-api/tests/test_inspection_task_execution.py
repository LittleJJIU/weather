import json
import unittest
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import patch, MagicMock
from app.services.inspection_agent import execution
from app.services.inspection_agent.business_agents import get_agent_registry, TechnicalAgent
from app.services.inspection_agent.execution_plan import ExecutionTask, ExecutionPlan
from app.services.inspection_agent.execution_planner import ExecutionPlanner
from app.services.inspection_agent.orchestrator import AgentOrchestrator
from app.services.inspection_agent.intent_schemas import IntentResult
from app.services.inspection_agent.request_control import OrchestrationLimits
from app.services.inspection_agent.scheduling import OrchestrationScheduler
from app.services.inspection_agent.tool_registry import ALARM_TOOL, SEGMENT_TOOL, KNOWLEDGE_TOOL
from test_inspection_agent_tools import USER, final
from test_inspection_routing import context_for
from test_inspection_multi_agent import alarm_result
from test_inspection_unified_facts import METRICS
from inspection_phase5_fixtures import IMAGE


def intent(primary='alarm_query', secondary=(), **extra):
    return IntentResult(primary_intent=primary,secondary_intents=list(secondary),confidence=.99,entities={},
                        reason='test',recognition_source='llm',**extra)

class TaskExecutionTest(unittest.TestCase):
    def setUp(self):
        from tool_runtime_fixtures import install_runtime
        self.runtime=install_runtime(self)
        self.scheduler=OrchestrationScheduler()
        self.addCleanup(lambda:self.scheduler._pool.shutdown(wait=True))
        self.calls=[]
        def alarm(ctx,args):
            self.calls.append('alarm');return alarm_result(args)
        def segment(ctx,args):
            self.calls.append('segment');return {'success':True,'result_id':'e'*32,'attachment_id':IMAGE['id'],
              'overlay_attachment_id':'f'*32,'metrics':dict(METRICS),'result_url':'/api/v1/agent/inspection/perception-results/'+'e'*32}
        self.tools={ALARM_TOOL.name:replace(ALARM_TOOL,handler=alarm),SEGMENT_TOOL.name:replace(SEGMENT_TOOL,handler=segment),
                    KNOWLEDGE_TOOL.name:KNOWLEDGE_TOOL}
    def run_flow(self,message='查询最近三天危险裂缝告警',classified=None,files=(),complete=None,limits=None):
        context=context_for(message);context.attachments=tuple(files)
        self.observed=[]
        def model(messages,*args,**kwargs):
            self.observed.append(deepcopy(messages))
            return (complete(messages) if complete else (final('建议结合原图核查边界并保留复测记录。'),'mock'))
        with patch.object(execution,'TOOLS',self.tools),patch.object(execution,'get_tool_runtime',return_value=self.runtime),\
             patch.object(execution,'complete_turn',side_effect=model):
            result=AgentOrchestrator(scheduler=self.scheduler,recognizer=SimpleNamespace(recognize=lambda *a,**k:classified or intent()),
                limits=limits or OrchestrationLimits()).run(message,'task-flow',USER,'test-token',context_loader=lambda:context)
        return result
    def test_pure_query_has_no_domain_model_or_composer_model(self):
        result=self.run_flow(classified=intent(secondary=['knowledge_query']))
        self.assertEqual(result.status,'success',result)
        self.assertEqual(self.calls,['alarm']);self.assertEqual(self.observed,[])
        self.assertEqual(result.composer_mode,'deterministic')
        self.assertIn('4条危险裂缝告警',result.content)
    def test_both_tools_use_same_agent_distinct_tasks(self):
        result=self.run_flow('查询危险告警，同时检测当前图片',intent(secondary=['perception_query']),[IMAGE])
        self.assertEqual(result.status,'success',result)
        self.assertEqual(set(self.calls),{'alarm','segment'})
        self.assertEqual({r.agent_name for r in result.task_results},{'technical_agent'})
        self.assertEqual(len({r.task_id for r in result.task_results}),2)
        self.assertEqual(self.observed,[])
        self.assertIn('普通裂缝',result.content);self.assertIn('危险裂缝告警',result.content)
    def test_knowledge_waits_for_audited_dependency_without_synthesis(self):
        result=self.run_flow('查询危险告警并根据结果给出复核建议',intent(secondary=['knowledge_query'],analysis_required=True,
                            knowledge_dependencies=['alarm_result']))
        self.assertEqual(result.composer_mode,'deterministic',result)
        self.assertEqual(len(self.observed),1)
        packet=next(m['content'] for m in self.observed[0] if getattr(m,'kind','')=='agent_task')
        self.assertIn('alarm_queries',packet);self.assertIn('"total": 4',packet)
        self.assertIn('保留复测记录',result.content)
    def test_explicit_calculation_is_server_owned(self):
        result=self.run_flow('检测当前图片，最大宽度与平均宽度相差多少',intent('perception_query',requested_calculations=['max_avg_difference']),[IMAGE])
        self.assertEqual(result.status,'success',result)
        self.assertIn('最大与平均宽度差值：1.00 px',result.content)
        self.assertEqual(self.observed,[])
    def test_failed_predecessor_does_not_license_knowledge_via_other_same_agent_task(self):
        self.tools[SEGMENT_TOOL.name]=replace(SEGMENT_TOOL,handler=lambda *a:(_ for _ in ()).throw(RuntimeError()))
        result=self.run_flow('查询危险告警并检测图片，根据两项结果给出建议',
            intent(secondary=['perception_query','knowledge_query'],analysis_required=True,
                   knowledge_dependencies=['alarm_result','segmentation_result']),[IMAGE])
        self.assertEqual(self.observed,[])
        by_type={r.task_type:r for r in result.task_results}
        self.assertEqual(by_type['alarm_query'].status,'success')
        self.assertEqual(by_type['knowledge_query'].error_code,'dependency_failed')
        self.assertIn('4条危险裂缝告警',result.content)
    def test_independent_knowledge_survives_failed_business(self):
        self.tools[SEGMENT_TOOL.name]=replace(SEGMENT_TOOL,handler=lambda *a:(_ for _ in ()).throw(RuntimeError()))
        result=self.run_flow('检测图片，同时解释语义分割原理',intent('perception_query',['knowledge_query'],analysis_required=True),[IMAGE])
        self.assertEqual(len(self.observed),1)
        self.assertIn('保留复测记录',result.content)
    def test_current_image_only(self):
        result=self.run_flow('检测图片',intent('perception_query'),[])
        self.assertEqual(result.status,'clarification');self.assertEqual(self.calls,[])
    def test_negative_business_does_not_execute(self):
        result=self.run_flow('不要检测图片',intent('perception_query'),[IMAGE])
        self.assertEqual(self.calls,[]);self.assertEqual(self.observed,[])
    def test_condition_skips_only_knowledge_when_empty(self):
        def empty(ctx,args):
            value=alarm_result(args);value.update(total=0,returned_count=0,records=[]);return value
        self.tools[ALARM_TOOL.name]=replace(ALARM_TOOL,handler=empty)
        result=self.run_flow('查询危险告警，如果有，再给出复核建议',intent(secondary=['knowledge_query'],knowledge_condition='alarm_nonempty'))
        self.assertEqual(self.observed,[])
        self.assertEqual(result.task_results[-1].status,'skipped')
        self.assertEqual(result.status,'success',result)
