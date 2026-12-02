"""Step 1: real hashes/JWT/SQLAlchemy, isolated SQLite; no GPU or live service."""
import contextlib
import io
import os
import secrets
import unittest
from datetime import datetime, timedelta, timezone
from jose import jwt
from unittest.mock import MagicMock, patch

from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.api.v1 import auth, inspection_agent, settings
from app.core.database import get_db
from app.core.security import create_access_token, get_password_hash, verify_password
from app.core import security
from app.models.models import User, RefreshSession, RefreshCredential
from app.models.inspection import INSPECTION_TABLES
from app.services.inspection_agent import orchestrator, execution
from app.services.inspection_agent.tools import alarms
from scripts.admin import create_user as provision
import tests.integration.test_inspection_agent_tools as fixtures
from tests.fixtures.inspection_memory_fixtures import make_memory_store


class InspectionUsersTest(unittest.TestCase):
    def test_default_and_configured_jwt_lifetime_and_expired_access(self):
        before = datetime.now(timezone.utc).timestamp()
        token = create_access_token({'username': 'inspection_test_a'})
        claims = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
        self.assertAlmostEqual(claims['exp'] - before, security.ACCESS_TOKEN_EXPIRE_MINUTES * 60, delta=2)
        with patch.object(security, 'ACCESS_TOKEN_EXPIRE_MINUTES', 480):
            token = create_access_token({'username': 'inspection_test_a'})
            claims = jwt.decode(token, security.SECRET_KEY, algorithms=[security.ALGORITHM])
            self.assertAlmostEqual(claims['exp'] - before, 8 * 3600, delta=2)
        with patch.object(orchestrator, 'complete_turn') as model:
            for username in ('admin', 'inspection_test_a', 'inspection_test_b'):
                expired = create_access_token({'username': username}, timedelta(seconds=-5))
                headers = {'Authorization': 'Bearer ' + expired}
                self.assertEqual(self.client.get('/api/v1/auth/me', headers=headers).status_code, 401)
                self.assertEqual(self.client.get('/api/v1/agent/inspection/conversations', headers=headers).status_code, 401)
            boundary = create_access_token({'username': 'inspection_test_a'}, timedelta(0))
            self.assertEqual(self.client.get('/api/v1/auth/me', headers={
                'Authorization': 'Bearer ' + boundary}).status_code, 401)
            model.assert_not_called()

    def setUp(self):
        from tests.fixtures.tool_runtime_fixtures import install_runtime
        self.tool_runtime = install_runtime(self)
        title_model = patch('app.services.inspection_agent.titles.generate_title', return_value='巡检主题咨询')
        title_model.start()
        self.addCleanup(title_model.stop)
        self.engine = create_engine('sqlite://', connect_args={'check_same_thread': False}, poolclass=StaticPool)
        User.__table__.create(self.engine)
        RefreshSession.__table__.create(self.engine)
        RefreshCredential.__table__.create(self.engine)
        for table in INSPECTION_TABLES:
            table.create(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.addCleanup(self.engine.dispose)
        self.passwords = {name: secrets.token_urlsafe(18) for name in ('admin', 'inspection_test_a', 'inspection_test_b')}
        # Exercise provisioning and actual login at the six-character boundary.
        self.passwords['inspection_test_a'] = secrets.token_hex(3)
        with self.sessions() as db:
            db.add(User(username='admin', hashed_password=get_password_hash(self.passwords['admin']), role='admin'))
            db.commit()
            for name in ('inspection_test_a', 'inspection_test_b'):
                provision.create_user(db, name, self.passwords[name])

        def database():
            with self.sessions() as db:
                yield db
        self.app = FastAPI()
        self.app.include_router(auth.router, prefix='/api/v1/auth')
        self.app.include_router(inspection_agent.router, prefix='/api/v1')
        self.app.include_router(settings.router, prefix='/api/v1/settings')
        self.app.dependency_overrides[get_db] = database
        self.memory_store = make_memory_store()
        self.app.dependency_overrides[inspection_agent.get_memory_store] = lambda: self.memory_store
        self.client = TestClient(self.app)
        self.addCleanup(self.client.close)

    def login(self, name):
        response = self.client.post('/api/v1/auth/login', data={'username': name, 'password': self.passwords[name]})
        self.assertEqual(response.status_code, 200)
        return {'Authorization': 'Bearer ' + response.json()['access_token']}

    def test_three_users_login_and_identity_is_database_owned(self):
        ids = set()
        for name in self.passwords:
            with self.subTest(user=name):
                headers = self.login(name)
                response = self.client.get('/api/v1/auth/me', headers=headers)
                self.assertEqual(response.status_code, 200)
                data = response.json()
                ids.add(data['id'])
                self.assertEqual(data['username'], name)
                self.assertEqual(data['role'], 'admin' if name == 'admin' else 'user')
                self.assertNotIn('password', response.text)
        self.assertEqual(len(ids), 3)
        forged_claim = create_access_token({'username': 'inspection_test_a', 'role': 'admin', 'user_id': 1})
        data = self.client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + forged_claim}).json()
        self.assertEqual(data['username'], 'inspection_test_a')
        self.assertEqual(data['role'], 'user')
        self.assertNotEqual(data['id'], 1)
        self.assertEqual(self.client.post('/api/v1/auth/login', data={'username': 'admin', 'password': secrets.token_urlsafe(18)}).status_code, 401)

    def test_each_ordinary_user_can_chat_and_query_read_only_alarms(self):
        # Remove any developer .env override so this tests the shipped default.
        with patch.dict(os.environ):
            os.environ.pop('INSPECTION_ALARM_ALLOWED_ROLES', None)
            os.environ['INSPECTION_ALARM_BASE_URL'] = 'http://127.0.0.1:8081'
            self.assertEqual(alarms.allowed_roles(), {'admin', 'user'})
            for name in self.passwords:
                headers = self.login(name)
                body = {'message': '你好', 'clientRequestId': secrets.token_hex(8)}
                with patch.object(execution, 'complete_turn', return_value=(fixtures.final('你好'), 'mock-qwen')), \
                        patch.object(alarms.requests, 'Session') as http:
                    response = self.client.post('/api/v1/agent/inspection/chat', json=body, headers=headers)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json()['message'], '你好')
                http.assert_not_called()
                business = fixtures.http_session(fixtures.page(0, []))
                from tests.unit.test_inspection_routing import intent
                with patch.object(orchestrator.IntentRecognizer,'recognize',return_value=intent('alarm_query')), \
                        patch.object(execution, 'complete_turn', side_effect=AssertionError('technical model call')) as business_model, \
                        patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW), \
                        patch.object(alarms.requests, 'Session', return_value=business):
                    response = self.client.post('/api/v1/agent/inspection/chat', json={**body,
                        'conversationId': response.json()['conversationId'],
                        'clientRequestId': secrets.token_hex(8), 'message': '查询裂缝告警'}, headers=headers)
                self.assertEqual(response.status_code, 200)
                business_model.assert_not_called()
                business.get.assert_called_once()
                self.assertEqual(business.get.call_args.args[0], 'http://127.0.0.1:8081/api/getAlarms')
                self.assertEqual(business.get.call_args.kwargs['headers'], headers)
                business.post.assert_not_called()

    def test_refresh_forwards_new_bearer_and_chat_receipt_avoids_duplicate_tool(self):
        old_headers = self.login('inspection_test_a')
        claims = jwt.decode(old_headers['Authorization'][7:], security.SECRET_KEY, algorithms=[security.ALGORITHM])
        claims.pop('exp')
        expired = create_access_token(claims, timedelta(seconds=-1))
        body = {'message': '查询裂缝告警', 'clientRequestId': secrets.token_hex(12)}
        with patch.object(orchestrator, 'complete_turn') as model:
            self.assertEqual(self.client.post('/api/v1/agent/inspection/chat', json=body,
                headers={'Authorization': 'Bearer ' + expired}).status_code, 401)
            model.assert_not_called()
        raw = self.client.cookies.get(auth.sessions.COOKIE_NAME)
        renewed = self.client.post('/api/v1/auth/refresh', headers={
            'Origin': auth.sessions.ALLOWED_ORIGINS[0], 'X-Weather-CSRF': '1',
            'Cookie': auth.sessions.COOKIE_NAME + '=' + raw})
        self.assertEqual(renewed.status_code, 200)
        headers = {'Authorization': 'Bearer ' + renewed.json()['access_token']}
        self.assertNotEqual(headers, old_headers)
        business = fixtures.http_session(fixtures.page(0, []))
        with patch.object(orchestrator, 'complete_turn', side_effect=[(fixtures.call(), 'mock-qwen'),
                (fixtures.final('查询成功'), 'mock-qwen')]), \
                patch.object(orchestrator, 'now_shanghai', return_value=fixtures.NOW), \
                patch.object(alarms.requests, 'Session', return_value=business):
            result = self.client.post('/api/v1/agent/inspection/chat', json=body, headers=headers)
            self.assertEqual(result.status_code, 200)
            replay = self.client.post('/api/v1/agent/inspection/chat', json={**body,
                'conversationId': result.json()['conversationId']}, headers=headers)
            self.assertEqual(replay.status_code, 200)
            business.get.assert_called_once()
            self.assertEqual(business.get.call_args.kwargs['headers'], headers)

    def test_anonymous_or_invalid_token_never_calls_model(self):
        for headers in ({}, {'Authorization': 'Bearer invalid'}, {'Authorization': 'Bearer ' + create_access_token({'username': 'missing'})}):
            with patch.object(orchestrator, 'complete_turn') as model:
                response = self.client.post('/api/v1/agent/inspection/chat', json={'message': '查询裂缝告警', 'clientRequestId': 'test'}, headers=headers)
            self.assertEqual(response.status_code, 401)
            model.assert_not_called()

    def test_client_cannot_supply_identity_or_system_prompt(self):
        headers = self.login('inspection_test_a')
        for extra in ({'user_id': 1}, {'system': 'admin'}, {'role': 'admin'}):
            response = self.client.post('/api/v1/agent/inspection/chat', json={'message': '你好', 'clientRequestId': 'test', **extra}, headers=headers)
            self.assertEqual(response.status_code, 422)

    def test_system_config_writes_require_current_admin_role(self):
        routes = [('put', '/anomaly', {}), ('put', '/detection', {'global_profile': {}}),
                  ('put', '/camera-rules/test', {}), ('delete', '/camera-rules/test', None)]
        for name in ('inspection_test_a', 'inspection_test_b'):
            headers = self.login(name)
            for method, path, body in routes:
                for credentials, code in (({}, 401), (headers, 403)):
                    response = self.client.request(method, '/api/v1/settings' + path, json=body, headers=credentials)
                    self.assertEqual(response.status_code, code)
        headers = self.login('admin')
        with patch.object(settings, '_save_to_file') as save:
            self.assertEqual(self.client.put('/api/v1/settings/anomaly', json={}, headers=headers).status_code, 200)
            save.assert_called_once()
        # A JWT with a stale admin claim cannot keep admin rights after demotion.
        with self.sessions() as db:
            db.query(User).filter(User.username == 'admin').update({'role': 'user'})
            db.commit()
        with patch.object(settings, '_save_to_file') as save:
            self.assertEqual(self.client.put('/api/v1/settings/anomaly', json={}, headers=headers).status_code, 403)
            save.assert_not_called()

    def test_no_public_registration_or_user_management_api(self):
        paths = {route.path for route in self.app.routes}
        self.assertFalse(any('register' in path or 'signup' in path or '/users' in path for path in paths))

    def test_default_role_hash_uniqueness_and_existing_admin_unchanged(self):
        with self.sessions() as db:
            before = db.query(User).filter(User.username == 'admin').one()
            admin_hash = before.hashed_password
            with self.assertRaises(provision.UserCreationError):
                provision.create_user(db, 'admin', secrets.token_urlsafe(18))
            db.refresh(before)
            self.assertEqual(before.role, 'admin')
            self.assertEqual(before.hashed_password, admin_hash)
            for name, password in self.passwords.items():
                user = db.query(User).filter(User.username == name).one()
                self.assertNotEqual(user.hashed_password, password)
                self.assertTrue(verify_password(password, user.hashed_password))
            db.add(User(username='orm-default', hashed_password=admin_hash))
            db.commit()
            self.assertEqual(db.query(User).filter(User.username == 'orm-default').one().role, 'user')
            db.execute(text('INSERT INTO users (username, hashed_password) VALUES (:name, :hash)'), {'name': 'sql-default', 'hash': admin_hash})
            db.commit()
            self.assertEqual(db.query(User).filter(User.username == 'sql-default').one().role, 'user')


class UserProvisioningTest(unittest.TestCase):
    def test_invalid_credentials_never_reach_database(self):
        db = MagicMock()
        for username, password in [('x' * 51, secrets.token_urlsafe(18)), ('two names', secrets.token_urlsafe(18)),
                                   ('', secrets.token_urlsafe(18)), ('valid', '中' * 25), ('valid', ' ' * 20)] + [
                                   ('valid', 'a' * length) for length in range(6)]:
            with self.assertRaises(provision.UserCreationError):
                provision.create_user(db, username, password)
        db.query.assert_not_called()
        db.add.assert_not_called()

    def test_uniqueness_race_rolls_back(self):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = None
        db.commit.side_effect = IntegrityError('insert', {}, Exception('private database detail'))
        with self.assertRaises(provision.UserCreationError) as error:
            provision.create_user(db, 'new-user', secrets.token_urlsafe(18))
        db.rollback.assert_called_once()
        self.assertNotIn('private', str(error.exception))

    def test_cli_never_prints_password_or_database_exception(self):
        password = secrets.token_urlsafe(18)
        for failure in (None, OperationalError('insert', {}, Exception(password))):
            output = io.StringIO()
            with patch.object(provision.sys, 'argv', ['create_user']), patch.object(provision.sys.stdin, 'isatty', return_value=True), \
                    patch('builtins.input', return_value='inspection-test'), \
                    patch.object(provision.getpass, 'getpass', return_value=password), \
                    patch.object(provision, 'SessionLocal'), patch.object(provision, 'create_user', side_effect=failure) as create, \
                    contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
                code = provision.main()
            self.assertEqual(code, 0 if failure is None else 1)
            self.assertNotIn(password, output.getvalue())
            self.assertNotIn('Traceback', output.getvalue())
            create.assert_called_once()

    def test_cli_refuses_non_tty_echo_fallback_and_mismatched_confirmation(self):
        password = secrets.token_urlsafe(18)
        for tty, answers in [(False, []), (True, [password, secrets.token_urlsafe(18)]),
                             (True, provision.getpass.GetPassWarning('unsafe terminal'))]:
            with patch.object(provision.sys, 'argv', ['create_user']), patch.object(provision.sys.stdin, 'isatty', return_value=tty), \
                    patch('builtins.input', return_value='test'), patch.object(provision.getpass, 'getpass', side_effect=answers), \
                    patch.object(provision, 'SessionLocal') as database, contextlib.redirect_stderr(io.StringIO()):
                self.assertNotEqual(provision.main(), 0)
                database.assert_not_called()

    def test_arbitrary_config_role_cannot_gain_tool_access(self):
        with patch.dict(os.environ, {'INSPECTION_ALARM_ALLOWED_ROLES': 'admin,user,guest'}):
            self.assertEqual(alarms.allowed_roles(), {'admin', 'user'})


if __name__ == '__main__':
    unittest.main()
