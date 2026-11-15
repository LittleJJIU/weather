"""Weather video reconstruction: orientation.robust replay."""
from copy import deepcopy
import numpy as np
from app.reconstruction.calibration.ablation import invariants
from app.reconstruction.orientation.robust_fitting import fit

NUMERICAL_ERRORS = (ValueError, np.linalg.LinAlgError, FloatingPointError)
METHOD = 'co_motion_and_censored_observations_v1'


def validate_candidate(source, candidate):
    invariants([source], [candidate])
    if len(source['states']) != len(candidate['states']):
        raise ValueError('Co-motion changed the replay length')
    for (old, new) in zip(source['states'], candidate['states']):
        if old is None:
            continue
        if any((old.get(key) != new.get(key) for key in ('frame_index', 'video_time_seconds'))):
            raise ValueError('Co-motion changed the replay timeline')
        position = np.asarray(new['position_m'], float)
        velocity = np.asarray(new.get('velocity_mps'), float)
        if position.shape != (2, ) or velocity.shape != (2, ) or (not np.isfinite(
            [*position, new['heading_rad'], *velocity]).all()):
            raise ValueError('Co-motion produced an invalid pose')


def refine(vehicles, evidence, timeline, camera, scale, config, *, ablation=False):
    """Use the same checks for every ID; rejected/failed vehicles stay exact copies."""
    (selected, reports) = ([], [])
    for source in vehicles:
        ident = str(source['track_id'])
        records = evidence.get(ident, [])
        chosen = deepcopy(source)
        report = {'track_id': ident, 'accepted': False, 'selected': 'baseline'}
        try:
            (candidate, review) = fit(source, records, timeline, camera, scale, config)
            report.update(review)
            if review['accepted']:
                validate_candidate(source, candidate)
                chosen = candidate
                report['selected'] = 'co_motion'
                chosen['co_motion_refinement'] = {
                    'method': METHOD,
                    'limited_evidence': review['limited_evidence']
                }
                for row in chosen['states']:
                    if row is not None:
                        row['orientation_evidence_status'] = 'limited_co_motion' if review[
                            'limited_evidence'] else 'co_motion_supported'
            else:
                report.setdefault('reason', 'candidate_checks_failed')
        except NUMERICAL_ERRORS as exc:
            report.update(accepted=False,
                          selected='baseline',
                          reason='candidate_failed_or_changed_invariants',
                          error_type=type(exc).__name__)
        if ablation:
            try:
                (_, review) = fit(source,
                                  records,
                                  timeline,
                                  camera,
                                  scale,
                                  config,
                                  mode='lines_only')
                report['ablation_lines_only'] = {
                    k: review.get(k)
                    for k in ('accepted', 'before', 'after', 'checks', 'reason')
                }
            except NUMERICAL_ERRORS as exc:
                report['ablation_lines_only'] = {
                    'accepted': False,
                    'error_type': type(exc).__name__
                }
        report['whole_track_selection'] = True
        selected.append(chosen)
        reports.append(report)
        print(f"  co-motion pose #{ident}: {report['selected']}", flush=True)
    invariants(vehicles, selected)
    return (selected, reports)
