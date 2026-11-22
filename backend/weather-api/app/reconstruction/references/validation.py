"""Weather video reconstruction: references.validation."""
from copy import deepcopy
import numpy as np
from app.reconstruction.references.evidence import ground_probes
from app.reconstruction.references.geometry import grouped_references, line_errors, projection_change, solve


def quantiles(values):
    if not values:
        return None
    (a, b, c) = map(float, np.percentile(values, [5, 50, 95]))
    return {'p05': a, 'median': b, 'p95': c, 'relative_spread': (c - a) / max(abs(b), 1e-09)}


def evaluate(annotations, config):
    (refs, size) = (annotations['references'], config['frame_size_px'])
    (origin, settings) = (config['road_origin_image_px'], config['settings'])
    (camera, fits, groups) = solve(refs, size, origin)
    fit_errors = line_errors(groups, camera, fits)
    checks = line_errors(grouped_references(refs, 'check'), camera, fits)
    probes = ground_probes(config)
    depth = np.c_[probes, np.ones(len(probes))] @ np.asarray(camera['image_to_road_relative'])[2]
    rng = np.random.default_rng(20261109)
    (trials, cameras) = ([], [])
    for index in range(settings['perturbations']):
        perturbed = deepcopy(refs)
        perturbation_by_point = {}
        for ref in perturbed:
            if ref['enabled'] and ref['split'] == 'fit':
                points = []
                for point in ref['points']:
                    key = (ref['axis'], ref['object_id'], *point)
                    if key not in perturbation_by_point:
                        perturbation_by_point[key] = (
                            np.asarray(point) +
                            rng.normal(0, settings['endpoint_noise_sigma_px'], 2)).tolist()
                    points.append(perturbation_by_point[key])
                ref['points'] = points
        try:
            (candidate, _, _) = solve(perturbed, size, origin)
            cameras.append(candidate)
            trials.append({
                'trial': index,
                'status': 'solved',
                'focal_length_px': candidate['focal_length_px']
            })
        except (ValueError, np.linalg.LinAlgError):
            trials.append({'trial': index, 'status': 'unsolved'})
    changes = projection_change(camera, cameras, probes)
    baseline_points = np.c_[probes, np.ones(len(probes))] @ np.asarray(
        camera['image_to_road_relative']).T
    baseline_points = baseline_points[:, :2] / baseline_points[:, 2:]
    extent = float(np.linalg.norm(np.ptp(baseline_points, axis=0)))
    point_changes = []
    for (candidate, change) in zip(cameras, changes):
        if change is not None:
            p = np.c_[probes, np.ones(len(probes))] @ np.asarray(
                candidate['image_to_road_relative']).T
            point_changes.append(
                np.linalg.norm(p[:, :2] / p[:, 2:] - baseline_points, axis=1) / extent)
    point_p95 = np.percentile(point_changes, 95, axis=0).tolist() if point_changes else None
    for (trial, change) in zip([t for t in trials if t['status'] == 'solved'], changes):
        trial['ground_change_fraction'] = change
    (deletion, deletion_cameras) = ([], [])
    for group in groups:
        subset = [
            r for r in refs
            if not (r['axis'] == group['axis'] and r['object_id'] == group['object_id'] and
                    (r['split'] == 'fit'))
        ]
        if sum((g['axis'] == group['axis'] for g in groups)) <= 2:
            deletion.append({
                'axis': group['axis'],
                'object_id': group['object_id'],
                'status': 'insufficient_redundancy'
            })
            continue
        try:
            (candidate, _, _) = solve(subset, size, origin)
            deletion_cameras.append(candidate)
            deletion.append({
                'axis': group['axis'],
                'object_id': group['object_id'],
                'status': 'solved',
                'focal_length_px': candidate['focal_length_px']
            })
        except (ValueError, np.linalg.LinAlgError):
            deletion.append({
                'axis': group['axis'],
                'object_id': group['object_id'],
                'status': 'unsolved'
            })
    deletion_changes = projection_change(camera, deletion_cameras, probes)
    for (trial, change) in zip([t for t in deletion if t['status'] == 'solved'], deletion_changes):
        trial['ground_change_fraction'] = change
    (principal_trials, principal_cameras) = ([], [])
    delta = np.asarray(size) * settings['principal_point_stress_fraction']
    for (dx, dy) in [(dx, dy) for dx in (-delta[0], 0, delta[0]) for dy in (-delta[1], 0, delta[1])
                     if dx or dy]:
        principal = np.array(size) / 2 + [dx, dy]
        try:
            (candidate, _, _) = solve(refs, size, origin, principal)
            principal_cameras.append(candidate)
            principal_trials.append({'principal_point_px': principal.tolist(), 'status': 'solved'})
        except (ValueError, np.linalg.LinAlgError):
            principal_trials.append({
                'principal_point_px': principal.tolist(),
                'status': 'unsolved'
            })
    for (trial, change) in zip([t for t in principal_trials if t['status'] == 'solved'],
                               projection_change(camera, principal_cameras, probes)):
        trial['ground_change_fraction'] = change
    fstats = quantiles([t['focal_length_px'] for t in trials if t['status'] == 'solved'])
    gstats = quantiles([v for v in changes if v is not None])

    def bounded(rows, tolerance):
        return bool(rows) and all(
            (t.get('status') == 'solved' and t.get('ground_change_fraction') is not None and
             (t['ground_change_fraction'] <= tolerance) for t in rows))

    limits = settings['maximum_projection_change_fraction']
    flags = {
        'reference_points_straight':
        all((g['point_residual_max_px'] <= settings['maximum_reference_point_residual_px']
             for g in groups)),
        'fit_reference_agreement':
        all((g['error_degrees'] <= settings['maximum_fit_angle_degrees'] for g in fit_errors)),
        'heldout_directions_present':
        all((any((g['axis'] == axis for g in checks)) for axis in ('longitudinal', 'vertical'))),
        'heldout_reference_agreement':
        bool(checks) and all(
            (g['error_degrees'] <= settings['maximum_check_angle_degrees'] for g in checks)),
        'road_probes_in_front':
        bool(np.all(depth > 1e-08)),
        'noise_trials_solved':
        len(cameras) >= 0.95 * settings['perturbations'],
        'focal_noise_stability':
        bool(fstats and fstats['relative_spread'] <= settings['maximum_focal_relative_spread']),
        'ground_noise_stability':
        len([v for v in changes if v is not None]) >= 0.95 * settings['perturbations']
        and bool(gstats and gstats['p95'] <= limits),
        'reference_deletion_stability':
        bounded(deletion, limits),
        'principal_assumption_stress':
        bounded(principal_trials, limits)
    }
    return {
        'camera':
        camera,
        'direction_fits':
        fits,
        'fit_references':
        fit_errors,
        'heldout_references':
        checks,
        'checks':
        flags,
        'internal_checks_passed':
        all(flags.values()),
        'focal_perturbation':
        fstats,
        'ground_perturbation':
        gstats,
        'noise_trials':
        trials,
        'object_deletion_trials':
        deletion,
        'principal_point_stress_trials':
        principal_trials,
        'ground_probe_image_px':
        probes.tolist(),
        'probe_noise_p95_fraction':
        point_p95,
        'ground_change_definition':
        '95th percentile point displacement / baseline probe-extent diagonal; arbitrary plane-distance gauge is fixed',
        'limitations': [
            'horizontal ground, centered principal point, square pixels, zero skew, no lens distortion',
            'pixel perturbation and object deletion are sensitivity checks, not accuracy measurements or confidence intervals',
            'manual line semantics and road planarity require review; no independent measured truth',
            'absolute scale and physical vehicle dimensions remain unknown'
        ],
        'metric_calibration_validated':
        False,
        'next_stage_ready':
        False,
        'manual_review':
        annotations['review_status'],
        'configuration':
        settings
    }
