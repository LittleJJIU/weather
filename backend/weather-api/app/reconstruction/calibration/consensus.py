"""Weather video reconstruction: calibration.consensus."""
import numpy as np
from app.reconstruction.calibration.geometry import angular_errors, project_points
from app.reconstruction.references.geometry import grouped_references
from app.reconstruction.scale.geometry import camera_projection


def warp_poses(poses, old_camera, new_camera):
    poses = np.asarray(poses, float)
    old_p = camera_projection(old_camera)
    end = poses[:, :2] + np.column_stack([np.cos(poses[:, 2]), np.sin(poses[:, 2])]) * 0.0001
    plane = np.vstack([poses[:, :2], end])
    raw = np.c_[plane, np.zeros(len(plane)), np.ones(len(plane))] @ old_p.T
    pixel = raw[:, :2] / raw[:, 2, None]
    (mapped, valid) = project_points(pixel, new_camera['image_to_road_relative'])
    denominator = np.c_[pixel, np.ones(len(pixel))] @ np.array(
        new_camera['image_to_road_relative'])[2]
    if not valid.all() or np.any(denominator <= 1e-08):
        raise ValueError('Invalid or above-horizon ground transfer')
    (start, last) = np.split(mapped, 2)
    angle = np.arctan2(*(last - start)[:, ::-1].T)
    delta = (angle - poses[:, 2] + np.pi) % (2 * np.pi) - np.pi
    return np.column_stack([start, poses[:, 2] + delta])


def reference_errors(camera, references, split):
    groups = grouped_references(references, split=split) if references else []
    if not groups:
        return []
    k = np.array(camera['intrinsic_matrix'])
    vps = {
        'longitudinal': k @ np.array(camera['longitudinal_axis_camera']),
        'vertical': k @ np.array(camera['road_normal_camera']),
        'transverse': k @ np.array(camera['lateral_axis_camera'])
    }
    return [float(angular_errors([g['segment']], vps[g['axis']])[0]) for g in groups]
