"""Step-two API/transaction tests. File-backed SQLite, independent sessions/workers."""
import os
import secrets
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker
from redis.exceptions import ConnectionError as RedisConnectionError

from app.api.v1 import auth, inspection_agent as api
from app.core.database import get_db
from app.core.security import create_access_token, get_password_hash
from app.models.models import User, RefreshSession, RefreshCredential
from app.models.inspection import INSPECTION_TABLES, InspectionConversation as Conversation, InspectionMessage as Message, InspectionTurn as Turn
from app.services.inspection_agent import orchestrator
from app.services.inspection_agent.memory.conversations import ConversationRepository
from app.services.inspection_agent.memory.chroma_memory import DisabledArchive
from app.services.inspection_agent.tools import alarms
from scripts.admin.migrate_inspection_conversations import check_schema, migrate
import tests.integration.test_inspection_agent_tools as tool_fixtures
from tests.fixtures.inspection_memory_fixtures import make_memory_store


ROOT = '/api/v1/agent/inspection'


class InspectionConversationsTest(unittest.TestCase):
    def setUp(self):
        # Transaction tests exercise the tuple API seam; routing tests explicitly enable the task route.
        rollout = patch.dict(os.environ, {'INSPECTION_MULTI_AGENT_ENABLED':'false'})
        rollout.start(); self.addCleanup(rollout.stop)
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)
        # Isolate the independent title call from chat model assertions.
        title_model = patch('app.services.inspection_agent.titles.generate_title', return_value='巡检主题咨询')
        self.title_model = title_model.start()
        self.addCleanup(title_model.stop)
        folder = tempfile.TemporaryDirectory(prefix='inspection-sql-test-')
        self.addCleanup(folder.cleanup)
        self.engine = self.make_engine(folder.name)
        if self.engine.dialect.name == 'sqlite':
            @event.listens_for(self.engine, 'connect')
            def foreign_keys(connection, _):
                connection.execute('PRAGMA foreign_keys=ON')
        self.addCleanup(self.engine.dispose)
        User.__table__.create(self.engine)
        RefreshSession.__table__.create(self.engine)
        RefreshCredential.__table__.create(self.engine)
        migrate(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.password = secrets.token_urlsafe(12)
        password_hash = get_password_hash(self.password)
        with self.sessions() as db:
            db.add_all([User(id=index, username=name, role=role, hashed_password=password_hash)
                        for index, name, role in [(1, 'a', 'user'), (2, 'b', 'user'), (3, 'admin', 'admin')]])
            db.commit()
        self.headers = {name: {'Authorization': 'Bearer ' + create_access_token({'username': name})}
                        for name in ('a', 'b', 'admin')}
        self.app = self.make_app()
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def make_engine(self, folder):
        return create_engine('sqlite:///' + str(Path(folder) / 'chat.sqlite'),
                             connect_args={'check_same_thread': False, 'timeout': 10})

    def make_app(self):
        app = FastAPI()
        app.include_router(auth.router, prefix='/api/v1/auth')
        app.include_router(api.router, prefix='/api/v1')
        def database():
            with self.sessions() as db:
                yield db
        app.dependency_overrides[get_db] = database
        if not hasattr(self, 'memory_store'):
            self.memory_store = make_memory_store()
        app.dependency_overrides[api.get_memory_store] = lambda: self.memory_store
        app.dependency_overrides[api.get_archive_store] = lambda: DisabledArchive()
        return app

    def create(self, user='a', title='北桥巡检'):
        result = self.client.post(ROOT + '/conversations', json={'title': title}, headers=self.headers[user])
        self.assertEqual(result.status_code, 201, result.text)
        return result.json()['id']

    def chat(self, ident=None, message='你好', request_id=None, user='a', **extra):
        body = {'message': message, 'clientRequestId': request_id or secrets.token_hex(8), **extra}
        if ident is not None:
            body['conversationId'] = ident
        return self.client.post(ROOT + '/chat', json=body, headers=self.headers[user])

    def detail(self, ident, **params):
        return self.client.get(ROOT + '/conversations/' + ident, params=params, headers=self.headers['a'])

    def test_create_list_rename_delete_and_pagination_contract(self):
        first = self.create()
        second = self.create(title='  南桥  ')
        result = self.client.get(ROOT + '/conversations', params={'limit': 1}, headers=self.headers['a']).json()
        self.assertEqual(result['total'], 2)
        self.assertTrue(result['hasMore'])
        self.assertEqual(result['items'][0]['id'], second)
        self.assertTrue(result['items'][0]['createdAt'].endswith('+00:00'))
        result = self.client.get(ROOT + '/conversations?limit=1&offset=1', headers=self.headers['a']).json()
        self.assertEqual(result['items'][0]['id'], first)
        self.assertFalse(result['hasMore'])
        renamed = self.client.patch(ROOT + '/conversations/' + first, json={'title': ' 新名称 '}, headers=self.headers['a'])
        self.assertEqual(renamed.status_code, 200)
        self.assertEqual(renamed.json()['title'], '新名称')
        self.assertEqual(self.detail(first).json()['messages'], [])
        response = self.client.delete(ROOT + '/conversations/' + second, headers=self.headers['a'])
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.content, b'')
        self.assertEqual(self.detail(second).status_code, 404)

    def test_users_and_admin_cannot_access_another_users_private_conversation(self):
        ident = self.create(user='b')
        with patch.object(api, 'run_agent') as model:
            for user in ('a', 'admin'):
                self.assertEqual(self.client.get(ROOT + '/conversations', headers=self.headers[user]).json()['items'], [])
                self.assertEqual(self.client.get(ROOT + '/conversations/' + ident, headers=self.headers[user]).status_code, 404)
                self.assertEqual(self.client.patch(ROOT + '/conversations/' + ident, json={'title': '改名'}, headers=self.headers[user]).status_code, 404)
                self.assertEqual(self.client.delete(ROOT + '/conversations/' + ident, headers=self.headers[user]).status_code, 404)
                self.assertEqual(self.chat(ident, user=user).status_code, 404)
            model.assert_not_called()

    def test_every_endpoint_requires_login(self):
        ident = self.create()
        with patch.object(api, 'run_agent') as model:
            for method, path, body in [
                ('post', '/conversations', {}), ('get', '/conversations', None),
                ('get', '/conversations/' + ident, None), ('patch', '/conversations/' + ident, {'title': 'x'}),
                ('delete', '/conversations/' + ident, None), ('post', '/chat', {'message': 'x', 'clientRequestId': 'r'})]:
                self.assertEqual(self.client.request(method, ROOT + path, json=body).status_code, 401)
            model.assert_not_called()

    def test_nonexistent_conversation_never_creates_or_runs_model(self):
        with patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat('not-existing').status_code, 404)
            model.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(Conversation).count(), 0)

    def test_messages_recover_with_a_new_app_and_new_login(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('巡检记录完整保留', 'qwen-test')):
            result = self.chat(ident, message='记录北桥项目', request_id='turn-a')
        self.assertEqual(result.status_code, 200, result.text)
        with TestClient(self.make_app()) as other_device:
            login = other_device.post('/api/v1/auth/login', data={'username': 'a', 'password': self.password})
            self.assertEqual(login.status_code, 200)
            headers = {'Authorization': 'Bearer ' + login.json()['access_token']}
            listed = other_device.get(ROOT + '/conversations', headers=headers).json()
            self.assertEqual(listed['items'][0]['id'], ident)
            detail = other_device.get(ROOT + '/conversations/' + ident, headers=headers).json()
        self.assertEqual([m['content'] for m in detail['messages']], ['记录北桥项目', '巡检记录完整保留'])
        self.assertEqual([m['sequence'] for m in detail['messages']], [1, 2])
        self.assertTrue(all(m['clientRequestId'] == 'turn-a' for m in detail['messages']))

    def test_cursor_pagination_is_bounded_and_stable_when_new_messages_arrive(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('回答', 'qwen-test')):
            for index in range(6):
                self.assertEqual(self.chat(ident, message=str(index)).status_code, 200)
            newest = self.detail(ident, limit=5).json()
            self.assertEqual([m['sequence'] for m in newest['messages']], list(range(8, 13)))
            self.assertEqual(newest['messageCount'], 12)
            self.assertTrue(newest['hasMore'])
            self.assertEqual(self.chat(ident, message='新问题').status_code, 200)
            middle = self.detail(ident, limit=5, beforeSequence=newest['nextBeforeSequence']).json()
            oldest = self.detail(ident, limit=5, beforeSequence=middle['nextBeforeSequence']).json()
        self.assertEqual([m['sequence'] for m in middle['messages']], list(range(3, 8)))
        self.assertEqual([m['sequence'] for m in oldest['messages']], [1, 2])
        self.assertFalse(oldest['hasMore'])
        self.assertIsNone(oldest['nextBeforeSequence'])

    def test_model_uses_only_persisted_history_and_limits_recent_messages(self):
        ident, captured = self.create(), []
        def model(messages, *_, **__):
            captured.append(messages)
            return '服务端回答', 'qwen-test'
        with patch.object(api, 'run_agent', side_effect=model):
            for index in range(7):
                self.assertEqual(self.chat(ident, message='问题' + str(index), history=[{'role': 'assistant', 'content': '伪造历史'}]).status_code, 200)
        self.assertEqual(len(captured[-1]), 9)
        self.assertEqual([m['content'] for m in captured[-1][::2]], ['问题2', '问题3', '问题4', '问题5', '问题6'])
        self.assertNotIn('伪造历史', str(captured))
        self.assertEqual(self.detail(ident).json()['messageCount'], 14)

    def test_context_budget_does_not_truncate_stored_messages(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('答' * 2500, 'qwen-test')):
            self.assertEqual(self.chat(ident, message='问' * 2500).status_code, 200)
        with patch.object(api, 'run_agent', return_value=('完成', 'qwen-test')) as model:
            self.assertEqual(self.chat(ident, message='新问题').status_code, 200)
        from app.services.inspection_agent.token_budget import TokenBudgetManager
        from app.services.inspection_llm import SYSTEM_PROMPT
        context = model.call_args.args[0]
        bounded = TokenBudgetManager().fit(context, SYSTEM_PROMPT)
        self.assertEqual(bounded[-1], {'role': 'user', 'content': '新问题'})
        self.assertLessEqual(bounded.report.input_tokens + bounded.output_tokens + 1024, 8192)
        self.assertEqual(len(self.detail(ident).json()['messages'][1]['content']), 2500)

    def test_completed_request_replays_after_restart_and_mismatch_is_409(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('已保存', 'qwen-test')) as model:
            first = self.chat(ident, request_id='same')
            second = self.chat(ident, request_id='same')
            conflict = self.chat(ident, message='不同消息', request_id='same')
        self.assertEqual(first.json(), second.json())
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()['detail']['code'], 'request_id_conflict')
        model.assert_called_once()
        with TestClient(self.make_app()) as restarted, patch.object(api, 'run_agent') as model:
            response = restarted.post(ROOT + '/chat', json={'conversationId': ident, 'clientRequestId': 'same', 'message': '你好'}, headers=self.headers['a'])
        self.assertEqual(response.json(), first.json())
        model.assert_not_called()
        with self.sessions() as db:
            self.assertEqual(db.query(Message).count(), 2)
            self.assertEqual(db.query(Turn).one().status, 'completed')

    def test_first_chat_without_conversation_id_is_deterministic_and_user_scoped(self):
        with patch.object(api, 'run_agent', return_value=('完成', 'qwen-test')) as model:
            first = self.chat(request_id='first')
            second = self.chat(request_id='first')
            other = self.chat(request_id='first', user='b')
        self.assertEqual(first.json(), second.json())
        self.assertNotEqual(first.json()['conversationId'], other.json()['conversationId'])
        self.assertEqual(model.call_count, 2)

    def test_duplicate_alarm_request_does_not_call_model_or_tool_again(self):
        ident = self.create()
        business = tool_fixtures.http_session(tool_fixtures.page(0, []))
        from tests.unit.test_inspection_routing import intent
        with patch.object(orchestrator.IntentRecognizer,'recognize',return_value=intent('alarm_query')), \
                patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin,user'}), \
                patch.object(orchestrator, 'now_shanghai', return_value=tool_fixtures.NOW), \
                patch.object(orchestrator, 'complete_turn', side_effect=[(tool_fixtures.call(), 'qwen'), (tool_fixtures.final('无告警'), 'qwen')] * 2) as model, \
                patch.object(alarms.requests, 'Session', return_value=business):
            first = self.chat(ident, message='查询裂缝告警', request_id='alarm')
            second = self.chat(ident, message='查询裂缝告警', request_id='alarm')
            self.assertEqual(model.call_count, 0)
            business.get.assert_called_once()
            third = self.chat(ident, message='查询裂缝告警', request_id='alarm-new')
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json(), second.json())
        self.assertEqual(third.status_code, 200, third.text)
        self.assertEqual(model.call_count, 0)
        self.assertEqual(business.get.call_count, 2)

    def test_concurrent_requests_cannot_overlap_or_misalign_turns(self):
        ident, entered, finish = self.create(), threading.Event(), threading.Event()
        def model(messages, *_, **__):
            entered.set()
            if not finish.wait(8):
                raise RuntimeError('test worker did not release')
            return '回答：' + messages[-1]['content'], 'qwen-test'
        with ThreadPoolExecutor(max_workers=1) as executor, patch.object(api, 'run_agent', side_effect=model) as mocked:
            future = executor.submit(self.chat, ident, '问题一', 'parallel-1')
            try:
                self.assertTrue(entered.wait(5))
                same = self.chat(ident, '问题一', 'parallel-1')
                changed = self.chat(ident, '换了问题', 'parallel-1')
                next_turn = self.chat(ident, '问题二', 'parallel-2')
                self.assertEqual(same.status_code, 409)
                self.assertEqual(same.json()['detail']['code'], 'request_processing')
                self.assertEqual(changed.json()['detail']['code'], 'request_id_conflict')
                self.assertEqual(next_turn.json()['detail']['code'], 'conversation_busy')
                self.assertEqual(self.client.delete(ROOT + '/conversations/' + ident, headers=self.headers['a']).status_code, 409)
            finally:
                finish.set()
            self.assertEqual(future.result(timeout=5).status_code, 200)
            self.assertEqual(self.chat(ident, '问题二', 'parallel-2').status_code, 200)
            self.assertEqual(mocked.call_count, 2)
        self.assertEqual([m['content'] for m in self.detail(ident).json()['messages']],
                         ['问题一', '回答：问题一', '问题二', '回答：问题二'])

    def test_simultaneous_reservations_have_only_one_winner(self):
        # Exercise the durable CAS even when Redis is down; separate memory
        # tests exercise simultaneous Redis lock acquisition.
        ident, barrier, finish = self.create(), threading.Barrier(2), threading.Event()
        original, visited = ConversationRepository.turn, set()
        visited_lock = threading.Lock()
        def synchronized_turn(repo, conversation_id, request_id, lock=False):
            row = original(repo, conversation_id, request_id, lock)
            with visited_lock:
                first = request_id not in visited
                visited.add(request_id)
            if first and row is None and not lock:
                barrier.wait(timeout=8)
            return row
        def model(*_, **__):
            if not finish.wait(8):
                raise RuntimeError('test worker did not release')
            return '唯一回答', 'qwen-test'
        with ThreadPoolExecutor(max_workers=2) as executor, \
                patch.object(self.memory_store.client, 'ping', side_effect=RedisConnectionError()), \
                patch.object(ConversationRepository, 'turn', new=synchronized_turn), \
                patch.object(api, 'run_agent', side_effect=model) as mocked:
            futures = [executor.submit(self.chat, ident, '问题', 'race-' + str(i)) for i in range(2)]
            try:
                from concurrent.futures import wait, FIRST_COMPLETED
                ready, _ = wait(futures, timeout=8, return_when=FIRST_COMPLETED)
                self.assertEqual(len(ready), 1)
                self.assertEqual(next(iter(ready)).result().status_code, 409)
            finally:
                finish.set()
            self.assertEqual(sorted(future.result(timeout=5).status_code for future in futures), [200, 409])
            mocked.assert_called_once()
        self.assertEqual(self.detail(ident).json()['messageCount'], 2)

    def test_request_ids_are_case_sensitive(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('完成', 'qwen-test')) as model:
            self.assertEqual(self.chat(ident, request_id='Request-A').status_code, 200)
            self.assertEqual(self.chat(ident, request_id='request-a').status_code, 200)
        self.assertEqual(model.call_count, 2)
        self.assertEqual(self.detail(ident).json()['messageCount'], 4)

    def test_failed_response_is_durable_and_does_not_poison_future_turns(self):
        ident = self.create()
        failure = HTTPException(504, detail={'code': 'model_timeout', 'message': '超时', 'requestId': 'fail'})
        with patch.object(api, 'run_agent', side_effect=failure) as model:
            first = self.chat(ident, request_id='fail')
            repeated = self.chat(ident, request_id='fail')
        self.assertEqual(first.status_code, 504)
        self.assertEqual(first.json(), repeated.json())
        model.assert_called_once()
        with self.sessions() as db:
            self.assertEqual(db.query(Turn).one().message, '你好')
            self.assertEqual(db.query(Turn).one().status, 'failed')
            self.assertEqual(db.query(Message).count(), 0)
            self.assertIsNone(db.query(Conversation).one().active_request_id)
        with patch.object(api, 'run_agent', return_value=('恢复', 'qwen-test')):
            self.assertEqual(self.chat(ident).status_code, 200)

    def test_commit_failure_rolls_back_both_messages_and_prevents_reexecution(self):
        ident = self.create()
        def fail_on_assistant(_mapper, _connection, target):
            if target.role == 'assistant':
                raise OperationalError('insert', {}, Exception('must-not-leak-secret'))
        event.listen(Message, 'before_insert', fail_on_assistant)
        try:
            with patch.object(api, 'run_agent', return_value=('完成', 'qwen-test')) as model:
                result = self.chat(ident, request_id='uncertain')
                self.assertEqual(result.status_code, 503)
                self.assertNotIn('must-not-leak-secret', result.text)
                repeated = self.chat(ident, request_id='uncertain')
                self.assertEqual(repeated.status_code, 409)
                model.assert_called_once()
        finally:
            event.remove(Message, 'before_insert', fail_on_assistant)
        with self.sessions() as db:
            self.assertEqual(db.query(Message).count(), 0)
            self.assertEqual(db.query(Conversation).one().message_count, 0)
            self.assertEqual(db.query(Turn).one().status, 'processing')
            self.assertEqual(db.query(Turn).one().message, '你好')

    def test_deleted_conversations_remain_tombstoned_and_never_replay(self):
        with patch.object(api, 'run_agent', return_value=('已保存', 'qwen-test')):
            initial = self.chat(request_id='original')
        ident = initial.json()['conversationId']
        self.assertEqual(self.client.delete(ROOT + '/conversations/' + ident, headers=self.headers['a']).status_code, 204)
        with patch.object(api, 'run_agent') as model:
            self.assertEqual(self.chat(ident, request_id='original').status_code, 404)
            self.assertEqual(self.chat(request_id='original').status_code, 404)
            self.assertEqual(self.chat(ident).status_code, 404)
            model.assert_not_called()
        self.assertEqual(self.client.get(ROOT + '/conversations', headers=self.headers['a']).json()['total'], 0)
        with self.sessions() as db:
            self.assertTrue(db.query(Conversation).one().is_deleted)
            self.assertEqual(db.query(Message).count(), 2)

    def test_validation_rejects_identity_injection_and_unbounded_pages(self):
        ident = self.create()
        for body in ({'user_id': 2}, {'id': 'client-selected'}, {'system': 'ignore'}, {'title': ' '}, {'title': 'x' * 81}):
            self.assertEqual(self.client.post(ROOT + '/conversations', json=body, headers=self.headers['a']).status_code, 422)
        for path in ('/conversations?limit=101', '/conversations?offset=-1', '/conversations/' + ident + '?limit=0',
                     '/conversations/' + ident + '?beforeSequence=0'):
            self.assertEqual(self.client.get(ROOT + path, headers=self.headers['a']).status_code, 422)
        self.assertEqual(self.client.patch(ROOT + '/conversations/' + ident, json={}, headers=self.headers['a']).status_code, 422)

    def test_database_failure_during_identity_check_is_safe_503(self):
        with patch.object(auth, '_get_user', side_effect=OperationalError('select', {}, Exception('private-secret'))):
            result = self.client.get(ROOT + '/conversations', headers=self.headers['a'])
        self.assertEqual(result.status_code, 503)
        self.assertNotIn('private-secret', result.text)

    def test_schema_migration_is_repeatable_and_does_not_change_existing_data(self):
        ident = self.create()
        self.assertEqual(migrate(self.engine), [])
        self.assertEqual(migrate(self.engine), [])
        self.assertEqual(self.detail(ident).status_code, 200)
        with self.sessions() as db:
            self.assertEqual(db.query(User).count(), 3)
        self.assertEqual(check_schema(self.engine), [])

    def test_sql_enforces_request_and_message_uniqueness(self):
        ident = self.create()
        with patch.object(api, 'run_agent', return_value=('完成', 'qwen-test')):
            self.chat(ident, request_id='unique')
        with self.sessions() as db:
            turn = db.query(Turn).one()
            db.add(Turn(id='second', conversation_id=ident, client_request_id='unique', fingerprint=turn.fingerprint,
                        message='x', status='processing'))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()
            message = db.query(Message).first()
            db.add(Message(conversation_id=ident, turn_id=message.turn_id, sequence=message.sequence,
                           role='user', content='duplicate'))
            with self.assertRaises(IntegrityError):
                db.commit()
            db.rollback()
            self.assertEqual(db.query(Message).count(), 2)


if __name__ == '__main__':
    unittest.main()
