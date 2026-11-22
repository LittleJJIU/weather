"""Weather video reconstruction: orientation.robust fitting."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
from copy import deepcopy
import numpy as np
from app.reconstruction.orientation.fitting import axis_delta, temporal_path
from app.reconstruction.orientation.features import line_score, axis_errors
from app.reconstruction.scale.box_projection import project_boxes, huber_cost
from app.reconstruction.scale.geometry import camera_projection
from app.reconstruction.replay.trajectory import local_motion


def load_config(path=None):
    default = CONFIG_ROOT / 'orientation/robust_config.json'
    config = json.loads(default.read_text('utf8'))
    supplied = json.loads(Path(path).read_text('utf8')) if path else {}
    if not isinstance(supplied, dict) or set(supplied) - set(config):
        raise ValueError('Unknown robust orientation setting')
    config.update(supplied)
    if any((type(v) not in (int, float) or not np.isfinite(v) or v <= 0 for v in config.values())):
        raise ValueError('Invalid robust orientation configuration')
    bounds = {
        'body_sigma_degrees': (5, 45),
        'body_weight': (0.01, 10),
        'line_weight': (0.01, 10),
        'box_weight': (0.01, 5),
        'source_axis_weight': (0.001, 2),
        'temporal_sigma_degrees_per_second': (5, 90),
        'position_prior_widths': (0.1, 3),
        'edge_sigma_fraction': (0.01, 0.2),
        'maximum_prediction_rate_degrees': (5, 60),
        'minimum_improvement_degrees': (0.1, 15),
        'maximum_line_error_increase_degrees': (0.1, 10),
        'maximum_visible_box_error_increase': (0.001, 0.3),
        'preserve_axis_error_degrees': (1, 30),
        'full_correction_error_degrees': (5, 60)
    }
    if any((not low <= config[key] <= high for (key, (low, high)) in bounds.items())):
        raise ValueError('Robust orientation setting outside numerical limits')
    if type(config['axis_grid_degrees']
            ) is not int or not 1 <= config['axis_grid_degrees'] <= 10 or type(
                config['maximum_pose_iterations']) is not int or (
                    not 1 <= config['maximum_pose_iterations'] <= 12) or (
                        not 0.1 <= config['minimum_motion_quality'] <= 1) or (
                            config['maximum_prediction_seconds']
                            > 1) or (not 0.1 <= config['maximum_position_widths'] <= 2) or (
                                config['preserve_axis_error_degrees']
                                >= config['full_correction_error_degrees']):
        raise ValueError('Robust orientation settings outside bounded limits')
    return config


def edge_residual(predicted, observed, censored):
    value = np.asarray(predicted) - np.asarray(observed)
    censored = np.asarray(censored, bool)
    value = np.where(censored & np.array([True, True, False, False]), np.maximum(value, 0), value)
    return np.where(censored & np.array([False, False, True, True]), np.minimum(value, 0), value)


def profile_xy(initial, angles, dimensions, boxes, censored, projection, scale, config):
    initial = np.asarray(initial, float)
    (angles, dimensions, boxes, censored,
     projection) = map(np.asarray, (angles, dimensions, boxes, censored, projection))
    n = len(initial)
    if initial.shape != (n, 3) or angles.shape != (n, ) or dimensions.shape != (3, ) or (
            boxes.shape != (n, 4)) or (censored.shape != (n, 4)) or (projection.shape != (
                3, 4)) or (not np.isfinite(scale)) or (scale <= 0) or np.any(
                    dimensions <= 0) or np.any(boxes[:, 2:] <= boxes[:, :2]) or any(
                        (not np.isfinite(value).all()
                         for value in (initial, angles, dimensions, boxes, projection))):
        raise ValueError('Invalid fixed-shape censored observations')
    if n == 0:
        return (initial.copy(), np.empty(0), np.empty(0, bool))
    poses = np.c_[initial[:, :2], np.asarray(angles)]
    original = poses.copy()
    width = dimensions[0] / scale
    sigma = np.maximum(3, (boxes[:, 3] - boxes[:, 1]) * config['edge_sigma_fraction'])[:, None]

    def residual(p):
        (projected, valid) = project_boxes(p, dimensions, scale, projection)
        edges = edge_residual(projected, boxes, censored) / sigma
        edges[~valid] = 10000.0
        prior = (p[:, :2] - original[:, :2]) / (width * config['position_prior_widths'])
        return (np.c_[edges, prior], projected, valid)

    (values, predicted, valid) = residual(poses)
    cost = huber_cost(values).sum(axis=1)
    for _ in range(config['maximum_pose_iterations']):
        columns = []
        for axis in (0, 1):
            shifted = poses.copy()
            shifted[:, axis] += width * 0.001
            columns.append((residual(shifted)[0] - values) / (width * 0.001))
        jac = np.stack(columns, axis=2)
        weights = np.minimum(1, 2.5 / np.maximum(np.abs(values), 1e-09))
        normal = np.einsum('nri,nr,nrj->nij', jac, weights, jac) + np.eye(2)[None] * 1e-05
        rhs = -np.einsum('nri,nr,nr->ni', jac, weights, values)
        step = np.linalg.solve(normal, rhs[:, :, None])[:, :, 0]
        step = np.clip(step, -width * 0.5, width * 0.5)
        improved_any = False
        for fraction in (1.0, 0.5, 0.25):
            candidate = poses.copy()
            candidate[:, :2] += step * fraction
            candidate[:, :2] = np.clip(candidate[:, :2],
                                       original[:, :2] - width * config['maximum_position_widths'],
                                       original[:, :2] + width * config['maximum_position_widths'])
            (v, b, ok) = residual(candidate)
            score = huber_cost(v).sum(axis=1)
            improved = score < cost - 1e-08
            poses[improved] = candidate[improved]
            values[improved] = v[improved]
            predicted[improved] = b[improved]
            cost[improved] = score[improved]
            valid[improved] = ok[improved]
            improved_any |= bool(np.any(improved))
        if not improved_any:
            break
    return (poses, np.mean(huber_cost(values[:, :4]), axis=1), valid)


def motion_reference(records, times, config):
    good = [
        r for r in records
        if r['axis_rad'] is not None and r['motion_quality'] >= config['minimum_motion_quality']
    ]
    if len(good) < 2:
        return None
    t = np.array([r['seconds'] for r in good])
    angles = np.unwrap([r['axis_rad'] for r in good])
    quality = np.array([r['motion_quality'] for r in good])
    target = np.interp(times, t, angles)
    weight = np.interp(times, t, quality)
    for leading in (True, False):
        selected = times < t[0] if leading else times > t[-1]
        endpoint = 0 if leading else -1
        local = np.flatnonzero(np.abs(t - t[endpoint]) <= 0.8)
        rate = float(np.median(np.diff(angles[local]) /
                               np.diff(t[local]))) if len(local) > 1 else 0.0
        rate = np.clip(rate, -np.radians(config['maximum_prediction_rate_degrees']),
                       np.radians(config['maximum_prediction_rate_degrees']))
        dt = times[selected] - t[endpoint]
        target[selected] = angles[endpoint] + rate * np.clip(
            dt, -config['maximum_prediction_seconds'], config['maximum_prediction_seconds'])
        weight[selected] *= np.exp(-np.abs(dt) / 0.6)
    return (target, weight)


def metrics(vehicle, records, camera, scale):
    projection = camera_projection(camera)
    motion = []
    lines = []
    geometry = []
    clean = []
    for row in records:
        state = vehicle['states'][row['frame_index']]
        if state is None:
            continue
        angle = state['heading_rad']
        if row['axis_rad'] is not None and row['motion_quality'] >= 0.45:
            motion.append(abs(float(np.degrees(axis_delta(angle, row['axis_rad'])))))
        if len(row['lines']) >= 3:
            lines.extend(np.degrees(axis_errors(row['lines'], [angle], projection)[0]).tolist())
        (box, valid) = project_boxes([[*np.asarray(state['position_m']) / scale, angle]],
                                     vehicle['dimensions_m_wlh'], scale, projection)
        if not valid[0]:
            return {'valid': False}
        error = np.mean(np.abs(edge_residual(box[0], row['box'], row['censored_sides']))) / max(
            1, row['box'][3] - row['box'][1])
        geometry.append(error)
        if not any(row['censored_sides']) and len(row['lines']) >= 5 and (len(
                row['lines']) >= 0.6 * max(1, row['raw_line_count'])):
            clean.append(error)
    return {
        'valid': True,
        'body_motion_median_degrees': float(np.median(motion)) if motion else None,
        'body_motion_p90_degrees': float(np.percentile(motion, 90)) if motion else None,
        'body_motion_samples': len(motion),
        'clean_line_median_degrees': float(np.median(lines)) if lines else None,
        'visible_box_error': float(np.median(geometry)) if geometry else None,
        'clean_box_error': float(np.median(clean)) if clean else None
    }


def fit(vehicle, records, timeline, camera, scale, config, mode='co_motion'):
    if mode not in ('co_motion', 'lines_only'):
        raise ValueError('Unknown co-motion experiment mode')
    result = deepcopy(vehicle)
    report = {'track_id': str(vehicle['track_id']), 'accepted': False, 'mode': mode}
    if vehicle.get('confirmed_stationary'):
        return (result, {**report, 'reason': 'confirmed_stationary_preserved'})
    training = records[::2]
    audit = records[1::2]
    if len(training) < 2 or not audit:
        return (result, {**report, 'reason': 'insufficient_temporal_evidence'})
    times = np.array([r['seconds'] for r in training])
    reference = motion_reference(training, times, config)
    if reference is None:
        return (result, {**report, 'reason': 'insufficient_co_moving_evidence'})
    (target, quality) = reference
    angles = np.radians(np.arange(0, 180, config['axis_grid_degrees']))
    count = len(angles)
    source = np.array([[
        *np.asarray(vehicle['states'][r['frame_index']]['position_m']) / scale,
        vehicle['states'][r['frame_index']]['heading_rad']
    ] for r in training])
    boxes = np.array([r['box'] for r in training])
    censored = np.array([r['censored_sides'] for r in training])
    (poses, box_cost, valid) = profile_xy(np.repeat(source, count, axis=0),
                                          np.tile(angles, len(source)), vehicle['dimensions_m_wlh'],
                                          np.repeat(boxes, count, axis=0),
                                          np.repeat(censored, count, axis=0),
                                          camera_projection(camera), scale, config)
    costs = box_cost.reshape(-1, count) * config['box_weight']
    for (i, row) in enumerate(training):
        if len(row['lines']) >= 3:
            strength = min(1,
                           len(row['lines']) / 8) * min(
                               1,
                               len(row['lines']) / max(1, row['raw_line_count']))
            costs[i] += config['line_weight'] * strength * line_score(
                row['lines'], angles, camera_projection(camera), {'line_angle_sigma_degrees': 6})
        if mode == 'co_motion':
            deviation = axis_delta(angles, target[i]) / np.radians(config['body_sigma_degrees'])
            costs[i] += config['body_weight'] * quality[i] * huber_cost(deviation)
        costs[i] += config['source_axis_weight'] * (axis_delta(angles, source[i, 2]) /
                                                    np.radians(30))**2
    costs[~valid.reshape(-1, count)] += 100000.0
    path = temporal_path(costs, times, angles, config)
    chosen = np.unwrap(angles[path] * 2) / 2
    reference_angle = target[0] if mode == 'co_motion' else source[0, 2]
    chosen += round((reference_angle - chosen[0]) / np.pi) * np.pi
    indices = [i for (i, r) in enumerate(vehicle['states']) if r is not None]
    stamps = np.array([timeline[i]['video_time_seconds'] for i in indices])
    heading = np.interp(stamps, times, chosen)
    old_heading = np.array([vehicle['states'][i]['heading_rad'] for i in indices])
    full_reference = motion_reference(training, stamps, config)
    disagreement = np.degrees(np.abs(axis_delta(old_heading, full_reference[0])))
    blend = np.clip(
        (disagreement - config['preserve_axis_error_degrees']) /
        (config['full_correction_error_degrees'] - config['preserve_axis_error_degrees']), 0, 1)
    if mode == 'lines_only':
        blend[:] = 1
    reliable_times = np.array([
        r['seconds'] for r in training
        if r['axis_rad'] is not None and r['motion_quality'] >= config['minimum_motion_quality']
    ])
    distance = np.min(np.abs(stamps[:, None] - reliable_times[None, :]), axis=1)
    blend[distance > config['maximum_prediction_seconds']] = 0
    heading = old_heading + axis_delta(heading, old_heading) * blend
    oldposes = np.array([[
        *np.asarray(vehicle['states'][r['frame_index']]['position_m']) / scale,
        vehicle['states'][r['frame_index']]['heading_rad']
    ] for r in training])
    record_times = times
    (fitted, _, _) = profile_xy(oldposes, np.interp(record_times, stamps, heading),
                                vehicle['dimensions_m_wlh'], np.array([r['box'] for r in training]),
                                np.array([r['censored_sides'] for r in training]),
                                camera_projection(camera), scale, config)
    for (j, index) in enumerate(indices):
        state = result['states'][index]
        old = vehicle['states'][index]
        position = np.array(
            [np.interp(stamps[j], record_times, fitted[:, axis]) for axis in (0, 1)]) * scale
        state['position_m'] = (np.asarray(old['position_m']) + blend[j] *
                               (position - old['position_m'])).tolist()
        state['center_road_relative'] = (np.asarray(state['position_m']) / scale).tolist()
        state['heading_rad'] = float(heading[j])
        state['heading_status'] = 'co_motion_censored_pose'
        state['orientation_image_support'] = float(full_reference[1][j])
    if len(stamps) > 1:
        (_, velocity) = local_motion(stamps,
                                     np.array([result['states'][i]['position_m'] for i in indices]),
                                     0.4)
        for (i, value) in zip(indices, velocity):
            result['states'][i]['velocity_mps'] = value.tolist()
    for (i, row) in enumerate(timeline):
        if i and row['repeated'] and (result['states'][i] is not None) and (result['states'][i - 1]
                                                                            is not None):
            for key in ('position_m', 'center_road_relative', 'heading_rad'):
                result['states'][i][key] = deepcopy(result['states'][i - 1][key])
            result['states'][i]['velocity_mps'] = [0.0, 0.0]
    before = metrics(vehicle, audit, camera, scale)
    after = metrics(result, audit, camera, scale)
    movement = before.get('body_motion_median_degrees') is not None and after.get(
        'body_motion_median_degrees') is not None
    checks = {
        'finite':
        after.get('valid', False),
        'heldout_motion_improved':
        movement and after['body_motion_median_degrees']
        <= before['body_motion_median_degrees'] - config['minimum_improvement_degrees'],
        'visible_box_not_severely_worse':
        after.get('visible_box_error', 1)
        <= before.get('visible_box_error', 0) + config['maximum_visible_box_error_increase'],
        'clean_lines_not_worse':
        before.get('clean_line_median_degrees') is None
        or after.get('clean_line_median_degrees', 999)
        <= before['clean_line_median_degrees'] + config['maximum_line_error_increase_degrees']
    }
    report.update(
        before=before,
        after=after,
        checks=checks,
        accepted=bool(all(checks.values())),
        training_frames=[r['frame_index'] for r in training],
        audit_frames=[r['frame_index'] for r in audit],
        maximum_yaw_change_degrees=float(
            np.degrees(np.abs(axis_delta(heading, old_heading))).max()),
        limited_evidence=after.get('body_motion_samples', 0) < 3,
        note=
        'Audit motion frames excluded from yaw fitting; proxies from the same video, not independent 3D ground truth.'
    )
    return (result, report)
