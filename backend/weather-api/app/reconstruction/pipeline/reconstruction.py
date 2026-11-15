"""Weather video reconstruction: pipeline.reconstruction."""
from collections import Counter
from copy import deepcopy
import cv2
import numpy as np
from app.reconstruction.pipeline.calibration import NeedsEvidence, make_scope
from app.reconstruction.pipeline.optimization import optimize, ALGORITHM_VERSION
from app.reconstruction.paths import CONFIG_ROOT
from app.reconstruction.camera_calibration import write_json
from app.reconstruction.sizing_config import load_config as sizing_config
from app.reconstruction.shared_config import load_config as shared_config
from app.reconstruction.motion_config import load_config as motion_config
from app.reconstruction.scale.reference import extract, replay_scale
from app.reconstruction.scale.statistics import load_prior, prior_median
from app.reconstruction.coverage.planning import load_config as coverage_config
from app.reconstruction.coverage.consensus import gather
from app.reconstruction.coverage.stationary import reconstruct_with_stationary
from app.reconstruction.coverage.ground_scope import annotate_regions
from app.reconstruction.replay.scenario import make_scenario


def dimension_plan(track, measured, priors, scale, coverage):
    """Only bounded, held-out-checked fits may replace a fixed class prior."""
    counts = Counter(track['detected_class_counts'])
    name = min(counts, key=lambda key: (-counts[key], key))
    result = {
        'track_id': track['track_id'],
        'detected_class': name,
        'size_is_measured_ground_truth': False
    }
    if name not in priors:
        return {
            **result, 'dimension_source': 'unavailable',
            'exclusion_reason': 'unsupported_class_size'
        }
    dimensions = np.asarray(priors[name], float)
    source = 'class_prior'
    reason = 'no_checked_shared_fit'
    match = next((v for v in measured if str(v['track_id']) == str(track['track_id'])), None)
    if match and match.get('status') == 'heldout_checks_passed' and ('joint_fit'
                                                                     in match) and (name == 'car'):
        candidate = np.asarray(match['joint_fit']['dimensions_relative_wlh'], float) * scale
        ratios = candidate / dimensions
        if np.isfinite(candidate).all() and np.all(
            (ratios >= coverage['limited_size_min_prior_ratio'])
                & (ratios <= coverage['limited_size_max_prior_ratio'])):
            dimensions = candidate
            source = 'shared_multiframe_fit'
            reason = None
        else:
            reason = 'checked_fit_outside_class_prior_bounds'
    return {
        **result, 'dimensions_relative_wlh': (dimensions / scale).tolist(),
        'dimensions_m_wlh': dimensions.tolist(),
        'dimension_source': source,
        'dimension_source_label': 'FIT' if source == 'shared_multiframe_fit' else 'PRIOR',
        'fallback_reason': reason,
        'source_note': 'fixed per vehicle; class prior is an assumption, not a measurement'
    }


def build(loaded, geometry, output, config, *, strict=False, scale_override=None):
    (_, summary, video, timeline, tracks) = loaded
    size = [summary['source']['width'], summary['source']['height']]
    output.mkdir(exist_ok=False)
    coverage = coverage_config()
    coverage['stationary_heading_overrides_degrees'] = {}
    priors = {
        'car': prior_median(load_prior(CONFIG_ROOT / 'vehicle_size_prior.json')).tolist(),
        'bus': [2.5, 10.5, 3.2],
        **coverage['class_dimensions_wlh_m']
    }
    skeleton = []
    for track in tracks:
        visible = {s['frame_index'] for s in track['samples']}
        skeleton.append({
            'track_id': track['track_id'],
            'source_track_ids': [str(track['track_id'])],
            'states': [{} if i in visible else None for i in range(len(timeline))]
        })
    print('[3/6] Checking classes and estimating scene scale', flush=True)
    from app.reconstruction.pipeline.inputs import read
    evidence = read(CONFIG_ROOT / 'camera_consensus_config.json')['evidence']
    (classes, suspects, _) = gather(skeleton, tracks, timeline, video, evidence)
    effective = deepcopy(tracks)
    overrides = {}
    for track in effective:
        chosen = classes[str(track['track_id'])].get('selected_class')
        if chosen:
            track['detected_class_counts'] = {chosen: track['observation_count']}
        counts = Counter(track['detected_class_counts'])
        overrides[str(track['track_id'])] = min(counts, key=lambda key: (-counts[key], key))
    write_json(output / 'class_evidence.json', {
        'vehicles': classes,
        'identity_warnings': suspects,
        'class_priors_wlh_m': priors
    })
    prior = load_prior(CONFIG_ROOT / 'vehicle_size_prior.json')
    measured = extract(video, timeline, effective, geometry,
                       sizing_config(CONFIG_ROOT / 'sizing_config.json'), prior,
                       shared_config(CONFIG_ROOT / 'multiframe_config.json'), overrides)
    write_json(output / 'scale_estimate.json', measured['estimate'])
    write_json(output / 'shared_dimensions.json', {'vehicles': measured['shared_vehicles']})
    write_json(output / 'vehicle_statistics.json', {'vehicles': measured['groups']})
    cv2.imwrite(str(output / 'background_visual.jpg'), measured['background'])
    if scale_override is not None:
        scale = float(scale_override)
        if not np.isfinite(scale) or not 0 < scale < 1000:
            raise ValueError('Scale must be finite and in (0,1000)')
        scale_policy = {'source': 'explicit_scale', 'metric_calibration_validated': False}
    else:
        try:
            (scale, scale_policy) = replay_scale(measured['estimate'], not strict)
        except ValueError as exc:
            raise NeedsEvidence(
                str(exc) +
                '; provide reliable reference lines or an independently justified --scale.'
            ) from exc
    if strict and scale_override is None and (not all(measured['estimate']['checks'].values())):
        raise NeedsEvidence('Strict mode stopped: scene scale checks failed')
    scope = make_scope(geometry, effective, size, summary['source']['sha256'], output,
                       config['playback_margin_fraction'])
    write_json(output / 'ground_scope.json', scope)
    motion = motion_config(CONFIG_ROOT / 'replay_config.json')
    vehicles = []
    plans = []
    print('[4/6] Reconstructing fixed-size vehicle poses and checking candidates', flush=True)
    for track in effective:
        plan = dimension_plan(track, measured['shared_vehicles'], priors, scale, coverage)
        plans.append(plan)
        if 'dimensions_relative_wlh' not in plan:
            continue
        vehicle = reconstruct_with_stationary(track, plan['dimensions_relative_wlh'],
                                              geometry['camera'],
                                              scope['playback_polygon_image_px'], timeline, scale,
                                              motion, coverage)
        annotate_regions(vehicle, track, timeline, scope)
        vehicle.update(
            {k: plan[k]
             for k in ('detected_class', 'dimension_source', 'dimension_source_label')})
        vehicle['source_track_ids'] = [str(track['track_id'])]
        plan['valid_video_frames'] = sum((s is not None for s in vehicle['states']))
        plan['exclusion_reason'] = None if plan[
            'valid_video_frames'] else 'no_supported_continuous_trajectory'
        vehicles.append(vehicle)
    if not any((any((s is not None for s in v['states'])) for v in vehicles)):
        raise NeedsEvidence(
            'No supported vehicle trajectory could be reconstructed; tracking results were retained'
        )
    effective_loaded = (*loaded[:4], effective)
    return finish(effective_loaded, geometry, output, config, vehicles, plans, scale, scope,
                  scale_policy, strict)


def finish(loaded,
           geometry,
           output,
           config,
           vehicles,
           plans,
           scale,
           scope,
           scale_policy,
           strict,
           *,
           initialized=False,
           cached=None):
    (_, summary, video, timeline, tracks) = loaded
    size = [summary['source']['width'], summary['source']['height']]
    (vehicles, optimization) = optimize(vehicles,
                                        tracks,
                                        timeline,
                                        video,
                                        geometry['camera'],
                                        scale,
                                        size,
                                        output / 'optimization',
                                        config,
                                        initialized=initialized,
                                        cached=cached)
    by_id = {str(v['track_id']): v for v in vehicles}
    for plan in plans:
        vehicle = by_id.get(str(plan['track_id']))
        if vehicle:
            plan['dimensions_before_image_initialization_m_wlh'] = plan.get('dimensions_m_wlh')
            for key in ('dimensions_m_wlh', 'dimensions_relative_wlh', 'dimension_source',
                        'dimension_source_label'):
                plan[key] = vehicle[key]
    policy = {
        'algorithm_version': ALGORITHM_VERSION,
        'metric_calibration_validated': False,
        'collision_physics_validated': False,
        'calibration_checks_passed': bool(geometry['relative_consistency_checks_passed']),
        'failed_calibration_checks': [k for (k, v) in geometry.get('checks', {}).items() if not v],
        'scale_policy': scale_policy,
        'mode': 'strict' if strict else 'estimated_preview',
        'camera_and_scale_frozen_during_pose_selection': True,
        'per_vehicle_manual_overrides': False,
        'frozen_initialization_reused': initialized
    }
    scenario = make_scenario(vehicles, timeline, output.parent.name, scale)
    scenario['metadata']['experimental_policy'] = policy
    scenario['metadata']['repeat_frame_indices'] = [
        r['frame_index'] for r in timeline if r['repeated']
    ]
    scenario['metadata'][
        'heading_assumption'] = 'motion direction equals heading; stationary road-axis fallback is ambiguous; no reversing'
    for v in vehicles:
        if str(v['track_id']) in scenario['tracks']:
            scenario['tracks'][str(v['track_id'])]['metadata'].update(
                {k: v[k]
                 for k in ('detected_class', 'dimension_source', 'dimension_source_label')})
    write_json(output / 'calibration.json', {
        'calibration': geometry,
        'experimental_policy': policy
    })
    write_json(
        output / 'trajectory_states.json', {
            'vehicles': vehicles,
            'algorithm_version': ALGORITHM_VERSION,
            'configuration': motion_config(CONFIG_ROOT / 'replay_config.json')
        })
    write_json(output / 'scenario.json', scenario)
    write_json(
        output / 'coverage.json', {
            'vehicles': plans,
            'total_tracker_ids': len(tracks),
            'replay_vehicle_count': len(scenario['tracks'])
        })
    write_json(output / 'pose_selection.json', optimization)
    return {
        'vehicles': vehicles,
        'scenario': scenario,
        'scale': scale,
        'scope': scope,
        'policy': policy,
        'plans': plans,
        'optimization': optimization
    }
