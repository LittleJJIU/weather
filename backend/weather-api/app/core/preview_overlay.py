"""Display-only optical-flow overlays; never feed predicted boxes to analytics."""
import copy
from dataclasses import dataclass, field

import cv2
import numpy as np


@dataclass
class _Track:
    detection: dict
    observed_box: np.ndarray
    observed_at: float
    box: np.ndarray
    velocity: np.ndarray = field(default_factory=lambda: np.zeros(4))
    has_velocity: bool = False
    missing_since: float = None
    visible: bool = True


class PreviewOverlay:
    MAX_AGE_SECONDS = 1.0
    MISSING_GRACE_SECONDS = .35
    MOTION_GRACE_SECONDS = .30
    INITIAL_GRACE_SECONDS = .12
    MAX_OBJECTS = 80

    def __init__(self):
        self.clear()

    def clear(self):
        self.gray = None
        self.rendered_at = None
        self.tracks = {}
        self.pending = None

    def observe(self, frame, detections, timestamp):
        # Keep existing IDs when a real observation misses one object. Align
        # delayed observations to the current image before replacing its box.
        self.pending = (self._gray(frame), copy.deepcopy(detections[:self.MAX_OBJECTS]), timestamp)

    @staticmethod
    def _gray(frame):
        height, width = frame.shape[:2]
        small = cv2.resize(frame, (max(1, width // 2), max(1, height // 2)), interpolation=cv2.INTER_AREA)
        return cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)

    @staticmethod
    def _box(detection):
        try:
            box = np.asarray(detection.get('observed_bbox', detection.get('bbox', detection.get('box'))), dtype=float)
            if box.shape == (4,) and np.isfinite(box).all() and box[2] > box[0] and box[3] > box[1]:
                return box
        except (TypeError, ValueError):
            pass
        return None

    @staticmethod
    def _flow(previous, current, boxes, frame_shape):
        """Batch LK with forward/backward validation, returning supported boxes."""
        if previous is None or previous.shape != current.shape or not boxes:
            return {}
        height, width = current.shape
        sy, sx = height / frame_shape[0], width / frame_shape[1]
        points, owners = [], {}
        try:
            for key, box in boxes.items():
                x1, y1 = max(0, int(box[0]*sx)), max(0, int(box[1]*sy))
                x2, y2 = min(width, int(box[2]*sx)), min(height, int(box[3]*sy))
                if x2-x1 < 3 or y2-y1 < 3:
                    continue
                features = cv2.goodFeaturesToTrack(previous[y1:y2, x1:x2], maxCorners=8,
                                                  qualityLevel=.01, minDistance=2)
                if features is not None:
                    for point in features.reshape(-1, 2):
                        points.append(point + [x1, y1])
                        owners.setdefault(key, []).append(len(points)-1)
            if not points:
                return {}
            source = np.asarray(points, dtype=np.float32).reshape(-1, 1, 2)
            options = dict(winSize=(21, 21), maxLevel=2,
                           criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 15, .03))
            moved, status, error = cv2.calcOpticalFlowPyrLK(previous, current, source, None, **options)
            if moved is None or status is None or error is None:
                return {}
            returned, back_status, _ = cv2.calcOpticalFlowPyrLK(current, previous, moved, None, **options)
            if returned is None or back_status is None:
                return {}
        except cv2.error:
            return {}
        valid = ((status.ravel() == 1) & (back_status.ravel() == 1) & (error.ravel() < 40)
                 & np.isfinite(moved.reshape(-1, 2)).all(axis=1)
                 & (np.linalg.norm((returned-source).reshape(-1, 2), axis=1) < 1.5))
        displacement = (moved-source).reshape(-1, 2) / [sx, sy]
        result = {}
        for key, indices in owners.items():
            indices = np.asarray(indices)
            supported = indices[valid[indices]]
            if len(supported) >= 2:
                dx, dy = np.median(displacement[supported], axis=0)
                result[key] = boxes[key] + [dx, dy, dx, dy]
        return result

    def _prediction(self, track, timestamp):
        age = timestamp-track.observed_at
        if track.has_velocity and age <= self.MOTION_GRACE_SECONDS:
            return track.observed_box + track.velocity*age
        if age <= self.INITIAL_GRACE_SECONDS:
            return track.observed_box.copy()
        return None

    def render(self, frame, timestamp):
        if self.rendered_at is not None and timestamp < self.rendered_at:
            self.clear()
            return []
        current = self._gray(frame)
        if self.gray is not None and current.shape != self.gray.shape:
            self.clear()
            return []
        pending, self.pending = self.pending, None
        observations = {}
        if pending:
            observed_gray, detections, observed_at = pending
            if not 0 <= timestamp-observed_at <= self.MAX_AGE_SECONDS:
                self.clear()
                return []
            for index, detection in enumerate(detections):
                box = self._box(detection)
                if box is not None:
                    key = detection.get('track_id', 'untracked:%s' % index)
                    observations[key] = (detection, box)
            for key, track in self.tracks.items():
                if key not in observations and track.missing_since is None:
                    track.missing_since = observed_at

        surviving = {key: track.box for key, track in self.tracks.items() if key not in observations and track.visible}
        positions = self._flow(self.gray, current, surviving, frame.shape)
        if pending:
            projected = self._flow(observed_gray, current, {key: item[1] for key, item in observations.items()}, frame.shape)
            for key, (detection, box) in observations.items():
                old = self.tracks.get(key)
                track = _Track(detection, box.copy(), observed_at, box.copy())
                if old and 0 < observed_at-old.observed_at <= self.MAX_AGE_SECONDS:
                    velocity = (box-old.observed_box)/(observed_at-old.observed_at)
                    track.velocity = .6*velocity + .4*old.velocity if old.has_velocity else velocity
                    track.velocity = np.clip(track.velocity, -1500, 1500)
                    track.has_velocity = True
                self.tracks[key] = track
                if timestamp == observed_at:
                    positions[key] = box
                elif key in projected:
                    positions[key] = projected[key]

        rendered = []
        for key, track in list(self.tracks.items()):
            age = timestamp-track.observed_at
            if (age > self.MAX_AGE_SECONDS or
                    (track.missing_since is not None and age > self.MISSING_GRACE_SECONDS)):
                self.tracks.pop(key)
                continue
            box = positions.get(key)
            source = "optical_flow" if box is not None else "prediction"
            if box is None:
                box = self._prediction(track, timestamp)
            if box is None:
                track.visible = False
                continue
            box = np.clip(box, [0, 0, 0, 0], [frame.shape[1], frame.shape[0]]*2)
            if box[2] <= box[0] or box[3] <= box[1]:
                self.tracks.pop(key)
                continue
            track.box = box
            if abs(timestamp - track.observed_at) < .000001:
                source = "observed"
            rendered.append(dict(track.detection, bbox=box.tolist(), box=box.tolist(), preview_only=True,
                                 overlay_source=source, observation_age_seconds=age,
                                 tracking_lost=track.missing_since is not None))
        # Bound both visible and temporarily hidden state during busy scenes.
        if len(self.tracks) > self.MAX_OBJECTS:
            keep = sorted(self.tracks, key=lambda key: self.tracks[key].observed_at, reverse=True)[:self.MAX_OBJECTS]
            self.tracks = {key: self.tracks[key] for key in keep}
            rendered = [item for item in rendered if item.get('track_id') in self.tracks][:self.MAX_OBJECTS]
        self.gray, self.rendered_at = current, timestamp
        return copy.deepcopy(rendered)
