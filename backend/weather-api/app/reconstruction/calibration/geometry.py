"""Weather video reconstruction: calibration.geometry."""
import math
import numpy as np


def homogeneous(point):
    value = np.asarray(point, dtype=float)
    if value.shape != (3, ) or not np.isfinite(value).all() or np.linalg.norm(value) < 1e-12:
        raise ValueError('Invalid homogeneous point')
    if abs(value[2]) > 1e-08:
        return value / value[2]
    return value / np.linalg.norm(value[:2])


def line_data(segments):
    segments = np.asarray(segments, dtype=float).reshape(-1, 4)
    if not len(segments) or not np.isfinite(segments).all():
        raise ValueError('No finite line observations')
    (first, second) = (segments[:, :2], segments[:, 2:])
    lengths = np.linalg.norm(second - first, axis=1)
    if np.any(lengths < 1e-06):
        raise ValueError('Degenerate line segment')
    lines = np.cross(np.c_[first, np.ones(len(first))], np.c_[second, np.ones(len(second))])
    lines /= np.linalg.norm(lines[:, :2], axis=1)[:, None]
    return (lines, (first + second) / 2)


def angular_errors(segments, point):
    (lines, midpoints) = line_data(segments)
    point = homogeneous(point)
    distances = np.linalg.norm(point[:2] - midpoints * point[2], axis=1)
    sine = np.abs(lines @ point) / np.maximum(distances, 1e-12)
    return np.degrees(np.arcsin(np.clip(sine, 0, 1)))


def fit_vanishing_point(segments,
                        groups,
                        size,
                        *,
                        threshold_degrees=2.0,
                        seed=0,
                        trials=1500,
                        orthogonal_to=None):
    """Use equal total weight per vehicle rather than repeated-frame vote counts.

    Homogeneous intersections support points outside the image or at infinity.
    This RANSAC/SVD estimator replaces the paper's diamond-space accumulator.
    """
    segments = np.asarray(segments, dtype=float).reshape(-1, 4)
    groups = np.asarray(groups)
    (unique, inverse, counts) = np.unique(groups, return_inverse=True, return_counts=True)
    if len(segments) < 4 or len(unique) < 2:
        raise ValueError('At least two independent vehicle groups are required')
    center = np.asarray(size, dtype=float) / 2
    diagonal = float(np.linalg.norm(size))
    normalized = (segments.reshape(-1, 2) - center) / diagonal
    normalized = normalized.reshape(-1, 4)
    (lines, midpoints) = line_data(normalized)
    weights = 1 / counts[inverse]
    rng = np.random.default_rng(seed)
    buckets = [np.flatnonzero(inverse == index) for index in range(len(unique))]
    group_pairs = rng.integers(0, len(unique), (trials, 2))
    pairs = np.array([[rng.choice(buckets[a]), rng.choice(buckets[b])] for (a, b) in group_pairs
                      if a != b])
    candidates = np.cross(lines[pairs[:, 0]], lines[pairs[:, 1]])
    norms = np.linalg.norm(candidates, axis=1)
    candidates = candidates[norms > 1e-10] / norms[norms > 1e-10, None]
    if orthogonal_to is not None:
        first = homogeneous(orthogonal_to)
        if abs(first[2]) < 1e-07:
            raise ValueError('A longitudinal VP at infinity cannot determine focal length here')
        pixel = candidates.copy()
        pixel[:, :2] = candidates[:, :2] * diagonal + center * candidates[:, 2, None]
        finite = np.abs(pixel[:, 2]) > 1e-07
        xy = pixel[:, :2] / np.where(finite, pixel[:, 2], 1)[:, None]
        f2 = -((xy - center) @ (first[:2] - center))
        candidates = candidates[finite & (f2 > (0.25 * diagonal)**2) & (f2 < (5 * diagonal)**2)]
    if not len(candidates):
        raise ValueError('No compatible vanishing-point hypothesis')
    cutoff = math.sin(math.radians(threshold_degrees))
    (best_score, best) = (-1.0, None)
    for offset in range(0, len(candidates), 100):
        points = candidates[offset:offset + 100]
        distance = np.linalg.norm(points[:, None, :2] - midpoints[None] * points[:, None, 2:3],
                                  axis=2)
        residual = np.abs(points @ lines.T) / np.maximum(distance, 1e-12)
        scores = np.maximum(0, 1 - (residual / cutoff)**2) @ weights
        index = int(np.argmax(scores))
        if scores[index] > best_score:
            (best_score, best) = (float(scores[index]), points[index])
    for _ in range(4):
        distances = np.linalg.norm(best[:2] - midpoints * best[2], axis=1)
        residual = np.abs(lines @ best) / np.maximum(distances, 1e-12)
        inliers = residual < cutoff
        if inliers.sum() < 3:
            break
        robust = weights[inliers] * np.maximum(0, 1 - (residual[inliers] / cutoff)**2)
        matrix = lines[inliers] * (np.sqrt(robust) / np.maximum(distances[inliers], 0.05))[:, None]
        (_, _, vh) = np.linalg.svd(matrix, full_matrices=False)
        proposed = vh[-1]
        if orthogonal_to is not None:
            proposed_pixel = np.r_[proposed[:2] * diagonal + center * proposed[2], proposed[2]]
            if abs(proposed_pixel[2]) < 1e-07:
                break
            xy = proposed_pixel[:2] / proposed_pixel[2]
            f2 = -float((xy - center) @ (first[:2] - center))
            if not (0.25 * diagonal)**2 < f2 < (5 * diagonal)**2:
                break
        best = proposed / np.linalg.norm(proposed)
    pixel = np.r_[best[:2] * diagonal + center * best[2], best[2]]
    pixel = homogeneous(pixel)
    errors = angular_errors(segments, pixel)
    inliers = errors < threshold_degrees
    return {
        'point': pixel.tolist(),
        'inliers': inliers.tolist(),
        'errors_degrees': errors.tolist(),
        'vehicle_groups': int(len(unique)),
        'inlier_vehicle_groups': int(len(np.unique(groups[inliers]))),
        'weighted_inlier_fraction': float(weights[inliers].sum() / weights.sum()),
        'median_inlier_error_degrees': float(np.median(errors[inliers])) if inliers.any() else None,
        'threshold_degrees': threshold_degrees
    }


def camera_from_vanishing_points(first, second, size, origin):
    (first, second) = (homogeneous(first), homogeneous(second))
    if abs(first[2]) < 1e-07 or abs(second[2]) < 1e-07:
        raise ValueError('Finite orthogonal VPs are required to estimate focal length')
    center = np.asarray(size, dtype=float) / 2
    f2 = -float((first[:2] - center) @ (second[:2] - center))
    if f2 <= 0:
        raise ValueError('VPs contradict centered principal point / orthogonal-axis assumptions')
    focal = math.sqrt(f2)
    intrinsic = np.array([[focal, 0.0, center[0]], [0.0, focal, center[1]], [0.0, 0.0, 1.0]])
    inverse = np.linalg.inv(intrinsic)
    (forward, lateral) = (inverse @ first, inverse @ second)
    forward /= np.linalg.norm(forward)
    lateral /= np.linalg.norm(lateral)
    if lateral[0] < 0:
        lateral *= -1
    normal = np.cross(lateral, forward)
    normal /= np.linalg.norm(normal)
    ray = inverse @ np.r_[origin, 1.0]
    if normal @ ray < 0:
        normal *= -1
    matrix = np.array([lateral, forward, normal]) @ inverse
    mapped = matrix @ np.r_[origin, 1.0]
    if abs(mapped[2]) < 1e-08:
        raise ValueError('Road origin lies on the horizon')
    matrix[0] -= mapped[0] / mapped[2] * matrix[2]
    matrix[1] -= mapped[1] / mapped[2] * matrix[2]
    return {
        'intrinsic_matrix': intrinsic.tolist(),
        'focal_length_px': focal,
        'image_to_road_relative': matrix.tolist(),
        'road_relative_to_image': np.linalg.inv(matrix).tolist(),
        'road_normal_camera': normal.tolist(),
        'longitudinal_axis_camera': forward.tolist(),
        'lateral_axis_camera': lateral.tolist(),
        'vertical_vanishing_point': homogeneous(intrinsic @ normal).tolist(),
        'horizon_line': np.cross(first, second).tolist(),
        'origin_image_px': list(origin),
        'coordinate_unit': 'arbitrary camera-to-road-plane distance; not meters',
        'metric_scale': None,
        'camera_height_m': None
    }


def project_points(points, matrix):
    points = np.asarray(points, dtype=float).reshape(-1, 2)
    result = np.c_[points, np.ones(len(points))] @ np.asarray(matrix).T
    valid = np.isfinite(result).all(axis=1) & (np.abs(result[:, 2]) > 1e-09)
    output = np.full((len(points), 2), np.nan)
    output[valid] = result[valid, :2] / result[valid, 2:3]
    return (output, valid)
