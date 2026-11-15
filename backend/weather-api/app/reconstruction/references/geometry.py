"""Weather video reconstruction: references.geometry."""
import math
import numpy as np
from app.reconstruction.calibration.geometry import angular_errors, homogeneous, project_points

AXES = ('longitudinal', 'vertical', 'transverse')


def fit_reference(points):
    points = np.unique(np.asarray(points, float), axis=0)
    center = points.mean(axis=0)
    (_, singular, vt) = np.linalg.svd(points - center, full_matrices=False)
    if singular[0] < 1e-06:
        raise ValueError('Degenerate reference points')
    direction = vt[0]
    distances = (points - center) @ direction
    endpoints = np.array(
        [center + distances.min() * direction, center + distances.max() * direction])
    residuals = np.abs((points - center) @ np.array([-direction[1], direction[0]]))
    return {
        'segment': endpoints.reshape(-1).tolist(),
        'span_px': float(np.ptp(distances)),
        'point_residual_max_px': float(residuals.max()),
        'points': points.tolist()
    }


def grouped_references(references, split='fit'):
    groups = {}
    for ref in references:
        if ref.get('enabled', True) and ref['split'] == split:
            key = (ref['axis'], ref['object_id'])
            groups.setdefault(key, []).extend(ref['points'])
    return [{
        'axis': axis,
        'object_id': obj,
        **fit_reference(points)
    } for ((axis, obj), points) in sorted(groups.items())]


def fit_vp(groups, size):
    if len(groups) < 2:
        raise ValueError(
            'At least two distinct reference objects per fitted direction are required')
    segments = np.asarray([g['segment'] for g in groups], float).reshape(-1, 2, 2)
    (origin, scale) = (np.array(size) / 2, float(np.linalg.norm(size)))
    normalized = (segments - origin) / scale
    lines = np.cross(np.c_[normalized[:, 0], np.ones(len(groups))], np.c_[normalized[:, 1],
                                                                          np.ones(len(groups))])
    lines /= np.linalg.norm(lines[:, :2], axis=1)[:, None]
    midpoints = normalized.mean(axis=1)
    spans = np.asarray([g['span_px'] for g in groups])
    base = (spans / spans.max())**2
    weights = base.copy()
    best = None
    for _ in range(8):
        (_, _, vt) = np.linalg.svd(lines * np.sqrt(weights[:, None]), full_matrices=True)
        proposed = vt[-1]
        if best is not None and np.dot(best, proposed) < 0:
            proposed *= -1
        best = proposed / np.linalg.norm(proposed)
        distance = np.linalg.norm(best[:2] - midpoints * best[2], axis=1)
        residual = np.abs(lines @ best) / np.maximum(distance, 1e-08)
        standardized = residual * spans
        robust = np.minimum(1.0, 2.0 / np.maximum(standardized, 1e-08))
        weights = base * robust / np.maximum(distance, 0.01)**2
        weights /= weights.max()
    point = homogeneous(np.r_[best[:2] * scale + origin * best[2], best[2]])
    errors = angular_errors(segments.reshape(-1, 4), point)
    return {
        'point': point.tolist(),
        'object_ids': [g['object_id'] for g in groups],
        'errors_degrees': errors.tolist(),
        'max_error_degrees': float(errors.max())
    }


def camera_from_axes(longitudinal, vertical, size, origin, principal=None):
    (a, b) = (homogeneous(longitudinal), homogeneous(vertical))
    principal = np.asarray(principal if principal is not None else np.array(size) / 2, float)
    denominator = a[2] * b[2]
    if abs(denominator) < 1e-09:
        raise ValueError(
            'Reference directions at infinity do not constrain focal length in this model')
    f2 = -float(np.dot(a[:2] - principal * a[2], b[:2] - principal * b[2])) / denominator
    if not math.isfinite(f2) or f2 <= 0:
        raise ValueError('Reference directions contradict the assumed camera model')
    f = math.sqrt(f2)
    if not 0.25 * np.linalg.norm(size) < f < 5 * np.linalg.norm(size):
        raise ValueError('Focal candidate outside the declared broad camera range')
    k = np.array([[f, 0.0, principal[0]], [0.0, f, principal[1]], [0.0, 0.0, 1.0]])
    inverse = np.linalg.inv(k)
    (forward, normal) = (inverse @ a, inverse @ b)
    forward /= np.linalg.norm(forward)
    normal /= np.linalg.norm(normal)
    if normal @ (inverse @ np.r_[origin, 1.0]) < 0:
        normal *= -1
    lateral = np.cross(forward, normal)
    lateral /= np.linalg.norm(lateral)
    if lateral[0] < 0:
        lateral *= -1
    matrix = np.array([lateral, forward, normal]) @ inverse
    mapped = matrix @ np.r_[origin, 1.0]
    if abs(mapped[2]) < 1e-09:
        raise ValueError('Road origin lies on the horizon')
    matrix[0] -= mapped[0] / mapped[2] * matrix[2]
    matrix[1] -= mapped[1] / mapped[2] * matrix[2]
    return {
        'intrinsic_matrix': k.tolist(),
        'focal_length_px': f,
        'image_to_road_relative': matrix.tolist(),
        'road_relative_to_image': np.linalg.inv(matrix).tolist(),
        'lateral_axis_camera': lateral.tolist(),
        'longitudinal_axis_camera': forward.tolist(),
        'road_normal_camera': normal.tolist(),
        'vertical_vanishing_point': homogeneous(k @ normal).tolist(),
        'transverse_vanishing_point': homogeneous(k @ lateral).tolist(),
        'horizon_line': (np.linalg.inv(k.T) @ normal).tolist(),
        'origin_image_px': list(origin),
        'coordinate_unit': 'camera-to-ground distance 1; NOT meters',
        'metric_scale': None,
        'camera_height_m': None
    }


def solve(references, size, origin, principal=None):
    groups = grouped_references(references)
    fits = {
        axis: fit_vp([g for g in groups if g['axis'] == axis], size)
        for axis in ('longitudinal', 'vertical')
    }
    camera = camera_from_axes(fits['longitudinal']['point'], fits['vertical']['point'], size,
                              origin, principal)
    return (camera, fits, groups)


def line_errors(groups, camera, fits):
    vps = {axis: fits[axis]['point'] for axis in fits}
    vps['transverse'] = camera['transverse_vanishing_point']
    return [{
        **g, 'error_degrees': float(angular_errors([g['segment']], vps[g['axis']])[0])
    } for g in groups]


def projection_change(camera, candidates, probes):
    (baseline, valid) = project_points(probes, camera['image_to_road_relative'])
    if not valid.all():
        raise ValueError('Invalid ground probes')
    extent = float(np.linalg.norm(np.ptp(baseline, axis=0)))
    if extent < 1e-09:
        raise ValueError('Degenerate ground probe extent')
    changes = []
    for candidate in candidates:
        (points, ok) = project_points(probes, candidate['image_to_road_relative'])
        depth = np.c_[probes, np.ones(len(probes))] @ np.asarray(
            candidate['image_to_road_relative'])[2]
        if not ok.all() or np.any(depth <= 1e-08):
            changes.append(None)
        else:
            changes.append(
                float(np.percentile(np.linalg.norm(points - baseline, axis=1), 95) / extent))
    return changes
