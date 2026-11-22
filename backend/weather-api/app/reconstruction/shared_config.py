"""Weather video reconstruction: shared config."""
import json
import math
from app.reconstruction.paths import CONFIG_ROOT


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'multiframe_config.json').read_text(encoding='utf-8'))
    supplied = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) - set(defaults):
        raise ValueError('Unknown multi-frame settings')
    config = {**defaults, **supplied}
    if any(
        (type(v) not in (int, float) or not math.isfinite(v) or v <= 0 for v in config.values())):
        raise ValueError('Multi-frame settings must be finite positive numbers')
    for (key, minimum, maximum) in (('min_train_frames', 3, 200), ('min_holdout_frames', 3, 100),
                                    ('joint_iterations', 1, 50), ('pose_iterations', 1, 30)):
        if type(config[key]) is not int or not minimum <= config[key] <= maximum:
            raise ValueError('Invalid integer setting: ' + key)
    if not (0.1 <= config['holdout_fraction'] <= 0.5 and 0.05 <= config['split_gap_seconds'] <= 2
            and (0.1 <= config['huber_delta_px'] <= 10) and
            (config['dimension_convergence_fraction'] <= 0.01) and
            (1 <= config['max_dimension_condition'] <= 10000) and
            (config['iou_degradation_tolerance'] <= 0.1) and
            (config['min_holdout_coverage'] <= 1) and (config['tangent_error_tolerance_px'] <= 2)):
        raise ValueError('Multi-frame settings exceed bounded experiment limits')
    return config
