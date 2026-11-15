"""Weather video reconstruction: replay.scenario."""
import numpy as np


def make_scenario(vehicles, timeline, scenario_id, scale):
    count = len(timeline)
    tracks = {}
    for vehicle in vehicles:
        ident = str(vehicle['track_id'])
        dimensions = vehicle['dimensions_m_wlh']
        state = {
            'position': np.zeros((count, 3)),
            'heading': np.zeros(count),
            'velocity': np.zeros((count, 2)),
            'valid': np.zeros(count, dtype=bool),
            'width': np.zeros(count),
            'length': np.zeros(count),
            'height': np.zeros(count)
        }
        for (i, row) in enumerate(vehicle['states']):
            if row is None:
                continue
            state['valid'][i] = True
            state['position'][i] = [*row['position_m'], dimensions[2] / 2]
            state['heading'][i] = row['heading_rad']
            state['velocity'][i] = row['velocity_mps']
            for (key, value) in zip(('width', 'length', 'height'), dimensions):
                state[key][i] = value
        if not np.any(state['valid']):
            continue
        tracks[ident] = {
            'type': 'VEHICLE',
            'state': state,
            'metadata': {
                'type': 'VEHICLE',
                'object_id': ident,
                'track_length': count,
                'dimensions_fixed': True,
                'source': 'weather_video_tracking'
            }
        }
    if not tracks:
        raise ValueError('No supported trajectory can be replayed')
    return {
        'id': scenario_id,
        'version': 'weather_event_reconstruction_v1',
        'length': count,
        'metadata': {
            'ts':
            np.asarray([r['video_time_seconds'] for r in timeline]),
            'metadrive_processed':
            False,
            'coordinate':
            'metadrive',
            'metric_calibration_validated':
            False,
            'scale_m_per_relative_unit':
            float(scale),
            'heading_assumption':
            'motion direction equals body heading; no reversing',
            'map_status':
            'unreconstructed; no invented lanes or legal directions',
            'playback_adapter':
            'BaseEnv with a dedicated fixed-size replay manager; not ScenarioOnlineEnv'
        },
        'tracks': tracks,
        'map_features': {},
        'dynamic_map_states': {}
    }
