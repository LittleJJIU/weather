"""Weather video reconstruction: orientation.motion guidance."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
import numpy as np
from app.reconstruction.orientation.evidence import motion_evidence
from app.reconstruction.orientation.features import axis_family_errors, line_score


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'motion_guidance_config.json').read_text(encoding='utf8'))
    config = json.loads(Path(path).read_text(encoding='utf8'))
    if not isinstance(config, dict) or set(config) != set(defaults):
        raise ValueError('Invalid motion guidance configuration')
    bounds = {
        'motion_prior_weight': (0.05, 5),
        'motion_sigma_degrees': (3, 30),
        'maximum_motion_sigma_degrees': (10, 60),
        'turn_relaxation_seconds': (0.05, 2),
        'role_sigma_degrees': (2, 20),
        'outlier_likelihood': (0.01, 0.5),
        'maximum_group_blend': (0.1, 1),
        'minimum_effective_role_lines': (0.5, 10),
        'flow_check_window_seconds': (0.1, 1.5),
        'flow_alignment_sigma_degrees': (5, 45),
        'minimum_flow_pairs': (1, 8)
    }
    for (k, (low, high)) in bounds.items():
        v = config[k]
        if type(v) not in (int, float) or not np.isfinite(v) or (not low <= v <= high):
            raise ValueError('Invalid motion guidance setting: ' + k)
    if type(config['minimum_flow_pairs']
            ) is not int or config['maximum_motion_sigma_degrees'] < config['motion_sigma_degrees']:
        raise ValueError('Invalid motion guidance bounds')
    return config


def prepare_rows(records, group, timeline, camera, projection, body_records, config):
    """Recompute local tangents; independently check against cached body flow."""
    movement = motion_evidence(group, timeline, camera)
    all_rows = group['all_rows']
    times = np.array([timeline[r['frame_index']]['video_time_seconds'] for r in all_rows])
    axes = np.array([movement[r['frame_index']]['motion_axis_rad'] for r in all_rows])
    reliability = np.array([movement[r['frame_index']]['motion_reliability'] for r in all_rows])
    rates = np.zeros(len(times))
    if len(times) > 1:
        delta = (np.diff(axes) + np.pi / 2) % np.pi - np.pi / 2
        interval = np.diff(times)
        pair_reliable = (np.minimum(reliability[:-1], reliability[1:])
                         > 0.5) & (interval > 0) & (interval <= config['flow_check_window_seconds'])
        rates[1:] = np.where(pair_reliable,
                             np.abs(np.degrees(delta)) / np.maximum(interval, 1e-06), 0.0)
    by_frame = {r['frame_index']: i for (i, r) in enumerate(all_rows)}
    result = []
    usable = [r for r in body_records if r['body_motion']['status'] == 'usable']
    for record in records:
        row = dict(record['row'])
        i = by_frame[row['frame_index']]
        time = times[i]
        row.update(movement[row['frame_index']])
        nearby = np.abs(times - time) <= config['flow_check_window_seconds']
        rate = float(np.median(rates[nearby]))
        sigma = min(config['maximum_motion_sigma_degrees'],
                    config['motion_sigma_degrees'] + rate * config['turn_relaxation_seconds'])
        pairs = [
            r for r in usable
            if abs(r['row']['seconds'] - time) <= config['flow_check_window_seconds']
        ]
        alignment = 0.0
        flow_error = None
        if len(pairs) >= config['minimum_flow_pairs']:
            velocities = np.array([
                np.array(r['body_motion']['translation_px']) / r['body_motion']['elapsed_seconds']
                for r in pairs
            ])
            velocity = np.median(velocities, axis=0)
            length = float(np.linalg.norm(velocity))
            angle = row['motion_axis_rad']
            vp = projection[:, 0] * np.cos(angle) + projection[:, 1] * np.sin(angle)
            midpoint = (np.array(row['box'][:2]) + row['box'][2:]) / 2
            projected = vp[:2] - vp[2] * midpoint
            den = length * float(np.linalg.norm(projected))
            if den > 1e-06:
                flow_error = float(
                    np.degrees(np.arccos(np.clip(abs(np.dot(velocity, projected)) / den, 0, 1))))
                alignment = float(
                    np.exp(-0.5 * (flow_error / config['flow_alignment_sigma_degrees'])**2))
        raw = float(row['motion_reliability'])
        row.update(motion_raw_reliability=raw,
                   motion_reliability=raw * alignment * config['motion_sigma_degrees'] / sigma,
                   motion_sigma_degrees=sigma,
                   motion_turn_rate_degrees_per_second=rate,
                   motion_flow_pairs=len(pairs),
                   motion_flow_alignment_error_degrees=flow_error)
        result.append({'row': row, 'feature': record['feature']})
    return result


def roles(lines, motion_axis, projection, motion_sigma, config):
    lines = np.asarray(lines, float).reshape(-1, 4)
    if not len(lines):
        return (np.empty((0, 3)), np.empty(0))
    errors = axis_family_errors(lines, [motion_axis], projection)[0]
    sigma = np.deg2rad(np.hypot(config['role_sigma_degrees'], motion_sigma))
    likelihood = np.exp(-0.5 * (errors / sigma)**2)
    probabilities = likelihood / (likelihood.sum(axis=1, keepdims=True) +
                                  config['outlier_likelihood'])
    planar = probabilities[:, :2].sum(axis=1)
    contrast = np.abs(probabilities[:, 0] - probabilities[:, 1]) / np.maximum(planar, 1e-09)
    information = planar * (1 - probabilities[:, 2]) * contrast
    return (probabilities, information)


def prior_cost(angles, row, config):
    reliability = float(row.get('motion_reliability', 0.0))
    if reliability <= 0:
        return np.zeros(len(angles))
    difference = (np.asarray(angles) - row['motion_axis_rad'] + np.pi / 2) % np.pi - np.pi / 2
    sigma = np.deg2rad(row.get('motion_sigma_degrees', config['motion_sigma_degrees']))
    residual = np.abs(difference) / sigma
    robust = np.where(residual <= 2, residual**2, 4 * residual - 4)
    return config['motion_prior_weight'] * reliability * robust


def directional_score(lines, angles, projection, row, orientation_config, config, mode):
    if mode not in ('prior_only', 'grouped'):
        raise ValueError('Unknown motion guidance mode')
    legacy = line_score(lines, angles, projection, orientation_config)
    (probabilities,
     information) = roles(lines, row['motion_axis_rad'], projection,
                          row.get('motion_sigma_degrees', config['motion_sigma_degrees']), config)
    effective = float(information.sum())
    blend = 0.0
    if mode == 'grouped' and effective >= config['minimum_effective_role_lines']:
        array = np.asarray(lines, float).reshape(-1, 4)
        lengths = np.linalg.norm(array[:, 2:] - array[:, :2], axis=1)
        weights = np.minimum(lengths, np.median(lengths) * 2) * information
        planar = probabilities[:, :2] / np.maximum(probabilities[:, :2].sum(axis=1, keepdims=True),
                                                   1e-09)
        error = axis_family_errors(lines, angles, projection)[:, :, :2]
        residual = np.minimum(error / np.deg2rad(orientation_config['line_angle_sigma_degrees']),
                              3.0)**2
        grouped = np.average(np.sum(residual * planar[None], axis=2), axis=1, weights=weights)
        blend = config['maximum_group_blend'] * float(row.get('motion_reliability', 0.0))
        legacy = legacy * (1 - blend) + grouped * blend
    return (legacy, {
        'effective_role_lines': effective,
        'group_blend': blend,
        'line_role_probabilities_lwv': probabilities.tolist()
    })
