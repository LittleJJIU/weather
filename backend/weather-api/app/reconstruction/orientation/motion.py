"""Weather video reconstruction: orientation.motion."""
import cv2
import numpy as np


def _track(previous, current, points):
    if points is None or len(points) < 4:
        return None
    first = np.asarray(points, np.float32).reshape(-1, 1, 2)
    (second, ok,
     _) = cv2.calcOpticalFlowPyrLK(previous,
                                   current,
                                   first,
                                   None,
                                   winSize=(25, 25),
                                   maxLevel=4,
                                   criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30,
                                             0.01))
    if second is None:
        return None
    (back, back_ok,
     _) = cv2.calcOpticalFlowPyrLK(current,
                                   previous,
                                   second,
                                   None,
                                   winSize=(25, 25),
                                   maxLevel=4,
                                   criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30,
                                             0.01))
    if back is None:
        return None
    valid = (ok[:, 0] > 0) & (back_ok[:, 0] > 0) & (np.linalg.norm(back[:, 0] - first[:, 0], axis=1)
                                                    < 1.5)
    valid &= np.isfinite(second[:, 0]).all(axis=1)
    return (first[:, 0][valid], second[:, 0][valid], float(np.mean(valid)))


def camera_motion(previous, current, excluded):
    """Estimate the shared background transform once per frame pair."""
    background = np.full(previous.shape, 255, np.uint8)
    for raw in excluded:
        raw = np.asarray(raw, float)
        low = np.floor(raw[:2] - 8).astype(int)
        high = np.ceil(raw[2:] + 8).astype(int)
        cv2.rectangle(background, tuple(low), tuple(high), 0, -1)
    bg_points = cv2.goodFeaturesToTrack(previous,
                                        maxCorners=200,
                                        qualityLevel=0.01,
                                        minDistance=8,
                                        mask=background)
    bg = _track(previous, current, bg_points)
    if bg is None or len(bg[0]) < 12:
        return {'status': 'camera_motion_unavailable'}
    (transform, inliers) = cv2.estimateAffinePartial2D(bg[0],
                                                       bg[1],
                                                       method=cv2.RANSAC,
                                                       ransacReprojThreshold=1.5,
                                                       maxIters=1000,
                                                       confidence=0.99)
    if transform is None or np.mean(inliers) < 0.6:
        return {'status': 'camera_motion_uncertain'}
    camera_scale = float(np.linalg.norm(transform[:, 0]))
    if not 0.95 < camera_scale < 1.05 or abs(float(np.arctan2(transform[1, 0],
                                                              transform[0, 0]))) > np.deg2rad(3):
        return {'status': 'camera_view_changed'}
    return {'status': 'usable', 'transform': transform}


def pair_motion(previous,
                current,
                box,
                feature,
                excluded,
                config,
                *,
                background_motion=None,
                current_box=None):
    """Short-interval flow can use body corners without requiring LSD lines."""
    box = np.asarray(box, float)
    mask = np.zeros(previous.shape, np.uint8)
    lines = np.asarray((feature or {}).get('lines', []), float).reshape(-1, 4)
    if feature is None:
        inset = (box[2:] - box[:2]) * [0.15, 0.12]
        low = np.ceil(box[:2] + inset).astype(int)
        high = np.floor(box[2:] - inset).astype(int)
        if np.any(high - low < 4):
            return {'status': 'insufficient_body_region'}
        cv2.rectangle(mask, tuple(low), tuple(high), 255, -1)
    elif len(lines) >= 3:
        hull = cv2.convexHull(lines.reshape(-1, 2).astype(np.float32)).astype(np.int32)
        cv2.fillConvexPoly(mask, hull, 255)
        mask = cv2.erode(mask, np.ones((3, 3), np.uint8))
    else:
        return {'status': 'insufficient_body_structure'}
    points = cv2.goodFeaturesToTrack(previous,
                                     maxCorners=100,
                                     qualityLevel=0.01,
                                     minDistance=3,
                                     mask=mask)
    if points is None or len(points) < config['minimum_flow_points']:
        return {'status': 'insufficient_body_points'}
    background_motion = camera_motion(previous, current,
                                      excluded) if background_motion is None else background_motion
    if background_motion['status'] != 'usable':
        return {'status': background_motion['status']}
    transform = background_motion['transform']
    tracked = _track(previous, current, points)
    if tracked is None or len(
            tracked[0]
    ) < config['minimum_flow_points'] or tracked[2] < config['minimum_flow_inlier_fraction']:
        return {'status': 'body_track_uncertain'}
    (first, second, fraction) = tracked
    if current_box is not None:
        target = np.asarray(current_box, float)
        inside = np.all(second >= target[:2], axis=1) & np.all(second <= target[2:], axis=1)
        if np.mean(inside) < config['minimum_flow_inlier_fraction'] or np.count_nonzero(
                inside) < config['minimum_flow_points']:
            return {'status': 'body_left_observed_box'}
        (first, second) = (first[inside], second[inside])
    predicted = np.column_stack([first, np.ones(len(first))]) @ transform.T
    residual = second - predicted
    diagonal = max(1.0, float(np.linalg.norm(box[2:] - box[:2])))
    median = np.median(residual, axis=0)
    return {
        'status': 'usable',
        'body_points': len(first),
        'track_fraction': fraction,
        'translation_px': median.tolist(),
        'body_motion_fraction': float(np.median(np.linalg.norm(residual, axis=1)) / diagonal),
        'diagonal_px': diagonal,
        'camera_translation_px': transform[:, 2].tolist()
    }


def classify(records, config):
    usable = [(i, r) for (i, r) in enumerate(records)
              if i and r.get('body_motion', {}).get('status') == 'usable']
    pair_count = max(0, len(records) - 1)
    if len(usable) < 3 or pair_count == 0:
        return {
            'state': 'uncertain',
            'reason': 'insufficient_tracked_body_pairs',
            'usable_pairs': len(usable),
            'total_pairs': pair_count
        }
    times = [r['row']['seconds'] for r in records]
    boxes = np.array([r['row']['box'] for r in records])
    diagonal = float(np.median(np.linalg.norm(boxes[:, 2:] - boxes[:, :2], axis=1)))
    centers = (boxes[:, :2] + boxes[:, 2:]) / 2
    box_span = float(
        np.linalg.norm(np.percentile(centers, 95, axis=0) - np.percentile(centers, 5, axis=0)) /
        diagonal)
    durations = np.array(
        [r['body_motion'].get('elapsed_seconds', times[i] - times[i - 1]) for (i, r) in usable])
    if np.any(durations <= 0) or not np.isfinite(durations).all():
        return {
            'state': 'uncertain',
            'reason': 'invalid_motion_timing',
            'usable_pairs': len(usable),
            'total_pairs': pair_count
        }
    motions = np.array([r['body_motion']['body_motion_fraction'] for (_, r) in usable]) / durations
    path = np.zeros(2)
    path_span = 0.0
    previous_index = None
    for (i, r) in usable:
        if previous_index is None or i != previous_index + 1:
            path = np.zeros(2)
        path += np.array(r['body_motion']['translation_px'])
        path_span = max(path_span, float(np.linalg.norm(path) / diagonal))
        previous_index = i
    coverage = min(1.0, float(np.sum(durations) / max(1e-09, times[-1] - times[0])))
    p90 = float(np.percentile(motions, 90))
    checks = {
        'enough_time': times[-1] - times[0] >= config['static_min_span_seconds'],
        'body_pair_coverage': coverage >= config['static_min_pair_coverage'],
        'small_body_motion': p90 <= config['static_max_body_motion_fraction'],
        'small_cumulative_motion': path_span <= config['static_max_path_fraction'],
        'no_large_box_relocation': box_span <= config['static_max_box_span_fraction']
    }
    state = 'stationary' if all(checks.values(
    )) else 'moving' if p90 > config['static_max_body_motion_fraction'] * 2 or path_span > config[
        'static_max_path_fraction'] * 2 or box_span > config[
            'static_max_box_span_fraction'] * 2 else 'uncertain'
    return {
        'state': state,
        'checks': checks,
        'usable_pairs': len(usable),
        'total_pairs': pair_count,
        'pair_coverage': len(usable) / pair_count,
        'time_coverage': coverage,
        'body_motion_fraction_per_second_p90': p90,
        'cumulative_motion_fraction': path_span,
        'box_center_span_fraction': box_span,
        'uses_3d_positions': False
    }
