"""Tunnel frame boundaries, authorization and original-frame detection contract."""
import io
import asyncio
import json
import unittest
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import Mock, patch
from pathlib import Path

import cv2
import numpy as np
from fastapi import FastAPI
from PIL import Image

from app.api.v1 import tunnel
from app.api.v1.auth import get_current_user
from app.services.tunnel.service import (
    MAX_FRAME_BYTES, WEIGHTS_DIR, DetectorUnavailable, InvalidFrame,
    ModelUnavailable, ProcessingBusy, TunnelService, decode_frame,
)
from app.services.tunnel.detector import DETECTOR_WEIGHTS, DetectorError, YoloDetector


def sample():
    image = np.full((32, 48, 3), (12, 30, 65), dtype=np.uint8)
    ok, encoded = cv2.imencode('.png', image)
    assert ok
    return image, encoded.tobytes()


class ApiClient:
    """Exercise the existing ASGI protocol without a new HTTP test dependency."""
    def __init__(self, application):
        self.application = application

    def request(self, method, url, content=b'', headers=None):
        async def call():
            parts = urlsplit(url)
            scope = {'type': 'http', 'asgi': {'version': '3.0'}, 'http_version': '1.1',
                     'method': method, 'scheme': 'http', 'path': parts.path,
                     'raw_path': parts.path.encode(), 'query_string': parts.query.encode(),
                     'root_path': '', 'headers': [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()],
                     'client': ('127.0.0.1', 1234), 'server': ('testserver', 80)}
            messages = []
            async def receive():
                return {'type': 'http.request', 'body': content, 'more_body': False}
            async def send(message):
                messages.append(message)
            await self.application(scope, receive, send)
            start = next(m for m in messages if m['type'] == 'http.response.start')
            body = b''.join(m.get('body', b'') for m in messages if m['type'] == 'http.response.body')
            return SimpleNamespace(status_code=start['status'], json=lambda: json.loads(body),
                                   headers={k.decode(): v.decode() for k, v in start['headers']})
        return asyncio.run(call())

    def get(self, url):
        return self.request('GET', url)

    def post(self, url, **kwargs):
        return self.request('POST', url, **kwargs)


class TunnelTests(unittest.TestCase):
    def test_sci_weights_are_packaged_and_produce_a_new_image(self):
        from app.services.tunnel.sci import SciEnhancer
        original, _ = sample()
        unchanged = original.copy()
        for name in ('easy', 'medium', 'difficult'):
            model = SciEnhancer(WEIGHTS_DIR / f'{name}.pt', 'cpu')
            enhanced = model.enhance(original)
            self.assertEqual(enhanced.shape, original.shape)
            self.assertEqual(enhanced.dtype, np.uint8)
            self.assertGreater(enhanced.mean(), original.mean())
            np.testing.assert_array_equal(original, unchanged)

    def test_detection_receives_source_even_if_enhancer_mutates_its_input(self):
        original, payload = sample()
        order = []

        class Enhancement:
            def enhance(self, image):
                order.append('enhance')
                image[:] = 255
                return image

        class Detection:
            available = True

            def predict(self, image, frame_id, confidence=None):
                order.append('detect')
                np.testing.assert_array_equal(image, original)
                self.frame_id = frame_id
                self.confidence = confidence
                return []

        detector = Detection()
        service = TunnelService(detector=detector)
        service._models['easy'] = Enhancement()
        result = service.process(payload, 'easy', 27, 8.2, detect=True, confidence=.65)
        self.assertEqual(order, ['enhance', 'detect'])
        self.assertEqual(detector.frame_id, 27)
        self.assertEqual(detector.confidence, .65)
        self.assertEqual(result['frameId'], 27)
        self.assertEqual(result['detectionInput'], 'original')
        self.assertGreater(result['enhancedBrightness'], result['originalBrightness'])

    def test_no_detector_and_no_processing_backlog(self):
        service = TunnelService()
        _, payload = sample()
        with self.assertRaises(DetectorUnavailable):
            service.process(payload, 'easy', 0, 0, detect=True)
        service._gate.acquire()
        try:
            with self.assertRaises(ProcessingBusy):
                service.process(payload, 'easy', 0, 0)
        finally:
            service._gate.release()
        self.assertFalse(service.status()['detectorReady'])

    def test_detection_without_enhancement_never_loads_sci(self):
        original, payload = sample()
        detector = Mock(available=True)
        detector.predict.return_value = [{'class_name': 'person', 'score': .9, 'bbox': [4, 2, 30, 31]}]
        service = TunnelService(weights_dir=Path(__file__).parent / 'no-sci', detector=detector)
        self.assertFalse(service.status()['enhancementReady'])
        self.assertTrue(service.status()['detectorReady'])
        with patch.object(service, '_enhancer', side_effect=AssertionError('SCI must not be loaded')):
            result = service.process(payload, 'easy', 42, 1.5, detect=True, confidence=.45, enhance=False)
        np.testing.assert_array_equal(detector.predict.call_args.args[0], original)
        self.assertEqual(detector.predict.call_args.args[2], .45)
        self.assertFalse(result['enhancementApplied'])
        self.assertEqual(result['enhancementMs'], 0)
        self.assertEqual(result['originalBrightness'], result['enhancedBrightness'])
        self.assertEqual(len(result['detections']), 1)
        self.assertEqual(service._models, {})
        self.assertGreaterEqual(result['processingMs'], result['detectionMs'])

    def test_invalid_images_are_rejected_before_model_load(self):
        for value in (b'', b'not an image', b'a' * (MAX_FRAME_BYTES+1)):
            with self.assertRaises(InvalidFrame):
                decode_frame(value)
        stream = io.BytesIO()
        Image.new('RGB', (2100, 2000)).save(stream, 'PNG')
        with self.assertRaises(InvalidFrame):
            decode_frame(stream.getvalue())

    def test_authenticated_api_bounds_errors_and_frame_contract(self):
        patcher = patch.object(tunnel, 'service', TunnelService())
        patcher.start()
        self.addCleanup(patcher.stop)
        application = FastAPI()
        application.include_router(tunnel.router, prefix='/api/v1')
        client = ApiClient(application)
        self.assertEqual(client.get('/api/v1/tunnel/status').status_code, 401)
        application.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role='viewer')
        self.assertEqual(client.get('/api/v1/tunnel/status').status_code, 403)
        application.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role='user')
        response = client.get('/api/v1/tunnel/status')
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.json()['detectorReady'])
        self.assertIn('no-store', response.headers['cache-control'])
        _, payload = sample()
        self.assertEqual(client.post('/api/v1/tunnel/frame', content=payload).status_code, 415)
        headers = {'Content-Type': 'image/png'}
        self.assertEqual(client.post('/api/v1/tunnel/frame?variant=unknown', content=payload, headers=headers).status_code, 422)
        self.assertEqual(client.post('/api/v1/tunnel/frame?timestamp=nan', content=payload, headers=headers).status_code, 422)
        for value in ('0', '1', '-0.1', '1.1', 'nan', 'inf'):
            self.assertEqual(client.post(f'/api/v1/tunnel/frame?confidence={value}', content=payload, headers=headers).status_code, 422)
        self.assertEqual(client.post('/api/v1/tunnel/frame', content=b'x'*(MAX_FRAME_BYTES+1), headers=headers).status_code, 413)
        self.assertEqual(client.post('/api/v1/tunnel/frame', content=b'invalid', headers=headers).status_code, 422)
        self.assertEqual(client.post('/api/v1/tunnel/frame?detect=true', content=payload, headers=headers).status_code, 409)
        with patch.object(tunnel.service, 'process', side_effect=ProcessingBusy('增强服务繁忙')):
            response = client.post('/api/v1/tunnel/frame', content=payload, headers=headers)
            self.assertEqual(response.status_code, 429)
            self.assertEqual(response.headers['retry-after'], '1')

    def test_packaged_detector_status_is_lazy_and_missing_weights_disable_it(self):
        detector = YoloDetector()
        self.assertTrue(DETECTOR_WEIGHTS.is_file())
        self.assertTrue(TunnelService(detector=detector).status()['detectorReady'])
        self.assertIsNone(detector._model)
        missing = YoloDetector(Path(__file__).parent / 'missing-tunnel-weights.pt')
        service = TunnelService(detector=missing)
        self.assertFalse(service.status()['detectorReady'])
        with self.assertRaises(DetectorUnavailable):
            service.process(sample()[1], 'easy', 1, 0, detect=True)

    def test_yolo_source_pixel_boxes_and_classes_are_bounded(self):
        import torch
        original, _ = sample()
        unchanged = original.copy()
        boxes = SimpleNamespace(
            xyxy=torch.tensor([[-3, 4, 60, 40], [3, 4, 10, 20], [3, 4, 10, 20],
                               [20, 2, 10, 8], [float('nan'), 0, 10, 20]]),
            conf=torch.tensor([.8, .7, .6, .5, .9]),
            cls=torch.tensor([0, 1, 2, 0, 0]),
        )
        detector = YoloDetector()
        detector._model = Mock()
        detector._model.predict.return_value = [SimpleNamespace(boxes=boxes)]
        result = detector.predict(original, 9, .65)
        self.assertEqual([item['class_name'] for item in result], ['person', 'Safety helmet', 'Reflective Vest'])
        self.assertEqual(result[0]['bbox'], [0, 4, 48, 32])
        self.assertIs(detector._model.predict.call_args.kwargs['source'], original)
        self.assertEqual(detector._model.predict.call_args.kwargs['conf'], .65)
        detector.predict(original, 10, .35)
        self.assertEqual(detector._model.predict.call_args.kwargs['conf'], .35)
        with patch.dict('os.environ', {'TUNNEL_YOLO_CONFIDENCE': '0.45'}):
            detector.predict(original, 11)
            self.assertEqual(detector._model.predict.call_args.kwargs['conf'], .45)
        np.testing.assert_array_equal(original, unchanged)

    def test_detector_failure_returns_service_error_and_releases_gate(self):
        detector = Mock(available=True)
        detector.predict.side_effect = DetectorError('model failure')
        service = TunnelService(detector=detector)
        service._models['easy'] = SimpleNamespace(enhance=lambda frame: frame)
        with self.assertRaisesRegex(ModelUnavailable, '检测服务不可用'):
            service.process(sample()[1], 'easy', 1, 0, detect=True)
        result = service.process(sample()[1], 'easy', 2, 0, detect=False)
        self.assertEqual(result['detections'], [])
        patcher = patch.object(tunnel, 'service', service)
        patcher.start()
        self.addCleanup(patcher.stop)
        application = FastAPI()
        application.include_router(tunnel.router, prefix='/api/v1')
        application.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role='user')
        response = ApiClient(application).post('/api/v1/tunnel/frame?detect=true', content=sample()[1],
                                               headers={'Content-Type': 'image/png'})
        self.assertEqual(response.status_code, 503)

    def test_detection_api_returns_the_matching_frame_and_boxes(self):
        detection = {'class_name': 'person', 'score': .9, 'bbox': [4, 2, 30, 31]}
        detector = Mock(available=True)
        detector.predict.return_value = [detection]
        service = TunnelService(detector=detector)
        service._models['easy'] = SimpleNamespace(enhance=lambda frame: frame)
        patcher = patch.object(tunnel, 'service', service)
        patcher.start()
        self.addCleanup(patcher.stop)
        application = FastAPI()
        application.include_router(tunnel.router, prefix='/api/v1')
        application.dependency_overrides[get_current_user] = lambda: SimpleNamespace(id=1, role='user')
        response = ApiClient(application).post('/api/v1/tunnel/frame?detect=true&enhance=false&frame_id=12&timestamp=8&confidence=0.75',
                                               content=sample()[1], headers={'Content-Type': 'image/png'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['frameId'], 12)
        self.assertEqual(response.json()['timestamp'], 8)
        self.assertEqual(response.json()['detections'], [detection])
        self.assertFalse(response.json()['enhancementApplied'])
        self.assertEqual(detector.predict.call_args.args[2], .75)


if __name__ == '__main__':
    unittest.main()
