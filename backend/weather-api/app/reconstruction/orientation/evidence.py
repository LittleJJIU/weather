"""Weather video reconstruction: orientation.evidence."""
import cv2
import numpy as np
from app.reconstruction.orientation.features import extract
from app.reconstruction.calibration.geometry import project_points
from app.reconstruction.replay.trajectory import local_motion
from app.reconstruction.orientation.motion import pair_motion, camera_motion


def motion_evidence(group, timeline, camera):
    rows = group['all_rows']
    times = np.array([timeline[r['frame_index']]['video_time_seconds'] for r in rows])
    boxes = np.array([r['box'] for r in rows])
    pixels = np.column_stack([(boxes[:, 0] + boxes[:, 2]) / 2, boxes[:, 3]])
    (smooth, pixel_velocity) = local_motion(times, pixels, 0.8)
    noise = max(1.0, float(np.median(np.linalg.norm(pixels - smooth, axis=1))))
    signal = np.linalg.norm(pixel_velocity, axis=1) * 0.8 / noise
    strength = np.clip((signal - 3) / 6, 0, 1)
    strength *= np.clip(
        np.linalg.norm(pixel_velocity, axis=1) * 0.8 /
        np.maximum(3.0, 0.03 * np.linalg.norm(boxes[:, 2:] - boxes[:, :2], axis=1)), 0, 1)
    (ground, valid) = project_points(pixels, camera['image_to_road_relative'])
    if not valid.all():
        strength[:] = 0
        ground = np.nan_to_num(ground)
    (_, velocity) = local_motion(times, ground, 0.8)
    return {
        r['frame_index']: {
            'motion_axis_rad': float(np.arctan2(v[1], v[0])),
            'motion_reliability': float(w)
        }
        for (r, v, w) in zip(rows, velocity, strength)
    }


def select_motion_rows(rows, timeline, config):
    """Motion has its own cadence, using independent observed source frames."""
    chosen = []
    last_time = -float('inf')
    for row in rows:
        stamp = timeline[row['frame_index']]
        if stamp['repeated'] or stamp['padded']:
            continue
        seconds = stamp['video_time_seconds']
        if seconds - last_time >= config['motion_sample_interval_seconds'] - 1e-09:
            chosen.append(row)
            last_time = seconds
    return chosen


def collect(video, groups, timeline, config, camera=None, *, extract_structure=True):
    requested = {}
    motion_requested = {}
    boxes_by_frame = {}
    for group in groups:
        for row in group['all_rows']:
            boxes_by_frame.setdefault(row['frame_index'], []).append(row['box'])
    result = {group['track_id']: [] for group in groups}
    body_records = {group['track_id']: [] for group in groups}
    for group in groups:
        movement = motion_evidence(group, timeline, camera) if camera is not None else {}
        for row in group['rows'] if extract_structure else []:
            if timeline[row['frame_index']]['repeated'] or timeline[row['frame_index']]['padded']:
                raise ValueError('Orientation evidence must use independent source frames')
            requested.setdefault(row['frame_index'], []).append((group['track_id'], {
                **row,
                **movement.get(row['frame_index'], {})
            }))
        for row in select_motion_rows(group['all_rows'], timeline, config):
            motion_requested.setdefault(row['frame_index'], []).append((group['track_id'], row))
    indices = set(requested) | set(motion_requested)
    if not indices:
        return (result, body_records)
    capture = cv2.VideoCapture(str(video))
    previous = {}
    try:
        for index in range(max(indices) + 1):
            (ok, image) = capture.read()
            if not ok:
                raise ValueError('Source ended before orientation observations')
            if index not in indices:
                continue
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            for (ident, row) in requested.get(index, []):
                feature = extract(image, row['box'], config)
                result[ident].append({
                    'row': {
                        **row, 'seconds': timeline[index]['video_time_seconds']
                    },
                    'feature': feature
                })
            backgrounds = {}
            for (ident, row) in motion_requested.get(index, []):
                seconds = timeline[index]['video_time_seconds']
                body_motion = {'status': 'first_observation'}
                if ident in previous:
                    (last_gray, last_row, last_time) = previous[ident]
                    elapsed = seconds - last_time
                    if elapsed <= 0 or elapsed > config['maximum_motion_pair_seconds']:
                        body_motion = {'status': 'gap_reset', 'elapsed_seconds': elapsed}
                    else:
                        last_index = last_row['frame_index']
                        excluded = boxes_by_frame.get(last_index, []) + boxes_by_frame.get(
                            index, [])
                        if last_index not in backgrounds:
                            backgrounds[last_index] = camera_motion(last_gray, gray, excluded)
                        body_motion = pair_motion(last_gray,
                                                  gray,
                                                  last_row['box'],
                                                  None,
                                                  excluded,
                                                  config,
                                                  background_motion=backgrounds[last_index],
                                                  current_box=row['box'])
                        body_motion['elapsed_seconds'] = elapsed
                body_records[ident].append({
                    'row': {
                        'frame_index': index,
                        'seconds': seconds,
                        'box': row['box']
                    },
                    'body_motion': body_motion
                })
                previous[ident] = (gray, row, seconds)
    finally:
        capture.release()
    return (result, body_records)
