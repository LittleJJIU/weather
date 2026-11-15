"""Weather video reconstruction: orientation.features."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
import cv2
import numpy as np


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'orientation_config.json').read_text(encoding='utf-8'))
    config = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(config, dict) or set(config) != set(defaults):
        raise ValueError('Invalid orientation configuration keys')
    bounds = {
        'minimum_box_side_px': (15, 100),
        'maximum_crop_side_px': (128, 640),
        'grabcut_iterations': (1, 5),
        'minimum_mask_fraction': (0.05, 0.8),
        'maximum_mask_fraction': (0.5, 0.999),
        'minimum_line_length_fraction': (0.02, 0.3),
        'maximum_lines_per_frame': (8, 100),
        'minimum_lines_per_frame': (3, 20),
        'axis_grid_degrees': (2, 15),
        'line_angle_sigma_degrees': (2, 20),
        'edge_weight': (0.1, 10),
        'box_weight': (0.05, 3),
        'coverage_weight': (0.1, 5),
        'motion_branch_weight': (0.1, 10),
        'maximum_shape_evidence_frames': (1, 10),
        'maximum_heading_hold_seconds': (0.1, 3),
        'maximum_interpolation_gap_seconds': (0.2, 5),
        'heading_transition_seconds': (0.1, 2),
        'temporal_sigma_degrees_per_second': (5, 120),
        'dimension_min_ratio': (0.5, 1.0),
        'dimension_max_ratio': (1.0, 1.6),
        'dimension_prior_log_sigma': (0.05, 0.5),
        'minimum_confidence_margin': (0.001, 0.3),
        'maximum_heldout_angle_degrees': (3, 30),
        'maximum_size_log_error_increase': (0.005, 0.2),
        'maximum_axis_change_degrees': (10, 90),
        'minimum_flow_points': (6, 40),
        'minimum_flow_inlier_fraction': (0.2, 0.9),
        'motion_sample_interval_seconds': (0.05, 0.5),
        'maximum_motion_pair_seconds': (0.1, 1.0),
        'static_min_span_seconds': (0.5, 5),
        'static_min_pair_coverage': (0.4, 0.95),
        'static_max_body_motion_fraction': (0.005, 0.05),
        'static_max_path_fraction': (0.02, 0.2),
        'static_max_box_span_fraction': (0.05, 0.3),
        'static_axis_role_limit_degrees': (10, 45)
    }
    for (key, (low, high)) in bounds.items():
        value = config[key]
        if type(value) not in (float, int) or not np.isfinite(value) or (not low <= value <= high):
            raise ValueError('Invalid orientation setting: ' + key)
    for key in ('maximum_crop_side_px', 'grabcut_iterations', 'maximum_lines_per_frame',
                'minimum_lines_per_frame', 'axis_grid_degrees', 'maximum_shape_evidence_frames',
                'minimum_flow_points'):
        if type(config[key]) is not int:
            raise ValueError('Orientation counts must be integers')
    if 180 % config['axis_grid_degrees'] or config['minimum_mask_fraction'] >= config[
            'maximum_mask_fraction'] or config['dimension_min_ratio'] >= config[
                'dimension_max_ratio'] or (config['maximum_motion_pair_seconds']
                                           < config['motion_sample_interval_seconds'] * 1.5):
        raise ValueError('Invalid orientation range')
    return config


def deduplicate_lines(lines, box, maximum):
    """Merge nearby collinear fragments before dividing train/heldout evidence."""
    if not len(lines):
        return np.empty((0, 4))
    segments = np.asarray(lines, float).reshape(-1, 2, 2)
    lengths = np.linalg.norm(segments[:, 1] - segments[:, 0], axis=1)
    kept = []
    tolerance = max(1.5, 0.012 * min(box[2] - box[0], box[3] - box[1]))
    for index in np.argsort(-lengths):
        segment = segments[index]
        direction = (segment[1] - segment[0]) / lengths[index]
        midpoint = segment.mean(axis=0)
        duplicate = False
        for previous in kept:
            delta = previous[1] - previous[0]
            unit = delta / np.linalg.norm(delta)
            if abs(np.cross(direction, unit)) < np.sin(np.deg2rad(3)):
                distance = abs(np.cross(midpoint - previous[0], unit))
                interval = np.sort((segment - previous[0]) @ unit)
                if distance < tolerance and interval[0] < np.linalg.norm(delta) + tolerance and (
                        interval[1] > -tolerance):
                    duplicate = True
                    break
        if not duplicate:
            kept.append(segment)
        if len(kept) >= maximum:
            break
    return np.array(kept).reshape(-1, 4)


def extract(image, box, config):
    box = np.asarray(box, float)
    if np.min(box[2:] - box[:2]) < config['minimum_box_side_px']:
        return {'status': 'too_small', 'lines': []}
    pad = max(3, int(np.max(box[2:] - box[:2]) * 0.08))
    (left, top) = np.maximum(0, np.floor(box[:2] - pad)).astype(int)
    (right, bottom) = np.minimum([image.shape[1], image.shape[0]],
                                 np.ceil(box[2:] + pad)).astype(int)
    crop = image[top:bottom, left:right]
    factor = min(1.0, config['maximum_crop_side_px'] / max(crop.shape[:2]))
    crop = cv2.resize(
        crop, (max(2, round(crop.shape[1] * factor)), max(2, round(crop.shape[0] * factor))))
    local = (box - np.array([left, top, left, top])) * factor
    mask = np.full(crop.shape[:2], cv2.GC_BGD, np.uint8)
    (x1, y1) = np.floor(local[:2]).astype(int)
    (x2, y2) = np.ceil(local[2:]).astype(int)
    mask[y1:y2, x1:x2] = cv2.GC_PR_FGD
    (cx, cy) = (local[:2] + local[2:]) / 2
    axes = np.maximum(1, (local[2:] - local[:2]) * [0.22, 0.2]).astype(int)
    cv2.ellipse(mask, (round(cx), round(cy)), tuple(axes), 0, 0, 360, cv2.GC_FGD, -1)
    cv2.setRNGSeed(0)
    try:
        cv2.grabCut(crop, mask, None, np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64),
                    config['grabcut_iterations'], cv2.GC_INIT_WITH_MASK)
    except cv2.error:
        return {'status': 'mask_failed', 'lines': []}
    foreground = ((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD)).astype(np.uint8)
    fraction = float(np.mean(foreground[y1:y2, x1:x2]))
    if not config['minimum_mask_fraction'] <= fraction <= config['maximum_mask_fraction']:
        return {'status': 'mask_unreliable', 'mask_fraction': fraction, 'lines': []}
    interior = cv2.erode(foreground, np.ones((3, 3), np.uint8))
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
    detected = cv2.createLineSegmentDetector(cv2.LSD_REFINE_STD).detect(gray)[0]
    lines = []
    if detected is not None:
        minimum = np.linalg.norm(local[2:] - local[:2]) * config['minimum_line_length_fraction']
        for raw in detected.reshape(-1, 4):
            (a, b) = (raw[:2], raw[2:])
            if np.linalg.norm(b - a) < minimum:
                continue
            samples = np.rint(a[None] + np.linspace(0.15, 0.85, 5)[:, None] * (b - a)).astype(int)
            if np.any(samples < 0) or np.any(samples >= [crop.shape[1], crop.shape[0]]) or np.mean(
                    interior[samples[:, 1], samples[:, 0]]) < 0.8:
                continue
            lines.append((raw / factor + np.array([left, top, left, top])).tolist())
    kept = deduplicate_lines(lines, box, config['maximum_lines_per_frame'])
    return {
        'status':
        'usable' if len(kept) >= config['minimum_lines_per_frame'] else 'insufficient_lines',
        'mask_fraction': fraction,
        'lines': kept.tolist()
    }


def axis_family_errors(lines, angles, projection):
    """Unsigned angular residual to length/width vanishing directions, modulo pi.

    These families alone cannot distinguish a 90-degree axis swap or front/rear.
    """
    lines = np.asarray(lines, float).reshape(-1, 2, 2)
    if not len(lines):
        return np.empty((len(angles), 0, 3))
    midpoint = lines.mean(axis=1)
    direction = lines[:, 1] - lines[:, 0]
    direction /= np.linalg.norm(direction, axis=1)[:, None]
    p = np.asarray(projection)
    errors = []
    for angle in angles:
        families = []
        for vp in (p[:, 0] * np.cos(angle) + p[:, 1] * np.sin(angle),
                   -p[:, 0] * np.sin(angle) + p[:, 1] * np.cos(angle), p[:, 2]):
            projected = vp[None, :2] - midpoint * vp[2]
            projected /= np.maximum(np.linalg.norm(projected, axis=1)[:, None], 1e-09)
            families.append(
                np.arcsin(
                    np.clip(
                        np.abs(direction[:, 0] * projected[:, 1] -
                               direction[:, 1] * projected[:, 0]), 0, 1)))
        errors.append(np.stack(families, axis=1))
    return np.asarray(errors)


def axis_errors(lines, angles, projection):
    return np.min(axis_family_errors(lines, angles, projection), axis=2)


def line_score(lines, angles, projection, config):
    lines = np.asarray(lines, float).reshape(-1, 4)
    if not len(lines):
        return np.zeros(len(angles))
    lengths = np.linalg.norm(lines[:, 2:] - lines[:, :2], axis=1)
    errors = axis_errors(lines, angles, projection)
    weights = np.minimum(lengths, np.median(lengths) * 2)
    normalized = np.minimum(errors / np.deg2rad(config['line_angle_sigma_degrees']), 3.0)**2
    return np.average(normalized, axis=1, weights=weights)
