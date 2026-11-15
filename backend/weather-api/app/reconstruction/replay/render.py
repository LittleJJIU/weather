"""Weather video reconstruction: replay.render."""
import cv2
import numpy as np
from app.reconstruction.calibration.render import add_footer
from app.reconstruction.scale.geometry import camera_projection
from app.reconstruction.scale.render import EDGES, text
from app.reconstruction.replay.trajectory import project_box


def color(ident):
    return ((80, 210, 250), (230, 180, 70), (180, 100, 240), (100, 230, 110))[int(ident) % 4]


def combined_frame(source, native, actors, vehicles, camera, scale, index, time):
    image = source.copy()
    projection = camera_projection(camera)
    count = 0
    for actor in actors:
        ident = actor['track_id']
        state = vehicles[ident]['states'][index]
        corners = project_box(
            np.asarray(actor['position_m']) / scale,
            np.asarray(actor['dimensions_m_wlh']) / scale, actor['heading_rad'], projection)
        pixels = np.rint(corners).astype(int)
        shade = color(ident)
        for (a, b) in EDGES:
            if state['provenance'] == 'short_gap_interpolation':
                for fraction in np.arange(0.0, 1.0, 0.25):
                    p = np.rint(pixels[a] + (pixels[b] - pixels[a]) * fraction).astype(int)
                    q = np.rint(pixels[a] + (pixels[b] - pixels[a]) * (fraction + 0.12)).astype(int)
                    cv2.line(image, tuple(p), tuple(q), shade, 1, cv2.LINE_AA)
            else:
                cv2.line(image, tuple(pixels[a]), tuple(pixels[b]), shade, 2, cv2.LINE_AA)
        tail = np.rint(corners[4:6].mean(axis=0)).astype(int)
        front = np.rint(corners[6:8].mean(axis=0)).astype(int)
        cv2.arrowedLine(image, tuple(tail), tuple(front), shade, 2, cv2.LINE_AA, tipLength=0.2)
        location = tuple(np.rint(corners.min(axis=0) + [0, -6]).astype(int))
        label = state['provenance'].replace('tracker_', '').replace('short_gap_', '')
        text(image, f'#{ident} {label}', location, shade, 0.44)
        count += 1
    text(image, f'FIXED SIZE | motion heading | {count} supported vehicles', (12, 24), scale=0.55)
    native = native.copy()
    text(native, 'METADRIVE: actual fixed-size actors', (12, 24), scale=0.55)
    text(native, 'Diagnostic ground only; lanes not reconstructed', (12, 48), scale=0.49)
    for (i, actor) in enumerate(actors):
        text(native, f"#{actor['track_id']} heading {np.degrees(actor['heading_rad']):.1f} deg",
             (12, 74 + 23 * i), color(actor['track_id']), 0.48)
    return add_footer(np.hstack([image, cv2.resize(native, (960, image.shape[0]))]), [
        f'frame {index:04d} | video {time:.3f}s | source projections use actual MetaDrive actor read-back',
        'Experimental metric scale, not validated. Kinematic replay only: no collision physics or inferred legal directions.'
    ])
