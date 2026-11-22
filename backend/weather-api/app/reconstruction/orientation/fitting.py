"""Weather video reconstruction: orientation.fitting."""
import numpy as np
from app.reconstruction.orientation.features import line_score, axis_errors
from app.reconstruction.scale.box_projection import fit_boxes, box_features


def axis_delta(a, b):
    return (np.asarray(a) - b + np.pi / 2) % np.pi - np.pi / 2


def split_lines(lines):
    lines = np.asarray(lines, float).reshape(-1, 4)
    return (lines[np.arange(len(lines)) % 3 != 2], lines[np.arange(len(lines)) % 3 == 2])


def temporal_path(costs, times, angles, config, static=False):
    if static:
        index = int(np.argmin(np.mean(costs, axis=0)))
        return np.full(len(times), index, dtype=int)
    previous = costs[0].copy()
    parents = []
    difference = axis_delta(angles[:, None], angles[None, :])
    for i in range(1, len(times)):
        sigma = np.deg2rad(config['temporal_sigma_degrees_per_second']) * max(
            0.05, times[i] - times[i - 1])
        transition = (difference / sigma)**2
        total = previous[:, None] + transition
        parent = np.argmin(total, axis=0)
        previous = total[parent, np.arange(len(angles))] + costs[i]
        parents.append(parent)
    path = [int(np.argmin(previous))]
    for parent in reversed(parents):
        path.append(int(parent[path[-1]]))
    return np.array(path[::-1])


def fit_vehicle(rows,
                features,
                dimensions_m,
                scale,
                projection,
                box_config,
                config,
                static=False,
                *,
                motion_state=None,
                dimension_mode='shared',
                guidance=None):
    if dimension_mode not in ('fixed', 'shared'):
        raise ValueError('Unknown dimension fitting mode')
    if motion_state is not None:
        if motion_state not in ('stationary', 'moving', 'uncertain'):
            raise ValueError('Unknown image motion state')
        static = motion_state == 'stationary'
    usable = [(row, feature) for (row, feature) in zip(rows, features)
              if feature['status'] == 'usable']
    if len(usable) < 3:
        return {
            'status': 'insufficient_orientation_evidence',
            'accepted': False,
            'usable_frames': len(usable)
        }
    (rows, features) = map(list, zip(*usable))
    times = np.array([row['seconds'] for row in rows])
    angles = np.deg2rad(np.arange(0, 180, config['axis_grid_degrees']))
    initial = np.array([row['pose_relative'] for row in rows])
    observed = np.array([row['box'] for row in rows])
    prior = np.asarray(dimensions_m, float)
    partitions = [split_lines(f['lines']) for f in features]
    from app.reconstruction.scale.box_projection import project_boxes
    (old_boxes, valid) = project_boxes(initial, np.tile(prior, (len(rows), 1)), scale, projection)
    original_size_errors = np.mean(
        np.abs(box_features(old_boxes)[:, 2:] - box_features(observed)[:, 2:]), axis=1)
    guided = guidance is not None and motion_state == 'moving' and (not static)
    guidance_reports = []
    if guided:
        from app.reconstruction.orientation.motion_guidance import directional_score, prior_cost
        train_cost = []
        for (row, (train, _)) in zip(rows, partitions):
            (cost, report) = directional_score(train, angles, projection, row, config,
                                               guidance['config'], guidance['mode'])
            train_cost.append(cost)
            guidance_reports.append(report)
        train_cost = np.asarray(train_cost)
    else:
        train_cost = np.array(
            [line_score(train, angles, projection, config) for (train, _) in partitions])
    (frame_count, angle_count) = (len(rows), len(angles))

    def profile(dimensions):
        hypotheses = np.repeat(initial, angle_count, axis=0)
        hypotheses[:, 2] = np.tile(angles, frame_count)
        (fitted, predicted, box_cost) = fit_boxes(hypotheses,
                                                  np.tile(dimensions, (len(hypotheses), 1)),
                                                  np.repeat(observed, angle_count, axis=0), scale,
                                                  projection, box_config,
                                                  np.ones(len(hypotheses), bool))
        targets = np.repeat(observed, angle_count, axis=0)
        sizes = np.tile(targets[:, 2:] - targets[:, :2], (1, 2))
        missed = np.maximum(
            np.column_stack([predicted[:, :2] - targets[:, :2], targets[:, 2:] - predicted[:, 2:]])
            / sizes - 0.03, 0)
        coverage = np.mean((missed / 0.1)**2, axis=1).reshape(frame_count, angle_count)
        costs = config['edge_weight'] * train_cost + config['box_weight'] * box_cost.reshape(
            frame_count, angle_count) + config['coverage_weight'] * coverage
        feasible = np.ones((frame_count, angle_count), bool)
        if dimension_mode == 'fixed':
            size_errors = np.mean(
                np.abs(box_features(predicted)[:, 2:] - box_features(targets)[:, 2:]),
                axis=1).reshape(frame_count, angle_count)
            feasible = size_errors <= original_size_errors[:, None] + config[
                'maximum_size_log_error_increase']
            costs[~feasible] += 1000000.0
        if static:
            reference = initial[0, 2] + float(np.median(axis_delta(initial[:, 2], initial[0, 2])))
            outside_role = np.abs(axis_delta(
                angles, reference)) > np.deg2rad(config['static_axis_role_limit_degrees']) + 1e-09
            costs[:, outside_role] += 1000000.0
        for (i, row) in enumerate(rows):
            if guided:
                costs[i] += prior_cost(angles, row, guidance['config'])
            elif not static and row.get('motion_reliability', 0) > 0:
                deviation = np.abs(axis_delta(angles, row['motion_axis_rad']))
                branch = np.maximum(deviation - np.pi / 4, 0) / np.deg2rad(15)
                costs[i] += config['motion_branch_weight'] * row['motion_reliability'] * branch**2
        path = temporal_path(costs, times, angles, config, static)
        selection = np.arange(frame_count) * angle_count + path
        value = float(np.mean(costs[np.arange(frame_count), path]))
        value += float(
            np.mean((np.log(dimensions / prior) / config['dimension_prior_log_sigma'])**2)) / min(
                frame_count, config['maximum_shape_evidence_frames'])
        return (value, path, fitted[selection], predicted[selection], costs, feasible)

    dimensions = prior.copy()
    best = profile(dimensions)
    for step in () if dimension_mode == 'fixed' else (0.12, 0.06):
        for axis in range(3):
            for delta in (-step, step):
                candidate = dimensions.copy()
                candidate[axis] = np.clip(candidate[axis] * np.exp(delta),
                                          prior[axis] * config['dimension_min_ratio'],
                                          prior[axis] * config['dimension_max_ratio'])
                if candidate[1] < candidate[0] * 1.4:
                    continue
                result = profile(candidate)
                if result[0] < best[0]:
                    (dimensions, best) = (candidate, result)
    (_, path, fitted, predicted, costs, feasible) = best
    chosen = angles[path]
    unwrapped = np.unwrap(chosen * 2) / 2
    unwrapped += round((initial[0, 2] - unwrapped[0]) / np.pi) * np.pi
    fitted[:, 2] = unwrapped
    heldout_before = []
    heldout_after = []
    margins = []
    for (i, (_, heldout)) in enumerate(partitions):
        if len(heldout):
            heldout_before.extend(
                np.degrees(axis_errors(heldout, [initial[i, 2]], projection)[0]).tolist())
            heldout_after.extend(
                np.degrees(axis_errors(heldout, [chosen[i]], projection)[0]).tolist())
        alternatives = np.abs(axis_delta(angles, chosen[i])) >= np.deg2rad(25)
        margins.append(float(np.min(costs[i, alternatives]) - costs[i, path[i]]))
    (_, candidate_valid) = project_boxes(fitted, np.tile(dimensions, (frame_count, 1)), scale,
                                         projection)
    before = float(np.median(np.abs(box_features(old_boxes)[:, 2:] -
                                    box_features(observed)[:, 2:])))
    after = float(np.median(np.abs(box_features(predicted)[:, 2:] - box_features(observed)[:, 2:])))
    angle_before = float(np.median(heldout_before)) if heldout_before else None
    angle_after = float(np.median(heldout_after)) if heldout_after else None
    margin = float(np.median(margins))
    checks = {
        'heldout_lines_available':
        len(heldout_after) >= 8,
        'heldout_direction_not_worse':
        angle_after is not None
        and angle_after <= min(config['maximum_heldout_angle_degrees'], angle_before + 1.0),
        'direction_hypothesis_separated':
        margin >= config['minimum_confidence_margin'],
        'box_size_not_worse':
        after <= before + config['maximum_size_log_error_increase'],
        'axis_change_within_policy':
        bool(
            np.max(np.abs(np.degrees(axis_delta(chosen, initial[:, 2])))) <=
            config['maximum_axis_change_degrees'] + 1e-07),
        'finite_projection':
        bool(valid.all() and candidate_valid.all() and np.isfinite(fitted).all())
    }
    if dimension_mode == 'fixed':
        checks['fixed_size_hypotheses_feasible'] = bool(
            np.all(feasible[np.arange(frame_count), path]))
    accepted = all(checks.values())
    result = {
        'status': 'image_axis_candidate_accepted' if accepted else 'image_axis_candidate_rejected',
        'accepted': accepted,
        'checks': checks,
        'usable_frames': frame_count,
        'heldout_line_count': len(heldout_after),
        'heldout_axis_error_before_degrees': angle_before,
        'heldout_axis_error_after_degrees': angle_after,
        'median_hypothesis_margin': margin,
        'size_log_error_before': before,
        'size_log_error_after': after,
        'dimensions_m_wlh': dimensions.tolist(),
        'dimension_ratios': (dimensions / prior).tolist(),
        'dimension_mode': dimension_mode,
        'front_rear_identified': False,
        'orientation_ground_truth_available': False,
        'long_short_axis_role_identified': False if static else None,
        'frame_indices': [row['frame_index'] for row in rows],
        'times': times.tolist(),
        'poses_relative': fitted.tolist(),
        'source_axis_degrees': (np.degrees(initial[:, 2]) % 180).tolist(),
        'candidate_axis_degrees': (np.degrees(chosen) % 180).tolist()
    }
    if guidance is not None:
        result['motion_guidance'] = {
            'mode':
            guidance['mode'],
            'enabled':
            guided,
            'frames':
            guidance_reports,
            'active_motion_frames':
            sum((r.get('motion_reliability', 0) > 0 for r in rows)) if guided else 0,
            'note':
            'Motion/role agreement is a fitted prior, not independent orientation ground truth.'
        }
        if guided:
            weights = np.array([r.get('motion_reliability', 0) for r in rows])
            targets = np.array([r['motion_axis_rad'] for r in rows])
            safe_weights = weights + 1e-12
            result['motion_guidance'].update(weighted_motion_error_before_degrees=float(
                np.average(np.abs(np.degrees(axis_delta(initial[:, 2], targets))),
                           weights=safe_weights)),
                                             weighted_motion_error_after_degrees=float(
                                                 np.average(np.abs(
                                                     np.degrees(axis_delta(chosen, targets))),
                                                            weights=safe_weights)))
    return result
