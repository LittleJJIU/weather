"""Weather video reconstruction: replay.refinement."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from copy import deepcopy
from pathlib import Path
import numpy as np
from app.reconstruction.replay.trajectory import box_anchor, project_box, local_motion
from app.reconstruction.scale.geometry import camera_projection


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'pose_refinement_config.json').read_text(encoding='utf-8'))
    supplied = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) != set(defaults):
        raise ValueError('Invalid pose refinement configuration keys')
    for (key, value) in supplied.items():
        if type(value) not in (int, float) or not np.isfinite(value) or (not 0 < value <= 20):
            raise ValueError('Invalid pose refinement parameter: ' + key)
    if type(supplied['maximum_iterations']
            ) is not int or not 1 <= supplied['maximum_iterations'] <= 12:
        raise ValueError('Invalid refinement iteration count')
    if not supplied['heading_stop_speed_mps'] < supplied['heading_start_speed_mps']:
        raise ValueError('Heading hysteresis requires distinct stop/start thresholds')
    if not 0.1 <= supplied['static_identity_min_iou'] <= 1 or supplied['max_bridge_seconds'] > 1:
        raise ValueError('Invalid lifecycle bounds')
    return supplied


def angle_difference(a, b):
    return (np.asarray(a) - b + np.pi) % (2 * np.pi) - np.pi


def solve_banded(normal, rhs):
    """Cholesky solve for a symmetric lower-band matrix, without SciPy."""
    (n, width) = normal.shape
    factor = np.zeros_like(normal)
    for i in range(n):
        for j in range(max(0, i - width + 1), i + 1):
            start = max(0, i - width + 1, j - width + 1)
            ks = np.arange(start, j)
            value = normal[i, i - j] - np.dot(factor[i, i - ks], factor[j, j - ks])
            if i == j:
                if value <= 0 or not np.isfinite(value):
                    raise ValueError('Non-positive pose normal matrix')
                factor[i, 0] = np.sqrt(value)
            else:
                factor[i, i - j] = value / factor[j, 0]
    y = np.zeros(n)
    for i in range(n):
        js = np.arange(max(0, i - width + 1), i)
        y[i] = (rhs[i] - np.dot(factor[i, i - js], y[js])) / factor[i, 0]
    result = np.zeros(n)
    for i in range(n - 1, -1, -1):
        js = np.arange(i + 1, min(n, i + width))
        result[i] = (y[i] - np.dot(factor[js, js - i], result[js])) / factor[i, 0]
    return result


def stable_motion_heading(times, positions, image_anchors, initial_heading, config):
    """Continuous direction confidence plus speed hysteresis; unwrap before hold."""
    (_, velocities) = local_motion(times, positions, config['heading_window_seconds'])
    speed = np.linalg.norm(velocities, axis=1)
    (smoothed_pixels, pixel_velocity) = local_motion(times, image_anchors,
                                                     config['heading_window_seconds'])
    noise = max(1.0, float(np.median(np.linalg.norm(image_anchors - smoothed_pixels, axis=1))))
    signal = np.linalg.norm(pixel_velocity, axis=1) * config['heading_window_seconds'] / noise
    confidence = np.clip((signal - 1) / (config['minimum_motion_signal_to_noise'] * 2), 0.0, 1.0)
    confidence *= np.clip((speed - config['heading_stop_speed_mps']) /
                          (config['heading_start_speed_mps'] - config['heading_stop_speed_mps']),
                          0.0, 1.0)
    observed = np.arctan2(velocities[:, 1], velocities[:, 0])
    (target, weight) = (np.zeros(len(times)), np.zeros(len(times)))
    (previous, moving, pending) = (float(initial_heading), False, None)
    for (i, time) in enumerate(times):
        strong = speed[i] >= config['heading_start_speed_mps'] and signal[i] >= config[
            'minimum_motion_signal_to_noise']
        weak = speed[i] < config['heading_stop_speed_mps'] or signal[i] < 1.0
        if weak:
            (moving, pending) = (False, None)
        elif not moving:
            pending = time if strong and pending is None else pending if strong else None
            if pending is not None and time - pending >= config[
                    'heading_confirmation_seconds'] - 1e-08:
                moving = True
        if moving:
            previous += float(angle_difference(observed[i], previous)) * confidence[i]
            weight[i] = confidence[i]
        target[i] = previous
    reliable = np.flatnonzero(weight > 0.3)
    if len(reliable):
        target[:reliable[0]] = target[reliable[0]]
    return (target, weight)


def fit_pose(times,
             initial,
             anchors,
             dimensions_m,
             camera,
             scale,
             config,
             fixed_heading=False,
             observed_boxes=None,
             box_weights=None,
             size_log_sigma=0.2):
    """Joint XY/yaw Gauss-Newton with robust reprojection and acceleration terms."""
    (times, initial, anchors) = map(lambda x: np.asarray(x, float), (times, initial, anchors))
    count = len(times)
    if count < 4 or not np.all(np.diff(times) > 0):
        return (initial.copy(), {
            'accepted': False,
            'reason': 'insufficient_independent_observations'
        })
    (projection, dimensions) = (camera_projection(camera), np.asarray(dimensions_m) / scale)
    if observed_boxes is not None:
        observed_boxes = np.asarray(observed_boxes, float)
        box_weights = np.ones(count) if box_weights is None else np.asarray(box_weights, float)
        if observed_boxes.shape != (count, 4) or box_weights.shape != (count, ) or (
                not np.isfinite(observed_boxes).all()
        ) or (not np.isfinite(box_weights).all()) or np.any(box_weights < 0) or np.any(
                box_weights > 1) or np.any(observed_boxes[:, 2:] <= observed_boxes[:, :2]) or (
                    not np.isfinite(size_log_sigma)) or (size_log_sigma <= 0):
            raise ValueError('Invalid full-box observations')
    (targets, confidence) = stable_motion_heading(times, initial[:, :2], anchors, initial[0, 2],
                                                  config)
    if fixed_heading:
        (targets, confidence) = (initial[:, 2].copy(), np.ones(count))
    x = initial.copy()
    x[:, 2] = targets

    def anchor_of(row):
        return box_anchor(project_box(row[:2] / scale, dimensions, row[2], projection))

    def log_size_of(row):
        corners = project_box(row[:2] / scale, dimensions, row[2], projection)
        return np.log(np.maximum(np.ptp(corners, axis=0), 1e-06))

    def objective(values, matrix=False):
        (normal, gradient) = (np.zeros((count * 3, 9)), np.zeros(count * 3))
        cost = 0.0

        def add(indices, jacobian, residual, robust=False):
            nonlocal cost
            weight = min(1.0, 2.5 / max(abs(residual), 1e-12)) if robust else 1.0
            cost += 6.25 + 5 * (abs(residual) - 2.5) if robust and abs(
                residual) > 2.5 else residual * residual
            if not matrix:
                return
            for (a, ia) in enumerate(indices):
                gradient[ia] += weight * jacobian[a] * residual
                for b in range(a + 1):
                    ib = indices[b]
                    normal[ia, ia - ib] += weight * jacobian[a] * jacobian[b]

        for (i, row) in enumerate(values):
            pixel = anchor_of(row)
            if matrix:
                jac = np.column_stack([(anchor_of(row + np.eye(3)[axis] * 0.0001) - pixel) / 0.0001
                                       for axis in range(3)])
            else:
                jac = np.zeros((2, 3))
            for axis in range(2):
                add(list(range(3 * i, 3 * i + 3)), jac[axis] / config['anchor_sigma_px'],
                    (pixel[axis] - anchors[i, axis]) / config['anchor_sigma_px'], True)
                sigma = dimensions_m[0] * config['position_prior_sigma_widths']
                add([3 * i + axis], [1 / sigma], (row[axis] - initial[i, axis]) / sigma, True)
            if observed_boxes is not None and box_weights[i] > 0:
                size = log_size_of(row)
                observed = np.log(observed_boxes[i, 2:] - observed_boxes[i, :2])
                size_jac = np.column_stack([(log_size_of(row + np.eye(3)[axis] * 0.0001) - size) /
                                            0.0001
                                            for axis in range(3)]) if matrix else np.zeros((2, 3))
                weight = np.sqrt(box_weights[i]) / size_log_sigma
                for axis in range(2):
                    add(list(range(3 * i, 3 * i + 3)), size_jac[axis] * weight,
                        (size[axis] - observed[axis]) * weight, True)
            sigma_yaw = 0.005 if fixed_heading else config['heading_observation_sigma_rad'] / (
                0.4 + 0.6 * confidence[i])
            add([3 * i + 2], [1 / sigma_yaw],
                float(angle_difference(row[2], targets[i])) / sigma_yaw, True)
        for i in range(1, count - 1):
            (dt1, dt2) = (times[i] - times[i - 1], times[i + 1] - times[i])
            factor = 2 / (dt1 + dt2)
            coefficients = np.array([1 / dt1, -1 / dt1 - 1 / dt2, 1 / dt2]) * factor
            for axis in range(3):
                sigma = config['acceleration_sigma_mps2'] if axis < 2 else config[
                    'heading_acceleration_sigma_radps2']
                jac = coefficients / sigma
                add([3 * (i - 1) + axis, 3 * i + axis, 3 * (i + 1) + axis], jac,
                    float(jac @ values[i - 1:i + 2, axis]), True)
        if matrix:
            normal[:, 0] += 1e-05
        return (cost, normal, gradient)

    original_cost = objective(initial)[0]
    best_cost = objective(x)[0]
    for _ in range(config['maximum_iterations']):
        (_, normal, gradient) = objective(x, True)
        try:
            step = solve_banded(normal, -gradient).reshape(count, 3)
        except ValueError:
            break
        accepted = False
        for fraction in (1.0, 0.5, 0.25, 0.125):
            trial = x + step * fraction
            if fixed_heading:
                trial[:, 2] = targets
            try:
                cost = objective(trial)[0]
            except ValueError:
                continue
            if cost < best_cost:
                (x, best_cost, accepted) = (trial, cost, True)
                break
        if not accepted or np.max(np.abs(step)) * fraction < 0.0001:
            break
    accepted = bool(np.isfinite(x).all() and best_cost < original_cost)
    candidate_errors = [
        float(np.linalg.norm(anchor_of(row) - anchor)) for (row, anchor) in zip(x, anchors)
    ]
    accepted = accepted and np.percentile(candidate_errors, 95) <= config['anchor_sigma_px'] * 4
    result = x if accepted else initial.copy()
    errors = [
        float(np.linalg.norm(anchor_of(row) - anchor)) for (row, anchor) in zip(result, anchors)
    ]
    return (result, {
        'accepted': bool(accepted),
        'objective_before': original_cost,
        'objective_after': best_cost if accepted else original_cost,
        'anchor_error_px_median': float(np.median(errors)),
        'anchor_error_px_p95': float(np.percentile(errors, 95)),
        'motion_heading_trusted_observations': int(np.count_nonzero(confidence > 0.3)),
        'dimensions_optimized': False
    })


def refine_vehicle(vehicle,
                   track,
                   timeline,
                   camera,
                   scale,
                   config,
                   observed_box_map=None,
                   size_log_sigma=0.2):
    result = deepcopy(vehicle)
    samples = {r['frame_index']: r for r in track['samples']}
    (groups, group) = ([], [])
    for (index, state) in enumerate(result['states']):
        if state is None or timeline[index]['padded']:
            if group:
                groups.append(group)
                group = []
        elif index in samples and (not timeline[index]['repeated']):
            group.append(index)
    if group:
        groups.append(group)
    stats = []
    for indices in groups:
        if len(indices) < 4:
            continue
        original = [result['states'][i] for i in indices]
        if all((s['provenance'] == 'stationary_group_median_assumption' for s in original)):
            continue
        times = np.array([timeline[i]['video_time_seconds'] for i in indices])
        poses = np.array([[*s['position_m'], s['heading_rad']] for s in original])
        poses[:, 2] = np.unwrap(poses[:, 2])
        anchors = np.array([samples[i]['tracker_bottom_center_px'] for i in indices])
        (boxes, weights) = (None, None)
        if observed_box_map is not None:
            boxes = np.array([observed_box_map.get(i, [0.0, 0.0, 1.0, 1.0]) for i in indices])
            weights = np.array([float(i in observed_box_map) for i in indices])
            for (j, i) in enumerate(indices):
                if i in observed_box_map:
                    anchors[j] = [(boxes[j, 0] + boxes[j, 2]) / 2, boxes[j, 3]]
        fixed = all((s['heading_status'] == 'manual_fixed_heading' for s in original))
        (fitted, report) = fit_pose(times,
                                    poses,
                                    anchors,
                                    vehicle['dimensions_m_wlh'],
                                    camera,
                                    scale,
                                    config,
                                    fixed,
                                    observed_boxes=boxes,
                                    box_weights=weights,
                                    size_log_sigma=size_log_sigma)
        stats.append({'first_frame': indices[0], 'last_frame': indices[-1], **report})
        if not report['accepted']:
            continue
        (_, velocity) = local_motion(times, fitted[:, :2], config['heading_window_seconds'])
        for index in range(indices[0], indices[-1] + 1):
            (state, row) = (result['states'][index], timeline[index])
            if state is None or row['padded']:
                continue
            if row['repeated']:
                if index and result['states'][index - 1] is not None:
                    previous = result['states'][index - 1]
                    for key in ('position_m', 'center_road_relative', 'heading_rad'):
                        state[key] = deepcopy(previous[key])
                    state['velocity_mps'] = [0.0, 0.0]
                continue
            time = row['video_time_seconds']
            state['position_m'] = [float(np.interp(time, times, fitted[:, a])) for a in range(2)]
            state['center_road_relative'] = (np.array(state['position_m']) / scale).tolist()
            state['heading_rad'] = float(np.interp(time, times, fitted[:, 2]))
            state['velocity_mps'] = [
                float(np.interp(time, times, velocity[:, a])) for a in range(2)
            ]
            state['heading_status'] = 'manual_fixed_heading' if fixed else 'temporal_pose_fit'
            state['pose_refined'] = True
    for (i, row) in enumerate(timeline):
        if row['repeated'] and (
                not row['padded']) and i and result['states'][i] and result['states'][i - 1]:
            for key in ('position_m', 'center_road_relative', 'heading_rad'):
                result['states'][i][key] = deepcopy(result['states'][i - 1][key])
            result['states'][i]['velocity_mps'] = [0.0, 0.0]
    result['pose_fit_segments'] = stats
    return result
