"""Weather video reconstruction: scale.foreground."""
import warnings
import cv2
import numpy as np


def independent_rows(rows):
    return [
        r for r in rows if not r.get('repeated', False) and (
            not r.get('padded', False)) and r.get('processed_for_tracking',
                                                  r.get('independent_observation') is True)
    ]


def masked_background(video, rows, count=25):
    source = independent_rows(rows)
    selected = [
        source[i] for i in np.unique(
            np.linspace(0,
                        len(source) - 1, min(count, len(source))).round().astype(int))
    ]
    (images, masks) = ([], [])
    capture = cv2.VideoCapture(str(video))
    try:
        for row in selected:
            capture.set(cv2.CAP_PROP_POS_FRAMES, row['frame_index'])
            (ok, image) = capture.read()
            if not ok:
                raise ValueError('Could not read background frame')
            mask = np.zeros(image.shape[:2], np.uint8)
            for item in row['observations']:
                (x1, y1, x2, y2) = np.rint(item['detector_bbox_xyxy']).astype(int)
                cv2.rectangle(mask, (max(0, x1 - 5), max(0, y1 - 5)),
                              (min(image.shape[1] - 1, x2 + 5), min(image.shape[0] - 1, y2 + 5)), 1,
                              -1)
            images.append(image)
            masks.append(mask)
    finally:
        capture.release()
    (images, masks) = (np.asarray(images), np.asarray(masks, bool))
    fallback = np.median(images, axis=0).astype(np.uint8)
    result = fallback.copy()
    known = (~masks).sum(axis=0)
    for top in range(0, result.shape[0], 48):
        bottom = min(result.shape[0], top + 48)
        values = images[:, top:bottom].astype(np.float32)
        values[masks[:, top:bottom]] = np.nan
        with warnings.catch_warnings():
            warnings.simplefilter('ignore', RuntimeWarning)
            median = np.nanmedian(values, axis=0)
        valid = known[top:bottom] > 0
        result[top:bottom][valid] = median[valid].astype(np.uint8)
    return (result, known)


def overlapping_fraction(box, others):
    box = np.asarray(box, float)
    area = (box[2] - box[0]) * (box[3] - box[1])
    maximum = 0.0
    for other in others:
        other = np.asarray(other, float)
        extent = np.maximum(0, np.minimum(box[2:], other[2:]) - np.maximum(box[:2], other[:2]))
        maximum = max(maximum, float(np.prod(extent) / area))
    return maximum


def _crop_bounds(box, pad, shape):
    (x1, y1, x2, y2) = np.rint(box).astype(int)
    (left, top) = (max(0, x1 - pad), max(0, y1 - pad))
    (right, bottom) = (min(shape[1], x2 + pad), min(shape[0], y2 + pad))
    return (left, top, right, bottom)


def _foreground_candidate(image, background, known, box, bounds, neighbors, config):
    (left, top, right, bottom) = bounds
    crop = image[top:bottom, left:right]
    base = background[top:bottom, left:right]
    bg_support = known[top:bottom, left:right] >= config['min_background_observations']
    (values, reference) = (crop.astype(float), base.astype(float))
    difference = np.max(cv2.absdiff(crop, base), axis=2)
    alpha = np.sum(values * reference, axis=2) / np.maximum(np.sum(reference**2, axis=2), 1)
    chromatic = np.linalg.norm(values - alpha[:, :, None] * reference, axis=2)
    shadow = (alpha >= config['shadow_min_brightness_ratio']) & (alpha < 0.98) & (
        chromatic < config['shadow_chromatic_error'])
    neighbor_mask = np.zeros(crop.shape[:2], np.uint8)
    for other in neighbors:
        (x1, y1, x2, y2) = np.rint(other).astype(int)
        cv2.rectangle(neighbor_mask, (x1 - left, y1 - top), (x2 - left, y2 - top), 1, -1)
    active = (difference > config['foreground_difference']) & ~shadow & bg_support
    active[neighbor_mask > 0] = False
    mask = cv2.morphologyEx(
        active.astype(np.uint8) * 255, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    mask[(neighbor_mask > 0) | ~bg_support] = 0
    (count, labels, _, _) = cv2.connectedComponentsWithStats(mask)
    (x1, y1, x2, y2) = np.rint(box).astype(int)
    target = np.zeros(mask.shape, bool)
    target[max(0, y1 - top):min(bottom - top, y2 - top),
           max(0, x1 - left):min(right - left, x2 - left)] = True
    diagnostics = {
        'crop_xyxy': list(bounds),
        'background_supported_fraction': float(np.mean(bg_support[target])),
        'shadow_removed_fraction': float(np.mean(shadow[target]))
    }
    debug = {
        'crop': crop,
        'raw_foreground': (difference > config['foreground_difference']).astype(np.uint8) * 255,
        'shadow': shadow.astype(np.uint8) * 255,
        'mask': mask
    }
    if diagnostics['background_supported_fraction'] < config['min_background_supported_fraction']:
        return (None, {**diagnostics, 'rejection': 'insufficient_background_support'}, debug)
    if count <= 1:
        return (None, {**diagnostics, 'rejection': 'no_foreground_component'}, debug)
    overlap = np.bincount(labels[target], minlength=count)
    overlap[0] = 0
    chosen = int(np.argmax(overlap))
    if overlap[chosen] == 0:
        return (None, {**diagnostics, 'rejection': 'no_target_foreground_component'}, debug)
    component = (labels == chosen).astype(np.uint8) * 255
    (contours, _) = cv2.findContours(component, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    contour = max(contours, key=cv2.contourArea)
    hull = cv2.convexHull(contour).reshape(-1, 2)
    hull_area = cv2.contourArea(hull)
    box_area = float((x2 - x1) * (y2 - y1))
    fraction = hull_area / box_area
    margin = config['crop_boundary_margin_px']
    boundary = np.mean((hull[:, 0] <= margin) | (hull[:, 0] >= right - left - 1 - margin)
                       | (hull[:, 1] <= margin) | (hull[:, 1] >= bottom - top - 1 - margin))
    neighbor_edge = cv2.dilate(neighbor_mask, np.ones((3, 3), np.uint8)) > 0
    unknown_edge = cv2.dilate((~bg_support).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
    diagnostics.update({
        'hull_box_fraction':
        fraction,
        'crop_boundary_vertex_fraction':
        float(boundary),
        'neighbor_boundary_contact':
        bool(np.any((component > 0) & neighbor_edge)),
        'unsupported_background_contact':
        bool(np.any((component > 0) & unknown_edge)),
        'foreground_component_area_px':
        float(cv2.contourArea(contour))
    })
    debug['mask'] = component
    if len(
            hull
    ) < 5 or not config['min_hull_box_fraction'] <= fraction <= config['max_hull_box_fraction']:
        diagnostics['rejection'] = 'fragmented_or_oversized_silhouette'
    return (hull + [left, top], diagnostics, debug)


def extract_silhouette(image, background, known, box, config, neighbors=(), debug=None):
    extent = max(box[2] - box[0], box[3] - box[1])
    minimum = config['crop_padding_px']
    pad = min(config['crop_max_padding_px'],
              max(minimum, int(np.ceil(extent * config['crop_initial_padding_ratio']))))
    maximum = max(
        pad,
        min(config['crop_max_padding_px'], int(np.ceil(extent * config['crop_max_padding_ratio']))))
    attempts = []
    for _ in range(config['crop_max_attempts']):
        bounds = _crop_bounds(box, pad, image.shape)
        (hull, diagnostics, images) = _foreground_candidate(image, background, known, box, bounds,
                                                            neighbors, config)
        touch = diagnostics.get('crop_boundary_vertex_fraction', 0.0) > 0
        attempts.append({'padding_px': pad, **diagnostics})
        if touch and pad < maximum and (len(attempts) < config['crop_max_attempts']):
            pad = min(maximum, max(pad + 1, int(np.ceil(pad * config['crop_growth_factor']))))
            continue
        diagnostics.update({
            'adaptive_crop_attempts':
            attempts,
            'crop_padding_px':
            pad,
            'initial_crop_boundary_contact':
            attempts[0].get('crop_boundary_vertex_fraction', 0.0) > 0,
            'crop_expansion_resolved_contact':
            bool(attempts[0].get('crop_boundary_vertex_fraction', 0.0) > 0 and (not touch))
        })
        if touch:
            diagnostics['rejection'] = 'silhouette_still_touches_crop_boundary'
        elif diagnostics.get('neighbor_boundary_contact'):
            diagnostics['rejection'] = 'silhouette_touches_neighbor_mask'
        elif diagnostics.get('unsupported_background_contact'):
            diagnostics['rejection'] = 'silhouette_touches_unsupported_background'
        if debug is not None:
            debug.update(images)
            if hull is not None:
                debug['hull_local'] = hull - bounds[:2]
        return (None if 'rejection' in diagnostics else hull, diagnostics)
    raise RuntimeError('Adaptive crop did not terminate')
