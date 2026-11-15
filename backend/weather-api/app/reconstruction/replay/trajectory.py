"""Weather video reconstruction: replay.trajectory."""
import cv2
import numpy as np
from app.reconstruction.calibration.geometry import project_points
from app.reconstruction.scale.geometry import camera_projection


def cuboid_corners(center, dimensions, heading):
    """Road XY, heading counterclockwise from +X, length along heading, Z up."""
    (width, length, height) = np.asarray(dimensions, float)
    forward = np.array([np.cos(heading), np.sin(heading)])
    lateral = np.array([-forward[1], forward[0]])
    return np.array(
        [[*np.asarray(center) + sx * width / 2 * lateral + sy * length / 2 * forward, z]
         for z in (0.0, height) for sy in (-1, 1) for sx in (-1, 1)])


def project_box(center, dimensions, heading, projection):
    world = cuboid_corners(center, dimensions, heading)
    pixels = np.column_stack([world, np.ones(8)]) @ np.asarray(projection).T
    if not np.isfinite(pixels).all() or np.any(pixels[:, 2] <= 1e-08):
        raise ValueError('Cuboid projection is behind the camera')
    return pixels[:, :2] / pixels[:, 2:]


def box_anchor(corners):
    (low, high) = (np.min(corners, axis=0), np.max(corners, axis=0))
    return np.array([(low[0] + high[0]) / 2, high[1]])


def locate_center(anchor, initial, dimensions, heading, projection, config):
    """Fit XY to tracker-box bottom-center; this remains an approximate contact cue."""
    center = np.asarray(initial, float).copy()
    for _ in range(config['anchor_solver_iterations']):
        residual = box_anchor(project_box(center, dimensions, heading, projection)) - anchor
        if np.linalg.norm(residual) <= config['anchor_tolerance_px']:
            return center
        epsilon = 1e-05
        jacobian = np.column_stack([
            (box_anchor(
                project_box(center + np.eye(2)[i] * epsilon, dimensions, heading, projection)) -
             box_anchor(project_box(center, dimensions, heading, projection))) / epsilon
            for i in range(2)
        ])
        if np.linalg.cond(jacobian) > 100000.0:
            raise ValueError('Ill-conditioned fixed-box anchor fit')
        step = np.linalg.solve(jacobian, -residual)
        improved = False
        for fraction in (1.0, 0.5, 0.25, 0.125):
            trial = center + fraction * step
            try:
                error = box_anchor(project_box(trial, dimensions, heading, projection)) - anchor
            except ValueError:
                continue
            if np.linalg.norm(error) < np.linalg.norm(residual):
                (center, improved) = (trial, True)
                break
        if not improved:
            break
    if np.linalg.norm(box_anchor(project_box(center, dimensions, heading, projection)) -
                      anchor) > config['anchor_tolerance_px']:
        raise ValueError('Fixed-box anchor fit did not converge')
    return center


def local_motion(times, points, window):
    """Offline time-window local linear smoothing, with endpoint fits, no cross-gap use."""
    (times, points) = (np.asarray(times, float), np.asarray(points, float))
    (smooth, velocities) = ([], [])
    for time in times:
        chosen = np.abs(times - time) <= window / 2 + 1e-08
        if np.count_nonzero(chosen) < 3:
            chosen[np.argsort(np.abs(times - time))[:min(3, len(times))]] = True
        offsets = times[chosen] - time
        design = np.column_stack([np.ones(len(offsets)), offsets])
        coefficients = np.linalg.lstsq(design, points[chosen], rcond=None)[0]
        smooth.append(coefficients[0])
        velocities.append(coefficients[1])
    return (np.asarray(smooth), np.asarray(velocities))


def motion_headings(times, positions_m, config):
    (_, velocities) = local_motion(times, positions_m, config['heading_window_seconds'])
    moving = np.linalg.norm(velocities, axis=1) >= config['minimum_heading_speed_mps']
    if not np.any(moving):
        return None
    heading = np.unwrap(np.arctan2(velocities[:, 1], velocities[:, 0]))
    reliable = np.flatnonzero(moving)
    previous = heading[reliable[0]]
    for i in range(len(heading)):
        if moving[i]:
            previous = heading[i]
        heading[i] = previous
    return (np.unwrap(heading), moving)


def supported_groups(track, camera, support, timeline, config):
    (groups, group, rejected) = ([], [], [])
    hull = np.asarray(support, np.float32)
    for record in track['samples']:
        frame = record['frame_index']
        point = np.asarray(record['tracker_bottom_center_px'], float)
        (road, finite) = project_points([point], camera['image_to_road_relative'])
        valid = not record['edge_clipped'] and finite[0] and (cv2.pointPolygonTest(
            hull, tuple(point), False) >= 0)
        if timeline[frame]['repeated'] or timeline[frame]['padded']:
            raise ValueError('Repeated frames must not be independent tracker observations')
        if not valid:
            if group:
                groups.append(group)
                group = []
            rejected.append({'frame_index': frame, 'reason': 'outside_support_or_clipped'})
            continue
        if group and (record['segment'] != group[-1]['segment'] or record['video_time_seconds'] -
                      group[-1]['video_time_seconds'] > config['max_interpolation_gap_seconds']):
            groups.append(group)
            group = []
        group.append({**record, 'anchor_px': point, 'road_anchor_relative': road[0]})
    if group:
        groups.append(group)
    return (groups, rejected)


def reconstruct_track(track, dimensions, camera, support, timeline, scale, config):
    projection = camera_projection(camera)
    (groups, rejected) = supported_groups(track, camera, support, timeline, config)
    states = [None] * len(timeline)
    segment_summaries = []
    for (group_index, group) in enumerate(groups):
        if len(group) < config['minimum_segment_observations']:
            rejected.extend(({
                'frame_index': x['frame_index'],
                'reason': 'short_supported_segment'
            } for x in group))
            continue
        times = np.array([x['video_time_seconds'] for x in group])
        anchors = np.array([x['anchor_px'] for x in group])
        ground = np.array([x['road_anchor_relative'] for x in group])
        (ground, _) = local_motion(times, ground, config['smoothing_window_seconds'])
        initial_headings = motion_headings(times, ground * scale, config)
        if initial_headings is None:
            rejected.extend(({
                'frame_index': x['frame_index'],
                'reason': 'no_reliable_motion_heading'
            } for x in group))
            continue
        (headings, moving) = initial_headings
        (centers, anchor_fallbacks) = ([], [])
        for (i, anchor) in enumerate(anchors):
            try:
                centers.append(
                    locate_center(anchor, ground[i], dimensions, headings[i], projection, config))
                anchor_fallbacks.append(False)
            except (ValueError, np.linalg.LinAlgError):
                centers.append(ground[i])
                anchor_fallbacks.append(True)
        (centers, _) = local_motion(times, np.asarray(centers), config['smoothing_window_seconds'])
        revised = motion_headings(times, centers * scale, config)
        if revised is not None:
            (headings, moving) = revised
        (_, velocity) = local_motion(times, centers * scale, config['heading_window_seconds'])
        source_indices = np.array([x['frame_index'] for x in group])
        source_lookup = {x['frame_index']: i for (i, x) in enumerate(group)}
        for frame in range(int(source_indices[0]), int(source_indices[-1]) + 1):
            row = timeline[frame]
            time = row['video_time_seconds']
            if row['repeated'] or row['padded']:
                if not row['padded'] and frame > 0 and (states[frame - 1] is not None):
                    states[frame] = {
                        **states[frame - 1], 'frame_index': frame,
                        'video_time_seconds': time,
                        'provenance': 'source_repeat_hold',
                        'velocity_mps': [0.0, 0.0]
                    }
                continue
            right = min(int(np.searchsorted(times, time, side='left')), len(times) - 1)
            left = max(0, right - 1)
            if frame not in source_lookup and times[right] - times[left] > config[
                    'max_interpolation_gap_seconds'] + 1e-08:
                continue
            center = np.array([np.interp(time, times, centers[:, axis]) for axis in range(2)])
            heading = float(np.interp(time, times, headings))
            nearest = int(np.argmin(np.abs(times - time)))
            fallback = bool(anchor_fallbacks[nearest])
            states[frame] = {
                'frame_index': frame,
                'video_time_seconds': time,
                'segment': group_index,
                'center_road_relative': center.tolist(),
                'position_m': (center * scale).tolist(),
                'heading_rad': heading,
                'heading_status': 'motion' if moving[nearest] else 'held_low_speed',
                'velocity_mps':
                [float(np.interp(time, times, velocity[:, axis])) for axis in range(2)],
                'provenance':
                'tracker_observed' if frame in source_lookup else 'short_gap_interpolation',
                'position_anchor_fallback': fallback,
                'dimensions_relative_wlh': list(dimensions)
            }
        segment_summaries.append({
            'segment': group_index,
            'observations': len(group),
            'start_seconds': float(times[0]),
            'end_seconds': float(times[-1]),
            'anchor_fit_fallbacks': sum(anchor_fallbacks)
        })
    for (i, row) in enumerate(timeline):
        if row['repeated'] and (not row['padded']) and (i > 0) and (states[i]
                                                                    is None) and (states[i - 1]
                                                                                  is not None):
            states[i] = {
                **states[i - 1], 'frame_index': i,
                'video_time_seconds': row['video_time_seconds'],
                'provenance': 'source_repeat_hold',
                'velocity_mps': [0.0, 0.0]
            }
    return {
        'track_id': track['track_id'],
        'dimensions_relative_wlh': list(dimensions),
        'dimensions_m_wlh': (np.asarray(dimensions) * scale).tolist(),
        'segments': segment_summaries,
        'rejected_observations': rejected,
        'states': states
    }
