"""Weather video reconstruction: orientation.selection."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
import numpy as np
from app.reconstruction.orientation.fitting import axis_delta
from app.reconstruction.scale.box_projection import project_boxes, box_features
from app.reconstruction.scale.geometry import camera_projection


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'pose_candidates_config.json').read_text(encoding='utf8'))
    config = json.loads(Path(path).read_text(encoding='utf8'))
    if not isinstance(config, dict) or set(config) != set(defaults):
        raise ValueError('Invalid pose candidate configuration')
    if type(config['allow_shared_dimension_selection']) is not bool:
        raise ValueError('Shared-size policy must be boolean')
    bounds = {
        'validation_window_seconds': (0.5, 5),
        'minimum_audit_observations': (4, 100),
        'minimum_window_observations': (2, 30),
        'minimum_window_coverage_fraction': (0.5, 1),
        'maximum_audit_support_seconds': (0.05, 2),
        'maximum_unsupported_axis_change_degrees': (0.5, 15),
        'maximum_unsupported_position_widths': (0.01, 0.5),
        'maximum_anchor_fraction_increase': (0.001, 0.1),
        'maximum_undercoverage_increase': (0.001, 0.1),
        'maximum_score_p90_increase': (0.005, 0.2),
        'minimum_score_improvement_fraction': (0.001, 0.2),
        'shared_dimension_extra_improvement_fraction': (0.001, 0.2),
        'maximum_axis_step_degrees': (2, 20)
    }
    for (key, (low, high)) in bounds.items():
        v = config[key]
        if type(v) not in (int, float) or not np.isfinite(v) or (not low <= v <= high):
            raise ValueError('Invalid pose candidate setting: ' + key)
    for key in ('minimum_audit_observations', 'minimum_window_observations'):
        if type(config[key]) is not int:
            raise ValueError('Pose candidate counts must be integers')
    if config['minimum_window_observations'] > config['minimum_audit_observations']:
        raise ValueError('Invalid audit sample bounds')
    return config


def projection_errors(vehicle, rows, camera, scale):
    states = [vehicle['states'][r['frame_index']] for r in rows]
    poses = np.array([[*np.array(s['position_m']) / scale, s['heading_rad']] for s in states])
    (boxes, valid) = project_boxes(poses, vehicle['dimensions_m_wlh'], scale,
                                   camera_projection(camera))
    observed = np.array([r['box'] for r in rows])
    size = observed[:, 2:] - observed[:, :2]
    features = box_features(boxes) - box_features(observed)
    size_error = np.mean(np.abs(features[:, 2:]), axis=1)
    anchor = np.linalg.norm(features[:, :2], axis=1) / np.maximum(1.0, size[:, 1])
    missed = np.maximum(
        np.column_stack([boxes[:, :2] - observed[:, :2], observed[:, 2:] - boxes[:, 2:]]) /
        np.tile(size, (1, 2)), 0)
    coverage = np.mean(missed, axis=1)
    return {
        'valid': valid,
        'size': size_error,
        'anchor': anchor,
        'undercoverage': coverage,
        'score': size_error + anchor + coverage
    }


def summarize(errors, mask=None):
    if mask is None:
        mask = np.ones(len(errors['score']), bool)
    return {
        **{
            k: float(np.median(errors[k][mask]))
            for k in ('size', 'anchor', 'undercoverage', 'score')
        }, 'score_p90': float(np.percentile(errors['score'][mask], 90)),
        'all_projections_valid': bool(errors['valid'][mask].all())
    }


def assess(source, candidate, group, timeline, camera, scale, orientation_config, config):
    if str(source['track_id']) != str(candidate['track_id']) or source.get(
            'source_track_ids') != candidate.get('source_track_ids') or [
                s is not None for s in source['states']
            ] != [s is not None for s in candidate['states']]:
        return {'eligible': False, 'reason': 'identity_or_visibility_changed', 'windows': []}
    fit_frames = {r['frame_index'] for r in group['rows']}
    rows = [
        r for r in group['all_rows']
        if r['frame_index'] not in fit_frames and (not timeline[r['frame_index']]['repeated']) and
        (not timeline[r['frame_index']]['padded']) and (source['states'][
            r['frame_index']] is not None) and (candidate['states'][r['frame_index']] is not None)
    ]
    if len(rows) < config['minimum_audit_observations']:
        return {
            'eligible': False,
            'reason': 'insufficient_temporal_audit',
            'observation_count': len(rows),
            'windows': []
        }
    old = projection_errors(source, rows, camera, scale)
    new = projection_errors(candidate, rows, camera, scale)
    before = summarize(old)
    after = summarize(new)
    times = np.array([timeline[r['frame_index']]['video_time_seconds'] for r in rows])
    bins = np.floor((times - times[0]) / config['validation_window_seconds'] + 1e-08).astype(int)
    windows = []
    covered = 0
    for index in np.unique(bins):
        mask = bins == index
        count = int(mask.sum())
        if count < config['minimum_window_observations']:
            windows.append({'index': int(index), 'observations': count, 'evaluated': False})
            continue
        a = summarize(old, mask)
        b = summarize(new, mask)
        covered += count
        checks = {
            'finite':
            b['all_projections_valid'],
            'size':
            b['size'] <= a['size'] + orientation_config['maximum_size_log_error_increase'],
            'anchor':
            b['anchor'] <= a['anchor'] + config['maximum_anchor_fraction_increase'],
            'coverage':
            b['undercoverage'] <= a['undercoverage'] + config['maximum_undercoverage_increase'],
            'tail':
            b['score_p90'] <= a['score_p90'] + config['maximum_score_p90_increase']
        }
        windows.append({
            'index': int(index),
            'start_seconds': float(times[mask][0]),
            'end_seconds': float(times[mask][-1]),
            'observations': count,
            'evaluated': True,
            'before': a,
            'after': b,
            'checks': checks,
            'passed': all(checks.values())
        })
    step = max([
        0.0, *[
            abs(float(np.degrees(axis_delta(b['heading_rad'], a['heading_rad']))))
            for (a, b) in zip(candidate['states'], candidate['states'][1:])
            if a is not None and b is not None
        ]
    ])
    observed_times = np.array(
        [timeline[r['frame_index']]['video_time_seconds'] for r in group['all_rows']])
    unsupported = []
    for (i, (a, b)) in enumerate(zip(source['states'], candidate['states'])):
        if a is None:
            continue
        distance = float(np.min(np.abs(observed_times - timeline[i]['video_time_seconds'])))
        if distance > config['maximum_audit_support_seconds']:
            unsupported.append({
                'frame_index':
                i,
                'nearest_observation_seconds':
                distance,
                'axis_change_degrees':
                abs(float(np.degrees(axis_delta(b['heading_rad'], a['heading_rad'])))),
                'position_change_widths':
                float(
                    np.linalg.norm(np.array(b['position_m']) - a['position_m']) /
                    source['dimensions_m_wlh'][0])
            })
    supported_change = all(
        (r['axis_change_degrees'] <= config['maximum_unsupported_axis_change_degrees']
         and r['position_change_widths'] <= config['maximum_unsupported_position_widths']
         for r in unsupported))
    checks = {
        'finite':
        after['all_projections_valid'],
        'enough_window_coverage':
        covered / len(rows) >= config['minimum_window_coverage_fraction'],
        'all_evaluated_windows_passed':
        all((w['passed'] for w in windows if w['evaluated'])),
        'unsupported_geometry_preserved':
        supported_change,
        'axis_continuity':
        step <= config['maximum_axis_step_degrees'],
        'overall_improvement':
        after['score'] < before['score'] -
        max(1e-06, before['score'] * config['minimum_score_improvement_fraction'])
    }
    return {
        'eligible':
        all(checks.values()),
        'checks':
        checks,
        'observation_count':
        len(rows),
        'window_observation_coverage':
        covered / len(rows),
        'before':
        before,
        'after':
        after,
        'windows':
        windows,
        'max_axis_step_degrees':
        step,
        'audit_frame_indices': [r['frame_index'] for r in rows],
        'unsupported_state_count':
        len(unsupported),
        'max_unsupported_axis_change_degrees':
        max([0.0, *[r['axis_change_degrees'] for r in unsupported]]),
        'max_unsupported_position_change_widths':
        max([0.0, *[r['position_change_widths'] for r in unsupported]]),
        'note':
        'Excluded sparse geometry fit frames; temporal/source fitting may have used these observations. Proxy audit, not independent 3D truth.'
    }


def choose(source,
           candidates,
           group,
           timeline,
           camera,
           scale,
           orientation_config,
           config,
           *,
           candidate_order=None):
    if candidate_order is not None and (len(set(candidate_order)) != len(candidate_order)
                                        or set(candidate_order) != set(candidates)):
        raise ValueError('Invalid fixed-size candidate order')
    reports = {}
    eligible = {}
    for (name, vehicle) in candidates.items():
        if (name == 'fixed' or candidate_order is not None) and (not np.array_equal(
                vehicle['dimensions_m_wlh'], source['dimensions_m_wlh'])):
            reports[name] = {'eligible': False, 'reason': 'fixed_dimensions_changed'}
            continue
        estimate = vehicle['orientation_estimate']
        if not estimate['accepted']:
            reports[name] = {'eligible': False, 'reason': estimate['status'], 'fit': estimate}
            continue
        report = assess(source, vehicle, group, timeline, camera, scale, orientation_config, config)
        report['fit'] = estimate
        report['selection_allowed'] = name != 'shared' or config['allow_shared_dimension_selection']
        reports[name] = report
        if report['eligible'] and report['selection_allowed']:
            eligible[name] = report['after']['score']
    winner = 'baseline'
    if candidate_order is not None:
        for name in candidate_order:
            if name in eligible and (winner == 'baseline' or eligible[name] < eligible[winner] *
                                     (1 - config['minimum_score_improvement_fraction'])):
                winner = name
        return (winner, {
            'selected': winner,
            'candidates': reports,
            'whole_track_selection': True,
            'metric_geometry_validated': False,
            'candidate_preference_order': list(candidate_order)
        })
    if 'fixed' in eligible:
        winner = 'fixed'
    if 'shared' in eligible and (winner == 'baseline' or eligible['shared'] < eligible['fixed'] *
                                 (1 - config['shared_dimension_extra_improvement_fraction'])):
        winner = 'shared'
    return (winner, {
        'selected': winner,
        'candidates': reports,
        'whole_track_selection': True,
        'metric_geometry_validated': False
    })
