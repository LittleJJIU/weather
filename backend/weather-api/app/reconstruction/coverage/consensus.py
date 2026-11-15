"""Weather video reconstruction: coverage.consensus."""
from collections import Counter
import cv2
import numpy as np


def sample_maps(vehicles, tracks, timeline):
    by_id = {str(t['track_id']): t for t in tracks}
    maps = {}
    for v in vehicles:
        samples = {}
        for ident in v.get('source_track_ids', [str(v['track_id'])]):
            for r in by_id[str(ident)]['samples']:
                i = r['frame_index']
                if v['states'][i] is None or timeline[i]['repeated'] or timeline[i]['padded']:
                    continue
                if i not in samples or r.get('confidence', 0) > samples[i].get('confidence', 0):
                    samples[i] = r
        maps[str(v['track_id'])] = samples
    return maps


def class_consensus(records, qualities, config):
    eligible = []
    credible_sides = []
    for (r, q) in zip(records, qualities):
        box = np.array(r['detector_bbox_xyxy'])
        side = float(min(box[2:] - box[:2]))
        name = r.get('detected_class_name', r.get('class_name'))
        if not r.get('edge_clipped', False) and r.get(
                'confidence', 0) >= config['minimum_confidence'] and (
                    side >= config['minimum_box_side_px']) and (name in ('car', 'truck', 'bus')):
            credible_sides.append(side)
            if np.isfinite(q):
                eligible.append((r, side, float(q), name))
    raw = Counter((r.get('detected_class_name', r.get('class_name', 'unknown')) for r in records))
    if len(eligible) < config['minimum_class_observations']:
        return {
            'status': 'insufficient_class_evidence',
            'selected_class': None,
            'raw_counts': dict(raw),
            'observations_used': 0
        }
    threshold = float(np.quantile(credible_sides, config['large_observation_quantile']))
    large = [e for e in eligible if e[1] >= threshold - 1e-08]
    large = sorted(large, key=lambda e: e[0]['frame_index'])
    indices = np.unique(
        np.linspace(0,
                    len(large) - 1, min(len(large),
                                        config['maximum_class_observations'])).round().astype(int))
    selected = [large[i] for i in indices]
    reference = max(1.0, float(np.median([e[2] for e in selected])))
    votes = Counter()
    for (row, side, sharpness, name) in selected:
        weight = float(row.get('confidence', 0)) * float(
            np.clip(np.sqrt(max(sharpness, 1.0) / reference), 0.5, 2.0))
        votes[name] += weight
    ranked = sorted(votes, key=lambda k: (-votes[k], k))
    total = sum(votes.values())
    winner = ranked[0]
    share = votes[winner] / total
    margin = (votes[winner] - (votes[ranked[1]] if len(ranked) > 1 else 0)) / total
    accepted = len(selected) >= config['minimum_class_observations'] and share >= config[
        'minimum_class_share'] and (margin >= config['minimum_class_margin'])
    return {
        'status': 'resolved' if accepted else 'ambiguous_class_evidence',
        'selected_class': winner if accepted else None,
        'raw_counts': dict(raw),
        'quality_weighted_shares': {
            k: v / total
            for (k, v) in votes.items()
        },
        'observations_used': len(selected),
        'selected_frame_indices': [e[0]['frame_index'] for e in selected],
        'selected_min_side_px': threshold,
        'vote_share_is_calibrated_probability': False,
        'largest_views_only': True
    }


def gather(vehicles, tracks, timeline, video, config):
    maps = sample_maps(vehicles, tracks, timeline)
    requested = {}
    quality = {ident: {} for ident in maps}
    for (ident, samples) in maps.items():
        rows = list(samples.values())
        if not rows:
            continue
        sides = np.array([
            min(np.subtract(r['detector_bbox_xyxy'][2:], r['detector_bbox_xyxy'][:2])) for r in rows
        ])
        threshold = np.quantile(sides, config['large_observation_quantile'])
        candidates = [r for (r, side) in zip(rows, sides) if side >= threshold - 1e-08]
        for r in candidates:
            requested.setdefault(r['frame_index'], []).append((ident, r))
    capture = cv2.VideoCapture(str(video))
    try:
        for i in range(max(requested, default=-1) + 1):
            (ok, image) = capture.read()
            if not ok:
                raise ValueError('Class evidence video ended early')
            for (ident, r) in requested.get(i, []):
                box = np.rint(r['detector_bbox_xyxy']).astype(int)
                low = np.maximum(0, box[:2])
                high = np.minimum([image.shape[1], image.shape[0]], box[2:])
                patch = image[low[1]:high[1], low[0]:high[0]]
                if min(patch.shape[:2]) < 2:
                    continue
                gray = cv2.cvtColor(cv2.resize(patch, (64, 64)), cv2.COLOR_BGR2GRAY)
                quality[ident][i] = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    finally:
        capture.release()
    reports = {}
    for (ident, samples) in maps.items():
        rows = sorted(samples.values(), key=lambda r: r['frame_index'])
        reports[ident] = class_consensus(
            rows, [quality[ident].get(r['frame_index'], float('nan')) for r in rows], config)
    duplicate = Counter()
    common = Counter()
    by_frame = {}
    for (ident, samples) in maps.items():
        for (i, r) in samples.items():
            by_frame.setdefault(i, []).append((ident, r))
    for rows in by_frame.values():
        for (j, (a, ra)) in enumerate(rows):
            for (b, rb) in rows[j + 1:]:
                key = tuple(sorted((a, b)))
                common[key] += 1
                aa = np.array(ra['detector_bbox_xyxy'])
                bb = np.array(rb['detector_bbox_xyxy'])
                intersection = np.prod(
                    np.maximum(0,
                               np.minimum(aa[2:], bb[2:]) - np.maximum(aa[:2], bb[:2])))
                union = np.prod(aa[2:] - aa[:2]) + np.prod(bb[2:] - bb[:2]) - intersection
                if intersection / max(1e-09, union) >= config['duplicate_iou']:
                    duplicate[key] += 1
    suspects = [{
        'ids': list(pair),
        'overlapping_observations': count,
        'common_observations': common[pair],
        'status': 'needs_identity_or_occlusion_evidence',
        'automatically_merged': False
    } for (pair, count) in sorted(duplicate.items())
                if count >= config['minimum_duplicate_observations']]
    return (reports, suspects, maps)
