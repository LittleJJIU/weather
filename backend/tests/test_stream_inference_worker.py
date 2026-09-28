import sys
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.core.streamer import InferenceWorker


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


if __name__ == "__main__":
    unittest.main()
