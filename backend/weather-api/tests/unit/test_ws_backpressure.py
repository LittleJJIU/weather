import asyncio
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.core.ws import ConnectionManager


class Socket:
    def __init__(self, blocked=False):
        self.entered, self.release = asyncio.Event(), asyncio.Event()
        if not blocked:
            self.release.set()
        self.messages = []
        self.closed = False

    async def accept(self):
        pass

    async def send_json(self, message):
        self.entered.set()
        await self.release.wait()
        self.messages.append(message)

    async def close(self, code):
        self.closed = True


async def wait_until(predicate):
    for _ in range(200):
        if predicate():
            return
        await asyncio.sleep(.002)
    raise AssertionError('sender did not finish')


class WebSocketBackpressureTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.manager = ConnectionManager()

    async def asyncTearDown(self):
        for socket in list(self.manager.active_connections):
            self.manager.disconnect(socket)
        await asyncio.sleep(0)

    async def test_slow_client_keeps_latest_per_camera_without_blocking_fast_client_or_losing_alerts(self):
        slow, fast = Socket(blocked=True), Socket()
        await self.manager.connect(slow)
        await self.manager.connect(fast)
        await self.manager.broadcast({'type': 'frame_update', 'cam_id': 'A', 'frame_id': 0})
        await slow.entered.wait()
        for frame in range(1, 101):
            alerts = [{'id': 1, 'title': 'first'}] if frame == 1 else [{'id': 2}] if frame == 99 else []
            await self.manager.broadcast({'type': 'frame_update', 'cam_id': 'A', 'frame_id': frame,
                                          'latest_events': alerts})
            await self.manager.broadcast({'type': 'frame_update', 'cam_id': 'B', 'frame_id': frame})
        self.assertEqual(len(self.manager._clients[slow].pending), 2)
        await wait_until(lambda: any(item['cam_id'] == 'B' and item['frame_id'] == 100 for item in fast.messages))
        self.assertEqual(slow.messages, [])
        slow.release.set()
        await wait_until(lambda: len(slow.messages) == 3)
        self.assertEqual([item['frame_id'] for item in slow.messages], [0, 100, 100])
        self.assertEqual([item['id'] for item in slow.messages[1]['latest_events']], [1, 2])

    async def test_stalled_client_times_out_and_is_removed(self):
        self.manager.SEND_TIMEOUT_SECONDS = .01
        socket = Socket(blocked=True)
        await self.manager.connect(socket)
        await self.manager.broadcast({'type': 'frame_update', 'cam_id': 'A'})
        await wait_until(lambda: not self.manager.active_connections)
        self.assertNotIn(socket, self.manager._clients)
        await wait_until(lambda: socket.closed)

    async def test_busy_event_loop_receives_latest_frame_from_capture_thread_and_retains_alert(self):
        socket = Socket()
        await self.manager.connect(socket)
        loop = asyncio.get_running_loop()
        def capture_burst():
            for frame in range(100):
                self.manager.broadcast_threadsafe({'type': 'frame_update', 'cam_id': 'A', 'frame_id': frame,
                    'latest_events': [{'id': 1}] if frame == 1 else []}, loop)
        worker = threading.Thread(target=capture_burst)
        worker.start()
        worker.join(timeout=.3)
        self.assertFalse(worker.is_alive())
        await wait_until(lambda: bool(socket.messages))
        self.assertEqual(len(socket.messages), 1)
        self.assertEqual(socket.messages[0]['frame_id'], 99)
        self.assertEqual(socket.messages[0]['latest_events'], [{'id': 1}])


if __name__ == '__main__':
    unittest.main()
