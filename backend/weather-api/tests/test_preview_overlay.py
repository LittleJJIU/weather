import sys
import unittest
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.preview_overlay import PreviewOverlay


class PreviewOverlayTests(unittest.TestCase):
    def setUp(self):
        self.frame = np.zeros((96, 160, 3), dtype=np.uint8)
        self.frame[30:70, 40:90] = np.random.default_rng(7).integers(0, 255, (40, 50, 3), dtype=np.uint8)
        self.detections = [{'bbox': [40, 30, 90, 70], 'track_id': 5, 'cls': 'car'}]
        self.overlay = PreviewOverlay()

    def test_translation_follows_current_preview_without_mutating_real_observation(self):
        self.overlay.observe(self.frame, self.detections, 100)
        current = cv2.warpAffine(self.frame, np.float32([[1, 0, 3], [0, 1, 2]]), (160, 96))
        result = self.overlay.render(current, 100.1)
        self.assertEqual(len(result), 1)
        np.testing.assert_allclose(result[0]['bbox'], [43, 32, 93, 72], atol=1)
        self.assertTrue(result[0]['preview_only'])
        self.assertEqual(result[0]['track_id'], 5)
        self.assertEqual(self.detections[0]['bbox'], [40, 30, 90, 70])
        self.assertNotIn('preview_only', self.detections[0])

    def test_predictions_do_not_extend_observation_lifetime_and_missing_target_expires(self):
        self.overlay.observe(self.frame, self.detections, 100)
        self.assertTrue(self.overlay.render(self.frame, 100.5))
        self.assertEqual(self.overlay.render(self.frame, 101.01), [])
        self.overlay.observe(self.frame, self.detections, 102)
        self.assertTrue(self.overlay.render(self.frame, 102))
        self.overlay.observe(self.frame, [], 102.1)
        self.assertTrue(self.overlay.render(self.frame, 102.2))
        self.assertEqual(self.overlay.render(self.frame, 102.4), [])

    def test_new_featureless_target_gets_only_short_grace_and_rewound_preview_clears(self):
        empty = np.zeros_like(self.frame)
        self.overlay.observe(empty, self.detections, 100)
        self.assertTrue(self.overlay.render(empty, 100.05))
        self.assertEqual(self.overlay.render(empty, 100.2), [])
        self.overlay.observe(self.frame, self.detections, 100)
        self.assertEqual(self.overlay.render(self.frame, 99), [])

    def test_short_detection_miss_keeps_id_and_follows_actual_image_motion(self):
        def moved_frame(dx):
            return cv2.warpAffine(self.frame, np.float32([[1, 0, dx], [0, 1, 0]]), (160, 96))
        self.overlay.observe(self.frame, self.detections, 100)
        self.overlay.render(self.frame, 100)
        second = [dict(self.detections[0], bbox=[44, 30, 94, 70])]
        self.overlay.observe(moved_frame(4), second, 100.1)
        self.overlay.render(moved_frame(4), 100.1)
        self.overlay.observe(moved_frame(8), [], 100.2)
        missed = self.overlay.render(moved_frame(8), 100.2)
        self.assertEqual(missed[0]['track_id'], 5)
        np.testing.assert_allclose(missed[0]['bbox'], [48, 30, 98, 70], atol=1)
        resumed = [dict(self.detections[0], bbox=[52, 30, 102, 70])]
        self.overlay.observe(moved_frame(12), resumed, 100.3)
        recovered = self.overlay.render(moved_frame(12), 100.3)
        self.assertEqual([item['track_id'] for item in recovered], [5])
        self.assertEqual(self.detections[0]['bbox'], [40, 30, 90, 70])

    def test_flow_failure_uses_measured_velocity_instead_of_freezing_box(self):
        empty = np.zeros_like(self.frame)
        self.overlay.observe(empty, self.detections, 100)
        self.overlay.render(empty, 100)
        self.overlay.observe(empty, [dict(self.detections[0], bbox=[44, 30, 94, 70])], 100.1)
        self.overlay.render(empty, 100.1)
        predicted = self.overlay.render(empty, 100.2)
        np.testing.assert_allclose(predicted[0]['bbox'], [48, 30, 98, 70], atol=.01)
        self.assertEqual(predicted[0]['track_id'], 5)
        self.assertEqual(self.overlay.render(empty, 100.45), [])
        self.assertEqual(self.overlay.render(self.frame, 100.5), [])

    def test_raw_observed_box_aligns_display_instead_of_lagging_filtered_box(self):
        detection = dict(self.detections[0], observed_bbox=[50, 30, 100, 70])
        self.overlay.observe(self.frame, [detection], 100)
        result = self.overlay.render(self.frame, 100)
        self.assertEqual(result[0]['bbox'], [50, 30, 100, 70])

    def test_one_missing_target_does_not_disappear_when_other_target_is_observed(self):
        first = self.detections[0]
        other = dict(first, track_id=8, bbox=[100, 30, 140, 70])
        self.overlay.observe(self.frame, [first, other], 100)
        self.overlay.render(self.frame, 100)
        self.overlay.observe(self.frame, [first], 100.1)
        self.assertEqual({item['track_id'] for item in self.overlay.render(self.frame, 100.1)}, {5, 8})


if __name__ == '__main__':
    unittest.main()
