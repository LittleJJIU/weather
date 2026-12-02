import asyncio
import base64
import io
import logging
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.inference.runtime import InferenceBusy, InferenceExecutor, GpuResources, InferenceAccessFilter


class ExecutorTests(unittest.IsolatedAsyncioTestCase):
    async def test_live_request_has_reserved_admission_and_precedes_queued_uploads(self):
        runtime = InferenceExecutor(max_pending=4)
        entered, release = threading.Event(), threading.Event()
        order = []
        def first():
            entered.set(); release.wait(2); order.append('first')
        runtime.submit(first)
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            second = runtime.submit(lambda: order.append('normal-1'))
            third = runtime.submit(lambda: order.append('normal-2'))
            with self.assertRaises(InferenceBusy): runtime.submit(lambda: None)
            live = runtime.submit(lambda: order.append('live'), _priority=0)
            release.set()
            await asyncio.to_thread(third.result, 1)
            self.assertEqual(order, ['first', 'live', 'normal-1', 'normal-2'])
        finally:
            release.set(); runtime.close()

    async def test_cancelled_client_does_not_release_busy_model_or_admission(self):
        runtime = InferenceExecutor(max_pending=1)
        entered, release = threading.Event(), threading.Event()
        def operation():
            entered.set(); release.wait(2)
            return 7
        task = asyncio.create_task(runtime.run(operation))
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            self.assertEqual(runtime.pending, 1)
            with self.assertRaises(InferenceBusy):
                runtime.submit(lambda: 8)
            release.set()
            for _ in range(100):
                if runtime.pending == 0: break
                await asyncio.sleep(.005)
            self.assertEqual(await runtime.run(lambda: 9), 9)
        finally:
            release.set()
            runtime.close()

    async def test_sync_and_async_callers_share_one_executor_and_event_loop_stays_responsive(self):
        runtime = InferenceExecutor(max_pending=2)
        release = threading.Event()
        first = runtime.submit(lambda: release.wait(1))
        second = asyncio.create_task(runtime.run(lambda: "second"))
        try:
            await asyncio.sleep(.03)
            self.assertFalse(second.done())
            self.assertEqual(runtime.pending, 2)
            with self.assertRaises(InferenceBusy): runtime.submit(lambda: None)
            release.set()
            self.assertEqual(await second, "second")
            self.assertTrue(first.result())
        finally:
            release.set(); runtime.close()


class ResourceTests(unittest.TestCase):
    def test_successful_frame_access_is_quiet_but_errors_remain_visible(self):
        access_filter = InferenceAccessFilter()
        for path, status, expected in [('/detect/upload?conf=.25', 200, False), ('/detect/upload', 500, True),
                                       ('/detect/base64', 429, True), ('/health', 200, True)]:
            record = logging.LogRecord('uvicorn.access', 20, '', 0, '%s %s %s %s %s',
                                       ('local', 'POST', path, '1.1', status), None)
            self.assertEqual(access_filter.filter(record), expected)
    def test_driver_missing_is_optional_and_gpu_memory_is_separate_from_fps(self):
        resources = GpuResources()
        with patch("app.inference.runtime.subprocess.run", side_effect=FileNotFoundError):
            resources._refresh()
        self.assertFalse(resources.value["available"])
        with patch("app.inference.runtime.subprocess.run", return_value=SimpleNamespace(
            returncode=0, stdout="0, 8192, 2048, 6144, 43\n"
        )):
            resources._refresh()
        self.assertEqual(resources.value["gpus"][0]["free_mb"], 6144)
        self.assertEqual(resources.value["gpus"][0]["utilization_percent"], 43)


class InferenceRouteTests(unittest.IsolatedAsyncioTestCase):
    async def test_http_realtime_header_reaches_bounded_executor(self):
        import json
        import cv2
        import numpy as np
        import inference_server as server
        from app.inference.base import InferenceOutput
        _, encoded = cv2.imencode('.jpg', np.zeros((8, 8, 3), dtype=np.uint8))
        boundary = 'weather-test-boundary'
        body = (f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="frame.jpg"\r\n'
                'Content-Type: image/jpeg\r\n\r\n').encode() + encoded.tobytes() + f'\r\n--{boundary}--\r\n'.encode()
        messages = []
        sent = False
        async def receive():
            nonlocal sent
            if not sent:
                sent = True
                return {'type': 'http.request', 'body': body, 'more_body': False}
            await asyncio.Future()
        async def send(message): messages.append(message)
        runtime = InferenceExecutor()
        provider = SimpleNamespace(predict=lambda *args, **kwargs: InferenceOutput([], 'fake', 'detection', 8, 8))
        try:
            with patch.object(server, 'inference_executor', runtime), patch.object(server, 'get_provider', return_value=provider), patch.object(
                server.gpu_resources, 'snapshot', return_value={'available': False, 'gpus': []}
            ), patch.object(runtime, 'submit', wraps=runtime.submit) as submitted:
                await server.app({'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                    'method': 'POST', 'scheme': 'http', 'path': '/detect/upload', 'raw_path': b'/detect/upload',
                    'query_string': b'conf=0.25&classes=car', 'root_path': '',
                    'headers': [(b'content-type', f'multipart/form-data; boundary={boundary}'.encode()), (b'x-weather-realtime', b'1')],
                    'client': ('127.0.0.1', 1), 'server': ('test', 80)}, receive, send)
                self.assertEqual(submitted.call_args.kwargs['_priority'], 0)
            status = next(item['status'] for item in messages if item['type'] == 'http.response.start')
            self.assertEqual(status, 200)
            payload = json.loads(b''.join(item.get('body', b'') for item in messages if item['type'] == 'http.response.body'))
            self.assertEqual(payload['detections'], [])
        finally: runtime.close()

    async def test_all_existing_routes_share_executor_and_preserve_contracts(self):
        import cv2
        import numpy as np
        import inference_server as server
        from fastapi import UploadFile
        from app.inference.base import InferenceOutput
        _, encoded = cv2.imencode('.jpg', np.zeros((16, 24, 3), dtype=np.uint8))
        jpeg = encoded.tobytes()
        calls = []
        class Provider:
            def predict(self, frame, confidence, classes=None):
                calls.append(threading.current_thread().name)
                return InferenceOutput([], 'fake-yolo', 'detection', frame.shape[1], frame.shape[0])
        runtime = InferenceExecutor()
        try:
            with patch.object(server, 'inference_executor', runtime), patch.object(
                server, 'get_provider', return_value=Provider()
            ), patch.object(server.gpu_resources, 'snapshot', return_value={'available': False, 'gpus': []}):
                versioned = await server.infer_task('detection', UploadFile(io.BytesIO(jpeg)), .25, None)
                uploaded = await server.detect(UploadFile(io.BytesIO(jpeg)), .25, None)
                base64_result = await asyncio.to_thread(server.detect_base64, server.Base64DetectRequest(
                    image=base64.b64encode(jpeg).decode(), confidence_threshold=.25))
                annotated = await server.detect_annotated(UploadFile(io.BytesIO(jpeg)), .25)
                visualized = await server.detect_visualize(UploadFile(io.BytesIO(jpeg)), .25)
            for result in [versioned, uploaded, base64_result, annotated]:
                self.assertEqual(result['image'], {'width': 24, 'height': 16})
                self.assertEqual(result['detections'], [])
                self.assertEqual(result['data']['model'], 'fake-yolo')
            self.assertEqual(visualized.media_type, 'image/jpeg')
            self.assertEqual(len(calls), 5)
            self.assertTrue(all(name.startswith('yolo-executor') for name in calls))
        finally:
            runtime.close()

    async def test_busy_route_returns_429_and_health_remains_responsive(self):
        import inference_server as server
        from fastapi import HTTPException, Response, UploadFile
        runtime = InferenceExecutor(max_pending=1)
        entered, release = threading.Event(), threading.Event()
        def operation():
            entered.set(); release.wait(2)
        runtime.submit(operation)
        try:
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            with patch.object(server, 'inference_executor', runtime), patch.object(server, 'get_provider', return_value=SimpleNamespace(
                health=lambda: {'model_exists': True, 'loaded': True, 'model_path': 'fake.pt'}
            )), patch.object(server.gpu_resources, 'snapshot', return_value={'available': False, 'gpus': []}):
                with self.assertRaises(HTTPException) as captured:
                    await server.detect(UploadFile(io.BytesIO(b'not-decoded-when-busy')), .25, None)
                self.assertEqual(captured.exception.status_code, 429)
                self.assertEqual(server.health(Response())['execution']['pending'], 1)
        finally:
            release.set(); runtime.close()


if __name__ == "__main__":
    unittest.main()
