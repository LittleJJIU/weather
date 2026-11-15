"""Weather video reconstruction: presentation.data."""
import json
import math
from pathlib import Path
from app.reconstruction.paths import CONFIG_ROOT


def load_config(path=None):
    default_path = CONFIG_ROOT / 'presentation_config.json'
    defaults = json.loads(default_path.read_text(encoding='utf-8'))
    supplied = json.loads(Path(path or default_path).read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) - set(defaults):
        raise ValueError('Unknown presentation configuration')
    config = {**defaults, **supplied}
    if config['surface_mode'] not in ('neutral_auto', 'video_reference'):
        raise ValueError('Unknown presentation surface mode')
    if config['framing_mode'] not in ('automatic', 'fixed'):
        raise ValueError('Unknown camera framing mode')
    if config['visual_style'] not in ('urban', 'diagnostic'):
        raise ValueError('Unknown visual presentation style')
    if any((type(v) not in (int, float) or not math.isfinite(v) for (k, v) in config.items()
            if k not in ('surface_mode', 'framing_mode', 'visual_style'))):
        raise ValueError('Presentation settings must be finite numbers')
    bounds = {
        'preferred_track_id': (0, 100000),
        'oblique_distance_m': (5, 60),
        'oblique_height_m': (2, 40),
        'follow_distance_m': (4, 40),
        'follow_height_m': (1.5, 15),
        'texture_resolution_m': (0.02, 0.5),
        'surface_edge_fade_m': (0.1, 3.0),
        'max_texture_side_px': (256, 4096),
        'export_time_limit_seconds': (15, 900)
    }
    bounds.update(framing_radius_m=(8, 50),
                  framing_smoothing_seconds=(0.2, 3),
                  framing_zoom_speed_mps=(1, 20))
    bounds['framing_elevation_degrees'] = (25, 65)
    for (key, (low, high)) in bounds.items():
        if not low <= config[key] <= high:
            raise ValueError('Presentation setting out of range: ' + key)
    for key in ('preferred_track_id', 'max_texture_side_px', 'export_time_limit_seconds'):
        if type(config[key]) is not int:
            raise ValueError('Presentation setting must be an integer: ' + key)
    return config
