"""Weather video reconstruction: replay.diagnostics."""
import numpy as np
from app.reconstruction.replay.refinement import angle_difference


def motion_metrics(vehicles, timeline):
    (angular_changes, accelerations, starts, internal_gaps) = ([], [], 0, 0)
    for vehicle in vehicles:
        states = vehicle['states']
        starts += sum(
            (s is not None and (i == 0 or states[i - 1] is None) for (i, s) in enumerate(states)))
        valid = [i for (i, s) in enumerate(states) if s is not None]
        internal_gaps += sum((b > a + 1 for (a, b) in zip(valid, valid[1:])))
        independent = [
            s for (i, s) in enumerate(states)
            if s and (not timeline[i]['repeated']) and (not timeline[i]['padded'])
        ]
        for (a, b) in zip(independent, independent[1:]):
            dt = b['video_time_seconds'] - a['video_time_seconds']
            if dt <= 0.2:
                angular_changes.append(
                    abs(float(angle_difference(b['heading_rad'], a['heading_rad']))) * 180 / np.pi)
        for (a, b, c) in zip(independent, independent[1:], independent[2:]):
            (dt1, dt2) = (b['video_time_seconds'] - a['video_time_seconds'],
                          c['video_time_seconds'] - b['video_time_seconds'])
            if max(dt1, dt2) <= 0.2:
                va = (np.array(b['position_m']) - a['position_m']) / dt1
                vb = (np.array(c['position_m']) - b['position_m']) / dt2
                accelerations.append(float(np.linalg.norm(vb - va) * 2 / (dt1 + dt2)))
    return {
        'display_start_events': starts,
        'internal_visibility_gaps': internal_gaps,
        'heading_step_degrees_p95':
        float(np.percentile(angular_changes, 95)) if angular_changes else 0.0,
        'position_acceleration_mps2_p95':
        float(np.percentile(accelerations, 95)) if accelerations else 0.0,
        'note': 'Temporal smoothness only; smaller is not proof of trajectory accuracy.'
    }
