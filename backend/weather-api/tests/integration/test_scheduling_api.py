import asyncio
import json
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from fastapi import FastAPI
from app.api.v1 import settings as api
from app.api.v1.auth import get_current_user
from app.models.schemas import UserResponse
from app.core.scheduling_settings import SchedulingSettings


class SchedulingApiTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, method, path, payload=None, role='admin'):
        app = FastAPI()
        app.include_router(api.router, prefix='/settings')
        if role is not None:
            app.dependency_overrides[get_current_user] = lambda: UserResponse(id=1, username='test', role=role)
        messages = []
        sent = False
        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': json.dumps(payload or {}).encode(), 'more_body': False}
            await asyncio.Future()
        async def send(message): messages.append(message)
        await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                   'method': method, 'scheme': 'http', 'path': path, 'raw_path': path.encode(),
                   'query_string': b'', 'root_path': '', 'headers': [(b'content-type', b'application/json')],
                   'client': ('127.0.0.1', 1), 'server': ('test', 80)}, receive, send)
        status = next(item['status'] for item in messages if item['type'] == 'http.response.start')
        body = json.loads(b''.join(item.get('body', b'') for item in messages if item['type'] == 'http.response.body'))
        return status, body

    async def test_configuration_and_runtime_state_require_admin(self):
        with patch.object(api, 'update_scheduling_settings') as save:
            for role, expected in [(None, 401), ('viewer', 403)]:
                for method, path in [('GET', '/settings/scheduling'), ('GET', '/settings/scheduling/status'),
                                     ('PUT', '/settings/scheduling')]:
                    self.assertEqual((await self.request(method, path, role=role))[0], expected)
            save.assert_not_called()

    async def test_invalid_update_cannot_replace_policy_and_status_contains_no_source_urls(self):
        with patch.object(api, 'update_scheduling_settings') as save, patch.object(
            api, 'get_scheduling_settings', return_value=SchedulingSettings()
        ):
            self.assertTrue((await self.request('GET', '/settings/scheduling'))[1]['automatic'])
            self.assertEqual((await self.request('PUT', '/settings/scheduling', {'min_fps': 8, 'target_fps': 2}))[0], 422)
            save.assert_not_called()
        status, body = await self.request('GET', '/settings/scheduling/status')
        self.assertEqual(status, 200)
        self.assertIn('active_cameras', body)
        self.assertNotIn('video_path', json.dumps(body))


if __name__ == '__main__': unittest.main()
