"""Weather video reconstruction: scale.reference."""
from collections import Counter
import cv2
import numpy as np
from app.reconstruction.calibration.geometry import angular_errors
from app.reconstruction.sizing_config import evaluate_observation
from app.reconstruction.multiframe.evaluation import analyze_vehicle
from app.reconstruction.scale.foreground import masked_background, independent_rows
from app.reconstruction.scale.statistics import summarize_vehicles, estimate_scale


def aligned_observations(tracks, longitudinal_vp, class_overrides):
    selected = set()
    for track in tracks:
        if class_overrides.get(str(track['track_id']), 'car') != 'car':
            continue
        samples = track['samples']
        for (j, point) in enumerate(samples):
            (before, after) = (samples[max(0, j - 4)], samples[min(len(samples) - 1, j + 4)])
            if before['segment'] != after['segment']:
                continue
            (a, b) = (np.asarray(before['tracker_bottom_center_px']),
                      np.asarray(after['tracker_bottom_center_px']))
            if np.linalg.norm(b - a) >= 5 and angular_errors([[*a, *b]], longitudinal_vp)[0] <= 8:
                selected.add((track['track_id'], point['frame_index']))
    return selected


def extract(video, rows, tracks, geometry, config, prior, shared_config, class_overrides):
    (background, known) = masked_background(video, rows)
    eligible = aligned_observations(tracks, geometry['vp1']['point'], class_overrides)
    (capture, records) = (cv2.VideoCapture(str(video)), [])
    independent = {row['frame_index'] for row in independent_rows(rows)}
    try:
        for row in rows:
            (ok, image) = capture.read()
            if not ok:
                raise ValueError('Scale evidence video ended early')
            if row['frame_index'] not in independent:
                continue
            for item in row['observations']:
                if (item['track_id'], row['frame_index']) in eligible:
                    record = evaluate_observation(image, background, known, item, row, geometry,
                                                  (image.shape[1], image.shape[0]), config)
                    record['bottom_center_px'] = list(item['bottom_center_px'])
                    records.append(record)
    finally:
        capture.release()
    groups = summarize_vehicles(records, config)
    estimate = estimate_scale(groups, records, prior, config)
    vanishing = [
        geometry['vp1']['point'], geometry['vp2']['point'],
        geometry['camera']['vertical_vanishing_point']
    ]
    (shared, evaluation) = ([], [])
    for ident in sorted({r['track_id'] for r in records}):
        accepted = [r for r in records if r['track_id'] == ident and r['geometry_accepted']]
        if not accepted:
            continue
        try:
            (vehicle, frames) = analyze_vehicle(accepted, geometry['camera'], vanishing,
                                                shared_config)
        except (ValueError, np.linalg.LinAlgError) as exc:
            (vehicle, frames) = ({
                'track_id': ident,
                'status': 'numerical_failure',
                'error_type': type(exc).__name__
            }, [])
        shared.append(vehicle)
        evaluation.extend(frames)
    return {
        'background':
        background,
        'background_support':
        known,
        'records':
        records,
        'groups':
        groups,
        'estimate':
        estimate,
        'shared_vehicles':
        shared,
        'frame_evaluation':
        evaluation,
        'rejection_counts':
        dict(Counter((reason for r in records for reason in r['rejection_reasons']))),
        'alignment_policy':
        'same tracker segment; +/-4 observations; >=5px displacement; <=8deg to longitudinal VP'
    }


def replay_scale(estimate, allow_unstable):
    value = estimate.get('candidate_scale_m_per_relative_unit')
    limited = value is None
    if limited and allow_unstable:
        value = estimate.get('diagnostic_scale_m_per_relative_unit')
    if type(value) not in (int, float) or not np.isfinite(value) or (not 0 < value < 1000):
        raise ValueError(
            'No usable scene-specific scale estimate; a scale is not borrowed from another video')
    return (float(value), {
        'diagnostic_scale_used':
        limited,
        'original_estimate_status':
        estimate['status'],
        'original_checks':
        estimate['checks'],
        'metric_calibration_validated':
        False,
        'reason':
        'explicit experimental playback authorization; original checks remain unchanged'
        if limited else 'unvalidated scene-specific vehicle statistics'
    })
