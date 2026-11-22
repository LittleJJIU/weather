"""Weather video reconstruction: orientation.structure tracking."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
import cv2
import numpy as np
from app.reconstruction.orientation.motion import camera_motion


def load_config(path):
    default = CONFIG_ROOT / 'structure_config.json'
    values = json.loads(Path(path).read_text(encoding='utf8'))
    if not isinstance(values, dict) or set(values) != set(json.loads(default.read_text('utf8'))):
        raise ValueError('Invalid structure configuration keys')
    bounds = {
        'sample_interval_seconds': (0.05, 0.3),
        'window_seconds': (0.5, 1.5),
        'window_stride_seconds': (0.2, 1.0),
        'maximum_pair_seconds': (0.1, 0.5),
        'maximum_frames': (4, 12),
        'minimum_frames': (4, 8),
        'maximum_points': (16, 60),
        'minimum_points': (9, 30),
        'minimum_point_span_seconds': (0.15, 0.8),
        'maximum_forward_backward_px': (0.3, 3.0),
        'minimum_box_side_px': (20, 80),
        'point_sigma_px': (0.5, 4.0),
        'position_prior_widths': (0.05, 0.3),
        'heading_prior_degrees': (3, 25),
        'landmark_prior_fraction': (0.1, 0.5),
        'maximum_position_widths': (0.05, 0.4),
        'maximum_heading_change_degrees': (3, 25),
        'correction_velocity_sigma': (0.1, 2.0),
        'maximum_iterations': (2, 10),
        'minimum_point_improvement_fraction': (0.005, 0.15),
        'maximum_heldout_increase_px': (0.01, 0.5),
        'maximum_projection_increase': (0.005, 0.08),
        'minimum_spatial_coverage': (0.1, 0.5),
        'blend_bandwidth_seconds': (0.15, 0.6),
        'maximum_acceleration_increase_fraction': (0, 0.1),
        'maximum_acceleration_increase_mps2': (0.01, 0.2),
        'maximum_heading_step_increase_degrees': (0.01, 0.1),
        'maximum_window_seconds_budget': (1, 15)
    }
    integers = ('maximum_frames', 'minimum_frames', 'maximum_points', 'minimum_points',
                'maximum_iterations')
    for (key, (lo, hi)) in bounds.items():
        v = values[key]
        if type(v) not in (int, float) or not np.isfinite(v) or (not lo <= v <= hi) or (
                key in integers and type(v) is not int):
            raise ValueError('Invalid structure setting: ' + key)
    if not (values['minimum_frames'] <= values['maximum_frames']
            and values['minimum_points'] <= values['maximum_points'] and
            (values['sample_interval_seconds'] < values['maximum_pair_seconds'] <=
             values['window_seconds']) and
            (values['window_stride_seconds'] <= values['window_seconds'])):
        raise ValueError('Invalid structure configuration ranges')
    return values


def plan_windows(group, vehicle, timeline, config):
    """Never bridge missing states, source-ID changes, padded or long-gap frames."""
    runs = []
    run = []
    previous = None
    for row in group['all_rows']:
        i = row['frame_index']
        stamp = timeline[i]
        state = vehicle['states'][i]
        if stamp['repeated']:
            continue
        t = stamp['video_time_seconds']
        identity = (state.get('segment'),
                    row.get('structure_source_id', row.get(
                        'track_id', row.get('source_track_id')))) if state else None
        broken = not state or stamp['padded'] or min(np.subtract(
            row['box'][2:], row['box'][:2])) < config['minimum_box_side_px']
        if previous is not None and (t - previous[0] > config['maximum_pair_seconds']
                                     or identity != previous[1] or any(
                                         (s is None
                                          for s in vehicle['states'][previous[2] + 1:i]))):
            broken = True
        if broken:
            if run:
                runs.append(run)
            run = []
        if state and (not stamp['padded']) and (min(np.subtract(row['box'][2:], row['box'][:2]))
                                                >= config['minimum_box_side_px']):
            if not run or t - timeline[run[-1]['frame_index']]['video_time_seconds'] >= config[
                    'sample_interval_seconds'] - 1e-08:
                run.append(row)
        previous = (t, identity, i)
    if run:
        runs.append(run)
    result = []
    for run in runs:
        start = 0
        while start < len(run):
            first = timeline[run[start]['frame_index']]['video_time_seconds']
            rows = [
                r for r in run[start:]
                if timeline[r['frame_index']]['video_time_seconds'] <= first +
                config['window_seconds'] + 1e-08
            ][:config['maximum_frames']]
            if len(rows) >= config['minimum_frames']:
                result.append({
                    'frame_indices': [r['frame_index'] for r in rows],
                    'boxes': [r['box'] for r in rows],
                    'times': [timeline[r['frame_index']]['video_time_seconds'] for r in rows]
                })
            next_start = start + 1
            while next_start < len(run) and timeline[run[next_start]['frame_index']][
                    'video_time_seconds'] < first + config['window_stride_seconds'] - 1e-08:
                next_start += 1
            start = next_start
    return result


def seed_mask(image, box, others):
    """Foreground interior; no promise that every surviving point is on the body."""
    (h, w) = image.shape[:2]
    box = np.asarray(box, float)
    low = np.maximum(0, np.floor(box[:2] - 4)).astype(int)
    high = np.minimum([w, h], np.ceil(box[2:] + 4)).astype(int)
    crop = image[low[1]:high[1], low[0]:high[0]]
    mask = np.zeros(crop.shape[:2], np.uint8)
    b = np.rint(box - np.tile(low, 2)).astype(int)
    (x1, y1) = np.maximum(0, b[:2])
    (x2, y2) = np.minimum([crop.shape[1], crop.shape[0]], b[2:])
    if x2 - x1 < 8 or y2 - y1 < 8:
        return np.zeros((h, w), np.uint8)
    mask[y1:y2, x1:x2] = cv2.GC_PR_FGD
    center = ((x1 + x2) // 2, (y1 + y2) // 2)
    axes = (max(1, (x2 - x1) // 5), max(1, (y2 - y1) // 5))
    cv2.ellipse(mask, center, axes, 0, 0, 360, cv2.GC_FGD, -1)
    cv2.setRNGSeed(0)
    try:
        cv2.grabCut(crop, mask, None, np.zeros((1, 65)), np.zeros((1, 65)), 2,
                    cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return np.zeros((h, w), np.uint8)
    foreground = ((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)).astype(np.uint8) * 255
    foreground = cv2.erode(foreground, np.ones((3, 3), np.uint8))
    result = np.zeros((h, w), np.uint8)
    result[low[1]:high[1], low[0]:high[0]] = foreground
    for other in others:
        if np.allclose(other, box):
            continue
        a = np.floor(np.array(other[:2]) - 2).astype(int)
        b = np.ceil(np.array(other[2:]) + 2).astype(int)
        cv2.rectangle(result, tuple(a), tuple(b), 0, -1)
    return result


def follow(previous, current, points, box, others, config):
    first = np.asarray(points, np.float32).reshape(-1, 1, 2)
    if not len(first):
        return (np.empty((0, 2)), np.empty(0, bool))
    kwargs = {
        'winSize': (21, 21),
        'maxLevel': 3,
        'criteria': (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30, 0.01)
    }
    (second, ok, error) = cv2.calcOpticalFlowPyrLK(previous, current, first, None, **kwargs)
    if second is None:
        return (np.zeros((len(first), 2)), np.zeros(len(first), bool))
    (back, back_ok, _) = cv2.calcOpticalFlowPyrLK(current, previous, second, None, **kwargs)
    if back is None:
        return (second[:, 0], np.zeros(len(first), bool))
    p = second[:, 0]
    b = np.asarray(box, float)
    valid = (ok[:, 0] > 0) & (back_ok[:, 0] > 0) & np.isfinite(p).all(axis=1)
    valid &= np.linalg.norm(back[:, 0] - first[:, 0],
                            axis=1) <= config['maximum_forward_backward_px']
    valid &= (error[:, 0] < 25) & np.all(p >= b[:2] + 1, axis=1) & np.all(p <= b[2:] - 1, axis=1)
    for other in others:
        if np.allclose(other, box):
            continue
        a = np.array(other[:2]) - 2
        c = np.array(other[2:]) + 2
        valid &= ~(np.all(p >= a, axis=1) & np.all(p <= c, axis=1))
    return (p, valid)


def collect(video, groups, vehicles, timeline, config, progress=None):
    by_frame = {}
    windows = {}
    others = {}
    for group in groups:
        for row in group['all_rows']:
            others.setdefault(row['frame_index'], []).append(row['box'])
    for group in groups:
        ident = group['track_id']
        vehicle = vehicles[ident]
        states = [s for s in vehicle['states'] if s]
        frozen = vehicle.get('image_motion_state', {}).get('state') == 'stationary' or (
            states and np.max(np.ptp([s['position_m'] for s in states], axis=0)) < 1e-06 and
            (np.ptp([s['heading_rad'] for s in states]) < 1e-06))
        windows[ident] = [] if frozen else plan_windows(group, vehicle, timeline, config)
        for (wi, window) in enumerate(windows[ident]):
            for (j, i) in enumerate(window['frame_indices']):
                by_frame.setdefault(i, []).append((ident, wi, j))
    if not by_frame:
        return windows
    capture = cv2.VideoCapture(str(video))
    active = {}
    try:
        for index in range(max(by_frame) + 1):
            (ok, image) = capture.read()
            if not ok:
                raise ValueError('Structure source video ended early')
            if index not in by_frame:
                continue
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            seeds = {}
            backgrounds = {}
            for (ident, wi, j) in by_frame[index]:
                window = windows[ident][wi]
                key = (ident, wi)
                box = window['boxes'][j]
                other = others.get(index, [])
                if j == 0:
                    if ident not in seeds:
                        mask = seed_mask(image, box, other)
                        points = cv2.goodFeaturesToTrack(gray,
                                                         maxCorners=config['maximum_points'],
                                                         qualityLevel=0.015,
                                                         minDistance=3,
                                                         mask=mask)
                        seeds[ident] = np.empty((0, 2), np.float32) if points is None else points[:,
                                                                                                  0]
                    points = seeds[ident]
                    n = len(points)
                    values = np.full((len(window['times']), n, 2), np.nan)
                    values[0] = points
                    warp = np.eye(3)
                    window['camera_warps'] = [warp.tolist()]
                    window['camera_tracking_valid'] = True
                    active[key] = (gray, points, np.arange(n), values, warp, index)
                else:
                    (previous, points, ids, values, warp, last_index) = active[key]
                    if last_index not in backgrounds:
                        backgrounds[last_index] = camera_motion(previous, gray,
                                                                others.get(last_index, []) + other)
                    background = backgrounds[last_index]
                    if background['status'] == 'usable':
                        transform = np.eye(3)
                        transform[:2] = background['transform']
                        warp = transform @ warp
                    else:
                        window['camera_tracking_valid'] = False
                    window['camera_warps'].append(warp.tolist())
                    (new, valid) = follow(previous, gray, points, box, other, config)
                    (points, ids) = (new[valid], ids[valid])
                    values[j, ids] = points
                    active[key] = (gray, points, ids, values, warp, index)
                if j == len(window['times']) - 1:
                    (_, _, _, values, _, _) = active.pop(key)
                    window['points_px'] = [[
                        None if not np.isfinite(p).all() else p.tolist() for p in frame
                    ] for frame in values]
            if progress and index % 60 == 0:
                progress(index)
    finally:
        capture.release()
    return windows
