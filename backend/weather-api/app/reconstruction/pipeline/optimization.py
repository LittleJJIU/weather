"""Weather video reconstruction: pipeline.optimization."""
from collections import Counter
from copy import deepcopy
import numpy as np
from app.reconstruction.pipeline.poses import refine as temporal_refinement
from app.reconstruction.paths import CONFIG_ROOT
from app.reconstruction.camera_calibration import write_json
from app.reconstruction.calibration.ablation import invariants
from app.reconstruction.coverage.planning import load_config as coverage_config
from app.reconstruction.orientation.evidence import collect
from app.reconstruction.orientation.features import load_config as orientation_config
from app.reconstruction.orientation.fitting import fit_vehicle
from app.reconstruction.orientation.motion import classify
from app.reconstruction.orientation.motion_guidance import load_config as guidance_config, prepare_rows
from app.reconstruction.orientation.replay import apply
from app.reconstruction.orientation.selection import load_config as selection_config, choose, assess
from app.reconstruction.orientation.stability import stabilize
from app.reconstruction.orientation.structure_tracking import load_config as structure_config, collect as collect_windows
from app.reconstruction.orientation.structure_replay import refine as refine_structure
from app.reconstruction.orientation.robust_evidence import collect as collect_co_motion
from app.reconstruction.orientation.robust_fitting import load_config as co_motion_config
from app.reconstruction.orientation.robust_replay import refine as refine_co_motion
from app.reconstruction.replay.refinement import load_config as pose_config
from app.reconstruction.scale.box_alignment import load_config as box_config, collect_observations
from app.reconstruction.scale.geometry import camera_projection

from app.reconstruction import ALGORITHM_VERSION
NUMERICAL_ERRORS = (ValueError, np.linalg.LinAlgError, FloatingPointError)


def refresh(groups, evidence, vehicles, scale):
    """Rebase cached image measurements on current poses without changing pixels."""
    by_id = {str(v['track_id']): v for v in vehicles}
    for group in groups:
        vehicle = by_id[group['track_id']]
        group.update(dimensions_m_wlh=vehicle['dimensions_m_wlh'],
                     dimension_source=vehicle['dimension_source'])
        rows = [*group['rows'], *group['all_rows']]
        rows += [record['row'] for record in evidence.get(group['track_id'], [])]
        for row in rows:
            state = vehicle['states'][row['frame_index']]
            if state is None:
                raise ValueError('Image evidence references an invisible vehicle')
            row['pose_relative'] = [*np.asarray(state['position_m']) / scale, state['heading_rad']]


def source_track(vehicle, tracks):
    by_id = {str(t['track_id']): t for t in tracks}
    samples = {}
    for ident in vehicle.get('source_track_ids', [str(vehicle['track_id'])]):
        for row in by_id[str(ident)]['samples']:
            index = row['frame_index']
            if index not in samples or row.get('confidence', 1) > samples[index].get(
                    'confidence', 1):
                samples[index] = row
    return {'track_id': vehicle['track_id'], 'samples': [samples[i] for i in sorted(samples)]}


def bind_structure_ids(groups, vehicles, tracks):
    """Break feature windows at tracker handovers, using observed box association."""
    by_id = {str(v['track_id']): v for v in vehicles}
    by_track = {str(t['track_id']): t for t in tracks}
    for group in groups:
        samples = {}
        for ident in by_id[group['track_id']].get('source_track_ids', [group['track_id']]):
            for row in by_track[str(ident)]['samples']:
                samples.setdefault(row['frame_index'], []).append((str(ident), row))
        for row in group['all_rows']:
            box = np.asarray(row['box'])
            best = None
            for (ident, sample) in samples.get(row['frame_index'], []):
                other = np.asarray(sample.get('detector_bbox_xyxy', sample['tracker_bbox_xyxy']))
                intersection = np.maximum(
                    0,
                    np.minimum(box[2:], other[2:]) - np.maximum(box[:2], other[:2])).prod()
                union = np.prod(box[2:] - box[:2]) + np.prod(other[2:] - other[:2]) - intersection
                score = intersection / max(union, 1e-09)
                if best is None or score > best[0]:
                    best = (score, ident)
            row['structure_source_id'] = best[1] if best else 'missing_source_identity'


def fit_axis(original,
             track,
             group,
             records,
             timeline,
             camera,
             scale,
             settings,
             *,
             mode='fixed',
             guidance=None):
    (bc, oc, pc, _) = settings
    motion = original.get('image_motion_state', {}).get('state', 'uncertain')
    estimate = fit_vehicle([r['row'] for r in records], [r['feature'] for r in records],
                           original['dimensions_m_wlh'],
                           scale,
                           camera_projection(camera),
                           bc,
                           oc,
                           motion_state=motion,
                           dimension_mode=mode,
                           guidance=guidance)
    estimate.update(motion_state=motion, dimension_mode=mode)
    return apply(original, track, timeline, estimate, group, camera, scale, pc, oc,
                 motion == 'stationary')


def initialize_shapes(vehicles, tracks, groups, evidence, body_states, timeline, camera, scale,
                      settings):
    """Commit a checked image-based size once; subsequent passes cannot resize."""
    (bc, oc, _, sc) = settings
    limits = coverage_config()
    by_group = {g['track_id']: g for g in groups}
    (output, reports) = ([], [])
    for original in vehicles:
        ident = str(original['track_id'])
        source = deepcopy(original)
        motion = body_states.get(ident, {'state': 'uncertain'})
        source.update(image_motion_state=motion,
                      confirmed_stationary=motion['state'] == 'stationary')
        group = by_group.get(ident)
        chosen = deepcopy(source)
        review = {'track_id': ident, 'selected': 'baseline'}
        if group:
            try:
                candidate = fit_axis(source,
                                     source_track(source, tracks),
                                     group,
                                     evidence[ident],
                                     timeline,
                                     camera,
                                     scale,
                                     settings,
                                     mode='shared')
                if source['confirmed_stationary'] and (
                        not candidate['orientation_estimate']['accepted']):
                    candidate = stabilize(candidate, group, camera, scale, bc, oc)
                candidate['stationary_pose_applied'] = source['confirmed_stationary'] and (
                    candidate['orientation_estimate']['accepted']
                    or candidate.get('static_stabilization', {}).get('applied', False))
                ratios = np.asarray(candidate['dimensions_m_wlh']) / source['dimensions_m_wlh']
                bounded = np.all((ratios >= limits['limited_size_min_prior_ratio'])
                                 & (ratios <= limits['limited_size_max_prior_ratio']))
                audit = assess(source, candidate, group, timeline, camera, scale, oc, sc)
                accepted = bool(bounded and audit['eligible'])
                review.update(accepted=accepted, dimension_ratios=ratios.tolist(), audit=audit)
                if accepted:
                    chosen = candidate
                    review['selected'] = 'image_shape_initialization'
            except NUMERICAL_ERRORS as exc:
                review.update(accepted=False, error_type=type(exc).__name__)
        chosen['size_initialization'] = {
            'selected': review['selected'],
            'dimensions_frozen_after_this_step': True
        }
        output.append(chosen)
        reports.append(review)
    return (output, reports)


def axis_stage(vehicles,
               tracks,
               groups,
               evidence,
               body,
               timeline,
               camera,
               scale,
               settings,
               guided=False):
    (_, oc, _, sc) = settings
    gc = guidance_config(CONFIG_ROOT / 'motion_guidance_config.json') if guided else None
    by_group = {g['track_id']: g for g in groups}
    (output, reports) = ([], [])
    for original in vehicles:
        ident = str(original['track_id'])
        group = by_group.get(ident)
        winner = 'baseline'
        chosen = deepcopy(original)
        report = {'selected': winner, 'reason': 'insufficient_detection_evidence', 'candidates': {}}
        if group:
            modes = ('unguided', 'prior_only', 'grouped') if guided else ('fixed', )
            records = evidence[ident]
            prepared = prepare_rows(records, group, timeline, camera, camera_projection(camera),
                                    body.get(ident, []), gc) if guided else records
            (candidates, failures) = ({}, {})
            for mode in modes:
                try:
                    active = guided and mode != 'unguided'
                    candidates[mode] = fit_axis(original,
                                                source_track(original, tracks),
                                                group,
                                                prepared if active else records,
                                                timeline,
                                                camera,
                                                scale,
                                                settings,
                                                guidance={
                                                    'mode': mode,
                                                    'config': gc
                                                } if active else None)
                except NUMERICAL_ERRORS as exc:
                    failures[mode] = {'eligible': False, 'error_type': type(exc).__name__}
            if candidates:
                order = tuple((mode for mode in modes if mode in candidates))
                (winner, report) = choose(original,
                                          candidates,
                                          group,
                                          timeline,
                                          camera,
                                          scale,
                                          oc,
                                          sc,
                                          candidate_order=order)
                if winner != 'baseline':
                    chosen = deepcopy(candidates[winner])
            report['candidates'].update(failures)
        chosen['pose_candidate_selection'] = {'selected': winner, 'whole_track_selection': True}
        output.append(chosen)
        reports.append({'track_id': ident, **report})
        print(f"  {('motion roles' if guided else 'image axes')} #{ident}: {winner}", flush=True)
    invariants(vehicles, output)
    return (output, reports)


def structure_stage(vehicles, groups, windows, timeline, camera, scale, settings):
    (_, oc, _, sc) = settings
    config = structure_config(CONFIG_ROOT / 'structure_config.json')
    projection = camera_projection(camera)
    by_group = {g['track_id']: g for g in groups}
    (output, reports) = ([], [])
    for original in vehicles:
        ident = str(original['track_id'])
        group = by_group.get(ident)
        winner = 'baseline'
        chosen = deepcopy(original)
        report = {'selected': winner, 'reason': 'no_detection_evidence', 'candidates': {}}
        if group:
            try:
                candidate = refine_structure(original, windows.get(ident, []), timeline, projection,
                                             scale, config)
                (winner, report) = choose(original, {'structure': candidate},
                                          group,
                                          timeline,
                                          camera,
                                          scale,
                                          oc,
                                          sc,
                                          candidate_order=('structure', ))
                if winner != 'baseline':
                    chosen = candidate
            except NUMERICAL_ERRORS as exc:
                report['candidates']['structure'] = {
                    'eligible': False,
                    'error_type': type(exc).__name__
                }
        chosen['pose_candidate_selection'] = {'selected': winner, 'whole_track_selection': True}
        output.append(chosen)
        reports.append({'track_id': ident, **report})
        print(f'  rigid structure #{ident}: {winner}', flush=True)
    invariants(vehicles, output)
    return (output, reports)


def optimize(vehicles,
             tracks,
             timeline,
             video,
             camera,
             scale,
             frame_size,
             output,
             config,
             *,
             initialized=False,
             cached=None,
             checkpoint=None):
    """Same algorithms/settings for every video; explicit caches are verification-only."""
    output.mkdir(exist_ok=False)
    bc = box_config(CONFIG_ROOT / 'box_alignment_config.json')
    oc = orientation_config(CONFIG_ROOT / 'orientation_config.json')
    pc = pose_config(CONFIG_ROOT / 'pose_refinement_config.json')
    sc = selection_config(CONFIG_ROOT / 'pose_candidates_config.json')
    settings = (bc, oc, pc, sc)
    current = deepcopy(vehicles)
    stages = {}
    cached = cached or {}
    if not config['refine_poses']:
        return (current, {'algorithm_version': ALGORITHM_VERSION, 'enabled': False, 'stages': {}})
    if cached:
        groups = deepcopy(cached['groups'])
        evidence = deepcopy(cached['evidence'])
        body = deepcopy(cached['body'])
        rejections = {}
    else:
        (groups, rejections) = collect_observations(current, tracks, timeline, scale, bc,
                                                    frame_size)
        print('[4/6] Extracting foreground edges and body motion', flush=True)
        (evidence, body) = collect(video, groups, timeline, oc, camera, extract_structure=True)
    body_states = {ident: classify(records, oc) for (ident, records) in body.items()}
    if not config['check_stationary_body_motion']:
        body_states = {
            ident: {
                'state': 'uncertain',
                'reason': 'body_motion_check_disabled'
            }
            for ident in body_states
        }
        body = {}
    if not initialized:
        (current, stages['shape_initialization']) = initialize_shapes(current, tracks, groups,
                                                                      evidence, body_states,
                                                                      timeline, camera, scale,
                                                                      settings)
    frozen = deepcopy(current)
    for original in current:
        ident = str(original['track_id'])
        original.setdefault('image_motion_state', body_states.get(ident, {'state': 'uncertain'}))
    write_json(output / 'initialized_states.json', {
        'vehicles': current,
        'algorithm_version': ALGORITHM_VERSION
    })
    for (name, guided) in (('image_axes', False), ('motion_roles', True)):
        refresh(groups, evidence, current, scale)
        (current, stages[name]) = axis_stage(current, tracks, groups, evidence, body, timeline,
                                             camera, scale, settings, guided)
        if checkpoint:
            checkpoint(name, current)
    bind_structure_ids(groups, current, tracks)
    windows = cached.get('windows')
    if windows is None:
        windows = collect_windows(
            video, groups, {str(v['track_id']): v
                            for v in current}, timeline,
            structure_config(CONFIG_ROOT / 'structure_config.json'),
            lambda index: print(f'  structure evidence frame {index}', flush=True))
    (current, stages['rigid_structure']) = structure_stage(current, groups, windows, timeline,
                                                           camera, scale, settings)
    if checkpoint:
        checkpoint('rigid_structure', current)
    retained = deepcopy(current)
    refresh(groups, evidence, current, scale)
    combined_tracks = [source_track(v, tracks) for v in current]
    (current, stages['temporal_guard']) = temporal_refinement(current,
                                                              combined_tracks,
                                                              groups,
                                                              timeline,
                                                              camera,
                                                              scale,
                                                              pc,
                                                              bc,
                                                              oc,
                                                              sc,
                                                              body_states,
                                                              enabled=True)
    invariants(frozen, current)
    if checkpoint:
        checkpoint('temporal_guard', current)
    write_json(output / 'pre_co_motion_states.json', {
        'vehicles': current,
        'algorithm_version': ALGORITHM_VERSION
    })
    if config.get('refine_co_motion', True):
        cc = co_motion_config()
        measurements = cached.get('co_motion')
        if measurements is None:
            print('[4/6] Extracting co-moving body evidence and clipped observations', flush=True)
            measurements = collect_co_motion(video, current, tracks, timeline, camera, oc)
        (current, stages['co_motion']) = refine_co_motion(current, measurements, timeline, camera,
                                                          scale, cc)
        invariants(frozen, current)
        write_json(output / 'co_motion_features.json', measurements)
        write_json(output / 'co_motion_config.json', cc)
        if checkpoint:
            checkpoint('co_motion', current)
    for vehicle in current:
        ident = str(vehicle['track_id'])
        applied = []
        for (name, rows) in stages.items():
            row = next((r for r in rows if r['track_id'] == ident), None)
            if row and row['selected'] != 'baseline':
                applied.append(name + ':' + row['selected'])
        vehicle['final_geometry'] = {
            'algorithm_version': ALGORITHM_VERSION,
            'applied_stages': applied,
            'dimensions_frozen': True,
            'camera_and_scale_frozen': True
        }
    write_json(output / 'orientation_features.json', evidence)
    write_json(output / 'motion_features.json', body)
    write_json(output / 'observations.json', {'vehicles': groups, 'rejections': rejections})
    write_json(output / 'structure_features.json', windows)
    write_json(output / 'retained_geometry.json', {'vehicles': retained})
    report = {
        'algorithm_version': ALGORITHM_VERSION,
        'enabled': True,
        'stages': stages,
        'co_motion_enabled': config.get('refine_co_motion', True),
        'selected_modes': {
            name: dict(Counter((r['selected'] for r in rows)))
            for (name, rows) in stages.items()
        },
        'body_motion': body_states,
        'dimension_initialization_skipped': initialized,
        'camera_and_scale_refitted': False,
        'independent_3d_truth': False
    }
    write_json(output / 'report.json', report)
    return (current, report)
