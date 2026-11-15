"""Weather video reconstruction: pipeline.poses."""
from copy import deepcopy
import numpy as np
from app.reconstruction.calibration.ablation import paired_audit, image_motion, invariants
from app.reconstruction.replay.refinement import refine_vehicle
from app.reconstruction.orientation.stability import stabilize


def select_vehicle(source, candidate, group, timeline, camera, scale, oc, sc):
    audit = paired_audit([source], [candidate], [group], timeline, camera, camera, scale, scale, oc,
                         sc)
    a = image_motion([source], timeline, camera, scale)
    b = image_motion([candidate], timeline, camera, scale)
    checks = {
        'enough_audit':
        audit['enough_vehicle_coverage'],
        'local_windows':
        audit['all_evaluated_windows_passed'],
        'unsupported_geometry':
        audit['unsupported_geometry_preserved'],
        'positive_gain':
        audit['score_improvement_fraction'] is not None
        and audit['score_improvement_fraction'] >= sc['minimum_score_improvement_fraction'],
        'image_motion':
        b['image_anchor_acceleration_heights_per_s2_p95']
        <= a['image_anchor_acceleration_heights_per_s2_p95'] * 1.2 + 1e-06
    }
    return (all(checks.values()), {
        'checks': checks,
        'audit': audit,
        'image_motion_before': a,
        'image_motion_after': b
    })


def refine(vehicles,
           tracks,
           groups,
           timeline,
           camera,
           scale,
           pc,
           bc,
           oc,
           sc,
           body_states=None,
           enabled=True):
    by_track = {str(t['track_id']): t for t in tracks}
    by_group = {g['track_id']: g for g in groups}
    output = []
    reports = []
    for source in vehicles:
        ident = str(source['track_id'])
        group = by_group.get(ident)
        report = {'track_id': ident, 'selected': 'baseline', 'candidates': {}}
        chosen = deepcopy(source)
        if enabled and group:
            static = body_states is not None and body_states.get(ident,
                                                                 {}).get('state') == 'stationary'
            name = 'stationary' if static else 'temporal'
            try:
                if static:
                    candidate = stabilize(source, group, camera, scale, bc, oc)
                else:
                    boxes = {r['frame_index']: r['box'] for r in group['all_rows']}
                    candidate = refine_vehicle(source, by_track[ident], timeline, camera, scale, pc,
                                               boxes, bc['size_log_sigma'])
                (accepted, review) = select_vehicle(source, candidate, group, timeline, camera,
                                                    scale, oc, sc)
                report['candidates'][name] = {'accepted': accepted, **review}
                if accepted:
                    chosen = deepcopy(candidate)
                    report['selected'] = name
            except (ValueError, np.linalg.LinAlgError, FloatingPointError) as exc:
                report['candidates'][name] = {
                    'accepted': False,
                    'reason': 'candidate_failed_or_changed_invariants',
                    'error_type': type(exc).__name__
                }
        else:
            report[
                'reason'] = 'refinement_disabled' if not enabled else 'insufficient_reliable_observations'
        chosen['pose_candidate_selection'] = {
            'selected': report['selected'],
            'policy': 'whole_vehicle_with_unsupported_state_guard'
        }
        if 'source_track_ids' in source:
            chosen['source_track_ids'] = deepcopy(source['source_track_ids'])
        else:
            chosen.pop('source_track_ids', None)
        output.append(chosen)
        reports.append(report)
    invariants(vehicles, output)
    return (output, reports)
