"""Step three: SQLite + fakeredis/Lua + mocked model and business HTTP.

Run the same API tests against an isolated real Redis with
tests/verify_inspection_redis.py; no real GPU, credentials or alarm data needed.
"""
import json
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import datetime
from unittest.mock import patch

from fastapi import HTTPException
from redis.exceptions import ConnectionError as RedisConnectionError

from app.api.v1 import inspection_agent as api
from app.models.inspection import InspectionConversation as Conversation, InspectionMessage as Message, InspectionTurn as Turn
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.memory import manager as memory_module
from app.services.inspection_agent.memory.conversations import ConversationRepository, request_fingerprint
from app.services.inspection_agent.memory import (InspectionMemoryManager, ConversationLease, MemoryUnavailable,
                                                 digest, memory_keys, encode)
from app.services.inspection_agent.memory.config import MemorySettings
from app.services.inspection_agent.tools import alarms
from tests.fixtures.inspection_memory_fixtures import make_memory_store
import tests.integration.test_inspection_conversations as sql_tests
import tests.integration.test_inspection_agent_tools as fixtures
from scripts.admin.purge_inspection_memory import purge


class InspectionMemoryTest(unittest.TestCase):
    setUp = sql_tests.InspectionConversationsTest.setUp
    make_engine = sql_tests.InspectionConversationsTest.make_engine
    make_app = sql_tests.InspectionConversationsTest.make_app
    create = sql_tests.InspectionConversationsTest.create
    chat = sql_tests.InspectionConversationsTest.chat
    detail = sql_tests.InspectionConversationsTest.detail

    def seed(self, ident, questions, answer='已回答'):
        from tests.unit.test_inspection_routing import intent

        def answer_turn(messages, *args, **kwargs):
            if messages.query_resolution.is_query and not messages.query_resolution.clarification:
                orchestrator.run_agent(messages, *args, **kwargs)
            return answer, 'mock-qwen'

        with patch.object(api, 'run_agent', side_effect=answer_turn), \
                patch.object(orchestrator.IntentRecognizer, 'recognize', return_value=intent('alarm_query')), \
                patch.object(alarms.requests, 'Session', return_value=fixtures.http_session(fixtures.page(0, []))):
            for index, question in enumerate(questions):
                response = self.chat(ident, question, 'seed-' + str(index))
                self.assertEqual(response.status_code, 200, response.text)
                self.assertEqual(response.headers['X-Inspection-Memory'], 'redis')

    def expire(self, keys):
        # True key expiry, not a mock of the manager's miss/recovery branch.
        for name, key in keys.items():
            if name != 'lock':
                self.memory_store.client.pexpire(key, 1)
        time.sleep(0.01)

    def query(self, ident, question, raw, request_id='follow-up'):
        http = fixtures.http_session(fixtures.page(0, []))
        from tests.unit.test_inspection_routing import intent
        with patch.object(orchestrator.IntentRecognizer,'recognize',return_value=intent('alarm_query')), \
                patch.object(orchestrator, 'complete_turn', side_effect=[
                (fixtures.call(raw), 'mock-qwen'), (fixtures.final('实时查询无告警'), 'mock-qwen')]) as model, \
                patch.object(alarms.requests, 'Session', return_value=http):
            result = self.chat(ident, question, request_id)
        self.assertEqual(result.status_code, 200, result.text)
        self.assertEqual(model.call_count, 0)
        http.get.assert_called_once()
        return result, http.get.call_args.kwargs['params']

    def test_only_executed_interval_survives_midnight_expiry_and_replay(self):
        from datetime import timedelta
        for phrase in ('最近一周', '昨天', '本月'):
            with self.subTest(phrase=phrase):
                ident = self.create()
                keys = memory_keys(1, ident)
                initial = phrase + '的普通裂缝告警'
                with patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW):
                    first, original = self.query(ident, initial, '{}', 'initial')
                self.assertNotIn('_inspection_alarm_query', first.json())
                with patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW + timedelta(days=3)):
                    for label in ('warm', 'restored'):
                        if label == 'restored':
                            self.expire(keys)
                        _, params = self.query(ident, '危险的呢', '{}', label)
                        self.assertEqual(params, dict(original, type='DANGER'))
                    replay = self.chat(ident, initial, 'initial')
                    self.assertEqual(replay.json(), first.json())
                    _, changed = self.query(ident, '那最近三天危险的呢', '{}', 'new-time')
                    self.assertNotEqual(changed['endTime'], original['endTime'])
                    self.expire(keys)
                    _, inherited = self.query(ident, '普通的呢', '{}', 'new-follow')
                    self.assertEqual(inherited, dict(changed, type='NORMAL'))

    def test_planner_clarification_preserves_last_executed_interval(self):
        from tests.unit.test_inspection_routing import intent
        for restore in (False, True):
            with self.subTest(restore=restore):
                ident = self.create()
                _, original = self.query(ident, '查询上周普通裂缝告警', '{}', 'initial')
                with patch.object(orchestrator.IntentRecognizer, 'recognize', return_value=intent('alarm_query')), \
                        patch.object(alarms.requests, 'Session') as http:
                    response = self.chat(ident, '查询昨天前100条告警', 'too-many')
                self.assertEqual(response.json()['status'], 'clarification')
                http.assert_not_called()
                if restore:
                    self.expire(memory_keys(1, ident))
                _, inherited = self.query(ident, '危险的呢', '{}')
                self.assertEqual(inherited, dict(original, type='DANGER'))

    def test_failed_query_does_not_replace_last_success(self):
        from tests.unit.test_inspection_routing import intent
        ident = self.create()
        _, initial = self.query(ident, '最近一周普通裂缝告警', '{}', 'initial')
        with patch.object(orchestrator.IntentRecognizer, 'recognize', return_value=intent('alarm_query')), \
                patch.object(alarms.requests, 'Session', return_value=fixtures.http_session(status=503)) as http:
            failed = self.chat(ident, '昨天危险裂缝告警', 'failed')
            self.assertTrue(http.return_value.get.called)
            self.assertNotEqual(failed.json().get('status'), 'success')
        self.expire(memory_keys(1, ident))
        _, inherited = self.query(ident, '危险的呢', '{}')
        self.assertEqual(inherited, dict(initial, type='DANGER'))

    def test_legacy_text_without_execution_cannot_seed_an_interval(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('无法查询', 'mock')):
            self.chat(ident, '最近三天危险裂缝告警', 'unverified')
        self.expire(memory_keys(1, ident))
        from tests.unit.test_inspection_routing import intent
        with patch.object(orchestrator.IntentRecognizer, 'recognize', return_value=intent('alarm_query')), \
                patch.object(alarms.requests, 'Session') as http:
            response = self.chat(ident, '普通的呢', 'check')
        http.assert_not_called()
        self.assertEqual(response.json()['status'], 'clarification')

    def test_keys_are_inspection_only_user_scoped_and_unambiguous(self):
        a = memory_keys(1, '23')
        self.assertEqual(a, memory_keys(1, '23'))
        self.assertNotEqual(a, memory_keys(12, '3'))
        self.assertNotEqual(a, memory_keys(2, '23'))
        self.assertTrue(all(key.startswith(memory_module.MEMORY_NAMESPACE + '{') for key in a.values()))
        self.assertEqual(len({key.split('}')[0] for key in a.values()}), 1)
        self.assertNotIn('23', a['messages'].split('}')[-1])

    def test_defaults_and_invalid_configuration_are_rejected(self):
        self.assertEqual(MemorySettings().ttl, 86400)
        self.assertEqual(MemorySettings().recent_messages, 8)
        self.assertEqual(MemorySettings().compression_trigger, 15)
        self.assertEqual(MemorySettings().retained_turns, 4)
        self.assertEqual(MemorySettings().summary_target_chars, 800)
        self.assertEqual((MemorySettings().lock_seconds, MemorySettings().renew_seconds), (120, 40))
        for args in ({'ttl': 0}, {'working_messages': 9}, {'renew_seconds': 61}, {'socket_timeout': 0},
                     {'compression_trigger': 14}, {'retained_turns': 3},
                     {'compression_batch_messages': 3}, {'summary_target_chars': 100}):
            with self.assertRaises(ValueError):
                MemorySettings(**args)

    def test_lpush_is_read_chronologically_working_list_is_bounded_sql_is_complete(self):
        ident = self.create()
        self.seed(ident, ['问题' + str(i) for i in range(20)])
        keys, client = memory_keys(1, ident), self.memory_store.client
        newest = [json.loads(item) for item in client.lrange(keys['messages'], 0, -1)]
        self.assertEqual([item['sequence'] for item in newest], list(range(40, 8, -1)))
        self.assertEqual(client.get(keys['summary']), '')
        with patch.object(api, 'run_agent', return_value=('完成', 'mock')) as model:
            self.assertEqual(self.chat(ident, '下一条').status_code, 200)
        self.assertEqual([item['content'] for item in model.call_args.args[0][:-1:2]], ['问题16', '问题17', '问题18', '问题19'])
        with self.sessions() as db:
            self.assertEqual(db.query(Message).count(), 42)
        self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 42)

    def test_warm_cache_does_not_replay_the_full_sql_transcript(self):
        ident = self.create()
        self.seed(ident, ['最近一周的普通裂缝告警'])
        with patch.object(InspectionMemoryManager, '_restore', side_effect=AssertionError('unnecessary SQL restore')):
            _, args = self.query(ident, '危险的呢', '{"days":7,"type":"DANGER"}')
        self.assertEqual(args['type'], 'DANGER')
        self.assertEqual((datetime.fromisoformat(args['endTime']) - datetime.fromisoformat(args['startTime'])).days, 7)

    def test_python_inherits_across_more_than_the_eight_model_messages(self):
        ident = self.create()
        self.seed(ident, ['最近一周的普通裂缝告警'] + ['危险的呢', '普通的呢'] * 10)
        # The initial explicit seven-day question has left BOTH bounded lists.
        self.assertNotIn('最近一周', str(self.memory_store.client.lrange(memory_keys(1, ident)['messages'], 0, -1)))
        _, args = self.query(ident, '危险的呢', '{"days":7,"type":"DANGER"}')
        self.assertEqual(args['type'], 'DANGER')

    def test_expiry_rebuilds_full_parser_state_from_sql_not_just_recent_text(self):
        ident = self.create()
        self.seed(ident, ['最近一周的普通裂缝告警'] + ['危险的呢', '普通的呢'] * 10)
        keys = memory_keys(1, ident)
        self.expire(keys)
        self.assertIsNone(self.memory_store.client.get(keys['state']))
        _, args = self.query(ident, '那最近三天危险的呢', '{"days":3,"type":"DANGER"}')
        self.assertEqual(args['type'], 'DANGER')
        persisted = json.loads(self.memory_store.client.get(keys['state']))['parser']['time_range']
        from datetime import datetime, timedelta
        self.assertEqual(datetime.fromisoformat(persisted['end_time']) - datetime.fromisoformat(persisted['start_time']),
                         timedelta(days=3))
        self.assertEqual(self.detail(ident, limit=100).json()['messageCount'], 44)

    def test_parser_survives_token_budget_excluding_all_history(self):
        ident = self.create()
        self.seed(ident, ['最近一周的普通裂缝告警'], answer='答' * 5000)
        with patch.object(api, 'run_agent', wraps=orchestrator.run_agent) as run:
            _, args = self.query(ident, '危险的呢', '{"days":7,"type":"DANGER"}')
        context = run.call_args.args[0]
        from app.services.inspection_agent.token_budget import TokenBudgetManager
        from app.services.inspection_llm import SYSTEM_PROMPT
        bounded = TokenBudgetManager().fit(context, SYSTEM_PROMPT)
        self.assertEqual(list(bounded), [{'role': 'user', 'content': '危险的呢'}])
        self.assertTrue(context.query_resolution.inherited_time)
        self.assertEqual(args['type'], 'DANGER')

    def test_recovered_python_resolution_canonicalizes_stale_model_conditions(self):
        ident = self.create()
        with patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW):
            self.seed(ident, ['最近一周的普通裂缝告警'])
        self.expire(memory_keys(1, ident))
        http = fixtures.http_session(fixtures.page(0, []))
        from tests.unit.test_inspection_routing import intent
        with patch.object(orchestrator.IntentRecognizer,'recognize',return_value=intent('alarm_query')), \
                patch.object(orchestrator, 'complete_turn', side_effect=[
                (fixtures.call('{"days":7,"type":"DANGER"}'), 'qwen'),
                (fixtures.final('最近三天查询完成'), 'qwen')]) as model, \
                patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW), \
                patch.object(memory_module, 'now_shanghai', return_value=fixtures.NOW), \
                patch.object(alarms.requests, 'Session', return_value=http):
            response = self.chat(ident, '那最近三天危险的呢')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(model.call_count, 0)
        http.get.assert_called_once()
        params = http.get.call_args.kwargs['params']
        self.assertEqual(params['startTime'], '2026-10-27 12:30:00')
        self.assertEqual(params['type'], 'DANGER')

    def test_ambiguous_context_still_clarifies_after_sql_restore(self):
        from tests.unit.test_inspection_routing import intent
        ident = self.create()
        self.seed(ident, ['最近一周的裂缝告警', '如何制定巡检计划'])
        self.expire(memory_keys(1, ident))
        with patch.object(orchestrator.IntentRecognizer, 'recognize', return_value=intent('alarm_query')) as classifier, \
                patch.object(orchestrator, 'complete_turn') as model, patch.object(alarms.requests, 'Session') as http:
            response = self.chat(ident, '危险的呢')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['model'], 'inspection-context-resolver')
        model.assert_not_called()
        classifier.assert_called_once()
        http.assert_not_called()

    def test_assistant_cannot_seed_filters_when_cache_is_rebuilt(self):
        ident = self.create()
        self.seed(ident, ['你好'], answer='查询最近三天危险裂缝告警')
        self.expire(memory_keys(1, ident))
        with patch.object(orchestrator, 'complete_turn') as model:
            response = self.chat(ident, '危险的呢')
        self.assertEqual(response.json()['model'], 'inspection-context-resolver')
        model.assert_not_called()

    def test_rebuild_anchors_yesterday_to_the_original_user_message_date(self):
        ident = self.create()
        with patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW):
            self.seed(ident, ['昨天的普通裂缝告警'])
        with self.sessions() as db:
            row = db.query(Message).filter(Message.role == 'user').one()
            row.created_at = datetime(2026, 10, 30, 4, 30)  # UTC = Shanghai 12:30.
            db.commit()
        self.expire(memory_keys(1, ident))
        _, args = self.query(ident, '危险的呢', '{"start_time":"2026-10-29","end_time":"2026-10-29","type":"DANGER"}')
        self.assertEqual(args['startTime'], '2026-10-29 00:00:00')
        self.assertEqual(args['endTime'], '2026-10-29 23:59:59')

    def test_cache_hit_replays_without_loading_sql_response_or_executing_model(self):
        ident = self.create()
        self.seed(ident, ['你好'])
        with patch.object(ConversationRepository, 'turn', side_effect=AssertionError('full receipt SQL not needed')), \
                patch.object(api, 'run_agent') as model:
            response = self.chat(ident, '你好', 'seed-0')
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()['message'], '已回答')
        model.assert_not_called()

    def test_corrupt_or_expired_receipt_falls_back_to_durable_receipt(self):
        ident = self.create()
        self.seed(ident, ['你好'])
        key = memory_keys(1, ident)['receipts']
        for value in ('not-json', '{"status":"completed"}', None):
            if value is None:
                self.memory_store.client.delete(key)
            else:
                self.memory_store.client.hset(key, digest('seed-0'), value)
            with patch.object(api, 'run_agent') as model:
                response = self.chat(ident, '你好', 'seed-0')
                conflict = self.chat(ident, '不同消息', 'seed-0')
            self.assertEqual(response.status_code, 200)
            self.assertEqual(conflict.status_code, 409)
            model.assert_not_called()

    def test_receipt_with_wrong_response_conversation_is_not_trusted(self):
        ident = self.create()
        self.seed(ident, ['你好'])
        key = memory_keys(1, ident)['receipts']
        receipt = json.loads(self.memory_store.client.hget(key, digest('seed-0')))
        receipt['response']['conversationId'] = 'another-conversation'
        receipt['response']['message'] = '错误会话的内容'
        self.memory_store.client.hset(key, digest('seed-0'), encode(receipt))
        with patch.object(api, 'run_agent') as model:
            response = self.chat(ident, '你好', 'seed-0')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['conversationId'], ident)
        self.assertEqual(response.json()['message'], '已回答')
        model.assert_not_called()

    def test_receipts_are_bounded_and_old_requests_remain_durably_idempotent(self):
        self.memory_store.settings = replace(self.memory_store.settings, receipt_limit=2)
        ident = self.create()
        self.seed(ident, ['一', '二', '三'])
        keys = memory_keys(1, ident)
        self.assertEqual(self.memory_store.client.hlen(keys['receipts']), 2)
        self.assertEqual(self.memory_store.client.llen(keys['receipt_order']), 2)
        with patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat(ident, '一', 'seed-0').status_code, 200)
            model.assert_not_called()

    def test_success_survives_cache_write_failure_and_retries_do_not_execute_again(self):
        ident = self.create()
        with patch.object(self.memory_store, 'publish', side_effect=MemoryUnavailable()), \
                patch.object(self.memory_store, 'cache_receipt', side_effect=MemoryUnavailable()), \
                patch.object(api, 'run_agent', return_value=('已完成', 'qwen')) as model:
            first = self.chat(ident, '你好', 'commit-success')
            repeated = self.chat(ident, '你好', 'commit-success')
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.headers['X-Inspection-Memory'], 'mysql-fallback')
        self.assertEqual(first.json(), repeated.json())
        model.assert_called_once()
        self.assertEqual(self.detail(ident).json()['messageCount'], 2)

    def test_known_failure_does_not_append_half_a_turn_and_has_cached_receipt(self):
        ident = self.create()
        failure = HTTPException(504, detail={'code': 'timeout', 'message': '超时'})
        with patch.object(api, 'run_agent', side_effect=failure) as model:
            first = self.chat(ident, '你好', 'failed')
            second = self.chat(ident, '你好', 'failed')
        self.assertEqual(first.status_code, 504)
        self.assertEqual(first.json(), second.json())
        model.assert_called_once()
        self.assertEqual(self.memory_store.client.llen(memory_keys(1, ident)['messages']), 0)
        self.assertEqual(self.detail(ident).json()['messages'], [])

    def test_connection_outage_is_explicit_sql_fallback_and_reconnect_is_retried(self):
        ident = self.create()
        with patch.object(self.memory_store.client, 'ping', side_effect=RedisConnectionError('secret-not-for-logs')):
            with self.assertLogs('app.services.inspection_agent.memory.manager', level='WARNING') as logs:
                result, _ = self.query(ident, '最近三天的普通裂缝告警', '{}', 'outage')
        self.assertNotIn('secret-not-for-logs', str(logs.output))
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['X-Inspection-Memory'], 'mysql-fallback')
        recovered, args = self.query(ident, '危险的呢', '{"days":3,"type":"DANGER"}')
        self.assertEqual(recovered.headers['X-Inspection-Memory'], 'redis')
        self.assertEqual(args['type'], 'DANGER')

    def test_strict_admission_returns_503_before_sql_reservation_or_model(self):
        self.memory_store.settings = replace(self.memory_store.settings, require_redis=True)
        ident = self.create()
        with patch.object(self.memory_store.client, 'ping', side_effect=RedisConnectionError()), patch.object(api, 'run_agent') as model:
            result = self.chat(ident, request_id='retry-when-available')
        self.assertEqual(result.status_code, 503)
        model.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(Turn).count(), 0)
        with patch.object(api, 'run_agent', return_value=('恢复', 'qwen')):
            self.assertEqual(self.chat(ident, request_id='retry-when-available').status_code, 200)

    def test_activity_refreshes_all_data_ttls_but_lock_uses_short_lease(self):
        ident = self.create()
        self.seed(ident, ['你好'])
        keys = memory_keys(1, ident)
        client = self.memory_store.client
        for name, key in keys.items():
            if name != 'lock':
                self.assertGreater(client.ttl(key), 86390)
                client.expire(key, 5)
        with patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat(ident, '你好', 'seed-0').status_code, 200)
            model.assert_not_called()
        for name, key in keys.items():
            if name != 'lock':
                self.assertGreater(client.ttl(key), 86390)
        with self.memory_store.lock(keys):
            self.assertGreater(client.pttl(keys['lock']), 110000)
            self.assertLessEqual(client.pttl(keys['lock']), 120000)
        self.assertFalse(client.exists(keys['lock']))

    def test_heartbeat_renews_and_old_owner_cannot_release_or_renew_new_owner(self):
        self.memory_store.settings = replace(self.memory_store.settings, lock_seconds=0.3, renew_seconds=0.05)
        keys = memory_keys(1, 'lease-unit')
        with self.memory_store.lock(keys) as lease:
            time.sleep(0.45)  # Longer than the original lease; heartbeat must renew.
            self.assertEqual(self.memory_store.client.get(keys['lock']), lease.token)
            self.memory_store.client.set(keys['lock'], 'new-owner', px=5000)
            self.assertFalse(lease.renew())
        self.assertEqual(self.memory_store.client.get(keys['lock']), 'new-owner')
        self.memory_store.clear(keys)
        self.memory_store.client.delete(keys['lock'])

    def test_expired_redis_lock_never_bypasses_durable_processing_reservation(self):
        ident, entered, finish = self.create(), threading.Event(), threading.Event()
        keys = memory_keys(1, ident)
        def model(*_, **__):
            entered.set()
            if not finish.wait(5):
                raise RuntimeError('worker not released')
            return '唯一回答', 'qwen'
        with ThreadPoolExecutor(max_workers=1) as executor, patch.object(api, 'run_agent', side_effect=model) as model_call:
            future = executor.submit(self.chat, ident, '问题', 'original')
            try:
                self.assertTrue(entered.wait(3))
                self.memory_store.client.delete(keys['lock'])
                # A different worker obtains a fresh Redis lock but SQL says busy.
                self.assertEqual(self.chat(ident, '另一个问题', 'new').status_code, 409)
                self.assertEqual(self.chat(ident, '问题', 'original').json()['detail']['code'], 'request_processing')
            finally:
                finish.set()
            result = future.result(timeout=5)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.headers['X-Inspection-Memory'], 'mysql-fallback')
        model_call.assert_called_once()
        self.assertEqual(self.detail(ident).json()['messageCount'], 2)
        with patch.object(api, 'run_agent', return_value=('下一轮', 'qwen')):
            self.assertEqual(self.chat(ident).status_code, 200)
        self.assertEqual(self.memory_store.client.get(keys['version']), '4')

    def test_lost_lease_cancels_request_and_persists_only_failed_sql_turn(self):
        ident = self.create()

        def lose_lease(*_args, **kwargs):
            cancel = kwargs.get('cancel_event')
            self.assertIsNotNone(cancel)
            cancel.set()
            return '不应提交的回答', 'mock-qwen'

        with patch.object(api, 'run_agent', side_effect=lose_lease):
            result = self.chat(ident, '长任务', 'lease-lost')
        self.assertEqual(result.status_code, 502, result.text)
        self.assertEqual(result.json()['detail']['code'], 'orchestration_cancelled')
        with self.sessions() as db:
            conversation = db.query(Conversation).filter_by(id=ident).one()
            turn = db.query(Turn).filter_by(conversation_id=ident).one()
            self.assertIsNone(conversation.active_request_id)
            self.assertEqual(conversation.message_count, 0)
            self.assertEqual(turn.status, 'failed')
            self.assertEqual(db.query(Message).count(), 0)
        keys = memory_keys(1, ident)
        # Conversation creation publishes the empty SQL snapshot. Losing the
        # lease must not advance or replace it with the stale answer.
        self.assertEqual(self.memory_store.client.get(keys['version']), '0')
        self.assertIsNone(self.memory_store.client.hget(keys['receipts'], digest('lease-lost')))

    def test_stale_writer_cannot_replace_a_newer_snapshot(self):
        keys = memory_keys(1, 'version-unit')
        with self.memory_store.lock(keys) as lease:
            self.assertTrue(self.memory_store.publish(keys, lease, 4, [], None))
            self.assertFalse(self.memory_store.publish(keys, lease, 2, [], None))
        self.assertEqual(self.memory_store.client.get(keys['version']), '4')

    def test_corrupt_or_partial_snapshot_is_rebuilt_from_sql(self):
        ident = self.create()
        self.seed(ident, ['最近三天的普通裂缝告警'])
        keys = memory_keys(1, ident)
        for missing in ('state', 'messages', 'version'):
            self.memory_store.client.delete(keys[missing])
            self.query(ident, '危险的呢', '{"days":3,"type":"DANGER"}', 'restore-' + missing)
        self.memory_store.client.set(keys['state'], 'invalid-json')
        self.query(ident, '危险的呢', '{"days":3,"type":"DANGER"}', 'restore-corrupt')

    def test_malformed_python_parser_cache_is_rebuilt_instead_of_guessing(self):
        ident = self.create()
        self.seed(ident, ['最近三天的普通裂缝告警'])
        keys = memory_keys(1, ident)
        for index, time_range in enumerate(({'days': '7'}, {'days': 91}, {'start_time': 'invalid', 'end_time': 'invalid'})):
            state = json.loads(self.memory_store.client.get(keys['state']))
            state['parser']['time_range'] = time_range
            self.memory_store.client.set(keys['state'], encode(state))
            self.query(ident, '危险的呢', '{"days":3,"type":"DANGER"}', 'corrupt-parser-' + str(index))

    def test_foreign_users_and_admin_cannot_read_any_redis_memory(self):
        ident = self.create(user='b')
        with patch.object(self.memory_store, 'call') as cache, patch.object(api, 'run_agent') as model:
            for user in ('a', 'admin'):
                self.assertEqual(self.chat(ident, user=user).status_code, 404)
            cache.assert_not_called()
            model.assert_not_called()

    def test_delete_clears_memory_and_tombstone_prevents_even_stale_cache_revival(self):
        ident = self.create()
        self.seed(ident, ['最近三天的裂缝告警'])
        keys = memory_keys(1, ident)
        old_state = self.memory_store.client.get(keys['state'])
        result = self.client.delete(sql_tests.ROOT + '/conversations/' + ident, headers=self.headers['a'])
        self.assertEqual(result.status_code, 204)
        self.assertEqual(self.memory_store.client.exists(*keys.values()), 0)
        self.memory_store.client.set(keys['state'], old_state, ex=60)
        with patch.object(self.memory_store, 'call') as cache, patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat(ident, '危险的呢').status_code, 404)
            self.assertEqual(self.chat(ident, '最近三天的裂缝告警', 'seed-0').status_code, 404)
            cache.assert_not_called()
            model.assert_not_called()
        with self.sessions() as db:
            self.assertTrue(db.query(Conversation).one().is_deleted)
            self.assertEqual(db.query(Message).count(), 2)

    def test_delete_during_redis_outage_stays_deleted_after_redis_reconnects(self):
        ident = self.create()
        self.seed(ident, ['你好'])
        with patch.object(self.memory_store.client, 'ping', side_effect=RedisConnectionError()), \
                patch.object(self.memory_store, 'clear', side_effect=MemoryUnavailable()):
            response = self.client.delete(sql_tests.ROOT + '/conversations/' + ident, headers=self.headers['a'])
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers['X-Inspection-Memory'], 'mysql-fallback')
        with patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat(ident).status_code, 404)
            model.assert_not_called()

    def test_cleanup_retry_only_clears_deleted_conversations_without_modifying_sql(self):
        deleted, active = self.create(), self.create()
        self.seed(deleted, ['待删除'])
        self.seed(active, ['保留'])
        with self.sessions() as db:
            repo = ConversationRepository(db, 1)
            repo.delete(deleted)  # Simulate Redis being unavailable during delete.
            self.assertEqual(purge(db, self.memory_store), 1)
            self.assertTrue(self.memory_store.client.exists(memory_keys(1, deleted)['state']))
            self.assertEqual(purge(db, self.memory_store, apply=True), 1)
            self.assertEqual(db.query(Message).count(), 4)
        self.assertFalse(self.memory_store.client.exists(memory_keys(1, deleted)['state']))
        self.assertTrue(self.memory_store.client.exists(memory_keys(1, active)['state']))


if __name__ == '__main__':
    unittest.main()
