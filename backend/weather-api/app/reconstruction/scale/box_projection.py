"""Weather video reconstruction: scale.box projection."""
import numpy as np


def project_boxes(poses_relative, dimensions_m, scale, projection):
    (poses, dimensions) = (np.asarray(poses_relative,
                                      float), np.asarray(dimensions_m, float) / scale)
    count = len(poses)
    if dimensions.ndim == 1:
        dimensions = np.broadcast_to(dimensions, (count, 3))
    signs = np.array([[sx, sy, z] for z in (0.0, 1.0) for sy in (-1.0, 1.0) for sx in (-1.0, 1.0)])
    forward = np.column_stack([np.cos(poses[:, 2]), np.sin(poses[:, 2])])
    lateral = np.column_stack([-forward[:, 1], forward[:, 0]])
    xy = poses[:, None, :2] + signs[
        None, :, 0, None] * dimensions[:, None, 0, None] / 2 * lateral[:, None, :] + signs[
            None, :, 1, None] * dimensions[:, None, 1, None] / 2 * forward[:, None, :]
    points = np.concatenate([
        xy,
        np.broadcast_to(signs[None, :, 2] * dimensions[:, None, 2], (count, 8))[:, :, None],
        np.ones((count, 8, 1))
    ],
                            axis=2) @ np.asarray(projection).T
    valid = np.isfinite(points).all(axis=(1, 2)) & np.all(points[:, :, 2] > 1e-07, axis=1)
    pixel = points[:, :, :2] / np.maximum(points[:, :, 2, None], 1e-07)
    boxes = np.column_stack([pixel.min(axis=1), pixel.max(axis=1)])
    return (boxes, valid)


def box_features(boxes):
    boxes = np.asarray(boxes, float)
    size = np.maximum(boxes[:, 2:] - boxes[:, :2], 1e-06)
    return np.column_stack([(boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 3], np.log(size)])


def huber_cost(residual):
    absolute = np.abs(residual)
    return np.where(absolute <= 2.5, residual * residual, 5 * absolute - 6.25)


def fit_boxes(initial_relative,
              dimensions_m,
              observed_boxes,
              scale,
              projection,
              config,
              fixed_heading=None):
    """Per-observation nuisance poses; global camera and scale remain fixed.

    Independent yaw is bounded around the source estimate. This is used to profile
    a shared scale, not to claim independent 3D pose ground truth.
    """
    initial = np.asarray(initial_relative, float)
    dimensions = np.asarray(dimensions_m, float)
    boxes = np.asarray(observed_boxes, float)
    if initial.ndim != 2 or initial.shape[1] != 3 or dimensions.shape != (len(initial), 3) or (
            boxes.shape != (len(initial), 4)) or (not np.isfinite(initial).all()) or (
                not np.isfinite(dimensions).all()) or (not np.isfinite(boxes).all()) or np.any(
                    dimensions <= 0) or np.any(
                        boxes[:, 2:] <= boxes[:, :2]) or (not np.isfinite(scale)) or (scale <= 0):
        raise ValueError('Invalid bounded box alignment inputs')
    if not len(initial):
        return (initial.copy(), np.empty((0, 4)), np.empty(0))
    fixed = np.zeros(len(initial), bool) if fixed_heading is None else np.asarray(
        fixed_heading, bool)
    target = box_features(boxes)
    sigma_anchor = np.maximum(2.0, (boxes[:, 3] - boxes[:, 1]) * config['anchor_sigma_fraction'])
    sigmas = np.column_stack(
        [sigma_anchor, sigma_anchor,
         np.full((len(initial), 2), config['size_log_sigma'])])
    position_sigma = dimensions[:, 0] / scale * config['position_prior_widths']
    yaw_sigma = np.deg2rad(config['heading_prior_degrees'])
    max_angle = np.deg2rad(config['maximum_heading_change_degrees'])

    def residual(poses):
        (projected, valid) = project_boxes(poses, dimensions, scale, projection)
        geometry = (box_features(projected) - target) / sigmas
        geometry[~valid] = 100000.0
        prior = np.column_stack([(poses[:, :2] - initial[:, :2]) / position_sigma[:, None],
                                 (poses[:, 2] - initial[:, 2]) / np.where(fixed, 0.001, yaw_sigma)])
        return (np.column_stack([geometry, prior]), projected)

    poses = initial.copy()
    (values, projected) = residual(poses)
    costs = huber_cost(values).sum(axis=1)
    for _ in range(config['maximum_pose_iterations']):
        eps = np.maximum(dimensions[:, 0] / scale * 0.001, 1e-06)
        jac = []
        for axis in range(3):
            shifted = poses.copy()
            step = eps if axis < 2 else np.full(len(poses), 0.0001)
            shifted[:, axis] += step
            jac.append((residual(shifted)[0] - values) / step[:, None])
        jac = np.stack(jac, axis=2)
        weights = np.minimum(1.0, 2.5 / np.maximum(np.abs(values), 1e-09))
        normal = np.einsum('nri,nr,nrj->nij', jac, weights, jac) + np.eye(3)[None] * 1e-05
        rhs = -np.einsum('nri,nr,nr->ni', jac, weights, values)
        step = np.linalg.solve(normal, rhs[:, :, None])[:, :, 0]
        step[:, :2] = np.clip(step[:, :2], -dimensions[:, 0, None] / scale,
                              dimensions[:, 0, None] / scale)
        step[:, 2] = np.clip(step[:, 2], -0.15, 0.15)
        any_improved = False
        for fraction in (1.0, 0.5, 0.25, 0.125):
            candidate = poses + step * fraction
            candidate[:, 2] = np.clip(candidate[:, 2], initial[:, 2] - max_angle,
                                      initial[:, 2] + max_angle)
            candidate[fixed, 2] = initial[fixed, 2]
            (candidate_values, candidate_boxes) = residual(candidate)
            candidate_cost = huber_cost(candidate_values).sum(axis=1)
            improved = candidate_cost < costs - 1e-09
            (poses[improved], values[improved], projected[improved],
             costs[improved]) = (candidate[improved], candidate_values[improved],
                                 candidate_boxes[improved], candidate_cost[improved])
            any_improved |= bool(np.any(improved))
        if not any_improved:
            break
    return (poses, projected, np.mean(huber_cost(values[:, :4]), axis=1))
