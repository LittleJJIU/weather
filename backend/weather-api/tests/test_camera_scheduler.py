import copy
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pydantic import ValidationError
from app.core import scheduling_settings as configuration
from app.core.scheduling_settings import CameraSchedule, SchedulingSettings
from app.core.camera_scheduler import CameraScheduler, CapacityEstimator, allocate_rates
from app.core.camera_scheduler import CameraFrame


def wait_until(predicate, seconds=2):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.005)
    raise AssertionError("operation did not complete")


class AllocationTests(unittest.TestCase):
    def test_camera_count_reallocates_without_exceeding_budget_or_target(self):
        for count, expected in [(3, 4), (4, 3), (6, 2), (8, 1.5)]:
            profiles = {str(i): CameraSchedule() for i in range(count)}
            rates = allocate_rates(profiles, 12)
            self.assertAlmostEqual(sum(rates.values()), 12)
            self.assertTrue(all(abs(value - expected) < 1e-6 for value in rates.values()))
        self.assertEqual(allocate_rates({"one": CameraSchedule(target_fps=4)}, 100), {"one": 4})

    def test_automatic_camera_targets_can_use_more_than_four_fps(self):
        self.assertEqual(allocate_rates({str(i): CameraSchedule() for i in range(3)}, 60),
                         {'0': 20, '1': 20, '2': 20})

    def test_ready_camera_borrows_idle_share_but_still_respects_explicit_limits(self):
        for cap, expected in [(None, 'A'), (4, None)]:
            policy = SchedulingSettings(target_fps=cap)
            scheduler = CameraScheduler(lambda: policy, clock=lambda: 100)
            scheduler.estimator.budget = 60
            for key in ['A', 'B', 'C']:
                camera = scheduler.register(key, lambda jpeg: {'detections': []})
                camera.last_seen, camera.last_started = 100, 99.96
                if key == 'A':
                    camera.pending = CameraFrame(1, 0, 100, 100, b'latest')
            selected = scheduler._pick(100, policy)
            self.assertEqual(selected[0] if selected else None, expected)
            if selected:
                self.assertEqual(scheduler.next_dispatch, 100)

    def test_explicit_total_limit_still_paces_requests_in_automatic_mode(self):
        policy = SchedulingSettings(total_fps_limit=10)
        scheduler = CameraScheduler(lambda: policy, clock=lambda: 100)
        camera = scheduler.register('A', lambda jpeg: {'detections': []})
        camera.last_seen = 100
        camera.pending = CameraFrame(1, 0, 100, 100, b'latest')
        self.assertIsNotNone(scheduler._pick(100, policy))
        self.assertAlmostEqual(scheduler.next_dispatch, 100.1)

    def test_weight_applies_only_after_baseline_and_redistributes_capped_share(self):
        profiles = {"important": CameraSchedule(min_fps=2, target_fps=3, weight=5),
                    "other": CameraSchedule(min_fps=2, target_fps=8)}
        self.assertEqual(allocate_rates(profiles, 10), {"important": 3, "other": 7})
        self.assertEqual(allocate_rates(profiles, 2), {"important": 1, "other": 1})

    def test_cost_estimate_excludes_idle_and_warmup_and_recovers_slowly(self):
        estimator = CapacityEstimator()
        estimator.observe(10, 100, warmup=True)
        self.assertEqual(estimator.samples, 0)
        for now in [101, 1000, 10000]:
            estimator.observe(.05, now)
        self.assertAlmostEqual(estimator.budget, 20)
        estimator.observe(1, 10001)
        self.assertLess(estimator.budget, 5)
        before = estimator.budget
        estimator.observe(.001, 10001.1)
        self.assertEqual(estimator.budget, before)
        estimator.observe(.001, 10001.6)
        self.assertLessEqual(estimator.budget, before * 1.5)
        self.assertGreater(estimator.budget, before)

    def test_policy_validates_nan_order_manual_budget_and_persists_atomically(self):
        for payload in [{"min_fps": 5, "target_fps": 2}, {"target_fps": float("nan")},
                        {"automatic": False}, {"total_fps_limit": float("inf")}, {"unexpected": True}]:
            with self.assertRaises(ValidationError):
                SchedulingSettings.parse_obj(payload)
        saved = copy.deepcopy(configuration._settings)
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(
                configuration, "CONFIG_FILE", Path(directory) / "policy.json"
            ):
                policy = SchedulingSettings(total_fps_limit=12, cameras={"A": CameraSchedule(weight=2)})
                configuration.update_scheduling_settings(policy.dict())
                configuration._settings = None
                restored = configuration.get_scheduling_settings()
                self.assertEqual(restored.total_fps_limit, 12)
                self.assertEqual(restored.cameras["A"].weight, 2)
                configuration.remove_scheduling_override('A')
                self.assertNotIn('A', configuration.get_scheduling_settings().cameras)
        finally:
            configuration._settings = saved

    def test_only_legacy_automatic_default_is_upgraded_and_explicit_limits_survive(self):
        saved = configuration._settings
        try:
            with tempfile.TemporaryDirectory() as directory, patch.object(
                configuration, 'CONFIG_FILE', Path(directory) / 'policy.json'
            ):
                cases = [
                    ({'target_fps': 4, 'total_fps_limit': 20,
                      'cameras': {'A': {'target_fps': 4}}}, None),
                    ({'policy_version': 2, 'target_fps': 4}, 4),
                    ({'automatic': False, 'total_fps_limit': 12, 'target_fps': 4}, 4),
                    ({'target_fps': 8}, 8),
                ]
                for payload, expected in cases:
                    configuration.CONFIG_FILE.write_text(json.dumps(payload), encoding='utf-8')
                    configuration._settings = None
                    restored = configuration.get_scheduling_settings()
                    self.assertEqual(restored.target_fps, expected)
                    if 'cameras' in payload:
                        self.assertEqual(restored.total_fps_limit, 20)
                        self.assertEqual(restored.cameras['A'].target_fps, 4)
                configuration.CONFIG_FILE.write_text('[]', encoding='utf-8')
                configuration._settings = None
                self.assertIsNone(configuration.get_scheduling_settings().target_fps)
        finally:
            configuration._settings = saved


class SchedulerTests(unittest.TestCase):
    def setUp(self):
        self.policy = SchedulingSettings(automatic=False, total_fps_limit=120, min_fps=30, target_fps=30)
        self.scheduler = CameraScheduler(lambda: self.policy)
        self.scheduler.start()

    def tearDown(self):
        self.scheduler.stop()

    def test_newest_pending_replaces_old_and_other_camera_is_not_starved(self):
        entered, release = threading.Event(), threading.Event()
        calls = []
        def handler(jpeg):
            calls.append(jpeg)
            if jpeg == b"A1":
                entered.set()
                release.wait(1)
            return {"detections": [{"value": jpeg.decode()}]}
        a = self.scheduler.register("A", handler)
        b = self.scheduler.register("B", handler)
        try:
            self.scheduler.submit("A", a, 1, b"A1", captured_at=123.)
            self.assertTrue(entered.wait(1))
            self.scheduler.submit("A", a, 2, b"A2")
            self.scheduler.submit("A", a, 3, b"A3")
            self.scheduler.submit("B", b, 1, b"B1")
            self.assertEqual(a.pending.frame_id, 3)
            release.set()
            wait_until(lambda: len(calls) == 3)
            self.assertEqual(calls, [b"A1", b"B1", b"A3"])
            self.assertEqual(a.replaced, 1)
        finally:
            release.set()

    def test_removed_readded_and_reset_camera_cannot_receive_old_result(self):
        entered, release = threading.Event(), threading.Event()
        closed = []
        def handler(jpeg):
            entered.set(); release.wait(1)
            return {"detections": [{"old": True}]}
        old = self.scheduler.register("A", handler, lambda: closed.append("old"))
        try:
            self.scheduler.submit("A", old, 1, b"old")
            self.assertTrue(entered.wait(1))
            new = self.scheduler.register("A", lambda jpeg: {"detections": []})
            self.scheduler.submit("A", new, 2, b"new")
            release.set()
            wait_until(lambda: new.result is not None)
            self.assertIsNone(old.result)
            self.assertEqual(closed, ["old"])
            self.assertEqual(new.result.frame.frame_id, 2)
            self.scheduler.reset(new, enabled=False)
            self.assertIsNone(self.scheduler.take_result(new))
            self.assertEqual(self.scheduler.snapshot()["active_cameras"], 0)
        finally:
            release.set()

    def test_failed_detection_is_not_a_valid_empty_observation_and_backs_off(self):
        camera = self.scheduler.register("A", lambda jpeg: {"detections": [], "status": "timeout"})
        self.scheduler.submit("A", camera, 1, b"a")
        wait_until(lambda: camera.result is not None)
        result = self.scheduler.take_result(camera)
        self.assertEqual(result.status, "timeout")
        self.assertEqual(camera.successes, 0)
        self.assertEqual(camera.errors, 1)
        self.assertGreater(self.scheduler.snapshot()["retry_after_seconds"], 0)

    def test_invalid_handler_payload_does_not_terminate_shared_scheduler(self):
        bad = self.scheduler.register("bad", lambda jpeg: [])
        self.scheduler.submit("bad", bad, 1, b'a')
        wait_until(lambda: bad.result is not None)
        self.assertEqual(self.scheduler.take_result(bad).status, 'error')
        good = self.scheduler.register("good", lambda jpeg: {'detections': []})
        self.scheduler.submit("good", good, 2, b'b')
        wait_until(lambda: good.result is not None)
        self.assertEqual(good.result.status, 'ok')

    def test_successful_empty_observation_keeps_capture_time(self):
        camera = self.scheduler.register("A", lambda jpeg: {"detections": []})
        self.scheduler.submit("A", camera, 7, b"a", captured_at=111.)
        wait_until(lambda: camera.result is not None)
        result = self.scheduler.take_result(camera)
        self.assertEqual(result.status, "ok")
        self.assertEqual(result.frame.captured_at, 111.)
        self.assertEqual(result.detections, [])
        self.assertEqual(camera.successes, 1)

    def test_consumption_checks_age_and_disabled_source_releases_allocation(self):
        camera = self.scheduler.register("A", lambda jpeg: {"detections": []})
        self.scheduler.submit("A", camera, 1, b"a")
        wait_until(lambda: camera.result is not None)
        with patch.object(self.scheduler, "clock", return_value=time.monotonic() + 3):
            result = self.scheduler.take_result(camera)
            self.assertEqual(result.status, "stale")
            self.assertEqual(self.scheduler.snapshot()["active_cameras"], 0)

    def test_source_rate_caps_allocation_and_reports_unmet_baseline(self):
        camera = self.scheduler.register("A", lambda jpeg: {"detections": []})
        camera.source_fps = 8
        self.scheduler.submit("A", camera, 1, b'a')
        snapshot = self.scheduler.snapshot()
        self.assertEqual(snapshot['cameras'][0]['target_fps'], 8)
        self.assertTrue(snapshot['cameras'][0]['degraded'])

    def test_automatic_policy_follows_sources_and_redistributes_spare_capacity(self):
        self.policy = SchedulingSettings()
        with self.scheduler.condition:
            self.scheduler.estimator.budget = 60
            for index, source in enumerate([5, 30, 30]):
                camera = self.scheduler.register(str(index), lambda jpeg: {'detections': []})
                camera.source_fps = source
                camera.last_seen = self.scheduler.clock()
            snapshot = self.scheduler.snapshot()
        self.assertEqual([row['target_fps'] for row in snapshot['cameras']], [5, 27.5, 27.5])
        self.assertEqual(snapshot['allocated_total_fps'], 60)

    def test_scheduler_is_serial_and_has_one_slot_per_camera(self):
        entered, release = threading.Event(), threading.Event()
        def handler(jpeg):
            entered.set(); release.wait(1)
            return {"detections": []}
        cameras = [self.scheduler.register(str(i), handler) for i in range(4)]
        try:
            self.scheduler.submit("0", cameras[0], 0, b"a")
            self.assertTrue(entered.wait(1))
            for frame_id in range(20):
                for index, camera in enumerate(cameras):
                    self.scheduler.submit(str(index), camera, frame_id, b"latest")
            self.assertEqual(sum(camera.pending is not None for camera in cameras), 4)
            self.assertEqual(self.scheduler.snapshot()["inflight"], 1)
        finally:
            release.set()


if __name__ == "__main__":
    unittest.main()
