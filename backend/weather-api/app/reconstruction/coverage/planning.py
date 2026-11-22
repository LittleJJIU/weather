"""Weather video reconstruction: coverage.planning."""
import json
import math
from pathlib import Path
from app.reconstruction.paths import CONFIG_ROOT


def load_config(path=None):
    default_path = CONFIG_ROOT / 'coverage_config.json'
    config = json.loads(default_path.read_text(encoding='utf-8'))
    supplied = json.loads(Path(path or default_path).read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) - set(config):
        raise ValueError('Unknown coverage configuration')
    config.update(supplied)
    count = config['minimum_size_observations']
    if type(count) is not int or not 3 <= count <= 100:
        raise ValueError('Size observation minimum must be an integer in [3, 100]')
    for (key, low, high) in (('limited_size_min_prior_ratio', 0.2,
                              1.0), ('limited_size_max_prior_ratio', 1.0, 3.0),
                             ('default_stationary_heading_degrees', -180.0, 180.0)):
        value = config[key]
        if type(value) not in (int,
                               float) or not math.isfinite(value) or (not low <= value <= high):
            raise ValueError('Invalid coverage setting: ' + key)
    classes = config['class_dimensions_wlh_m']
    if not isinstance(classes, dict) or len(classes) > 12:
        raise ValueError('Class size assumptions must be a bounded dictionary')
    for (name, dims) in classes.items():
        if not isinstance(name, str) or not isinstance(dims, list) or len(dims) != 3:
            raise ValueError('Class dimensions must contain W/L/H')
        if any((type(v) not in (int, float) or not math.isfinite(v) for v in dims)):
            raise ValueError('Class dimensions must be finite')
        if not (0.3 <= dims[0] <= 4 and 0.5 <= dims[1] <= 20 and (0.3 <= dims[2] <= 5)):
            raise ValueError('Class size assumption exceeds bounded experiment limits')
    overrides = config['stationary_heading_overrides_degrees']
    if not isinstance(overrides, dict) or len(overrides) > 100:
        raise ValueError('Heading overrides must be a bounded dictionary')
    for (key, value) in overrides.items():
        if not key.isdigit() or type(value) not in (int, float) or (not math.isfinite(value)) or (
                not -180 <= value <= 180):
            raise ValueError('Invalid per-track stationary heading')
    return config
