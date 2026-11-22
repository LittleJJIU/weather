"""Weather video reconstruction: orientation.replay."""
from copy import deepcopy
import numpy as np
from app.reconstruction.orientation.fitting import axis_delta
from app.reconstruction.replay.refinement import fit_pose
from app.reconstruction.replay.trajectory import local_motion
from app.reconstruction.scale.box_alignment import measure_replay


def interpolate_axes(times, source, timestamps, headings, config):
    (times, source, timestamps, headings) = map(lambda x: np.asarray(x, float),
                                                (times, source, timestamps, headings))
    if not len(timestamps) or len(headings) != len(timestamps) or len(times) != len(source) or (
            not np.all(np.diff(timestamps) > 0)) or (not np.isfinite(
                np.r_[times, source, timestamps, headings]).all()):
        raise ValueError('Invalid orientation timeline')
    target = np.interp(times, timestamps, headings)
    distance = np.maximum(timestamps[0] - times, times - timestamps[-1])
    distance = np.maximum(distance, 0)
    support = np.ones(len(times))
    outside = distance > config['maximum_heading_hold_seconds']
    support[outside] = np.clip(
        1 - (distance[outside] - config['maximum_heading_hold_seconds']) /
        config['heading_transition_seconds'], 0, 1)
    for (first, last) in zip(timestamps, timestamps[1:]):
        if last - first > config['maximum_interpolation_gap_seconds']:
            selected = (times > first) & (times < last)
            nearest = np.minimum(times[selected] - first, last - times[selected])
            support[selected] = np.clip(
                1 - (nearest - config['maximum_heading_hold_seconds']) /
                config['heading_transition_seconds'], 0, 1)
    angles = source + axis_delta(target, source) * support
    angles = np.unwrap(angles * 2) / 2
    angles += round((source[0] - angles[0]) / np.pi) * np.pi
    return (angles, support)


def apply(vehicle, track, timeline, estimate, group, camera, scale, pose_config, config, static):
    result = deepcopy(vehicle)
    result['orientation_estimate'] = deepcopy(estimate)
    if not estimate['accepted']:
        return result
    dimensions = np.array(estimate['dimensions_m_wlh'])
    result.update(dimensions_m_wlh=dimensions.tolist(),
                  dimensions_relative_wlh=(dimensions / scale).tolist())
    if estimate.get('dimension_mode') != 'fixed':
        result.update(dimension_source_before=vehicle['dimension_source'],
                      dimension_source='image_axis_shared_size',
                      dimension_source_label='IMAGE')
    elif not np.array_equal(dimensions, np.asarray(vehicle['dimensions_m_wlh'])):
        raise ValueError('Fixed-size candidate changed dimensions')
    valid = [i for (i, s) in enumerate(result['states']) if s]
    key_times = np.array(estimate['times'])
    key_poses = np.array(estimate['poses_relative'])
    if static:
        center = np.median(key_poses[:, :2], axis=0)
        heading = float(np.median(key_poses[:, 2]))
        for i in valid:
            result['states'][i].update(position_m=(center * scale).tolist(),
                                       center_road_relative=center.tolist(),
                                       heading_rad=heading,
                                       velocity_mps=[0.0, 0.0],
                                       heading_status='image_axis_shared_static_pose',
                                       dimensions_relative_wlh=result['dimensions_relative_wlh'],
                                       orientation_front_rear_ambiguous=True)
    elif estimate.get('motion_state') == 'uncertain':
        times = np.array([timeline[i]['video_time_seconds'] for i in valid])
        old_xy = np.array([vehicle['states'][i]['position_m'] for i in valid])
        old_heading = np.unwrap([vehicle['states'][i]['heading_rad'] for i in valid])
        sampled_xy = np.column_stack(
            [np.interp(key_times, times, old_xy[:, axis]) for axis in range(2)])
        sampled_heading = np.interp(key_times, times, old_heading)
        shift = np.median(key_poses[:, :2] * scale - sampled_xy, axis=0)
        angle_shift = float(np.median(axis_delta(key_poses[:, 2], sampled_heading)))
        for i in valid:
            original = vehicle['states'][i]
            state = result['states'][i]
            state.update(position_m=(np.array(original['position_m']) + shift).tolist(),
                         center_road_relative=((np.array(original['position_m']) + shift) /
                                               scale).tolist(),
                         heading_rad=original['heading_rad'] + angle_shift,
                         dimensions_relative_wlh=result['dimensions_relative_wlh'],
                         heading_status='image_axis_shared_correction_motion_uncertain',
                         orientation_front_rear_ambiguous=True)
        result['uncertain_motion_correction'] = {
            'position_shift_m': shift.tolist(),
            'axis_shift_degrees': float(np.degrees(angle_shift)),
            'relative_source_motion_preserved': True,
            'stationarity_confirmed': False
        }
    else:
        samples = {r['frame_index']: r for r in track['samples']}
        box_map = {r['frame_index']: r['box'] for r in group['all_rows']}
        groups = []
        indices = []
        for (i, row) in enumerate(result['states']):
            if row is None or timeline[i]['padded']:
                if indices:
                    groups.append(indices)
                    indices = []
            elif i in samples and (not timeline[i]['repeated']):
                indices.append(i)
        if indices:
            groups.append(indices)
        fit_reports = []
        for indices in groups:
            times = np.array([timeline[i]['video_time_seconds'] for i in indices])
            initial = np.array(
                [[*result['states'][i]['position_m'], result['states'][i]['heading_rad']]
                 for i in indices])
            (target, support) = interpolate_axes(times, initial[:, 2], key_times, key_poses[:, 2],
                                                 config)
            initial[:, 2] = target
            anchors = np.array([samples[i]['tracker_bottom_center_px'] for i in indices])
            boxes = np.array([box_map.get(i, [0, 0, 1, 1]) for i in indices])
            weights = np.array([float(i in box_map) for i in indices])
            for (j, i) in enumerate(indices):
                if weights[j]:
                    anchors[j] = [(boxes[j, 0] + boxes[j, 2]) / 2, boxes[j, 3]]
            (fitted, report) = fit_pose(times, initial, anchors, dimensions, camera, scale,
                                        pose_config, True, boxes, weights)
            fit_reports.append(report)
            if len(indices) < 2:
                continue
            (_, velocity) = local_motion(times, fitted[:, :2],
                                         pose_config['heading_window_seconds'])
            for i in range(indices[0], indices[-1] + 1):
                state = result['states'][i]
                if state is None or timeline[i]['padded']:
                    continue
                time = timeline[i]['video_time_seconds']
                state['position_m'] = [
                    float(np.interp(time, times, fitted[:, axis])) for axis in range(2)
                ]
                state['center_road_relative'] = (np.array(state['position_m']) / scale).tolist()
                state['heading_rad'] = float(np.interp(time, times, fitted[:, 2]))
                state['velocity_mps'] = [
                    float(np.interp(time, times, velocity[:, axis])) for axis in range(2)
                ]
                state['heading_status'] = 'image_axis_temporal_pose'
                state['orientation_image_support'] = float(np.interp(time, times, support))
                state['orientation_front_rear_ambiguous'] = True
                state['dimensions_relative_wlh'] = result['dimensions_relative_wlh']
        result['orientation_pose_fit_segments'] = fit_reports
    for (i, row) in enumerate(timeline):
        state = result['states'][i]
        if state:
            state['dimensions_relative_wlh'] = result['dimensions_relative_wlh']
        if row['repeated'] and (not row['padded']) and i and state and result['states'][i - 1]:
            for key in ('position_m', 'center_road_relative', 'heading_rad'):
                state[key] = deepcopy(result['states'][i - 1][key])
            state['velocity_mps'] = [0.0, 0.0]
    before = measure_replay([vehicle], [group], camera, scale)
    after = measure_replay([result], [group], camera, scale)
    estimate = result['orientation_estimate']
    estimate['actual_projection_before'] = before
    estimate['actual_projection_after'] = after
    valid_projection = after['all_projections_valid']
    shape_ok = after['median_vehicle_size_log_error'] <= before[
        'median_vehicle_size_log_error'] + config['maximum_size_log_error_increase']
    estimate['checks']['actual_export_projection'] = valid_projection and shape_ok
    if not estimate['checks']['actual_export_projection']:
        estimate.update(accepted=False, status='image_axis_export_rejected')
        original = deepcopy(vehicle)
        original['orientation_estimate'] = estimate
        return original
    return result
