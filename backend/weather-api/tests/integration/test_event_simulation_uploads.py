"""Manual video reconstruction uses private owned jobs, never synthetic alerts."""
import asyncio
from unittest import TestCase
from unittest.mock import patch

import cv2
import numpy as np

from app.models.event_simulation import EventSimulationJob
from app.models.models import Event
from app.models.schemas import UserResponse
from app.services.event_simulation import storage, uploads
from tests.integration import test_event_simulation as fixtures


class ReconstructionUploadTests(TestCase):
    setUp = fixtures.EventSimulationApiTests.setUp

    def make_video(self, value=80):
        path = self.root / f'upload-{value}.mp4'
        writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*'mp4v'), 10, (160, 120))
        self.assertTrue(writer.isOpened())
        for index in range(8):
            writer.write(np.full((120, 160, 3), value + index, np.uint8))
        writer.release()
        return path.read_bytes()

    def upload(self, data, name='road.mp4'):
        boundary = 'weather-reconstruction-upload-test'
        content = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n'
                   'Content-Type: video/mp4\r\n\r\n').encode() + data + f'\r\n--{boundary}--\r\n'.encode()
        return asyncio.run(self.client.request('POST', '/api/v1/event-simulations/uploads',
            headers={'content-type': f'multipart/form-data; boundary={boundary}'}, raw_content=content))

    def test_upload_history_source_and_private_video_without_a_fake_event(self):
        data = self.make_video()
        response = self.upload(data, '../road.mp4')
        self.assertEqual(response.status_code, 200, response.text)
        job = response.json()
        self.assertIsNone(job['event_id']); self.assertEqual(job['source_kind'], 'upload')
        self.assertEqual(job['source_name'], 'road.mp4')
        with self.sessions() as db:
            self.assertEqual(db.query(Event).count(), 1)
        url = f"/api/v1/event-simulations/jobs/{job['id']}"
        source = self.client.get(url + '/source').json()
        self.assertTrue(source['ready']); self.assertIsNone(source['source_target_id'])
        self.assertEqual(self.client.get(source['video_url'], headers={'Range': 'bytes=0-7'}).content, data[:8])
        history = self.client.get('/api/v1/event-simulations/jobs').json()['items']
        self.assertEqual(history[0]['title'], 'road.mp4'); self.assertIsNone(history[0]['event_id'])
        self.user = UserResponse(id=2, username='other', role='user')
        for suffix in ('', '/source', '/source/video'):
            self.assertEqual(self.client.get(url + suffix).status_code, 404)
        self.assertEqual(self.client.post(url + '/retry').status_code, 404)
        self.assertEqual(self.client.get('/api/v1/event-simulations/jobs').json()['total'], 0)

    def test_duplicate_uploads_reuse_content_and_cleanup_unused_input(self):
        data = self.make_video()
        first = self.upload(data).json()
        second = self.upload(data, 'another-name.mp4').json()
        self.assertEqual(first['id'], second['id'])
        self.assertEqual(len(list((storage.ROOT / 'jobs').iterdir())), 1)
        with self.sessions() as db:
            self.assertEqual(db.query(EventSimulationJob).count(), 1)

    def test_rejected_uploads_leave_no_record_or_private_video(self):
        for data, name, status in [(b'', 'empty.mp4', 422), (b'broken', 'bad.mp4', 422), (b'video', 'bad.txt', 415)]:
            response = self.upload(data, name)
            self.assertEqual(response.status_code, status, response.text)
        with patch.object(uploads, 'MAX_VIDEO_BYTES', 8):
            self.assertEqual(self.upload(b'longer than eight bytes').status_code, 413)
        with uploads.reserve_slot(), uploads.reserve_slot():
            self.assertEqual(self.upload(b'busy').status_code, 429)
        with self.sessions() as db:
            self.assertEqual(db.query(EventSimulationJob).count(), 0)
        self.assertEqual(list((storage.ROOT / 'jobs').iterdir()), [])

    def test_duration_limit_and_queue_limits_reject_without_orphan_files(self):
        data = self.make_video()
        with patch('app.reconstruction.media.probe_video', return_value={'duration_seconds': 31}):
            self.assertEqual(self.upload(data).status_code, 422)
        for index in range(3):
            self.assertEqual(self.upload(self.make_video(40 + index * 20)).status_code, 200)
        rejected = self.upload(self.make_video(140))
        self.assertEqual(rejected.status_code, 429, rejected.text)
        self.assertEqual(len(list((storage.ROOT / 'jobs').iterdir())), 3)

    def test_retry_owns_a_copy_and_deletion_preserves_new_attempt(self):
        data = self.make_video()
        first = self.upload(data).json()
        with self.sessions() as db:
            row = db.get(EventSimulationJob, first['id']); row.status = 'failed'; db.commit()
        response = self.client.post(f"/api/v1/event-simulations/jobs/{first['id']}/retry")
        self.assertEqual(response.status_code, 200, response.text)
        second = response.json()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual(self.client.delete(f"/api/v1/event-simulations/jobs/{first['id']}").status_code, 204)
        self.assertFalse(storage.job_folder(first['id']).exists())
        self.assertEqual(storage.upload_video_path(second['id']).read_bytes(), data)
        inputs = storage.read_json(storage.job_folder(second['id']) / 'input.json')
        self.assertEqual(inputs['source_kind'], 'upload'); self.assertIsNone(inputs['event_id'])
        self.assertFalse(inputs['guidance']['available'])
