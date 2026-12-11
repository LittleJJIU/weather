"""Short-lived, owner-scoped copies of the diagnostic frame shown to the model."""
import threading
import time
from collections import OrderedDict
from uuid import uuid4

from app.core.traffic_diagnostics import MAX_DIAGNOSTIC_JPEG_BYTES


class DiagnosticFrameCache:
    TTL_SECONDS = 300
    CAPACITY = 32

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._frames = OrderedDict()
        self._lock = threading.Lock()

    def _expire(self, now):
        while self._frames and next(iter(self._frames.values()))[1] <= now:
            self._frames.popitem(last=False)

    def pin(self, user_id, jpeg):
        if not jpeg or len(jpeg) > MAX_DIAGNOSTIC_JPEG_BYTES:
            return None
        with self._lock:
            now = self._clock()
            self._expire(now)
            frame_id = uuid4().hex
            self._frames[frame_id] = (user_id, now + self.TTL_SECONDS, jpeg)
            while len(self._frames) > self.CAPACITY:
                self._frames.popitem(last=False)
            return frame_id

    def get(self, user_id, frame_id):
        with self._lock:
            self._expire(self._clock())
            value = self._frames.get(frame_id)
            return value[2] if value and value[0] == user_id else None


diagnostic_frames = DiagnosticFrameCache()
