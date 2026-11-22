"""Weather video reconstruction: road.geometry."""
import cv2
import numpy as np


def make_grid(scenario, config):
    points = np.concatenate(
        [t['state']['position'][t['state']['valid'], :2] for t in scenario['tracks'].values()])
    margin = max((float(np.max(t['state']['length'])) for t in scenario['tracks'].values())) / 2 + 5
    (low, high) = (points.min(axis=0) - margin, points.max(axis=0) + margin)
    resolution = max(config['grid_resolution_m'],
                     float(np.max(high - low)) / (config['max_grid_side'] - 1))
    size = np.maximum(2, np.ceil((high - low) / resolution).astype(int) + 1)
    high = low + (size - 1) * resolution
    matrix = np.array([[1 / resolution, 0, -low[0] / resolution],
                       [0, -1 / resolution, high[1] / resolution], [0, 0, 1.0]])
    return {
        'bounds_m': [low.tolist(), high.tolist()],
        'resolution_m': resolution,
        'size_px': size.tolist(),
        'world_to_grid': matrix.tolist()
    }


def pixels(points, grid):
    p = np.asarray(points, float)
    (low, high) = np.asarray(grid['bounds_m'])
    return np.column_stack(
        ((p[:, 0] - low[0]) / grid['resolution_m'], (high[1] - p[:, 1]) / grid['resolution_m']))


def world(points, grid):
    p = np.asarray(points, float)
    (low, high) = np.asarray(grid['bounds_m'])
    return np.column_stack(
        (low[0] + p[:, 0] * grid['resolution_m'], high[1] - p[:, 1] * grid['resolution_m']))


def coverage(scenario, grid, config):
    """Observed swept footprints, not inferred curbs, lane counts or legal directions."""
    (width, height) = grid['size_px']
    mask = np.zeros((height, width), np.uint8)
    margin = config['surface_margin_m']
    for track in scenario['tracks'].values():
        s = track['state']
        for index in np.flatnonzero(s['valid']):
            theta = s['heading'][index]
            along = np.array([np.cos(theta), np.sin(theta)]) * (s['length'][index] / 2 + margin)
            across = np.array([-np.sin(theta), np.cos(theta)]) * (s['width'][index] / 2 + margin)
            center = s['position'][index, :2]
            polygon = [
                center + along + across, center + along - across, center - along - across,
                center - along + across
            ]
            cv2.fillConvexPoly(mask, np.rint(pixels(polygon, grid)).astype(np.int32), 255)
    radius = min(30, round(config['surface_closing_m'] / grid['resolution_m']))
    if radius:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (radius * 2 + 1, radius * 2 + 1))
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
    return mask


def rectangles(mask, grid, offset=(0, 0)):
    """Lossless run rectangles; holes remain holes, unlike a convex hull."""
    (active, result) = ({}, [])

    def finish(span, start, stop):
        (x1, x2) = span
        (dx, dy) = offset
        (a, b) = world([[x1 + dx - 0.5, stop + dy - 0.5], [x2 + dx - 0.5, start + dy - 0.5]], grid)
        result.append([float(a[0]), float(a[1]), float(b[0]), float(b[1])])

    for (y, row) in enumerate(mask != 0):
        changes = np.diff(np.r_[False, row, False].astype(np.int8))
        spans = set(zip(np.flatnonzero(changes == 1), np.flatnonzero(changes == -1)))
        for span in list(active):
            if span not in spans:
                finish(span, active.pop(span), y)
        for span in spans:
            active.setdefault(span, y)
    for (span, start) in active.items():
        finish(span, start, len(mask))
    return result
