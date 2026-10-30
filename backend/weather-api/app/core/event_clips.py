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
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Set

import cv2
import numpy as np
from app.core.event_types import CONGESTION_WARNING, TRAFFIC_STATE_EVENT_TITLES


BACKEND_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DATASET_ROOT = BACKEND_ROOT / "datasets" / "events"


@dataclass
class _BufferedFrame:
    image: bytes
    detections: List[dict]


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
    ) -> None:
        self.device_id = str(device_id)
        self.fps = max(1.0, float(fps or 1.0))
        self.pre_seconds = max(
            0.0,
            float(pre_seconds if pre_seconds is not None else 5.0),
        )
        self.post_seconds = max(
            0.0,
            float(post_seconds if post_seconds is not None else 5.0),
        )
        self.dataset_root = Path(dataset_root or DEFAULT_DATASET_ROOT)
        self._pre_frames = deque(maxlen=max(1, round(self.pre_seconds * self.fps)))
        self._pending: List[_PendingClip] = []
        self._executor = ThreadPoolExecutor(
            max_workers=1,
            thread_name_prefix=f"event-clip-{self._safe_device_id()}",
        )
        self._closed = False
        self._lock = threading.Lock()

    def _safe_device_id(self) -> str:
        return re.sub(r"[^A-Za-z0-9_.-]+", "_", self.device_id)[:64] or "camera"

    def configure(self, pre_seconds: float, post_seconds: float) -> None:
        """Apply live system-setting changes without restarting the stream."""
        new_pre = min(30.0, max(0.0, float(pre_seconds)))
        new_post = min(120.0, max(1.0, float(post_seconds)))
        new_maxlen = max(1, round(new_pre * self.fps))
        with self._lock:
            if new_maxlen != self._pre_frames.maxlen:
                recent = list(self._pre_frames)[-new_maxlen:]
                self._pre_frames = deque(recent, maxlen=new_maxlen)
            self.pre_seconds = new_pre
            self.post_seconds = new_post

    def pre_roll_ready(self) -> bool:
        """Whether the complete configured pre-event window is buffered."""
        required = max(1, round(self.pre_seconds * self.fps))
        with self._lock:
            return len(self._pre_frames) >= required

    @staticmethod
    def _encode_frame(frame) -> Optional[bytes]:
        if frame is None or getattr(frame, "size", 0) == 0:
            return None
        ok, buffer = cv2.imencode(
            ".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 82]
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
                })
            except (TypeError, ValueError):
                continue
        return copied

    def add_frame(self, frame, detections: Optional[Iterable[dict]] = None) -> None:
        """Add one displayed frame and advance all active post-event clips."""
        encoded = self._encode_frame(frame)
        if encoded is None or self._closed:
            return
        buffered = _BufferedFrame(
            image=encoded,
            detections=self._copy_detections(detections),
        )

        completed: List[_PendingClip] = []
        with self._lock:
            for clip in self._pending:
                clip.frames.append(buffered)
                clip.remaining_frames -= 1
                if clip.remaining_frames <= 0:
                    completed.append(clip)
            if completed:
                self._pending = [clip for clip in self._pending if clip not in completed]
            self._pre_frames.append(buffered)

        for clip in completed:
            self._submit(clip)

    def prepare_event_clip(self, events: Iterable[object]) -> Optional[str]:
        """Attach one shared evidence URL to an event batch and start post-roll."""
        batch = [event for event in events if event is not None]
        if not batch or self._closed:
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
        if congestion and violations:
            # Congestion needs an unobstructed scene even when a vehicle
            # violation occurs in the same frame and needs its own marked clip.
            self.prepare_event_clip(congestion)
            self.prepare_event_clip(violations)
            return getattr(batch[0], "video_path", None)
        annotated = not bool(congestion)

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
                trigger_boxes.append({
                    "bbox": [float(value) for value in event_bbox],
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

        # A shared clip with at least one track-specific violation should focus
        # on those offending tracks. Congestion clips remain unannotated.
        system_event = not target_track_ids

        manifest = {
            "version": 1,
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
        }

        expected_frame_count = max(
            1, round((self.pre_seconds + self.post_seconds) * self.fps)
        )
        pre_frame_target = max(1, round(self.pre_seconds * self.fps))
        with self._lock:
            pre_frames = list(self._pre_frames)[-pre_frame_target:]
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
        self._executor.shutdown(wait=True)

    def _submit(self, clip: _PendingClip) -> None:
        if not clip.frames:
            return
        frames = list(clip.frames[:clip.expected_frame_count])
        padded_frame_count = max(0, clip.expected_frame_count - len(frames))
        if padded_frame_count:
            # Do not join the beginning of a looped file to the end of the
            # previous cycle. A frozen tail keeps the configured duration and
            # makes the interruption explicit in the manifest.
            frames.extend([frames[-1]] * padded_frame_count)
        manifest = dict(clip.manifest)
        manifest["expected_frame_count"] = clip.expected_frame_count
        manifest["padded_frame_count"] = padded_frame_count
        self._executor.submit(
            self._write_clip,
            clip.path,
            frames,
            self.fps,
            manifest,
            clip.target_track_ids,
            clip.target_labels,
            clip.system_event,
            clip.trigger_frame_index,
            clip.trigger_boxes,
        )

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
                    "23",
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
                    continue
                if frame.shape[1] != width or frame.shape[0] != height:
                    frame = cv2.resize(frame, (width, height))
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

