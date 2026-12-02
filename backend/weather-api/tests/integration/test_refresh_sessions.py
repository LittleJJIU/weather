"""Real JWT/cookie/database lifecycle with controllable clock; no LLM required."""
import secrets
import tempfile
import unittest
from datetime import timedelta
from unittest.mock import patch
from concurrent.futures import ThreadPoolExecutor
from fastapi import FastAPI
from fastapi.testclient import TestClient
from jose import jwt
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.api.v1 import auth
from app.core import refresh_sessions as sessions
from app.core.database import get_db
from app.core.security import get_password_hash, create_access_token, SECRET_KEY, ALGORITHM
from app.models.models import User, RefreshSession, RefreshCredential
from scripts.admin.migrate_refresh_sessions import migrate

ORIGIN = sessions.ALLOWED_ORIGINS[0]
HEADERS = {'Origin': ORIGIN, 'X-Weather-CSRF': '1'}


class RefreshSessionsTest(unittest.TestCase):
    def make_engine(self, folder):
        return create_engine('sqlite:///' + folder + '/auth.sqlite', connect_args={'check_same_thread': False})

    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.engine = self.make_engine(folder.name); self.addCleanup(self.engine.dispose)
        User.__table__.create(self.engine); migrate(self.engine); migrate(self.engine)
        self.db = sessionmaker(bind=self.engine)
        self.password = secrets.token_hex(16)
        with self.db() as db:
            db.add(User(username='a', hashed_password=get_password_hash(self.password), role='user')); db.commit()
        app = FastAPI(); app.include_router(auth.router, prefix='/api/v1/auth')
        def database():
            with self.db() as db: yield db
        app.dependency_overrides[get_db] = database
        self.app = app
        self.client = TestClient(app, base_url='https://testserver', headers=HEADERS)
        self.addCleanup(self.client.close)

    def login(self):
        response = self.client.post('/api/v1/auth/login', data={'username': 'a', 'password': self.password})
        self.assertEqual(response.status_code, 200)
        return response.json()['access_token']

    def test_expired_access_refresh_identity_and_cookie_security(self):
        self.login(); raw = self.client.cookies.get(sessions.COOKIE_NAME)
        expired = create_access_token({'username': 'a'}, timedelta(seconds=-1))
        self.assertEqual(self.client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + expired}).status_code, 401)
        result = self.client.post('/api/v1/auth/refresh'); self.assertEqual(result.status_code, 200)
        for flag in ('Secure', 'HttpOnly', 'SameSite=strict', 'Max-Age=', 'Path=/api/v1/auth'):
            self.assertIn(flag, result.headers['set-cookie'])
        self.assertNotIn('refresh_token', result.text)
        self.assertNotEqual(raw, self.client.cookies.get(sessions.COOKIE_NAME))
        with self.db() as db:
            hashes = [r.token_hash for r in db.query(RefreshCredential)]
            self.assertIn(sessions.digest(raw), hashes); self.assertNotIn(raw, hashes)
        token = result.json()['access_token']
        self.assertEqual(self.client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + token}).json()['username'], 'a')

    def test_persistent_cookie_recovers_after_browser_restart(self):
        self.login()
        with TestClient(self.app, base_url='https://testserver', headers=HEADERS) as reopened:
            reopened.cookies.update(self.client.cookies)
            self.assertEqual(reopened.post('/api/v1/auth/refresh').status_code, 200)

    def test_logout_revokes_session_access_and_deletes_cookie(self):
        token = self.login(); raw = self.client.cookies.get(sessions.COOKIE_NAME)
        result = self.client.post('/api/v1/auth/logout')
        self.assertEqual(result.status_code, 200); self.assertIn('Max-Age=0', result.headers['set-cookie'])
        self.assertEqual(self.client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + token}).status_code, 401)
        self.client.cookies.set(sessions.COOKIE_NAME, raw)
        self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 401)

    def test_idle_and_absolute_expiration_with_clock(self):
        for limit in ('idle', 'absolute'):
            self.login()
            with self.db() as db:
                session = db.query(RefreshSession).filter_by(revoked_at=None).one()
                deadline = session.expires_at if limit == 'idle' else session.absolute_expires_at
            with patch.object(sessions, 'now', return_value=deadline):
                self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 401)
        self.login()
        with self.db() as db:
            row = db.query(RefreshSession).filter_by(revoked_at=None).one(); absolute = row.absolute_expires_at
        for day in range(1, sessions.MAX_DAYS, max(1, sessions.IDLE_DAYS - 1)):
            with patch.object(sessions, 'now', return_value=absolute - timedelta(days=sessions.MAX_DAYS-day)):
                self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 200)
        with self.db() as db:
            self.assertLessEqual(db.query(RefreshSession).filter_by(revoked_at=None).one().expires_at, absolute)

    def test_rotation_grace_and_replay_revokes_family(self):
        self.login(); raw = self.client.cookies.get(sessions.COOKIE_NAME)
        self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 200)
        current = self.client.cookies.get(sessions.COOKIE_NAME)
        def replay():
            return self.client.post('/api/v1/auth/refresh', headers={**HEADERS, 'Cookie': sessions.COOKIE_NAME + '=' + raw})
        race = replay(); self.assertEqual(race.status_code, 409); self.assertNotIn('set-cookie', race.headers)
        with patch.object(sessions, 'now', return_value=sessions.now() + timedelta(seconds=sessions.GRACE_SECONDS + 1)):
            self.assertEqual(replay().status_code, 401)
        self.assertEqual(self.client.cookies.get(sessions.COOKIE_NAME), current)
        self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 401)

    def test_disabled_deleted_and_revoked_session_fail(self):
        for mode in ('disabled', 'deleted', 'revoked'):
            self.login()
            with self.db() as db:
                user = db.query(User).one()
                if mode == 'disabled': user.is_active = False
                elif mode == 'deleted': db.delete(user)
                else: db.query(RefreshSession).filter_by(revoked_at=None).update({'revoked_at': sessions.now()})
                db.commit()
            self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 401)
            with self.db() as db:
                if mode == 'deleted': db.add(User(username='a', hashed_password=get_password_hash(self.password)))
                else: db.query(User).update({'is_active': True})
                db.commit()

    def test_csrf_origin_and_credentials_are_required(self):
        self.login()
        for headers in ({'Origin': 'https://evil.example', 'X-Weather-CSRF': '1'}, {'Origin': ORIGIN},
                        {'X-Weather-CSRF': '1'}, {**HEADERS, 'Sec-Fetch-Site': 'cross-site'},
                        {'Origin': 'null', 'X-Weather-CSRF': '1'}):
            with TestClient(self.app, base_url='https://testserver', headers=headers) as attacker:
                attacker.cookies.update(self.client.cookies)
                for route in ('refresh', 'logout'):
                    self.assertEqual(attacker.post('/api/v1/auth/' + route).status_code, 403)
        self.assertEqual(self.client.post('/api/v1/auth/login', data={'username': 'a', 'password': self.password},
                                         headers={'Origin': 'https://evil.example'}).status_code, 403)

    def test_role_is_loaded_from_database_and_password_change_revokes(self):
        token = self.login()
        with self.db() as db:
            db.query(User).update({'role': 'admin'}); db.commit()
        renewed = self.client.post('/api/v1/auth/refresh').json()['access_token']
        self.assertEqual(jwt.decode(renewed, SECRET_KEY, algorithms=[ALGORITHM])['role'], 'admin')
        self.assertEqual(self.client.put('/api/v1/auth/password', headers={'Authorization': 'Bearer ' + token},
            json={'old_password': self.password, 'new_password': secrets.token_hex(16)}).status_code, 200)
        self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 401)

    def test_redis_unavailable_has_no_auth_dependency(self):
        self.login()
        with patch('app.core.database.redis_client') as redis:
            redis.get.side_effect = RuntimeError('Redis unavailable')
            self.assertEqual(self.client.post('/api/v1/auth/refresh').status_code, 200)
            redis.get.assert_not_called()

    def test_long_running_business_bearer_renews_only_active_session(self):
        token = self.login()
        claims = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM]); claims.pop('exp')
        expired = create_access_token(claims, timedelta(seconds=-1))
        raw = self.client.cookies.get(sessions.COOKIE_NAME)
        from types import SimpleNamespace
        from app.services.inspection_agent.tools import alarms
        import tests.integration.test_inspection_agent_tools as fixtures
        business = fixtures.http_session(fixtures.page(0, []))
        with patch('app.core.database.SessionLocal', self.db), patch.object(alarms.requests, 'Session', return_value=business):
            renewed = sessions.business_access_token(expired)
            current = jwt.decode(renewed, SECRET_KEY, algorithms=[ALGORITHM])
            self.assertEqual(current['sid'], claims['sid'])
            self.assertEqual(current['username'], 'a')
            self.assertEqual(self.client.get('/api/v1/auth/me', headers={'Authorization': 'Bearer ' + renewed}).status_code, 200)
            alarms.get_recent_alarms(SimpleNamespace(user=SimpleNamespace(role='user'), token=expired),
                {'start_time': '2026-11-01 00:00:00', 'end_time': '2026-11-04 23:59:59', 'limit': 5})
            business.get.assert_called_once()
            forwarded = business.get.call_args.kwargs['headers']['Authorization'][7:]
            self.assertEqual(jwt.decode(forwarded, SECRET_KEY, algorithms=[ALGORITHM])['sid'], claims['sid'])
            self.assertEqual(self.client.cookies.get(sessions.COOKIE_NAME), raw)
            self.client.post('/api/v1/auth/logout')
            with self.assertRaises(auth.HTTPException): sessions.business_access_token(expired)
        # No unsigned or legacy credential can invoke the internal renewal path.
        self.assertEqual(sessions.business_access_token('invalid'), 'invalid')

    def test_parallel_rotation_on_mysql(self):
        if self.engine.dialect.name != 'mysql': self.skipTest('SELECT FOR UPDATE requires real MySQL')
        self.login(); raw = self.client.cookies.get(sessions.COOKIE_NAME)
        def attempt(_):
            with TestClient(self.app, base_url='https://testserver', headers={**HEADERS,
                    'Cookie': sessions.COOKIE_NAME + '=' + raw}) as client:
                return client.post('/api/v1/auth/refresh').status_code
        with ThreadPoolExecutor(max_workers=6) as pool: codes = list(pool.map(attempt, range(6)))
        self.assertEqual(codes.count(200), 1); self.assertEqual(codes.count(409), 5)
        with self.db() as db: self.assertIsNone(db.query(RefreshSession).one().revoked_at)
