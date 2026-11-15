"""Weather video reconstruction: scale.geometry."""
import cv2
import numpy as np


def camera_projection(camera):
    intrinsic = np.asarray(camera['intrinsic_matrix'], float)
    (lateral, forward, normal) = [
        np.asarray(camera[name], float)
        for name in ('lateral_axis_camera', 'longitudinal_axis_camera', 'road_normal_camera')
    ]
    basis = np.column_stack([lateral, forward, -normal])
    if not np.isfinite(intrinsic).all() or not np.allclose(basis.T @ basis, np.eye(3), atol=1e-05):
        raise ValueError('A finite orthonormal road camera is required')
    ray = np.linalg.solve(intrinsic, np.r_[camera['origin_image_px'], 1.0])
    denominator = float(normal @ ray)
    if denominator <= 1e-08:
        raise ValueError('Road origin must lie in front of the camera')
    origin = ray / denominator
    return intrinsic @ np.column_stack([basis, origin])


def project_cuboid(center, dimensions, projection):
    (cx, cy) = center
    (width, length, height) = dimensions
    world = np.array([[cx + sx * width / 2, cy + sy * length / 2, z, 1.0] for z in (0.0, height)
                      for sy in (-1, 1) for sx in (-1, 1)])
    pixel = world @ np.asarray(projection).T
    if not np.isfinite(pixel).all() or np.any(pixel[:, 2] <= 1e-08):
        raise ValueError('Cuboid is behind the camera or has a singular projection')
    return pixel[:, :2] / pixel[:, 2:]


def silhouette_tangents(hull, vanishing_points):
    hull = np.asarray(hull, float).reshape(-1, 2)
    if len(hull) < 4 or not np.isfinite(hull).all() or cv2.contourArea(hull.astype(np.float32)) < 4:
        raise ValueError('Degenerate silhouette')
    center = hull.mean(axis=0)
    lines = []
    for raw in vanishing_points:
        vp = np.asarray(raw, float)
        if vp.shape != (3, ) or not np.isfinite(vp).all() or abs(vp[2]) < 1e-08:
            raise ValueError('Finite vanishing points are required for this tangent construction')
        vp = vp / vp[2]
        if cv2.pointPolygonTest(hull.astype(np.float32), tuple(vp[:2]), False) >= 0:
            raise ValueError('Vanishing point intersects the vehicle silhouette')
        (directions, reference) = (hull - vp[:2], center - vp[:2])
        angle = np.arctan2(reference[0] * directions[:, 1] - reference[1] * directions[:, 0],
                           directions @ reference)
        if np.ptp(angle) >= np.pi - 1e-05:
            raise ValueError('Ambiguous silhouette tangent ordering')
        for index in (np.argmin(angle), np.argmax(angle)):
            line = np.cross(vp, np.r_[hull[index], 1.0])
            line /= np.linalg.norm(line[:2])
            if line @ np.r_[center, 1.0] < 0:
                line *= -1
            lines.append(line)
    return np.asarray(lines)


def fit_cuboid(hull, camera, vanishing_points):
    """Equivalent tangent-plane construction to the paper's base + roof steps.

    Two vertical tangent planes and the lower tangent for each road axis fix
    the four base parameters. The larger of two roof heights encloses the blob.
    Unlike a generic six-plane least-squares fit, the base remains on z=0.
    """
    projection = camera_projection(camera)
    tangents = silhouette_tangents(hull, vanishing_points)
    planes = tangents @ projection
    planes /= np.linalg.norm(planes[:, :3], axis=1)[:, None]
    (a, b, c, d) = planes.T
    if np.max(np.abs(c[4:])) > 1e-05:
        raise ValueError('Vertical tangents contradict the camera axes')
    ground = []
    for offset in (0, 2):
        pair = c[offset:offset + 2]
        if min(pair) >= -1e-06 or max(pair) <= 1e-06:
            raise ValueError('Silhouette does not separate the roof and ground tangents')
        ground.append(offset + int(np.argmax(pair)))
    indices = ground + [4, 5]
    matrix = np.column_stack([a, b, -np.abs(a) / 2, -np.abs(b) / 2])
    condition = float(np.linalg.cond(matrix[indices]))
    if not np.isfinite(condition) or condition > 1000:
        raise ValueError('Ill-conditioned cuboid base')
    (cx, cy, width, length) = np.linalg.solve(matrix[indices], -d[indices])
    base_residual = a * cx + b * cy - np.abs(a) * width / 2 - np.abs(b) * length / 2 + d
    heights = base_residual[c < -1e-06] / -c[c < -1e-06]
    height = float(np.max(heights))
    dimensions = np.array([width, length, height])
    if not np.isfinite(dimensions).all() or min(dimensions) <= 1e-05 or height >= 0.95:
        raise ValueError('Nonphysical cuboid dimensions')
    corners = project_cuboid([cx, cy], dimensions, projection)
    polygon = cv2.convexHull(corners.astype(np.float32)).reshape(-1, 2)
    outside = [max(0.0, -cv2.pointPolygonTest(polygon, tuple(map(float, p)), True)) for p in hull]
    hull_area = cv2.contourArea(np.asarray(hull, np.float32))
    box_area = cv2.contourArea(polygon)
    return {
        'center_road_relative': [float(cx), float(cy)],
        'dimensions_relative_wlh': dimensions.tolist(),
        'corners_image_px': corners.tolist(),
        'silhouette_hull_px': np.asarray(hull).tolist(),
        'tangent_lines_image': tangents.tolist(),
        'base_condition_number': condition,
        'silhouette_max_outside_px': float(max(outside)),
        'silhouette_to_box_area_ratio': float(hull_area / box_area),
        'roof_height_disagreement_fraction': float(np.ptp(heights) / height)
    }
