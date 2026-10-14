import asyncio
import os
import queue
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.robot_video.capture import CaptureWorker, create_demo, offer
from app.robot_video.manager import RobotVideoManager
from app.robot_video import api


class RobotVideoTest(unittest.TestCase):
    def setUp(self):
        self.manager = RobotVideoManager()
        self.manager.sources = {
            'left': {'id': 'left', 'robotId': 'r1', 'name': 'Left DEMO', 'position': 'left', 'sourceType': 'demo', 'sourceConfig': {}, 'enabled': True},
            'right': {'id': 'right', 'robotId': 'r1', 'name': 'Right real', 'position': 'right', 'sourceType': 'udp-bridge', 'sourceConfig': {}, 'enabled': True},
            'bottom': {'id': 'bottom', 'robotId': 'r1', 'name': 'Bottom', 'position': 'bottom', 'sourceType': 'udp-bridge', 'enabled': False, 'unavailableReason': 'Nano 3 offline'},
        }
        self.manager.metadata_error = ''

    def tearDown(self):
        self.manager.close()

    def jpeg(self):
        return cv2.imencode('.jpg', np.zeros((32, 48, 3), np.uint8))[1].tobytes()

    def test_latest_slot_and_bridge_staleness(self):
        slot = queue.Queue(maxsize=1)
        for i in range(1000): offer(slot, i)
        self.assertEqual(slot.qsize(), 1)
        self.assertEqual(slot.get(), 999)
        for i in range(1000): self.manager.push_bridge('right', self.jpeg())
        self.assertEqual(self.manager.public_camera('right')['status'], 'online')
        self.manager.states['right']['lastFrameAt'] = time.time()-20
        self.assertEqual(self.manager.snapshot('right')['status'], 'offline')
        self.assertNotIn('original', self.manager.snapshot('right'))
        self.assertEqual(self.manager.public_camera('bottom')['status'], 'offline')
        self.assertNotIn('sourceConfig', self.manager.public_camera('left'))

    def test_one_ai_camera_and_switch_cleanup(self):
        self.manager.subscribers = {'left': {'a'}, 'right': {'b'}}
        self.manager.set_ai('left', 'a', True)
        self.manager.results['left'] = {'old': True}
        self.manager.set_ai('right', 'b', True)
        self.assertEqual(self.manager.ai_camera, 'left')
        self.assertEqual(self.manager.snapshot('right', True)['model']['status'], 'busy')
        self.manager.unsubscribe('left', 'a')
        self.assertEqual(self.manager.ai_camera, 'right')
        self.assertFalse(self.manager.results)
        self.manager.unsubscribe('right', 'b')
        self.assertIsNone(self.manager.ai_camera)

    def test_looping_demo_worker_and_release(self):
        with tempfile.TemporaryDirectory() as folder:
            path = str(Path(folder)/'demo.mp4')
            create_demo(path)
            self.manager.sources['left']['sourceConfig'] = {'path': path}
            collector = threading.Thread(target=self.manager._collect_loop, daemon=True)
            collector.start()
            self.manager.subscribe('left', 'a')
            deadline = time.monotonic()+8
            while self.manager.public_camera('left')['status']!='online' and time.monotonic()<deadline:
                time.sleep(.05)
            frame = self.manager.snapshot('left')
            self.assertEqual(frame['status'], 'online')
            self.assertTrue(frame['original'].startswith('data:image/jpeg;base64,'))
            self.assertTrue(frame['isDemo'])
            worker = self.manager.workers['left']
            time.sleep(.4)
            self.assertNotEqual(frame['frameId'], self.manager.snapshot('left')['frameId'])
            self.manager.unsubscribe('left', 'a')
            self.assertFalse(worker.process.is_alive())
            self.assertFalse(self.manager.workers)
            self.manager.stop_event.set(); collector.join(1)

    def client(self, authenticated=True):
        app = FastAPI(); app.include_router(api.router, prefix='/robot-video')
        if authenticated: app.dependency_overrides[api.get_current_user] = lambda: {'username': 'test'}
        return TestClient(app)

    def test_auth_tickets_and_bridge_validation(self):
        with patch.object(api, 'manager', self.manager), patch.dict(os.environ, {'ROBOT_BRIDGE_TOKEN': 'x'*32}):
            client = self.client(False)
            self.assertEqual(client.get('/robot-video/cameras/r1').status_code, 401)
            self.assertEqual(client.post('/robot-video/bridge/right/frames', content=self.jpeg()).status_code, 401)
            client = self.client()
            self.assertEqual(client.post('/robot-video/tickets',json={'cameraId': 'left', 'robotId': 'other'}).status_code, 404)
            ticket = client.post('/robot-video/tickets',json={'cameraId':'right','robotId':'r1'}).json()['ticket']
            with client.websocket_connect('/robot-video/ws?ticket='+ticket) as ws:
                message = ws.receive_json()
                self.assertEqual(message['cameraId'], 'right')
                self.assertNotEqual(message['status'], 'online')
            with self.assertRaises(Exception):
                with client.websocket_connect('/robot-video/ws?ticket='+ticket): pass
            response = client.post('/robot-video/bridge/right/frames',content=self.jpeg(),headers={'Authorization':'Bearer '+'x'*32})
            self.assertEqual(response.status_code,200)
            self.assertEqual(self.manager.public_camera('right')['status'],'online')
            self.assertEqual(client.post('/robot-video/bridge/bottom/frames',content=self.jpeg(),headers={'Authorization':'Bearer '+'x'*32}).status_code,409)

    def test_inflight_inference_is_discarded_after_camera_switch(self):
        self.manager.subscribers = {'left': {'a'}, 'right': {'b'}}
        self.manager._accept('left',self.jpeg(),time.time())
        self.manager._accept('right',self.jpeg(),time.time())
        self.manager.set_ai('left','a',True)
        entered, release = threading.Event(), threading.Event()
        class Http:
            def __enter__(self): return self
            def __exit__(self,*_): pass
            def post(_,url,**kw):
                cid = kw['data']['cameraId']
                if cid=='left': entered.set(); release.wait(3)
                class Response:
                    status_code = 200
                    def json(_):
                        return dict(kw['data'],timestamp=float(kw['data']['timestamp']),inferenceMs=10,mask='mask',overlay='overlay',crack_pixels=0)
                return Response()
        with patch.dict(os.environ,{'SEGMAN_REALTIME_TOKEN':'x'*32}), patch.object(self.manager,'_http',return_value=Http()):
            thread=threading.Thread(target=self.manager._inference_loop,daemon=True);thread.start()
            self.assertTrue(entered.wait(2))
            self.manager.set_ai('left','a',False);self.manager.set_ai('right','b',True);release.set()
            time.sleep(.7);self.manager.stop_event.set();thread.join(2)
            self.assertNotIn('left',self.manager.results)
            self.assertEqual(self.manager.results['right']['cameraId'],'right')


if __name__ == '__main__': unittest.main()
