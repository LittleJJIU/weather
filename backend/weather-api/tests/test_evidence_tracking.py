import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from fastapi import FastAPI

from app.api.v1 import events as api
from app.core.evidence_tracking import recorded_targets, resolve_evidence_path, target_guidance


class TrackingTests(unittest.TestCase):
    def test_only_confirmed_observations_and_validated_flow_are_saved(self):
        base = {'track_id': 7, 'bbox': [10, 10, 40, 35], 'tracking_confirmed': True}
        variants = [base, {**base, 'preview_only': True, 'overlay_source': 'optical_flow', 'observation_age_seconds': .2},
                    {**base, 'overlay_source': 'prediction'}, {**base, 'tracking_confirmed': False},
                    {**base, 'tracking_lost': True}, {**base, 'observation_age_seconds': 1.1},
                    {**base, 'preview_only': True}, {**base, 'bbox': [0, 0, float('nan'), 1]},
                    {**base, 'track_id': 8}]
        saved = recorded_targets(variants, {'7'}, 100, 50)
        self.assertEqual([item['state'] for item in saved], ['observed', 'tracked'])
        self.assertEqual(saved[0]['bbox'], [.1, .2, .4, .7])

    def test_identity_gaps_are_not_filled_or_reassigned(self):
        box = [.1, .2, .4, .7]
        manifest = {'fps': 30, 'frame_count': 4, 'frame_map': [
            {'index': 0, 'targets': [{'track_id': '7', 'bbox': box, 'state': 'observed'}]},
            {'index': 1, 'targets': [{'track_id': '8', 'bbox': box, 'state': 'observed'}]},
            {'index': 2, 'padded': True, 'targets': [{'track_id': '7', 'bbox': box, 'state': 'tracked'}]}]}
        result = target_guidance(manifest, {'trigger_val': 7})
        self.assertEqual(result['mode'], 'tracked')
        self.assertEqual([frame['bbox'] for frame in result['frames']], [box, None, None, None])
        self.assertNotIn('track_id', json.dumps(result))

    def test_legacy_trigger_hint_exists_for_one_frame_only_and_scene_has_none(self):
        manifest = {'fps': 30, 'frame_count': 30, 'trigger_time_seconds': .5}
        metadata = {'trigger_val': 7, 'target_bbox_normalized': [.1, .2, .4, .7]}
        data = target_guidance(manifest, metadata)
        self.assertEqual(data['mode'], 'trigger_only')
        self.assertEqual([f['frameIndex'] for f in data['frames'] if f['bbox']], [15])
        self.assertEqual(target_guidance(manifest, metadata, scene_event=True)['mode'], 'scene')
        self.assertFalse(target_guidance(manifest, metadata, scene_event=True)['frames'])
        self.assertFalse(target_guidance(manifest, {})['available'])
        # A new recording explicitly lacking a target is not a legacy hint.
        self.assertFalse(target_guidance({**manifest, 'tracking_version': 1}, metadata)['available'])

    def test_external_and_traversal_paths_cannot_resolve(self):
        with tempfile.TemporaryDirectory() as directory:
            roots = {'/datasets/events/': Path(directory)}
            for value in ['http://127.0.0.1/secret', '/datasets/events/../secret',
                          '/datasets/events/a.mp4?token=secret', '/datasets/events/C:/secret',
                          '/datasets/events/..\\secret']:
                with self.subTest(value=value), self.assertRaises(ValueError):
                    resolve_evidence_path(value, roots)


class TrackingApiTests(unittest.IsolatedAsyncioTestCase):
    async def request(self, *, authenticated=True, path='/datasets/events/sample.mp4'):
        app = FastAPI()
        app.include_router(api.router, prefix='/events')
        if authenticated:
            app.dependency_overrides[api.get_current_user] = lambda: SimpleNamespace(id=1, role='viewer')
        db = Mock()
        db.query.return_value.filter.return_value.first.return_value = SimpleNamespace(
            id=7, video_path=path, meta_data={'trigger_val': 7}, title='test')
        app.dependency_overrides[api.get_db] = lambda: db
        messages = []

        async def receive():
            return {'type': 'http.request', 'body': b'', 'more_body': False}

        async def send(message):
            messages.append(message)

        with patch.object(api, 'read_manifest', return_value={'fps': 30, 'frame_count': 1}) as reader:
            await app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1', 'method': 'GET',
                       'scheme': 'http', 'path': '/events/7/tracking', 'raw_path': b'/events/7/tracking',
                       'query_string': b'', 'root_path': '', 'headers': [],
                       'client': ('test', 1), 'server': ('test', 80)}, receive, send)
            reads = reader.call_count
        start = next(m for m in messages if m['type'] == 'http.response.start')
        body = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
        return start, json.loads(body), reads

    async def test_tracking_requires_login_but_does_not_require_model_access(self):
        start, _, reads = await self.request(authenticated=False)
        self.assertEqual(start['status'], 401)
        self.assertEqual(reads, 0)
        start, body, _ = await self.request()
        self.assertEqual(start['status'], 200)
        self.assertIn((b'cache-control', b'no-store'), start['headers'])
        self.assertEqual(body['eventId'], 7)
        self.assertNotIn('sample.mp4', json.dumps(body))

    async def test_invalid_event_path_never_reads_manifest(self):
        start, body, reads = await self.request(path='http://127.0.0.1/secret')
        self.assertEqual(start['status'], 422)
        self.assertEqual(reads, 0)
        self.assertNotIn('secret', json.dumps(body))


if __name__ == '__main__':
    unittest.main()
