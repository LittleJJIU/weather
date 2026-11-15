"""Weather video reconstruction: presentation.framing."""
import numpy as np


def smooth(values, seconds, fps):
    values = np.asarray(values, float)
    if len(values) < 2:
        return values.copy()
    radius = min(len(values) - 1, max(1, round(seconds * fps * 2)))
    x = np.arange(-radius, radius + 1)
    weights = np.exp(-0.5 * (x / max(1, seconds * fps))**2)
    weights /= weights.sum()
    padded = np.pad(values, ((radius, radius), (0, 0)), mode='edge')
    return np.stack(
        [np.convolve(padded[:, j], weights, mode='valid') for j in range(values.shape[1])], axis=1)


def bounded_zoom(required, metres_per_frame):
    """Least slope-bounded majorant: anticipate expansion without ever cropping actors."""
    result = np.asarray(required, float).copy()
    for i in range(1, len(result)):
        result[i] = max(result[i], result[i - 1] - metres_per_frame)
    for i in range(len(result) - 2, -1, -1):
        result[i] = max(result[i], result[i + 1] - metres_per_frame)
    return result


def fit_oblique(center, points, yaw, zoom=1.0, elevation_degrees=48.0):
    """Fit points into the same 60-degree horizontal, 16:9 lens used by the scene."""
    elevation = np.radians(elevation_degrees)
    normal = np.array(
        [np.cos(yaw) * np.cos(elevation),
         np.sin(yaw) * np.cos(elevation),
         np.sin(elevation)])
    right = np.array([-np.sin(yaw), np.cos(yaw), 0.0])
    up = np.cross(normal, right)
    look = np.r_[center, 0.7]
    relative = np.asarray(points) - look
    tangent_h = np.tan(np.radians(30))
    tangent_v = tangent_h / (16 / 9)
    required = np.max(
        relative @ normal +
        np.maximum(np.abs(relative @ right) / tangent_h,
                   np.abs(relative @ up) / tangent_v))
    distance = max(14.0, float(required) * 1.15 + 3) * zoom
    return (look + normal * distance, look, distance)


def actor_corners(actors):
    result = []
    for a in actors:
        (width, length, height) = a['dimensions_m_wlh']
        radius = np.hypot(width, length) / 2
        (x, y) = a['position_m']
        result.extend([[x + dx * radius, y + dy * radius, z] for dx in (-1, 1) for dy in (-1, 1)
                       for z in (0.0, height)])
    return np.asarray(result).reshape(-1, 3)


class AutomaticFraming:
    """Offline look-ahead smoothing; no hand-authored keyframes or video-specific IDs."""

    def __init__(self, scenario, fps, config):
        (self.fps, self.radius) = (fps, config['framing_radius_m'])
        self.elevation = config.get('framing_elevation_degrees', 48.0)
        (centers, bounds, selected, identities) = ([], [], [], [])
        (last_id, last_change) = (None, -10**9)
        for index in range(scenario['length']):
            actors = []
            for (ident, track) in scenario['tracks'].items():
                s = track['state']
                if s['valid'][index]:
                    actors.append({
                        'track_id':
                        int(ident),
                        'position_m':
                        s['position'][index, :2],
                        'speed_mps':
                        float(np.linalg.norm(s['velocity'][index])) if 'velocity' in s else 1.0,
                        'dimensions_m_wlh': [s[k][index] for k in ('width', 'length', 'height')]
                    })
            actors.sort(key=lambda a: a['track_id'])
            if not actors:
                centers.append(centers[-1] if centers else np.zeros(2))
                bounds.append(bounds[-1] if bounds else np.array([[-8.0, -8.0], [8.0, 8.0]]))
                identities.append(None)
                selected.append([])
                continue
            positions = np.array([a['position_m'] for a in actors])
            distance = np.linalg.norm(positions[:, None] - positions[None], axis=2)
            motion_weights = np.array([0.5 + min(2.0, a['speed_mps'] * 0.4) for a in actors])
            scores = np.exp(-0.5 * (distance / (self.radius * 0.65))**2) @ motion_weights
            best = int(np.argmax(scores))
            previous = next((i for (i, a) in enumerate(actors) if a['track_id'] == last_id), None)
            if previous is not None and (index - last_change < fps * 2
                                         or scores[previous] >= 0.8 * scores[best]):
                best = previous
            if actors[best]['track_id'] != last_id:
                last_change = index
            last_id = actors[best]['track_id']
            group = np.flatnonzero(distance[best] <= self.radius)
            weights = np.exp(-0.5 * (distance[best, group] /
                                     (self.radius * 0.7))**2) * motion_weights[group]
            centers.append(np.average(positions[group], weights=weights, axis=0))
            corners = actor_corners(actors)
            bounds.append(np.array([corners[:, :2].min(axis=0) - 2,
                                    corners[:, :2].max(axis=0) + 2]))
            identities.append(last_id)
            selected.append([actors[i]['track_id'] for i in group])
        self.centers = smooth(np.asarray(centers), config['framing_smoothing_seconds'], fps)
        self.bounds = np.asarray(bounds)
        edge_step = config['framing_zoom_speed_mps'] * 2 / fps
        for axis in (0, 1):
            self.bounds[:, 0, axis] = -bounded_zoom(-self.bounds[:, 0, axis], edge_step)
            self.bounds[:, 1, axis] = bounded_zoom(self.bounds[:, 1, axis], edge_step)
        (self.ids, self.groups) = (identities, selected)
        selected = []
        for (index, center) in enumerate(self.centers):
            available = [(int(ident),
                          float(np.linalg.norm(t['state']['position'][index, :2] - center)))
                         for (ident, t) in scenario['tracks'].items() if t['state']['valid'][index]]
            group = [ident for (ident, distance) in available if distance <= self.radius]
            if not group and available:
                group = [min(available, key=lambda pair: (pair[1], pair[0]))[0]]
            selected.append(group)
            if self.ids[index] not in group:
                self.ids[index] = min((pair for pair in available if pair[0] in group),
                                      key=lambda pair: (pair[1], pair[0]))[0] if group else None
        self.groups = selected
        all_points = np.concatenate(
            [t['state']['position'][t['state']['valid'], :2] for t in scenario['tracks'].values()])
        (_, _, vectors) = np.linalg.svd(all_points - all_points.mean(axis=0), full_matrices=False)
        axis = vectors[0]
        if axis[1] < 0 or (abs(axis[1]) < 1e-09 and axis[0] < 0):
            axis = -axis
        self.yaw = float(np.arctan2(axis[1], axis[0]) - 0.8 * np.pi)
        required = []
        for (index, group) in enumerate(selected):
            actors = []
            for ident in group:
                s = scenario['tracks'][str(ident)]['state']
                actors.append({
                    'position_m':
                    s['position'][index, :2],
                    'dimensions_m_wlh': [s[k][index] for k in ('width', 'length', 'height')]
                })
            required.append(
                fit_oblique(self.centers[index],
                            actor_corners(actors),
                            self.yaw,
                            elevation_degrees=self.elevation)[2] if actors else 18.0)
        radius = max(1, round(fps))
        envelope = [max(required[max(0, i - radius):i + radius + 1]) for i in range(len(required))]
        smoothed = smooth(np.asarray(envelope)[:, None], config['framing_smoothing_seconds'],
                          fps)[:, 0]
        self.distances = bounded_zoom(np.maximum(required, smoothed),
                                      config['framing_zoom_speed_mps'] / fps)

    def target(self, actors, index):
        return next((a for a in actors if a['track_id'] == self.ids[index]), None)

    def pose(self, mode, index, actors, zoom=1.0, orbit=0.0):
        group = [a for a in actors if a['track_id'] in self.groups[index]]
        if mode == 'overview':
            (low, high) = self.bounds[index]
            center = (low + high) / 2
            altitude = max(18.0, (high[1] - low[1]) / (2 * np.tan(np.radians(30)) / (16 / 9)),
                           (high[0] - low[0]) / (2 * np.tan(np.radians(30)))) * 1.15 * zoom
            altitude += max((a['dimensions_m_wlh'][2] for a in actors), default=0.0)
            return (np.r_[center, altitude], np.r_[center, 0.0])
        if not group:
            return self.pose('overview', index, actors, zoom, orbit)
        (eye, look, required) = fit_oblique(self.centers[index],
                                            actor_corners(group),
                                            self.yaw + orbit,
                                            elevation_degrees=self.elevation)
        distance = max(required, self.distances[index]) * zoom
        eye = look + (eye - look) / required * distance
        return (eye, look)

    def snapshot(self):
        return {
            'method':
            'automatic_vehicle_density_with_hysteresis_and_offline_smoothing',
            'autonomous':
            True,
            'hand_authored_keyframes':
            False,
            'all_active_vehicles_in_overview':
            True,
            'azimuth_rad':
            self.yaw,
            'elevation_degrees':
            self.elevation,
            'focus_track_ids':
            self.ids,
            'group_track_ids':
            self.groups,
            'centers_m':
            self.centers.tolist(),
            'distances_m':
            self.distances.tolist(),
            'active_bounds_m':
            self.bounds.tolist(),
            'fps':
            float(self.fps),
            'maximum_zoom_speed_mps':
            float(np.max(np.abs(np.diff(self.distances))) *
                  self.fps) if len(self.distances) > 1 else 0.0
        }
