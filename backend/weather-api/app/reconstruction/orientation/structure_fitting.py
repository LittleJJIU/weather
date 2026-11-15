"""Weather video reconstruction: orientation.structure fitting."""
import time
import numpy as np
from app.reconstruction.scale.box_projection import project_boxes, box_features, huber_cost


def project_landmarks(poses, landmarks, dimensions, projection, jacobians=False):
    (poses, landmarks, dimensions, projection) = map(lambda a: np.asarray(a, float),
                                                     (poses, landmarks, dimensions, projection))
    forward = np.column_stack([np.cos(poses[:, 2]), np.sin(poses[:, 2])])
    side = np.column_stack([-forward[:, 1], forward[:, 0]])
    xyz = np.zeros((len(poses), len(landmarks), 3))
    xyz[:, :, :2] = poses[:, None, :2] + side[:, None, :] * landmarks[
        None, :, 0, None] * dimensions[0] + forward[:, None, :] * landmarks[None, :, 1,
                                                                            None] * dimensions[1]
    xyz[:, :, 2] = landmarks[None, :, 2] * dimensions[2]
    projections = np.broadcast_to(projection,
                                  (len(poses), 3, 4)) if projection.ndim == 2 else projection
    raw = np.einsum('nmk,njk->nmj', np.concatenate([xyz, np.ones((*xyz.shape[:2], 1))], axis=2),
                    projections)
    depth = raw[:, :, 2]
    pixels = raw[:, :, :2] / np.maximum(depth[:, :, None], 1e-07)
    valid = np.isfinite(pixels).all(axis=2) & (depth > 1e-07)
    if not jacobians:
        return (pixels, valid)
    jimage = (projections[:, None, :2, :3] - pixels[:, :, :, None] *
              projections[:, None, 2, None, :3]) / np.maximum(depth[:, :, None, None], 1e-07)
    jpose = np.zeros((*xyz.shape[:2], 3, 3))
    jpose[:, :, 0, 0] = dimensions[0]
    jpose[:, :, 1, 1] = dimensions[0]
    jpose[:, :, :2, 2] = -forward[:, None, :] * landmarks[None, :, 0, None] * dimensions[
        0] + side[:, None, :] * landmarks[None, :, 1, None] * dimensions[1]
    jlocal = np.zeros((len(poses), 3, 3))
    jlocal[:, :2, 0] = side * dimensions[0]
    jlocal[:, :2, 1] = forward * dimensions[1]
    jlocal[:, 2, 2] = dimensions[2]
    return (pixels, valid, np.einsum('nmij,nmjk->nmik', jimage,
                                     jpose), np.einsum('nmij,njk->nmik', jimage, jlocal))


def projected_boxes(poses, dimensions, projection):
    if projection.ndim == 2:
        return project_boxes(poses, np.tile(dimensions, (len(poses), 1)), 1.0, projection)
    rows = [
        project_boxes(poses[i:i + 1], dimensions, 1.0, projection[i]) for i in range(len(poses))
    ]
    return (np.concatenate([r[0] for r in rows]), np.concatenate([r[1] for r in rows]))


def infer_landmarks(poses, observed, dimensions, projection, sigma):
    """Bounded nuisance landmark profiling, regularized under weak parallax."""
    (n, m) = observed.shape[:2]
    q = np.tile([0.0, 0.0, 0.5], (m, 1))
    mask = np.isfinite(observed).all(axis=2)
    for _ in range(8):
        (pixels, valid, _, jac) = project_landmarks(poses, q, dimensions, projection, True)
        residual = np.where(mask[:, :, None], (pixels - np.nan_to_num(observed)) / sigma, 0.0)
        weights = np.minimum(
            1.0, 2.5 / np.maximum(np.abs(residual), 1e-08)) * mask[:, :, None] * valid[:, :, None]
        j = jac / sigma
        h = np.einsum('nmri,nmr,nmrj->mij', j, weights, j) + np.eye(3)[None] * 0.03
        g = np.einsum('nmri,nmr,nmr->mi', j, weights, residual) + 0.03 * (q - [0, 0, 0.5])
        step = np.linalg.solve(h, -g[:, :, None])[:, :, 0]
        q += np.clip(step, -0.25, 0.25)
        q = np.clip(q, [-0.6, -0.6, -0.05], [0.6, 0.6, 1.05])
        if np.max(np.abs(step)) < 1e-05:
            break
    return q


def point_errors(poses, observed, dimensions, projection, config):
    q = infer_landmarks(poses, observed, dimensions, projection, config['point_sigma_px'])
    (predicted, valid) = project_landmarks(poses, q, dimensions, projection)
    mask = np.isfinite(observed).all(axis=2) & valid
    error = np.linalg.norm(predicted - np.nan_to_num(observed), axis=2)
    return ({
        'median_px': float(np.median(error[mask])) if mask.any() else None,
        'p90_px': float(np.percentile(error[mask], 90)) if mask.any() else None,
        'observations': int(mask.sum())
    }, q)


def fit_window(times, initial, observed, boxes, dimensions, projection, config):
    """Joint pose/landmark Gauss-Newton, block elimination, whole-feature holdout."""
    started = time.monotonic()
    (times, initial, observed, boxes, dimensions,
     projection) = map(lambda a: np.asarray(a, float),
                       (times, initial, observed, boxes, dimensions, projection))
    if initial.shape != (len(times), 3) or observed.ndim != 3 or observed.shape[0] != len(
            times) or (observed.shape[2] != 2) or (boxes.shape != (len(times), 4)) or (
                dimensions.shape != (3, )) or np.any(dimensions <= 0) or (not np.isfinite(
                    np.r_[times, initial.ravel(), boxes.ravel(), dimensions]).all()) or np.any(
                        np.diff(times) <= 0):
        raise ValueError('Invalid structure bundle inputs')
    mask = np.isfinite(observed).all(axis=2)
    duration = np.array(
        [np.ptp(times[mask[:, j]]) if mask[:, j].sum() > 1 else 0 for j in range(mask.shape[1])])
    kept = np.flatnonzero((mask.sum(axis=0) >= config['minimum_frames'])
                          & (duration >= config['minimum_point_span_seconds']))
    report = {
        'accepted': False,
        'status': 'insufficient_persistent_structure',
        'persistent_points': len(kept),
        'frame_count': len(times),
        'independent_3d_truth': False,
        'camera_scale_dimensions_fixed': True
    }
    if len(kept) < config['minimum_points']:
        return (initial.copy(), report)
    observed = observed[:, kept]
    mask = np.isfinite(observed).all(axis=2)
    held = np.arange(len(kept)) % 3 == 2
    train = ~held
    if held.sum() < 3:
        return (initial.copy(), report)
    first = np.nan_to_num(observed[0])
    size = boxes[0, 2:] - boxes[0, :2]
    spread = np.ptp(first, axis=0) / size
    report['spatial_coverage_xy'] = spread.tolist()
    if min(spread) < config['minimum_spatial_coverage']:
        report['status'] = 'structure_concentrated_in_small_region'
        return (initial.copy(), report)
    points = observed[:, train]
    mask = np.isfinite(points).all(axis=2)
    (n, m) = points.shape[:2]
    sigma = config['point_sigma_px']
    q = infer_landmarks(initial, points, dimensions, projection, sigma)
    q0 = q.copy()
    x = initial.copy()
    target = box_features(boxes)
    box_sigma = np.column_stack([np.maximum(2.0, (boxes[:, 3] - boxes[:, 1]) * 0.08)] * 2 +
                                [np.full(n, 0.2)] * 2)
    pose_sigma = np.array([config['position_prior_widths']] * 2 +
                          [np.deg2rad(config['heading_prior_degrees'])])
    max_delta = np.array([config['maximum_position_widths']] * 2 +
                         [np.deg2rad(config['maximum_heading_change_degrees'])])
    units = np.array([dimensions[0], dimensions[0], 1.0])
    safe = np.nan_to_num(points)

    def evaluate(poses, landmarks, matrix=False):
        (pixels, valid, jp, jq) = project_landmarks(poses, landmarks, dimensions, projection, True)
        residual = (pixels - safe) / sigma
        residual[~mask] = 0.0
        residual[mask & ~valid] = 10000.0
        weight = np.minimum(1.0, 2.5 / np.maximum(np.abs(residual), 1e-08)) * mask[:, :, None]
        cost = float(np.sum(huber_cost(residual) * mask[:, :, None]))
        delta = (poses - initial) / units
        prior = delta / pose_sigma
        landmark_prior = (landmarks - q0) / config['landmark_prior_fraction']
        cost += float(np.sum(prior**2) + np.sum(landmark_prior**2))
        (projected, box_valid) = projected_boxes(poses, dimensions, projection)
        br = (box_features(projected) - target) / box_sigma
        br[~box_valid] = 10000.0
        cost += float(np.sum(huber_cost(br)))
        differences = np.diff(
            delta, axis=0) / (np.diff(times)[:, None] * config['correction_velocity_sigma'])
        cost += float(np.sum(huber_cost(differences)))
        if not matrix:
            return cost
        jp = jp / sigma
        jq = jq / sigma
        a = np.zeros((n * 3, n * 3))
        b = np.zeros((n * 3, m, 3))
        c = np.einsum('nmri,nmr,nmrj->mij', jq, weight, jq)
        gp = np.einsum('nmri,nmr,nmr->ni', jp, weight, residual)
        gq = np.einsum('nmri,nmr,nmr->mi', jq, weight, residual)
        diagonal = np.einsum('nmri,nmr,nmrj->nij', jp, weight, jp)
        cross = np.einsum('nmri,nmr,nmrj->nmij', jp, weight, jq)
        for i in range(n):
            sl = slice(i * 3, i * 3 + 3)
            a[sl, sl] = diagonal[i] + np.diag(1 / pose_sigma**2)
            b[sl] = cross[i].transpose(1, 0, 2)
            gp[i] += prior[i] / pose_sigma
            jac = []
            for axis in range(3):
                shifted = poses.copy()
                eps = 0.0001
                shifted[i, axis] += eps * units[axis]
                (pb, _) = projected_boxes(shifted, dimensions, projection)
                jac.append((box_features(pb)[i] - box_features(projected)[i]) / eps / box_sigma[i])
            j = np.array(jac).T
            w = np.minimum(1.0, 2.5 / np.maximum(np.abs(br[i]), 1e-08))
            a[sl, sl] += j.T @ (w[:, None] * j)
            gp[i] += j.T @ (w * br[i])
        for (i, d) in enumerate(differences):
            v = 1 / (np.diff(times)[i] * config['correction_velocity_sigma'])
            w = np.minimum(1.0, 2.5 / np.maximum(np.abs(d), 1e-08))
            h = np.diag(w * v * v)
            s = slice(i * 3, i * 3 + 3)
            t = slice((i + 1) * 3, (i + 1) * 3 + 3)
            a[s, s] += h
            a[t, t] += h
            a[s, t] -= h
            a[t, s] -= h
            gp[i] -= w * v * d
            gp[i + 1] += w * v * d
        c += np.eye(3)[None] / config['landmark_prior_fraction']**2
        gq += landmark_prior / config['landmark_prior_fraction']
        return (cost, a, b, c, gp.ravel(), gq)

    initial_cost = evaluate(x, q)
    best = initial_cost
    iterations = 0
    for iteration in range(config['maximum_iterations']):
        if time.monotonic() - started > config['maximum_window_seconds_budget']:
            report['status'] = 'structure_window_budget_exceeded'
            return (initial.copy(), report)
        (_, a, b, c, gp, gq) = evaluate(x, q, True)
        ci = np.linalg.inv(c + np.eye(3)[None] * 1e-05)
        schur = a - np.einsum('imk,mkl,jml->ij', b, ci, b) + np.eye(n * 3) * 0.0001
        rhs = -gp + np.einsum('imk,mkl,ml->i', b, ci, gq)
        try:
            dp = np.linalg.solve(schur, rhs).reshape(n, 3)
        except np.linalg.LinAlgError:
            break
        dq = -np.einsum('mij,mj->mi', ci, gq + np.einsum('imk,i->mk', b, dp.ravel()))
        dp = np.clip(dp, -max_delta, max_delta)
        dq = np.clip(dq, -0.2, 0.2)
        improved = False
        for fraction in (1.0, 0.5, 0.25, 0.125):
            trial = initial + np.clip(
                (x - initial) / units + dp * fraction, -max_delta, max_delta) * units
            local = np.clip(q + dq * fraction, [-0.6, -0.6, -0.05], [0.6, 0.6, 1.05])
            cost = evaluate(trial, local)
            if cost < best - 1e-07:
                (x, q, best, improved) = (trial, local, cost, True)
                iterations = iteration + 1
                break
        if not improved:
            break
    (before_train, _) = point_errors(initial, points, dimensions, projection, config)
    (after_train, _) = point_errors(x, points, dimensions, projection, config)
    (before_hold, _) = point_errors(initial, observed[:, held], dimensions, projection, config)
    (after_hold, _) = point_errors(x, observed[:, held], dimensions, projection, config)
    (pb, vb) = projected_boxes(initial, dimensions, projection)
    (pa, va) = projected_boxes(x, dimensions, projection)
    eb = np.mean(np.abs(box_features(pb) - target) / box_sigma, axis=1)
    ea = np.mean(np.abs(box_features(pa) - target) / box_sigma, axis=1)
    train_gain = before_train['median_px'] - after_train['median_px']
    checks = {
        'finite':
        bool(np.isfinite(x).all() and va.all() and vb.all()),
        'training_structure_improved':
        train_gain > max(0.01,
                         before_train['median_px'] * config['minimum_point_improvement_fraction']),
        'heldout_structure_not_worse':
        after_hold['median_px'] <= before_hold['median_px'] + config['maximum_heldout_increase_px']
        and after_hold['p90_px'] <= before_hold['p90_px'] + config['maximum_heldout_increase_px'],
        'full_box_not_worse':
        float(np.median(ea)) <= float(np.median(eb)) + config['maximum_projection_increase']
    }
    report.update(
        accepted=all(checks.values()),
        status='structure_candidate_accepted'
        if all(checks.values()) else 'structure_candidate_rejected',
        checks=checks,
        train_points=int(train.sum()),
        heldout_points=int(held.sum()),
        heldout_feature_indices=kept[held].tolist(),
        train_before=before_train,
        train_after=after_train,
        heldout_before=before_hold,
        heldout_after=after_hold,
        full_box_before=float(np.median(eb)),
        full_box_after=float(np.median(ea)),
        objective_before=initial_cost,
        objective_after=best,
        max_axis_change_degrees=float(np.max(np.abs(np.degrees(x[:, 2] - initial[:, 2])))),
        max_position_change_widths=float(
            np.max(np.linalg.norm((x[:, :2] - initial[:, :2]) / dimensions[0], axis=1))),
        iterations=iterations,
        elapsed_seconds=round(time.monotonic() - started, 3),
        note=
        'Heldout feature identities did not select poses; nuisance landmark depth is profiled for each pose candidate. Proxy, not 3D truth.'
    )
    return (x if report['accepted'] else initial.copy(), report)
