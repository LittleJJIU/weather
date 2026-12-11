"""Bounded observations owned by one camera stream generation."""
import time
import threading
from collections import Counter, deque
from dataclasses import dataclass
from math import isfinite
from uuid import uuid4


FRAME_FRESH_SECONDS = 3
STATS_INTERVAL_SECONDS = 60
MAX_DIAGNOSTIC_JPEG_BYTES = 512 * 1024


@dataclass(frozen=True)
class DiagnosticFrame:
    generation: str
    frame_id: int
    captured_at: float
    jpeg: bytes


def class_counts(detections):
    counts = Counter()
    for detection in detections:
        name = str(detection.get("class_name") or detection.get("class") or detection.get("label") or "").lower()
        if name:
            counts[name] += 1
    return dict(counts)


def visible_detections(detections, profile):
    visible = profile.get("visible_classes")
    thresholds = profile["class_thresholds"]
    for detection in detections:
        name = detection.get("class_name") or detection.get("class") or detection.get("label")
        score = float(detection.get("score", detection.get("conf", 0)))
        confirmed = (detection.get("tracking_confirmed") is True and detection.get("tracking_only") is True
                     and detection.get("track_id") is not None)
        if (visible is None or name in visible) and isfinite(score) and (score >= thresholds.get(name, 0) or confirmed):
            yield detection


class CameraDiagnostics:
    def __init__(self, source, model, clock=time.time):
        self.generation = uuid4().hex
        self.source = source
        self.model = model
        self.clock = clock
        self.started_at = clock()
        self.lock = threading.Lock()
        self.stages = {}
        self.transitions = deque(maxlen=64)
        self.evicted_through = None
        self.frame = None
        self.matched_frame = None
        self.scheduler = None

    def record(self, stage, status, *, at=None, success=False, jpeg=None, **details):
        at = self.clock() if at is None else at
        with self.lock:
            previous = self.stages.get(stage, {})
            self.stages[stage] = {
                "status": status, "at": at,
                "since": previous["since"] if previous.get("status") == status else at,
                "last_ok_at": at if success else previous.get("last_ok_at"),
                **details,
            }
            if jpeg is not None and len(jpeg) <= MAX_DIAGNOSTIC_JPEG_BYTES:
                frame = DiagnosticFrame(self.generation, details["frame_id"], details["captured_at"], jpeg)
                if stage == "inference":
                    self.matched_frame = frame
                elif stage == "preview":
                    self.frame = frame
            if previous.get("status") != status:
                if len(self.transitions) == self.transitions.maxlen:
                    self.evicted_through = self.transitions[0]["at"]
                self.transitions.append({"stage": stage, "status": status, "at": at})

    def snapshot(self, now, history_seconds=0, *, visual="none"):
        with self.lock:
            since = max(now - history_seconds, self.started_at, self.evicted_through or self.started_at)
            transitions = [item for item in self.transitions if since <= item["at"] <= now] if history_seconds else []
            frame = self.matched_frame if visual == "matched" else self.frame if visual == "preview" else None
            return {
                "generation": self.generation, "source": self.source, "model": self.model,
                "started_at": self.started_at, "stages": dict(self.stages),
                "history_from": since if history_seconds else None,
                "transitions": transitions[-12:], "omitted_transitions": max(0, len(transitions) - 12),
                "frame": frame,
            }
