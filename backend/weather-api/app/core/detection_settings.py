"""Persistent, model-driven settings for 2D detection."""

from __future__ import annotations

import copy
import json
import os
import threading
from pathlib import Path
from typing import Any, Dict, List, Optional

import yaml
from app.core.paths import migrated_backend_path, runtime_config_path


BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent.parent
CONFIG_FILE = runtime_config_path("detection_config.json")
DEFAULT_CLASSES_FILE = BACKEND_ROOT / "models" / "2Ddetect" / "classes.yaml"

TRAFFIC_ACTOR_CLASSES = {"car", "bus", "truck", "micromobility", "bicycle", "motorcycle"}
COLOR_PALETTE = [
    "#00eaff", "#a78bfa", "#22c55e", "#f59e0b",
    "#ef4444", "#3b82f6", "#f97316", "#ec4899",
]

_lock = threading.RLock()
_settings: Optional[Dict[str, Any]] = None


def _configured_classes_path() -> Path:
    value = os.getenv("INFERENCE_CLASSES_PATH")
    if not value:
        return DEFAULT_CLASSES_FILE
    path = Path(value).expanduser()
    if not path.is_absolute():
        # Accept model paths from pre-integration local .env files.
        if path.parts[:2] == ("backend", "models"):
            path = Path("backend/weather-api") / Path(*path.parts[1:])
        path = PROJECT_ROOT / path
    return Path(migrated_backend_path(str(path))).resolve()


def get_class_catalog() -> List[Dict[str, Any]]:
    """Read the class list from model metadata; the frontend never hard-codes it."""
    path = _configured_classes_path()
    with path.open("r", encoding="utf-8") as handle:
        payload = yaml.safe_load(handle) or {}
    names = payload.get("names", {})
    if isinstance(names, list):
        pairs = enumerate(names)
    else:
        pairs = sorted(((int(key), value) for key, value in names.items()))
    return [
        {"id": int(class_id), "name": str(name), "display_name": str(name)}
        for class_id, name in pairs
    ]


def _default_threshold() -> float:
    try:
        with _configured_classes_path().open("r", encoding="utf-8") as handle:
            payload = yaml.safe_load(handle) or {}
        yaml_default = payload.get("inference_defaults", {}).get("conf")
        return float(os.getenv("INFERENCE_CONF_THRESHOLD", yaml_default or 0.25))
    except Exception:
        return float(os.getenv("INFERENCE_CONF_THRESHOLD", "0.25"))


def default_profile() -> Dict[str, Any]:
    catalog = get_class_catalog()
    names = [item["name"] for item in catalog]
    threshold = _default_threshold()
    return {
        "visible_classes": names.copy(),
        "analytics_classes": [name for name in names if name.lower() in TRAFFIC_ACTOR_CLASSES],
        "inference_classes": names.copy(),
        "class_thresholds": {name: threshold for name in names},
        "class_colors": {
            name: COLOR_PALETTE[index % len(COLOR_PALETTE)]
            for index, name in enumerate(names)
        },
        "show_labels": True,
        "show_confidence": True,
        "show_track_id": False,
    }


def _normalise_profile(profile: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    defaults = default_profile()
    source = profile or {}
    valid_names = set(defaults["visible_classes"])
    result = copy.deepcopy(defaults)

    for field in ("visible_classes", "analytics_classes", "inference_classes"):
        if field in source and isinstance(source[field], list):
            result[field] = [
                name for name in source[field]
                if isinstance(name, str) and name in valid_names
            ]

    for name in valid_names:
        raw_threshold = (source.get("class_thresholds") or {}).get(
            name, defaults["class_thresholds"][name]
        )
        try:
            result["class_thresholds"][name] = min(1.0, max(0.0, float(raw_threshold)))
        except (TypeError, ValueError):
            pass

        raw_color = (source.get("class_colors") or {}).get(name)
        if isinstance(raw_color, str) and len(raw_color) == 7 and raw_color.startswith("#"):
            try:
                int(raw_color[1:], 16)
                result["class_colors"][name] = raw_color
            except ValueError:
                pass

    for field in ("show_labels", "show_confidence", "show_track_id"):
        if field in source:
            result[field] = bool(source[field])
    return result


def _load() -> Dict[str, Any]:
    global _settings
    with _lock:
        if _settings is not None:
            return _settings
        saved: Dict[str, Any] = {}
        if CONFIG_FILE.is_file():
            try:
                with CONFIG_FILE.open("r", encoding="utf-8") as handle:
                    saved = json.load(handle)
            except Exception as exc:
                print(f"[DetectionSettings] Failed to load config: {exc}")
        _settings = {
            "global_profile": _normalise_profile(saved.get("global_profile")),
            "device_overrides": {
                str(device_id): _normalise_profile(profile)
                for device_id, profile in (saved.get("device_overrides") or {}).items()
                if isinstance(profile, dict)
            },
        }
        return _settings


def get_detection_settings() -> Dict[str, Any]:
    with _lock:
        settings = copy.deepcopy(_load())
    return {
        "catalog": get_class_catalog(),
        "default_profile": default_profile(),
        **settings,
    }


def get_detection_profile(device_id: Optional[str] = None) -> Dict[str, Any]:
    settings = _load()
    with _lock:
        if device_id is not None and str(device_id) in settings["device_overrides"]:
            return copy.deepcopy(settings["device_overrides"][str(device_id)])
        return copy.deepcopy(settings["global_profile"])


def update_detection_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    global _settings
    global_profile = _normalise_profile(payload.get("global_profile"))
    device_overrides = {
        str(device_id): _normalise_profile(profile)
        for device_id, profile in (payload.get("device_overrides") or {}).items()
        if isinstance(profile, dict)
    }
    updated = {
        "global_profile": global_profile,
        "device_overrides": device_overrides,
    }
    with _lock:
        temp_path = CONFIG_FILE.with_suffix(".json.tmp")
        with temp_path.open("w", encoding="utf-8") as handle:
            json.dump(updated, handle, indent=2, ensure_ascii=False)
        temp_path.replace(CONFIG_FILE)
        _settings = updated
    return get_detection_settings()


def remove_device_override(device_id: str) -> None:
    """Remove stale per-camera settings when a device is deleted."""
    settings = _load()
    with _lock:
        if str(device_id) not in settings["device_overrides"]:
            return
        updated = copy.deepcopy(settings)
        updated["device_overrides"].pop(str(device_id), None)
    update_detection_settings(updated)
