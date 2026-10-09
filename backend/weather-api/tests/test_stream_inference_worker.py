import sys
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.streamer import InferenceWorker, StreamManager


class _ControlledPerception:
    def __init__(self):
        self.calls = 0
        self.first_started = threading.Event()
        self.release_first = threading.Event()

    def process_single_frame(self, *args, **kwargs):
        self.calls += 1
        if self.calls == 1:
            self.first_started.set()
            self.release_first.wait(timeout=2.0)
            return {"detections": [{"marker": "old-cycle"}]}
        return {"detections": [{"marker": "new-cycle"}]}


class InferenceWorkerResetTests(unittest.TestCase):
    def test_result_from_previous_video_cycle_is_discarded(self):
        perception = _ControlledPerception()
        worker = InferenceWorker(perception)
        worker.start()
        try:
            self.assertTrue(worker.process_frame(1, b"old"))
            self.assertTrue(perception.first_started.wait(timeout=1.0))

            worker.reset_stream()
            perception.release_first.set()
            self._wait_until(lambda: not worker.busy)
            self.assertIsNone(worker.get_result())

            self.assertTrue(worker.process_frame(2, b"new"))
            result = self._wait_for_result(worker)
            self.assertEqual(result[0], 2)
            self.assertEqual(result[1][0]["marker"], "new-cycle")
        finally:
            perception.release_first.set()
            worker.running = False
            worker.join(timeout=2.0)

    def _wait_until(self, predicate, timeout=2.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.01)
        self.fail("condition was not reached before timeout")

    def _wait_for_result(self, worker, timeout=2.0):
        deadline = time.time() + timeout
        while time.time() < deadline:
            result = worker.get_result()
            if result is not None:
                return result
            time.sleep(0.01)
        self.fail("inference result was not produced before timeout")


class _DeviceQuery:
    def __init__(self, devices):
        self.devices = devices

    def all(self):
        return self.devices


class _DeviceDb:
    def __init__(self, devices):
        self.devices = devices

    def query(self, _model):
        return _DeviceQuery(self.devices)


class StreamManagerDeviceStatusTests(unittest.TestCase):
    @staticmethod
    def _device(device_id, status):
        return SimpleNamespace(
            id=device_id,
            name=device_id,
            status=status,
            video_path=f"{device_id}.mp4",
            ai_enabled=True,
            model_type="2d",
        )

    def test_only_online_devices_are_loaded(self):
        manager = StreamManager()
        devices = manager._load_devices(_DeviceDb([
            self._device("online", "online"),
            self._device("offline", "offline"),
            self._device("maintenance", "maintenance"),
        ]))

        self.assertEqual([item["cam_id"] for item in devices], ["online"])
        self.assertEqual(manager._last_loaded_device_count, 3)

    def test_offline_devices_do_not_enable_default_demo_streams(self):
        manager = StreamManager()
        manager._default_devices = Mock(return_value=[{"cam_id": "demo"}])
        manager._start_device_stream = Mock()

        manager.start(_DeviceDb([self._device("offline", "offline")]))

        manager._default_devices.assert_not_called()
        manager._start_device_stream.assert_not_called()
        manager.running = False


if __name__ == "__main__":
    unittest.main()
