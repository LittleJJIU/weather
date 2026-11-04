"""Immutable spatial context saved with an event, independent of the LLM."""
import copy
import hashlib
import json
import math

THRESHOLD_FIELDS = (
    "speed_limit_kmh", "parking_limit", "congestion_occupancy_percent",
    "congestion_slow_ratio_percent", "congestion_motion_threshold",
    "congestion_confirm_seconds", "congestion_intersection_seconds",
)


def rule_snapshot(device_id, frame_size, *, rules=None, settings=None):
    from app.core.camera_rules import get_camera_rules, normalise_camera_rules
    if rules is None:
        rules = get_camera_rules(device_id)
    if settings is None:
        from app.core.rules import anomaly_config
        settings = anomaly_config
    thresholds = {key: float(settings[key]) for key in THRESHOLD_FIELDS
                  if type(settings.get(key)) in (int, float) and math.isfinite(settings[key])}
    snapshot = {"schema_version": 1, "coordinate_system": "normalized_top_left_xy",
                "frame_size": list(frame_size), "rules": normalise_camera_rules(device_id, rules),
                "thresholds": thresholds}
    digest = hashlib.sha256(json.dumps(snapshot, sort_keys=True, ensure_ascii=True).encode()).hexdigest()
    return copy.deepcopy({**snapshot, "snapshot_id": digest})
