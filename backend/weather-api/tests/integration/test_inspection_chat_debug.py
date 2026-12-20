"""HTTP-only admin diagnostics: real auth/SQL/Redis, mocked model and tools."""
import json
import os
import unittest
from dataclasses import replace
from unittest.mock import patch

from app.api.v1 import inspection_agent as api
from app.core.security import create_access_token
from app.models.models import User
from app.models.inspection import InspectionTurn
from app.services.inspection_agent.agent_schemas import AgentResult
from app.services.inspection_agent.chat_debug import build_debug_summary
from app.services.inspection_agent.orchestrator import OrchestrationResult
from app.services.inspection_agent.routing import RoutingDecision, GENERAL, INSPECTION, KNOWLEDGE
from app.services.inspection_agent.query_context import QueryResolution
from app.services.inspection_agent.memory import memory_keys, digest
from tests.integration.test_inspection_agent_tools import call, final
from tests.unit.test_inspection_routing import intent
import tests.integration.test_inspection_conversations as sql_fixtures
import tests.integration.test_inspection_multi_agent as chain_fixtures

SAMPLES = {}
FLAG = 'INSPECTION_CHAT_DEBUG_SUMMARY_ENABLED'


def tool_event(name='get_recent_alarms', agent=INSPECTION, **changes):
    return {'event': 'tool_execution', 'agent_name': agent, 'tool_name': name,
            'success': True, 'handler_executed': True, 'cached': False, 'error_code': '', **changes}


def outcome(*, agents=(GENERAL,), trace=(), evidence=None, composer='single', statuses=None):
    statuses = statuses or {}
    return OrchestrationResult('success', '业务回答', model='mock-qwen',
        routing=RoutingDecision(agents[0], agents[1:], mode='sequential' if len(agents) > 1 else 'single'),
        agent_results=tuple(AgentResult(name, statuses.get(name, 'success'), '业务回答',
                            evidence=evidence or {}) for name in agents),
        trace=tuple(trace), composer_mode=composer, query_resolution=QueryResolution('你好'))


class DebugProjectionTest(unittest.TestCase):
    def test_success_failure_rejection_and_cache_are_distinct(self):
        events = [tool_event(success=False, error_code='spring_unavailable'),
                  tool_event(name='segment_crack_image', agent='perception_agent',
                             handler_executed=False, success=False, error_code='tool_forbidden'),
                  tool_event(name='search_inspection_knowledge', agent=KNOWLEDGE,
                             handler_executed=False, cached=True),
                  tool_event(name='search_inspection_knowledge', agent=KNOWLEDGE,
                             handler_executed=False, cached=True),
                  tool_event(name='segment_crack_image', agent='perception_agent',
                             handler_executed=False, cached=True, success=False)]
        summary = build_debug_summary(outcome(agents=(INSPECTION, KNOWLEDGE), trace=events,
            statuses={KNOWLEDGE: 'failed'}, composer='fallback')).dict()
        self.assertEqual(summary['tools_used'], ['get_recent_alarms', 'search_inspection_knowledge'])
        self.assertFalse(summary['tool_executions'][0]['success'])
        self.assertEqual(summary['agent_statuses'][KNOWLEDGE], 'failed')
        self.assertEqual(summary['composer_mode'], 'fallback')
        SAMPLES['G_failure_cache_fallback'] = summary

    def test_intent_and_origins_are_copied_without_model_reason_or_recomputation(self):
        event = {'event':'intent','primary_intent':'general_chat','secondary_intents':['alarm_query'],
                 'recognition_source':'llm','confidence':0.95,'reason':'PRIVATE_MODEL_REASON','entities':{'token':'PRIVATE_TOKEN'}}
        value = outcome(agents=(GENERAL,INSPECTION),trace=(event,))
        value = replace(value,routing=replace(value.routing,supporting_origins=((INSPECTION,'llm_secondary'),)))
        summary = build_debug_summary(value)
        self.assertEqual(summary.intent.primary,'general_chat')
        self.assertEqual(summary.intent.secondary,['alarm_query'])
        self.assertEqual(summary.intent.recognition_source,'llm')
        self.assertEqual(summary.intent.confidence,0.95)
        self.assertEqual(summary.routing.supporting_origins,dict(value.routing.supporting_origins))
        self.assertNotIn('PRIVATE',summary.json())
        self.assertIsNone(build_debug_summary(outcome()).intent)
        with self.assertRaises(ValueError):
            build_debug_summary(replace(value,routing=replace(value.routing,supporting_origins=((INSPECTION,'PRIVATE_ORIGIN'),))))

    def test_knowledge_states_come_from_evidence_not_sources_or_text(self):
        for state in ('FOUND', 'EMPTY', 'FAILED', 'NOT_SEARCHED'):
            with self.subTest(state=state):
                result = outcome(agents=(KNOWLEDGE,), evidence={'knowledge_execution': {'state': state}})
                result = replace(result, content='已检索知识库', sources=[{'fake': 'source'}])
                self.assertEqual(build_debug_summary(result).knowledge_state, state)
        self.assertIsNone(build_debug_summary(outcome()).knowledge_state)
        self.assertEqual(build_debug_summary(outcome(agents=(KNOWLEDGE,))).knowledge_state, 'NOT_SEARCHED')

    def test_selected_but_skipped_agent_is_not_successful(self):
        result = outcome(agents=(INSPECTION, KNOWLEDGE), trace=(
            {'event': 'agent_execution', 'agent_name': KNOWLEDGE, 'status': 'skipped'},))
        self.assertEqual(build_debug_summary(result).agent_statuses[KNOWLEDGE], 'skipped')
        no_results = replace(result, agent_results=(), trace=())
        self.assertEqual(build_debug_summary(no_results).agent_statuses, {})

    def test_only_safe_projection_leaves_process(self):
        secret = 'PRIVATE_TOKEN_QUESTION_PROMPT_CHUNK_ARGUMENTS_RECORDS_IMAGE'
        event = {**tool_event(), 'arguments': secret, 'result': secret, 'prompt': secret}
        result = replace(outcome(trace=(event, {'event': 'model', 'message': secret})),
                         content=secret, sources=[{'text': secret}])
        self.assertNotIn(secret, build_debug_summary(result).json())
        bad_code = build_debug_summary(outcome(trace=(tool_event(error_code=secret),)))
        self.assertEqual(bad_code.tool_executions[0].error_code, 'tool_execution_error')
        for field, value in [('agent_name', secret), ('tool_name', secret)]:
            with self.assertRaises(ValueError):
                build_debug_summary(outcome(trace=(tool_event(**{field: value}),)))
        with self.assertRaises(ValueError):
            build_debug_summary(None)


class LiveEvaluationTest(unittest.TestCase):
    def setUp(self):
        from evaluation.core.cases import BaseCase
        from evaluation.runners.runner import _collector
        self.collect = _collector
        self.env = sql_fixtures.InspectionConversationsTest()
        self.env.setUp()
        self.addCleanup(self.env.doCleanups)
        self.case = BaseCase("live", "multi_turn", "普通的呢",
            history=[{"role": "user", "content": "最近一周危险裂缝告警"},
                     {"role": "assistant", "content": "不应上传"}],
            previous_query={"effective_query": "不应上传"},
            expected={"primary_intent": "alarm_query", "slots": {"is_follow_up": True,
                      "final_query": {"alarm_type": "NORMAL", "inherited_time": True}}},
            capabilities=["intent"])
        self.config = dict(mode="live", isolated_environment=True, components={}, base_url="http://testserver",
                           token_env="TEST_LIVE_TOKEN")
        settings = patch.dict(os.environ, {FLAG: "true", "INSPECTION_MULTI_AGENT_ENABLED": "true",
            "TEST_LIVE_TOKEN": self.env.headers["admin"]["Authorization"].split()[1]})
        settings.start()
        self.addCleanup(settings.stop)
        self.sent = []
        self.deleted = []
        mock = patch("evaluation.adapters.http_live.requests")
        self.http = mock.start()
        self.addCleanup(mock.stop)
        session = self.http.Session.return_value.__enter__.return_value
        session.post.side_effect = self.http.post.side_effect = self.post
        session.delete.side_effect = self.delete

    def post(self, url, **kwargs):
        if url.endswith("/chat"):
            self.sent.append(kwargs["json"])
        return self.env.client.post(url, headers=kwargs["headers"], json=kwargs["json"])

    def delete(self, url, **kwargs):
        self.deleted.append(url.rsplit("/", 1)[1])
        return self.env.client.delete(url, headers=kwargs["headers"])

    def test_separate_conversations_replay_user_turns_and_score_server_filters(self):
        from evaluation.evaluators import intent as scorer
        from app.services.inspection_agent import orchestrator
        from app.services.inspection_agent.tools import alarms
        import tests.integration.test_inspection_agent_tools as fixtures
        http = fixtures.http_session(fixtures.page(0, []))
        with patch.object(orchestrator.IntentRecognizer, "recognize", return_value=intent("alarm_query")), \
                patch.object(alarms.requests, "Session", return_value=http):
            for _ in range(2):
                trace = self.collect(self.case, self.config)
                self.assertEqual(trace.stages["http"].state, "executed")
                self.assertIs(scorer.evaluate(self.case, trace)["correct"], True)
                query = trace.stages["final_query"].value
                self.assertNotIn("effective_query", query)
                self.assertNotIn("evidence", query)
                self.assertEqual(query["time_range"]["start_time"], http.get.call_args.kwargs["params"]["startTime"])
        self.assertEqual(len(set(self.deleted)), 2)
        self.assertEqual([turn["conversationId"] for turn in self.sent],
                         [cid for cid in self.deleted for _ in range(2)])
        self.assertEqual(len({turn["clientRequestId"] for turn in self.sent}), 4)
        self.assertEqual([turn["message"] for turn in self.sent], ["最近一周危险裂缝告警", "普通的呢"] * 2)
        self.assertTrue(all(set(turn) == {"message", "conversationId", "clientRequestId"} for turn in self.sent))

    def test_fallback_reports_real_follow_up_for_inherited_filters(self):
        from evaluation.evaluators import intent as scorer
        from app.services import inspection_llm
        from app.services.inspection_agent.tools import alarms
        import tests.integration.test_inspection_agent_tools as fixtures
        for message, alarm_type, inherited in [('普通的呢', 'NORMAL', 'inherited_time'),
                                                ('本月的', 'DANGER', 'inherited_type')]:
            case = replace(self.case, message=message, expected={'primary_intent': 'alarm_query',
                'slots': {'is_follow_up': True, 'final_query': {'alarm_type': alarm_type, inherited: True}}})
            http = fixtures.http_session(fixtures.page(0, []))
            with self.subTest(message=message), \
                    patch.object(inspection_llm, '_complete', side_effect=RuntimeError('offline')), \
                    patch.object(alarms.requests, 'Session', return_value=http):
                trace = self.collect(case, self.config)
                self.assertEqual(trace.stages['http'].state, 'executed')
                self.assertEqual(trace.final_response['debug']['intent']['recognition_source'], 'rule_fallback')
                self.assertTrue(trace.stages['final_query'].value[inherited])
                self.assertEqual(http.get.call_count, 2)
                self.assertIs(scorer.evaluate(case, trace)['correct'], True)

    def test_failed_history_stops_before_current_turn_and_cleans_up(self):
        from evaluation.evaluators import intent as scorer
        case = replace(self.case, history=[{"role": "user", "content": "x" * 4001}])
        trace = self.collect(case, self.config)
        self.assertEqual(trace.stages["http"].state, "failed")
        self.assertEqual(len(self.sent), 1)
        self.assertEqual(self.deleted, [self.sent[0]["conversationId"]])
        self.assertIsNone(trace.final_response)
        self.assertIsNone(scorer.evaluate(case, trace)["correct"])
        self.assertNotIn("x" * 50, str(trace.as_dict()))

    def test_older_debug_summary_scores_only_observed_fields(self):
        from evaluation.evaluators import intent as scorer
        event = {"event": "intent", "primary_intent": "alarm_query", "secondary_intents": [],
                 "recognition_source": "rule_fastpath", "confidence": 1.0}
        case = replace(self.case, history=[], previous_query=None)
        with patch.object(api.AgentOrchestrator, "run", return_value=outcome(trace=[event])):
            trace = self.collect(case, self.config)
        row = scorer.evaluate(case, trace)
        self.assertEqual(row["predicted_primary"], "alarm_query")
        self.assertEqual(row["slot_checks"], {"is_follow_up": None, "final_query": None})
        self.assertIsNone(row["correct"])

    def test_untrusted_conversation_id_never_reaches_chat_or_delete(self):
        from unittest.mock import Mock
        session = self.http.Session.return_value.__enter__.return_value
        session.post.side_effect = None
        session.post.return_value = Mock(status_code=201)
        session.post.return_value.json.return_value = {"id": "../other"}
        trace = self.collect(self.case, self.config)
        self.assertEqual(trace.stages["http"].state, "failed")
        session.post.assert_called_once()
        session.delete.assert_not_called()

    def test_cleanup_failure_is_reported_without_including_exception_text(self):
        session = self.http.Session.return_value.__enter__.return_value
        session.delete.side_effect = RuntimeError("private-data")
        case = replace(self.case, history=[], previous_query=None, message="你好")
        with patch.object(api.AgentOrchestrator, "run", return_value=outcome()):
            trace = self.collect(case, self.config)
        self.assertEqual(trace.stages["http"].state, "executed")
        self.assertEqual(trace.stages["cleanup"].state, "failed")
        self.assertNotIn("private-data", str(trace.as_dict()))

    def test_no_admin_diagnostics_is_unscored(self):
        from evaluation.evaluators import intent as scorer
        case = replace(self.case, history=[], previous_query=None, message="你好")
        with patch.dict(os.environ, {"TEST_LIVE_TOKEN": self.env.headers["a"]["Authorization"].split()[1]}), \
                patch.object(api.AgentOrchestrator, "run", return_value=outcome()):
            trace = self.collect(case, self.config)
        self.assertEqual(trace.stages["http"].state, "executed")
        self.assertEqual(trace.stages["validated_intent"].state, "not_reached")
        self.assertEqual(trace.stages["final_query"].state, "not_reached")
        self.assertIsNone(scorer.evaluate(case, trace)["correct"])
        self.assertEqual(len(self.deleted), 1)


class DebugApiTest(unittest.TestCase):
    def setUp(self):
        self.env = sql_fixtures.InspectionConversationsTest()
        self.env.setUp()
        self.addCleanup(self.env.doCleanups)
        setting = patch.dict(os.environ, {FLAG: 'true', 'INSPECTION_MULTI_AGENT_ENABLED': 'true'})
        setting.start(); self.addCleanup(setting.stop)
        self.result = outcome()
        run = patch.object(api.AgentOrchestrator, 'run', side_effect=lambda *a, **kw: self.result)
        self.run = run.start(); self.addCleanup(run.stop)

    def test_admin_new_request_gets_debug_after_business_commit(self):
        response = self.env.chat(user='admin', request_id='debug-new')
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data['debug']['primary_agent'], GENERAL)
        self.assertEqual(data['debug']['tools_used'], [])
        self.assertEqual(data['debug']['composer_mode'], 'single')
        self.run.assert_called_once()
        self.assertNotIn('debug', self.run.call_args.kwargs)
        SAMPLES['A_admin_http'] = data

    def test_admin_http_includes_safe_actual_composer_reason(self):
        self.result = replace(self.result, composer_mode='fallback',
                              composer_fallback_reason='composer_json_invalid')
        response = self.env.chat(user='admin', request_id='composer-reason')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['debug']['composer_fallback_reason'], 'composer_json_invalid')
        self.assertNotIn('debug', self.env.chat(user='a').json())
        self.result = replace(self.result, composer_fallback_reason='private_token_in_exception')
        sanitized = self.env.chat(user='admin', request_id='composer-secret')
        self.assertNotIn('private_token', sanitized.text)
        self.assertEqual(sanitized.json()['debug']['composer_fallback_reason'], 'composer_output_invalid_or_unavailable')

    def test_admin_intent_routing_fields_remain_outside_receipts_and_user_responses(self):
        event = {'event':'intent','primary_intent':'general_chat','secondary_intents':[],
                 'recognition_source':'rule_fastpath','confidence':1.0,'reason':'PRIVATE_REASON'}
        self.result = outcome(trace=(event,))
        response = self.env.chat(user='admin',request_id='intent-route-debug')
        self.assertEqual(response.status_code,200,response.text)
        debug = response.json()['debug']
        self.assertEqual(debug['intent'],{'primary':'general_chat','secondary':[],
            'recognition_source':'rule_fastpath','confidence':1.0})
        self.assertEqual(debug['routing'],{'primary_agent':GENERAL,'supporting_agents':[],'supporting_origins':{}})
        self.assertNotIn('PRIVATE',response.text)
        with self.env.sessions() as db:
            turn = db.query(InspectionTurn).filter_by(client_request_id='intent-route-debug').one()
            self.assertNotIn('debug',turn.response)
            self.assertNotIn('recognition_source',json.dumps(turn.response))
        self.assertNotIn('debug',self.env.chat(user='a').json())
        repeat = self.env.chat(response.json()['conversationId'],user='admin',request_id='intent-route-debug')
        self.assertNotIn('debug',repeat.json())

    def test_timing_is_admin_only_numeric_and_never_in_receipts(self):
        from app.services.inspection_agent.request_control import RequestControl, OrchestrationLimits
        import time
        control=RequestControl(OrchestrationLimits());start=time.monotonic()
        control.close()
        timing=control.timing.snapshot(total_ms=0.1,budget_calls=0,request_started=start,agent_times={})
        self.result=replace(self.result,timing=timing)
        response=self.env.chat(user='admin',request_id='timing-diagnostics')
        self.assertEqual(response.status_code,200,response.text)
        self.assertEqual(response.json()['debug']['timing']['total_ms'],0.1)
        self.assertIsNone(response.json()['debug']['timing']['rag_total_ms'])
        self.assertNotIn('debug',self.env.chat(user='a').json())
        with self.env.sessions() as db:
            turn=db.query(InspectionTurn).filter_by(client_request_id='timing-diagnostics').one()
            self.assertNotIn('\"timing\"',json.dumps(turn.response))
        cached=self.env.memory_store.client.hget(memory_keys(3,response.json()['conversationId'])['receipts'],digest('timing-diagnostics'))
        self.assertNotIn('\"timing\"',json.dumps(json.loads(cached)['response']))
        self.result=replace(self.result,timing={**timing,'prompt':'PRIVATE_PROMPT'})
        bad=self.env.chat(user='admin',request_id='bad-timing')
        self.assertEqual(bad.status_code,200)
        self.assertNotIn('PRIVATE_PROMPT',bad.text)
        self.assertNotIn('debug',bad.json())

    def test_composer_diagnostics_are_http_only_and_admin_only(self):
        diagnostics = {'failure_stage':'section_content', 'validation_code':'unsupported_project_requirement',
            'section_index':0, 'source_ref_count':2, 'fact_ref_count':1,
            'model_called':True, 'input_chars':4000, 'output_chars':200, 'source_scope':'reference_only'}
        self.result = replace(self.result, composer_mode='fallback',
            composer_fallback_reason='composer_inconsistent_unsupported_project_requirement',
            composer_diagnostics=diagnostics)
        response = self.env.chat(user='admin', request_id='composer-stage')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['debug']['composer_diagnostics'], diagnostics)
        self.assertNotIn('debug', self.env.chat(user='a').json())
        with self.env.sessions() as db:
            turn = db.query(InspectionTurn).filter_by(client_request_id='composer-stage').one()
            self.assertNotIn('composer_diagnostics', json.dumps(turn.response))
        cached = self.env.memory_store.client.hget(memory_keys(3,response.json()['conversationId'])['receipts'],digest('composer-stage'))
        self.assertNotIn('composer_diagnostics', json.dumps(json.loads(cached)['response']))
        self.result = replace(self.result, composer_diagnostics={**diagnostics, 'model_output':'PRIVATE'})
        rejected = self.env.chat(user='admin', request_id='unsafe-composer-stage')
        self.assertNotIn('debug', rejected.json())
        self.assertNotIn('PRIVATE', rejected.text)

    def test_switch_defaults_off_and_requires_explicit_true(self):
        for value in (None, 'false', '1', 'yes', ''):
            with self.subTest(value=value), patch.dict(os.environ):
                os.environ.pop(FLAG, None)
                if value is not None: os.environ[FLAG] = value
                response = self.env.chat(user='admin')
                self.assertEqual(response.status_code, 200, response.text)
                self.assertNotIn('debug', response.json())
        with patch.dict(os.environ, {FLAG: ' TRUE '}):
            self.assertIn('debug', self.env.chat(user='admin').json())

    def test_normal_user_and_forged_fields_never_get_debug(self):
        self.assertNotIn('debug', self.env.chat(user='a').json())
        for field, value in [('role', 'admin'), ('user_id', 3), ('debug', True)]:
            self.assertEqual(self.env.chat(user='a', **{field: value}).status_code, 422)
        token = create_access_token({'username': 'a', 'role': 'admin', 'user_id': 3})
        response = self.env.client.post(sql_fixtures.ROOT + '/chat',
            json={'message': '你好', 'clientRequestId': 'forged-role'},
            headers={'Authorization': 'Bearer ' + token})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('debug', response.json())
        before = self.run.call_count
        self.assertEqual(self.env.client.post(sql_fixtures.ROOT + '/chat',
            json={'message': '你好', 'clientRequestId': 'anonymous'}).status_code, 401)
        self.assertEqual(self.run.call_count, before)

    def test_receipts_history_role_revocation_and_replay(self):
        self.result = replace(self.result, status='degraded', completion_status='completed',
                              user_message='Agent fallback private diagnostic')
        first = self.env.chat(user='admin', request_id='receipt-debug')
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIn('debug', first.json())
        self.assertEqual(first.json()['completion_status'], 'completed')
        self.assertIsNone(first.json()['user_message'])
        self.assertNotIn('private diagnostic', first.text)
        cid = first.json()['conversationId']
        with self.env.sessions() as db:
            turn = db.query(InspectionTurn).filter_by(client_request_id='receipt-debug').one()
            self.assertNotIn('debug', turn.response)
        key = memory_keys(3, cid)['receipts']
        raw = self.env.memory_store.client.hget(key, digest('receipt-debug'))
        self.assertIsNotNone(raw)  # Test an actual cached receipt, not absence.
        self.assertNotIn('debug', json.loads(raw)['response'])
        self.assertEqual(json.loads(raw)['response']['completion_status'], 'completed')
        detail = self.env.client.get(sql_fixtures.ROOT + '/conversations/' + cid,
                                     headers=self.env.headers['admin'])
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn('debug', detail.json())
        for message in detail.json()['messages']:
            self.assertNotIn('debug', message)
        assistant = next(message for message in detail.json()['messages'] if message['role'] == 'assistant')
        self.assertEqual(assistant['completion_status'], 'completed')
        self.assertIsNone(assistant['user_message'])
        repeat = self.env.chat(cid, user='admin', request_id='receipt-debug')
        self.assertNotIn('debug', repeat.json())
        self.assertEqual(self.run.call_count, 1)
        with self.env.sessions() as db:
            db.query(User).filter_by(username='admin').update({'role': 'user'})
            db.commit()
        # Same valid JWT; auth reloads the role from SQL on every request.
        self.assertNotIn('debug', self.env.chat(cid, user='admin', request_id='receipt-debug').json())
        self.assertEqual(self.run.call_count, 1)
        self.env.memory_store.client.delete(key)  # Force durable SQL replay.
        self.assertNotIn('debug', self.env.chat(cid, user='admin', request_id='receipt-debug').json())
        self.assertEqual(self.run.call_count, 1)
        self.assertNotIn('debug', self.env.chat(cid, user='admin', request_id='revoked-new').json())

    def test_legacy_path_omits_debug_and_does_not_start_orchestrator(self):
        with patch.dict(os.environ, {'INSPECTION_MULTI_AGENT_ENABLED': 'false'}), \
                patch.object(api, 'run_agent', return_value=('旧路径回答', 'mock-qwen')) as legacy:
            response = self.env.chat(user='admin')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertNotIn('debug', response.json())
        legacy.assert_called_once(); self.run.assert_not_called()

    def test_projection_exception_does_not_change_success_or_receipt(self):
        with patch.object(api, 'build_debug_summary', side_effect=RuntimeError('private-error')):
            response = self.env.chat(user='admin', request_id='summary-error')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['message'], self.result.content)
        self.assertNotIn('debug', response.json())
        with self.env.sessions() as db:
            turn = db.query(InspectionTurn).filter_by(client_request_id='summary-error').one()
            self.assertEqual(turn.status, 'completed')
            self.assertNotIn('debug', turn.response)

    def test_http_failure_cache_and_composer_states_are_preserved(self):
        self.result = outcome(agents=(INSPECTION, KNOWLEDGE), trace=(
            tool_event(success=False, error_code='alarm_timeout'),
            tool_event(name='search_inspection_knowledge', agent=KNOWLEDGE,
                       handler_executed=False, cached=True)),
            evidence={'knowledge_execution': {'state': 'FOUND'}},
            statuses={INSPECTION: 'failed'}, composer='fallback')
        response = self.env.chat(user='admin')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['debug'], build_debug_summary(self.result).dict())
        SAMPLES['G_http_failure_cache'] = response.json()

    def test_failed_chat_keeps_existing_http_error_without_debug(self):
        self.result = replace(self.result, status='failed', error_code='orchestration_timeout')
        response = self.env.chat(user='admin')
        self.assertEqual(response.status_code, 504, response.text)
        self.assertNotIn('debug', response.json())


class DebugRealOrchestrationTest(unittest.TestCase):
    """Real orchestration and tool evidence, only upstream model/handlers mocked."""
    def setUp(self):
        self.chain = chain_fixtures.MultiAgentTest()
        self.chain.setUp()
        self.addCleanup(self.chain.doCleanups)

    def test_a_general(self):
        result = self.chain.run_chain('你好。', {GENERAL: [final('你好。')]}, intent('general_chat'))
        summary = build_debug_summary(result).dict()
        self.assertEqual(summary['primary_agent'], GENERAL)
        self.assertEqual(summary['supporting_agents'], [])
        self.assertEqual(summary['tools_used'], [])
        self.assertEqual(summary['composer_mode'], 'deterministic')
        SAMPLES['A_general'] = summary

    def test_b_knowledge_without_rag(self):
        result = self.chain.run_chain('什么是语义分割？', {KNOWLEDGE: [final('语义分割为图像像素分配类别。')]}, intent('knowledge_query'))
        summary = build_debug_summary(result).dict()
        self.assertEqual(summary['primary_agent'], KNOWLEDGE)
        self.assertEqual(summary['knowledge_state'], 'NOT_SEARCHED')
        self.assertEqual(summary['tools_used'], [])
        SAMPLES['B_knowledge_no_rag'] = summary

    def test_c_live_alarm(self):
        result = self.chain.run_chain('最近三天有多少条危险裂缝告警？',
            {'technical_agent': [call(), final(chain_fixtures.ALARM_ANSWER)]}, intent('alarm_query'))
        summary = build_debug_summary(result).dict()
        self.assertEqual(summary['primary_agent'], 'technical_agent')
        self.assertEqual(summary['tools_used'], ['get_recent_alarms'])
        self.assertTrue(summary['tool_executions'][0]['success'])
        SAMPLES['C_alarm'] = summary

    def test_d_dependent_alarm_and_knowledge(self):
        question = '查询最近三天的危险裂缝告警，并根据项目 SOP 给出处置建议。'
        for with_rag in (False, True):
            with self.subTest(with_rag=with_rag):
                knowledge = ([self.chain.knowledge_call()] if with_rag else []) + [final(chain_fixtures.GENERAL_ADVICE)]
                result = self.chain.run_chain(question,
                    {'technical_agent': [call(), final(chain_fixtures.ALARM_ANSWER)], KNOWLEDGE: knowledge})
                summary = build_debug_summary(result).dict()
                self.assertEqual(summary['primary_agent'], 'technical_agent')
                self.assertEqual(summary['supporting_agents'], [KNOWLEDGE])
                self.assertEqual(summary['execution_mode'], 'sequential')
                self.assertEqual(summary['agent_statuses'], {'technical_agent': 'success', KNOWLEDGE: 'success'})
                self.assertEqual(summary['knowledge_state'], 'FOUND' if with_rag else 'NOT_SEARCHED')
                self.assertEqual('search_inspection_knowledge' in summary['tools_used'], with_rag)
                self.assertEqual(summary['composer_mode'], result.composer_mode)
                SAMPLES['D_compound_rag_' + str(with_rag)] = summary

    def test_g_real_tool_failure_and_partial_agent_failure(self):
        self.chain.alarm.side_effect = None
        self.chain.alarm.return_value = {'success': False, 'code': 'alarm_timeout'}
        result = self.chain.run_chain(chain_fixtures.COMPOUND, {
            'technical_agent': [call(), final('有9999条'), final('没有告警')],
            KNOWLEDGE: [self.chain.knowledge_call(), final('根据资料先人工复核。')]})
        summary = build_debug_summary(result).dict()
        self.assertEqual(summary['agent_statuses']['technical_agent'], 'failed')
        alarms = [item for item in summary['tool_executions'] if item['tool_name'] == 'get_recent_alarms']
        self.assertTrue(alarms)
        self.assertFalse(alarms[0]['success'])
        self.assertEqual(alarms[0]['error_code'], 'alarm_timeout')
        self.assertEqual(summary['knowledge_state'], 'FOUND')
        SAMPLES['G_real_alarm_failure'] = summary

    def test_g_real_tool_runtime_cache_hit_is_reported(self):
        name = 'search_inspection_knowledge'
        self.chain.registry[name] = replace(self.chain.registry[name], cache_ttl=300)
        for _ in range(2):
            result = self.chain.run_chain('项目巡检 SOP 有哪些要求？',
                {KNOWLEDGE: [self.chain.knowledge_call(), final('根据资料先人工复核。')]},
                intent('knowledge_query'))
        self.assertEqual(self.chain.knowledge.call_count, 1)
        summary = build_debug_summary(result).dict()
        self.assertEqual(summary['tools_used'], [name])
        self.assertEqual(summary['knowledge_state'], 'FOUND')
        event = summary['tool_executions'][0]
        self.assertTrue(event['cached'])
        self.assertTrue(event['success'])
        self.assertFalse(event['handler_executed'])
        SAMPLES['G_real_cache_hit'] = summary


if __name__ == '__main__':
    unittest.main()
