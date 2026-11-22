"""Weather video reconstruction: calibration.render."""
import math
import cv2
import numpy as np
from app.reconstruction.calibration.geometry import project_points


def _text(image, value, point, color=(240, 240, 240), scale=0.5):
    cv2.putText(image, value, point, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 3, cv2.LINE_AA)
    cv2.putText(image, value, point, cv2.FONT_HERSHEY_SIMPLEX, scale, color, 1, cv2.LINE_AA)


def add_footer(image, lines):
    result = cv2.copyMakeBorder(image,
                                0,
                                26 * len(lines) + 10,
                                0,
                                0,
                                cv2.BORDER_CONSTANT,
                                value=(25, 33, 45))
    for (index, line) in enumerate(lines):
        _text(result, line, (8, image.shape[0] + 23 + index * 26), scale=0.46)
    return result


def _nice_step(span):
    raw = span / 10
    exponent = 10**math.floor(math.log10(max(raw, 1e-09)))
    return min([1, 2, 5, 10], key=lambda n: abs(n * exponent - raw)) * exponent


def display_geometry(background, calibration):
    camera = calibration['camera']
    polygon = np.asarray(calibration['support_polygon_image_px'])
    (ground, valid) = project_points(polygon, camera['image_to_road_relative'])
    if not valid.all():
        raise ValueError('Invalid support polygon projection')
    (low, high) = (np.min(ground, axis=0), np.max(ground, axis=0))
    span = high - low
    if min(span) < 1e-06:
        raise ValueError('Degenerate road support extent')
    height = background.shape[0]
    (width, margin) = (round(height * 8 / 9), max(15, round(height * 0.049)))
    scale = min((width - 2 * margin) / span[0], (height - 2 * margin) / span[1])
    left = (width - span[0] * scale) / 2
    top = (height - span[1] * scale) / 2
    road_to_canvas = np.array([[scale, 0, left - scale * low[0]],
                               [0, -scale, top + scale * high[1]], [0, 0, 1.0]])
    image_to_canvas = road_to_canvas @ camera['image_to_road_relative']
    support_mask = np.zeros(background.shape[:2], np.uint8)
    cv2.fillPoly(support_mask, [np.round(polygon).astype(np.int32)], 255)
    bird = cv2.warpPerspective(background, image_to_canvas, (width, height))
    bird_mask = cv2.warpPerspective(support_mask,
                                    image_to_canvas, (width, height),
                                    flags=cv2.INTER_NEAREST)
    bird[bird_mask == 0] = (25, 33, 45)
    grid = np.zeros_like(background)
    step = _nice_step(float(max(span)))
    for axis in [0, 1]:
        for value in np.arange(math.floor(low[axis] / step) * step, high[axis] + step / 2, step):
            endpoints = np.array([[low[0], low[1]], [high[0], high[1]]])
            endpoints[:, axis] = value
            (pixel, ok) = project_points(endpoints, camera['road_relative_to_image'])
            (canvas, _) = project_points(endpoints, road_to_canvas)
            if ok.all() and np.max(np.abs(pixel)) < 1000000.0:
                cv2.line(grid, tuple(np.round(pixel[0]).astype(int)),
                         tuple(np.round(pixel[1]).astype(int)), (230, 205, 40), 1, cv2.LINE_AA)
            cv2.line(bird, tuple(np.round(canvas[0]).astype(int)),
                     tuple(np.round(canvas[1]).astype(int)), (100, 105, 95), 1, cv2.LINE_AA)
    grid[support_mask == 0] = 0
    cv2.polylines(grid, [np.round(polygon).astype(np.int32)], True, (70, 210, 250), 2)
    _text(bird, 'RELATIVE ROAD PLANE', (12, 22), scale=0.55)
    _text(bird, f'Square step {step:g} arbitrary units; NOT meters', (12, height - 14), scale=0.43)
    return {
        'grid': grid,
        'bird': bird,
        'image_to_canvas': image_to_canvas,
        'canvas_size': [width, height],
        'road_bounds': [low.tolist(), high.tolist()],
        'grid_step_relative': step,
        'support_mask': support_mask
    }


def source_grid(image, display):
    result = image.copy()
    active = np.max(display['grid'], axis=2) > 0
    result[active] = np.round(image[active] * 0.25 + display['grid'][active] * 0.75).astype(
        np.uint8)
    return result


def vanishing_points_view(background, features, calibration):
    result = background.copy()
    rng = np.random.default_rng(0)
    for (prefix, color) in [('motion', (70, 230, 90)), ('edge', (40, 165, 245))]:
        segments = features[prefix + '_segments']
        mask = np.asarray(calibration['vp1' if prefix == 'motion' else 'vp2']['inliers'])
        if prefix == 'edge':
            segments = segments[calibration['edge_selection_mask']]
        candidates = np.flatnonzero(mask)
        for index in rng.choice(candidates, min(60, len(candidates)), replace=False):
            line = segments[index]
            cv2.line(result, tuple(np.round(line[:2]).astype(int)),
                     tuple(np.round(line[2:]).astype(int)), color, 2, cv2.LINE_AA)
    (one, two) = (calibration['vp1']['point'], calibration['vp2']['point'])
    for (point, color) in [(one, (70, 230, 90)), (two, (40, 165, 245))]:
        for center in features['support_points'][::max(1, len(features['support_points']) // 8)]:
            cv2.line(result, tuple(np.round(center).astype(int)),
                     tuple(np.round(point[:2]).astype(int)), color, 1, cv2.LINE_AA)
    return add_footer(result, [
        f'VP1 ({one[0]:.1f}, {one[1]:.1f}) | VP2 ({two[0]:.1f}, {two[1]:.1f}); off-image VPs are normal',
        'Green: selected vehicle motion | orange: transverse vehicle-edge candidates',
        'Accumulated observations from multiple frames; camera assumptions still require review'
    ])


def markings_view(background, candidates):
    image = background.copy()
    for candidate in candidates[:12]:
        line = np.round(candidate['image_segment_px']).astype(int)
        cv2.line(image, tuple(line[:2]), tuple(line[2:]), (70, 90, 255), 2, cv2.LINE_AA)
        _text(image, candidate['id'], tuple(line[:2] + [3, -3]), (70, 90, 255), 0.45)
    return add_footer(image, [
        'M: bright segments aligned with VP1; candidates only, NOT confirmed lane boundaries',
        'No lane count, legal direction or lane width in meters is inferred automatically'
    ])


def _track_color(ident):
    palette = [(240, 200, 40), (80, 230, 100), (210, 130, 240), (240, 160, 90), (120, 210, 240)]
    return palette[(ident - 1) % len(palette)]


def trajectory_view(display, tracks):
    result = display['bird'].copy()
    for track in tracks:
        segment = []
        last_segment = None
        first = None
        for record in track['samples']:
            point = record['road_canvas_px']
            if point is None or (last_segment is not None and last_segment != record['segment']):
                if len(segment) > 1:
                    cv2.polylines(result, [np.asarray(segment, np.int32)], False,
                                  _track_color(track['track_id']), 1, cv2.LINE_AA)
                segment = []
            if point is not None:
                segment.append(point)
                first = first or point
            last_segment = record['segment']
        if len(segment) > 1:
            cv2.polylines(result, [np.asarray(segment, np.int32)], False,
                          _track_color(track['track_id']), 1, cv2.LINE_AA)
        if first:
            _text(result, f"#{track['track_id']}", tuple(np.round(first).astype(int)),
                  _track_color(track['track_id']), 0.4)
    return result


def movie_frame(image, display, observations, frame_index, timestamp, repeated):
    left = source_grid(image, display)
    right = display['bird'].copy()
    for item in observations:
        (points, valid) = project_points([item['bottom_center_px']], display['image_to_canvas'])
        if not valid[0] or not item['inside_calibration_support']:
            continue
        cv2.circle(right, tuple(np.round(points[0]).astype(int)), 4, _track_color(item['track_id']),
                   -1)
        _text(right, f"#{item['track_id']}", tuple(np.round(points[0] + [5, -5]).astype(int)),
              _track_color(item['track_id']), 0.4)
        cv2.circle(left, tuple(np.round(item['bottom_center_px']).astype(int)), 3,
                   _track_color(item['track_id']), -1)
    combined = np.hstack([left, right])
    return add_footer(combined, [
        f"frame {frame_index:04d} | video {timestamp:.3f}s | {('REPEATED / HOLD' if repeated else 'observation')}",
        'Road coordinates are relative; NO metric scale or real-speed validation. Outside support is not extrapolated.'
    ])
