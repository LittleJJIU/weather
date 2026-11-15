"""Weather video reconstruction: presentation.cameras."""
import numpy as np


def choose_target(actors, preferred, *, strict=False):
    if not actors:
        return None
    return next((a for a in actors if a['track_id'] == preferred),
                None if strict else min(actors, key=lambda a: a['track_id']))


def camera_pose(mode, target, bounds, config, zoom=1.0, orbit=0.0):
    (low, high) = [np.asarray(v, float) for v in bounds]
    if mode == 'overview' or target is None:
        center = (low + high) / 2
        altitude = max(18.0, (high[1] - low[1]) * 1.25, (high[0] - low[0]) * 0.85) * zoom
        return (np.r_[center, altitude], np.r_[center, 0.0])
    center = np.asarray(target['position_m'], float)
    if mode == 'follow':
        theta = target['heading_rad'] + orbit
        backward = np.array([np.cos(theta), np.sin(theta)])
        eye = np.r_[center - backward * config['follow_distance_m'] * zoom,
                    config['follow_height_m'] * zoom]
        look = np.r_[center + backward * 5.0, 0.7]
    elif mode == 'oblique':
        theta = -0.7 + orbit
        offset = np.array([np.cos(theta), np.sin(theta)]) * config['oblique_distance_m'] * zoom
        eye = np.r_[center + offset, config['oblique_height_m'] * zoom]
        look = np.r_[center, 0.5]
    else:
        raise ValueError('Unknown camera mode')
    return (eye, look)


def fit_transform(low, high, target_low, target_high):
    """Normalize a generic mesh into an explicit local bounding interval."""
    (low, high, target_low,
     target_high) = [np.asarray(v, float) for v in (low, high, target_low, target_high)]
    if not all((np.isfinite(v).all() for v in (low, high, target_low, target_high))) or np.any(
            high <= low) or np.any(target_high <= target_low):
        raise ValueError('Mesh fitting requires finite nondegenerate bounds')
    scale = (target_high - target_low) / (high - low)
    return (scale, target_low - low * scale)
