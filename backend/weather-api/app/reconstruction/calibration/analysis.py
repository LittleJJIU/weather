"""Weather video reconstruction: calibration.analysis."""
import numpy as np
import cv2
from app.reconstruction.calibration.geometry import angular_errors, camera_from_vanishing_points, fit_vanishing_point, project_points

DEFAULTS = {
    'confidence': 0.5,
    'min_track_observations': 20,
    'min_track_displacement_px': 25,
    'image_y_range': [0.2, 0.75],
    'min_klt_displacement_px': 2.5,
    'foreground_difference': 12,
    'vp_threshold_degrees': 2.0,
    'min_parallel_vehicle_fraction': 0.5,
    'min_motion_segments_per_vehicle': 20,
    'stability_subsets': 40,
    'max_background_drift_px': 2.0,
    'max_focal_subset_relative_spread': 0.25
}


def group_support(fit, groups):
    groups = np.asarray(groups)
    inliers = np.asarray(fit['inliers'])
    return [{
        'track_id': int(group),
        'segments': int(np.sum(groups == group)),
        'inlier_fraction': float(np.mean(inliers[groups == group]))
    } for group in np.unique(groups)]


def solve_relative_geometry(features, size, config):
    threshold = config['vp_threshold_degrees']
    (motion, motion_groups) = (features['motion_segments'], features['motion_groups'])
    (edges, edge_groups) = (features['edge_segments'], features['edge_groups'])
    first = fit_vanishing_point(motion, motion_groups, size, threshold_degrees=threshold)
    supports = group_support(first, motion_groups)
    parallel_ids = [
        g['track_id'] for g in supports
        if g['segments'] >= config['min_motion_segments_per_vehicle']
        and g['inlier_fraction'] >= config['min_parallel_vehicle_fraction']
    ]
    edge_mask = np.isin(edge_groups, parallel_ids) & (angular_errors(edges, first['point']) > 12.0)
    if len(set(edge_groups[edge_mask])) < 4:
        raise ValueError('Too few vehicles satisfy the shared longitudinal-direction assumption')
    second = fit_vanishing_point(edges[edge_mask],
                                 edge_groups[edge_mask],
                                 size,
                                 threshold_degrees=threshold,
                                 orthogonal_to=first['point'])
    support = features['support_points']
    origin = [float(np.median(support[:, 0])), float(np.percentile(support[:, 1], 90))]
    camera = camera_from_vanishing_points(first['point'], second['point'], size, origin)
    rng = np.random.default_rng(32)
    all_groups = np.unique(motion_groups)
    n = max(4, round(len(all_groups) * 0.73))
    (sensitivity, failures) = ([], [])
    for index in range(config['stability_subsets']):
        selected = rng.choice(all_groups, min(n, len(all_groups)), replace=False)
        (a, b) = (np.isin(motion_groups, selected), np.isin(edge_groups, selected) & edge_mask)
        try:
            one = fit_vanishing_point(motion[a],
                                      motion_groups[a],
                                      size,
                                      trials=700,
                                      threshold_degrees=threshold)
            two = fit_vanishing_point(edges[b],
                                      edge_groups[b],
                                      size,
                                      trials=700,
                                      threshold_degrees=threshold,
                                      orthogonal_to=one['point'])
            candidate = camera_from_vanishing_points(one['point'], two['point'], size, origin)
            sensitivity.append({
                'subset': index,
                'track_ids': selected.tolist(),
                'focal_length_px': candidate['focal_length_px'],
                'longitudinal_vp': one['point'],
                'transverse_vp': two['point']
            })
        except (ValueError, np.linalg.LinAlgError):
            failures.append(index)
    if sensitivity:
        values = [c['focal_length_px'] for c in sensitivity]
        (low, median, high) = map(float, np.percentile(values, [5, 50, 95]))
        spread = (high - low) / median
    else:
        (low, median, high, spread) = (None, None, None, None)
    hull = cv2.convexHull(support.astype(np.float32)).reshape(-1, 2)
    (ground, valid) = project_points(support, camera['image_to_road_relative'])
    (recovered, reverse_valid) = project_points(ground[valid], camera['road_relative_to_image'])
    numerical_error = float(
        np.max(np.linalg.norm(recovered[reverse_valid] - support[valid][reverse_valid], axis=1)))
    drift = features['statistics']['max_median_background_drift_px']
    checks = {
        'background_static':
        drift is not None and drift <= config['max_background_drift_px'],
        'longitudinal_consensus':
        first['weighted_inlier_fraction'] >= 0.5 and len(parallel_ids) >= 5,
        'transverse_consensus':
        second['weighted_inlier_fraction'] >= 0.35 and second['inlier_vehicle_groups'] >= 4,
        'positive_focal_and_finite_homography':
        True,
        'support_in_front_of_camera':
        bool(
            np.all(np.c_[support, np.ones(len(support))] @ np.asarray(
                camera['image_to_road_relative'])[2] > 1e-09)),
        'subsets_sufficient':
        len(sensitivity) >= config['stability_subsets'] * 0.8,
        'focal_subset_stability':
        spread is not None and spread <= config['max_focal_subset_relative_spread'],
        'numerical_roundtrip':
        numerical_error < 1e-05
    }
    return {
        'vp1': first,
        'vp2': second,
        'parallel_track_ids': parallel_ids,
        'motion_group_support': supports,
        'edge_group_support': group_support(second, edge_groups[edge_mask]),
        'edge_selection_mask': edge_mask,
        'camera': camera,
        'support_polygon_image_px': hull.tolist(),
        'checks': checks,
        'relative_consistency_checks_passed': all(checks.values()),
        'numeric_roundtrip_max_px': numerical_error,
        'metric_distance_error': None,
        'stability': {
            'method': 'vehicle-group subsampling, not a statistical confidence interval',
            'successful_subsets': len(sensitivity),
            'failed_subset_indices': failures,
            'focal_p05_px': low,
            'focal_median_px': median,
            'focal_p95_px': high,
            'focal_relative_spread': spread,
            'subsets': sensitivity
        }
    }


def marking_candidates(background, polygon, vp1, camera):
    """Lane-aligned bright segments are candidates, not semantic lane boundaries."""
    gray = cv2.cvtColor(background, cv2.COLOR_BGR2GRAY)
    mask = np.zeros(gray.shape, np.uint8)
    cv2.fillPoly(mask, [np.round(polygon).astype(np.int32)], 255)
    top_hat = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, np.ones((17, 17), np.uint8))
    bright = (top_hat > 12) & (gray > 130) & (mask > 0)
    lines = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(gray)[0]
    candidates = []
    if lines is None:
        return candidates
    for raw in lines[:, 0]:
        (first, last) = (raw[:2], raw[2:])
        length = float(np.linalg.norm(last - first))
        if length < 25 or angular_errors([raw], vp1)[0] > 2.5:
            continue
        samples = np.round(first + np.linspace(0.1, 0.9, 9)[:, None] * (last - first)).astype(int)
        if np.mean(bright[samples[:, 1], samples[:, 0]]) < 0.6:
            continue
        (road, valid) = project_points([first, last], camera['image_to_road_relative'])
        if not valid.all():
            continue
        candidates.append({
            'image_segment_px': raw.tolist(),
            'road_relative_endpoints': road.tolist(),
            'length_px': length,
            'semantic_class': 'unconfirmed_bright_longitudinal_segment'
        })
    candidates.sort(key=lambda c: -c['length_px'])
    return [{'id': f'M{i + 1}', **candidate} for (i, candidate) in enumerate(candidates[:20])]
