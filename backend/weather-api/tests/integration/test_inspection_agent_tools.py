import copy
import json
import os
import unittest
from dataclasses import replace
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import requests
from fastapi import HTTPException
from app.models.models import User
from app.models.inspection import InspectionMessage, InspectionTurn

from app.services import inspection_llm as llm
from app.services.inspection_agent import orchestrator as agent
from app.services.inspection_agent import tool_registry as registry
from app.services.inspection_agent.time_ranges import SHANGHAI, ToolInputError
from app.services.inspection_agent.tools import alarms
import tests.integration.test_inspection_agent as chat_tests

NOW = datetime(2026, 10, 30, 12, 30, 0, tzinfo=SHANGHAI)
USER = SimpleNamespace(id=17, username='test-admin', role='admin')
MODEL_ANSWER = '这是模型生成的最终回答。\n保留模型自己的表达。'


def call(arguments='{}', name='get_recent_alarms', ident='call-1'):
    return {'role': 'assistant', 'content': None, 'tool_calls': [
        {'id': ident, 'type': 'function', 'function': {'name': name, 'arguments': arguments}}]}


def final(text=MODEL_ANSWER):
    return {'role': 'assistant', 'content': text}


def page(total=12, records=None):
    return {'code': 200, 'message': 'OK', 'data': {'total': total, 'size': 5, 'current': 1,
        'pages': 3, 'records': records if records is not None else [
            {'id': 42, 'type': '危险裂缝', 'size': 3.2, 'position': '12米',
             'createTime': '2026-10-30 09:00:00', 'handle': 0, 'picSrc': 'private/path.png'}]}}


def http_session(data=None, status=200):
    session = MagicMock()
    session.__enter__.return_value = session
    session.get.return_value.status_code = status
    session.get.return_value.json.return_value = data if data is not None else page()
    return session


class AgentToolTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)
        self.env = patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin',
            'INSPECTION_ALARM_BASE_URL': 'http://127.0.0.1:8081'})
        self.env.start()
        self.addCleanup(self.env.stop)

    def run_loop(self, text, arguments='{}', session=None, replies=None, user=USER, expect_incomplete=False):
        session = session if session is not None else http_session()
        trace, wire = [], []
        answers = iter(replies or [call(arguments), final(), final()])
        def model(messages, request_id, tools=None):
            wire.append(copy.deepcopy(messages))
            self.assertEqual(tools[0]['type'], 'function')
            return next(answers), 'test-qwen'
        with patch.object(agent, 'complete_turn', side_effect=model) as model_mock, \
                patch.object(agent, 'now_shanghai', return_value=NOW), \
                patch.object(alarms.requests, 'Session', return_value=session):
            if expect_incomplete:
                with self.assertRaises(HTTPException) as error:
                    agent.run_legacy_agent([{'role': 'user', 'content': text}], 'r1', user, 'user-token', trace)
                result = error.exception
                self.assertEqual(result.status_code, 502)
                self.assertEqual(result.detail['code'], 'alarm_query_incomplete')
                self.assertEqual(result.detail['requestId'], 'r1')
            else:
                result = agent.run_legacy_agent([{'role': 'user', 'content': text}], 'r1', user, 'user-token', trace)
        return result, trace, wire, session, model_mock

    def test_plain_chat_does_not_execute_tool(self):
        result, trace, wire, session, model = self.run_loop('你好', replies=[final('你好')])
        self.assertEqual(result[0], '你好')
        session.get.assert_not_called()
        self.assertEqual(model.call_count, 1)

    def test_knowledge_questions_do_not_require_business_queries(self):
        for question in ['危险裂缝是什么？', '裂缝怎么修复？',
                         '危险裂缝如何排查？', '裂缝告警数量怎么统计？']:
            with self.subTest(question=question):
                self.assertFalse(agent.requires_alarm_query(question))
                result, _, _, session, model = self.run_loop(question, replies=[final()])
                self.assertEqual(result[0], MODEL_ANSWER)
                session.get.assert_not_called()
                self.assertEqual(model.call_count, 1)

    def test_noun_only_alarm_requests_require_real_tool_results(self):
        for question in ['最近一周的裂缝告警', '最近三天的危险裂缝', '昨天的告警记录',
                         '普通裂缝告警', '裂缝告警', '2026-10-28到2026-10-30的裂缝告警']:
            with self.subTest(question=question):
                self.assertTrue(agent.requires_alarm_query(question))
                _, trace, _, session, _ = self.run_loop(question, replies=[
                    final('调用工具获取最近一周的裂缝告警数据...')] * 3, expect_incomplete=True)
                session.get.assert_not_called()
                self.assertFalse(trace[-1]['has_successful_alarm_query'])
        self.assertFalse(agent.requires_alarm_query('最近一周的裂缝告警怎么统计？'))
        self.assertFalse(agent.requires_alarm_query('告警的定义是什么？'))

    def test_noun_query_progress_continues_until_actual_tool_and_answer(self):
        result, trace, _, session, model = self.run_loop('最近一周的裂缝告警', replies=[
            final('调用工具获取最近一周的裂缝告警数据...'), call('{"days":7}'), final('实际查询结果。')])
        self.assertEqual(result[0], '实际查询结果。')
        self.assertEqual(model.call_count, 3)
        session.get.assert_called_once()
        self.assertTrue(any(item.get('alarm_query_succeeded') for item in trace))

    def test_progress_text_does_not_complete_even_if_intent_heuristic_missed(self):
        result, _, _, session, model = self.run_loop('帮我看看吧', replies=[
            final('正在查询裂缝告警，请稍等。'), call(), final('实际查询结果。')])
        self.assertEqual(result[0], '实际查询结果。')
        session.get.assert_called_once()
        self.assertEqual(model.call_count, 3)

    def test_progress_after_success_is_followed_by_a_final_answer(self):
        result, _, _, session, model = self.run_loop('最近一周的裂缝告警', replies=[
            call('{"days":7}'), final('调用工具获取最近一周的裂缝告警数据...'), final('已取得实际结果。')])
        self.assertEqual(result[0], '已取得实际结果。')
        self.assertEqual(model.call_count, 3)
        session.get.assert_called_once()

    def test_progress_after_success_cannot_be_saved_as_final_answer(self):
        with patch.object(agent, 'complete_turn', side_effect=[
                (call('{"days":7}'), 'test'), (final('正在查询裂缝告警...'), 'test'),
                (final('正在查询裂缝告警...'), 'test')]), \
                patch.object(agent, 'now_shanghai', return_value=NOW), \
                patch.object(alarms.requests, 'Session', return_value=http_session()) as http:
            with self.assertRaises(HTTPException) as failure:
                agent.run_legacy_agent([{'role': 'user', 'content': '最近一周的裂缝告警'}], 'progress', USER, 'token')
        self.assertEqual(failure.exception.detail['code'], 'alarm_answer_incomplete')
        http.return_value.get.assert_called_once()

    def test_real_result_text_is_not_mistaken_for_progress(self):
        for content in ['已查询最近一周的告警，共 12 条。', '查询结果：共有 12 条裂缝告警。',
                        '最近一周没有裂缝告警。', '无法查询告警，服务暂不可用。', MODEL_ANSWER]:
            self.assertFalse(agent.is_query_progress(content))

    def test_count_queries_without_alarm_keyword_require_success(self):
        for question, raw in [('最近一周有多少条危险裂缝？', '{"days":7}'),
                              ('今天检测到了多少条裂缝？', '{}')]:
            with self.subTest(question=question):
                self.assertTrue(agent.requires_alarm_query(question))
                result, trace, _, session, model = self.run_loop(question, raw)
                self.assertEqual(result[0], MODEL_ANSWER)
                self.assertTrue(trace[1]['alarm_query_succeeded'])
                session.get.assert_called_once()
                self.assertEqual(model.call_count, 2)
                _, failed_trace, _, failed_session, _ = self.run_loop(
                    question, replies=[final('有 9999 条裂缝。')]*3, expect_incomplete=True)
                failed_session.get.assert_not_called()
                self.assertFalse(failed_trace[-1]['has_successful_alarm_query'])

    def test_default_range_total_and_openai_wire_with_model_answer(self):
        result, trace, wire, session, model = self.run_loop('查一下裂缝告警。')
        args = trace[1]['validated_arguments']
        self.assertEqual(args['days'], 7)
        self.assertEqual(args['start_time'], '2026-10-23 12:30:00')
        self.assertEqual(args['end_time'], '2026-10-30 12:30:00')
        self.assertTrue(args['default_time_range_applied'])
        self.assertTrue(trace[1]['handler_executed'])
        self.assertTrue(trace[1]['alarm_query_succeeded'])
        self.assertEqual(result[0], MODEL_ANSWER)
        self.assertEqual(trace[-1]['model_final_answer'], MODEL_ANSWER)
        self.assertEqual(trace[-1]['final_answer'], MODEL_ANSWER)
        self.assertEqual(wire[1][-2]['tool_calls'][0]['id'], wire[1][-1]['tool_call_id'])
        self.assertEqual(wire[1][-1]['role'], 'tool')
        tool = json.loads(wire[1][-1]['content'])
        self.assertEqual(tool['total'], 12)
        self.assertEqual(tool['returned_count'], 1)
        self.assertEqual(tool, trace[1]['result'])
        self.assertNotIn('picSrc', tool['records'][0])
        kwargs = session.get.call_args.kwargs
        self.assertEqual(kwargs['params'], {'startTime': args['start_time'], 'endTime': args['end_time'],
            'size': 5, 'page': 1, 'cracksOnly': 'true'})
        self.assertEqual(kwargs['headers'], {'Authorization': 'Bearer user-token'})
        self.assertFalse(kwargs['allow_redirects'])
        self.assertFalse(session.trust_env)

    def test_explicit_week_preserves_range_and_model_answer(self):
        result, trace, *_ = self.run_loop('最近一周有多少条裂缝告警？', '{"days":7}')
        self.assertFalse(trace[1]['result']['default_time_range_applied'])
        self.assertEqual(result[0], MODEL_ANSWER)
        self.assertEqual(trace[1]['validated_arguments']['days'], 7)

    def test_explicit_three_days(self):
        result, trace, *_ = self.run_loop('查询最近三天的裂缝告警。', '{"days":3,"limit":2}')
        args = trace[1]['validated_arguments']
        self.assertEqual(args['start_time'], '2026-10-27 12:30:00')
        self.assertEqual(args['limit'], 2)
        self.assertFalse(args['default_time_range_applied'])
        self.assertEqual(result[0], MODEL_ANSWER)

    def test_explicit_time_is_preserved_even_if_model_omits_it(self):
        _, trace, *_ = self.run_loop('查询最近15天裂缝告警', '{}')
        self.assertEqual(trace[1]['validated_arguments']['days'], 15)
        self.assertFalse(trace[1]['result']['default_time_range_applied'])

    def test_alarm_time_policy_before_dispatch(self):
        from app.services.inspection_agent.query_context import QueryResolution
        from app.services.inspection_agent.time_ranges import ToolInputError, normalize_time_semantic
        for start, end in [('2026-10-31', '2026-10-31'), ('2026-10-30', '2026-10-30 12:30:01'),
                           ('2026-10-29', '2026-10-28'), ('2026-02-29', '2026-03-01')]:
            text = start + '到' + end
            context = QueryResolution(text, is_query=True, time_range={'start_time': start, 'end_time': end})
            with self.subTest(text=text):
                with self.assertRaises(ToolInputError):
                    normalize_time_semantic({'kind': 'absolute', 'start': start, 'end': end}, NOW)
                for source in (None, context):
                    with self.assertRaises(ToolInputError):
                        registry.validate_arguments(registry.ALARM_TOOL, '{}', text, NOW, query_context=source)
        self.assertEqual(registry.validate_arguments(registry.ALARM_TOOL, '{}', '最近90天', NOW)['days'], 90)

    def test_absolute_date_boundaries(self):
        result, trace, *_ = self.run_loop('查询2026-10-28到2026-10-30的裂缝告警',
            '{"start_time":"2026-10-28","end_time":"2026-10-30"}')
        args = trace[1]['validated_arguments']
        self.assertEqual(args['start_time'], '2026-10-28 00:00:00')
        self.assertEqual(args['end_time'], '2026-10-30 12:30:00')
        self.assertFalse(args['default_time_range_applied'])
        self.assertEqual(result[0], MODEL_ANSWER)

    def test_alarm_final_answer_is_not_fact_checked_or_reformatted(self):
        content = '**模型原文**：2099 年共有 9999 条告警。\n这段内容应原样返回。'
        result, trace, wire, session, _ = self.run_loop('查询裂缝告警', replies=[call(), final(content)])
        self.assertEqual(json.loads(wire[1][-1]['content'])['total'], 12)
        self.assertEqual(result[0], content)
        self.assertEqual(trace[-1]['model_final_answer'], trace[-1]['final_answer'])
        session.get.assert_called_once()

    def test_precise_timestamp_single_date_and_today_boundaries(self):
        for text, start, end in [
            ('2026-10-30 08:00:00到2026-10-30 12:00:00', '2026-10-30 08:00:00', '2026-10-30 12:00:00'),
            ('2026-10-29的告警', '2026-10-29 00:00:00', '2026-10-29 23:59:59'),
            ('今天的告警', '2026-10-30 00:00:00', '2026-10-30 12:30:00'),
            ('昨天的告警', '2026-10-29 00:00:00', '2026-10-29 23:59:59'),
        ]:
            with self.subTest(text=text):
                args = registry.validate_arguments(registry.ALARM_TOOL, '{}', text, NOW)
                self.assertEqual((args['start_time'], args['end_time']), (start, end))
                self.assertFalse(args['default_time_range_applied'])

    def test_internal_errors_are_failed_results_without_secrets(self):
        original = registry.TOOLS['get_recent_alarms']
        with patch.object(agent, 'TOOLS', {**registry.TOOLS, 'get_recent_alarms': replace(original,
                handler=MagicMock(side_effect=RuntimeError('private-secret')))}):
            result, trace, *_ = self.run_loop('查询裂缝告警', expect_incomplete=True)
        self.assertEqual(trace[1]['result']['code'], 'alarm_tool_error')
        self.assertTrue(trace[1]['handler_executed'])
        self.assertFalse(trace[1]['alarm_query_succeeded'])
        self.assertNotIn('private-secret', str(trace))

    def test_empty_success_default_and_explicit(self):
        for text, raw in [('查一下裂缝告警', '{}'), ('查询最近三天裂缝告警', '{"days":3}')]:
            with self.subTest(text=text):
                result, trace, wire, *_ = self.run_loop(text, raw, http_session(page(0, [])))
                self.assertEqual(result[0], MODEL_ANSWER)
                tool = json.loads(wire[1][-1]['content'])
                self.assertTrue(tool['success'])
                self.assertTrue(trace[1]['alarm_query_succeeded'])
                self.assertEqual(tool['total'], 0)
                self.assertEqual(tool['records'], [])
                self.assertEqual(tool['default_time_range_applied'], raw == '{}')

    def test_transport_auth_database_and_malformed_failures(self):
        sessions = [http_session(status=s) for s in (401, 403, 500, 302)]
        sessions += [http_session({'code':400, 'message':'database password=secret'}),
                     http_session({}), http_session(page(-1)), http_session(page(True)),
                     http_session(page(0)), http_session(page(10, []))]
        for exc in (requests.Timeout('secret'), requests.ConnectionError('secret')):
            session = http_session()
            session.get.side_effect = exc
            sessions.append(session)
        for session in sessions:
            # These are independent transport scenarios, not a breaker sequence.
            from app.services.inspection_agent.circuit_breaker import BREAKER_NAMESPACE
            self.tool_runtime.cache.client.delete(BREAKER_NAMESPACE + 'get_recent_alarms')
            with self.subTest(session=session):
                result, trace, wire, _, model = self.run_loop('查询裂缝告警', session=session, expect_incomplete=True)
                tool = json.loads(wire[1][-1]['content'])
                self.assertFalse(tool['success'])
                self.assertNotIn('total', tool)
                self.assertNotIn('secret', wire[1][-1]['content'])
                self.assertEqual(tool, trace[1]['result'])
                self.assertTrue(trace[1]['handler_executed'])
                self.assertFalse(trace[1]['alarm_query_succeeded'])
                self.assertTrue(trace[-1]['has_executed_tool'])
                self.assertFalse(trace[-1]['has_successful_alarm_query'])
                self.assertEqual(model.call_count, 3)

    def test_no_permission_never_queries(self):
        result, trace, wire, session, _ = self.run_loop(
            '查询裂缝告警', user=SimpleNamespace(role='user'), expect_incomplete=True)
        session.get.assert_not_called()
        self.assertEqual(trace[1]['result']['code'], 'alarm_forbidden')
        self.assertFalse(trace[1]['alarm_query_succeeded'])
        self.assertEqual(json.loads(wire[1][-1]['content'])['code'], 'alarm_forbidden')

    def test_unknown_tool_and_invalid_json_never_queries(self):
        for reply in [call(name='os.system'), call('{'), call('[]'), call('null'),
                      call('{"days":NaN}'), call('{"limit":2,"limit":3}')]:
            with self.subTest(reply=reply):
                result, trace, wire, session, _ = self.run_loop(
                    '查询裂缝告警', replies=[reply, final(), final()], expect_incomplete=True)
                session.get.assert_not_called()
                self.assertFalse(trace[1]['result']['success'])
                self.assertEqual(wire[1][-1]['tool_call_id'], 'call-1')
                self.assertFalse(json.loads(wire[1][-1]['content'])['success'])
                self.assertFalse(trace[1]['handler_executed'])
                self.assertFalse(trace[1]['alarm_query_succeeded'])
                self.assertTrue(trace[-1]['has_requested_tools'])
                self.assertFalse(trace[-1]['has_executed_tool'])

    def test_invalid_parameters_are_not_successful_execution(self):
        _, trace, wire, session, model = self.run_loop('查询裂缝告警', '{"limit":21}', expect_incomplete=True)
        self.assertEqual(trace[1]['result']['code'], 'invalid_tool_arguments')
        self.assertFalse(trace[1]['handler_executed'])
        self.assertFalse(trace[1]['alarm_query_succeeded'])
        self.assertEqual(wire[1][-1]['tool_call_id'], 'call-1')
        session.get.assert_not_called()
        self.assertEqual(model.call_count, 3)

    def test_truthy_success_values_do_not_count_as_success(self):
        original = registry.TOOLS['get_recent_alarms']
        for value in [False, None, 1, 'true']:
            with self.subTest(success=value), patch.object(agent, 'TOOLS', {**registry.TOOLS,
                    'get_recent_alarms': replace(original, handler=MagicMock(return_value={'success':value}))}):
                _, trace, _, _, _ = self.run_loop('查询裂缝告警', expect_incomplete=True)
                self.assertTrue(trace[1]['handler_executed'])
                self.assertFalse(trace[1]['alarm_query_succeeded'])

    def test_model_requested_query_needs_success_even_without_keyword_intent(self):
        question = '帮我看看吧'
        self.assertFalse(agent.requires_alarm_query(question))
        _, trace, _, session, _ = self.run_loop(question, '{"limit":21}', expect_incomplete=True)
        session.get.assert_not_called()
        self.assertTrue(trace[-1]['has_requested_tools'])
        self.assertFalse(trace[-1]['has_successful_alarm_query'])

    def test_strict_parameter_validation(self):
        invalid = [({'days': True}, '最近一天'), ({'days':'3'}, '最近三天'),
                   ({'days':3.0}, '最近三天'), ({'days':0}, '最近零天'), ({'days':91}, '最近91天'),
                   ({'limit':21}, ''), ({'limit':False}, ''), ({'url':'http://evil'}, ''),
                   ({'user_id':1}, ''), ({'start_time':None,'end_time':None}, ''),
                   ({'days':3,'start_time':'2026-10-28','end_time':'2026-10-30'}, '最近三天'),
                   ({'start_time':'2026-10-28'}, '2026-10-28起'),
                   ({'start_time':'2026-02-30','end_time':'2026-03-01'}, '2026-02-30至2026-03-01'),
                   ({'days':7}, ''), ({'days':7}, '最近三天'),
                   ({'start_time':'2026-10-29','end_time':'2026-10-30'}, ''),
                   ({}, '2026-10-30 08:00:00'),
                   ({}, '2026-10-30 08:00到2026-10-30 09:00'),
                   ({}, '2026-10-30T08:00:00Z到2026-10-30T09:00:00Z'),
                   ({}, '今天最近三天'),
                   ({}, '2026-10-30至2026-10-28'), ({}, '2026-01-01至2026-10-30')]
        for args, text in invalid:
            with self.subTest(args=args, text=text), self.assertRaises(ToolInputError):
                registry.validate_arguments(registry.ALARM_TOOL, json.dumps(args), text, NOW)

    def test_relative_time_uses_each_actual_request(self):
        for now in (NOW, NOW + timedelta(days=12)):
            args = registry.validate_arguments(registry.ALARM_TOOL, '{}', '查询告警', now)
            self.assertEqual(args['start_time'], (now-timedelta(days=7)).strftime('%Y-%m-%d %H:%M:%S'))

    def test_multiple_calls_each_gets_matching_id(self):
        reply = call()
        reply['tool_calls'] += call(ident='call-2')['tool_calls']
        result, trace, wire, session, _ = self.run_loop('查询裂缝告警', replies=[reply, final()])
        self.assertEqual([m['tool_call_id'] for m in wire[1] if m['role']=='tool'], ['call-1','call-2'])
        self.assertEqual(session.get.call_count, 2)
        self.assertEqual(result[0], MODEL_ANSWER)

    def test_bad_invocation_can_be_corrected(self):
        result, trace, wire, session, _ = self.run_loop('查询裂缝告警', replies=[
            call('{"limit":21}'), call(ident='call-2'), final()])
        self.assertEqual(session.get.call_count, 1)
        self.assertEqual(result[0], MODEL_ANSWER)
        self.assertFalse(json.loads(wire[1][-1]['content'])['success'])
        self.assertTrue(json.loads(wire[2][-1]['content'])['success'])
        self.assertFalse(trace[1]['alarm_query_succeeded'])
        self.assertTrue(trace[3]['handler_executed'])
        self.assertTrue(trace[3]['alarm_query_succeeded'])

    def test_failed_business_query_can_be_retried_successfully(self):
        session = http_session()
        first_response = MagicMock(status_code=500)
        successful_response = session.get.return_value
        session.get.side_effect = [first_response, successful_response]
        result, trace, wire, session, model = self.run_loop('查询裂缝告警', session=session, replies=[
            call(), call(ident='call-2'), final()])
        self.assertFalse(trace[1]['alarm_query_succeeded'])
        self.assertTrue(trace[3]['alarm_query_succeeded'])
        self.assertEqual(result[0], MODEL_ANSWER)
        self.assertEqual(session.get.call_count, 2)
        self.assertEqual(model.call_count, 3)
        self.assertEqual(wire[2][-1]['tool_call_id'], 'call-2')

    def test_failed_query_cannot_execute_past_round_limit(self):
        result, trace, wire, session, model = self.run_loop('查询裂缝告警', replies=[
            call('{"limit":21}'), final('有 9999 条告警。'), call(ident='call-3')], expect_incomplete=True)
        # The third round is reserved for a final answer; no fourth model call.
        session.get.assert_not_called()
        self.assertEqual(model.call_count, 3)
        self.assertEqual(trace[-2]['result']['code'], 'tool_round_limit')
        self.assertFalse(trace[-1]['has_successful_alarm_query'])

    def test_round_limit_stops_at_three_and_no_third_query(self):
        with patch.object(agent, 'complete_turn', side_effect=[(call(ident=f'c{i}'),'m') for i in range(3)]) as model, \
                patch.object(agent, 'now_shanghai', return_value=NOW), \
                patch.object(alarms.requests, 'Session', return_value=http_session()) as session:
            with self.assertRaises(HTTPException) as error:
                agent.run_legacy_agent([{'role':'user','content':'查询裂缝告警'}], 'r', USER, 't')
        self.assertEqual(error.exception.detail['code'], 'agent_round_limit')
        self.assertEqual(model.call_count, 3)
        self.assertEqual(session.call_count, 2)

    def test_query_does_not_stop_at_clarification(self):
        result, trace, wire, session, model = self.run_loop('查询裂缝告警', replies=[
            final('请补充时间'), call(), final()])
        self.assertEqual(model.call_count, 3)
        session.get.assert_called_once()
        self.assertEqual(result[0], MODEL_ANSWER)

    def test_no_tool_after_three_rounds_returns_query_incomplete(self):
        content = '最后一轮模型原文，保留数字 9999。'
        result, trace, _, session, model = self.run_loop(
            '查询裂缝告警', replies=[final(), final(), final(content)], expect_incomplete=True)
        self.assertEqual(model.call_count, 3)
        session.get.assert_not_called()
        self.assertNotIn('9999', result.detail['message'])
        self.assertEqual(trace[-1], {'event':'alarm_query_incomplete', 'has_requested_tools':False,
            'has_executed_tool':False, 'has_successful_alarm_query':False})


class ToolWireAPITest(unittest.TestCase):
    """Explicit legacy model-tool protocol adapter; normal API task tests live separately."""
    def setUp(self):
        chat_tests.InspectionChatTest.setUp(self)
        from app.api.v1 import inspection_agent as api
        for setting in (patch.object(api,'routing_enabled',return_value=False),
                        patch.object(api,'run_agent',side_effect=agent.run_legacy_agent)):
            setting.start();self.addCleanup(setting.stop)
    post = chat_tests.InspectionChatTest.post
    mock_http = chat_tests.InspectionChatTest.mock_http
    create_conversation = chat_tests.InspectionChatTest.create_conversation

    def test_noun_query_waits_for_tool_result_before_persisting_answer(self):
        session = self.mock_http()
        session.post.return_value.json.side_effect = [{'choices': [{'message': reply}]} for reply in [
            final('调用工具获取最近一周的裂缝告警数据...'), call('{"days":7}'), final('查询结果：没有告警。')]]
        business = http_session(page(0, []))
        with patch.object(llm.requests, 'Session', side_effect=[session, session, business, session]), \
                patch.object(agent, 'now_shanghai', return_value=NOW), \
                patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin,user'}):
            response = self.post({**self.body, 'message': '最近一周的裂缝告警'})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['message'], '查询结果：没有告警。')
        business.get.assert_called_once()
        self.assertEqual(session.post.call_count, 3)
        self.assertEqual(self.db.query(InspectionTurn).one().status, 'completed')
        self.assertEqual([item.content for item in self.db.query(InspectionMessage).order_by(InspectionMessage.sequence)],
                         ['最近一周的裂缝告警', '查询结果：没有告警。'])

    def test_noun_query_without_tool_call_is_failed_not_completed(self):
        session = self.mock_http(data={'choices': [{'message': final('调用工具获取最近一周的裂缝告警数据...')}]})
        with patch.object(llm.requests, 'Session', return_value=session):
            response = self.post({**self.body, 'message': '最近一周的裂缝告警'})
        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()['detail']['code'], 'alarm_query_incomplete')
        self.assertEqual(self.db.query(InspectionTurn).one().status, 'failed')
        self.assertEqual(self.db.query(InspectionMessage).count(), 0)

    def test_alarm_query_requires_login_before_model_or_tool(self):
        with patch.object(llm.requests, 'Session') as session:
            response = self.client.post(self.path, json={**self.body, 'message':'查询裂缝告警'})
        self.assertEqual(response.status_code, 401)
        session.assert_not_called()

    def test_model_without_tool_parser_keeps_plain_chat_working(self):
        session = self.mock_http()
        session.post.return_value.status_code = 400
        session.post.return_value.json.return_value = {'error': {'message':
            'auto tool choice requires --enable-auto-tool-choice and --tool-call-parser'}}
        good = self.mock_http()
        with patch.object(llm.requests, 'Session', side_effect=[session, good]):
            response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('tools', good.post.call_args.kwargs['json'])

    def test_model_without_tool_parser_reports_configuration_error_for_query(self):
        session = self.mock_http(status=400, data={'error': {'message':'requires --enable-auto-tool-choice'}})
        with patch.object(llm.requests, 'Session', return_value=session):
            response = self.post({**self.body, 'message':'查询裂缝告警'})
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()['detail']['code'], 'model_tools_unavailable')

    def test_uncompleted_queries_use_api_error_structure_without_final_answer(self):
        self.db.query(User).filter(User.id == 17).update({'role': 'admin'})
        self.db.commit()
        for failure in ['no_call', 'invalid_arguments', 'timeout', '403', '500', 'business_error']:
            with self.subTest(failure=failure):
                session = self.mock_http()
                generated_count = final('模型编造：共有 9999 条告警。')
                business = http_session()
                if failure == 'no_call':
                    replies = [generated_count]*3
                    sessions = [session]*3
                elif failure == 'invalid_arguments':
                    replies = [call('{"limit":21}'), generated_count, generated_count]
                    sessions = [session]*3
                else:
                    replies = [call(), generated_count, generated_count]
                    sessions = [session, business, session, session]
                    if failure == 'timeout':
                        business.get.side_effect = requests.Timeout('private-secret')
                    elif failure == 'business_error':
                        business.get.return_value.json.return_value = {'code':400,'message':'private-secret'}
                    else:
                        business.get.return_value.status_code = int(failure)
                session.post.return_value.json.side_effect = [{'choices':[{'message':reply}]} for reply in replies]
                with patch.object(llm.requests, 'Session', side_effect=sessions), \
                        patch.object(agent, 'now_shanghai', return_value=NOW), \
                        patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES':'admin'}):
                    response = self.post({**self.body, 'message':'最近一周有多少条危险裂缝？'})
                self.assertEqual(response.status_code, 502)
                self.assertEqual(set(response.json()), {'detail'})
                self.assertEqual(response.json()['detail']['code'], 'alarm_query_incomplete')
                self.assertEqual(response.json()['detail']['requestId'], 'request-1')
                self.assertIn('查询未完成', response.json()['detail']['message'])
                self.assertNotIn('9999', response.text)
                self.assertNotIn('private-secret', response.text)
                self.assertEqual(session.post.call_count, 3)
                if failure in {'no_call', 'invalid_arguments'}:
                    business.get.assert_not_called()

    def test_null_content_tool_call_and_tool_result_are_accepted(self):
        self.db.query(User).filter(User.id == 17).update({'role': 'admin'})
        self.db.commit()
        session = self.mock_http()
        session.post.return_value.json.side_effect = [
            {'choices':[{'message':call()}]}, {'choices':[{'message':final('模型回答')}]}]
        business = http_session(page(0, []))
        # requests is shared between adapters: route sessions by order, keeping both mocked.
        with patch.object(llm.requests, 'Session', side_effect=[session, business, session]), \
                patch.object(agent, 'now_shanghai', return_value=NOW):
            response = self.post({**self.body, 'message':'查一下裂缝告警'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['message'], '模型回答')
        self.assertEqual(
            set(response.json()),
            {'message', 'content', 'status', 'error_code', 'user_message', 'retryable', 'completion_status',
             'conversationId', 'requestId', 'model', 'sources'},
        )
        self.assertEqual(response.json()['sources'], [])
        self.assertEqual(session.post.call_args.kwargs['json']['messages'][-1]['role'], 'tool')
        tool_message = session.post.call_args.kwargs['json']['messages'][-1]
        self.assertEqual(tool_message['tool_call_id'], 'call-1')
        self.assertEqual(json.loads(tool_message['content'])['total'], 0)
        business.get.assert_called_once()

    def test_malformed_tool_call_protocol_rejected(self):
        for calls in [[{'id':'c','type':'function','function':{'name':'get_recent_alarms','arguments':{}}}],
                      [call()['tool_calls'][0]]*2, 'bad', [call()['tool_calls'][0]]*5]:
            session = self.mock_http(data={'choices':[{'message':{'content':None,'tool_calls':calls}}]})
            with self.subTest(calls=calls), patch.object(llm.requests, 'Session', return_value=session):
                self.assertEqual(self.post().status_code, 502)


if __name__ == '__main__':
    unittest.main()
