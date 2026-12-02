"""Numeric request-local timing, unchanged limits, failure censoring and RAG context isolation."""
import json
import threading
import time
import unittest
from copy import deepcopy
from unittest.mock import patch
import requests
from app.services.inspection_agent.request_control import (RequestControl,OrchestrationLimits,request_scope,
    current_timing,timing_phase,model_stage,reserve_model_call)
from app.services.inspection_agent.chat_debug import build_debug_summary
from app.services.inspection_agent.rag import InspectionKnowledgeRetriever,RetrievalConfig,RetrievalUnavailable
from app.services.inspection_agent.response_composer import ResponseComposer
from tests.integration.test_inspection_rag_retrieval import FakeKnowledgeBase,FakeQwen
from tests.fixtures.inspection_phase5_fixtures import FlowFixture
from tests.integration.test_inspection_agent_tools import final


def snapshot(control,start):
    control.close()
    return control.timing.snapshot(total_ms=round((time.monotonic()-start)*1000,3),budget_calls=control.model_calls,
                                   request_started=start,agent_times={})


class RequestTimingTest(unittest.TestCase):
    def test_unknown_diagnostics_do_not_restrict_existing_custom_agents(self):
        control = RequestControl(OrchestrationLimits())
        start = time.monotonic()
        with request_scope(control), model_stage('custom_agent'), timing_phase('custom_agent_model_ms'):
            reserve_model_call()
            control.timing.value('unknown_metric', 'ignored')
        measured = snapshot(control, start)
        self.assertEqual(measured['model_calls_by_stage'], {'unattributed': 1})
        self.assertNotIn('unknown_metric', measured)
        self.assertNotIn('custom_agent_model_ms', measured)

    def test_skipped_stages_null_and_existing_total_reused(self):
        flow=FlowFixture();flow.setUp()
        try:
            result,_=flow.run_case({'message':'你好','primary_intent':'general_chat'})
            timing=build_debug_summary(result).timing
            self.assertEqual(timing.total_ms,result.trace[-1]['duration_ms'])
            self.assertIsNotNone(timing.intent_ms)
            self.assertIsNotNone(timing.general_agent_ms)
            self.assertIsNotNone(timing.general_agent_model_ms)
            for key in ('inspection_agent_ms','knowledge_agent_ms','rag_total_ms','rag_rewrite_ms',
                        'rag_retrieval_ms','rag_rerank_ms'):
                self.assertIsNone(getattr(timing,key))
            self.assertEqual(timing.model_calls,1)
            self.assertEqual(timing.model_calls_by_stage,{'general_agent':1})
            self.assertEqual(timing.budget_model_calls,1)
        finally:flow.doCleanups()

    def test_rag_counts_existing_independent_calls_without_propagating_controller(self):
        class Client(FakeQwen):
            def complete(self,*a):
                self_context=current_timing()
                if self_context is not None:raise AssertionError('RAG controller context unexpectedly propagated')
                return super().complete(*a)
        control=RequestControl(OrchestrationLimits());start=time.monotonic()
        retriever=InspectionKnowledgeRetriever(FakeKnowledgeBase(),RetrievalConfig(),Client())
        try:
            with request_scope(control),timing_phase('rag_total_ms'):
                result=retriever.search('巡检 SOP')
            timing=snapshot(control,start)
            self.assertEqual(len(result),3)
            for key in ('rag_total_ms','rag_rewrite_ms','rag_retrieval_ms','rag_rerank_ms'):
                self.assertIsNotNone(timing[key])
            self.assertEqual(timing['model_calls_by_stage'],{'rag_rewrite':1,'rag_rerank':1})
            self.assertEqual(timing['model_calls'],2)
            self.assertEqual(control.model_calls,0)
            self.assertTrue(timing['rag_rewrite_enabled'])
            self.assertTrue(timing['rag_rerank_enabled'])
            self.assertTrue(timing['rag_rewrite_succeeded'])
            self.assertTrue(timing['rag_rerank_succeeded'])
        finally:retriever.close()

    def test_empty_and_failed_retrieval_keep_elapsed_stages(self):
        for fail in (False,True):
            kb=FakeKnowledgeBase();kb.fail=fail
            control=RequestControl(OrchestrationLimits());start=time.monotonic()
            retriever=InspectionKnowledgeRetriever(kb,RetrievalConfig(rewrite_enabled=False,rerank_enabled=True),FakeQwen())
            try:
                with request_scope(control),timing_phase('rag_total_ms'):
                    if fail:
                        with self.assertRaises(RetrievalUnavailable):retriever.search('empty')
                    else:self.assertEqual(retriever.search('empty'),[])
                timing=snapshot(control,start)
                self.assertIsNotNone(timing['rag_total_ms'])
                self.assertIsNotNone(timing['rag_retrieval_ms'])
                self.assertIsNone(timing['rag_rewrite_ms'])
                self.assertIsNone(timing['rag_rerank_ms'])
                self.assertEqual(timing['model_calls'],0)
            finally:retriever.close()

    def test_frozen_snapshot_ignores_late_model_completion(self):
        control=RequestControl(OrchestrationLimits());start=time.monotonic()
        entered,release=threading.Event(),threading.Event()
        def work():
            with request_scope(control),timing_phase('knowledge_agent_model_ms'):
                entered.set();release.wait(2)
        thread=threading.Thread(target=work);thread.start();self.assertTrue(entered.wait(1))
        first=snapshot(control,start)
        self.assertIn('knowledge_agent_model_ms',first['incomplete_stages'])
        self.assertIsNotNone(first['knowledge_agent_model_ms'])
        release.set();thread.join(2)
        control.timing.model_call('composer');control.timing.value('composer_remaining_ms',999)
        second=control.timing.snapshot(total_ms=first['total_ms'],budget_calls=0,request_started=start,agent_times={})
        self.assertEqual(first,second)

    def test_parallel_agents_use_worker_spans_not_a_sum(self):
        flow=FlowFixture();flow.setUp()
        try:
            def slow_final(text):time.sleep(.03);return final(text)
            with patch('tests.fixtures.inspection_phase5_fixtures.final',side_effect=slow_final):
                result,_=flow.run_case({'message':'查询最近三天危险告警，同时解释分割原理',
                    'primary_intent':'alarm_query','secondary_intents':['knowledge_query']})
            spans={e['agent_name']:e for e in result.trace if e['event']=='agent_execution'}
            a,b=spans['technical_agent'],spans['knowledge_agent']
            self.assertGreater(min(a['finished_ms'],b['finished_ms'])-max(a['started_ms'],b['started_ms']),0)
            self.assertAlmostEqual(result.timing['technical_agent_ms'],a['finished_ms']-a['started_ms'],delta=.02)
            self.assertAlmostEqual(result.timing['knowledge_agent_ms'],b['finished_ms']-b['started_ms'],delta=.02)
            self.assertEqual(result.timing['total_ms'],result.trace[-1]['duration_ms'])
            self.assertIsNotNone(result.timing['composer_ms'])
        finally:flow.doCleanups()

    def test_timeout_before_composer_keeps_observed_agent_time(self):
        flow=FlowFixture();flow.setUp()
        try:
            result,_=flow.run_case({'message':'查询最近三天危险告警并根据SOP建议',
                'primary_intent':'alarm_query','secondary_intents':['knowledge_query'],'fault':'timeout'})
            self.assertIsNotNone(result.timing['intent_ms'])
            self.assertIsNone(result.timing['composer_ms'])
            self.assertIsNone(result.timing['composer_remaining_ms'])
            self.assertEqual(result.error_code,'orchestration_timeout')
        finally:flow.doCleanups()

    def test_composer_model_timeout_is_distinct_from_global_expiry(self):
        flow=FlowFixture();flow.setUp()
        try:
            def timeout(*a,**kw):time.sleep(.003);raise requests.Timeout('PRIVATE')
            with patch('tests.fixtures.inspection_phase5_fixtures.ResponseComposer',return_value=ResponseComposer(timeout)):
                result,_=flow.run_case({'message':'综合解释语义分割原理和通用系统介绍',
                    'primary_intent':'knowledge_query','secondary_intents':['general_chat'], 'semantic': {'synthesis_required':True}})
            self.assertEqual(result.composer_fallback_reason,'composer_model_timeout')
            self.assertGreater(result.timing['composer_remaining_ms'],1000)
            self.assertGreaterEqual(result.timing['composer_ms'],3)
            self.assertGreater(result.timing['composer_input_chars'],0)
            self.assertEqual(result.timing['model_calls_by_stage']['composer'],1)
        finally:flow.doCleanups()

    def test_global_expiry_during_composer_retains_budget_and_freezes_elapsed(self):
        flow=FlowFixture();flow.setUp()
        try:
            def slow(*a,**kw):
                time.sleep(.5)
                return {'content':json.dumps({'summary':'建议复核。','sections':[{'title':'','content':'建议保留资料。','fact_refs':[],'source_refs':[]}],'missing_parts':[]})},'mock'
            with patch('tests.fixtures.inspection_phase5_fixtures.ResponseComposer',return_value=ResponseComposer(slow)), \
                 patch('tests.fixtures.inspection_phase5_fixtures.OrchestrationLimits',return_value=OrchestrationLimits(timeout_seconds=.3)):
                result,_=flow.run_case({'message':'综合解释语义分割原理和通用系统介绍',
                    'primary_intent':'knowledge_query','secondary_intents':['general_chat'], 'semantic': {'synthesis_required':True}})
            self.assertEqual(result.composer_fallback_reason,'orchestration_timeout')
            self.assertIsNotNone(result.timing['composer_remaining_ms'])
            self.assertIsNotNone(result.timing['composer_ms'])
            self.assertIn('composer_ms',result.timing['incomplete_stages'])
            before=deepcopy(result.timing)
        finally:flow.doCleanups()
        self.assertEqual(result.timing,before)
