"""Exercise the upload API and real H.264 encoding without loading a GPU model."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import uuid
from unittest.mock import Mock, patch

import cv2
import numpy as np


spec = importlib.util.spec_from_file_location(
    "segman_video_test", Path(__file__).resolve().parents[1] / "app.py"
)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class VideoTest(unittest.TestCase):
    def setUp(self):
        self.client = module.app.test_client()
        self.service = Mock()
        self.service.infer_array.side_effect = lambda frame: module.build_result(
            frame, np.ones(frame.shape[:2], dtype=np.uint8)
        )
        self.loaded = patch.object(module, "get_service", return_value=self.service)
        self.loaded.start()
        self.addCleanup(self.loaded.stop)

    def assert_video(self, response, size, frames, fps):
        self.assertEqual(response.status_code, 200, response.data[:200])
        self.assertEqual(response.mimetype, "video/mp4")
        self.assertIn("sample_segmented.mp4", response.headers["Content-Disposition"])
        metadata = json.loads(response.headers["X-Segmentation-Metadata"])
        self.assertEqual(metadata["frame_count"], frames)
        self.assertEqual(metadata["width_unit"], "px")
        self.assertTrue(np.isfinite(metadata["average_width"]))
        self.assertLessEqual(metadata["min_width"], metadata["average_width"])
        self.assertLessEqual(metadata["average_width"], metadata["max_width"])
        # The metadata must precede media data for faststart playback.
        self.assertGreater(response.data.find(b"moov"), 0)
        self.assertLess(response.data.find(b"moov"), response.data.find(b"mdat"))
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "result.mp4"
            path.write_bytes(response.data)
            capture = cv2.VideoCapture(str(path))
            try:
                self.assertTrue(capture.isOpened())
                fourcc = int(capture.get(cv2.CAP_PROP_FOURCC))
                self.assertIn(fourcc.to_bytes(4, "little"), (b"avc1", b"h264"))
                self.assertAlmostEqual(capture.get(cv2.CAP_PROP_FPS), fps, places=2)
                decoded = 0
                while True:
                    ok, frame = capture.read()
                    if not ok:
                        break
                    self.assertEqual((frame.shape[1], frame.shape[0]), size)
                    # The fake model marks cracks red; ensure encoded overlays survive.
                    self.assertGreater(float(frame[:, :, 2].mean()), 70)
                    self.assertLess(float(frame[:, :, :2].mean()), 15)
                    decoded += 1
                self.assertEqual(decoded, frames)
            finally:
                capture.release()

    def test_upload_returns_decodable_h264_with_overlay_and_timing(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            path = Path(temp_dir) / "input.mp4"
            writer = cv2.VideoWriter(
                str(path), cv2.VideoWriter_fourcc(*"mp4v"), 4, (48, 32)
            )
            self.assertTrue(writer.isOpened())
            try:
                for _ in range(3):
                    writer.write(np.zeros((32, 48, 3), dtype=np.uint8))
            finally:
                writer.release()
            response = self.client.post(
                "/upload_video", data={"file": (io.BytesIO(path.read_bytes()), "sample.mp4")}
            )
        self.assert_video(response, (48, 32), 3, 4)
        self.assertEqual(self.service.infer_array.call_count, 3)

    def test_odd_dimensions_are_padded_for_yuv420p(self):
        capture = Mock()
        capture.get.side_effect = {
            cv2.CAP_PROP_FRAME_WIDTH: 49,
            cv2.CAP_PROP_FRAME_HEIGHT: 33,
            cv2.CAP_PROP_FPS: 5,
            cv2.CAP_PROP_FRAME_COUNT: 1,
        }.__getitem__
        capture.read.side_effect = [(True, np.zeros((33, 49, 3), dtype=np.uint8)), (False, None)]
        with patch.object(module.cv2, "VideoCapture", return_value=capture):
            response = self.client.post(
                "/upload_video", data={"file": (io.BytesIO(b"odd-sized input"), "sample.mp4")}
            )
        capture.release.assert_called_once()
        self.assert_video(response, (50, 34), 1, 5)

    def test_invalid_upload_is_an_error_instead_of_an_empty_video(self):
        response = self.client.post(
            "/upload_video", data={"file": (io.BytesIO(b"not a video"), "sample.mp4")}
        )
        self.assertEqual(response.status_code, 400)
        self.assertIn("error", response.json)
        self.service.infer_array.assert_not_called()

    def test_severity_uses_pixel_weighted_mean_and_excludes_empty_frames(self):
        cases = [
            ([(4, 10), (40, 2), (0, 0)], 10, "普通裂缝"),
            ([(19, 10), (21, 10), (0, 0)], 20, "危险裂缝"),
            ([(0, 0), (0, 0), (0, 0)], 0, "无裂缝"),
        ]
        frame = np.zeros((32, 48, 3), dtype=np.uint8)
        overlay = module.render_overlay(frame, np.zeros((32, 48), dtype=np.uint8))
        for measurements, expected_width, expected_type in cases:
            with self.subTest(measurements=measurements):
                capture = Mock()
                capture.get.side_effect = {
                    cv2.CAP_PROP_FRAME_WIDTH: 48, cv2.CAP_PROP_FRAME_HEIGHT: 32,
                    cv2.CAP_PROP_FPS: 5,
                    cv2.CAP_PROP_FRAME_COUNT: 3,
                }.__getitem__
                capture.read.side_effect = [(True, frame)] * 3 + [(False, None)]
                self.service.infer_array.side_effect = [
                    {"segmented_image": overlay, "average_width": width, "crack_pixels": pixels,
                     "min_width": width / 2, "max_width": width * 2}
                    for width, pixels in measurements
                ]
                with patch.object(module.cv2, "VideoCapture", return_value=capture):
                    response = self.client.post(
                        "/upload_video", data={"file": (io.BytesIO(b"frames"), "sample.mp4")}
                    )
                self.assertEqual(response.status_code, 200)
                metadata = json.loads(response.headers["X-Segmentation-Metadata"])
                self.assertEqual(metadata["average_width"], expected_width)
                self.assertEqual(metadata["type"], expected_type)
                self.assertEqual(metadata["crack_pixels"], sum(p for _, p in measurements))
                positive_widths = [w for w, pixels in measurements if pixels]
                self.assertEqual(metadata["min_width"], min(positive_widths) / 2 if positive_widths else 0)
                self.assertEqual(metadata["max_width"], max(positive_widths) * 2 if positive_widths else 0)

    def test_width_measurement_is_finite_at_image_edges_and_ignores_background(self):
        mask = np.zeros((5, 5), dtype=np.uint8)
        mask[2, 2] = 1
        self.assertEqual(module.estimate_widths(mask), (2, 2, 2))
        self.assertEqual(module.estimate_widths(np.zeros_like(mask)), (0, 0, 0))
        maximum, _, average = module.estimate_widths(np.ones_like(mask))
        self.assertTrue(np.isfinite(average))
        self.assertLessEqual(average, maximum)
        # The minimum is the actual minimum, rather than a lower percentile.
        self.assertEqual(module.estimate_widths(np.ones((100, 100), dtype=np.uint8))[1], 2)

    def test_progress_tracks_finished_frames_and_encoder_completion(self):
        # Pause inference and encoder finalization independently while a second
        # HTTP client reads progress. Repeated polls cannot advance the count.
        for total in (3, 0):
            with self.subTest(total=total):
                progress_id = uuid.uuid4().hex
                second_frame = threading.Event()
                continue_inference = threading.Event()
                encoding = threading.Event()
                continue_encoding = threading.Event()
                frame = np.zeros((32, 48, 3), dtype=np.uint8)
                capture = Mock()
                capture.get.side_effect = {
                    cv2.CAP_PROP_FRAME_WIDTH: 48, cv2.CAP_PROP_FRAME_HEIGHT: 32,
                    cv2.CAP_PROP_FPS: 5, cv2.CAP_PROP_FRAME_COUNT: total,
                }.__getitem__
                capture.read.side_effect = [(True, frame)] * 3 + [(False, None)]
                calls = []

                def infer(image):
                    calls.append(1)
                    if len(calls) == 2:
                        second_frame.set()
                        if not continue_inference.wait(5):
                            raise RuntimeError("Test did not release inference")
                    return module.build_result(image, np.ones((32, 48), dtype=np.uint8))

                self.service.infer_array.side_effect = infer
                factory = module.imageio_ffmpeg.write_frames

                class PausedEncoder:
                    def __init__(self, *args, **kwargs):
                        self.writer = factory(*args, **kwargs)

                    def send(self, value):
                        return self.writer.send(value)

                    def close(self):
                        encoding.set()
                        try:
                            if not continue_encoding.wait(5):
                                raise RuntimeError("Test did not release encoding")
                        finally:
                            self.writer.close()

                responses = []

                def upload():
                    with module.app.test_client() as client:
                        responses.append(client.post(
                            f"/upload_video?progress_id={progress_id}",
                            data={"file": (io.BytesIO(b"frames"), "sample.mp4")},
                        ))

                with patch.object(module.cv2, "VideoCapture", return_value=capture), \
                     patch.object(module.imageio_ffmpeg, "write_frames", side_effect=PausedEncoder):
                    worker = threading.Thread(target=upload)
                    worker.start()
                    try:
                        self.assertTrue(second_frame.wait(5))
                        for _ in range(2):
                            response = self.client.get(f"/video_progress/{progress_id}")
                            self.assertEqual(response.json["stage"], "processing")
                            self.assertEqual(response.json["processed_frames"], 1)
                            self.assertEqual(response.json["total_frames"], total or None)
                            self.assertEqual(response.json["percent"], 33.3 if total else None)
                            self.assertEqual(response.headers["Cache-Control"], "no-store")
                        self.assertEqual(self.client.get(f"/video_progress/{uuid.uuid4().hex}").status_code, 404)
                        duplicate = self.client.post(f"/upload_video?progress_id={progress_id}")
                        self.assertEqual(duplicate.status_code, 409)
                        continue_inference.set()
                        self.assertTrue(encoding.wait(5))
                        response = self.client.get(f"/video_progress/{progress_id}")
                        self.assertEqual(response.json["stage"], "encoding")
                        self.assertEqual(response.json["processed_frames"], 3)
                        self.assertEqual(response.json["percent"], 100)
                    finally:
                        continue_inference.set()
                        continue_encoding.set()
                        worker.join(5)
                self.assertFalse(worker.is_alive())
                self.assertEqual(responses[0].status_code, 200)
                response = self.client.get(f"/video_progress/{progress_id}")
                self.assertEqual(response.json["stage"], "completed")
                self.assertEqual(response.json["total_frames"], 3)

    def test_progress_reports_failure_and_rejects_invalid_ids(self):
        progress_id = uuid.uuid4().hex
        response = self.client.post(
            f"/upload_video?progress_id={progress_id}",
            data={"file": (io.BytesIO(b"invalid video"), "sample.mp4")},
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.client.get(f"/video_progress/{progress_id}").json["stage"], "error")
        self.assertEqual(self.client.post("/upload_video?progress_id=guessable").status_code, 400)


if __name__ == "__main__":
    unittest.main()
