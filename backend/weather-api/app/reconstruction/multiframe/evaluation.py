"""Weather video reconstruction: multiframe.evaluation."""
import cv2
import numpy as np
from app.reconstruction.scale.geometry import camera_projection, project_cuboid
from app.reconstruction.multiframe.fitting import fit_position, fit_shared_dimensions, observation_system


def chronological_split(records, config):
    records = sorted(records, key=lambda r: r['frame_index'])
    if len({r['frame_index'] for r in records}) != len(records):
        raise ValueError('Duplicate source frames cannot count as independent observations')
    if any((b['video_time_seconds'] <= a['video_time_seconds']
            for (a, b) in zip(records, records[1:]))):
        raise ValueError('Observation timestamps must increase')
    if not records:
        return ([], [], [], None)
    (first, last) = (records[0]['video_time_seconds'], records[-1]['video_time_seconds'])
    cutoff = first + (last - first) * (1 - config['holdout_fraction'])
    (train, holdout, gap) = ([], [], [])
    for record in records:
        time = record['video_time_seconds']
        if time <= cutoff - config['split_gap_seconds'] / 2:
            train.append(record)
        elif time >= cutoff + config['split_gap_seconds'] / 2:
            holdout.append(record)
        else:
            gap.append(record)
    return (train, holdout, gap, cutoff)


def polygon_metrics(observed, corners):
    observed = cv2.convexHull(np.asarray(observed, np.float32)).reshape(-1, 2)
    predicted = cv2.convexHull(np.asarray(corners, np.float32)).reshape(-1, 2)
    (observed_area, predicted_area) = (cv2.contourArea(observed), cv2.contourArea(predicted))
    if min(observed_area, predicted_area) <= 1e-05:
        raise ValueError('Degenerate polygon for shape evaluation')
    intersection = min(float(cv2.intersectConvexConvex(observed, predicted)[0]), observed_area,
                       predicted_area)
    outside = [
        max(0.0, -cv2.pointPolygonTest(predicted, tuple(map(float, p)), True)) for p in observed
    ]
    return {
        'silhouette_iou': intersection / (observed_area + predicted_area - intersection),
        'silhouette_coverage': intersection / observed_area,
        'projected_box_occupancy': intersection / predicted_area,
        'max_silhouette_outside_px': float(max(outside))
    }


def summarize_metrics(rows, key):
    available = [r[key] for r in rows if key in r]
    if not available:
        return {'frames': 0}
    return {
        'frames': len(available),
        **{
            name: float(np.median([x[name] for x in available]))
            for name in ('silhouette_iou', 'silhouette_coverage', 'projected_box_occupancy', 'max_silhouette_outside_px', 'tangent_mae_px')
        }
    }


def _evaluate(record, dimensions, camera, vanishing_points, config):
    system = observation_system(record, camera, vanishing_points)
    (center, fit) = fit_position(system, dimensions, config)
    corners = project_cuboid(center, dimensions, camera_projection(camera))
    return {
        'center_road_relative': center.tolist(),
        'corners_image_px': corners.tolist(),
        'dimensions_relative_wlh': np.asarray(dimensions).tolist(),
        'tangent_mae_px': float(np.mean(np.abs(fit['tangent_residuals_px']))),
        **polygon_metrics(record['fit']['silhouette_hull_px'], corners)
    }


def analyze_vehicle(records, camera, vanishing_points, config):
    (train, holdout, gap, cutoff) = chronological_split(records, config)
    metadata = {
        'track_id':
        records[0]['track_id'] if records else None,
        'train_frame_indices': [r['frame_index'] for r in train],
        'holdout_frame_indices': [r['frame_index'] for r in holdout],
        'gap_frame_indices': [r['frame_index'] for r in gap],
        'cutoff_video_seconds':
        cutoff,
        'eligible':
        len(train) >= config['min_train_frames'] and len(holdout) >= config['min_holdout_frames']
    }
    if not metadata['eligible']:
        return ({**metadata, 'status': 'insufficient_temporal_split'}, [])
    reference = np.median([r['fit']['dimensions_relative_wlh'] for r in train], axis=0)
    fitted = fit_shared_dimensions(train, camera, vanishing_points, config)
    dimensions = fitted['dimensions_relative_wlh']
    rows = []
    (train_ids, heldout_ids) = (set(metadata['train_frame_indices']),
                                set(metadata['holdout_frame_indices']))
    for record in sorted(records, key=lambda r: r['frame_index']):
        phase = 'train' if record['frame_index'] in train_ids else 'holdout' if record[
            'frame_index'] in heldout_ids else 'gap'
        row = {
            'track_id': record['track_id'],
            'frame_index': record['frame_index'],
            'video_time_seconds': record['video_time_seconds'],
            'phase': phase,
            'silhouette_hull_px': record['fit']['silhouette_hull_px'],
            'single_frame_dimensions_relative_wlh': record['fit']['dimensions_relative_wlh'],
            'single_frame_corners_image_px': record['fit']['corners_image_px']
        }
        try:
            row['reference'] = _evaluate(record, reference, camera, vanishing_points, config)
            row['joint'] = _evaluate(record, dimensions, camera, vanishing_points, config)
        except (ValueError, np.linalg.LinAlgError) as exc:
            row['evaluation_error'] = type(exc).__name__
            row.pop('reference', None)
            row.pop('joint', None)
        rows.append(row)
    evaluated_holdout = [r for r in rows if r['phase'] == 'holdout']
    (before, after) = [summarize_metrics(evaluated_holdout, key) for key in ('reference', 'joint')]
    checks = {'all_holdout_frames_evaluated': after['frames'] == len(holdout)}
    if after['frames']:
        checks.update({
            'holdout_iou_not_degraded':
            after['silhouette_iou']
            >= before['silhouette_iou'] - config['iou_degradation_tolerance'],
            'holdout_coverage_sufficient':
            after['silhouette_coverage'] >= config['min_holdout_coverage'],
            'holdout_tangent_error_not_degraded':
            after['tangent_mae_px']
            <= before['tangent_mae_px'] + config['tangent_error_tolerance_px']
        })
    return ({
        **metadata, 'status':
        'heldout_checks_passed' if all(checks.values()) else 'heldout_checks_failed',
        'reference_train_median_dimensions_wlh':
        reference.tolist(),
        'joint_fit':
        fitted,
        'checks':
        checks,
        'holdout_reference':
        before,
        'holdout_joint':
        after,
        'training_reference':
        summarize_metrics([r for r in rows if r['phase'] == 'train'], 'reference'),
        'training_joint':
        summarize_metrics([r for r in rows if r['phase'] == 'train'], 'joint'),
        'interpretation':
        'positions are estimated separately on each held-out frame with fixed dimensions; not motion prediction or metric ground truth'
    }, rows)
