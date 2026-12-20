import json
import threading
import time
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
from app.services.inspection_agent.intent_schemas import IntentResult, IntentEntities
from app.services.inspection_agent.request_control import OrchestrationLimits
from app.services.inspection_agent.scheduling import OrchestrationScheduler
from app.services.inspection_agent.tool_registry import ALARM_TOOL, SEGMENT_TOOL, KNOWLEDGE_TOOL
from tests.integration.test_inspection_agent_tools import USER, final
from tests.unit.test_inspection_routing import context_for
from tests.integration.test_inspection_multi_agent import alarm_result
from tests.unit.test_inspection_unified_facts import METRICS
from tests.fixtures.inspection_phase5_fixtures import IMAGE


def intent(primary='alarm_query', secondary=(), **extra):
    return IntentResult(primary_intent=primary,secondary_intents=list(secondary),confidence=.99,entities={},
                        reason='test',recognition_source='llm',**extra)

class TaskExecutionTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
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
    def recognize_flow(self, message):
        from app.services import inspection_llm
        with patch.object(execution, 'TOOLS', self.tools), patch.object(
                inspection_llm, '_complete', side_effect=RuntimeError('offline')):
            return AgentOrchestrator(scheduler=self.scheduler).run(
                message, 'query-flow', USER, 'test-token', context_loader=lambda: context_for(message))

    def test_future_date_never_dispatches(self):
        result = self.recognize_flow('查询2099-01-01的告警')
        self.assertEqual(self.calls, [])
        self.assertEqual(result.status, 'clarification')

    def test_filters_reach_the_actual_alarm_call(self):
        for phrase, expected in [('除危险以外的', 'NORMAL'), ('排除普通', 'DANGER'),
                                 ('一般', 'NORMAL'), ('严重', 'DANGER')]:
            with self.subTest(phrase=phrase):
                result = self.recognize_flow('查询最近三天' + phrase + '裂缝告警')
                self.assertEqual(result.status, 'success')
                event = result.task_results[0].evidence['tool_executions'][0]
                self.assertEqual(event['validated_arguments']['type'], expected)
                self.assertTrue(event['handler_executed'])

    def test_unsupported_filters_and_mixed_control_are_not_complete(self):
        for text in ('查询最近三天未处理的危险裂缝告警', '查询最近三天告警，按距离排序',
                     '查询最近三天告警并启动机器狗巡检', '查询排除危险和普通的告警'):
            with self.subTest(text=text):
                self.calls.clear()
                result = self.recognize_flow(text)
                self.assertEqual(result.status, 'clarification')
                self.assertEqual(self.calls, [])

    def test_recognized_knowledge_is_planned_without_diagnostic_quote(self):
        for message, classified in [
                ('查询最近三天危险裂缝告警', intent(secondary=['knowledge_query'])),
                ('查询告警并解释原理', intent(secondary=['knowledge_query']).copy(update={
                    'entities': IntentEntities(evidence={'alarm_text': '告警'})}))]:
            with self.subTest(message=message):
                result = self.run_flow(message, classified)
                self.assertEqual([task.task_type for task in result.execution_plan.tasks],
                                 ['alarm_query', 'knowledge_query'])
                self.assertTrue(self.observed)
                self.assertFalse(result.sources)

    def test_fallback_keeps_requested_sop_task(self):
        result = self.recognize_flow('查询近一个月危险裂缝告警，并结合SOP给出建议')
        self.assertEqual([task.task_type for task in result.execution_plan.tasks],
                         ['alarm_query', 'knowledge_query'])
        self.assertNotEqual(result.completion_status, 'completed')
        alarm, knowledge = result.execution_plan.tasks
        self.assertEqual(knowledge.depends_on, (alarm.task_id,))
        self.assertEqual(knowledge.required_fact_types, ('alarm_result',))
        self.assertEqual(result.execution_plan.knowledge_requirement, 'project_sop')

    def test_fallback_only_blocks_knowledge_dependent_on_failed_alarm(self):
        self.tools[ALARM_TOOL.name] = replace(ALARM_TOOL, handler=lambda *_: {'success': False, 'code': 'tool_timeout'})
        with patch.object(execution, 'complete_turn', return_value=(final('语义分割是像素级分类。'), 'mock')) as model:
            result = self.recognize_flow('查询最近三天一般裂缝告警，并根据结果结合SOP给出建议')
            self.assertEqual(result.task_results[-1].error_code, 'dependency_failed')
            model.assert_not_called()
            independent = self.recognize_flow('查询最近三天危险裂缝告警，同时解释语义分割原理')
            self.assertFalse(independent.execution_plan.tasks[-1].depends_on)
            model.assert_called_once()

    def test_pure_query_has_no_domain_model_or_composer_model(self):
        result=self.run_flow(classified=intent())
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

    def test_same_agent_independent_tasks_really_run_in_parallel(self):
        barrier=threading.Barrier(2)
        for name in (ALARM_TOOL.name,SEGMENT_TOOL.name):
            handler=self.tools[name].handler
            def synchronized(ctx,args,handler=handler):
                barrier.wait(timeout=2)
                return handler(ctx,args)
            self.tools[name]=replace(self.tools[name],handler=synchronized)
        result=self.run_flow('查询危险告警，同时检测图片',intent(secondary=['perception_query']),[IMAGE])
        self.assertEqual(result.status,'success',result)
        spans=[e for e in result.trace if e['event']=='task_execution']
        self.assertGreater(min(e['finished_ms'] for e in spans)-max(e['started_ms'] for e in spans),0)
        self.assertEqual(len(result.timing['task_ms']),2)
        self.assertIsNone(result.timing['technical_agent_model_ms'])

    def test_concurrency_one_serializes_same_agent_tasks(self):
        result=self.run_flow('查询危险告警，同时检测图片',intent(secondary=['perception_query']),[IMAGE],limits=OrchestrationLimits(max_concurrency=1))
        spans=[e for e in result.trace if e['event']=='task_execution']
        self.assertGreaterEqual(spans[1]['started_ms'],spans[0]['finished_ms'])
        self.assertEqual(len(result.task_results),2)

    def test_strict_structured_knowledge_requests_server_calculation_in_same_call(self):
        def answer(messages):
            return final(json.dumps({'summary':'可结合边界复核测量稳定性。','sections':[{'title':'','content':'建议保留同尺度复测记录。',
                'fact_refs':['segmentation_result'],'source_refs':[],
                'facts_to_show':['segmentation_result.max_avg_difference_px'],'comparisons':[]}],'missing_parts':[]})),'mock'
        result=self.run_flow('检测图片并解释结果',intent('perception_query',['knowledge_query'],analysis_required=True,
            knowledge_dependencies=['segmentation_result']),[IMAGE],complete=answer)
        self.assertEqual(result.status,'success',result)
        self.assertEqual(len(self.observed),1)
        self.assertIn('最大与平均宽度差值：1.00 px',result.content)
        self.assertEqual(result.content.count('最大宽度：4.00 px'),1)

    def test_entire_unsafe_knowledge_proposal_is_rejected(self):
        for bad in ('最大宽度为999毫米。','本次图片为危险裂缝。','根据正式项目SOP必须封桥。'):
            with self.subTest(bad=bad):
                result=self.run_flow('检测图片并解释结果',intent('perception_query',['knowledge_query'],analysis_required=True),[IMAGE],
                    complete=lambda messages:(final('先保留复测记录。'+bad),'mock'))
                self.assertEqual(result.task_results[-1].status,'failed')
                self.assertEqual(result.task_results[-1].error_code,'answer_evidence_invalid')
                self.assertEqual(result.status,'degraded')
                self.assertFalse(result.retryable)
                self.assertEqual(result.user_message,'')
                self.assertEqual(result.completion_status,'partial')
                self.assertNotIn('先保留复测记录',result.content)
                self.assertNotIn('999',result.content)
                self.assertNotIn('知识分析未通过事实校验',result.content)
                self.assertNotIn('未完成部分',result.content)
                self.assertIn('最大宽度：4.00 px',result.content)

    def test_multi_query_does_not_overwrite_first_fact(self):
        result=self.run_flow('分别查询最近三天和最近五天危险告警',intent())
        self.assertEqual(result.status,'clarification')
        self.assertEqual(self.calls,[])

    def test_dependency_starts_after_audited_predecessors_finish(self):
        result=self.run_flow('查询危险告警并检测图片，根据两项结果给出建议',intent(secondary=['perception_query','knowledge_query'],
            analysis_required=True,knowledge_dependencies=['alarm_result','segmentation_result']),[IMAGE])
        spans={e['task_type']:e for e in result.trace if e['event']=='task_execution'}
        self.assertGreaterEqual(spans['knowledge_query']['started_ms'],max(spans[t]['finished_ms'] for t in ('alarm_query','perception_query')))
        packet=next(m['content'] for m in self.observed[0] if getattr(m,'kind','')=='agent_task')
        self.assertIn('alarm_queries',packet);self.assertIn('perception_results',packet)

    def test_technical_executor_never_calls_model_interfaces(self):
        with patch('app.services.inspection_llm._complete',side_effect=AssertionError('unexpected raw model')), \
             patch('app.services.inspection_agent.orchestrator.complete_turn',side_effect=AssertionError('unexpected wrapper')):
            result=self.run_flow('查询危险告警并检测图片',intent(secondary=['perception_query']),[IMAGE])
        self.assertEqual(result.status,'success',result)
        self.assertEqual(self.observed,[])

    def test_timeout_keeps_completed_peer_task_of_same_agent(self):
        release=threading.Event()
        old=self.tools[ALARM_TOOL.name].handler
        self.tools[ALARM_TOOL.name]=replace(ALARM_TOOL,handler=lambda ctx,args:(release.wait(2),old(ctx,args))[1])
        try:
            result=self.run_flow('查询危险告警，同时检测图片',intent(secondary=['perception_query']),[IMAGE],limits=OrchestrationLimits(timeout_seconds=.08))
            self.assertEqual(result.status,'degraded',result)
            self.assertEqual(result.error_code,'orchestration_timeout')
            statuses={r.task_type:r.status for r in result.task_results}
            self.assertEqual(statuses,{'alarm_query':'failed','perception_query':'success'})
            self.assertIn('最大宽度：4.00 px',result.content)
            self.assertNotIn('4条危险裂缝告警',result.content)
            self.assertEqual(self.observed,[])
        finally:release.set()

    def test_forged_task_success_without_sealed_runtime_receipt_is_rejected(self):
        from app.services.inspection_agent.agent_schemas import TaskResult
        def forged(*a,**kwargs):
            t=kwargs['task']
            return TaskResult(t.agent_name,'success','有999条告警',evidence={'verified_facts':[]},task_id=t.task_id,task_type=t.task_type)
        with patch.object(TechnicalAgent,'run',side_effect=forged):result=self.run_flow()
        self.assertEqual(result.status,'failed')
        self.assertEqual(result.task_results[0].error_code,'technical_evidence_invalid')
        self.assertNotIn('999',result.content)

    def test_tuple_compatibility_entry_uses_task_engine_and_updates_owned_context(self):
        from app.services.inspection_agent import orchestrator
        context=context_for('查询最近三天危险告警')
        with patch.object(execution,'TOOLS',self.tools),patch.object(orchestrator.IntentRecognizer,'recognize',return_value=intent()), \
             patch.object(execution,'complete_turn',side_effect=AssertionError('technical model')):
            answer,model=orchestrator.run_agent(context,'compat-task',USER,'token')
        self.assertIn('4条危险裂缝告警',answer)
        self.assertTrue(context.query_resolution.is_query)
        outcome=context.orchestration_outcome
        self.assertEqual(outcome.task_state['tasks'][0]['agent_name'],'technical_agent')
        self.assertEqual(outcome.composer_mode,'deterministic')
