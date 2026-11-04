"""Non-blocking event evidence recording for camera streams.

Each camera keeps a small JPEG ring buffer.  When one or more events are
triggered on the same frame they share one evidence clip containing the
configured amount of video before and after the trigger.
"""

from __future__ import annotations

import re
import threading
import uuid
import json
import math
from bisect import bisect_right
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

import cv2
import numpy as np
from app.core.event_types import CONGESTION_WARNING, TRAFFIC_STATE_EVENT_TITLES
from app.core.evidence_context import rule_snapshot
from app.core.evidence_tracking import recorded_targets


BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_ROOT = BACKEND_ROOT / "datasets" / "events"
# Encoding source-resolution clips must not create one FFmpeg process per
# camera or an unbounded queue of retained full-resolution buffers.
_ENCODERS = ThreadPoolExecutor(max_workers=2, thread_name_prefix="event-evidence")
_ENCODING_SLOTS = threading.BoundedSemaphore(4)


@dataclass
class _BufferedFrame:
    image: bytes
    detections: List[dict]
    captured_at: float = 0.0
    source_id: int = 0


@dataclass
class _PendingClip:
    path: Path
    frames: List[_BufferedFrame]
    remaining_frames: int
    manifest: dict
    target_track_ids: Set[str]
    target_labels: Dict[str, str]
    system_event: bool
    trigger_frame_index: int
    trigger_boxes: List[dict]
    expected_frame_count: int
    trigger_at: float = 0.0
    end_at: float = 0.0
    timed: bool = False
    byte_count: int = 0


class EventClipRecorder:
    """Maintain a per-camera pre-buffer and asynchronously encode event clips."""

    def __init__(
        self,
        device_id: str,
        fps: float,
        *,
        pre_seconds: Optional[float] = None,
        post_seconds: Optional[float] = None,
        dataset_root: Optional[Path] = None,
        annotate_violations: bool = True,
    ) -> None:
        self.device_id = str(device_id)
        self.fps = max(1.0, float(fps or 1.0))
        self.annotate_violations = annotate_violations
        self._sequence = 0
        self._timed = False
        self._frame_size = None
        self._detection_frame_size = None
        self._buffer_bytes = 0
        self._memory_limited = False
        self.MAX_BUFFER_BYTES = 128 * 1024 * 1024
        self.pre_seconds = max(
            0.0,
            float(pre_seconds if pre_seconds is not None else 5.0),
        )
        self.post_seconds = max(
            0.0,
            float(post_seconds if post_seconds is not None else 5.0),
        )
        self.dataset_root = Path(dataset_root or DEFAULT_DATASET_ROOT)
        self._pre_frames = deque(maxlen=max(1, round((self.pre_seconds + 3) * self.fps)) + 2)
        self._pending: List[_PendingClip] = []
        self._futures = []
        self._closed = False
        self._lock = threading.Lock()

    def _safe_device_id(self) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", self.device_id)[:64] or "camera"

    def configure(self, pre_seconds: float, post_seconds: float) -> None:
        """Apply live system-setting changes without restarting the stream."""
        new_pre = min(30.0, max(0.0, float(pre_seconds)))
        new_post = min(120.0, max(1.0, float(post_seconds)))
        new_maxlen = max(1, round((new_pre + 3) * self.fps)) + 2
        with self._lock:
            if new_maxlen != self._pre_frames.maxlen:
                recent = list(self._pre_frames)[-new_maxlen:]
                self._pre_frames = deque(recent, maxlen=new_maxlen)
                self._buffer_bytes = sum(len(item.image) for item in recent)
            self.pre_seconds = new_pre
            self.post_seconds = new_post

    def pre_roll_ready(self) -> bool:
        """Whether the complete configured pre-event window is buffered."""
        required = max(1, round(self.pre_seconds * self.fps))
        with self._lock:
            if self._timed:
                return bool(self._pre_frames) and (self._memory_limited or self.pre_seconds == 0
                    or self._pre_frames[-1].captured_at - self._pre_frames[0].captured_at >= self.pre_seconds - .1)
            return len(self._pre_frames) >= required

    @staticmethod
    def _encode_frame(frame) -> Optional[bytes]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        ok, buffer = cv2.imencode(
            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 95]
        )
        return buffer.tobytes() if ok else None

    @staticmethod
    def _copy_detections(detections: Optional[Iterable[dict]]) -> List[dict]:
        copied = []
        for detection in detections or []:
            bbox = detection.get("bbox", detection.get("box"))
            if bbox is None or len(bbox) != 4:
                continue
            try:
                copied.append({
                    "track_id": str(detection.get("track_id", "")),
                    "bbox": [float(value) for value in bbox],
                    "class": str(detection.get("class", detection.get("label", "object"))),
                    "confidence": float(detection.get("confidence", 0.0) or 0.0),
                    "preview_only": bool(detection.get("preview_only", False)),
                    "overlay_source": detection.get("overlay_source", "unknown" if detection.get("preview_only") else "observed"),
                    "observation_age_seconds": detection.get("observation_age_seconds", 0),
                    "tracking_confirmed": bool(detection.get("tracking_confirmed", True)),
                    "tracking_lost": bool(detection.get("tracking_lost", False)),
                })
            except (TypeError, ValueError):
                continue
        return copied

    def add_frame(self, frame, detections: Optional[Iterable[dict]] = None, *,
                  captured_at=None, detection_frame_size=None) -> None:
        """Keep source-resolution evidence separately from the UI preview."""
        if frame is None:
            return
        size = (int(frame.shape[1]), int(frame.shape[0]))
        if self._frame_size and self._frame_size != size:
            self.reset_prebuffer()
        self._frame_size = size
        self._detection_frame_size = tuple(detection_frame_size or size)
        if captured_at is not None:
            if not math.isfinite(captured_at):
                return
            self._timed = True
        timestamp = float(captured_at) if captured_at is not None else self._sequence / self.fps
        if self._timed and self._pre_frames and timestamp <= self._pre_frames[-1].captured_at:
            self.reset_prebuffer()
        encoded = self._encode_frame(frame)
        if encoded is None or self._closed:
            return
        copied = self._copy_detections(detections)
        if detection_frame_size:
            sx, sy = size[0] / detection_frame_size[0], size[1] / detection_frame_size[1]
            for item in copied:
                item["bbox"] = [value * (sx if index % 2 == 0 else sy) for index, value in enumerate(item["bbox"])]
        buffered = _BufferedFrame(encoded, copied, timestamp, self._sequence)
        self._sequence += 1

        completed: List[_PendingClip] = []
        with self._lock:
            for clip in self._pending:
                if clip.byte_count + len(encoded) > 256 * 1024 * 1024:
                    clip.manifest["capture_interrupted_reason"] = "memory_limit"
                    completed.append(clip)
                    continue
                clip.frames.append(buffered)
                clip.byte_count += len(encoded)
                clip.remaining_frames -= 1
                if (clip.timed and timestamp >= clip.end_at) or (not clip.timed and clip.remaining_frames <= 0):
                    completed.append(clip)
            if completed:
                self._pending = [clip for clip in self._pending if clip not in completed]
            if len(self._pre_frames) == self._pre_frames.maxlen:
                self._buffer_bytes -= len(self._pre_frames[0].image)
            self._pre_frames.append(buffered)
            self._buffer_bytes += len(encoded)
            while len(self._pre_frames) > 1 and ((self._timed and self._pre_frames[0].captured_at < timestamp - self.pre_seconds - 3)
                                               or self._buffer_bytes > self.MAX_BUFFER_BYTES):
                if self._buffer_bytes > self.MAX_BUFFER_BYTES:
                    self._memory_limited = True
                self._buffer_bytes -= len(self._pre_frames.popleft().image)

        for clip in completed:
            self._submit(clip)

    def prepare_event_clip(self, events: Iterable[object], *, rules=None, settings=None) -> Optional[str]:
        """Attach one shared evidence URL to an event batch and start post-roll."""
        batch = [event for event in events if event is not None]
        if not batch or self._closed:
            return None
        with self._lock:
            if not self._pre_frames:
                return None
            if len(self._pending) >= 4:
                for event in batch:
                    event.meta_data = dict(getattr(event, "meta_data", None) or {})
                    event.meta_data["evidence"] = {"status": "not_recorded_capacity"}
                return None

        # Idempotency guard: publishing the same in-memory event twice must not
        # allocate a second evidence file.
        existing_paths = {
            str(getattr(event, "video_path", "") or "")
            for event in batch
            if getattr(event, "video_path", None)
        }
        batch = [event for event in batch if not getattr(event, "video_path", None)]
        if not batch:
            return next(iter(existing_paths), None)

        def is_congestion(event):
            meta = getattr(event, "meta_data", None) or {}
            return (meta.get("event_code") == CONGESTION_WARNING
                    or getattr(event, "title", None) == TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING])

        congestion = [event for event in batch if is_congestion(event)]
        violations = [event for event in batch if not is_congestion(event)]
        if self.annotate_violations and congestion and violations:
            # Congestion needs an unobstructed scene even when a vehicle
            # violation occurs in the same frame and needs its own marked clip.
            self.prepare_event_clip(congestion, rules=rules, settings=settings)
            self.prepare_event_clip(violations, rules=rules, settings=settings)
            return getattr(batch[0], "video_path", None)
        annotated = self.annotate_violations and not bool(congestion)
        snapshot = rule_snapshot(self.device_id, self._frame_size or (640, 360), rules=rules, settings=settings)

        now = datetime.now().astimezone()
        relative_dir = Path(now.strftime("%Y-%m-%d"))
        filename = (
            f"event_{self._safe_device_id()}_{now.strftime('%Y%m%d_%H%M%S_%f')}"
            f"_{uuid.uuid4().hex[:8]}.mp4"
        )
        path = self.dataset_root / relative_dir / filename
        url = f"/datasets/events/{relative_dir.as_posix()}/{filename}"
        manifest_url = url.removesuffix(".mp4") + ".json"
        evidence = {
            "kind": "event_video",
            "pre_seconds": self.pre_seconds,
            "post_seconds": self.post_seconds,
            "fps": self.fps,
            "manifest_path": manifest_url,
            "annotated": annotated,
            "frame_size": list(self._frame_size or (640, 360)),
            "detection_frame_size": list(self._detection_frame_size or (640, 360)),
        }

        manifest_events = []
        target_track_ids: Set[str] = set()
        target_labels: Dict[str, str] = {}
        trigger_boxes = []
        system_event = False
        for event in batch:
            original_meta = dict(getattr(event, "meta_data", None) or {})
            timestamp = getattr(event, "timestamp", None)
            trigger_value = original_meta.get("trigger_val")
            event_code = str(original_meta.get("event_code") or "violation")
            if trigger_value in (None, "sys"):
                system_event = True
            else:
                track_key = str(trigger_value)
                target_track_ids.add(track_key)
                target_labels[track_key] = event_code
            event_bbox = original_meta.get("bbox")
            if event_bbox is not None and len(event_bbox) == 4:
                bw, bh = self._detection_frame_size or self._frame_size or (640, 360)
                original_meta["target_bbox_normalized"] = [max(0., min(1., float(value) / (bw if i % 2 == 0 else bh)))
                                                           for i, value in enumerate(event_bbox)]
                trigger_boxes.append({
                    "bbox": [float(value) * ((self._frame_size or (bw, bh))[i % 2] / (bw if i % 2 == 0 else bh))
                             for i, value in enumerate(event_bbox)],
                    "label": event_code,
                })
            manifest_events.append({
                "type": getattr(event, "type", None),
                "title": getattr(event, "title", None),
                "description": getattr(event, "description", None),
                "timestamp": timestamp.isoformat() if hasattr(timestamp, "isoformat") else timestamp,
                "meta_data": original_meta,
            })
            event.video_path = url
            # New events use video evidence.  The old field remains in the
            # schema so historical screenshot-only rows stay readable.
            event.snapshot_path = None
            event.meta_data = original_meta
            event.meta_data["evidence"] = evidence.copy()
            event.meta_data["rule_snapshot"] = snapshot

        # A shared clip with at least one track-specific violation should focus
        # on those offending tracks. Congestion clips remain unannotated.
        system_event = not target_track_ids

        manifest = {
            "version": 2,
            "dataset_type": "traffic_event",
            "device_id": self.device_id,
            "triggered_at": now.isoformat(),
            "video_path": url,
            "pre_seconds": self.pre_seconds,
            "post_seconds": self.post_seconds,
            "fps": self.fps,
            "annotated": annotated,
            "target_track_ids": sorted(target_track_ids),
            "events": manifest_events,
            "rule_snapshot": snapshot,
        }

        expected_frame_count = max(
            1, round((self.pre_seconds + self.post_seconds) * self.fps)
        )
        pre_frame_target = max(1, round(self.pre_seconds * self.fps))
        with self._lock:
            if not self._pre_frames:
                return None
            latest = self._pre_frames[-1].captured_at
            trigger_at = latest
            event_time = getattr(batch[0], "timestamp", None)
            if self._timed and hasattr(event_time, "timestamp"):
                try:
                    candidate = event_time.timestamp()
                except (OSError, ValueError, OverflowError):
                    candidate = latest
                if latest - max(self.pre_seconds, 5) <= candidate <= latest:
                    trigger_at = candidate
            pre_frames = [item for item in self._pre_frames if item.captured_at >= trigger_at - self.pre_seconds] if self._timed else list(self._pre_frames)[-pre_frame_target:]
            clip = _PendingClip(
                path=path,
                frames=pre_frames,
                remaining_frames=max(0, expected_frame_count - len(pre_frames)),
                manifest=manifest,
                target_track_ids=target_track_ids,
                target_labels=target_labels,
                system_event=system_event,
                trigger_frame_index=max(0, len(pre_frames) - 1),
                trigger_boxes=trigger_boxes,
                expected_frame_count=expected_frame_count,
                trigger_at=trigger_at, end_at=trigger_at + self.post_seconds, timed=self._timed,
                byte_count=sum(len(frame.image) for frame in pre_frames),
            )
            if clip.remaining_frames > 0:
                self._pending.append(clip)

        if clip.remaining_frames <= 0:
            self._submit(clip)
        return url

    def reset_prebuffer(self) -> None:
        """Prevent a looping/reconnected source from joining unrelated frames."""
        self.flush_pending()
        with self._lock:
            self._pre_frames.clear()
            self._buffer_bytes = 0
            self._memory_limited = False

    def flush_pending(self) -> None:
        """Finalize active clips with the frames already available."""
        with self._lock:
            pending, self._pending = self._pending, []
        for clip in pending:
            self._submit(clip)

    def close(self) -> None:
        if self._closed:
            return
        self.flush_pending()
        self._closed = True
        for future in self._futures:
            future.result()
        self._futures.clear()

    def _submit(self, clip: _PendingClip) -> None:
        if not clip.frames:
            return
        manifest = dict(clip.manifest)
        if clip.timed:
            start = max(clip.frames[0].captured_at, clip.trigger_at - self.pre_seconds)
            end = min(clip.end_at, clip.frames[-1].captured_at + 1 / self.fps)
            count = max(1, round((end - start) * self.fps))
            times = [item.captured_at for item in clip.frames]
            frames, frame_map, previous = [], [], None
            for index in range(count):
                target = start + index / self.fps
                source = clip.frames[max(0, bisect_right(times, target) - 1)]
                repeated = source.source_id == previous
                frames.append(source)
                frame_map.append({"index": index, "pts": round(index / self.fps, 6),
                                  "source_id": source.source_id, "captured_at": source.captured_at,
                                  "repeated": repeated, "padded": target > times[-1] + 1 / self.fps})
                previous = source.source_id
            manifest.update(frame_map=frame_map, trigger_time_seconds=round(clip.trigger_at - start, 6),
                            trigger_frame_index=min(count - 1, max(0, round((clip.trigger_at - start) * self.fps))),
                            expected_frame_count=count, padded_frame_count=sum(item["padded"] for item in frame_map),
                            repeated_frame_count=sum(item["repeated"] for item in frame_map),
                            time_basis="capture_timestamps", actual_pre_seconds=round(clip.trigger_at - start, 3))
            manifest["capture_incomplete"] = end < clip.end_at - 1 / self.fps
        else:
            frames = list(clip.frames[:clip.expected_frame_count])
        padded_frame_count = max(0, clip.expected_frame_count - len(frames))
        if padded_frame_count and not clip.timed:
            # Do not join the beginning of a looped file to the end of the
            # previous cycle. A frozen tail keeps the configured duration and
            # makes the interruption explicit in the manifest.
            frames.extend([frames[-1]] * padded_frame_count)
        if not clip.timed:
            manifest["expected_frame_count"] = clip.expected_frame_count
            manifest["padded_frame_count"] = padded_frame_count
            manifest["trigger_frame_index"] = clip.trigger_frame_index
            manifest["trigger_time_seconds"] = clip.trigger_frame_index / self.fps
            manifest["time_basis"] = "frame_index"
        if not _ENCODING_SLOTS.acquire(blocking=False):
            clip.path.parent.mkdir(parents=True, exist_ok=True)
            clip.path.with_suffix(".json").write_text(json.dumps({"status": "not_recorded_capacity"}), encoding="utf-8")
            return

        def write():
            try:
                self._write_clip(clip.path, frames, self.fps, manifest, clip.target_track_ids,
                                 clip.target_labels, clip.system_event, clip.trigger_frame_index, clip.trigger_boxes)
            finally:
                _ENCODING_SLOTS.release()
        try:
            self._futures = [future for future in self._futures if not future.done()]
            self._futures.append(_ENCODERS.submit(write))
        except RuntimeError:
            _ENCODING_SLOTS.release()

    @staticmethod
    def _draw_box(frame, bbox, label: str) -> None:
        height, width = frame.shape[:2]
        x1, y1, x2, y2 = (int(round(float(value))) for value in bbox)
        x1, x2 = sorted((max(0, min(width - 1, x1)), max(0, min(width - 1, x2))))
        y1, y2 = sorted((max(0, min(height - 1, y1)), max(0, min(height - 1, y2))))
        if x2 <= x1 or y2 <= y1:
            return
        color = (0, 0, 255)
        cv2.rectangle(frame, (x1, y1), (x2, y2), color, 3)
        safe_label = str(label or "violation")[:48]
        (text_width, text_height), baseline = cv2.getTextSize(
            safe_label, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1
        )
        label_top = max(0, y1 - text_height - baseline - 6)
        cv2.rectangle(
            frame,
            (x1, label_top),
            (min(width - 1, x1 + text_width + 8), y1),
            color,
            -1,
        )
        cv2.putText(
            frame,
            safe_label,
            (x1 + 4, max(text_height + 1, y1 - baseline - 3)),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.5,
            (255, 255, 255),
            1,
            cv2.LINE_AA,
        )

    @classmethod
    def _annotate_frame(
        cls,
        frame,
        buffered: _BufferedFrame,
        target_track_ids: Set[str],
        target_labels: Dict[str, str],
        system_event: bool,
        fallback_boxes: Optional[List[dict]] = None,
    ) -> None:
        boxes_drawn = 0
        for detection in buffered.detections:
            track_id = str(detection.get("track_id", ""))
            if not system_event and track_id not in target_track_ids:
                continue
            event_label = target_labels.get(track_id, "traffic_event")
            cls._draw_box(frame, detection["bbox"], f"{event_label} ID:{track_id}")
            boxes_drawn += 1

        # A trigger bbox is only valid for the trigger frame. It is a fallback
        # when the tracker result was unavailable in that buffered frame.
        if boxes_drawn == 0:
            for item in fallback_boxes or []:
                cls._draw_box(frame, item["bbox"], item.get("label", "violation"))

    @classmethod
    def _write_clip(
        cls,
        path: Path,
        frames: List[_BufferedFrame],
        fps: float,
        manifest: dict,
        target_track_ids: Set[str],
        target_labels: Dict[str, str],
        system_event: bool,
        trigger_frame_index: int,
        trigger_boxes: List[dict],
    ) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        first = cv2.imdecode(
            np.frombuffer(frames[0].image, dtype=np.uint8), cv2.IMREAD_COLOR
        )
        if first is None:
            return

        # H.264 with yuv420p requires even dimensions.  yuv420p is intentional:
        # it is supported by browsers and the Windows built-in player, unlike
        # the old OpenCV/mp4v output which was only reliably readable by OpenCV.
        source_height, source_width = first.shape[:2]
        width = source_width - (source_width % 2)
        height = source_height - (source_height % 2)
        if width < 2 or height < 2:
            return

        temp_path = path.with_name(f".{path.stem}.writing.mp4")
        writer = None
        written_frames = 0
        frame_map = []
        existing_map = {entry["index"]: entry for entry in manifest.get("frame_map", [])}
        previous_source = None
        try:
            try:
                import imageio_ffmpeg
            except ImportError as exc:
                raise RuntimeError(
                    "imageio-ffmpeg is required for browser-compatible event videos; "
                    "run: python -m pip install -r requirements.txt"
                ) from exc

            writer = imageio_ffmpeg.write_frames(
                str(temp_path),
                (width, height),
                fps=max(1.0, float(fps)),
                codec="libx264",
                pix_fmt_in="bgr24",
                pix_fmt_out="yuv420p",
                macro_block_size=2,
                ffmpeg_log_level="error",
                output_params=[
                    "-preset",
                    "veryfast",
                    "-crf",
                    "18",
                    "-threads",
                    "1",
                    "-movflags",
                    "+faststart",
                ],
            )
            writer.send(None)

            for frame_index, buffered in enumerate(frames):
                frame = cv2.imdecode(
                    np.frombuffer(buffered.image, dtype=np.uint8), cv2.IMREAD_COLOR
                )
                if frame is None:
                    raise RuntimeError("Invalid source evidence frame")
                if frame.shape[1] != width or frame.shape[0] != height:
                    if frame.shape[1] == source_width and frame.shape[0] == source_height:
                        frame = frame[:height, :width]
                    else:
                        raise RuntimeError("Source resolution changed within an evidence clip")
                if manifest.get("annotated", True):
                    cls._annotate_frame(
                        frame,
                        buffered,
                        target_track_ids,
                        target_labels,
                        system_event,
                        trigger_boxes if frame_index == trigger_frame_index else None,
                    )
                writer.send(np.ascontiguousarray(frame))
                entry = dict(existing_map.get(frame_index, {"index": frame_index, "pts": round(frame_index / fps, 6),
                    "source_id": buffered.source_id, "captured_at": buffered.captured_at,
                    "repeated": buffered.source_id == previous_source,
                    "padded": frame_index >= len(frames) - manifest.get("padded_frame_count", 0)}))
                entry["targets"] = [] if entry.get("padded") else recorded_targets(buffered.detections, target_track_ids, width, height)
                frame_map.append(entry)
                previous_source = buffered.source_id
                written_frames += 1
            writer.close()
            writer = None

            if written_frames == 0 or not temp_path.is_file() or temp_path.stat().st_size == 0:
                raise RuntimeError("FFmpeg produced an empty event clip")
            temp_path.replace(path)

            manifest = dict(manifest)
            manifest["frame_count"] = written_frames
            manifest["duration_seconds"] = round(written_frames / fps, 3)
            manifest["codec"] = "h264"
            manifest["pixel_format"] = "yuv420p"
            manifest["frame_size"] = [width, height]
            manifest["frame_map"] = frame_map
            manifest["tracking_version"] = 1
            manifest_path = path.with_suffix(".json")
            temp_manifest = manifest_path.with_name(f".{manifest_path.name}.writing")
            with temp_manifest.open("w", encoding="utf-8") as handle:
                json.dump(manifest, handle, ensure_ascii=False, indent=2, default=str)
            temp_manifest.replace(manifest_path)
        except Exception as exc:
            print(f"[EventClip] Failed to write {path}: {exc}")
            temp_path.unlink(missing_ok=True)
        finally:
            if writer is not None:
                writer.close()

