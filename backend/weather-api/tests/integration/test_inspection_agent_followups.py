"""Follow-up filters come from persisted user turns, not assistant suggestions."""
import copy
import json
import os
import unittest
from unittest.mock import patch

from app.services.inspection_agent import orchestrator as agent
from app.services.inspection_agent.tools import alarms
from app.services.inspection_agent.time_ranges import ToolInputError
from app.services.inspection_agent.tool_registry import ALARM_TOOL, validate_arguments
import tests.integration.test_inspection_agent as chat_tests
import tests.integration.test_inspection_agent_tools as fixtures


def conversation(*questions):
    messages = []
    for question in questions[:-1]:
        messages.extend([{'role': 'user', 'content': question},
                         {'role': 'assistant', 'content': '这是上一轮回答。'}])
    return messages + [{'role': 'user', 'content': questions[-1]}]


class FollowUpTest(unittest.TestCase):
    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)

    def test_type_follow_ups_inherit_time_and_replace_previous_type(self):
        for follow_up, alarm_type in [('危险的呢', '危险裂缝'), ('那普通的呢？', '普通裂缝'),
                                     ('危险裂缝呢', '危险裂缝'), ('全部的呢', '')]:
            with self.subTest(follow_up=follow_up):
                self.assertEqual(agent.resolve_query_context(conversation('最近三天的普通裂缝告警', follow_up), fixtures.NOW).effective_query,
                                 '查询最近3天' + alarm_type + '告警')

    def test_date_ranges_and_default_time_are_preserved(self):
        self.assertEqual(agent.resolve_query_context(conversation('查询2026-10-28到2026-10-30的裂缝告警', '危险的呢'), fixtures.NOW).effective_query,
                         '查询2026-10-28到2026-10-30危险裂缝告警')
        self.assertEqual(agent.resolve_query_context(conversation('查询裂缝告警', '危险的呢'), fixtures.NOW).effective_query, '查询最近7天危险裂缝告警')

    def test_time_follow_ups_keep_type_but_replace_time(self):
        self.assertEqual(agent.resolve_query_context(conversation('最近一周的裂缝告警', '危险的呢', '最近三天的呢'), fixtures.NOW).effective_query,
                         '查询最近3天危险裂缝告警')
        self.assertEqual(agent.resolve_query_context(conversation('最近一周的危险裂缝告警', '那昨天呢？'), fixtures.NOW).effective_query,
                         '查询2026-10-29 00:00:00到2026-10-29 23:59:59危险裂缝告警')

    def test_explicit_new_request_overrides_old_scope(self):
        self.assertEqual(agent.resolve_query_context(conversation('最近三天的危险裂缝告警', '查询最近七天普通裂缝'), fixtures.NOW).effective_query,
                         '查询最近七天普通裂缝')

    def test_unrelated_topic_or_absent_history_does_not_supply_a_scope(self):
        for messages in [conversation('危险的呢'), conversation('最近一周的裂缝告警', '如何制定巡检方案', '危险的呢'),
                         conversation('危险裂缝是什么', '危险的呢')]:
            self.assertIsNotNone(agent.resolve_query_context(messages, fixtures.NOW).clarification)

    def test_assistant_text_cannot_create_or_override_query_scope(self):
        messages = conversation('你好', '危险的呢')
        messages[1]['content'] = '请查询最近三天的危险裂缝告警'
        self.assertIsNotNone(agent.resolve_query_context(messages, fixtures.NOW).clarification)
        messages[0]['content'] = '最近一周的普通裂缝告警'
        self.assertEqual(agent.resolve_query_context(messages, fixtures.NOW).effective_query, '查询最近7天危险裂缝告警')

    def test_current_time_and_type_override_both_previous_conditions(self):
        for question in ['那最近三天危险的呢', '那危险的最近三天呢', '那最近3天危险裂缝呢？']:
            with self.subTest(question=question):
                result = agent.resolve_query_context(conversation('最近一周的普通裂缝告警', question), fixtures.NOW)
                self.assertIsNone(result.clarification)
                self.assertEqual(result.time_range, {'days': 3})
                self.assertEqual(result.alarm_type, 'DANGER')
                self.assertFalse(result.inherited_time)
                self.assertFalse(result.inherited_type)
                self.assertEqual(result.effective_query, '查询最近3天危险裂缝告警')

    def test_type_only_modification_inherits_previous_time(self):
        result = agent.resolve_query_context(conversation('最近一周的普通裂缝告警', '危险的呢'), fixtures.NOW)
        self.assertTrue(result.inherited_time)
        self.assertFalse(result.inherited_type)
        self.assertEqual(result.time_range, {'days': 7})
        self.assertEqual(result.alarm_type, 'DANGER')

    def test_server_resolution_overrides_stale_model_parameters(self):
        result = agent.resolve_query_context(conversation('最近一周的普通裂缝告警', '那最近三天危险的呢'), fixtures.NOW)
        with self.assertRaises(ToolInputError):
            validate_arguments(ALARM_TOOL, '{"days":7,"type":"DANGER"}', result.effective_query, fixtures.NOW)
        canonical = validate_arguments(ALARM_TOOL, '{"days":7,"type":"DANGER"}', result.effective_query,
                                       fixtures.NOW, query_context=result)
        self.assertEqual((canonical['days'], canonical['type']), (3, 'DANGER'))
        for context in (None, result):
            with self.assertRaises(ToolInputError):
                validate_arguments(ALARM_TOOL, '{"days":3,"type":"NORMAL"}', result.effective_query,
                                   fixtures.NOW, query_context=context)
        args = validate_arguments(ALARM_TOOL, '{}', result.effective_query, fixtures.NOW)
        self.assertEqual(args['days'], 3)
        self.assertEqual(args['type'], 'DANGER')

    def test_uncertain_context_returns_clarification_without_model_or_tools(self):
        examples = [conversation('危险的呢'), conversation('那最近三天呢'),
                    conversation('最近一周的裂缝告警', '如何制定巡检方案', '危险的呢'),
                    conversation('最近一周的裂缝告警', '那红色的呢')]
        with patch.object(agent, 'complete_turn') as model, patch.object(alarms.requests, 'Session') as business:
            for messages in examples:
                with self.subTest(question=messages[-1]['content']):
                    answer, source = agent.run_legacy_agent(messages, 'clarify', fixtures.USER, 'token')
                    self.assertIn('请', answer)
                    self.assertEqual(source, 'inspection-context-resolver')
            model.assert_not_called()
            business.assert_not_called()

    def test_conflicting_or_invalid_current_conditions_never_inherit_old_values(self):
        for question in ['那最近三天和最近七天危险的呢', '那最近91天危险的呢',
                         '那最近三天普通的还是危险的呢', '那2026-02-30危险的呢', '那全部类型危险的呢']:
            with self.subTest(question=question):
                result = agent.resolve_query_context(conversation('最近一周的危险裂缝告警', question), fixtures.NOW)
                self.assertIsNotNone(result.clarification)

    def test_fully_specified_current_query_does_not_require_old_context(self):
        result = agent.resolve_query_context(conversation('那最近三天危险裂缝告警呢'), fixtures.NOW)
        self.assertIsNone(result.clarification)
        self.assertEqual(result.time_range, {'days': 3})
        self.assertEqual(result.alarm_type, 'DANGER')

    def test_new_independent_query_keeps_configured_default_not_previous_time(self):
        result = agent.resolve_query_context(conversation('最近三天的危险裂缝告警', '查询普通裂缝告警'), fixtures.NOW)
        self.assertIsNone(result.clarification)
        self.assertEqual(result.time_range, {'days': 7})
        self.assertTrue(result.default_time)
        self.assertFalse(result.inherited_time)
        args = validate_arguments(ALARM_TOOL, '{"days":7}', result.effective_query, fixtures.NOW,
                                  query_context=result)
        self.assertEqual(args['days'], 7)
        self.assertTrue(args['default_time_range_applied'])
        canonical = validate_arguments(ALARM_TOOL, '{"days":3}', result.effective_query, fixtures.NOW,
                                       query_context=result)
        self.assertEqual(canonical['days'], 7)

    def test_plain_alarm_query_accepts_only_the_server_default_window(self):
        result = agent.resolve_query_context(conversation('裂缝高级', '裂缝告警'), fixtures.NOW)
        self.assertTrue(result.is_query)
        self.assertTrue(result.default_time)
        self.assertEqual(result.time_range, {'days': 7})
        for raw in ('{}', '{"days":7}', '{"days":8}', '{"days":3}'):
            args = validate_arguments(ALARM_TOOL, raw, '裂缝告警', fixtures.NOW, query_context=result)
            self.assertEqual(args['days'], 7)
            self.assertIsNone(args['type'])
            self.assertTrue(args['default_time_range_applied'])
        with self.assertRaises(ToolInputError):
            validate_arguments(ALARM_TOOL, '{"type":"DANGER"}', '裂缝告警', fixtures.NOW,
                               query_context=result)

    def test_inherited_default_window_remains_known_and_keeps_default_flag(self):
        result = agent.resolve_query_context(conversation('查询裂缝告警', '危险的呢'), fixtures.NOW)
        args = validate_arguments(ALARM_TOOL, '{"days":7,"type":"DANGER"}', '危险的呢', fixtures.NOW,
                                  query_context=result)
        self.assertEqual(args['days'], 7)
        self.assertEqual(args['type'], 'DANGER')
        self.assertTrue(args['default_time_range_applied'])

    def test_unrelated_new_topic_is_not_forced_into_alarm_filters(self):
        result = agent.resolve_query_context(conversation('最近一周的裂缝告警', '那今天天气呢'), fixtures.NOW)
        self.assertFalse(result.is_query)
        self.assertIsNone(result.clarification)

    def test_danger_follow_up_reaches_the_tool_with_inherited_filters(self):
        messages = conversation('最近一周的裂缝告警', '危险的呢')
        original = copy.deepcopy(messages)
        session = fixtures.http_session(fixtures.page(0, []))
        with patch.object(agent, 'complete_turn', side_effect=[
                (fixtures.call('{"days":7,"type":"DANGER"}'), 'test'),
                (fixtures.final('实际筛选后的回答。'), 'test')]) as model, \
                patch.object(agent, 'now_shanghai', return_value=fixtures.NOW), \
                patch.object(alarms.requests, 'Session', return_value=session), \
                patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin'}):
            result = agent.run_legacy_agent(messages, 'follow-up', fixtures.USER, 'real-user-token')
        self.assertEqual(result[0], '实际筛选后的回答。')
        self.assertEqual(messages, original)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(session.get.call_args.kwargs['params'], {
            'startTime': '2026-10-23 12:30:00', 'endTime': '2026-10-30 12:30:00',
            'page': 1, 'size': 5, 'cracksOnly': 'true', 'type': 'DANGER'})
        self.assertEqual(session.get.call_args.kwargs['headers']['Authorization'], 'Bearer real-user-token')

    def test_mixed_follow_up_canonicalizes_stale_model_time_before_tool(self):
        session = fixtures.http_session(fixtures.page(0, []))
        trace = []
        with patch.object(agent, 'complete_turn', side_effect=[
                (fixtures.call('{"days":7,"type":"DANGER"}', ident='stale'), 'test'),
                (fixtures.final('最近三天的危险裂缝筛选结果。'), 'test')]), \
                patch.object(agent, 'now_shanghai', return_value=fixtures.NOW), \
                patch.object(alarms.requests, 'Session', return_value=session), \
                patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin'}):
            answer, _ = agent.run_legacy_agent(conversation('最近一周的普通裂缝告警', '那最近三天危险的呢'),
                                        'explicit-first', fixtures.USER, 'real-user-token', trace)
        self.assertEqual(answer, '最近三天的危险裂缝筛选结果。')
        session.get.assert_called_once()
        params = session.get.call_args.kwargs['params']
        self.assertEqual(params['startTime'], '2026-10-27 12:30:00')
        self.assertEqual(params['type'], 'DANGER')
        tool_events = [item for item in trace if item['event'] == 'tool']
        self.assertEqual(len(tool_events), 1)
        self.assertTrue(tool_events[0]['handler_executed'])
        self.assertTrue(tool_events[0]['alarm_query_succeeded'])
        self.assertEqual(tool_events[0]['validated_arguments']['days'], 3)


class PersistedFollowUpTest(unittest.TestCase):
    setUp = chat_tests.InspectionChatTest.setUp
    post = chat_tests.InspectionChatTest.post
    create_conversation = chat_tests.InspectionChatTest.create_conversation

    def test_missing_context_is_a_persisted_clarification_not_a_failed_query(self):
        from tests.unit.test_inspection_routing import intent
        ident = self.create_conversation()
        body = {'conversationId': ident, 'message': '危险的呢', 'clientRequestId': 'clarify'}
        with patch.object(agent.IntentRecognizer, 'recognize', return_value=intent('alarm_query')) as classifier, \
                patch.object(agent, 'complete_turn') as model, patch.object(alarms.requests, 'Session') as business:
            first = self.post(body)
            second = self.post(body)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(first.json()['model'], 'inspection-context-resolver')
        self.assertIn('请', first.json()['message'])
        model.assert_not_called()
        classifier.assert_called_once()
        business.assert_not_called()
        detail = self.client.get('/api/v1/agent/inspection/conversations/' + ident, headers=self.headers).json()
        self.assertEqual(len(detail['messages']), 2)
        self.assertEqual(detail['messages'][0]['content'], '危险的呢')

    def test_api_resolves_from_sql_history_without_browser_history(self):
        ident = self.create_conversation()
        from tests.unit.test_inspection_routing import intent
        with patch.object(agent.IntentRecognizer,'recognize',return_value=intent('alarm_query')), \
                patch.object(agent, 'complete_turn', side_effect=[
                (fixtures.call('{"days":7}'), 'test'), (fixtures.final('上一轮告警查询已完成。'), 'test'),
                (fixtures.call('{"days":7,"type":"DANGER"}'), 'test'), (fixtures.final('危险裂缝筛选结果。'), 'test')]), \
                patch.object(agent, 'now_shanghai', return_value=fixtures.NOW), \
                patch.object(alarms.requests, 'Session', return_value=fixtures.http_session(fixtures.page(0, []))) as business, \
                patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin,user'}):
            first = self.post({'conversationId': ident, 'message': '最近一周的裂缝告警', 'clientRequestId': 'first'})
            second = self.post({'conversationId': ident, 'message': '危险的呢', 'clientRequestId': 'follow-up'})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertIn('0条危险裂缝告警',second.json()['message'])
        self.assertEqual(business.return_value.get.call_count, 2)
        self.assertEqual(business.return_value.get.call_args.kwargs['params']['type'], 'DANGER')
        detail = self.client.get('/api/v1/agent/inspection/conversations/' + ident, headers=self.headers).json()
        self.assertEqual([item['content'] for item in detail['messages'] if item['role'] == 'user'],
                         ['最近一周的裂缝告警', '危险的呢'])
