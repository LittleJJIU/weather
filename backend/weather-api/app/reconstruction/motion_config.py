"""Weather video reconstruction: motion config."""
import json
import math
from pathlib import Path
from app.reconstruction.paths import CONFIG_ROOT


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'replay_config.json').read_text(encoding='utf-8'))
    supplied = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) - set(defaults):
        raise ValueError('Unknown replay settings')
    config = {**defaults, **supplied}
    if any(
        (type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in config.values())):
        raise ValueError('Replay settings must be finite positive numbers')
    bounds = {
        'smoothing_window_seconds': (0.1, 1.0),
        'heading_window_seconds': (0.2, 1.5),
        'minimum_heading_speed_mps': (0.05, 2.0),
        'max_interpolation_gap_seconds': (0.05, 0.5),
        'minimum_segment_observations': (3, 30),
        'anchor_solver_iterations': (1, 20),
        'anchor_tolerance_px': (0.05, 2.0),
        'replay_time_limit_seconds': (10, 180)
    }
    for (key, (low, high)) in bounds.items():
        if not low <= config[key] <= high:
            raise ValueError('Replay setting out of range: ' + key)
    for key in ('minimum_segment_observations', 'anchor_solver_iterations',
                'replay_time_limit_seconds'):
        if type(config[key]) is not int:
            raise ValueError('Replay setting must be an integer: ' + key)
    return config
