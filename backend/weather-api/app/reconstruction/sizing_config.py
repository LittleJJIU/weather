"""Weather video reconstruction: sizing config."""
import json
import math
import cv2
import numpy as np
from app.reconstruction.scale.foreground import extract_silhouette, overlapping_fraction
from app.reconstruction.scale.geometry import fit_cuboid
from app.reconstruction.paths import CONFIG_ROOT


def load_config(path):
    defaults = json.loads((CONFIG_ROOT / 'sizing_config.json').read_text(encoding='utf-8'))
    supplied = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) - set(defaults):
        raise ValueError('Unknown stage 3 configuration fields')
    config = {**defaults, **supplied}
    if any(
        (type(v) not in (float, int) or not math.isfinite(v) or v <= 0 for v in config.values())):
        raise ValueError('Stage 3 settings must be finite positive numbers')
    counts = {
        'min_bbox_width_px': (16, 300),
        'min_bbox_height_px': (16, 300),
        'crop_padding_px': (1, 20),
        'crop_max_padding_px': (4, 100),
        'crop_max_attempts': (1, 8),
        'crop_boundary_margin_px': (1, 3),
        'min_background_observations': (1, 25),
        'min_track_samples': (3, 200),
        'min_vehicle_groups': (3, 30),
        'bootstrap_iterations': (100, 2000),
        'camera_subsets': (1, 40)
    }
    for (key, (lower, upper)) in counts.items():
        if type(config[key]) is not int or not lower <= config[key] <= upper:
            raise ValueError(f'Invalid integer configuration: {key}')
    for key in ('confidence', 'max_image_y', 'max_vehicle_overlap_fraction',
                'min_background_supported_fraction', 'shadow_min_brightness_ratio',
                'min_hull_box_fraction', 'min_silhouette_box_area_ratio',
                'max_roof_height_disagreement', 'max_track_relative_mad',
                'max_sensitivity_relative_width', 'crop_initial_padding_ratio',
                'crop_max_padding_ratio'):
        if config[key] > 1:
            raise ValueError(f'Invalid fractional setting: {key}')
    if not (config['min_hull_box_fraction'] < config['max_hull_box_fraction'] <= 2
            and config['min_length_width_ratio'] < config['max_length_width_ratio'] <= 6 and
            (config['min_height_width_ratio'] < config['max_height_width_ratio'] <= 2) and
            (1 <= config['max_axis_scale_ratio'] <= 3) and
            (config['foreground_difference'] <= 100) and
            (config['shadow_chromatic_error'] <= 100) and
            (config['max_silhouette_outside_px'] <= 10) and
            (config['min_track_span_seconds'] <= 30) and
            (config['crop_initial_padding_ratio'] <= config['crop_max_padding_ratio']) and
            (config['crop_padding_px'] <= config['crop_max_padding_px']) and
            (1 < config['crop_growth_factor'] <= 3)):
        raise ValueError('Stage 3 geometry thresholds are out of range')
    return config


def rejection_for_observation(item, row, geometry, size, config):
    box = item['detector_bbox_xyxy']
    if item['class_name'] != 'car':
        return 'non_passenger_detection_class'
    if item['edge_clipped'] or item['confidence'] < config['confidence']:
        return 'weak_or_clipped_detection'
    if box[2] - box[0] < config['min_bbox_width_px'] or box[3] - box[1] < config[
            'min_bbox_height_px']:
        return 'insufficient_image_resolution'
    if box[3] > size[1] * config['max_image_y']:
        return 'near_text_or_turning_region'
    hull = np.asarray(geometry['support_polygon_image_px'], np.float32)
    if cv2.pointPolygonTest(hull, tuple(item['bottom_center_px']), False) < 0:
        return 'outside_calibration_support'
    others = [
        x['detector_bbox_xyxy'] for x in row['observations'] if x['track_id'] != item['track_id']
    ]
    if overlapping_fraction(box, others) > config['max_vehicle_overlap_fraction']:
        return 'neighboring_vehicle_overlap'
    return None


def evaluate_observation(image, background, known, item, row, geometry, size, config):
    record = {
        'track_id': item['track_id'],
        'frame_index': row['frame_index'],
        'video_time_seconds': row['video_time_seconds'],
        'capture_time_seconds': row.get('capture_time_seconds'),
        'detector_bbox_xyxy': item['detector_bbox_xyxy'],
        'confidence': item['confidence'],
        'geometry_accepted': False,
        'rejection_reasons': []
    }
    reason = rejection_for_observation(item, row, geometry, size, config)
    if reason:
        record['rejection_reasons'].append(reason)
        return record
    neighbors = [
        x['detector_bbox_xyxy'] for x in row['observations'] if x['track_id'] != item['track_id']
    ]
    (hull, diagnostics) = extract_silhouette(image, background, known, item['detector_bbox_xyxy'],
                                             config, neighbors)
    record['segmentation'] = diagnostics
    if hull is None:
        record['rejection_reasons'].append(diagnostics['rejection'])
        return record
    try:
        fit = fit_cuboid(hull, geometry['camera'], [
            geometry['vp1']['point'], geometry['vp2']['point'],
            geometry['camera']['vertical_vanishing_point']
        ])
    except (ValueError, np.linalg.LinAlgError) as exc:
        record['rejection_reasons'].append('cuboid_geometry_degenerate')
        record['geometry_error'] = str(exc)
        return record
    record['fit'] = fit
    (width, length, height) = fit['dimensions_relative_wlh']
    gates = [
        (config['min_length_width_ratio'] <= length / width <= config['max_length_width_ratio'],
         'non_passenger_length_width_ratio'),
        (config['min_height_width_ratio'] <= height / width <= config['max_height_width_ratio'],
         'non_passenger_height_width_ratio'),
        (fit['silhouette_to_box_area_ratio']
         >= config['min_silhouette_box_area_ratio'], 'poor_cuboid_silhouette_fit'),
        (fit['silhouette_max_outside_px']
         <= config['max_silhouette_outside_px'], 'silhouette_not_enclosed'),
        (fit['roof_height_disagreement_fraction']
         <= config['max_roof_height_disagreement'], 'roof_tangents_disagree')
    ]
    record['rejection_reasons'].extend((reason for (passed, reason) in gates if not passed))
    record['geometry_accepted'] = not record['rejection_reasons']
    return record
