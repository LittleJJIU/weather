"""Weather video reconstruction: road.scenery."""
import cv2
import numpy as np
from app.reconstruction.road.geometry import pixels


def city_blocks(model, maximum=24):
    grid = model['grid']
    resolution = grid['resolution_m']
    padding = max(1, round(55 / resolution))
    (width, height) = grid['size_px']
    forbidden = np.zeros((height + 2 * padding, width + 2 * padding), np.uint8)
    for rect in model['surface_rectangles_m']:
        (x1, y1, x2, y2) = rect
        p = np.rint(pixels([[x1, y1], [x2, y2]], grid) + padding).astype(int)
        cv2.rectangle(forbidden, tuple(p.min(axis=0)), tuple(p.max(axis=0)), 255, -1)
    distance = cv2.distanceTransform(255 - forbidden, cv2.DIST_L2,
                                     cv2.DIST_MASK_PRECISE) * resolution
    (low, high) = np.asarray(grid['bounds_m'])
    rng = np.random.default_rng(17)
    candidates = []
    for x in np.arange(low[0] - 35, high[0] + 36, 23):
        for y in np.arange(low[1] - 35, high[1] + 36, 26):
            (w, length) = (rng.uniform(10, 17), rng.uniform(12, 20))
            rect = [
                float(x - w / 2),
                float(y - length / 2),
                float(x + w / 2),
                float(y + length / 2)
            ]
            p = np.rint(pixels([[rect[0], rect[1]], [rect[2], rect[3]]], grid) +
                        padding).astype(int)
            (a, b) = (p.min(axis=0), p.max(axis=0))
            if np.any(a < 0) or b[0] >= forbidden.shape[1] or b[1] >= forbidden.shape[0]:
                continue
            gap = float(distance[a[1]:b[1] + 1, a[0]:b[0] + 1].min())
            if not 10 <= gap <= 45:
                continue
            elevation = min(float(rng.uniform(9, 29)), gap * 0.45)
            if elevation < 7:
                continue
            candidates.append({
                'footprint_m': rect,
                'height_m': elevation,
                'minimum_road_clearance_m': gap,
                'palette_index': int(rng.integers(0, 5))
            })
    candidates.sort(key=lambda b: (b['minimum_road_clearance_m'], b['footprint_m']))
    return {
        'source': 'procedural illustrative city, not video reconstruction',
        'automatic': True,
        'buildings': candidates[:maximum],
        'vehicle_states_modified': False,
        'building_placement_collision_bodies': False
    }


def protect_camera_views(context, scenario, framing):
    """Lower or omit static buildings that would obscure the automatic main-view vehicles."""
    if framing is None:
        return context
    from app.reconstruction.presentation.framing import actor_corners
    limits = np.array([b['height_m'] + 1.2 for b in context['buildings']], float)
    for (index, group) in enumerate(framing.groups):
        if not group:
            continue
        actors = []
        for ident in group:
            s = scenario['tracks'][str(ident)]['state']
            actors.append({
                'track_id': ident,
                'position_m': s['position'][index, :2],
                'dimensions_m_wlh': [s[k][index] for k in ('width', 'length', 'height')]
            })
        (eye, _) = framing.pose('oblique', index, actors)
        points = actor_corners(actors)
        direction = points - eye
        for (j, block) in enumerate(context['buildings']):
            (x1, y1, x2, y2) = block['footprint_m']
            low = np.array([x1 - 0.25, y1 - 0.25])
            high = np.array([x2 + 0.25, y2 + 0.25])
            inverse = np.divide(1.0,
                                direction[:, :2],
                                out=np.full_like(direction[:, :2], 1000000000000.0),
                                where=np.abs(direction[:, :2]) > 1e-09)
            a = (low - eye[:2]) * inverse
            b = (high - eye[:2]) * inverse
            enter = np.maximum(np.minimum(a, b).max(axis=1), 0.0)
            leave = np.minimum(np.maximum(a, b).min(axis=1), 1.0)
            hit = (enter < leave) & (leave > 0) & (enter < 1)
            if np.any(hit):
                z = eye[2] + leave[hit] * direction[hit, 2]
                limits[j] = min(limits[j], float(z.min()) - 0.75)
    retained = []
    for (block, limit) in zip(context['buildings'], limits):
        height = min(block['height_m'], limit - 1.2)
        if height >= 5:
            block['height_m'] = height
            retained.append(block)
    context['visibility_pruned_buildings'] = len(context['buildings']) - len(retained)
    context['buildings'] = retained
    context['automatic_main_view_clearance_checked'] = True
    return context
