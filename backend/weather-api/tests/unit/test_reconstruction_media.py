"""Decoded timestamps take precedence over inaccurate container average FPS."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from app.reconstruction.media import probe_video


class ReconstructionMediaTimingTests(TestCase):
    def probe(self, times, reported_fps='30.09', decode_status=0):
        header = ('Duration: 00:00:08.84, start: 0.000000\n'
                  f'Stream #0:0: Video: h264, yuv420p, 1280x720, {reported_fps} fps\n')
        decoded = '\n'.join(f'n: {i} pts: {i} pts_time:{time:.9f}'
                            for i, time in enumerate(times))
        with patch('app.reconstruction.media.ffmpeg', side_effect=[
                (SimpleNamespace(returncode=1), header),
                (SimpleNamespace(returncode=decode_status), decoded)]):
            return probe_video('sample.mp4')

    def test_regular_pts_override_inaccurate_container_average(self):
        info = self.probe([i / 30 for i in range(266)])
        self.assertAlmostEqual(info['fps'], 30, places=6)
        self.assertEqual(info['frame_count'], 266)
        self.assertAlmostEqual(info['duration_seconds'], 266 / 30, places=6)

    def test_fractional_cadence_and_nonzero_origin_are_preserved(self):
        info = self.probe([2 + i * 1001 / 30000 for i in range(266)], '29.97')
        self.assertAlmostEqual(info['fps'], 30000 / 1001, places=6)
        self.assertEqual(info['timestamps'][0], 0)

    def test_actual_variable_timing_is_rejected(self):
        times = [i / 30 + (0.02 if i >= 100 else 0) for i in range(266)]
        with self.assertRaisesRegex(ValueError, 'Variable-frame-rate'):
            self.probe(times)

    def test_duplicate_timestamps_are_rejected(self):
        with self.assertRaisesRegex(ValueError, 'strictly increasing'):
            self.probe([0, 1 / 30, 1 / 30, 0.1])

    def test_decoded_rate_limit_is_enforced(self):
        with self.assertRaisesRegex(ValueError, 'frame rate exceeds'):
            self.probe([i / 240 for i in range(266)], '30')

    def test_decode_failure_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'decoded completely'):
            self.probe([i / 30 for i in range(266)], decode_status=1)
