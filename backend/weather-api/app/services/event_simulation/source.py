"""Resolve event-owned evidence and fingerprint all reconstruction inputs."""
from functools import lru_cache
import hashlib
import json
import math
import os
from pathlib import Path

from dotenv import dotenv_values
from fastapi import HTTPException

from app.core.evidence_tracking import read_manifest, resolve_evidence_path, target_guidance
from app.core.paths import BACKEND_ROOT, PROJECT_ROOT
from app.models.models import Event
from app.reconstruction import ALGORITHM_VERSION
from .contracts import EventSource

MAX_VIDEO_BYTES = 128 * 1024 * 1024


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@lru_cache(maxsize=512)
def _versioned_file_hash(name, size, modified):
    return file_hash(Path(name))


def runtime_signature():
    """Hash application code/config and local detector inputs; never include credentials."""
    root = BACKEND_ROOT / "app" / "reconstruction"
    paths = sorted([*root.rglob("*.py"), *root.rglob("*.json")])
    paths += sorted((BACKEND_ROOT / "app" / "services" / "event_simulation").glob("*.py"))
    values = dotenv_values(BACKEND_ROOT / ".env")
    keys = ("INFERENCE_MODEL_PATH", "INFERENCE_CLASSES_PATH", "INFERENCE_IMAGE_SIZE",
            "INFERENCE_CONF_THRESHOLD", "INFERENCE_IOU", "INFERENCE_MAX_DETECTIONS",
            "TRACK_HIGH_THRESH", "TRACK_LOW_THRESH", "TRACK_NEW_THRESH", "TRACK_BUFFER_FRAMES",
            "TRACK_MATCH_THRESH")
    settings = {key: os.environ.get(key, values.get(key)) for key in keys}
    for key, default in (("INFERENCE_MODEL_PATH", "backend/weather-api/models/2Ddetect/best.pt"),
                         ("INFERENCE_CLASSES_PATH",
                          "backend/weather-api/models/2Ddetect/classes.yaml")):
        path = Path(settings.get(key) or default)
        path = path if path.is_absolute() else PROJECT_ROOT / path
        if not path.is_file():
            raise HTTPException(503, detail="本地检测模型或类别配置不可用。")
        paths.append(path.resolve())
    device = os.getenv("EVENT_SIMULATION_DEVICE", "cpu").strip()
    if device not in {"cpu", "auto", "0", "1", "2", "3"}:
        raise HTTPException(503, detail="事件重建计算设备配置无效。")
    digest = hashlib.sha256(
        json.dumps({
            "algorithm": ALGORITHM_VERSION,
            "detector": settings,
            "device": device
        },
                   sort_keys=True).encode())
    for path in paths:
        stat = path.stat()
        digest.update(str(path).encode())
        digest.update(_versioned_file_hash(str(path), stat.st_size, stat.st_mtime_ns).encode())
    return digest.hexdigest(), device


def event_source(event: Event):
    metadata = event.meta_data if isinstance(event.meta_data, dict) else {}
    public = EventSource(event_id=event.id,
                         title=event.title,
                         event_type=event.type,
                         event_status=event.status or "pending",
                         device_id=event.device_id,
                         timestamp=event.timestamp,
                         ready=False,
                         message="该事件暂无可用录像。")
    if not event.video_path:
        return public, None
    try:
        path = resolve_evidence_path(event.video_path)
        if path.suffix.lower() != ".mp4":
            raise ValueError("Unsupported evidence format")
        if not path.is_file():
            public.message = "事件录像尚未就绪或已被移除，可稍后重试。"
            return public, None
        if not 0 < path.stat().st_size <= MAX_VIDEO_BYTES:
            public.message = "录像大小超过事件重建支持范围。"
            return public, None
        manifest = read_manifest(path)
        guidance = target_guidance(manifest, metadata, event_id=event.id)
        fps, count = manifest.get("fps"), manifest.get("frame_count")
        if (type(fps) in (int, float) and math.isfinite(fps) and fps > 0 and type(count) is int
                and count / fps > 30.001):
            public.message = "当前事件重建支持不超过30秒的录像。"
            return public, None
    except (ValueError, OSError, TypeError, KeyError):
        public.message = "事件录像路径或定位资料无效。"
        return public, None
    target_id = metadata.get("trigger_val")
    target_id = str(target_id)[:64] if target_id not in (None, "", "sys", "system") else None
    public.ready = True
    public.message = "事件录像已就绪。"
    public.video_url = f"/api/v1/event-simulations/source/{event.id}/video"
    public.trigger_seconds = guidance["triggerSeconds"]
    public.target_mode = guidance["mode"]
    public.source_target_id = target_id
    public.tracking_available = guidance["available"]
    private = {
        "event_id": event.id,
        "title": event.title,
        "video": str(path),
        "source_target_id": target_id,
        "guidance": guidance,
        "rule_snapshot": metadata.get("rule_snapshot")
    }
    return public, private


def input_fingerprint(private):
    path = Path(private["video"])
    signature, device = runtime_signature()
    value = {
        **private, "source_sha256":
        file_hash(path),
        "runtime_signature":
        signature,
        "manifest_sha256":
        file_hash(path.with_suffix(".json")) if path.with_suffix(".json").is_file() else None,
        "algorithm_version":
        ALGORITHM_VERSION,
        "device":
        device
    }
    identity = value
    if private.get('source_kind') == 'upload':
        # A randomly allocated private folder and display name are not content identity.
        identity = {**value, 'video': 'uploaded-video', 'title': '', 'source_name': ''}
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True,
                                       ensure_ascii=False).encode()).hexdigest()
    return digest, value
