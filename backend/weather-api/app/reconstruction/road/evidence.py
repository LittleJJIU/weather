"""Weather video reconstruction: road.evidence."""
import cv2
import numpy as np
from app.reconstruction.replay.trajectory import project_box
from app.reconstruction.scale.geometry import camera_projection
from app.reconstruction.road.geometry import world


def paint_candidates(image):
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    size = max(9, round(min(image.shape[:2]) * 0.025) | 1)
    contrast = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT,
                                cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (size, size)))
    (h, s, v) = cv2.split(hsv)
    white = (s < 90) & (v > 135) & (contrast > 13)
    yellow = (h >= 12) & (h <= 38) & (s > 65) & (v > 110) & (contrast > 9)
    return {'white': white, 'yellow': yellow}


def visible_ground(shape, support, scenario, index, camera, scale, exclusions):
    mask = np.zeros(shape[:2], np.uint8)
    cv2.fillPoly(mask, [np.rint(support).astype(np.int32)], 1)
    projection = camera_projection(camera)
    for track in scenario['tracks'].values():
        s = track['state']
        if not s['valid'][index]:
            continue
        corners = project_box(
            s['position'][index, :2] / scale,
            np.array([s[k][index] for k in ('width', 'length', 'height')]) / scale,
            s['heading'][index], projection)
        if not np.isfinite(corners).all():
            continue
        (low, high) = (corners.min(axis=0), corners.max(axis=0))
        padding = np.maximum(6, (high - low) * 0.15)
        low = np.clip(np.floor(low - padding), [0, 0], [shape[1], shape[0]]).astype(int)
        high = np.clip(np.ceil(high + padding), [0, 0], [shape[1], shape[0]]).astype(int)
        mask[low[1]:high[1], low[0]:high[0]] = 0
    for rect in exclusions:
        (x1, y1, x2, y2) = np.rint(rect).astype(int)
        mask[max(0, y1):max(0, y2), max(0, x1):max(0, x2)] = 0
    return mask.astype(bool)


def temporal_masks(frames, visibility, config):
    """An occluded pixel casts no vote; a transient bright car is not paint."""
    seen = np.sum(visibility, axis=0, dtype=np.uint16)
    counts = {color: np.zeros(seen.shape, np.uint16) for color in ('white', 'yellow')}
    for (frame, valid) in zip(frames, visibility):
        for (color, mask) in paint_candidates(frame).items():
            counts[color] += mask & valid
    masks = {
        color: ((seen >= config['minimum_observations']) &
                (hits >= seen * config['minimum_agreement'])).astype(np.uint8) * 255
        for (color, hits) in counts.items()
    }
    return (masks, seen, counts)


def motion_samples(scenario):
    (positions, headings) = ([], [])
    for track in scenario['tracks'].values():
        s = track['state']
        indices = np.flatnonzero(s['valid'] & (np.linalg.norm(s['velocity'], axis=1) > 0.6))[::10]
        positions.extend(s['position'][indices, :2])
        headings.extend(np.arctan2(s['velocity'][indices, 1], s['velocity'][indices, 0]))
    return (np.asarray(positions).reshape(-1, 2), np.asarray(headings))


def select_markings(masks, transform, grid, traffic, scenario, config):
    (width, height) = grid['size_px']
    radius = min(100, max(1, round(config['marking_near_traffic_m'] / grid['resolution_m'])))
    near = cv2.dilate(
        traffic, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1)))
    (positions, headings) = motion_samples(scenario)
    (accepted, diagnostics) = ([], {'components': 0, 'rejected': {}, 'accepted': 0})

    def reject(reason):
        diagnostics['rejected'][reason] = diagnostics['rejected'].get(reason, 0) + 1

    for (color, source) in masks.items():
        warped = cv2.warpPerspective(source, transform, (width, height), flags=cv2.INTER_NEAREST)
        warped[near == 0] = 0
        (count, labels, stats, _) = cv2.connectedComponentsWithStats(warped)
        for ident in range(1, count):
            diagnostics['components'] += 1
            (x, y, w, h, area) = stats[ident]
            if area < 3:
                reject('tiny')
                continue
            local = (labels[y:y + h, x:x + w] == ident).astype(np.uint8) * 255
            contour = max(cv2.findContours(local, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0],
                          key=cv2.contourArea)
            p = contour[:, 0].astype(float) + [x, y]
            metric = world(p, grid).astype(np.float32)
            rect = cv2.minAreaRect(metric)
            box = cv2.boxPoints(rect)
            edges = np.roll(box, -1, axis=0) - box
            lengths = np.linalg.norm(edges, axis=1)
            length = float(lengths.max() + grid['resolution_m'])
            breadth = float(lengths.min() + grid['resolution_m'])
            if not config['minimum_marking_length_m'] <= length <= config[
                    'maximum_marking_length_m']:
                reject('length')
                continue
            if breadth > config['maximum_marking_width_m'] or length / breadth < config[
                    'minimum_marking_aspect']:
                reject('width_or_shape')
                continue
            direction = edges[int(np.argmax(lengths))]
            angle = np.arctan2(direction[1], direction[0])
            center = np.mean(box, axis=0)
            if not len(positions):
                reject('no_motion_reference')
                continue
            distances = np.linalg.norm(positions - center, axis=1)
            nearest = np.argsort(distances)[:32]
            if distances[nearest[0]] > config['marking_near_traffic_m'] + 3:
                reject('far_from_traffic')
                continue
            delta = np.abs(np.sin(2 * (headings[nearest] - angle)))
            axis_error = 0.5 * np.degrees(np.arcsin(np.clip(np.median(delta), 0, 1)))
            if axis_error > config['maximum_axis_error_degrees']:
                reject('axis')
                continue
            accepted.append({
                'color':
                color,
                'kind':
                'observed_paint_fragment',
                'contour_world_m':
                metric.tolist(),
                'length_m':
                length,
                'width_m':
                breadth,
                'polygon_world_m':
                cv2.boxPoints((rect[0], (rect[1][0] + grid['resolution_m'],
                                         rect[1][1] + grid['resolution_m']), rect[2])).tolist(),
                'center_m':
                center.tolist(),
                'axis_rad':
                float(angle),
                'axis_error_degrees':
                float(axis_error),
                'raster_bounds': [int(x), int(y), int(w), int(h)],
                'local_mask':
                local
            })
    retained = []
    for item in accepted:
        axis = np.array([np.cos(item['axis_rad']), np.sin(item['axis_rad'])])
        peers = 0
        for other in accepted:
            if other is item or other['color'] != item['color']:
                continue
            delta = np.asarray(other['center_m']) - item['center_m']
            if np.linalg.norm(delta) <= config['series_distance_m'] and abs(np.cross(
                    axis, delta)) <= max(0.45, (item['width_m'] + other['width_m']) / 2) and (abs(
                        np.sin(other['axis_rad'] - item['axis_rad'])) < np.sin(np.radians(12))):
                peers += 1
        item['collinear_series_support'] = peers + 1
        if item['length_m'] >= 3 or peers + 1 >= config['minimum_series_support']:
            retained.append(item)
        else:
            reject('isolated_short_fragment')
    accepted = retained
    accepted.sort(key=lambda a: (-a['length_m'], a['color'], a['raster_bounds']))
    if len(accepted) > config['maximum_markings']:
        diagnostics['rejected']['resource_limit'] = len(accepted) - config['maximum_markings']
    accepted = accepted[:config['maximum_markings']]
    diagnostics['accepted'] = len(accepted)
    return (accepted, diagnostics)
