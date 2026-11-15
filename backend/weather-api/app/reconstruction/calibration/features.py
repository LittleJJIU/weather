"""Weather video reconstruction: calibration.features."""
from collections import Counter
import cv2
import numpy as np


def usable_track_ids(tracks, config):
    selected = []
    for track in tracks:
        segments = {}
        for p in track['samples']:
            if not p['edge_clipped'] and p['confidence'] >= config['confidence']:
                segments.setdefault(p['segment'], []).append(p)
        for points in segments.values():
            if len(points) < config['min_track_observations'] or points[-1][
                    'video_time_seconds'] - points[0]['video_time_seconds'] < 1:
                continue
            displacement = np.linalg.norm(
                np.asarray(points[-1]['bottom_center_px']) - points[0]['bottom_center_px'])
            if displacement >= config['min_track_displacement_px']:
                selected.append(track['track_id'])
                break
    return selected


def _observations(row, selected, height, config):
    (lower, upper) = np.asarray(config['image_y_range']) * height
    return {
        p['track_id']: p
        for p in row['observations'] if p['track_id'] in selected and (not p['edge_clipped']) and
        (p['confidence'] >= config['confidence']) and (lower <= p['bottom_center_px'][1] <= upper)
    }


def background_image(video, indices, width, height):
    capture = cv2.VideoCapture(str(video))
    images = []
    try:
        for index in indices:
            capture.set(cv2.CAP_PROP_POS_FRAMES, int(index))
            (ok, image) = capture.read()
            if not ok or image.shape[:2] != (height, width):
                raise ValueError('Could not read background sample')
            images.append(image)
    finally:
        capture.release()
    return np.median(np.stack(images), axis=0).astype(np.uint8)


def _mask(observations, width, height):
    result = np.zeros((height, width), np.uint8)
    for record in observations.values():
        (x1, y1, x2, y2) = map(round, record['detector_bbox_xyxy'])
        result[max(0, y1 + 2):min(height, y2 - 1), max(0, x1 + 2):min(width, x2 - 1)] = 255
    return result


def _limit_by_group(segments, groups, limit=150):
    rng = np.random.default_rng(0)
    indices = []
    for group in sorted(set(groups)):
        available = np.flatnonzero(np.asarray(groups) == group)
        indices.extend(rng.choice(available, min(limit, len(available)), replace=False))
    indices = np.asarray(sorted(indices), dtype=int)
    return (np.asarray(segments,
                       dtype=float).reshape(-1,
                                            4)[indices], np.asarray(groups,
                                                                    dtype=int)[indices], indices)


def feature_sample_indices(rows):
    duration = rows[-1]['video_time_seconds'] - rows[0]['video_time_seconds']
    count = min(len(rows), max(60, int(np.ceil(duration / 0.2)) + 1))
    return sorted(set(np.linspace(0, len(rows) - 1, count).round().astype(int)))


def extract_features(video, rows, tracks, size, config):
    (width, height) = size
    ids = usable_track_ids(tracks, config)
    if len(ids) < 4:
        raise ValueError(
            'Too few sufficiently long, continuous vehicle tracks for road calibration')
    independent = [
        row for row in rows
        if row.get('processed_for_tracking', row['independent_observation'] is True)
    ]
    if len(independent) < 20:
        raise ValueError('Too few independent source observations')
    samples = [independent[i] for i in feature_sample_indices(independent)]
    background_indices = [
        samples[i]['frame_index'] for i in np.linspace(0,
                                                       len(samples) - 1, 15).round().astype(int)
    ]
    background = background_image(video, background_indices, width, height)
    bg_gray = cv2.cvtColor(background, cv2.COLOR_BGR2GRAY)
    detector = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD)
    capture = cv2.VideoCapture(str(video))
    (motion, motion_groups, edges, edge_groups) = ([], [], [], [])
    (motion_frames, edge_frames) = ([], [])
    camera_motion = []
    previous = None
    (reference, reference_points) = (None, None)
    support_points = []
    try:
        for row in samples:
            capture.set(cv2.CAP_PROP_POS_FRAMES, row['frame_index'])
            (ok, image) = capture.read()
            if not ok:
                raise ValueError('Could not read feature frame')
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            observations = _observations(row, ids, height, config)
            mask = _mask(observations, width, height)
            support_points.extend((p['bottom_center_px'] for p in observations.values()))
            if reference is None:
                reference = gray
                static_mask = 255 - cv2.dilate(mask, np.ones((31, 31), np.uint8))
                static_mask[round(height * 0.86):] = 0
                reference_points = cv2.goodFeaturesToTrack(gray, 250, 0.02, 12, mask=static_mask)
            elif reference_points is not None:
                (moved, status, error) = cv2.calcOpticalFlowPyrLK(reference, gray, reference_points,
                                                                  None)
                if moved is not None:
                    valid = (status.ravel() == 1) & (error.ravel() < 20)
                    if valid.sum() >= 20:
                        shift = np.median(moved[valid, 0] - reference_points[valid, 0], axis=0)
                        camera_motion.append(float(np.linalg.norm(shift)))
            if previous is not None:
                (old_row, old_gray, old_observations) = previous
                if row['video_time_seconds'] - old_row['video_time_seconds'] <= 0.3:
                    common = {
                        ident
                        for ident in set(old_observations) & set(observations)
                        if old_observations[ident]['segment'] == observations[ident]['segment']
                    }
                    (points, owners) = ([], [])
                    for ident in common:
                        local = _mask({ident: old_observations[ident]}, width, height)
                        found = cv2.goodFeaturesToTrack(old_gray, 16, 0.02, 5, mask=local)
                        if found is not None:
                            points.extend(found[:, 0])
                            owners.extend([ident] * len(found))
                    if points:
                        points = np.asarray(points, np.float32).reshape(-1, 1, 2)
                        (moved, status, error) = cv2.calcOpticalFlowPyrLK(old_gray,
                                                                          gray,
                                                                          points,
                                                                          None,
                                                                          winSize=(21, 21),
                                                                          maxLevel=3)
                        (back, reverse_status, _) = cv2.calcOpticalFlowPyrLK(gray,
                                                                             old_gray,
                                                                             moved,
                                                                             None,
                                                                             winSize=(21, 21),
                                                                             maxLevel=3)
                        valid = (status.ravel() == 1) & (reverse_status.ravel()
                                                         == 1) & (error.ravel() < 20)
                        valid &= np.linalg.norm(back[:, 0] - points[:, 0], axis=1) < 1.0
                        valid &= np.linalg.norm(moved[:, 0] - points[:, 0],
                                                axis=1) >= config['min_klt_displacement_px']
                        for index in np.flatnonzero(valid):
                            ident = owners[index]
                            (x, y) = moved[index, 0]
                            (x1, y1, x2, y2) = observations[ident]['detector_bbox_xyxy']
                            if x1 - 3 <= x <= x2 + 3 and y1 - 3 <= y <= y2 + 3:
                                motion.append([*points[index, 0], x, y])
                                motion_groups.append(ident)
                                motion_frames.append([old_row['frame_index'], row['frame_index']])
            foreground = cv2.absdiff(gray, bg_gray) > config['foreground_difference']
            for (ident, record) in observations.items():
                (x1, y1, x2, y2) = map(round, record['detector_bbox_xyxy'])
                if x2 - x1 < 25 or y2 - y1 < 20:
                    continue
                detected = detector.detect(gray[y1:y2, x1:x2])[0]
                if detected is None:
                    continue
                for line in detected[:, 0]:
                    (a, b) = (line[:2] + [x1, y1], line[2:] + [x1, y1])
                    delta = b - a
                    length = np.linalg.norm(delta)
                    if length < 8 or abs(delta[1]) / length > 0.707:
                        continue
                    probes = np.round(a[None] +
                                      np.linspace(0.15, 0.85, 5)[:, None] * delta).astype(int)
                    if np.mean(foreground[probes[:, 1], probes[:, 0]]) < 0.6:
                        continue
                    edges.append([*a, *b])
                    edge_groups.append(ident)
                    edge_frames.append(row['frame_index'])
            previous = (row, gray, observations)
    finally:
        capture.release()
    (motion, motion_groups, motion_indices) = _limit_by_group(motion, motion_groups)
    (edges, edge_groups, edge_indices) = _limit_by_group(edges, edge_groups)
    if len(motion) < 20 or len(edges) < 10:
        raise ValueError('Insufficient KLT motion or vehicle-edge observations')
    return {
        'motion_segments': motion,
        'motion_groups': motion_groups,
        'edge_segments': edges,
        'edge_groups': edge_groups,
        'motion_frames': np.asarray(motion_frames)[motion_indices],
        'edge_frames': np.asarray(edge_frames)[edge_indices],
        'support_points': np.asarray(support_points),
        'background': background,
        'statistics': {
            'eligible_track_ids': ids,
            'sampled_frames': len(samples),
            'motion_segments': len(motion),
            'vehicle_edge_segments': len(edges),
            'motion_groups': dict(Counter(map(int, motion_groups))),
            'edge_groups': dict(Counter(map(int, edge_groups))),
            'max_median_background_drift_px': max(camera_motion) if camera_motion else None
        }
    }
