import tempfile
import unittest
import json
from pathlib import Path
from types import SimpleNamespace

import cv2
import numpy as np

from app.core.event_clips import EventClipRecorder


class EventClipRecorderTests(unittest.TestCase):
    def test_records_pre_and_post_event_frames(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            recorder = EventClipRecorder(
                "camera/test",
                fps=4,
                pre_seconds=0.5,
                post_seconds=0.5,
                dataset_root=root,
            )
            event = SimpleNamespace(
                snapshot_path="/static/events/legacy.jpg",
                video_path=None,
                meta_data={
                    "event_code": "wrong_way",
                    "trigger_val": 7,
                    "bbox": [10, 10, 40, 35],
                },
            )
            detection = {
                "track_id": 7,
                "bbox": [10, 10, 40, 35],
                "class": "car",
                "confidence": 0.9,
            }

            recorder.add_frame(
                np.full((48, 64, 3), 10, dtype=np.uint8), [detection]
            )
            recorder.add_frame(
                np.full((48, 64, 3), 20, dtype=np.uint8), [detection]
            )
            url = recorder.prepare_event_clip([event])
            recorder.add_frame(
                np.full((48, 64, 3), 30, dtype=np.uint8), [detection]
            )
            recorder.add_frame(
                np.full((48, 64, 3), 40, dtype=np.uint8), [detection]
            )
            recorder.close()

            self.assertEqual(event.video_path, url)
            self.assertIsNone(event.snapshot_path)
            self.assertEqual(event.meta_data["evidence"]["kind"], "event_video")
            relative = url.removeprefix("/datasets/events/")
            output = root / relative
            self.assertTrue(output.is_file())
            manifest_path = output.with_suffix(".json")
            self.assertTrue(manifest_path.is_file())
            with manifest_path.open("r", encoding="utf-8") as handle:
                manifest = json.load(handle)
            self.assertEqual(manifest["device_id"], "camera/test")
            self.assertEqual(manifest["dataset_type"], "traffic_event")
            self.assertEqual(manifest["codec"], "h264")
            self.assertEqual(manifest["pixel_format"], "yuv420p")
            self.assertTrue(manifest["annotated"])
            self.assertEqual(manifest["target_track_ids"], ["7"])

            capture = cv2.VideoCapture(str(output))
            try:
                self.assertTrue(capture.isOpened())
                self.assertGreaterEqual(int(capture.get(cv2.CAP_PROP_FRAME_COUNT)), 4)
                fourcc_value = int(capture.get(cv2.CAP_PROP_FOURCC))
                fourcc = "".join(
                    chr((fourcc_value >> (8 * index)) & 0xFF)
                    for index in range(4)
                ).lower()
                self.assertIn(fourcc, {"h264", "avc1"})
                ok, annotated_frame = capture.read()
                self.assertTrue(ok)
                red_pixels = (
                    (annotated_frame[:, :, 2] > 180)
                    & (annotated_frame[:, :, 2] > annotated_frame[:, :, 1] * 1.5)
                )
                self.assertGreater(int(red_pixels.sum()), 20)
            finally:
                capture.release()

    def test_interrupted_post_roll_is_padded_to_exact_duration(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            recorder = EventClipRecorder(
                "camera/short",
                fps=4,
                pre_seconds=3,
                post_seconds=3,
                dataset_root=root,
            )
            event = SimpleNamespace(
                snapshot_path=None,
                video_path=None,
                meta_data={
                    "event_code": "illegal_parking",
                    "trigger_val": 12,
                    "bbox": [8, 8, 32, 30],
                },
            )
            detection = {
                "track_id": 12,
                "bbox": [8, 8, 32, 30],
                "class": "car",
                "confidence": 0.9,
            }

            for value in range(10, 130, 10):
                recorder.add_frame(
                    np.full((48, 64, 3), value, dtype=np.uint8), [detection]
                )
            self.assertTrue(recorder.pre_roll_ready())
            url = recorder.prepare_event_clip([event])
            # Simulate shutdown halfway through the configured post-roll.
            for value in range(130, 190, 10):
                recorder.add_frame(
                    np.full((48, 64, 3), value, dtype=np.uint8), [detection]
                )
            recorder.close()

            output = root / url.removeprefix("/datasets/events/")
            capture = cv2.VideoCapture(str(output))
            try:
                self.assertTrue(capture.isOpened())
                frame_count = int(capture.get(cv2.CAP_PROP_FRAME_COUNT))
                output_fps = capture.get(cv2.CAP_PROP_FPS)
                self.assertEqual(frame_count, 24)
                self.assertAlmostEqual(frame_count / output_fps, 6.0, places=2)
            finally:
                capture.release()

            manifest = json.loads(output.with_suffix(".json").read_text("utf-8"))
            self.assertEqual(manifest["expected_frame_count"], 24)
            self.assertEqual(manifest["padded_frame_count"], 6)

    def test_same_event_does_not_allocate_a_second_video(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            recorder = EventClipRecorder(
                "camera/idempotent",
                fps=2,
                pre_seconds=0,
                post_seconds=1,
                dataset_root=Path(temp_dir),
            )
            event = SimpleNamespace(
                snapshot_path=None,
                video_path=None,
                meta_data={"event_code": "wrong_way", "trigger_val": 9},
            )
            recorder.add_frame(np.zeros((48, 64, 3), dtype=np.uint8))
            first_url = recorder.prepare_event_clip([event])
            second_url = recorder.prepare_event_clip([event])
            recorder.close()

            self.assertEqual(second_url, first_url)
            self.assertEqual(len(list(Path(temp_dir).rglob("*.mp4"))), 1)

    def test_congestion_and_simultaneous_violation_get_separate_raw_and_marked_clips(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            root = Path(temp_dir)
            recorder = EventClipRecorder('camera/mixed', fps=2, pre_seconds=.5, post_seconds=.5, dataset_root=root)
            congestion = SimpleNamespace(video_path=None, snapshot_path=None, meta_data={
                'event_code': 'congestion_warning', 'trigger_val': 'sys'})
            violation = SimpleNamespace(video_path=None, snapshot_path=None, meta_data={
                'event_code': 'wrong_way', 'trigger_val': 7, 'bbox': [10, 10, 40, 35]})
            frame = np.full((48, 64, 3), 80, dtype=np.uint8)
            detections = [{'track_id': 7, 'bbox': [10, 10, 40, 35], 'class': 'car'}]
            recorder.add_frame(frame, detections)
            recorder.prepare_event_clip([congestion, violation])
            recorder.add_frame(frame, detections)
            recorder.close()
            self.assertNotEqual(congestion.video_path, violation.video_path)
            for event, annotated in [(congestion, False), (violation, True)]:
                output = root / event.video_path.removeprefix('/datasets/events/')
                manifest = json.loads(output.with_suffix('.json').read_text('utf-8'))
                self.assertEqual(manifest['annotated'], annotated)
                self.assertEqual(event.meta_data['evidence']['annotated'], annotated)
                capture = cv2.VideoCapture(str(output))
                try:
                    ok, image = capture.read()
                    self.assertTrue(ok)
                    red = (image[:, :, 2] > 150) & (image[:, :, 2] > image[:, :, 1] * 1.5)
                    self.assertGreater(int(red.sum()), 20) if annotated else self.assertEqual(int(red.sum()), 0)
                finally:
                    capture.release()


if __name__ == "__main__":
    unittest.main()

