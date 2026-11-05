"""Frame-bound target hints shared by human playback and model review."""
import json
import math
from pathlib import Path
from urllib.parse import urlsplit

from app.core.event_types import CONGESTION_WARNING

BACKEND_ROOT = Path(__file__).resolve().parents[2]
EVENT_ROOTS = {"/datasets/events/": BACKEND_ROOT / "datasets" / "events",
               "/static/events/": BACKEND_ROOT / "app" / "static" / "events"}


def normalized_box(value):
    if (not isinstance(value, (list, tuple)) or len(value) != 4 or
            not all(type(n) in (int, float) and math.isfinite(n) and 0 <= n <= 1 for n in value)
            or value[2] <= value[0] or value[3] <= value[1]):
        return None
    return [float(n) for n in value]


def resolve_evidence_path(url, roots=None):
    if not isinstance(url, str) or "\\" in url:
        raise ValueError("Invalid evidence URL")
    parsed = urlsplit(url)
    if parsed.scheme or parsed.netloc or parsed.query or parsed.fragment:
        raise ValueError("Non-local evidence URL")
    for prefix, root in (roots or EVENT_ROOTS).items():
        if url.startswith(prefix):
            root = Path(root).resolve()
            path = (root / url[len(prefix):]).resolve()
            if path.is_relative_to(root):
                return path
    raise ValueError("Evidence path outside allowed roots")


def read_manifest(path):
    sidecar = path.with_suffix(".json")
    if not sidecar.exists():
        return {}
    if sidecar.is_symlink() or not sidecar.is_file() or sidecar.stat().st_size > 4 * 1024 * 1024:
        raise ValueError("Invalid evidence manifest")
    value = json.loads(sidecar.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("Invalid evidence manifest")
    return value


def recorded_targets(detections, target_ids, width, height):
    """Use observations or validated image flow; omit motion-only predictions."""
    result = []
    for detection in detections:
        ident = str(detection.get("track_id", ""))
        source = detection.get("overlay_source", "unknown" if detection.get("preview_only") else "observed")
        age = detection.get("observation_age_seconds", 0)
        if (ident not in target_ids or not detection.get("tracking_confirmed", True)
                or detection.get("tracking_lost") or source not in {"observed", "optical_flow"}
                or type(age) not in (int, float) or not math.isfinite(age) or not 0 <= age <= 1):
            continue
        box = detection.get("bbox")
        if not isinstance(box, (list, tuple)) or len(box) != 4:
            continue
        if not all(type(n) in (int, float) and math.isfinite(n) for n in box):
            continue
        box = normalized_box([max(0., min(1., n / (width if i % 2 == 0 else height))) for i, n in enumerate(box)])
        if box:
            result.append({"track_id": ident[:64], "bbox": box, "state": "observed" if source == "observed" else "tracked"})
        if len(result) >= 32:
            break
    return result


def target_guidance(manifest, metadata, *, event_id=None, scene_event=False):
    metadata = metadata if isinstance(metadata, dict) else {}
    fps = manifest.get("fps", 30)
    fps = float(fps) if type(fps) in (int, float) and math.isfinite(fps) and 0 < fps <= 240 else 30.
    trigger = manifest.get("trigger_time_seconds")
    trigger = float(trigger) if type(trigger) in (int, float) and math.isfinite(trigger) and 0 <= trigger <= 6000 / fps else None
    result = {"eventId": event_id, "available": False, "mode": "unavailable", "fps": fps,
              "triggerSeconds": trigger, "legacyAnnotated": bool(manifest.get("annotated", False)), "frames": []}
    if scene_event or metadata.get("event_code") == CONGESTION_WARNING:
        return {**result, "mode": "scene", "note": "拥堵事件保留全景，不指定单车目标。"}
    ident = metadata.get("trigger_val")
    if ident in (None, "", "sys", "system"):
        return {**result, "note": "缺少可靠目标编号，未叠加车辆框。"}
    ident = str(ident)
    count = manifest.get("frame_count", 0)
    count = min(count, 6000) if type(count) is int and count > 0 else 0
    entries = manifest.get("frame_map", [])
    entries = entries if isinstance(entries, list) else []
    mapped = {entry["index"]: entry for entry in entries[:6000]
              if isinstance(entry, dict) and type(entry.get("index")) is int and 0 <= entry["index"] < 6000}
    has_tracking = bool(manifest.get("tracking_version")) or any("targets" in entry for entry in mapped.values())
    if not count and mapped:
        count = max(mapped) + 1
    if not count and trigger is not None:
        count = min(6000, round(trigger * fps) + 1)
    fallback = normalized_box(metadata.get("target_bbox_normalized")) if not has_tracking else None
    trigger_index = round(trigger * fps) if trigger is not None else -1
    continuous, used_fallback = 0, False
    for index in range(count):
        entry = mapped.get(index, {})
        box, state = None, "missing"
        if not entry.get("padded"):
            targets = entry.get("targets", [])
            for target in targets[:32] if isinstance(targets, list) else []:
                if isinstance(target, dict) and str(target.get("track_id")) == ident and target.get("state") in {"observed", "tracked"}:
                    box = normalized_box(target.get("bbox"))
                    if box:
                        state = target["state"]
                        continuous += 1
                        break
            if box is None and fallback and index == trigger_index:
                box, state, used_fallback = fallback, "trigger_hint", True
        result["frames"].append({"frameIndex": index, "timestampSeconds": round(index / fps, 6), "bbox": box, "state": state})
    result["available"] = continuous > 0 or used_fallback
    result["mode"] = "tracked" if continuous else "trigger_only" if used_fallback else "unavailable"
    result["note"] = {"tracked": "黄色框用于提示待核对车辆；缺框不代表车辆消失，可结合外观、位置和运动继续辨认。",
                      "trigger_only": "仅有触发时刻定位，缺少逐帧跟踪；提示框仅在该帧显示，不推测前后轨迹。",
                      "unavailable": "此录像没有可用的逐帧目标定位数据。"}[result["mode"]]
    return result
