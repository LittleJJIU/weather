import copy
import sys
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core.event_types import (
    ILLEGAL_PARKING,
    VIOLATION_EVENT_TITLES,
    VIOLATION_TITLES,
)
from app.core.rules import AnomalyDetector, anomaly_config
from app.core.tracker import ByteTrackTracker, SimpleTracker
from app.api.v1.events import _event_response


class EventDefinitionTests(unittest.TestCase):
    def test_violation_catalog_contains_exactly_four_types(self):
        self.assertEqual(
            VIOLATION_TITLES,
            ("超速行驶", "逆行", "违规变道", "违规停车"),
        )

    def test_parking_rule_creates_parking_event(self):
        original_config = copy.deepcopy(anomaly_config)
        detection = {
            "track_id": 1,
            "class": "car",
            "bbox": [100, 100, 180, 180],
        }
        lane_rules = {
            "regions": [{
                "id": "lane-1",
                "name": "test lane",
                "type": "lane",
                "enabled": True,
                "points": [
                    {"x": 0.0, "y": 0.0},
                    {"x": 1.0, "y": 0.0},
                    {"x": 1.0, "y": 1.0},
                    {"x": 0.0, "y": 1.0},
                ],
            }],
            "lines": [],
        }
        try:
            anomaly_config.update({
                "enabled": True,
                "detect_speeding": False,
                "detect_wrong_way": False,
                "detect_parking": True,
                "detect_congestion": False,
                "parking_limit": 1.0,
            })
            with patch("app.core.rules.get_camera_rules", return_value=lane_rules), patch(
                    "app.core.detection_settings.get_detection_profile",
                    return_value={"analytics_classes": ["car"]},
            ):
                detector = AnomalyDetector(device_id="test-camera")
                detector._update_stats = lambda *args, **kwargs: None
                self.assertEqual(detector.update([detection], 100.0), [])
                events = detector.update([detection], 102.0)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].title, VIOLATION_EVENT_TITLES[ILLEGAL_PARKING])
            self.assertEqual(events[0].meta_data["event_code"], ILLEGAL_PARKING)
            self.assertEqual(detector.stats_counters["违规变道"], 0)
            self.assertEqual(detector.stats_counters["违规停车"], 1)
        finally:
            anomaly_config.clear()
            anomaly_config.update(original_config)

    def test_legacy_parking_row_is_exposed_as_parking(self):
        row = SimpleNamespace(
            id=7,
            device_id="test-camera",
            type="warning",
            title="违规变道",
            description="车辆长时间停滞（超过 30 秒）",
            snapshot_path=None,
            video_path=None,
            meta_data=None,
            timestamp=datetime.now(),
            status="pending",
        )

        response = _event_response(row)

        self.assertEqual(response.title, "违规停车")
        self.assertEqual(response.meta_data["event_code"], ILLEGAL_PARKING)

    def test_parking_event_survives_weak_match_and_short_missed_detection_with_same_id(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        lane = {'id': 'lane', 'type': 'lane', 'enabled': True, 'points': [
            {'x': 0, 'y': 0}, {'x': 1, 'y': 0}, {'x': 1, 'y': 1}, {'x': 0, 'y': 1}]}
        policy = {'enabled': True, 'detect_speeding': False, 'detect_wrong_way': False,
                  'detect_lane_change': False, 'detect_parking': True, 'detect_congestion': False,
                  'parking_limit': 1, 'trigger_cooldown': 5}
        with patch.dict(anomaly_config, policy), patch('app.core.rules.get_camera_rules', return_value={
            'regions': [lane], 'lines': []
        }), patch('app.core.detection_settings.get_detection_profile', return_value={'analytics_classes': ['car']}):
            tracker = ByteTrackTracker()
            detector = AnomalyDetector(device_id='synthetic-tracking-event')
            detector._update_stats = lambda *args, **kwargs: None
            events, ids = [], []
            for timestamp, score in [(100, .9), (100.1, .18), (100.2, None), (102.2, .9)]:
                raw = [] if score is None else [dict(ByteTrackAdapterTests._detection([100, 100, 180, 180]),
                    score=score, conf=score, tracking_only=score < .25)]
                observed = tracker.update(raw, frame)
                ids.extend(item['track_id'] for item in observed)
                if score is None:
                    detector.last_cleanup = 0  # A cleanup tick coincides with a short miss.
                events.extend(detector.update(observed, timestamp))
            self.assertEqual(len(set(ids)), 1)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0].title, VIOLATION_EVENT_TITLES[ILLEGAL_PARKING])


class ByteTrackAdapterTests(unittest.TestCase):
    def test_track_ids_are_scoped_per_camera_tracker(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        first_camera = ByteTrackTracker()
        second_camera = ByteTrackTracker()

        first_id = first_camera.update(
            [self._detection([10, 10, 50, 50])], frame
        )[0]["track_id"]
        second_id = second_camera.update(
            [self._detection([200, 100, 240, 140])], frame
        )[0]["track_id"]

        self.assertEqual(first_id, 1)
        self.assertEqual(second_id, 1)

    def test_track_id_survives_motion_and_one_missed_frame(self):
        tracker = ByteTrackTracker(track_buffer=5)
        frame = np.zeros((360, 640, 3), dtype=np.uint8)

        first = tracker.update([self._detection([100, 100, 180, 180])], frame)
        self.assertEqual(len(first), 1)
        track_id = first[0]["track_id"]

        second = tracker.update([self._detection([106, 100, 186, 180])], frame)
        self.assertEqual(second[0]["track_id"], track_id)

        self.assertEqual(tracker.update([], frame), [])
        recovered = tracker.update([self._detection([118, 100, 198, 180])], frame)
        self.assertEqual(recovered[0]["track_id"], track_id)

    def test_single_label_change_does_not_change_stable_track_class(self):
        tracker = SimpleTracker(max_lost=3)
        first = tracker.update([self._detection([100, 100, 180, 180])])[0]
        latest = first
        for index in range(1, 9):
            changed = self._detection([100 + index * 4, 100, 180 + index * 4, 180])
            if index % 2:
                changed.update({
                    "class_id": 6,
                    "class": "truck",
                    "class_name": "truck",
                    "label": "truck",
                })
            latest = tracker.update([changed])[0]
            self.assertEqual(latest["track_id"], first["track_id"])
            self.assertEqual(latest["class"], "car")

    def test_weak_candidate_maintains_existing_id_but_cannot_create_track(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        weak = dict(self._detection([104, 100, 184, 180]), score=.18, conf=.18, tracking_only=True)
        self.assertEqual(ByteTrackTracker().update([weak], frame), [])
        tracker = ByteTrackTracker()
        first = tracker.update([self._detection([100, 100, 180, 180])], frame)[0]
        unrelated = dict(weak, bbox=[400, 100, 480, 180], box=[400, 100, 480, 180])
        second = tracker.update([weak, unrelated], frame)
        self.assertEqual(len(second), 1)
        self.assertEqual(second[0]['track_id'], first['track_id'])
        self.assertEqual(second[0]['score'], .18)
        self.assertTrue(second[0]['tracking_confirmed'])
        self.assertEqual(second[0]['observed_bbox'], [104, 100, 184, 180])

    def test_candidate_below_custom_user_threshold_cannot_initialize_track_even_above_global_high(self):
        frame = np.zeros((360, 640, 3), dtype=np.uint8)
        candidate = dict(self._detection([100, 100, 180, 180]), score=.4, conf=.4, tracking_only=True)
        tracker = ByteTrackTracker()
        self.assertEqual(tracker.update([candidate], frame), [])
        # A later strong detection can create and confirm a real track.
        high = dict(candidate, score=.9, conf=.9, tracking_only=False)
        tracker.update([high], frame)
        confirmed = tracker.update([high], frame)
        self.assertEqual(len(confirmed), 1)

    def test_simple_tracker_marks_retained_unobserved_positions(self):
        tracker = SimpleTracker(max_lost=3)
        first = tracker.update([self._detection([100, 100, 180, 180])])[0]
        missing = tracker.update([])[0]
        self.assertEqual(missing['track_id'], first['track_id'])
        self.assertFalse(missing['observed'])

    @staticmethod
    def _detection(bbox):
        return {
            "bbox": bbox,
            "box": bbox,
            "score": 0.9,
            "conf": 0.9,
            "class_id": 2,
            "class": "car",
            "class_name": "car",
            "label": "car",
        }


if __name__ == "__main__":
    unittest.main()
