import asyncio
import os
import queue
import socket
import struct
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
from starlette.websockets import WebSocket
from websockets.exceptions import ConnectionClosedError

from app.robot_video.capture import CaptureWorker, crop_frame, create_demo, offer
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

    def test_crop_top_bottom(self):
        frame = np.zeros((40, 20, 3), np.uint8)
        frame[:20] = (0, 0, 255)
        frame[20:] = (255, 0, 0)
        self.assertTrue(np.array_equal(crop_frame(frame, 'top')[0, 0], (0, 0, 255)))
        self.assertTrue(np.array_equal(crop_frame(frame, 'bottom')[0, 0], (255, 0, 0)))
        quad = np.zeros((40, 40, 3), np.uint8)
        quad[:20, :20] = (1, 0, 0)
        quad[:20, 20:] = (2, 0, 0)
        quad[20:, :20] = (3, 0, 0)
        quad[20:, 20:] = (4, 0, 0)
        self.assertEqual(tuple(crop_frame(quad, 'top-left')[0, 0]), (1, 0, 0))
        self.assertEqual(tuple(crop_frame(quad, 'bottom-left')[0, 0]), (3, 0, 0))

    def test_tcp_jpeg_worker_decodes_length_prefixed_frames(self):
        jpeg = self.jpeg()
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        port = server.getsockname()[1]
        stop = threading.Event()

        def serve():
            try:
                server.settimeout(3)
                conn, _ = server.accept()
                with conn:
                    payload = struct.pack('!I', len(jpeg)) + jpeg
                    while not stop.is_set():
                        try:
                            conn.sendall(payload)
                        except OSError:
                            break
                        time.sleep(.05)
            except OSError:
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            self.manager.sources['front'] = {
                'id': 'front', 'robotId': 'r1', 'name': 'Front TCP', 'position': 'front',
                'sourceType': 'tcp-jpeg', 'sourceConfig': {'host': '127.0.0.1', 'port': port}, 'enabled': True,
            }
            collector = threading.Thread(target=self.manager._collect_loop, daemon=True)
            collector.start()
            self.manager.subscribe('front', 'a')
            deadline = time.monotonic() + 8
            while self.manager.public_camera('front')['status'] != 'online' and time.monotonic() < deadline:
                time.sleep(.05)
            frame = self.manager.snapshot('front')
            self.assertEqual(frame['status'], 'online')
            self.assertTrue(frame['original'].startswith('data:image/jpeg;base64,'))
            self.assertFalse(frame['isDemo'])
            worker = self.manager.workers['front']
            self.manager.unsubscribe('front', 'a')
            self.assertFalse(worker.process.is_alive())
            self.manager.stop_event.set(); collector.join(1)
        finally:
            stop.set()
            server.close()
            thread.join(1)

    def test_tcp_jpeg_hub_splits_top_and_bottom(self):
        frame = np.zeros((40, 20, 3), np.uint8)
        frame[:20] = (0, 0, 200)
        frame[20:] = (200, 0, 0)
        jpeg = cv2.imencode('.jpg', frame)[1].tobytes()
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(('127.0.0.1', 0))
        server.listen(1)
        port = server.getsockname()[1]
        stop = threading.Event()

        def serve():
            try:
                server.settimeout(4)
                conn, _ = server.accept()
                with conn:
                    payload = struct.pack('!I', len(jpeg)) + jpeg
                    while not stop.is_set():
                        try:
                            conn.sendall(payload)
                        except OSError:
                            break
                        time.sleep(.05)
            except OSError:
                pass

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            self.manager.sources = {
                'left': {
                    'id': 'left', 'robotId': 'r1', 'name': 'Left', 'position': 'left',
                    'sourceType': 'tcp-jpeg',
                    'sourceConfig': {'host': '127.0.0.1', 'port': port, 'crop': 'top'},
                    'enabled': True,
                },
                'right': {
                    'id': 'right', 'robotId': 'r1', 'name': 'Right', 'position': 'right',
                    'sourceType': 'tcp-jpeg',
                    'sourceConfig': {'host': '127.0.0.1', 'port': port, 'crop': 'bottom'},
                    'enabled': True,
                },
            }
            collector = threading.Thread(target=self.manager._collect_loop, daemon=True)
            collector.start()
            self.manager.subscribe('left', 'a')
            self.manager.subscribe('right', 'b')
            deadline = time.monotonic() + 8
            while (
                (self.manager.public_camera('left')['status'] != 'online'
                 or self.manager.public_camera('right')['status'] != 'online')
                and time.monotonic() < deadline
            ):
                time.sleep(.05)
            self.assertEqual(self.manager.public_camera('left')['status'], 'online')
            self.assertEqual(self.manager.public_camera('right')['status'], 'online')
            self.assertEqual(len(self.manager.tcp_hubs), 1)
            self.manager.unsubscribe('left', 'a')
            self.manager.unsubscribe('right', 'b')
            self.manager.stop_event.set(); collector.join(1)
        finally:
            stop.set()
            server.close()
            thread.join(1)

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


class RobotVideoDisconnectTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = RobotVideoManager()
        self.manager.sources = {
            'right': {'id': 'right', 'robotId': 'r1', 'sourceType': 'udp-bridge', 'enabled': True},
        }
        self.incoming = asyncio.Queue()
        self.incoming.put_nowait({'type': 'websocket.connect'})
        self.disconnect_received = threading.Event()
        self.messages = []
        self.send_error = None
        self.receiver_cancelled = False
        self.ticket = 'test-disconnect-ticket'
        api.tickets[self.ticket] = {'camera': 'right', 'expires': time.time()+30, 'ai': True}

        async def receive():
            try:
                message = await self.incoming.get()
            except asyncio.CancelledError:
                self.receiver_cancelled = True
                raise
            if message['type'] == 'websocket.disconnect':
                self.disconnect_received.set()
            return message

        async def send(message):
            self.messages.append(message)
            if message['type'] in {'websocket.send', 'websocket.close'} and self.send_error:
                raise self.send_error

        self.ws = WebSocket({'type': 'websocket', 'query_string': ('ticket='+self.ticket).encode()}, receive, send)

    async def asyncTearDown(self):
        api.tickets.pop(self.ticket, None)
        self.manager.close()

    async def run_stream(self):
        with patch.object(api, 'manager', self.manager):
            try:
                await asyncio.wait_for(api.stream(self.ws), timeout=2)
            finally:
                self.assertFalse(self.manager.subscribers)
                self.assertFalse(self.manager.ai_clients)
                self.assertIsNone(self.manager.ai_camera)

    async def test_disconnect_during_snapshot_does_not_send_or_close_again(self):
        loop = asyncio.get_running_loop()
        snapshot = self.manager.snapshot

        def disconnect_during_snapshot(*args):
            loop.call_soon_threadsafe(self.incoming.put_nowait, {'type': 'websocket.disconnect', 'code': 1000})
            if not self.disconnect_received.wait(1):
                raise AssertionError('Disconnect was not received while preparing the snapshot')
            return snapshot(*args)

        with patch.object(self.manager, 'snapshot', side_effect=disconnect_during_snapshot):
            await self.run_stream()
        self.assertEqual([m['type'] for m in self.messages], ['websocket.accept'])

    async def test_uvicorn_close_race_releases_subscription(self):
        self.send_error = RuntimeError("Unexpected ASGI message 'websocket.send', after sending 'websocket.close'.")
        await self.run_stream()
        self.assertTrue(self.receiver_cancelled)

    async def test_starlette_close_race_releases_subscription(self):
        self.send_error = RuntimeError('Cannot call "send" once a close message has been sent.')
        await self.run_stream()
        self.assertTrue(self.receiver_cancelled)

    async def test_transport_disconnect_releases_subscription(self):
        self.send_error = ConnectionResetError('Connection reset by peer')
        await self.run_stream()
        self.assertTrue(self.receiver_cancelled)

    async def test_websockets_disconnect_releases_subscription(self):
        self.send_error = ConnectionClosedError(None, None)
        await self.run_stream()
        self.assertTrue(self.receiver_cancelled)

    async def test_send_timeout_releases_subscription(self):
        self.send_error = asyncio.TimeoutError()
        await self.run_stream()
        self.assertTrue(self.receiver_cancelled)

    async def test_unrelated_runtime_error_is_not_suppressed(self):
        self.send_error = RuntimeError('Unexpected serialization failure')
        with self.assertRaisesRegex(RuntimeError, 'Unexpected serialization failure'):
            await self.run_stream()
        self.assertTrue(self.receiver_cancelled)


if __name__ == '__main__': unittest.main()
