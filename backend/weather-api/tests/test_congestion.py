import copy
import asyncio
import json
import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch

from pydantic import ValidationError

from app.core.congestion import CongestionMonitor
from app.core.rules import AnomalyDetector, anomaly_config
from app.core.event_types import CONGESTION_WARNING, WRONG_WAY
from app.core.camera_rules import normalise_camera_rules
from app.api.v1.settings import AnomalySettings, CameraRulesUpdate
from app.api.v1 import settings as settings_api


LANE = {"id": "lane", "type": "lane", "enabled": True,
        "points": [{"x": 0, "y": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 1}, {"x": 0, "y": 1}]}


def tracks_at(now, moving=False, boxes=None):
    boxes = boxes or [[0, 10, 50, 90], [50, 10, 100, 90]]
    tracks = {}
    for tid, box in enumerate(boxes):
        x, y = (box[0] + box[2]) / 200, box[3] / 100
        tracks[tid] = {"bbox": box, "norm_point": (x, y),
                       "anchor_history": [(now - 1, x, y - .4 if moving else y), (now, x, y)]}
    return tracks


class CongestionMonitorTests(unittest.TestCase):
    def feed(self, monitor, now, moving=False, settings=None, scene="road", boxes=None, lanes=None):
        tracks = tracks_at(now, moving, boxes)
        return monitor.update(tracks, set(tracks), lanes or [LANE], (100, 100), now, settings or {}, scene)

    def test_dense_moving_traffic_is_not_congestion(self):
        monitor = CongestionMonitor()
        for now in range(70):
            result = self.feed(monitor, now, moving=True)
        self.assertGreater(result["occupancy"], .7)
        self.assertEqual(result["slow_ratio"], 0)
        self.assertEqual(result["traffic_state"], "畅通")

    def test_continuous_queue_requires_dwell_and_recovery_requires_clear_window(self):
        monitor = CongestionMonitor()
        for now in range(30):
            self.assertNotEqual(self.feed(monitor, now)["traffic_state"], "拥堵")
        self.assertEqual(self.feed(monitor, 30)["traffic_state"], "拥堵")
        for now in range(31, 41):
            self.assertEqual(self.feed(monitor, now, moving=True)["traffic_state"], "拥堵")
        self.assertEqual(self.feed(monitor, 41, moving=True)["traffic_state"], "畅通")

    def test_intersection_normal_queue_has_longer_dwell(self):
        monitor = CongestionMonitor()
        for now in range(121):
            result = self.feed(monitor, now, scene="signalized")
            self.assertNotEqual(result["traffic_state"], "拥堵")
        self.assertEqual(self.feed(monitor, 121, moving=True, scene="signalized")["traffic_state"], "畅通")
        for now in range(122, 303):
            result = self.feed(monitor, now, scene="signalized")
        self.assertEqual(result["traffic_state"], "拥堵")

    def test_transient_queue_and_inference_gap_do_not_accumulate_dwell(self):
        monitor = CongestionMonitor()
        for now in range(29):
            self.feed(monitor, now)
        self.feed(monitor, 29, moving=True)
        self.assertNotEqual(self.feed(monitor, 30)["traffic_state"], "拥堵")
        self.assertNotEqual(self.feed(monitor, 80)["traffic_state"], "拥堵")

    def test_overlapping_boxes_use_union_and_single_vehicle_is_not_a_queue(self):
        monitor = CongestionMonitor()
        result = self.feed(monitor, 0, boxes=[[0, 0, 50, 100], [0, 0, 50, 100]])
        self.assertAlmostEqual(result["occupancy"], .5, places=2)
        monitor = CongestionMonitor()
        for now in range(40):
            result = self.feed(monitor, now, boxes=[[0, 0, 100, 100]])
        self.assertEqual(result["traffic_state"], "畅通")
        self.assertEqual(result["score"], 0)

    def test_new_detections_are_not_treated_as_stopped(self):
        monitor = CongestionMonitor()
        for now in range(40):
            tracks = tracks_at(now)
            for track in tracks.values():
                track["anchor_history"] = [(now, *track["norm_point"])]
            result = monitor.update(tracks, set(tracks), [LANE], (100, 100), now, {})
        self.assertEqual(result["slow_ratio"], 0)
        self.assertEqual(result["traffic_state"], "畅通")

    def test_lane_evaluations_do_not_dilute_one_congested_lane(self):
        narrow = {**LANE, "points": [{"x": 0, "y": 0}, {"x": .2, "y": 0}, {"x": .2, "y": 1}, {"x": 0, "y": 1}]}
        other = {**LANE, "id": "other", "points": [{"x": .3, "y": 0}, {"x": 1, "y": 0}, {"x": 1, "y": 1}, {"x": .3, "y": 1}]}
        monitor = CongestionMonitor()
        for now in range(31):
            result = self.feed(monitor, now, boxes=[[0, 10, 10, 90], [10, 10, 20, 90]], lanes=[narrow, other])
        self.assertEqual(result["congested_lane_ids"], ["lane"])
        self.assertGreater(result["occupancy"], .7)


class CongestionIntegrationTests(unittest.TestCase):
    def setUp(self):
        self.original = copy.deepcopy(anomaly_config)

    def tearDown(self):
        anomaly_config.clear()
        anomaly_config.update(self.original)

    def test_one_continuous_queue_produces_one_event_with_evidence_metrics(self):
        anomaly_config.update(enabled=True, detect_congestion=True, detect_parking=False, detect_wrong_way=False,
                              detect_speeding=False, congestion_confirm_seconds=3, trigger_cooldown=600)
        with patch('app.core.rules.get_camera_rules', return_value={"regions": [LANE], "lines": [], "traffic_scene": "road"}), \
             patch('app.core.detection_settings.get_detection_profile', return_value={"analytics_classes": ["car"]}):
            detector = AnomalyDetector('test-queue')
            detector._update_stats = lambda *args, **kwargs: None
            events = []
            for now in range(100, 110):
                detections = [{"track_id": i, "class": "car", "bbox": box}
                              for i, box in enumerate([[0, 10, 50, 90], [50, 10, 100, 90]])]
                events.extend(detector.update(detections, now, (100, 100)))
        congestion = [e for e in events if e.meta_data.get('event_code') == CONGESTION_WARNING]
        self.assertEqual(len(congestion), 1)
        self.assertEqual(congestion[0].meta_data['stats']['congestion']['scene'], 'road')
        self.assertGreater(congestion[0].meta_data['stats']['congestion']['occupancy'], .7)

    def test_long_cooldown_does_not_merge_unrelated_later_tracks(self):
        detector = AnomalyDetector('test-cooldown')
        detector.trigger_cooldown = 3600
        first = detector._trigger(1, 'danger', 'wrong way', 'test', 100, bbox=[10, 10, 50, 80], event_code=WRONG_WAY)
        detector._expire_inactive_violations(110)
        another = detector._trigger(2, 'danger', 'wrong way', 'test', 110, bbox=[10, 10, 50, 80], event_code=WRONG_WAY)
        repeated = detector._trigger(1, 'danger', 'wrong way', 'test', 120, bbox=[200, 10, 250, 80], event_code=WRONG_WAY)
        self.assertIsNotNone(first)
        self.assertIsNotNone(another)
        self.assertIsNone(repeated)

    def test_settings_accept_long_cooldown_and_reject_invalid_numbers(self):
        self.assertEqual(AnomalySettings(trigger_cooldown=86400).trigger_cooldown, 86400)
        for value in [0, -1, 86401, float('inf'), float('nan')]:
            with self.subTest(value=value), self.assertRaises(ValidationError):
                AnomalySettings(trigger_cooldown=value)
        with self.assertRaises(ValidationError):
            AnomalySettings(congestion_occupancy_percent=101)

    def test_camera_scene_round_trip_and_legacy_default(self):
        self.assertEqual(normalise_camera_rules('a', {})['traffic_scene'], 'road')
        self.assertEqual(normalise_camera_rules('a', {'traffic_scene': 'signalized'})['traffic_scene'], 'signalized')
        self.assertEqual(CameraRulesUpdate(traffic_scene='signalized').traffic_scene, 'signalized')
        with self.assertRaises(ValidationError):
            CameraRulesUpdate(traffic_scene='invalid')

    def test_anomaly_settings_save_long_cooldown_and_new_parameters(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / 'anomaly_config.json'
            with patch.object(settings_api, '_CONFIG_FILE', path):
                asyncio.run(settings_api.update_anomaly_settings(AnomalySettings(
                    trigger_cooldown=600, congestion_occupancy_percent=40,
                    congestion_intersection_seconds=240)))
            saved = json.loads(path.read_text('utf-8'))
            self.assertEqual(saved['trigger_cooldown'], 600)
            self.assertEqual(saved['congestion_occupancy_percent'], 40)
            self.assertEqual(saved['congestion_intersection_seconds'], 240)


if __name__ == '__main__':
    unittest.main()
