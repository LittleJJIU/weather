"""Weather video reconstruction: scale.statistics."""
import json
import math
import numpy as np


def load_prior(path):
    prior = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(
            prior, dict) or prior.get('schema_version') != 1 or prior.get('units') != 'meters' or (
                prior.get('dimension_order') != ['width', 'length', 'height']) or (type(
                    prior.get('fleet_distribution_verified')) is not bool):
        raise ValueError('Invalid prior schema, units or dimension order')
    models = prior.get('models', [])
    if not isinstance(models, list) or not 3 <= len(models) <= 200 or (not all(
        (isinstance(m, dict) and isinstance(m.get('id'), str)
         for m in models))) or (len({m['id']
                                     for m in models}) != len(models)):
        raise ValueError('At least three distinct reference models are required')
    for model in models:
        values = model.get('dimensions_wlh_m')
        weight = model.get('weight')
        if not isinstance(values, list) or len(values) != 3 or (not all(
            (type(x) in (float, int) and math.isfinite(x) for x in values))) or (
                not (1.2 <= values[0] <= 2.5 and 2.5 <= values[1] <= 7 and
                     (0.8 <= values[2] <= 3))) or (type(weight) not in (float, int)) or (
                         not math.isfinite(weight)) or (not 0 < weight <= 1000000) or (not str(
                             model.get('source_url', '')).startswith('https://')):
            raise ValueError(
                'Every prior model needs bounded dimensions, positive weight and a source URL')
    systematic = prior.get('prior_systematic_sensitivity_fraction')
    if type(systematic) not in (float, int) or not math.isfinite(systematic) or (
            not 0 <= systematic <= 0.5):
        raise ValueError('Invalid prior systematic stress-test fraction')
    return prior


def weighted_median(values, weights):
    (values, weights) = (np.asarray(values, float), np.asarray(weights, float))
    order = np.argsort(values, kind='stable')
    positions = (np.cumsum(weights[order]) - weights[order] / 2) / weights.sum()
    return float(np.interp(0.5, positions, values[order]))


def prior_median(prior):
    sizes = np.array([m['dimensions_wlh_m'] for m in prior['models']])
    weights = [m['weight'] for m in prior['models']]
    return np.array([weighted_median(sizes[:, i], weights) for i in range(3)])


def summarize_vehicles(records, config):
    groups = []
    for ident in sorted({r['track_id'] for r in records}):
        accepted = [r for r in records if r['track_id'] == ident and r['geometry_accepted']]
        (reasons, kept) = ([], [])
        if accepted:
            values = np.array([r['fit']['dimensions_relative_wlh'] for r in accepted])
            median = np.median(values, axis=0)
            mad = np.median(np.abs(values - median), axis=0)
            keep = np.all(np.abs(values - median) <= np.maximum(3 * 1.4826 * mad, median * 0.05),
                          axis=1)
            kept = [r for (r, chosen) in zip(accepted, keep) if chosen]
        if len(kept) < config['min_track_samples']:
            reasons.append('too_few_independent_silhouettes')
        span = kept[-1]['video_time_seconds'] - kept[0]['video_time_seconds'] if kept else 0.0
        if span < config['min_track_span_seconds']:
            reasons.append('too_short_observation_span')
        dimensions = np.array([r['fit']['dimensions_relative_wlh']
                               for r in kept]) if kept else np.empty((0, 3))
        median = np.median(dimensions, axis=0) if kept else None
        scatter = np.median(np.abs(dimensions - median), axis=0) * 1.4826 / median if kept else None
        if scatter is not None and np.max(scatter) > config['max_track_relative_mad']:
            reasons.append('unstable_dimensions_across_frames')
        for r in accepted:
            r['used_in_vehicle_summary'] = r in kept
        groups.append({
            'track_id': ident,
            'geometry_accepted_samples': len(accepted),
            'retained_samples': len(kept),
            'span_seconds': span,
            'dimensions_relative_wlh': median.tolist() if kept else None,
            'relative_robust_scatter_wlh': scatter.tolist() if kept else None,
            'selected_for_scale': not reasons,
            'rejection_reasons': reasons,
            'retained_frame_indices': [r['frame_index'] for r in kept]
        })
    return groups


def scale_from_dimensions(vehicle_dimensions, reference_dimensions):
    relative = np.median(np.asarray(vehicle_dimensions, float), axis=0)
    axes = np.asarray(reference_dimensions, float) / relative
    return (float(np.min(axes)), axes)


def estimate_scale(groups, records, prior, config, camera_scales=()):
    selected = [g for g in groups if g['selected_for_scale']]
    checks = {'enough_vehicle_groups': len(selected) >= config['min_vehicle_groups']}
    empty = {
        'status': 'insufficient_evidence',
        'candidate_scale_m_per_relative_unit': None,
        'metric_calibration_validated': False,
        'reliable_for_metric_use': False,
        'selected_vehicle_ids': [g['track_id'] for g in selected],
        'checks': checks
    }
    if not selected:
        return empty
    observed = np.array([g['dimensions_relative_wlh'] for g in selected])
    reference = prior_median(prior)
    (candidate, axes) = scale_from_dimensions(observed, reference)
    rng = np.random.default_rng(1729)
    models = np.array([m['dimensions_wlh_m'] for m in prior['models']])
    weights = np.array([m['weight'] for m in prior['models']], float)
    weights /= weights.sum()
    frames = [
        np.array([
            r['fit']['dimensions_relative_wlh'] for r in records
            if r['track_id'] == g['track_id'] and r.get('used_in_vehicle_summary')
        ]) for g in selected
    ]
    boot = []
    for _ in range(config['bootstrap_iterations']):
        chosen = rng.integers(0, len(selected), len(selected))
        vehicle_medians = [
            np.median(frames[j][rng.integers(0, len(frames[j]), len(frames[j]))], axis=0)
            for j in chosen
        ]
        references = models[rng.choice(len(models), max(3, len(selected)), p=weights)]
        boot.append(scale_from_dimensions(vehicle_medians, np.median(references, axis=0))[0])
    (low, middle, high) = map(float, np.percentile(boot, [5, 50, 95]))
    per_model = [{
        'reference_model':
        m['id'],
        'scale_m_per_relative_unit':
        scale_from_dimensions(observed, m['dimensions_wlh_m'])[0]
    } for m in prior['models']]
    all_scenarios = [
        candidate, low, high, *axes.tolist(), *[x['scale_m_per_relative_unit'] for x in per_model],
        *camera_scales
    ]
    stress = prior['prior_systematic_sensitivity_fraction']
    envelope = [float(min(all_scenarios) * (1 - stress)), float(max(all_scenarios) * (1 + stress))]
    axis_ratio = float(max(axes) / min(axes))
    checks.update({
        'axis_scales_agree':
        axis_ratio <= config['max_axis_scale_ratio'],
        'camera_subsets_sufficient':
        len(camera_scales) >= config['camera_subsets'] * 0.8,
        'sensitivity_not_excessive': (envelope[1] - envelope[0]) / candidate
        <= config['max_sensitivity_relative_width']
    })
    enough = checks['enough_vehicle_groups']
    return {
        'status':
        'estimated_unvalidated'
        if all(checks.values()) else 'estimated_unreliable' if enough else 'insufficient_evidence',
        'candidate_scale_m_per_relative_unit':
        candidate if enough else None,
        'diagnostic_scale_m_per_relative_unit':
        candidate,
        'metric_calibration_validated':
        False,
        'reliable_for_metric_use':
        False,
        'selected_vehicle_ids': [g['track_id'] for g in selected],
        'checks':
        checks,
        'method':
        'minimum of reference-median / per-vehicle-median axis scales (BMVC 2014 inspired)',
        'axis_order': ['width', 'length', 'height'],
        'relative_dimension_medians_wlh':
        np.median(observed, axis=0).tolist(),
        'reference_dimension_medians_wlh_m':
        reference.tolist(),
        'axis_scales_m_per_relative_unit_wlh':
        axes.tolist(),
        'chosen_axis': ['width', 'length', 'height'][int(np.argmin(axes))],
        'axis_scale_max_min_ratio':
        axis_ratio,
        'conditional_resampling_p05_p50_p95': [low, middle, high],
        'axis_selection_stress_range': [float(min(axes)), float(max(axes))],
        'camera_subset_scale_values':
        list(camera_scales),
        'single_reference_model_sensitivity':
        per_model,
        'sensitivity_envelope_m_per_relative_unit':
        envelope,
        'uncertainty_interpretation':
        'conditional sensitivity/stress range, NOT a confidence interval or measured accuracy; unknown biases remain',
        'prior_fleet_verified':
        prior['fleet_distribution_verified'],
        'vehicle_weighting':
        'one retained temporal dimension median per Track ID; physical identity still requires review'
    }
