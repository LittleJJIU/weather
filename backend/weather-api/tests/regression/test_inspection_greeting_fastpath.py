"""Conservative greeting routing, real Resolver origins and current-turn isolation."""
import unittest
from unittest.mock import patch
from app.services import inspection_llm
from app.services.inspection_agent.intent_recognizer import IntentRecognizer, is_pure_greeting
from app.services.inspection_agent.chat_debug import build_debug_summary
from app.services.inspection_agent.business_agents import get_agent_registry
from app.services.inspection_agent.collaboration_resolver import CollaborationResolver
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.query_context import QueryResolution
from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits, request_scope
from tests.unit.test_inspection_intent import model_data, reply
from tests.integration.test_inspection_agent_tools import NOW, USER
from tests.unit.test_inspection_routing import context_for, intent
from tests.integration.test_inspection_task_continuation import STATE
from tests.fixtures.inspection_phase5_fixtures import FlowFixture, IMAGE


class GreetingFastpathTest(unittest.TestCase):
    def test_compatibility_export_uses_the_same_greeting_rule(self):
        from app.services.inspection_agent import intent_pattern
        self.assertIs(is_pure_greeting, intent_pattern.is_pure_greeting)
        self.assertTrue(is_pure_greeting('您好～'))
        self.assertFalse(is_pure_greeting('您好，查告警'))

    def test_greetings_ignore_alarm_and_visual_history_without_classifier_call(self):
        for text in ('你好','您好','谢谢','再见',' 你好！ ','谢谢。','再见？'):
            for history in ((), ('查询最近三天危险裂缝告警',)):
                with self.subTest(text=text, history=history):
                    context = context_for(*history,text)
                    context.task_state = STATE; context.attachments = (IMAGE,)
                    control = RequestControl(OrchestrationLimits())
                    with patch.object(inspection_llm,'_complete') as model, request_scope(control):
                        result = IntentRecognizer().recognize(text,context=context,now=NOW)
                    model.assert_not_called()
                    self.assertEqual(control.model_calls,0)
                    self.assertEqual(result.primary_intent,'general_chat')
                    self.assertEqual(result.secondary_intents,[])
                    self.assertEqual(result.recognition_source,'rule_fastpath')
                    self.assertEqual(result.confidence,1.0)
                    self.assertIsNone(result.entities.time_range)
                    self.assertFalse(result.entities.inherited_time)
                    self.assertFalse(context.intent_diagnostics['task_inherited'])

    def test_compound_and_non_allowlisted_messages_use_normal_recognition(self):
        cases = [('你好，帮我查询危险裂缝告警','alarm_query'),
                 ('您好，查询最近三天危险告警','alarm_query'),
                 ('你好\n查询告警','alarm_query'), ('谢谢，顺便解释SOP','knowledge_query'),
                 ('再见前请检测图片','perception_query'), ('hello','general_chat'),
                 ('你好呀','general_chat'), ('不用查告警，解释危险裂缝如何处理','knowledge_query')]
        for text, primary in cases:
            with patch.object(inspection_llm,'_complete',return_value=reply(model_data(primary))) as model:
                result = IntentRecognizer().recognize(text,context=context_for(text),now=NOW)
            fastpath = is_pure_greeting(text) or (primary == 'alarm_query' and '告警' in text)
            if fastpath:
                model.assert_not_called()
            else:
                model.assert_called_once()
            self.assertEqual(result.primary_intent,primary)
            self.assertEqual(result.recognition_source,'rule_fastpath' if fastpath else 'llm')

    def test_resolver_does_not_invent_alarm_tasks_for_greetings(self):
        registry=get_agent_registry(); resolver=CollaborationResolver(registry)
        resolution=QueryResolution('你好')
        clean=resolver.resolve(intent('general_chat'),'你好',resolution)
        wrong=resolver.resolve(intent('general_chat',['alarm_query']),'你好',resolution)
        self.assertEqual(clean.agent_names,('general_agent',))
        self.assertEqual(registry.profiles['general_agent'].input_contract.prerequisites,())
        self.assertEqual(wrong.agent_names,('general_agent',))
        self.assertEqual(dict(wrong.supporting_origins),{})
        self.assertEqual(wrong.mode,'single')

    def test_bypassed_greeting_does_not_consume_or_revive_stale_alarm_resolution(self):
        flow=FlowFixture(); flow.setUp()
        try:
            context=context_for('查询最近三天危险告警','你好')
            context.query_resolution=QueryResolution('查询最近3天危险裂缝告警',is_query=True,
                time_range={'days':3},alarm_type='DANGER',inherited_time=True)
            from app.services.inspection_agent import execution
            from tests.integration.test_inspection_agent_tools import final
            with patch.object(inspection_llm,'_complete') as classify, \
                 patch.object(execution,'complete_turn',return_value=(final('你好。'),'mock')):
                result=orchestrator.AgentOrchestrator(scheduler=flow.scheduler).run(
                    '你好','stale-greeting',USER,'test-token',context_loader=lambda:context)
            classify.assert_not_called()
            self.assertEqual(result.routing.agent_names,('general_agent',))
            self.assertFalse(result.query_resolution.is_query)
            self.assertEqual(result.trace[-1]['model_calls'],1)
            self.assertFalse(any(e['event']=='tool_execution' for e in result.trace))
        finally: flow.doCleanups()

    def test_fastpath_source_cannot_disable_explicit_realtime_guard(self):
        flow=FlowFixture(); flow.setUp()
        try:
            from unittest.mock import Mock
            recognizer=Mock(); recognizer.recognize.return_value=intent('general_chat',source='rule_fastpath')
            coordinator=orchestrator.AgentOrchestrator(recognizer=recognizer,scheduler=flow.scheduler)
            # Raw text is not allowed to override a classifier result in the normal path.
            question='你好，查询最近三天危险告警'
            context=context_for(question)
            resolution=orchestrator.resolve_routing_query(context,question,NOW)
            decision=coordinator.resolver.resolve(recognizer.recognize.return_value,question,resolution)
            self.assertEqual(decision.primary_agent,'general_agent')
            self.assertEqual(dict(decision.task_origins),{'general_agent':'rule_fastpath'})
        finally: flow.doCleanups()

    def test_injected_legacy_secondary_error_explains_false_failure_notice(self):
        import tests.integration.test_inspection_multi_agent as fixtures
        from tests.integration.test_inspection_agent_tools import final
        chain=fixtures.MultiAgentTest();chain.setUp()
        try:
            result=chain.run_chain('你好',{'general_agent':[final('你好')],
                'technical_agent':[final('你好，有什么可以帮您？')]},
                intent('general_chat',['alarm_query']),context=context_for('查询最近三天危险告警','你好'))
            self.assertFalse(result.query_resolution.is_query)
            self.assertEqual(result.routing.primary_agent,'general_agent')
            self.assertEqual(dict(result.routing.supporting_origins),{})
            debug=build_debug_summary(result)
            self.assertNotIn('technical_agent',debug.agent_statuses)
            self.assertEqual(debug.intent.secondary,[])
            self.assertNotIn('实时告警查询未完成',result.content)
        finally: chain.doCleanups()

    def test_six_real_orchestration_cases_and_call_counts(self):
        old='查询最近三天危险告警'
        cases=[('A','你好',[], 'general_chat',[],('general_agent',),1),
               ('B','你好',[old],'general_chat',['alarm_query'],('general_agent',),1),
               ('C','危险的呢',[old],'alarm_query',[],('technical_agent',),1),
               ('D','你好，查询最近三天危险告警',[],'alarm_query',[],('technical_agent',),0),
               ('E','查询危险告警并根据 SOP 给建议',[],'alarm_query',['knowledge_query'],('technical_agent','knowledge_agent'),3),
               ('F','不用查告警，解释危险裂缝如何处理',[],'knowledge_query',[],('knowledge_agent',),2)]
        for ident,message,history,primary,secondary,agents,calls in cases:
            with self.subTest(case=ident):
                flow=FlowFixture();flow.setUp()
                try:
                    result,actual=flow.run_case({'message':message,'history':history,'primary_intent':primary,
                        'secondary_intents':secondary,**({'rag':'found'} if ident=='E' else {})})
                    self.assertEqual(result.routing.agent_names,agents)
                    self.assertEqual(result.trace[-1]['model_calls'],calls)
                    debug=build_debug_summary(result)
                    self.assertEqual(debug.routing.supporting_origins,dict(result.routing.supporting_origins))
                    self.assertEqual(debug.intent.primary,primary)
                    self.assertEqual(debug.intent.secondary,[] if ident=='B' else secondary)
                    if ident in ('A','B'):
                        self.assertEqual(debug.intent.recognition_source,'rule_fastpath')
                        self.assertEqual(debug.routing.supporting_origins,{})
                        self.assertEqual(actual['handlers'],[])
                        self.assertEqual(actual['composer_calls'],0)
                        self.assertNotIn('告警查询未完成',result.content)
                        self.assertFalse(result.query_resolution.is_query)
                    if ident=='C':
                        self.assertTrue(result.query_resolution.inherited_time)
                        self.assertEqual(result.query_resolution.time_range,{
                            'start_time':'2026-10-27 12:30:00',
                            'end_time':'2026-10-30 12:30:00'})
                        self.assertEqual(result.query_resolution.alarm_type,'DANGER')
                    if ident=='E': self.assertEqual(result.routing.mode,'sequential')
                    if ident=='F': self.assertFalse(result.query_resolution.is_query)
                finally: flow.doCleanups()
