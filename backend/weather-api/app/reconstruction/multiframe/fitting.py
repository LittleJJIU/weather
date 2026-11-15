"""Weather video reconstruction: multiframe.fitting."""
import numpy as np
from app.reconstruction.calibration.geometry import project_points
from app.reconstruction.scale.geometry import camera_projection, project_cuboid, silhouette_tangents


def observation_system(record, camera, vanishing_points):
    projection = camera_projection(camera)
    lines = silhouette_tangents(record['fit']['silhouette_hull_px'], vanishing_points)
    planes = lines @ projection
    (a, b, c, d) = planes.T
    position = np.column_stack([a, b])
    dimensions = np.column_stack([-np.abs(a) / 2, -np.abs(b) / 2, np.minimum(c, 0)])
    depth_dimensions = np.column_stack([
        -np.sign(a) * projection[2, 0] / 2, -np.sign(b) * projection[2, 1] / 2,
        (c < 0) * projection[2, 2]
    ])
    (anchor, valid) = project_points([record['bottom_center_px']], camera['image_to_road_relative'])
    if not valid[0]:
        raise ValueError('Invalid observation ground anchor')
    return {
        'position': position,
        'dimensions': dimensions,
        'offset': d,
        'depth_position': np.tile(projection[2, :2], (6, 1)),
        'depth_dimensions': depth_dimensions,
        'depth_offset': np.full(6, projection[2, 3]),
        'initial_position': anchor[0],
        'frame_index': record['frame_index']
    }


def residuals(system, center, dimensions):
    numerator = system['position'] @ center + system['dimensions'] @ dimensions + system['offset']
    depth = system['depth_position'] @ center + system['depth_dimensions'] @ dimensions + system[
        'depth_offset']
    if not np.isfinite(depth).all() or min(depth) <= 1e-08:
        raise ValueError('A tangent contact lies behind the camera')
    return (numerator / depth, depth)


def robust_cost(values, delta):
    absolute = np.abs(values)
    return float(
        np.mean(np.where(absolute <= delta, 0.5 * values**2, delta * (absolute - 0.5 * delta))))


def _weights(system, center, dimensions, delta):
    (error, depth) = residuals(system, center, dimensions)
    return np.sqrt(np.minimum(1.0, delta / np.maximum(np.abs(error), 1e-12))) / depth


def fit_position(system, dimensions, config):
    """Fit the nuisance position, never dimensions, using this frame's silhouette.

    This is pose-conditioned shape validation, not future-position prediction.
    """
    dimensions = np.asarray(dimensions, float)
    if dimensions.shape != (3, ) or not np.isfinite(dimensions).all() or min(dimensions) <= 0:
        raise ValueError('Positive shared dimensions are required')
    center = np.asarray(system['initial_position'], float).copy()
    delta = config['huber_delta_px']
    history = []
    for _ in range(config['pose_iterations']):
        (error, _) = residuals(system, center, dimensions)
        cost = robust_cost(error, delta)
        weight = _weights(system, center, dimensions, delta)
        matrix = system['position'] * weight[:, None]
        target = -(system['offset'] + system['dimensions'] @ dimensions) * weight
        (proposal, _, rank, _) = np.linalg.lstsq(matrix, target, rcond=None)
        if rank < 2:
            raise ValueError('Position is not identifiable')
        accepted = False
        for step in (1.0, 0.5, 0.25, 0.125, 0.0625, 0.03125):
            candidate = center + step * (proposal - center)
            try:
                candidate_cost = robust_cost(residuals(system, candidate, dimensions)[0], delta)
            except ValueError:
                continue
            if candidate_cost <= cost + 1e-10:
                accepted = True
                break
        history.append(cost)
        if not accepted:
            break
        movement = float(np.linalg.norm(candidate - center))
        center = candidate
        if movement < 1e-08:
            break
    (error, _) = residuals(system, center, dimensions)
    return (center, {
        'tangent_residuals_px': error.tolist(),
        'robust_cost_px': robust_cost(error, delta),
        'iterations': len(history)
    })


def fit_shared_dimensions(records, camera, vanishing_points, config):
    if len(records) < config['min_train_frames']:
        raise ValueError('Too few training silhouettes for shared dimensions')
    systems = [observation_system(r, camera, vanishing_points) for r in records]
    dimensions = np.median([r['fit']['dimensions_relative_wlh'] for r in records], axis=0)
    centers = [fit_position(s, dimensions, config)[0] for s in systems]
    delta = config['huber_delta_px']
    (history, condition, accepted_steps, stop_reason) = ([], None, 0, 'iteration_limit')
    for iteration in range(config['joint_iterations']):
        (blocks, targets, weighted) = ([], [], [])
        for (system, center) in zip(systems, centers):
            weight = _weights(system, center, dimensions, delta)
            a = system['position'] * weight[:, None]
            b = system['dimensions'] * weight[:, None]
            target = -system['offset'] * weight
            (fit, _, rank, _) = np.linalg.lstsq(a, np.column_stack([b, target]), rcond=None)
            if rank < 2:
                raise ValueError('Degenerate frame position constraints')
            blocks.append(b - a @ fit[:, :3])
            targets.append(target - a @ fit[:, 3])
            weighted.append((a, b, target))
        matrix = np.vstack(blocks)
        (proposal, _, rank, singular) = np.linalg.lstsq(matrix, np.concatenate(targets), rcond=None)
        condition = float(singular[0] / singular[-1]) if rank == 3 else float('inf')
        if rank < 3 or not np.isfinite(condition) or condition > config['max_dimension_condition']:
            raise ValueError('Shared vehicle dimensions are not identifiable')
        proposed_centers = [
            np.linalg.lstsq(a, target - b @ proposal, rcond=None)[0] for (a, b, target) in weighted
        ]
        current_cost = np.mean([
            robust_cost(residuals(s, c, dimensions)[0], delta) for (s, c) in zip(systems, centers)
        ])
        accepted = False
        for step in (1.0, 0.5, 0.25, 0.125, 0.0625, 0.03125):
            candidate = dimensions + step * (proposal - dimensions)
            if not np.isfinite(candidate).all() or min(candidate) <= 1e-05 or candidate[2] >= 0.95:
                continue
            poses = [a + step * (b - a) for (a, b) in zip(centers, proposed_centers)]
            try:
                new_cost = np.mean([
                    robust_cost(residuals(s, c, candidate)[0], delta)
                    for (s, c) in zip(systems, poses)
                ])
                for center in poses:
                    project_cuboid(center, candidate, camera_projection(camera))
            except ValueError:
                continue
            if new_cost <= current_cost + 1e-10:
                accepted = True
                break
        history.append({
            'iteration': iteration,
            'objective_before_px': float(current_cost),
            'objective_after_px': float(new_cost) if accepted else float(current_cost),
            'step_accepted': accepted
        })
        if not accepted:
            stop_reason = 'no_improving_step'
            break
        relative_change = float(np.linalg.norm((candidate - dimensions) / dimensions))
        (dimensions, centers) = (candidate, poses)
        accepted_steps += 1
        if relative_change < config['dimension_convergence_fraction']:
            stop_reason = 'dimension_change_small'
            break
    return {
        'dimensions_relative_wlh': dimensions.tolist(),
        'dimension_design_condition': condition,
        'accepted_steps': accepted_steps,
        'stop_reason': stop_reason,
        'optimization_history': history,
        'training_frame_indices': [r['frame_index'] for r in records],
        'metric_size_prior_used_in_fit': False,
        'camera_optimized': False,
        'orientation_assumption': 'vehicle axes parallel to calibrated road axes; yaw not optimized'
    }
