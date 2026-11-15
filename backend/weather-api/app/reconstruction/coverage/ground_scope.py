"""Weather video reconstruction: coverage.ground scope."""
import json
from pathlib import Path
import cv2
import numpy as np
from app.reconstruction.calibration.geometry import project_points


def _cross(a, b, c):
    (u, v) = (b - a, c - a)
    return u[0] * v[1] - u[1] * v[0]


def _intersects(a, b, c, d):
    values = [_cross(a, b, c), _cross(a, b, d), _cross(c, d, a), _cross(c, d, b)]
    if values[0] * values[1] < 0 and values[2] * values[3] < 0:
        return True
    for (value, point, first, last) in ((values[0], c, a, b), (values[1], d, a, b),
                                        (values[2], a, c, d), (values[3], b, c, d)):
        if abs(value) < 1e-07 and np.all(point >= np.minimum(first, last) - 1e-07) and np.all(
                point <= np.maximum(first, last) + 1e-07):
            return True
    return False


def load_scope(path, video_hash, size, calibration):
    config = json.loads(Path(path).read_text(encoding='utf-8'))
    required = {
        'schema_version', 'source_video_sha256', 'frame_size_px', 'assumption',
        'playback_polygon_image_px', 'texture_exclusion_rectangles_image_px'
    }
    if not isinstance(config, dict) or set(config) != required or config['schema_version'] != 1:
        raise ValueError('Invalid ground-scope configuration schema')
    if config['source_video_sha256'] != video_hash or config['frame_size_px'] != list(size):
        raise ValueError(
            'Playback ground ROI is specific to a different source video or image size')
    if config['assumption'] != 'same_locally_planar_ground_as_existing_calibration':
        raise ValueError('Unknown ground projection assumption')
    raw = config['playback_polygon_image_px']
    if not isinstance(raw, list) or not 3 <= len(raw) <= 64 or any(
        (not isinstance(p, list) or len(p) != 2 for p in raw)):
        raise ValueError('Ground ROI requires a bounded polygon')
    if any((type(v) not in (int, float) for p in raw for v in p)):
        raise ValueError('Ground ROI vertices must be numeric')
    polygon = np.asarray(raw, float)
    if not np.isfinite(polygon).all() or np.any(polygon < 0) or np.any(polygon > np.array(size) -
                                                                       1):
        raise ValueError('Ground ROI vertices must be finite and within the source image')
    count = len(polygon)
    for i in range(count):
        if np.linalg.norm(polygon[i] - polygon[(i + 1) % count]) < 0.01:
            raise ValueError('Duplicate or zero-length ground ROI edge')
        for j in range(i + 1, count):
            if j == i + 1 or (i == 0 and j == count - 1):
                continue
            if _intersects(polygon[i], polygon[(i + 1) % count], polygon[j],
                           polygon[(j + 1) % count]):
                raise ValueError('Ground ROI must be a simple polygon')
    contour = polygon.astype(np.float32)
    if cv2.contourArea(contour) < 16:
        raise ValueError('Ground ROI is degenerate')
    old = np.asarray(calibration['support_polygon_image_px'], float)
    for (a, b) in zip(old, np.roll(old, -1, axis=0)):
        for point in np.linspace(a, b, 10):
            if cv2.pointPolygonTest(contour, tuple(point), True) < -0.05:
                raise ValueError('Playback expansion must retain the calibration sample support')
    camera = calibration['camera']
    rays = np.column_stack([polygon, np.ones(count)]) @ np.linalg.inv(camera['intrinsic_matrix']).T
    depth_denominator = rays @ np.asarray(camera['road_normal_camera'])
    (_, finite) = project_points(polygon, camera['image_to_road_relative'])
    if not finite.all() or np.any(depth_denominator <= 1e-06):
        raise ValueError('Ground ROI crosses the horizon or a singular/behind-camera plane')
    rectangles = config['texture_exclusion_rectangles_image_px']
    if not isinstance(rectangles, list) or len(rectangles) > 20:
        raise ValueError('Too many texture exclusion rectangles')
    for rect in rectangles:
        if not isinstance(rect, list) or len(rect) != 4 or any(
            (type(v) not in (int, float) for v in rect)):
            raise ValueError('Invalid reference-texture exclusion rectangle')
        if not np.isfinite(rect).all() or not (0 <= rect[0] < rect[2] <= size[0]
                                               and 0 <= rect[1] < rect[3] <= size[1]):
            raise ValueError('Texture exclusion rectangle is outside the source image')
    return {
        **config, 'calibration_support_polygon_image_px': old.tolist(),
        'projection_model_unchanged': True,
        'extension_physically_validated': False,
        'manual_review': 'pending',
        'is_road_boundary': False,
        'region_classification_anchor': 'tracker_bbox_bottom_center'
    }


def annotate_regions(vehicle, track, timeline, scope):
    old = np.asarray(scope['calibration_support_polygon_image_px'], np.float32)
    samples = track['samples']
    indices = np.array([r['frame_index'] for r in samples])
    anchors = np.array([r['tracker_bottom_center_px'] for r in samples])
    for (i, state) in enumerate(vehicle['states']):
        if state is None:
            continue
        if timeline[i]['repeated'] and i and (vehicle['states'][i - 1] is not None):
            point = np.asarray(vehicle['states'][i - 1]['tracker_anchor_image_px'])
        else:
            point = np.array([np.interp(i, indices, anchors[:, axis]) for axis in range(2)])
        inside = cv2.pointPolygonTest(old, tuple(point), False) >= 0
        state['tracker_anchor_image_px'] = point.tolist()
        state[
            'projection_region'] = 'calibration_support' if inside else 'extended_planar_assumption'
    return vehicle
