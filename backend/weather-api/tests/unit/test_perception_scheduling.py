import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.core.perception import PerceptionEngine


class PerceptionSchedulingTests(unittest.TestCase):
    def setUp(self):
        self.engine = PerceptionEngine()
        self.engine._server_available = True
        self.profile = {'inference_classes': ['car'], 'class_thresholds': {'car': .25}}

    def tearDown(self):
        self.engine.close()

    def test_success_reuses_owned_http_session_and_empty_result_is_explicit(self):
        http = Mock()
        http.post.return_value.ok = True
        http.post.return_value.json.return_value = {'data': {'detections': []}}
        with patch('app.core.perception.requests.Session', return_value=http) as factory, patch(
            'app.core.detection_settings.get_detection_profile', return_value=self.profile
        ):
            self.assertEqual(self.engine.process_single_frame(b'a')['status'], 'ok')
            self.assertEqual(self.engine.process_single_frame(b'b')['status'], 'ok')
            factory.assert_called_once()
            self.assertEqual(http.post.call_count, 2)
        self.engine.close()
        http.close.assert_called_once()

    def test_timeout_and_malformed_response_do_not_become_normal_empty_results(self):
        http = Mock()
        with patch('app.core.perception.requests.Session', return_value=http), patch(
            'app.core.detection_settings.get_detection_profile', return_value=self.profile
        ):
            http.post.side_effect = requests.Timeout()
            self.assertEqual(self.engine.process_single_frame(b'a')['status'], 'timeout')
            http.post.side_effect = None
            http.post.return_value.ok = True
            http.post.return_value.json.return_value = {'data': {'count': 0}}
            self.assertEqual(self.engine.process_single_frame(b'b')['status'], 'error')

    def test_weak_candidates_are_opt_in_and_do_not_change_detection_threshold(self):
        http = Mock()
        http.post.return_value.ok = True
        http.post.return_value.json.return_value = {'data': {'detections': [
            {'bbox': [10, 10, 50, 50], 'class_name': 'car', 'score': score}
            for score in [.08, .18, .8]
        ], 'coordinate_space': 'image_pixels', 'image': {'width': 640, 'height': 360}}}
        with patch('app.core.perception.requests.Session', return_value=http), patch(
            'app.core.detection_settings.get_detection_profile', return_value=self.profile
        ):
            normal = self.engine.process_single_frame(b'a')
            self.assertEqual([item['score'] for item in normal['detections']], [.8])
            self.assertEqual(http.post.call_args.kwargs['params']['conf'], .25)
            tracked = self.engine.process_single_frame(b'b', tracking_low_confidence=.1)
            self.assertEqual(http.post.call_args.kwargs['params']['conf'], .1)
            self.assertEqual([item['score'] for item in tracked['detections']], [.18, .8])
            self.assertEqual([item['tracking_only'] for item in tracked['detections']], [True, False])
            self.assertEqual(self.profile['class_thresholds']['car'], .25)


if __name__ == '__main__': unittest.main()
