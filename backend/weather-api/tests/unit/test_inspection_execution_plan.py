import unittest
from dataclasses import replace
from app.services.inspection_agent.execution_plan import ExecutionTask, ExecutionPlan
from app.services.inspection_agent.agent_schemas import AgentResult, TaskResult

class ExecutionPlanTest(unittest.TestCase):
    def test_same_agent_tasks_have_independent_identity(self):
        a=ExecutionTask('technical_agent','alarm_query','get_recent_alarms')
        b=ExecutionTask('technical_agent','perception_query','segment_crack_image')
        plan=ExecutionPlan((a,b),a.task_id)
        self.assertNotEqual(a.task_id,b.task_id)
        self.assertEqual(len(plan.tasks),2)
    def test_nested_task_data_is_immutable_and_detached(self):
        raw={'context':{'ids':['a']}}
        task=ExecutionTask('knowledge_agent','knowledge_query',arguments=raw)
        raw['context']['ids'].append('b')
        self.assertEqual(task.argument_dict(),{'context':{'ids':['a']}})
        with self.assertRaises(TypeError):task.arguments['context']['ids']=()
    def test_duplicates_and_multiple_fact_instances_are_rejected(self):
        a=ExecutionTask('technical_agent','alarm_query','get_recent_alarms')
        for tasks in ((a,a),(a,replace(a,task_id='task_other'))):
            with self.assertRaises(ValueError):ExecutionPlan(tasks)
    def test_dependency_validation(self):
        a=ExecutionTask('technical_agent','alarm_query','get_recent_alarms')
        for deps in ((a.task_id,),('task_missing',)):
            with self.assertRaises(ValueError):ExecutionPlan((replace(a,depends_on=deps),))
        b=ExecutionTask('knowledge_agent','knowledge_query',depends_on=(a.task_id,),required_fact_types=('alarm_result',))
        self.assertEqual(len(ExecutionPlan((a,b)).tasks),2)
        with self.assertRaises(ValueError):ExecutionPlan((replace(a,depends_on=(b.task_id,)),b))
    def test_required_facts_and_conditions_are_finite(self):
        a=ExecutionTask('technical_agent','perception_query','segment_crack_image')
        b=ExecutionTask('knowledge_agent','knowledge_query',depends_on=(a.task_id,),condition='alarm_nonempty')
        with self.assertRaises(ValueError):ExecutionPlan((a,b))
        with self.assertRaises(ValueError):ExecutionTask('technical_agent','alarm_query','segment_crack_image')
        with self.assertRaises(ValueError):ExecutionTask('knowledge_agent','knowledge_query',condition='eval(code)')
    def test_task_results_do_not_share_mutable_evidence(self):
        task=ExecutionTask('technical_agent','alarm_query','get_recent_alarms')
        raw={'records':[{'id':1}]}
        result=TaskResult.from_agent(task,AgentResult('technical_agent','success','',evidence=raw))
        raw['records'][0]['id']=2
        self.assertEqual(result.evidence['records'][0]['id'],1)
        restored=result.as_agent();restored.evidence['records'][0]['id']=3
        self.assertEqual(result.evidence['records'][0]['id'],1)
