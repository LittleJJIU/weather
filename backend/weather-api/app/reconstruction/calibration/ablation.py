"""Weather video reconstruction: calibration.ablation."""
import numpy as np
from app.reconstruction.calibration.consensus import warp_poses
from app.reconstruction.orientation.fitting import axis_delta
from app.reconstruction.orientation.selection import projection_errors, summarize
from app.reconstruction.scale.box_projection import project_boxes
from app.reconstruction.scale.geometry import camera_projection


def invariants(source, candidate):
    old = {str(v['track_id']): v for v in source}
    new = {str(v['track_id']): v for v in candidate}
    if old.keys() != new.keys():
        raise ValueError('Ablation changed vehicle population')
    for (ident, a) in old.items():
        b = new[ident]
        if a.get('source_track_ids') != b.get('source_track_ids'):
            raise ValueError('Ablation changed identity')
        if [s is None for s in a['states']] != [s is None for s in b['states']]:
            raise ValueError('Ablation changed visibility')
        if not np.array_equal(a['dimensions_m_wlh'], b['dimensions_m_wlh']):
            raise ValueError('Ablation changed frozen dimensions')


def paired_audit(source, candidate, groups, timeline, old_camera, new_camera, old_scale, new_scale,
                 oc, sc):
    """Hold out sparse pose keyframes from reporting; temporal fit can use these rows."""
    invariants(source, candidate)
    old = {str(v['track_id']): v for v in source}
    new = {str(v['track_id']): v for v in candidate}
    reports = []
    for g in groups:
        ident = g['track_id']
        fit = {r['frame_index'] for r in g['rows']}
        rows = [
            r for r in g['all_rows']
            if r['frame_index'] not in fit and (not timeline[r['frame_index']]['repeated']) and (
                not timeline[r['frame_index']]['padded']) and (
                    old[ident]['states'][r['frame_index']] is not None)
        ]
        if len(rows) < sc['minimum_audit_observations']:
            reports.append({
                'track_id': ident,
                'evaluated': False,
                'observations': len(rows),
                'reason': 'insufficient_audit_observations'
            })
            continue
        a = projection_errors(old[ident], rows, old_camera, old_scale)
        b = projection_errors(new[ident], rows, new_camera, new_scale)
        times = np.array([timeline[r['frame_index']]['video_time_seconds'] for r in rows])
        bins = np.floor((times - times[0]) / sc['validation_window_seconds'] + 1e-08).astype(int)
        windows = []
        covered = 0
        for index in np.unique(bins):
            mask = bins == index
            count = int(mask.sum())
            if count < sc['minimum_window_observations']:
                continue
            (before, after) = (summarize(a, mask), summarize(b, mask))
            covered += count
            checks = {
                'valid':
                after['all_projections_valid'],
                'size':
                after['size'] <= before['size'] + oc['maximum_size_log_error_increase'],
                'anchor':
                after['anchor'] <= before['anchor'] + sc['maximum_anchor_fraction_increase'],
                'coverage':
                after['undercoverage']
                <= before['undercoverage'] + sc['maximum_undercoverage_increase'],
                'tail':
                after['score_p90'] <= before['score_p90'] + sc['maximum_score_p90_increase']
            }
            windows.append({
                'start_seconds': float(times[mask][0]),
                'end_seconds': float(times[mask][-1]),
                'observations': count,
                'before': before,
                'after': after,
                'checks': checks,
                'passed': all(checks.values())
            })
        reports.append({
            'track_id':
            ident,
            'evaluated':
            True,
            'observations':
            len(rows),
            'before':
            summarize(a),
            'after':
            summarize(b),
            'windows':
            windows,
            'window_coverage':
            covered / len(rows),
            'passed':
            bool(windows) and covered / len(rows) >= sc['minimum_window_coverage_fraction'] and all(
                (w['passed'] for w in windows))
        })
    evaluated = [r for r in reports if r['evaluated']]

    def aggregate(side):
        return {
            key: float(np.median([r[side][key] for r in evaluated]))
            for key in ('size', 'anchor', 'undercoverage', 'score', 'score_p90')
        } if evaluated else {}

    (before, after) = (aggregate('before'), aggregate('after'))
    unsupported = []
    by_group = {g['track_id']: g for g in groups}
    for (ident, vehicle) in old.items():
        indices = [i for (i, s) in enumerate(vehicle['states']) if s is not None]
        if not indices:
            continue
        old_poses = np.array([[
            *np.array(vehicle['states'][i]['position_m']) / old_scale,
            vehicle['states'][i]['heading_rad']
        ] for i in indices])
        transferred = warp_poses(old_poses, old_camera, new_camera)
        times = np.array([
            timeline[r['frame_index']]['video_time_seconds']
            for r in by_group.get(ident, {}).get('all_rows', [])
        ])
        rows = []
        steps = []
        for (j, (i, expected)) in enumerate(zip(indices, transferred)):
            current = new[ident]['states'][i]
            distance = float(np.min(
                np.abs(times - timeline[i]['video_time_seconds']))) if len(times) else None
            if distance is None or distance > sc['maximum_audit_support_seconds']:
                rows.append({
                    'frame_index':
                    i,
                    'nearest_observation_seconds':
                    distance,
                    'axis_change_degrees':
                    abs(float(np.degrees(axis_delta(current['heading_rad'], expected[2])))),
                    'position_change_widths':
                    float(
                        np.linalg.norm(np.array(current['position_m']) - expected[:2] * new_scale) /
                        vehicle['dimensions_m_wlh'][0])
                })
            if j and i == indices[j - 1] + 1:
                steps.append(
                    abs(
                        float(
                            np.degrees(
                                axis_delta(current['heading_rad'],
                                           new[ident]['states'][indices[j - 1]]['heading_rad'])))))
        axis = max([0.0, *[r['axis_change_degrees'] for r in rows]])
        position = max([0.0, *[r['position_change_widths'] for r in rows]])
        step = max([0.0, *steps])
        unsupported.append({
            'track_id':
            ident,
            'unsupported_states':
            len(rows),
            'maximum_axis_change_degrees':
            axis,
            'maximum_position_change_widths':
            position,
            'maximum_axis_step_degrees':
            step,
            'passed':
            axis <= sc['maximum_unsupported_axis_change_degrees']
            and position <= sc['maximum_unsupported_position_widths']
            and (step <= sc['maximum_axis_step_degrees']),
            'changed_unsupported_frames': [
                r for r in rows
                if r['axis_change_degrees'] > sc['maximum_unsupported_axis_change_degrees']
                or r['position_change_widths'] > sc['maximum_unsupported_position_widths']
            ]
        })
    return {
        'before':
        before,
        'after':
        after,
        'evaluated_vehicles':
        len(evaluated),
        'total_observation_groups':
        len(groups),
        'failed_vehicle_ids': [r['track_id'] for r in evaluated if not r['passed']],
        'all_evaluated_windows_passed':
        bool(evaluated) and all((r['passed'] for r in evaluated)),
        'enough_vehicle_coverage':
        bool(groups) and len(evaluated) / len(groups) >= sc['minimum_window_coverage_fraction'],
        'score_improvement_fraction':
        1 - after['score'] / max(1e-09, before['score']) if evaluated else None,
        'unsupported_geometry_preserved':
        all((r['passed'] for r in unsupported)),
        'unsupported_checks':
        unsupported,
        'failed_unsupported_vehicle_ids': [r['track_id'] for r in unsupported if not r['passed']],
        'vehicles':
        reports,
        'note':
        'Sparse keyframes excluded; temporal/source fitting may use audit rows. Unsupported changes compared after camera-gauge transfer. No independent 3D truth.'
    }


def image_motion(vehicles, timeline, camera, scale):
    """Image-ground-anchor acceleration avoids comparing two different metric gauges."""
    accelerations = []
    stationary = []
    per_vehicle = []
    for v in vehicles:
        indices = [
            i for (i, s) in enumerate(v['states'])
            if s is not None and (not timeline[i]['repeated']) and (not timeline[i]['padded'])
        ]
        if len(indices) < 3:
            continue
        states = [v['states'][i] for i in indices]
        poses = np.array([[*np.array(s['position_m']) / scale, s['heading_rad']] for s in states])
        (boxes, valid) = project_boxes(poses, v['dimensions_m_wlh'], scale,
                                       camera_projection(camera))
        xy = np.column_stack([(boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 3]])
        height = max(1.0, float(np.median(boxes[:, 3] - boxes[:, 1])))
        times = np.array([timeline[i]['video_time_seconds'] for i in indices])
        values = []
        for j in range(1, len(times) - 1):
            (d1, d2) = (times[j] - times[j - 1], times[j + 1] - times[j])
            if min(d1, d2) > 0 and max(d1, d2) <= 0.2 and valid[j - 1:j + 2].all():
                values.append(
                    float(
                        np.linalg.norm((xy[j + 1] - xy[j]) / d2 - (xy[j] - xy[j - 1]) / d1) * 2 /
                        (d1 + d2) / height))
        accelerations.extend(values)
        positions = np.array([s['position_m'] for s in states])
        is_static = np.max(np.linalg.norm(positions - np.median(positions, axis=0),
                                          axis=1)) < v['dimensions_m_wlh'][0] * 0.1
        row = {
            'track_id':
            str(v['track_id']),
            'image_anchor_acceleration_heights_per_s2_p95':
            float(np.percentile(values, 95)) if values else 0.0,
            'projected_anchor_scatter_heights':
            float(np.sqrt(np.mean(np.sum((xy - np.median(xy, axis=0))**2, axis=1))) / height),
            'appears_static':
            bool(is_static)
        }
        per_vehicle.append(row)
        if is_static:
            stationary.append(row)
    return {
        'image_anchor_acceleration_heights_per_s2_p95':
        float(np.percentile(accelerations, 95)) if accelerations else 0.0,
        'static_candidates':
        stationary,
        'vehicles':
        per_vehicle,
        'note':
        'Projected box-bottom anchor; proxy, not measured ground contact.'
    }
