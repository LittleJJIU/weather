import importlib.util
import math
import os
from collections import defaultdict, deque
from types import SimpleNamespace

import numpy as np


def _stable_class(history, label, class_id, score, current_label=None):
    """Return a majority class without changing track identity.

    Ties keep the earlier label so a single alternating prediction cannot make
    the visible class flicker every inference frame.
    """
    history.append((str(label), class_id, max(float(score or 0.0), 0.05)))
    totals = defaultdict(float)
    counts = defaultdict(int)
    first_index = {}
    for index, (item_label, _, item_score) in enumerate(history):
        totals[item_label] += item_score
        counts[item_label] += 1
        first_index.setdefault(item_label, index)
    highest_count = max(counts.values())
    if current_label in counts and counts[current_label] == highest_count:
        stable_label = current_label
    else:
        stable_label = max(
            totals,
            key=lambda item: (counts[item], totals[item], -first_index[item]),
        )
    stable_class_id = class_id
    for item_label, item_class_id, _ in reversed(history):
        if item_label == stable_label:
            stable_class_id = item_class_id
            break
    return stable_label, stable_class_id

class SimpleTracker:
    """
    轻量级多目标跟踪器。
    - 使用 IoU + 中心距离联合匹配
    - 速度仅做平滑，不在匹配前施加预测（避免漂移）
    - 丢失的轨迹保留原位置（不做速度外推），超过 max_lost 帧后删除
    """
    def __init__(self, max_lost=5):
        self.next_id = 1
        self.tracks = {}  # id -> {bbox, center, velocity, lost, class, score, ...}
        self.max_lost = max_lost

    def reset(self):
        """Drop all active tracks, for example when AI is switched off."""
        self.next_id = 1
        self.tracks.clear()

    name = "simple"

    def update(self, detections, frame=None):
        # ── 1. 解析检测结果 ──────────────────────────────────────────────────
        parsed = []
        for d in detections:
            if isinstance(d, dict):
                box = d["box"]
                parsed.append({
                    "bbox": box,
                    "center": ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                    "score": d.get("score", 0.0),
                    "label": d.get("label", "unknown"),
                    "bbox_3d": d.get("bbox_3d"),
                    "class_id": d.get("class_id"),
                    "alpha": d.get("alpha"),
                    "segmentation": d.get("segmentation"),
                })
            else:
                box = d[0:4]
                parsed.append({
                    "bbox": box,
                    "center": ((box[0] + box[2]) / 2, (box[1] + box[3]) / 2),
                    "score": d[4] if len(d) > 4 else 0.0,
                    "label": d[5] if len(d) > 5 else "unknown",
                    "bbox_3d": None, "class_id": None, "alpha": None,
                    "segmentation": None,
                })

        # ── 2. 标记所有旧轨迹为 "本帧未匹配" ──────────────────────────────────
        for tid in self.tracks:
            self.tracks[tid]["_matched"] = False

        # ── 3. 匹配：IoU 优先，中心距离兜底 ───────────────────────────────────
        matches = []  # (track_id, det_idx)

        if len(parsed) > 0 and len(self.tracks) > 0:
            # 3a. 计算所有候选配对的距离
            candidates = []
            for tid, t in self.tracks.items():
                tx, ty = t["center"]
                for didx, det in enumerate(parsed):
                    dx, dy = det["center"]
                    dist = math.hypot(tx - dx, ty - dy)
                    if dist < 150:  # 最大匹配距离（像素）
                        # 也计算 IoU
                        iou = self._iou(t["bbox"], det["bbox"])
                        # 优先 IoU（越大越好），距离辅助（越小越好）
                        score = iou * 1000 - dist
                        candidates.append((score, tid, didx))

            candidates.sort(key=lambda x: x[0], reverse=True)

            used_tids = set()
            used_dids = set()
            for score, tid, didx in candidates:
                if tid not in used_tids and didx not in used_dids:
                    matches.append((tid, didx))
                    used_tids.add(tid)
                    used_dids.add(didx)

        # ── 4. 更新已匹配的轨迹 ──────────────────────────────────────────────
        detected_objects = []

        for tid, didx in matches:
            det = parsed[didx]
            t = self.tracks[tid]
            bbox = det["bbox"]
            new_cx, new_cy = det["center"]

            old_cx, old_cy = t["center"]

            # 速度平滑（EMA，仅用于统计/显示，不用于预测）
            inst_vx = new_cx - old_cx
            inst_vy = new_cy - old_cy
            alpha = 0.6
            vx = inst_vx * alpha + t["velocity"][0] * (1 - alpha)
            vy = inst_vy * alpha + t["velocity"][1] * (1 - alpha)

            t["bbox"] = bbox
            t["center"] = (new_cx, new_cy)
            t["velocity"] = (vx, vy)
            t["lost"] = 0
            history = t.setdefault("class_history", deque(maxlen=12))
            stable_label, stable_class_id = _stable_class(
                history,
                det["label"],
                det["class_id"],
                det["score"],
                current_label=t.get("class"),
            )
            t["class"] = stable_label
            t["score"] = det["score"]
            t["class_id"] = stable_class_id
            t["segmentation"] = det["segmentation"]
            t["_matched"] = True
            if det["bbox_3d"] is not None:
                t["bbox_3d"] = det["bbox_3d"]
                t["alpha"] = det["alpha"]

            out = {
                "track_id": tid,
                "bbox": bbox,
                "class": stable_label,
                "conf": det["score"],
            }
            if stable_class_id is not None:
                out["class_id"] = stable_class_id
            if det["segmentation"] is not None:
                out["segmentation"] = det["segmentation"]
            if det["bbox_3d"] is not None:
                out["bbox_3d"] = det["bbox_3d"]
                out["class_id"] = stable_class_id
                out["alpha"] = det["alpha"]
                b3d = det["bbox_3d"]
                out["depth"] = b3d.get("z") if isinstance(b3d, dict) else None
            detected_objects.append(out)

        # ── 5. 为新检测创建轨迹 ──────────────────────────────────────────────
        used_dids = {didx for _, didx in matches}
        for didx, det in enumerate(parsed):
            if didx in used_dids:
                continue
            tid = self.next_id
            self.next_id += 1
            self.tracks[tid] = {
                "bbox": det["bbox"],
                "center": det["center"],
                "velocity": (0.0, 0.0),
                "lost": 0,
                "class": det["label"],
                "score": det["score"],
                "class_id": det["class_id"],
                "class_history": deque(
                    [(str(det["label"]), det["class_id"], max(float(det["score"] or 0.0), 0.05))],
                    maxlen=12,
                ),
                "segmentation": det["segmentation"],
                "_matched": True,
            }
            if det["bbox_3d"] is not None:
                self.tracks[tid]["bbox_3d"] = det["bbox_3d"]
                self.tracks[tid]["class_id"] = det["class_id"]
                self.tracks[tid]["alpha"] = det["alpha"]

            out = {
                "track_id": tid,
                "bbox": det["bbox"],
                "class": det["label"],
                "conf": det["score"],
            }
            if det["class_id"] is not None:
                out["class_id"] = det["class_id"]
            if det["segmentation"] is not None:
                out["segmentation"] = det["segmentation"]
            if det["bbox_3d"] is not None:
                out["bbox_3d"] = det["bbox_3d"]
                out["class_id"] = det["class_id"]
                out["alpha"] = det["alpha"]
                b3d = det["bbox_3d"]
                out["depth"] = b3d.get("z") if isinstance(b3d, dict) else None
            detected_objects.append(out)

        # ── 6. 处理未匹配的轨迹（保持原位，不漂移）──────────────────────────
        to_delete = []
        for tid, t in self.tracks.items():
            if t["_matched"]:
                continue
            t["lost"] += 1
            if t["lost"] > self.max_lost:
                to_delete.append(tid)
            else:
                # 返回原位（不做速度外推）
                out = {
                    "track_id": tid,
                    "bbox": [int(x) for x in t["bbox"]],
                    "class": t.get("class", "unknown"),
                    "conf": t.get("score", 0.0),
                    "observed": False,
                }
                if t.get("class_id") is not None:
                    out["class_id"] = t["class_id"]
                if t.get("segmentation") is not None:
                    out["segmentation"] = t["segmentation"]
                if "bbox_3d" in t:
                    out["bbox_3d"] = t["bbox_3d"]
                    out["class_id"] = t.get("class_id")
                    out["alpha"] = t.get("alpha")
                    b3d = t["bbox_3d"]
                    out["depth"] = b3d.get("z") if isinstance(b3d, dict) else None
                detected_objects.append(out)

        for tid in to_delete:
            del self.tracks[tid]

        # 清理内部标记
        for tid in self.tracks:
            self.tracks[tid].pop("_matched", None)

        return detected_objects

    @staticmethod
    def _iou(boxA, boxB):
        """计算两个边界框的 IoU"""
        xA = max(boxA[0], boxB[0])
        yA = max(boxA[1], boxB[1])
        xB = min(boxA[2], boxB[2])
        yB = min(boxA[3], boxB[3])
        interW = max(0, xB - xA)
        interH = max(0, yB - yA)
        interArea = interW * interH
        if interArea == 0:
            return 0.0
        areaA = (boxA[2] - boxA[0]) * (boxA[3] - boxA[1])
        areaB = (boxB[2] - boxB[0]) * (boxB[3] - boxB[1])
        return interArea / (areaA + areaB - interArea)


class ByteTrackTracker:
    """Adapter from project detection dictionaries to Ultralytics ByteTrack."""

    name = "bytetrack"

    def __init__(
        self,
        track_high_thresh=0.25,
        track_low_thresh=0.1,
        new_track_thresh=0.25,
        track_buffer=30,
        match_thresh=0.8,
    ):
        # Importing Ultralytics' tracker without lap installed triggers a slow
        # runtime package-install attempt. Fail early so the caller can use the
        # explicit fallback while showing one actionable warning.
        if importlib.util.find_spec("lap") is None:
            raise RuntimeError(
                "ByteTrack requires lap>=0.5.12; run "
                "python -m pip install -r backend/weather-api/requirements.txt"
            )

        from ultralytics.engine.results import Boxes
        from ultralytics.trackers.byte_tracker import BYTETracker, STrack

        args = SimpleNamespace(
            tracker_type="bytetrack",
            track_high_thresh=float(track_high_thresh),
            track_low_thresh=float(track_low_thresh),
            new_track_thresh=float(new_track_thresh),
            track_buffer=max(1, int(track_buffer)),
            match_thresh=float(match_thresh),
            fuse_score=True,
        )
        self._boxes_type = Boxes
        if not 0 <= args.track_low_thresh < args.track_high_thresh <= 1:
            raise ValueError("tracking thresholds must satisfy 0 <= low < high <= 1")
        self.low_confidence_threshold = args.track_low_thresh
        self._tracker = BYTETracker(args=args)
        self._track_class = self._make_local_track_class(STrack)
        self._tracker.track_class = self._track_class
        self._unknown_class_ids = {}
        self._class_history = {}
        self._stable_labels = {}
        self._class_last_seen = {}
        self._update_index = 0

    @staticmethod
    def _make_local_track_class(base_class):
        """Give each camera tracker an independent ID counter."""
        class CameraSTrack(base_class):
            _local_count = 0

            @staticmethod
            def next_id():
                CameraSTrack._local_count += 1
                return CameraSTrack._local_count

            @staticmethod
            def reset_id():
                CameraSTrack._local_count = 0

        return CameraSTrack

    def reset(self):
        self._tracker.reset()
        self._track_class.reset_id()
        self._unknown_class_ids.clear()
        self._class_history.clear()
        self._stable_labels.clear()
        self._class_last_seen.clear()
        self._update_index = 0

    def _class_id(self, detection):
        class_id = detection.get("class_id")
        if class_id is not None:
            return int(class_id)
        label = str(detection.get(
            "class", detection.get("class_name", detection.get("label", "unknown"))
        ))
        if label not in self._unknown_class_ids:
            self._unknown_class_ids[label] = 10000 + len(self._unknown_class_ids)
        return self._unknown_class_ids[label]

    def update(self, detections, frame=None):
        self._update_index += 1
        source_detections = []
        rows = []
        for detection in detections:
            bbox = detection.get("bbox", detection.get("box"))
            if bbox is None or len(bbox) != 4:
                continue
            x1, y1, x2, y2 = (float(value) for value in bbox)
            if x2 <= x1 or y2 <= y1:
                continue
            score = float(detection.get("score", detection.get("conf", 0.0)))
            association_score = score
            if detection.get("tracking_only"):
                association_score = min(score, self._tracker.args.track_high_thresh - 1e-6)
            rows.append([x1, y1, x2, y2, association_score, self._class_id(detection)])
            source_detections.append(detection)

        if frame is not None and getattr(frame, "shape", None) is not None:
            original_shape = tuple(int(value) for value in frame.shape[:2])
        else:
            original_shape = (360, 640)

        box_data = np.asarray(rows, dtype=np.float32)
        if not rows:
            box_data = np.empty((0, 6), dtype=np.float32)
        boxes = self._boxes_type(box_data, original_shape)
        tracked_rows = self._tracker.update(boxes, img=frame)

        tracked_detections = []
        for tracked in tracked_rows:
            # ByteTrack output: x1, y1, x2, y2, track_id, score, class_id,
            # source detection index.
            source_index = int(round(float(tracked[-1])))
            if source_index < 0 or source_index >= len(source_detections):
                continue
            source = dict(source_detections[source_index])
            bbox = [round(float(value), 2) for value in tracked[:4]]
            track_id = int(round(float(tracked[4])))
            score = float(source.get("score", source.get("conf", tracked[5])))
            class_id = int(round(float(tracked[6])))
            label = str(source.get(
                "class", source.get("class_name", source.get("label", "unknown"))
            ))
            history = self._class_history.setdefault(
                track_id, deque(maxlen=12)
            )
            stable_label, stable_class_id = _stable_class(
                history,
                label,
                source.get("class_id", class_id),
                score,
                current_label=self._stable_labels.get(track_id),
            )
            self._stable_labels[track_id] = stable_label
            self._class_last_seen[track_id] = self._update_index
            source.update({
                "bbox": bbox,
                "box": bbox,
                "track_id": track_id,
                "score": score,
                "conf": score,
                "class_id": stable_class_id,
                "class": stable_label,
                "class_name": stable_label,
                "label": stable_label,
                "observed_bbox": list(source.get("bbox", source.get("box", bbox))),
                "tracking_confirmed": True,
            })
            tracked_detections.append(source)

        stale_ids = [
            track_id for track_id, last_seen in self._class_last_seen.items()
            if self._update_index - last_seen > 300
        ]
        for track_id in stale_ids:
            self._class_last_seen.pop(track_id, None)
            self._class_history.pop(track_id, None)
            self._stable_labels.pop(track_id, None)
        return tracked_detections


def create_tracker():
    """Create the configured tracker, falling back only when ByteTrack is unavailable."""
    tracker_type = os.getenv("TRACKER_TYPE", "bytetrack").strip().lower()
    fallback_max_lost = max(0, int(os.getenv("TRACK_MAX_LOST_FRAMES", "3")))
    if tracker_type == "simple":
        tracker = SimpleTracker(max_lost=fallback_max_lost)
        tracker.name = "simple"
        return tracker
    if tracker_type != "bytetrack":
        print(f"[Tracker] Unsupported TRACKER_TYPE={tracker_type!r}; using ByteTrack")

    try:
        return ByteTrackTracker(
            track_high_thresh=float(os.getenv("TRACK_HIGH_THRESH", "0.25")),
            track_low_thresh=float(os.getenv("TRACK_LOW_THRESH", "0.10")),
            new_track_thresh=float(os.getenv("TRACK_NEW_THRESH", "0.25")),
            track_buffer=int(os.getenv("TRACK_BUFFER_FRAMES", "30")),
            match_thresh=float(os.getenv("TRACK_MATCH_THRESH", "0.80")),
        )
    except Exception as exc:
        print(f"[Tracker] ByteTrack unavailable ({exc}); falling back to SimpleTracker")
        tracker = SimpleTracker(max_lost=fallback_max_lost)
        tracker.name = "simple-fallback"
        return tracker
