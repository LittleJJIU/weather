"""Weather video reconstruction: road.layout."""
import cv2
import numpy as np
from app.reconstruction.road.geometry import pixels, world, rectangles


def disk(radius_m, grid):
    radius = max(1, min(100, round(radius_m / grid['resolution_m'])))
    return cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * radius + 1, 2 * radius + 1))


def contours(mask, grid):
    result = []
    for contour in cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]:
        simplified = cv2.approxPolyDP(contour, max(1.0, 0.15 / grid['resolution_m']), True)
        if len(simplified) >= 3:
            result.append(world(simplified[:, 0], grid).tolist())
    return result


def fill_small_holes(mask, area_m2, grid):
    (count, labels, stats, _) = cv2.connectedComponentsWithStats(255 - mask)
    border = set(np.unique(np.r_[labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    result = mask.copy()
    for i in range(1, count):
        if i not in border and stats[i, cv2.CC_STAT_AREA] * grid['resolution_m']**2 <= area_m2:
            result[labels == i] = 255
    return result


def vegetation_evidence(frames, visibility, transform, shape, config):
    if len(frames) < config['minimum_observations']:
        return np.zeros(shape, np.uint8)
    hits = np.zeros(frames[0].shape[:2], np.uint16)
    seen = np.sum(visibility, axis=0, dtype=np.uint16)
    for (image, valid) in zip(frames, visibility):
        (h, s, v) = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
        hits += (h >= 32) & (h <= 90) & (s > 45) & (v > 35) & valid
    stable = ((seen >= config['minimum_observations']) &
              (hits >= config['minimum_agreement'] * seen)).astype(np.uint8) * 255
    return cv2.warpPerspective(stable, transform, (shape[1], shape[0]), flags=cv2.INTER_NEAREST)


def asphalt_evidence(frames, visibility, transform, shape, config):
    """Conservative appearance support within observed ground, not semantic segmentation."""
    if len(frames) < config['minimum_observations']:
        return np.zeros(shape, np.uint8)
    seen = np.sum(visibility, axis=0, dtype=np.uint16)
    hits = np.zeros(seen.shape, np.uint16)
    for (image, valid) in zip(frames, visibility):
        (_, s, v) = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
        hits += (s < 70) & (v >= 55) & (v <= 190) & valid
    stable = ((seen >= config['minimum_observations']) &
              (hits >= config['minimum_agreement'] * seen)).astype(np.uint8) * 255
    return cv2.warpPerspective(stable, transform, (shape[1], shape[0]), flags=cv2.INTER_NEAREST)


def build_layout(traffic, grid, markings, frames, visibility, transform, config):
    seed = traffic.copy()
    for marking in markings:
        polygon = np.rint(pixels(marking['polygon_world_m'], grid)).astype(np.int32)
        cv2.fillConvexPoly(seed, polygon, 255)
    appearance = asphalt_evidence(frames, visibility, transform, traffic.shape, config)
    appearance[cv2.dilate(seed, disk(8.0, grid)) == 0] = 0
    (count, labels, _, _) = cv2.connectedComponentsWithStats(appearance)
    supported = np.zeros_like(traffic)
    anchors = cv2.dilate(seed, disk(0.5, grid))
    for i in range(1, count):
        region = labels == i
        if np.any(anchors[region]):
            supported[region] = 255
    seed |= supported
    connected = cv2.morphologyEx(seed, cv2.MORPH_CLOSE, disk(config['corridor_closing_m'], grid))
    connected = fill_small_holes(connected, config['maximum_filled_hole_m2'], grid)
    sigma = max(0.5, config['corridor_smoothing_m'] / grid['resolution_m'])
    smooth = (cv2.GaussianBlur(connected, (0, 0), sigma) > 95).astype(np.uint8) * 255
    road = cv2.bitwise_or(smooth, seed)
    clearance = cv2.dilate(traffic, disk(config['roadside_vehicle_clearance_m'], grid))
    green = vegetation_evidence(frames, visibility, transform, traffic.shape, config)
    green[clearance != 0] = 0
    green = cv2.morphologyEx(green, cv2.MORPH_OPEN, disk(0.3, grid))
    (count, labels, stats, _) = cv2.connectedComponentsWithStats(green)
    for i in range(1, count):
        if stats[i, cv2.CC_STAT_AREA] * grid['resolution_m']**2 < 3:
            green[labels == i] = 0
    road[green != 0] = 0
    paving = cv2.dilate(road, disk(config['roadside_width_m'], grid))
    paving[road != 0] = 0
    paving[clearance != 0] = 0
    edge = cv2.dilate(road, disk(0.25, grid))
    edge[road != 0] = 0
    edge[clearance != 0] = 0
    roadside_evidence = cv2.dilate(green, disk(2.0, grid))
    paving[roadside_evidence == 0] = 0
    edge[roadside_evidence == 0] = 0
    distance = cv2.distanceTransform(green, cv2.DIST_L2, 3) * grid['resolution_m']
    vegetation = []
    spacing = max(1, round(6 / grid['resolution_m']))
    for y in range(spacing // 2, len(green), spacing):
        for x in range(spacing // 2, green.shape[1], spacing):
            if distance[y, x] > 0.9 and len(vegetation) < 40:
                vegetation.append({
                    'position_m': world([[x, y]], grid)[0].tolist(),
                    'height_m': 2.8,
                    'radius_m': 0.9,
                    'interpretation': 'symbolic vegetation; height not reconstructed'
                })
    for ident in range(1, count):
        region = (labels == ident) & (green != 0)
        if not np.any(region):
            continue
        local = np.where(region, distance, 0)
        (_, maximum, _, point) = cv2.minMaxLoc(local)
        if maximum > 0.65 and len(vegetation) < 40:
            position = world([point], grid)[0]
            if all((np.linalg.norm(position - plant['position_m']) > 4 for plant in vegetation)):
                vegetation.append({
                    'position_m': position.tolist(),
                    'height_m': 2.5,
                    'radius_m': min(0.9, maximum - 0.1),
                    'interpretation': 'symbolic vegetation; height not reconstructed'
                })
    layers = []
    for (name, mask, height) in (('schematic_paving', paving, 0.08), ('schematic_edge', edge, 0.14),
                                 ('image_supported_green', green, 0.03)):
        layers.append({
            'kind': name,
            'height_m': height,
            'rectangles_m': rectangles(mask, grid),
            'boundary_polylines_m': contours(mask, grid),
            'physical_geometry_validated': False
        })
    model = {
        'method': 'bounded_corridor_completion_and_schematic_roadside',
        'surface_rectangles_m': rectangles(road, grid),
        'context_layers': layers,
        'vegetation': vegetation,
        'context_is_schematic': True,
        'physical_road_boundaries_reconstructed': False,
        'vehicle_clearance_m': config['roadside_vehicle_clearance_m'],
        'appearance_supported_area_m2':
        float(np.count_nonzero(supported) * grid['resolution_m']**2),
        'vehicle_footprints_preserved': bool(np.all(road[traffic != 0] != 0)),
        'roadside_overlaps_vehicle_clearance': bool(np.any((paving | edge | green)[clearance != 0]))
    }
    overview = np.full((*road.shape, 3), (115, 124, 119), np.uint8)
    overview[road != 0] = (78, 75, 72)
    overview[paving != 0] = (159, 169, 173)
    overview[edge != 0] = (183, 191, 194)
    overview[green != 0] = (86, 119, 93)
    return (model, overview)
