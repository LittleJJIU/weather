"""Weather video reconstruction: orientation.stability."""
from copy import deepcopy
import numpy as np
from app.reconstruction.orientation.fitting import axis_delta
from app.reconstruction.scale.box_projection import fit_boxes
from app.reconstruction.scale.geometry import camera_projection
from app.reconstruction.scale.box_alignment import measure_replay


def stabilize(vehicle, group, camera, scale, box_config, config):
    result = deepcopy(vehicle)
    rows = group['rows']
    valid = [s for s in vehicle['states'] if s]
    source = np.array([s['heading_rad'] for s in valid])
    heading = float(source[0] + np.median(axis_delta(source, source[0])))
    initial = np.array([r['pose_relative'] for r in rows])
    initial[:, 2] = heading
    dimensions = np.tile(vehicle['dimensions_m_wlh'], (len(rows), 1))
    observed = np.array([r['box'] for r in rows])
    (fitted, _, _) = fit_boxes(initial, dimensions, observed, scale, camera_projection(camera),
                               box_config, np.ones(len(rows), bool))
    center = np.median(fitted[:, :2], axis=0)
    for state in result['states']:
        if state:
            state.update(center_road_relative=center.tolist(),
                         position_m=(center * scale).tolist(),
                         heading_rad=heading,
                         velocity_mps=[0.0, 0.0],
                         heading_status='image_confirmed_stationary_prior_axis',
                         orientation_front_rear_ambiguous=True)
    before = measure_replay([vehicle], [group], camera, scale)
    after = measure_replay([result], [group], camera, scale)
    enough_geometry = after['all_projections_valid'] and after[
        'median_vehicle_size_log_error'] <= before['median_vehicle_size_log_error'] + config[
            'maximum_size_log_error_increase']
    report = {
        'applied': bool(enough_geometry),
        'axis_role_identified': False,
        'before': before,
        'after': after
    }
    if not enough_geometry:
        result = deepcopy(vehicle)
    result['static_stabilization'] = report
    return result
