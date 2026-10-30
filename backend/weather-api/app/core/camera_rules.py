"""Persistent per-camera spatial rule geometry and small geometry helpers."""

from __future__ import annotations

import copy
import json
import threading
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Tuple

from app.core.paths import runtime_config_path

CONFIG_FILE = runtime_config_path("camera_rules.json")

REGION_TYPES = {"lane"}
LINE_TYPES = {"solid_boundary", "lane_direction"}

_lock = threading.RLock()
_configs: Optional[Dict[str, Dict[str, Any]]] = None


def empty_camera_rules(device_id: str) -> Dict[str, Any]:
    return {
        "version": 2,
        "device_id": str(device_id),
        "traffic_scene": "road",
        "regions": [],
        "lines": [],
        "updated_at": None,
    }


def _normalise_point(raw: Any) -> Optional[Dict[str, float]]:
    if not isinstance(raw, dict):
        return None
    try:
        x = float(raw["x"])
        y = float(raw["y"])
    except (KeyError, TypeError, ValueError):
        return None
    if not (0.0 <= x <= 1.0 and 0.0 <= y <= 1.0):
        return None
    return {"x": round(x, 6), "y": round(y, 6)}


def _normalise_shape(raw: Any, allowed_types: set, min_points: int) -> Optional[Dict[str, Any]]:
    if not isinstance(raw, dict) or raw.get("type") not in allowed_types:
        return None
    points = [
        point for point in (_normalise_point(item) for item in raw.get("points", []))
        if point is not None
    ]
    if len(points) < min_points:
        return None
    if min_points == 2:
        points = points[:2]
    result = {
        "id": str(raw.get("id") or "").strip(),
        "name": str(raw.get("name") or raw.get("type") or "").strip()[:80],
        "type": raw["type"],
        "points": points,
        "enabled": bool(raw.get("enabled", True)),
    }
    if raw.get("lane_id") is not None:
        result["lane_id"] = str(raw["lane_id"])
    return result if result["id"] else None


def normalise_camera_rules(device_id: str, payload: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    source = payload or {}
    regions = [
        shape for shape in (
            _normalise_shape(item, REGION_TYPES, 3)
            for item in source.get("regions", [])[:100]
        )
        if shape is not None
    ]
    lines = [
        shape for shape in (
            _normalise_shape(item, LINE_TYPES, 2)
            for item in source.get("lines", [])[:200]
        )
        if shape is not None
    ]

    lane_ids = {item["id"] for item in regions if item["type"] == "lane"}
    lines = [
        item for item in lines
        if item["type"] != "lane_direction" or item.get("lane_id") in lane_ids
    ]

    # A lane has one effective legal direction. Keep the newest definition
    # when loading an older or manually edited configuration.
    seen_direction_lanes = set()
    unique_lines = []
    for item in reversed(lines):
        lane_id = item.get("lane_id") if item["type"] == "lane_direction" else None
        if lane_id and lane_id in seen_direction_lanes:
            continue
        if lane_id:
            seen_direction_lanes.add(lane_id)
        unique_lines.append(item)
    lines = list(reversed(unique_lines))

    return {
        "version": 2,
        "device_id": str(device_id),
        "traffic_scene": source.get("traffic_scene") if source.get("traffic_scene") in {"road", "signalized"} else "road",
        "regions": regions,
        "lines": lines,
        "updated_at": source.get("updated_at"),
    }


def _load_all() -> Dict[str, Dict[str, Any]]:
    global _configs
    with _lock:
        if _configs is not None:
            return _configs
        raw: Dict[str, Any] = {}
        if CONFIG_FILE.is_file():
            try:
                with CONFIG_FILE.open("r", encoding="utf-8") as handle:
                    raw = json.load(handle) or {}
            except Exception as exc:
                print(f"[CameraRules] Failed to load configuration: {exc}")
        _configs = {
            str(device_id): normalise_camera_rules(str(device_id), config)
            for device_id, config in raw.items()
            if isinstance(config, dict)
        }
        return _configs


def _save_all(configs: Dict[str, Dict[str, Any]]) -> None:
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    temp_path = CONFIG_FILE.with_suffix(".json.tmp")
    with temp_path.open("w", encoding="utf-8") as handle:
        json.dump(configs, handle, ensure_ascii=False, indent=2)
    temp_path.replace(CONFIG_FILE)


def get_camera_rules(device_id: str) -> Dict[str, Any]:
    with _lock:
        config = _load_all().get(str(device_id))
        return copy.deepcopy(config or empty_camera_rules(str(device_id)))


def update_camera_rules(device_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    global _configs
    updated = normalise_camera_rules(str(device_id), payload)
    updated["updated_at"] = datetime.now().astimezone().isoformat(timespec="seconds")
    with _lock:
        configs = copy.deepcopy(_load_all())
        configs[str(device_id)] = updated
        _save_all(configs)
        _configs = configs
    return copy.deepcopy(updated)


def remove_camera_rules(device_id: str) -> None:
    global _configs
    with _lock:
        configs = copy.deepcopy(_load_all())
        if configs.pop(str(device_id), None) is None:
            return
        _save_all(configs)
        _configs = configs


def enabled_shapes(config: Dict[str, Any], collection: str, shape_type: str) -> List[Dict[str, Any]]:
    return [
        item for item in config.get(collection, [])
        if item.get("enabled", True) and item.get("type") == shape_type
    ]


def point_in_polygon(point: Tuple[float, float], polygon: Iterable[Dict[str, float]]) -> bool:
    """Ray-casting test for a normalized point and polygon."""
    vertices = [(float(item["x"]), float(item["y"])) for item in polygon]
    if len(vertices) < 3:
        return False
    x, y = point
    inside = False
    previous = vertices[-1]
    for current in vertices:
        x1, y1 = previous
        x2, y2 = current
        if ((y1 > y) != (y2 > y)):
            intersect_x = (x2 - x1) * (y - y1) / ((y2 - y1) or 1e-12) + x1
            if x <= intersect_x:
                inside = not inside
        previous = current
    return inside


def containing_lanes(
    config: Dict[str, Any], point: Tuple[float, float]
) -> List[Dict[str, Any]]:
    return [
        lane for lane in enabled_shapes(config, "regions", "lane")
        if point_in_polygon(point, lane["points"])
    ]


def lane_by_id(config: Dict[str, Any], lane_id: Optional[str]) -> Optional[Dict[str, Any]]:
    if not lane_id:
        return None
    for lane in enabled_shapes(config, "regions", "lane"):
        if lane.get("id") == lane_id:
            return lane
    return None


def lane_direction_for_id(
    config: Dict[str, Any], lane_id: Optional[str]
) -> Optional[Tuple[float, float]]:
    if lane_by_id(config, lane_id) is None:
        return None
    for line in enabled_shapes(config, "lines", "lane_direction"):
        if line.get("lane_id") != lane_id:
            continue
        start, end = line["points"][:2]
        return float(end["x"]) - float(start["x"]), float(end["y"]) - float(start["y"])
    return None
