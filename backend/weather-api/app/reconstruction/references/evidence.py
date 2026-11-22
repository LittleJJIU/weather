"""Weather video reconstruction: references.evidence."""
import json
from pathlib import Path
import cv2
import numpy as np
from app.reconstruction.references.geometry import AXES, fit_reference

DEFAULTS = {
    'minimum_candidate_length_px': 20,
    'maximum_candidates': 350,
    'endpoint_noise_sigma_px': 1.0,
    'perturbations': 150,
    'maximum_focal_relative_spread': 0.25,
    'maximum_projection_change_fraction': 0.05,
    'maximum_reference_point_residual_px': 2.5,
    'maximum_fit_angle_degrees': 1.0,
    'maximum_check_angle_degrees': 1.0,
    'principal_point_stress_fraction': 0.02
}


def load_config(path, source_hash, size):
    c = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    required = {
        'source_sha256', 'frame_size_px', 'road_horizontal', 'road_polygon_image_px',
        'vertical_rectangles_image_px', 'road_origin_image_px', 'settings'
    }
    if not isinstance(c, dict) or set(c) != required or c['source_sha256'] != source_hash or (
            c['frame_size_px'] != list(size)):
        raise ValueError('Reference configuration does not match the source/schema')
    if c['road_horizontal'] is not True:
        raise ValueError('This reference tool explicitly assumes horizontal ground')
    if not isinstance(c['settings'], dict) or set(c['settings']) - set(DEFAULTS):
        raise ValueError('Unknown reference settings')
    c['settings'] = {**DEFAULTS, **c['settings']}
    if any((type(v) not in (int, float) or not np.isfinite(v) or v <= 0
            for v in c['settings'].values())):
        raise ValueError('Reference settings must be finite positive numbers')
    for (name, low, high) in [('minimum_candidate_length_px', 10, 150),
                              ('maximum_candidates', 20, 500), ('perturbations', 50, 500)]:
        if type(c['settings'][name]) is not int or not low <= c['settings'][name] <= high:
            raise ValueError('Reference setting outside bounded limits: ' + name)
    for (name, low, high) in [('endpoint_noise_sigma_px', 0.25, 3),
                              ('maximum_focal_relative_spread', 0.05, 0.5),
                              ('maximum_projection_change_fraction', 0.01, 0.2),
                              ('maximum_reference_point_residual_px', 0.5, 5),
                              ('maximum_fit_angle_degrees', 0.1, 3),
                              ('maximum_check_angle_degrees', 0.1, 3),
                              ('principal_point_stress_fraction', 0.005, 0.05)]:
        if not low <= c['settings'][name] <= high:
            raise ValueError('Reference setting outside bounded limits: ' + name)
    p = np.asarray(c['road_polygon_image_px'], float)
    if p.ndim != 2 or p.shape[1] != 2 or (not 3 <= len(p) <= 32) or (not np.isfinite(p).all()):
        raise ValueError('Invalid road polygon')
    if any((type(v) not in (int, float) for point in c['road_polygon_image_px']
            for v in point)) or np.any(p < 0) or np.any(
                p > np.array(size) - 1) or (not cv2.isContourConvex(p.astype(np.float32))):
        raise ValueError('Road evaluation polygon must be convex and inside the image')
    origin = np.asarray(c['road_origin_image_px'], float)
    if origin.shape != (2, ) or any(
        (type(v) not in (int, float)
         for v in c['road_origin_image_px'])) or (not np.isfinite(origin).all()) or (
             cv2.pointPolygonTest(p.astype(np.float32), tuple(origin), False) < 0):
        raise ValueError('Road origin must be inside the evaluation polygon')
    rects = c['vertical_rectangles_image_px']
    if not isinstance(rects, list) or not 1 <= len(rects) <= 12:
        raise ValueError('A bounded list of vertical structure search regions is required')
    for rect in rects:
        if not isinstance(rect, list) or len(rect) != 4 or any(
            (type(v) not in (int, float) for v in rect)) or (not np.isfinite(rect).all()) or (
                not (0 <= rect[0] < rect[2] <= size[0] and 0 <= rect[1] < rect[3] <= size[1])):
            raise ValueError('Invalid vertical search rectangle')
    return c


def load_annotations(path, source_hash, size):
    if Path(path).stat().st_size > 1000000:
        raise ValueError('Annotation file exceeds size limit')
    data = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    required = {'schema_version', 'source_sha256', 'frame_size_px', 'review_status', 'references'}
    if not isinstance(data, dict) or set(data) != required or data['schema_version'] != 1 or (
            data['source_sha256'] != source_hash) or (data['frame_size_px'] != list(size)):
        raise ValueError('Annotations refer to a different video, image size or schema')
    if data['review_status'] not in ('draft', 'agent_selected_pending_user_review',
                                     'user_reviewed'):
        raise ValueError('Unknown review state')
    refs = data['references']
    if not isinstance(refs, list) or len(refs) > 100:
        raise ValueError('Too many reference annotations')
    (ids, splits) = (set(), {})
    for ref in refs:
        if not isinstance(ref, dict) or set(ref) != {
                'id', 'axis', 'object_id', 'split', 'points', 'enabled', 'note'
        } or ref['axis'] not in AXES or (ref['split'] not in ('fit', 'check')) or (type(
                ref['enabled']) is not bool):
            raise ValueError('Invalid reference schema/axis/split')
        for key in ('id', 'object_id', 'note'):
            if not isinstance(ref[key], str) or len(ref[key]) > 250 or (key != 'note' and
                                                                        (not ref[key])):
                raise ValueError('Invalid reference identity/note')
        if ref['id'] in ids:
            raise ValueError('Duplicate reference identity')
        ids.add(ref['id'])
        points = np.asarray(ref['points'], float)
        if points.ndim != 2 or points.shape[1] != 2 or (not 2 <= len(points) <= 40) or any(
            (type(v) not in (int, float) for p in ref['points']
             for v in p)) or (not np.isfinite(points).all()) or np.any(points < 0) or np.any(
                 points > np.array(size) - 1) or (fit_reference(points)['span_px'] < 20):
            raise ValueError('Invalid, short or out-of-image reference points')
        if ref['enabled']:
            key = ref['object_id']
            assignment = (ref['axis'], ref['split'])
            if key in splits and splits[key] != assignment:
                raise ValueError(
                    'One physical object cannot vote as independent axes or leak across fit/check')
            splits[key] = assignment
    return data


def ground_probes(config):
    polygon = np.asarray(config['road_polygon_image_px'], np.float32)
    (lo, hi) = (polygon.min(axis=0), polygon.max(axis=0))
    points = [[float(x), float(y)] for y in np.linspace(lo[1], hi[1], 9)
              for x in np.linspace(lo[0], hi[0], 9)
              if cv2.pointPolygonTest(polygon, (float(x), float(y)), False) >= 0]
    return np.asarray(points)
