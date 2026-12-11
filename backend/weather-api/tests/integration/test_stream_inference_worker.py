import sys
import base64
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np
import cv2

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.streamer import InferenceWorker, StreamManager
from app.core import streamer
from app.core.camera_scheduler import CameraScheduler
from app.core.scheduling_settings import SchedulingSettings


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
        manager.scheduler.stop()


class CameraLoopSchedulingTests(unittest.TestCase):
    def run_camera(self, outcome, overlay=None, retained_unobserved=False):
        class Capture:
            count = 0
            def get(self, _property): return 100
            def read(self):
                self.count += 1
                return True, np.full((24, 32, 3), self.count * 10, dtype=np.uint8)
            def grab(self): pass
            def release(self): pass
        class Perception:
            def process_single_frame(self, *args, **kwargs):
                time.sleep(.012)
                return {"status": outcome, "detections": []}
        manager = StreamManager()
        manager.scheduler = CameraScheduler(lambda: SchedulingSettings(
            automatic=False, total_fps_limit=120, min_fps=30, target_fps=30))
        manager.running = True
        manager.scheduler.start()
        cap = Capture()
        manager.streams['A'] = cap
        manager.stream_info['A'] = {'name': 'A', 'ai_enabled': True}
        rules, tracker, recorder = Mock(), Mock(), Mock()
        recorder.pre_roll_ready.return_value = True
        tracker.name = 'fake'
        tracker.update.return_value = [{'track_id': 99, 'observed': False}] if retained_unobserved else []
        rules.update.return_value = []
        rules.get_global_stats.return_value = {
            'current_count': 3, 'today_flow': 5, 'avg_speed': 0, 'congestion': 0,
            'violations': 0, 'active_alerts': 0, 'stopped_count': 0, 'stopped_ratio': 0,
            'traffic_state': '畅通', 'analytics_configured': True,
        }
        payloads, submitted = [], {}
        original_submit = InferenceWorker.process_frame
        def submit(worker, frame_id, jpeg, captured_at=None):
            submitted[frame_id] = captured_at
            return original_submit(worker, frame_id, jpeg, captured_at)
        def broadcast(payload):
            payloads.append(payload)
            if len(payloads) >= 15: manager.running = False
        manager._broadcast_safe = broadcast
        try:
            with patch.dict('os.environ', {'STREAM_FPS': '100'}), patch.object(streamer, 'DEMO_MODE', False), patch.object(
                streamer, 'PerceptionEngine', Perception
            ), patch.object(streamer, 'create_tracker', return_value=tracker), patch.object(
                streamer, 'AnomalyDetector', return_value=rules
            ), patch.object(streamer, 'EventClipRecorder', return_value=recorder), patch.object(
                streamer, 'get_detection_profile', return_value={
                    'inference_classes': ['car'], 'analytics_classes': ['car'], 'class_thresholds': {'car': .25}}
            ), patch.object(streamer, 'get_camera_rules', return_value={'updated_at': None}), patch.object(
                InferenceWorker, 'process_frame', submit
            ), patch.object(streamer, 'PreviewOverlay', return_value=overlay or streamer.PreviewOverlay()
            ):
                manager._camera_worker('A', cap)
        finally:
            manager.running = False
            manager.scheduler.stop()
        return rules, tracker, payloads, submitted

    def test_success_uses_capture_time_and_preview_continues_between_detections(self):
        rules, tracker, payloads, submitted = self.run_camera('ok')
        self.assertGreater(rules.update.call_count, 0)
        self.assertLess(rules.update.call_count, len(payloads))
        for call in rules.update.call_args_list:
            self.assertIn(call.args[1], submitted.values())
        self.assertTrue(any(item['inference_status'] == 'ok' for item in payloads))
        self.assertTrue(all(item['image'].startswith('data:image/jpeg;base64,') for item in payloads))
        # A delayed detection must never replace the newer displayed source frame.
        means = [cv2.imdecode(np.frombuffer(base64.b64decode(item['image'].split(',')[1]), np.uint8),
                              cv2.IMREAD_COLOR).mean() for item in payloads]
        np.testing.assert_allclose(means, list(range(10, 160, 10)), atol=2)
        self.assertTrue(all(new > old for old, new in zip(means, means[1:])))
        self.assertTrue(all(item['detections_updated'] for item in payloads))

    def test_timeout_is_not_passed_to_tracker_or_rules_as_zero_vehicles(self):
        rules, tracker, payloads, submitted = self.run_camera('timeout')
        rules.update.assert_not_called()
        tracker.update.assert_not_called()
        self.assertTrue(all(item['stats']['data_status'] != 'ok' for item in payloads))

    def test_preview_failure_does_not_interrupt_real_event_observations(self):
        overlay = Mock()
        overlay.render.side_effect = RuntimeError('synthetic display failure')
        with self.assertLogs(streamer.logger, level='WARNING'):
            rules, tracker, payloads, submitted = self.run_camera('ok', overlay=overlay)
        self.assertGreater(rules.update.call_count, 0)
        self.assertTrue(any(item['inference_status'] == 'ok' for item in payloads))
        self.assertTrue(all(item['detections'] == [] for item in payloads))

    def test_retained_fallback_positions_are_not_real_observations_for_event_rules(self):
        rules, tracker, payloads, submitted = self.run_camera('ok', retained_unobserved=True)
        self.assertGreater(tracker.update.call_count, 0)
        self.assertGreater(rules.update.call_count, 0)
        self.assertTrue(all(call.args[0] == [] for call in rules.update.call_args_list))


if __name__ == "__main__":
    unittest.main()
