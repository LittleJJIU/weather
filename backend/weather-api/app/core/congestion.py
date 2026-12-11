"""Camera/lane-scoped image congestion heuristic; no uncalibrated km/h."""
import hashlib
import json
import math

import cv2
import numpy as np


DEFAULT_CONGESTION_SETTINGS = {
    "congestion_occupancy_percent": 30.0,
    "congestion_slow_ratio_percent": 70.0,
    "congestion_motion_threshold": 0.15,
    "congestion_confirm_seconds": 30.0,
    "congestion_intersection_seconds": 180.0,
    "congestion_clear_seconds": 10.0,
}


class CongestionMonitor:
    GRID_WIDTH, GRID_HEIGHT = 160, 90
    MAX_OBSERVATION_GAP = 3.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.signature = None
        self.metric_profile = None
        self.metric_policy = None
        self.masks = {}
        self.candidates = {}
        self.recoveries = {}
        self.congested = set()
        self.last_time = None

    @staticmethod
    def relative_motion(track, timestamp, frame_size):
        history = [p for p in track.get("anchor_history", []) if timestamp - p[0] <= 2.0]
        if len(history) < 2 or history[-1][0] - history[0][0] < 0.5:
            return None  # A newly detected object is not assumed to be stopped.
        first, last = history[0], history[-1]
        box = track.get("bbox", [])
        if len(box) != 4:
            return None
        distance = math.hypot((last[1] - first[1]) * frame_size[0],
                              (last[2] - first[2]) * frame_size[1])
        return distance / (last[0] - first[0]) / max(1.0, box[3] - box[1])

    def update(self, tracks, current_ids, lanes, frame_size, timestamp, settings, scene="road"):
        cfg = {**DEFAULT_CONGESTION_SETTINGS, **settings}
        signature = (scene, tuple((k, cfg[k]) for k in DEFAULT_CONGESTION_SETTINGS),
                     tuple((lane["id"], tuple((p["x"], p["y"]) for p in lane["points"])) for lane in lanes))
        if (self.signature != signature or (self.last_time is not None
                and (timestamp < self.last_time or timestamp - self.last_time > self.MAX_OBSERVATION_GAP))):
            self.reset()
        if self.signature != signature:
            # Changing any watched geometry, scene or threshold starts a new
            # measurement profile. Keep historical comparisons within a profile.
            self.metric_profile = hashlib.sha256(
                json.dumps(["image-congestion-v1", signature], separators=(",", ":")).encode()
            ).hexdigest()
            self.metric_policy = hashlib.sha256(
                json.dumps(["image-congestion-v1", signature[:2]], separators=(",", ":")).encode()
            ).hexdigest()
        self.signature, self.last_time = signature, timestamp
        occupancy_limit = cfg["congestion_occupancy_percent"] / 100.0
        slow_limit = cfg["congestion_slow_ratio_percent"] / 100.0
        confirm_seconds = cfg["congestion_intersection_seconds"] if scene == "signalized" else cfg["congestion_confirm_seconds"]
        width, height = frame_size
        metrics = []
        for lane in lanes:
            lane_id = lane["id"]
            if lane_id not in self.masks:
                mask = np.zeros((self.GRID_HEIGHT, self.GRID_WIDTH), dtype=np.uint8)
                points = np.array([(round(p["x"] * (self.GRID_WIDTH - 1)),
                                    round(p["y"] * (self.GRID_HEIGHT - 1))) for p in lane["points"]], dtype=np.int32)
                cv2.fillPoly(mask, [points], 1)
                self.masks[lane_id] = mask
            mask = self.masks[lane_id]
            covered = np.zeros_like(mask)
            motions = []
            for tid in current_ids:
                track = tracks[tid]
                point = track.get("norm_point")
                if point is None:
                    continue
                px = max(0, min(self.GRID_WIDTH - 1, round(point[0] * (self.GRID_WIDTH - 1))))
                py = max(0, min(self.GRID_HEIGHT - 1, round(point[1] * (self.GRID_HEIGHT - 1))))
                if not mask[py, px]:
                    continue
                box = track.get("bbox", [])
                if len(box) != 4:
                    continue
                x1 = max(0, min(self.GRID_WIDTH, int(box[0] / max(width, 1) * self.GRID_WIDTH)))
                y1 = max(0, min(self.GRID_HEIGHT, int(box[1] / max(height, 1) * self.GRID_HEIGHT)))
                x2 = max(0, min(self.GRID_WIDTH, math.ceil(box[2] / max(width, 1) * self.GRID_WIDTH)))
                y2 = max(0, min(self.GRID_HEIGHT, math.ceil(box[3] / max(height, 1) * self.GRID_HEIGHT)))
                covered[y1:y2, x1:x2] = 1  # Union: overlapping boxes count once.
                motion = self.relative_motion(track, timestamp, frame_size)
                if motion is not None:
                    motions.append(motion)
            occupancy = float(np.count_nonzero(covered & mask)) / max(1, np.count_nonzero(mask))
            slow_ratio = sum(m <= cfg["congestion_motion_threshold"] for m in motions) / len(motions) if motions else 0.0
            # Two established tracks are a noise guard, not the congestion criterion.
            candidate = len(motions) >= 2 and occupancy >= occupancy_limit and slow_ratio >= slow_limit
            if candidate:
                self.candidates.setdefault(lane_id, timestamp)
                self.recoveries.pop(lane_id, None)
                if timestamp - self.candidates[lane_id] >= confirm_seconds:
                    self.congested.add(lane_id)
            else:
                self.candidates.pop(lane_id, None)
                if lane_id in self.congested:
                    self.recoveries.setdefault(lane_id, timestamp)
                    if timestamp - self.recoveries[lane_id] >= cfg["congestion_clear_seconds"]:
                        self.congested.discard(lane_id)
                        self.recoveries.pop(lane_id, None)
            score = (min(occupancy / max(occupancy_limit, .01), 1.0) * .4 + slow_ratio * .6) if len(motions) >= 2 else 0.0
            metrics.append({"lane_id": lane_id, "occupancy": occupancy, "slow_ratio": slow_ratio,
                            "score": score, "candidate": candidate, "congested": lane_id in self.congested})
        worst = max(metrics, key=lambda m: (m["congested"], m["candidate"], m["score"]),
                    default={"occupancy": 0.0, "slow_ratio": 0.0, "score": 0.0, "candidate": False})
        state = "拥堵" if self.congested else "缓行" if any(m["candidate"] for m in metrics) else "畅通"
        return {"traffic_state": state, "occupancy": round(worst["occupancy"], 4),
                "slow_ratio": round(worst["slow_ratio"], 4), "score": round(worst["score"] * 10, 3),
                "congested_lane_ids": sorted(self.congested), "confirm_seconds": confirm_seconds, "scene": scene}
