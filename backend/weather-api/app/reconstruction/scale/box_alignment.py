"""Weather video reconstruction: scale.box alignment."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
import numpy as np
from app.reconstruction.scale.geometry import camera_projection
from app.reconstruction.scale.box_projection import box_features, project_boxes


def load_config(path):
    expected = json.loads((CONFIG_ROOT / 'box_alignment_config.json').read_text(encoding='utf-8'))
    config = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(config, dict) or set(config) != set(expected):
        raise ValueError('Invalid box alignment configuration keys')
    for (key, value) in config.items():
        if type(value) not in (int, float) or not np.isfinite(value) or value <= 0:
            raise ValueError('Invalid box alignment value: ' + key)
    for key in ('scale_grid_count', 'maximum_pose_iterations', 'minimum_observations_per_vehicle',
                'maximum_samples_per_vehicle', 'minimum_training_vehicles',
                'minimum_total_scale_vehicles'):
        if type(config[key]) is not int:
            raise ValueError('Box alignment counts must be integers')
    if not (0.1 <= config['scale_ratio_min'] < 1 < config['scale_ratio_max'] <= 8
            and 5 <= config['scale_grid_count'] <= 41 and
            (1 <= config['maximum_pose_iterations'] <= 20) and
            (4 <= config['minimum_observations_per_vehicle'] <=
             config['maximum_samples_per_vehicle'] <= 40) and
            (2 <= config['minimum_training_vehicles'] < config['minimum_total_scale_vehicles'] <=
             20) and (0 < config['minimum_detection_confidence'] <= 1) and
            (0 < config['maximum_occlusion_fraction'] < 1) and
            (config['maximum_heading_change_degrees'] <= 60)):
        raise ValueError('Box alignment configuration outside bounded limits')
    limits = {
        'minimum_box_side_px': (2, 100),
        'image_edge_margin_fraction': (0.001, 0.1),
        'anchor_sigma_fraction': (0.005, 0.2),
        'size_log_sigma': (0.03, 1.0),
        'position_prior_widths': (0.2, 10.0),
        'heading_prior_degrees': (1, 60),
        'maximum_heading_change_degrees': (1, 60),
        'minimum_train_improvement_fraction': (0.001, 0.9),
        'minimum_holdout_improvement_fraction': (0.001, 0.9),
        'maximum_median_size_log_error': (0.01, 1.0),
        'maximum_vehicle_scale_relative_spread': (0.01, 1.0),
        'maximum_spatial_scale_relative_spread': (0.01, 1.0),
        'maximum_leave_one_out_relative_spread': (0.01, 1.0),
        'maximum_prior_dimension_scatter': (0.01, 0.5)
    }
    if any((not low <= config[key] <= high for (key, (low, high)) in limits.items())):
        raise ValueError('Box alignment setting outside safe numerical range')
    return config


def collect_observations(vehicles, tracks, timeline, base_scale, config, frame_size=None):
    """Keep independent, unclipped detections; report every rejection count."""
    by_id = {str(t['track_id']): t for t in tracks}
    by_frame = {}
    for track in tracks:
        for sample in track['samples']:
            by_frame.setdefault(sample['frame_index'], []).append((str(track['track_id']), sample))
    (groups, rejected) = ([], {})
    for vehicle in vehicles:
        if not any(vehicle['states']):
            continue
        source_ids = {str(x) for x in vehicle.get('source_track_ids', [str(vehicle['track_id'])])}
        samples = {}
        for ident in source_ids:
            for row in by_id[ident]['samples']:
                index = row['frame_index']
                if index not in samples or row.get('confidence', 1.0) > samples[index].get(
                        'confidence', 1.0):
                    samples[index] = row
        accepted = []
        for (index, sample) in sorted(samples.items()):
            state = vehicle['states'][index]
            reason = None
            if state is None or timeline[index]['repeated'] or timeline[index]['padded']:
                reason = 'no_independent_supported_state'
            elif sample['edge_clipped']:
                reason = 'edge_clipped'
            elif sample.get('confidence', 1.0) < config['minimum_detection_confidence']:
                reason = 'low_confidence'
            else:
                box = np.asarray(sample.get('detector_bbox_xyxy', sample['tracker_bbox_xyxy']),
                                 float)
                if not np.isfinite(box).all() or np.min(box[2:] -
                                                        box[:2]) < config['minimum_box_side_px']:
                    reason = 'small_or_invalid_box'
                elif frame_size is not None and (
                        np.any(box[:2] < np.asarray(frame_size) *
                               config['image_edge_margin_fraction'])
                        or np.any(box[2:] > np.asarray(frame_size) *
                                  (1 - config['image_edge_margin_fraction']))):
                    reason = 'image_edge_margin'
                else:
                    area = np.prod(box[2:] - box[:2])
                    for (other_id, other) in by_frame[index]:
                        if other_id in source_ids:
                            continue
                        obox = np.asarray(
                            other.get('detector_bbox_xyxy', other['tracker_bbox_xyxy']), float)
                        intersection = np.maximum(
                            0.0,
                            np.minimum(box[2:], obox[2:]) - np.maximum(box[:2], obox[:2])).prod()
                        if intersection / max(1.0, min(
                                area, np.prod(obox[2:] -
                                              obox[:2]))) > config['maximum_occlusion_fraction']:
                            reason = 'possible_occlusion_or_duplicate'
                            break
            if reason:
                rejected[reason] = rejected.get(reason, 0) + 1
                continue
            accepted.append({
                'frame_index':
                index,
                'box':
                box.tolist(),
                'pose_relative':
                [*np.array(state['position_m']) / base_scale, state['heading_rad']],
                'fixed_heading':
                state.get('heading_status') in ('manual_fixed_heading', 'manual_stationary_heading')
            })
        if len(accepted) < config['minimum_observations_per_vehicle']:
            rejected['too_few_vehicle_observations'] = rejected.get('too_few_vehicle_observations',
                                                                    0) + 1
            continue
        selected = np.unique(
            np.linspace(0,
                        len(accepted) - 1, min(config['maximum_samples_per_vehicle'],
                                               len(accepted))).round().astype(int))
        rows = [accepted[i] for i in selected]
        box_heights = [row['box'][3] - row['box'][1] for row in rows]
        groups.append({
            'track_id':
            str(vehicle['track_id']),
            'source_track_ids':
            sorted(source_ids),
            'dimensions_m_wlh':
            vehicle['dimensions_m_wlh'],
            'dimension_source':
            vehicle['dimension_source'],
            'detected_class':
            vehicle['detected_class'],
            'scale_anchor':
            vehicle['detected_class'] == 'car' and vehicle['dimension_source'] == 'class_prior',
            'median_box_height_px':
            float(np.median(box_heights)),
            'rows':
            rows,
            'all_rows':
            accepted,
            'available_observations':
            len(accepted)
        })
    return (groups, rejected)


def measure_replay(vehicles, groups, camera, scale):
    """Measure the actual exported states without fitting nuisance poses again."""
    by_id = {str(v['track_id']): v for v in vehicles}
    scores = []
    for group in groups:
        vehicle = by_id[group['track_id']]
        rows = [r for r in group['rows'] if vehicle['states'][r['frame_index']] is not None]
        if not rows:
            continue
        poses = np.array([[
            *np.array(vehicle['states'][r['frame_index']]['position_m']) / scale,
            vehicle['states'][r['frame_index']]['heading_rad']
        ] for r in rows])
        dimensions = np.tile(vehicle['dimensions_m_wlh'], (len(rows), 1))
        (predicted, valid) = project_boxes(poses, dimensions, scale, camera_projection(camera))
        observed = np.array([r['box'] for r in rows])
        errors = box_features(predicted) - box_features(observed)
        scores.append({
            'track_id':
            group['track_id'],
            'all_projections_valid':
            bool(valid.all()),
            'median_abs_size_log_error':
            float(np.median(np.abs(errors[:, 2:]))),
            'median_width_ratio':
            float(np.median(np.exp(errors[:, 2]))),
            'median_height_ratio':
            float(np.median(np.exp(errors[:, 3]))),
            'median_anchor_error_px':
            float(np.median(np.linalg.norm(errors[:, :2], axis=1)))
        })
    return {
        'vehicle_scores':
        scores,
        'median_vehicle_size_log_error':
        float(np.median([s['median_abs_size_log_error'] for s in scores])),
        'all_projections_valid':
        all((s['all_projections_valid'] for s in scores)),
        'evaluation':
        'actual exported states, no additional pose fitting'
    }
