"""Weather video reconstruction: orientation.robust evidence."""
from collections import OrderedDict
import cv2
import numpy as np
from app.reconstruction.orientation.features import extract
from app.reconstruction.orientation.motion import camera_motion
from app.reconstruction.calibration.geometry import project_points


class Frames:

    def __init__(self, video):
        self.cap = cv2.VideoCapture(str(video))
        self.cache = OrderedDict()

    def get(self, index):
        if index not in self.cache:
            self.cap.set(cv2.CAP_PROP_POS_FRAMES, int(index))
            (ok, image) = self.cap.read()
            if not ok:
                raise ValueError('Source frame unavailable')
            self.cache[index] = (image, cv2.cvtColor(image, cv2.COLOR_BGR2GRAY))
        value = self.cache.pop(index)
        self.cache[index] = value
        while len(self.cache) > 12:
            self.cache.popitem(last=False)
        return value

    def close(self):
        self.cap.release()


def flow(first, second, points):
    points = np.asarray(points, np.float32).reshape(-1, 1, 2)
    if not len(points):
        return (np.empty((0, 2)), np.empty(0, bool))
    (moved, ok,
     _) = cv2.calcOpticalFlowPyrLK(first,
                                   second,
                                   points,
                                   None,
                                   winSize=(21, 21),
                                   maxLevel=3,
                                   criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30,
                                             0.01))
    if moved is None:
        return (points[:, 0].copy(), np.zeros(len(points), bool))
    (back, valid,
     _) = cv2.calcOpticalFlowPyrLK(second,
                                   first,
                                   moved,
                                   None,
                                   winSize=(21, 21),
                                   maxLevel=3,
                                   criteria=(cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 30,
                                             0.01))
    good = (ok[:, 0] > 0) & np.isfinite(moved[:, 0]).all(axis=1)
    if back is None:
        return (moved[:, 0], np.zeros(len(points), bool))
    good &= (valid[:, 0] > 0) & (np.linalg.norm(back[:, 0] - points[:, 0], axis=1) < 1.5)
    return (moved[:, 0], good)


def screen_variable_lines(lines, screen_fixed):
    """Remove lines on persistent screen edges before any optical-flow voting."""
    lines = np.asarray(lines, float).reshape(-1, 4)
    if screen_fixed is None:
        return lines.tolist()
    kept = []
    for line in lines:
        points = line[:2] + np.linspace(0.1, 0.9, 7)[:, None] * (line[2:] - line[:2])
        points = np.clip(
            np.rint(points).astype(int), [0, 0],
            [screen_fixed.shape[1] - 1, screen_fixed.shape[0] - 1])
        if np.mean(screen_fixed[points[:, 1], points[:, 0]] != 0) < 0.35:
            kept.append(line.tolist())
    return kept


def co_motion(gray, other, box, other_box, lines, camera, dt, background, screen_fixed=None):
    box = np.asarray(box, float)
    other_box = np.asarray(other_box, float)
    mask = np.zeros(gray.shape, np.uint8)
    inset = (box[2:] - box[:2]) * [0.12, 0.1]
    low = np.ceil(box[:2] + inset).astype(int)
    high = np.floor(box[2:] - inset).astype(int)
    cv2.rectangle(mask, tuple(low), tuple(high), 255, -1)
    if screen_fixed is not None:
        mask[screen_fixed != 0] = 0
    points = cv2.goodFeaturesToTrack(gray,
                                     maxCorners=120,
                                     qualityLevel=0.012,
                                     minDistance=3,
                                     mask=mask)
    if points is None or len(points) < 5:
        return {'status': 'insufficient_points', 'lines': []}
    points = points[:, 0]
    (moved, good) = flow(gray, other, points)
    good &= np.all(moved >= other_box[:2] - 3, axis=1) & np.all(moved <= other_box[2:] + 3, axis=1)
    transform = background.get('transform', np.array([[1.0, 0, 0], [0, 1.0, 0]]))
    inverse = cv2.invertAffineTransform(transform)
    stabilized = np.c_[moved, np.ones(len(moved))] @ inverse.T
    delta = stabilized - points
    good &= np.linalg.norm(delta, axis=1) >= 1.2
    if np.count_nonzero(good) < 5:
        return {'status': 'no_supported_body_motion', 'lines': []}
    (first, ok1) = project_points(points, camera['image_to_road_relative'])
    (last, ok2) = project_points(stabilized, camera['image_to_road_relative'])
    displacement = (last - first) / dt
    norm = np.linalg.norm(displacement, axis=1)
    good &= ok1 & ok2 & (norm > 1e-05)
    if np.count_nonzero(good) < 5:
        return {'status': 'singular_motion_projection', 'lines': []}
    unit = displacement / np.maximum(norm[:, None], 1e-09)
    center = np.median(unit[good], axis=0)
    center /= max(np.linalg.norm(center), 1e-09)
    agreement = np.arccos(np.clip(unit @ center, -1, 1))
    inliers = good & (agreement < np.radians(25))
    if np.count_nonzero(inliers) < 5:
        return {'status': 'incoherent_body_motion', 'lines': []}
    direction = np.mean(unit[inliers], axis=0)
    axis = float(np.arctan2(direction[1], direction[0]))
    fraction = float(np.count_nonzero(inliers) / max(1, np.count_nonzero(good)))
    span = np.ptp(points[inliers], axis=0) / np.maximum(box[2:] - box[:2], 1)
    quality = float(
        min(1,
            np.count_nonzero(inliers) / 12) * fraction * min(1,
                                                             float(span.max()) / 0.35))
    pixel_motion = np.median(delta[inliers], axis=0)
    lines = np.asarray(screen_variable_lines(lines, screen_fixed), float).reshape(-1, 4)
    retained = []
    ratios = []
    if len(lines):
        samples = lines[:, :2, None] + (lines[:, 2:] - lines[:, :2])[:, :, None] * np.linspace(
            0.15, 0.85, 5)[None, None, :]
        samples = samples.transpose(0, 2, 1).reshape(-1, 2)
        (target, visible) = flow(gray, other, samples)
        target = np.c_[target, np.ones(len(target))] @ inverse.T
        shifts = target - samples
        length = np.linalg.norm(shifts, axis=1)
        cosine = shifts @ pixel_motion / (np.maximum(length, 1e-09) *
                                          max(np.linalg.norm(pixel_motion), 1e-09))
        visible &= (length >= 1.2) & (cosine > np.cos(np.radians(30)))
        visible &= length < max(4.0, np.linalg.norm(pixel_motion) * 3)
        ratios = visible.reshape(-1, 5).mean(axis=1)
        retained = lines[ratios >= 0.6].tolist()
    return {
        'status': 'usable',
        'axis_rad': axis,
        'quality': quality,
        'body_points': int(np.count_nonzero(inliers)),
        'direction_spread_degrees': float(np.degrees(np.median(agreement[inliers]))),
        'pixel_displacement': pixel_motion.tolist(),
        'lines': retained,
        'line_ratios': np.asarray(ratios).tolist(),
        'background_compensated': background.get('status') == 'usable'
    }


def collect(video, vehicles, tracks, timeline, camera, orientation_config, interval=0.15):
    by_track = {str(t['track_id']): t for t in tracks}
    all_boxes = {}
    for track in tracks:
        for row in track['samples']:
            all_boxes.setdefault(row['frame_index'],
                                 []).append(row.get('detector_bbox_xyxy', row['tracker_bbox_xyxy']))
    frames = Frames(video)
    backgrounds = {}
    output = {}
    try:
        minimum = maximum = None
        for i in np.unique(
                np.linspace(0,
                            len(timeline) - 1, min(16, len(timeline))).round().astype(int)):
            (_, gray) = frames.get(int(i))
            minimum = gray.copy() if minimum is None else np.minimum(minimum, gray)
            maximum = gray.copy() if maximum is None else np.maximum(maximum, gray)
        mid = ((minimum.astype(float) + maximum) / 2).astype(np.uint8)
        gradient = np.abs(cv2.Sobel(mid, cv2.CV_32F, 1, 0)) + np.abs(
            cv2.Sobel(mid, cv2.CV_32F, 0, 1))
        fixed = (maximum.astype(int) - minimum < 18) & (gradient > 80)
        fixed = cv2.dilate(fixed.astype(np.uint8),
                           cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11)))
        for vehicle in vehicles:
            ident = str(vehicle['track_id'])
            samples = {}
            for source_id in vehicle.get('source_track_ids', [ident]):
                for row in by_track[str(source_id)]['samples']:
                    i = row['frame_index']
                    if vehicle['states'][i] is not None and (not timeline[i]['repeated']) and (
                            not timeline[i]['padded']):
                        samples[i] = row
            indices = sorted(samples)
            records = []
            previous = -1000000.0
            times = np.array([timeline[i]['video_time_seconds'] for i in indices])
            for (i, time) in zip(indices, times):
                if time - previous < interval - 1e-07:
                    continue
                previous = time
                (image, gray) = frames.get(i)
                row = samples[i]
                box = row.get('detector_bbox_xyxy', row['tracker_bbox_xyxy'])
                feature = extract(image, box, orientation_config)
                raw_line_count = len(feature.get('lines', []))
                kept = screen_variable_lines(feature.get('lines', []), fixed)
                feature['lines'] = kept
                pairs = []
                for sign in (-1, 1):
                    eligible = np.flatnonzero((times - time) * sign > 0.075)
                    if not len(eligible):
                        continue
                    j = indices[int(eligible[np.argmin(
                        np.abs(times[eligible] - (time + sign * interval)))])]
                    dt = timeline[j]['video_time_seconds'] - time
                    if abs(dt) > 0.35:
                        continue
                    (_, other) = frames.get(j)
                    key = (i, j)
                    if key not in backgrounds:
                        cv2.setRNGSeed(0)
                        backgrounds[key] = camera_motion(
                            gray, other,
                            all_boxes.get(i, []) + all_boxes.get(j, []))
                    obox = samples[j].get('detector_bbox_xyxy', samples[j]['tracker_bbox_xyxy'])
                    pairs.append(
                        co_motion(gray, other, box, obox, feature.get('lines', []), camera, dt,
                                  backgrounds[key], fixed))
                usable = [r for r in pairs if r['status'] == 'usable']
                clean = []
                axis = None
                quality = 0.0
                if usable:
                    directions = np.array([[np.cos(r['axis_rad']),
                                            np.sin(r['axis_rad'])] for r in usable])
                    direction = np.average(directions,
                                           axis=0,
                                           weights=[max(0.01, r['quality']) for r in usable])
                    axis = float(np.arctan2(direction[1], direction[0]))
                    quality = float(
                        np.mean([r['quality'] for r in usable]) * np.linalg.norm(direction))
                    ratios = [
                        r['line_ratios'] for r in usable
                        if len(r['line_ratios']) == len(feature.get('lines', []))
                    ]
                    if ratios:
                        raw = np.asarray(feature['lines'])
                        keep = np.mean(ratios, axis=0) >= 0.6
                        clean = raw[keep].tolist()
                b = np.asarray(box)
                size = b[2:] - b[:2]
                edge = np.array([b[0], b[1], image.shape[1] - b[2], image.shape[0] - b[3]])
                censored = (edge < np.tile(size * 0.15, 2)).tolist()
                records.append({
                    'frame_index':
                    i,
                    'seconds':
                    float(time),
                    'box':
                    box,
                    'lines':
                    clean,
                    'raw_line_count':
                    raw_line_count,
                    'screen_fixed_line_count':
                    raw_line_count - len(kept),
                    'axis_rad':
                    axis,
                    'motion_quality':
                    quality,
                    'censored_sides':
                    censored,
                    'pairs': [{
                        k: v
                        for (k, v) in r.items() if k not in ('lines', 'line_ratios')
                    } for r in pairs]
                })
            output[ident] = records
            print(
                f"  co-moving evidence #{ident}: {len(records)} samples, {sum((r['axis_rad'] is not None for r in records))} motion estimates",
                flush=True)
    finally:
        frames.close()
    return output
