"""Weather video reconstruction: coverage.stationary."""
import numpy as np
from app.reconstruction.replay.trajectory import reconstruct_track, supported_groups, local_motion, motion_headings, locate_center
from app.reconstruction.scale.geometry import camera_projection


def reconstruct_with_stationary(track,
                                dimensions,
                                camera,
                                support,
                                timeline,
                                scale,
                                replay_config,
                                coverage_config,
                                force_stationary=False,
                                fixed_heading_degrees=None):
    result = reconstruct_track(track, dimensions, camera, support, timeline, scale, replay_config)
    pose_override = force_stationary or fixed_heading_degrees is not None
    if pose_override:
        result['segments'] = []
    (groups, _) = supported_groups(track, camera, support, timeline, replay_config)
    projection = camera_projection(camera)
    overrides = coverage_config['stationary_heading_overrides_degrees']
    default = coverage_config['default_stationary_heading_degrees']
    heading = np.deg2rad(overrides.get(str(track['track_id']), default))
    source = 'manual_stationary_heading' if str(
        track['track_id']) in overrides else 'assumed_road_axis'
    if fixed_heading_degrees is not None:
        (heading, source) = (np.deg2rad(fixed_heading_degrees), 'manual_fixed_heading')
    recovered = set()
    for (group_index, group) in enumerate(groups):
        if len(group) < replay_config['minimum_segment_observations']:
            continue
        times = np.array([r['video_time_seconds'] for r in group])
        (ground, _) = local_motion(times, np.array([r['road_anchor_relative'] for r in group]),
                                   replay_config['smoothing_window_seconds'])
        if not pose_override and motion_headings(times, ground * scale, replay_config) is not None:
            continue
        (centers, failures) = ([], [])
        for (i, row) in enumerate(group):
            try:
                centers.append(
                    locate_center(row['anchor_px'], ground[i], dimensions, heading, projection,
                                  replay_config))
                failures.append(False)
            except (ValueError, np.linalg.LinAlgError):
                centers.append(ground[i])
                failures.append(True)
        (centers, _) = local_motion(times, np.asarray(centers),
                                    replay_config['smoothing_window_seconds'])
        (_, velocities) = local_motion(times, centers * scale,
                                       replay_config['heading_window_seconds'])
        if force_stationary:
            centers[:] = np.median(centers, axis=0)
            velocities[:] = 0.0
        observed = {r['frame_index'] for r in group}
        for index in range(group[0]['frame_index'], group[-1]['frame_index'] + 1):
            row = timeline[index]
            if row['padded']:
                continue
            if row['repeated']:
                if index and result['states'][index - 1] is not None:
                    result['states'][index] = {
                        **result['states'][index - 1], 'frame_index': index,
                        'video_time_seconds': row['video_time_seconds'],
                        'provenance': 'source_repeat_hold',
                        'velocity_mps': [0.0, 0.0]
                    }
                continue
            time = row['video_time_seconds']
            nearest = int(np.argmin(np.abs(times - time)))
            center = [float(np.interp(time, times, centers[:, axis])) for axis in range(2)]
            result['states'][index] = {
                'frame_index':
                index,
                'video_time_seconds':
                time,
                'segment':
                group_index,
                'center_road_relative':
                center,
                'position_m': (np.asarray(center) * scale).tolist(),
                'heading_rad':
                float(heading),
                'heading_status':
                source,
                'heading_direction_ambiguous':
                source == 'assumed_road_axis',
                'velocity_mps':
                [float(np.interp(time, times, velocities[:, axis])) for axis in range(2)],
                'provenance':
                'stationary_group_median_assumption' if force_stationary else
                'tracker_observed' if index in observed else 'short_gap_interpolation',
                'position_anchor_fallback':
                failures[nearest],
                'dimensions_relative_wlh':
                list(dimensions)
            }
        recovered.update(observed)
        result['segments'].append({
            'segment': group_index,
            'observations': len(group),
            'start_seconds': float(times[0]),
            'end_seconds': float(times[-1]),
            'anchor_fit_fallbacks': sum(failures),
            'heading_source': source
        })
    for (i, row) in enumerate(timeline):
        if row['repeated'] and (not row['padded']) and i:
            if (pose_override
                    or result['states'][i] is None) and result['states'][i - 1] is not None:
                result['states'][i] = {
                    **result['states'][i - 1], 'frame_index': i,
                    'video_time_seconds': row['video_time_seconds'],
                    'provenance': 'source_repeat_hold',
                    'velocity_mps': [0.0, 0.0]
                }
            elif pose_override and result['states'][i - 1] is None:
                result['states'][i] = None
    result['rejected_observations'] = [
        r for r in result['rejected_observations']
        if not (r['frame_index'] in recovered and r['reason'] == 'no_reliable_motion_heading')
    ]
    for row in result['states']:
        if row is not None:
            row.setdefault('heading_direction_ambiguous', False)
    result['stationary_observations_recovered'] = len(recovered)
    if force_stationary:
        result[
            'stationary_position_assumption'] = 'fixed median per visible continuous group; explicitly configured from source-video review'
    return result
