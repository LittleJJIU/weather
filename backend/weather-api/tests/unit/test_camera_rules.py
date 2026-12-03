import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.core import camera_rules
from app.core.camera_rules import (
    get_camera_rules,
    lane_direction_for_id,
    point_in_polygon,
    update_camera_rules,
)
from app.core.event_types import (
    ILLEGAL_LANE_CHANGE,
    ILLEGAL_PARKING,
    VIOLATION_EVENT_TITLES,
    WRONG_WAY,
)
from app.core.rules import AnomalyDetector, anomaly_config


def _polygon(shape_id, shape_type, points):
    return {
        "id": shape_id,
        "name": shape_id,
        "type": shape_type,
        "points": [{"x": x, "y": y} for x, y in points],
        "enabled": True,
    }


class CameraRulePersistenceTests(unittest.TestCase):
    def test_rules_are_normalised_and_restored_from_disk(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            config_path = Path(temp_dir) / "camera_rules.json"
            payload = {
                "traffic_scene": "signalized",
                "regions": [
                    _polygon("lane-1", "lane", [(0, 0), (1, 0), (1, 1), (0, 1)]),
                ],
                "lines": [{
                    "id": "direction-1",
                    "name": "direction-1",
                    "type": "lane_direction",
                    "lane_id": "lane-1",
                    "points": [{"x": 0.5, "y": 0.8}, {"x": 0.5, "y": 0.2}],
                    "enabled": True,
                }],
            }
            with patch.object(camera_rules, "CONFIG_FILE", config_path):
                camera_rules._configs = None
                saved = update_camera_rules("camera-a", payload)
                self.assertEqual(saved["version"], 2)
                self.assertEqual([item["id"] for item in saved["regions"]], ["lane-1"])
                camera_rules._configs = None
                restored = get_camera_rules("camera-a")
                camera_rules._configs = None

            self.assertEqual(restored["device_id"], "camera-a")
            self.assertEqual(restored["traffic_scene"], "signalized")
            direction = lane_direction_for_id(restored, "lane-1")
            self.assertIsNotNone(direction)
            self.assertAlmostEqual(direction[0], 0.0)
            self.assertAlmostEqual(direction[1], -0.6)
            self.assertIsNotNone(restored["updated_at"])

    def test_point_in_polygon_distinguishes_inside_and_outside(self):
        square = _polygon(
            "square", "lane", [(0.1, 0.1), (0.9, 0.1), (0.9, 0.9), (0.1, 0.9)]
        )["points"]
        self.assertTrue(point_in_polygon((0.5, 0.5), square))
        self.assertFalse(point_in_polygon((0.95, 0.5), square))


class CameraRuleEngineTests(unittest.TestCase):
    def test_continuous_violation_does_not_retrigger_after_cooldown(self):
        detector = AnomalyDetector("camera-a")
        detector.trigger_cooldown = 2.0
        title = VIOLATION_EVENT_TITLES[WRONG_WAY]

        first = detector._trigger(
            7, "danger", title, "wrong way", 100.0, event_code=WRONG_WAY
        )
        repeated = detector._trigger(
            7, "danger", title, "wrong way", 110.0, event_code=WRONG_WAY
        )

        self.assertIsNotNone(first)
        self.assertIsNone(repeated)

        # Once the condition has remained false long enough, a later incident
        # from the same track may be reported again.
        detector._expire_inactive_violations(113.0)
        rearmed = detector._trigger(
            7, "danger", title, "wrong way", 113.0, event_code=WRONG_WAY
        )
        self.assertIsNotNone(rearmed)

    def test_track_id_change_keeps_one_spatially_continuous_incident(self):
        detector = AnomalyDetector("camera-a")
        detector.trigger_cooldown = 5.0
        title = VIOLATION_EVENT_TITLES[WRONG_WAY]

        first = detector._trigger(
            7,
            "danger",
            title,
            "wrong way",
            100.0,
            bbox=[100, 100, 180, 170],
            event_code=WRONG_WAY,
        )
        replacement_track = detector._trigger(
            99,
            "danger",
            title,
            "wrong way",
            101.0,
            bbox=[108, 102, 188, 172],
            event_code=WRONG_WAY,
        )
        other_vehicle = detector._trigger(
            100,
            "danger",
            title,
            "wrong way",
            101.0,
            bbox=[400, 100, 480, 170],
            event_code=WRONG_WAY,
        )

        self.assertIsNotNone(first)
        self.assertIsNone(replacement_track)
        self.assertIsNotNone(other_vehicle)

    def setUp(self):
        self.original_config = copy.deepcopy(anomaly_config)
        anomaly_config.update({
            "enabled": True,
            "detect_speeding": False,
            "detect_wrong_way": False,
            "detect_parking": False,
            "detect_congestion": False,
        })

    def tearDown(self):
        anomaly_config.clear()
        anomaly_config.update(self.original_config)

    @staticmethod
    def full_frame_lane_rules():
        return {
            "regions": [
                _polygon("lane", "lane", [(0, 0), (1, 0), (1, 1), (0, 1)])
            ],
            "lines": [{
                "id": "direction",
                "name": "direction",
                "type": "lane_direction",
                "lane_id": "lane",
                "points": [{"x": 0.5, "y": 0.8}, {"x": 0.5, "y": 0.2}],
                "enabled": True,
            }],
        }

    def test_camera_without_lane_region_does_not_enter_analytics(self):
        detector = AnomalyDetector("camera-a")
        detection = {
            "track_id": 1,
            "class": "car",
            "bbox": [100, 100, 180, 180],
        }
        with patch(
            "app.core.detection_settings.get_detection_profile",
            return_value={"analytics_classes": ["car"]},
        ), patch(
            "app.core.rules.get_camera_rules",
            return_value={"regions": [], "lines": []},
        ):
            emitted = detector.update([detection], 100.0)

        stats = detector.get_global_stats()
        self.assertEqual(emitted, [])
        self.assertEqual(detector.tracks, {})
        self.assertEqual(stats["current_count"], 0)
        self.assertEqual(stats["today_flow"], 0)
        self.assertFalse(stats["analytics_configured"])

    def test_lane_union_filters_detections_before_analytics(self):
        detector = AnomalyDetector("camera-a")
        detector._update_stats = lambda *args, **kwargs: None
        rules = {
            "regions": [
                _polygon("lane", "lane", [(0, 0), (0.5, 0), (0.5, 1), (0, 1)])
            ],
            "lines": [],
        }
        outside = {"track_id": 1, "class": "car", "bbox": [500, 100, 600, 200]}
        with patch(
            "app.core.detection_settings.get_detection_profile",
            return_value={"analytics_classes": ["car"]},
        ), patch("app.core.rules.get_camera_rules", return_value=rules):
            detector.update([outside], 100.0, frame_size=(640, 360))

        self.assertEqual(detector.current_vehicle_count, 0)
        self.assertNotIn(1, detector.tracks)

    def test_lane_direction_is_camera_specific(self):
        detector = AnomalyDetector("camera-a")
        detector.tracks[7] = {
            "history": [(float(i), 320.0, 260.0 - i * 20.0) for i in range(5)],
            "norm_point": (0.5, 0.5),
            "stable_lane_id": "lane",
        }
        rules = {
            "regions": [
                _polygon("lane", "lane", [(0, 0), (1, 0), (1, 1), (0, 1)]),
            ],
            "lines": [{
                "id": "direction",
                "name": "direction",
                "type": "lane_direction",
                "lane_id": "lane",
                "points": [{"x": 0.5, "y": 0.2}, {"x": 0.5, "y": 0.8}],
                "enabled": True,
            }],
        }

        self.assertTrue(detector._check_wrong_way(7, rules, (640, 360)))

    def test_total_flow_counts_one_gate_crossing_despite_label_changes(self):
        detector = AnomalyDetector("camera-a")
        rules = {
            "regions": [
                _polygon("lane", "lane", [(0, 0), (1, 0), (1, 1), (0, 1)])
            ],
            "lines": [{
                "id": "direction",
                "name": "direction",
                "type": "lane_direction",
                "lane_id": "lane",
                "points": [{"x": 0.2, "y": 0.5}, {"x": 0.8, "y": 0.5}],
                "enabled": True,
            }],
        }

        def detection(x, label):
            center = x * 640
            return {
                "track_id": 9,
                "class": label,
                "bbox": [center - 20, 130, center + 20, 180],
            }

        with patch(
            "app.core.detection_settings.get_detection_profile",
            return_value={"analytics_classes": ["car", "bus", "truck"]},
        ), patch("app.core.rules.get_camera_rules", return_value=rules), patch(
            "app.core.database.redis_client", None
        ):
            for timestamp, x, label in (
                (100.0, 0.20, "car"),
                (101.0, 0.35, "truck"),
                (102.0, 0.48, "bus"),
                (103.0, 0.65, "car"),
                (104.0, 0.75, "truck"),
            ):
                detector.update([detection(x, label)], timestamp, frame_size=(640, 360))
            total_flow = detector.get_global_stats()["today_flow"]

        self.assertEqual(detector.window_seen_ids, {9})
        self.assertEqual(total_flow, 1)

    def test_stable_lane_change_crossing_solid_line_creates_violation(self):
        detector = AnomalyDetector("camera-a")
        detector._update_stats = lambda *args, **kwargs: None
        anomaly_config["detect_lane_change"] = True
        rules = {
            "regions": [
                _polygon("left", "lane", [(0, 0), (0.49, 0), (0.49, 1), (0, 1)]),
                _polygon("right", "lane", [(0.51, 0), (1, 0), (1, 1), (0.51, 1)]),
            ],
            "lines": [
                {
                    "id": "left-direction", "name": "left-direction",
                    "type": "lane_direction", "lane_id": "left",
                    "points": [{"x": 0.1, "y": 0.5}, {"x": 0.4, "y": 0.5}],
                    "enabled": True,
                },
                {
                    "id": "right-direction", "name": "right-direction",
                    "type": "lane_direction", "lane_id": "right",
                    "points": [{"x": 0.6, "y": 0.5}, {"x": 0.9, "y": 0.5}],
                    "enabled": True,
                },
                {
                    "id": "solid", "name": "solid", "type": "solid_boundary",
                    "points": [{"x": 0.5, "y": 0.0}, {"x": 0.5, "y": 1.0}],
                    "enabled": True,
                },
            ],
        }

        def detection(x):
            center = x * 640
            return {
                "track_id": 5,
                "class": "car",
                "bbox": [center - 20, 130, center + 20, 180],
            }

        emitted = []
        with patch(
            "app.core.detection_settings.get_detection_profile",
            return_value={"analytics_classes": ["car"]},
        ), patch("app.core.rules.get_camera_rules", return_value=rules):
            for timestamp, x in enumerate((0.30, 0.32, 0.34, 0.55, 0.60, 0.65), 100):
                emitted.extend(
                    detector.update([detection(x)], float(timestamp), (640, 360))
                )

        self.assertEqual(len(emitted), 1)
        self.assertEqual(
            emitted[0].title,
            VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE],
        )
        self.assertEqual(emitted[0].meta_data["event_code"], ILLEGAL_LANE_CHANGE)

    def test_parking_requires_one_continuous_stationary_interval(self):
        detector = AnomalyDetector("camera-a")
        detector._update_stats = lambda *args, **kwargs: None
        anomaly_config.update({
            "detect_parking": True,
            "parking_limit": 3.0,
            "trigger_cooldown": 0.0,
        })

        def detection(x):
            return {
                "track_id": 11,
                "class": "car",
                "bbox": [x - 20, 100, x + 20, 150],
            }

        emitted = []
        rules = self.full_frame_lane_rules()
        with patch(
            "app.core.detection_settings.get_detection_profile",
            return_value={"analytics_classes": ["car"]},
        ), patch("app.core.rules.get_camera_rules", return_value=rules):
            # The track is older than the parking limit, but keeps moving.
            for timestamp, x in ((100.0, 50), (101.0, 70), (102.0, 90), (103.0, 110)):
                emitted.extend(detector.update([detection(x)], timestamp))
            self.assertEqual(emitted, [])

            # Only a full continuous stop from t=103 to t=106 may trigger.
            for timestamp in (104.0, 105.0, 106.0, 107.0):
                emitted.extend(detector.update([detection(110)], timestamp))

        parking_events = [
            event for event in emitted
            if event.meta_data.get("event_code") == ILLEGAL_PARKING
        ]
        self.assertEqual(len(parking_events), 1)
        self.assertTrue(detector.tracks[11]["parking_reported"])

    def test_movement_resets_parking_and_allows_a_new_stop_event(self):
        detector = AnomalyDetector("camera-a")
        detector._update_stats = lambda *args, **kwargs: None
        anomaly_config.update({
            "detect_parking": True,
            "parking_limit": 2.0,
            "trigger_cooldown": 0.0,
        })

        def detection(x):
            return {
                "track_id": 12,
                "class": "car",
                "bbox": [x - 20, 100, x + 20, 150],
            }

        emitted = []
        rules = self.full_frame_lane_rules()
        with patch(
            "app.core.detection_settings.get_detection_profile",
            return_value={"analytics_classes": ["car"]},
        ), patch("app.core.rules.get_camera_rules", return_value=rules):
            for timestamp, x in (
                (100.0, 100), (101.0, 100), (102.0, 100),
                (103.0, 140),
                (104.0, 140), (105.0, 140),
            ):
                emitted.extend(detector.update([detection(x)], timestamp))

        parking_events = [
            event for event in emitted
            if event.meta_data.get("event_code") == ILLEGAL_PARKING
        ]
        self.assertEqual(len(parking_events), 2)


if __name__ == "__main__":
    unittest.main()
