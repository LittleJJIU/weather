"""Weather video reconstruction: pipeline.calibration."""
from copy import deepcopy
from pathlib import Path
import cv2
import numpy as np
from app.reconstruction.pipeline.inputs import read
from app.reconstruction.paths import CONFIG_ROOT
from app.reconstruction.camera_calibration import write_json
from app.reconstruction.references.evidence import DEFAULTS, load_annotations, load_config
from app.reconstruction.references.geometry import solve
from app.reconstruction.references.validation import evaluate
from app.reconstruction.coverage.ground_scope import load_scope


class NeedsEvidence(ValueError):
    """A numerical scene reconstruction cannot be justified by the available input."""


def clip_halfplane(polygon, line, minimum=0.0):
    polygon = np.asarray(polygon, float).reshape(-1, 2)
    result = []
    for (a, b) in zip(polygon, np.roll(polygon, -1, axis=0)):
        (va, vb) = (np.dot(np.r_[a, 1.0], line) - minimum, np.dot(np.r_[b, 1.0], line) - minimum)
        if va >= 0:
            result.append(a)
        if (va >= 0) != (vb >= 0):
            result.append(a + (b - a) * va / (va - vb))
    return np.asarray(result, float).reshape(-1, 2)


def playback_polygon(geometry, tracks, size, margin):
    (width, height) = size
    support = np.asarray(geometry['support_polygon_image_px'], float)
    points = [*support, *[r['tracker_bottom_center_px'] for t in tracks for r in t['samples']]]
    pad = np.array(size) * margin
    cloud = np.asarray(points, float)
    expanded = np.vstack([cloud + [x, y] for x in (-pad[0], pad[0]) for y in (-pad[1], pad[1])])
    polygon = cv2.convexHull(expanded.astype(np.float32)).reshape(-1, 2).astype(float)
    for line in ([1, 0, 0], [-1, 0, width - 1], [0, 1, 0], [0, -1, height - 1]):
        polygon = clip_halfplane(polygon, line)
    camera = geometry['camera']
    line = np.array(camera['road_normal_camera']) @ np.linalg.inv(camera['intrinsic_matrix'])
    observed = np.c_[support, np.ones(len(support))] @ line
    if np.any(observed <= 1e-06):
        raise NeedsEvidence(
            'Calibration support crosses the horizon; provide reliable reference lines')
    polygon = clip_halfplane(polygon, line, max(1e-05, float(np.min(observed)) * 0.1))
    if len(polygon) < 3 or cv2.contourArea(polygon.astype(np.float32)) < 16:
        raise NeedsEvidence('No finite supported ground region')
    return polygon.tolist()


def camera_from_references(annotations_path, config_path, source_hash, size, output):
    annotations = load_annotations(annotations_path, source_hash, size)
    if config_path:
        config = load_config(config_path, source_hash, size)
    else:
        origin = [size[0] * 0.5, size[1] * 0.85]
        (camera, _, _) = solve(annotations['references'], size, origin)
        rectangle = [[1.0, 1.0], [size[0] - 2.0, 1.0], [size[0] - 2.0, size[1] - 2.0],
                     [1.0, size[1] - 2.0]]
        line = np.array(camera['road_normal_camera']) @ np.linalg.inv(camera['intrinsic_matrix'])
        polygon = clip_halfplane(rectangle, line,
                                 max(0.0001,
                                     float(np.dot(np.r_[origin, 1.0], line)) * 0.25))
        config = {
            'source_sha256': source_hash,
            'frame_size_px': list(size),
            'road_horizontal': True,
            'road_polygon_image_px': polygon.tolist(),
            'road_origin_image_px': origin,
            'vertical_rectangles_image_px': [[0, 0, *size]],
            'settings': dict(DEFAULTS)
        }
    result = evaluate(annotations, config)
    camera = result['camera']
    fits = result['direction_fits']
    write_json(output / 'reference_result.json', result)
    write_json(output / 'reference_annotations.json', annotations)
    write_json(output / 'reference_config.json', config)
    return ({
        'camera': camera,
        'vp1': fits['longitudinal'],
        'vp2': {
            'point': camera['transverse_vanishing_point']
        },
        'support_polygon_image_px': config['road_polygon_image_px'],
        'checks': result['checks'],
        'relative_consistency_checks_passed': result['internal_checks_passed'],
        'calibration_type': 'reference_lines'
    }, None)


def resolve(tracking,
            preparation,
            output,
            *,
            calibration_run=None,
            annotations=None,
            reference_config=None,
            auto_config=None,
            strict=False):
    from app.reconstruction.camera_calibration import run as automatic_calibration
    size = [tracking[1]['source']['width'], tracking[1]['source']['height']]
    source_hash = tracking[1]['source']['sha256']
    inherited_scale = None
    if annotations:
        if calibration_run:
            raise ValueError('Choose reference annotations OR a frozen calibration, not both')
        output.mkdir(exist_ok=False)
        annotation_hash = read(annotations).get('source_sha256')
        if annotation_hash not in (source_hash, preparation['original_sha256']):
            raise NeedsEvidence('Reference annotations belong to a different source video')
        (geometry, _) = camera_from_references(annotations, reference_config, annotation_hash, size,
                                               output)
    elif calibration_run:
        output.mkdir(exist_ok=False)
        folder = Path(calibration_run).resolve()
        summary = read(folder / 'summary.json')
        bound_hashes = {source_hash, preparation['original_sha256']}
        if summary.get('source', {}).get('sha256') not in bound_hashes:
            raise NeedsEvidence(
                'Frozen calibration belongs to a different video; do not borrow another camera')
        geometry = read(folder / 'calibration.json')['calibration']
        geometry = deepcopy(geometry)
        inherited_scale = summary.get('scale_m_per_relative_unit')
        write_json(
            output / 'frozen_source.json', {
                'run':
                str(folder),
                'source_sha256':
                source_hash,
                'calibration_video_sha256':
                summary['source']['sha256'],
                'same_original_video_subwindow':
                summary['source']['sha256'] != source_hash,
                'assumption':
                'fixed camera and unchanged pixel coordinates within the same source video'
            })
    else:
        try:
            automatic_calibration(tracking[0],
                                  Path(auto_config or CONFIG_ROOT / 'camera_config.json'),
                                  True,
                                  output_dir=output)
            geometry = read(output / 'calibration.json')['calibration']
        except (ValueError, np.linalg.LinAlgError) as exc:
            raise NeedsEvidence(
                'Automatic camera calibration did not produce a usable camera. Detection/tracking was saved; provide --reference-annotations and optionally --reference-config. '
                + str(exc)) from exc
    checks = geometry.get('checks', {})
    passed = bool(geometry.get('relative_consistency_checks_passed'))
    if strict and (not passed):
        raise NeedsEvidence('Strict mode stopped: camera checks failed: ' +
                            ', '.join((k for (k, v) in checks.items() if not v)))
    return (geometry, inherited_scale)


def make_scope(geometry, tracks, size, video_hash, output, margin):
    config = {
        'schema_version': 1,
        'source_video_sha256': video_hash,
        'frame_size_px': list(size),
        'assumption': 'same_locally_planar_ground_as_existing_calibration',
        'playback_polygon_image_px': playback_polygon(geometry, tracks, size, margin),
        'texture_exclusion_rectangles_image_px': []
    }
    write_json(output / 'scope_config.json', config)
    return load_scope(output / 'scope_config.json', video_hash, size, geometry)
