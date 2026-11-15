"""Weather video reconstruction: orientation.structure replay."""
from copy import deepcopy
import numpy as np
from app.reconstruction.orientation.structure_fitting import fit_window, point_errors
from app.reconstruction.replay.trajectory import local_motion
from app.reconstruction.replay.diagnostics import motion_metrics


def observations(window):
    return np.array([[[np.nan, np.nan] if p is None else p for p in frame]
                     for frame in window['points_px']], float)


def blend_corrections(corrections, timestamps, config):
    """Smooth image-supported corrections; C2 fade only at support-union edges."""
    values = np.zeros((len(timestamps), 3))
    support = np.zeros(len(timestamps))
    unions = []
    for (times, delta) in sorted(corrections, key=lambda item: item[0][0]):
        if unions and times[0] <= unions[-1][1] + 1e-08:
            unions[-1][1] = max(unions[-1][1], times[-1])
            unions[-1][2].append((times, delta))
        else:
            unions.append([times[0], times[-1], [(times, delta)]])
    for (first, last, items) in unions:
        active = (timestamps >= first) & (timestamps <= last)
        t = timestamps[active]
        samples = np.concatenate([a for (a, _) in items])
        targets = np.concatenate([b for (_, b) in items])
        weights = np.exp(-0.5 *
                         ((t[:, None] - samples[None]) / config['blend_bandwidth_seconds'])**2)
        average = weights @ targets / np.maximum(weights.sum(axis=1)[:, None], 1e-12)
        u = np.clip(np.minimum(t - first, last - t) / (config['window_seconds'] / 2), 0, 1)
        fade = u**3 * (10 + u * (-15 + 6 * u))
        values[active] = average * fade[:, None]
        support[active] = fade
    return (values, support)


def refine(vehicle, windows, timeline, projection, scale, config):
    result = deepcopy(vehicle)
    reports = []
    corrections = []
    dimensions = np.array(vehicle['dimensions_m_wlh']) / scale
    for window in windows:
        indices = window['frame_indices']
        source = np.array([[
            *np.array(vehicle['states'][i]['position_m']) / scale,
            vehicle['states'][i]['heading_rad']
        ] for i in indices])
        source[:, 2] = np.unwrap(source[:, 2])
        data = observations(window)
        if data.shape[1] == 0 or not window.get('camera_tracking_valid', True):
            reports.append({
                'accepted': False,
                'status':
                'no_body_features' if data.shape[1] == 0 else 'background_camera_tracking_failed',
                'frame_indices': indices
            })
            continue
        local_projection = np.asarray(
            window.get('camera_warps', np.tile(np.eye(3), (len(indices), 1, 1)))) @ projection
        (fitted, report) = fit_window(window['times'], source, data, window['boxes'], dimensions,
                                      local_projection, config)
        report['frame_indices'] = indices
        reports.append(report)
        if report['accepted']:
            corrections.append((np.array(window['times']), fitted - source))
    estimate = {
        'accepted': False,
        'status': 'no_accepted_structure_windows',
        'windows': reports,
        'dimension_mode': 'fixed',
        'dimensions_m_wlh': vehicle['dimensions_m_wlh'],
        'checks': {},
        'independent_3d_truth': False
    }
    result['orientation_estimate'] = estimate
    if not corrections:
        return result
    alltimes = np.array([r['video_time_seconds'] for r in timeline])
    (correction, support) = blend_corrections(corrections, alltimes, config)
    for (i, state) in enumerate(result['states']):
        if state is None or timeline[i]['padded'] or (not np.any(correction[i])):
            continue
        original = vehicle['states'][i]
        state.update(position_m=(np.array(original['position_m']) +
                                 correction[i, :2] * scale).tolist(),
                     center_road_relative=(np.array(original['position_m']) / scale +
                                           correction[i, :2]).tolist(),
                     heading_rad=float(original['heading_rad'] + correction[i, 2]),
                     heading_status='short_window_structure_bundle',
                     structure_support_weight=float(support[i]))
    segment = []
    segments = []
    for (i, state) in enumerate(result['states']):
        if state is None or timeline[i]['padded'] or (
                segment and state.get('segment') != result['states'][segment[-1]].get('segment')):
            if segment:
                segments.append(segment)
            segment = []
        if state and (not timeline[i]['padded']) and (not timeline[i]['repeated']):
            segment.append(i)
    if segment:
        segments.append(segment)
    for indices in segments:
        if len(indices) < 2:
            continue
        (_, velocity) = local_motion(alltimes[indices],
                                     np.array([result['states'][i]['position_m'] for i in indices]),
                                     0.8)
        for (i, v) in zip(indices, velocity):
            result['states'][i]['velocity_mps'] = v.tolist()
    for (i, state) in enumerate(result['states']):
        if state and timeline[i]['repeated'] and i and result['states'][i - 1] and (
                not timeline[i]['padded']):
            for key in ('position_m', 'center_road_relative', 'heading_rad'):
                state[key] = deepcopy(result['states'][i - 1][key])
            state['velocity_mps'] = [0.0, 0.0]
    actual = []
    for (window, report) in zip(windows, reports):
        if not report['accepted']:
            continue
        indices = window['frame_indices']
        held = report['heldout_feature_indices']
        data = observations(window)[:, held]
        poses = np.array([[
            *np.array(result['states'][i]['position_m']) / scale, result['states'][i]['heading_rad']
        ] for i in indices])
        local_projection = np.asarray(
            window.get('camera_warps', np.tile(np.eye(3), (len(indices), 1, 1)))) @ projection
        (metrics, _) = point_errors(poses, data, dimensions, local_projection, config)
        before = report['heldout_before']
        passed = metrics[
            'median_px'] <= before['median_px'] + config['maximum_heldout_increase_px'] and metrics[
                'p90_px'] <= before['p90_px'] + config['maximum_heldout_increase_px']
        actual.append({
            'frame_indices': indices,
            'before': before,
            'actual_export': metrics,
            'passed': passed
        })
    before_motion = motion_metrics([vehicle], timeline)
    after_motion = motion_metrics([result], timeline)
    temporal = {
        'heading_step_not_worse':
        after_motion['heading_step_degrees_p95'] <= before_motion['heading_step_degrees_p95'] +
        config['maximum_heading_step_increase_degrees'],
        'acceleration_not_worse':
        after_motion['position_acceleration_mps2_p95']
        <= before_motion['position_acceleration_mps2_p95'] *
        (1 + config['maximum_acceleration_increase_fraction']) +
        config['maximum_acceleration_increase_mps2']
    }
    checks = {'actual_export_heldout_structure': all((r['passed'] for r in actual)), **temporal}
    accepted = all(checks.values())
    estimate.update(
        accepted=accepted,
        status='structure_bundle_accepted' if accepted else 'structure_actual_export_rejected',
        checks=checks,
        actual_export_structure=actual,
        temporal_before=before_motion,
        temporal_after=after_motion,
        accepted_windows=len(corrections),
        total_windows=len(windows),
        max_axis_change_degrees=float(np.max(np.abs(np.degrees(correction[:, 2])))),
        max_position_change_m=float(np.max(np.linalg.norm(correction[:, :2] * scale, axis=1))))
    if not estimate['accepted']:
        result = deepcopy(vehicle)
        result['orientation_estimate'] = estimate
    return result
