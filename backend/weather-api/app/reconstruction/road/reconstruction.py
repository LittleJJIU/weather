"""Weather video reconstruction: road.reconstruction."""
from app.reconstruction.paths import CONFIG_ROOT
import json
from pathlib import Path
import cv2
import numpy as np
from app.reconstruction.camera_calibration import write_json
from app.reconstruction.road.geometry import make_grid, coverage, rectangles
from app.reconstruction.road.evidence import visible_ground, temporal_masks, select_markings

CONFIG_PATH = CONFIG_ROOT / 'road/config.json'


def load_config(path=None):
    config = json.loads(CONFIG_PATH.read_text('utf8'))
    supplied = json.loads(Path(path).read_text('utf8')) if path else {}
    if not isinstance(supplied, dict) or set(supplied) - set(config):
        raise ValueError('Unknown road-layer configuration')
    config.update(supplied)
    bounds = {
        'sample_frames': (3, 24),
        'minimum_observations': (2, 24),
        'minimum_agreement': (0.5, 1),
        'grid_resolution_m': (0.05, 0.5),
        'max_grid_side': (128, 2048),
        'surface_margin_m': (0, 2),
        'surface_closing_m': (0, 3),
        'marking_near_traffic_m': (1, 8),
        'minimum_marking_length_m': (0.2, 2),
        'maximum_marking_length_m': (3, 50),
        'maximum_marking_width_m': (0.15, 1),
        'minimum_marking_aspect': (2, 8),
        'maximum_axis_error_degrees': (5, 30),
        'maximum_markings': (1, 1000)
    }
    bounds.update(minimum_series_support=(1, 5), series_distance_m=(3, 20))
    bounds.update(layout_enabled=(0, 1),
                  corridor_closing_m=(1, 8),
                  corridor_smoothing_m=(0.1, 1.5),
                  maximum_filled_hole_m2=(0, 200),
                  roadside_width_m=(0.5, 3.5),
                  roadside_vehicle_clearance_m=(0.3, 2))
    for (key, (low, high)) in bounds.items():
        value = config[key]
        if type(value) not in (int, float) or not np.isfinite(value) or (not low <= value <= high):
            raise ValueError('Invalid road-layer setting: ' + key)
    for key in ('sample_frames', 'minimum_observations', 'max_grid_side', 'maximum_markings',
                'minimum_series_support', 'layout_enabled'):
        if type(config[key]) is not int:
            raise ValueError('Expected integer road-layer setting: ' + key)
    if config['minimum_observations'] > config['sample_frames']:
        raise ValueError('Road evidence needs more sampled frames')
    return config


def reconstruct(context, output, config=None):
    config = load_config(config)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=False)
    scenario = context['scenario']
    grid = make_grid(scenario, config)
    traffic = coverage(scenario, grid, config)
    camera = context['calibration']['camera']
    scale = context['summary']['scale_m_per_relative_unit']
    scope = context.get('ground_scope')
    support = scope['playback_polygon_image_px'] if scope else context['calibration'][
        'support_polygon_image_px']
    exclusions = scope.get('texture_exclusion_rectangles_image_px', []) if scope else []
    transform = np.asarray(grid['world_to_grid']) @ np.diag([scale, scale, 1.0]) @ np.asarray(
        camera['image_to_road_relative'])
    repeat = set(scenario['metadata'].get('repeat_frame_indices', []))
    available = [i for i in range(scenario['length']) if i not in repeat]
    indices = [
        available[i] for i in np.unique(
            np.linspace(0,
                        len(available) -
                        1, min(len(available), config['sample_frames'])).round().astype(int))
    ] if available else []
    (frames, visibility, decoded, fallbacks) = ([], [], [], [])
    capture = cv2.VideoCapture(str(context['video']))
    try:
        for index in indices:
            capture.set(cv2.CAP_PROP_POS_FRAMES, index)
            (ok, frame) = capture.read()
            if not ok:
                fallbacks.append('frame_unavailable:' + str(index))
                continue
            frames.append(frame)
            visibility.append(
                visible_ground(frame.shape, support, scenario, index, camera, scale, exclusions))
            decoded.append(index)
    finally:
        capture.release()
    (markings, diagnostics) = ([], {'components': 0, 'rejected': {}, 'accepted': 0})
    if len(frames) >= config['minimum_observations']:
        (masks, seen, hits) = temporal_masks(frames, visibility, config)
        (markings, diagnostics) = select_markings(masks, transform, grid, traffic, scenario, config)
    else:
        fallbacks.append('insufficient_unoccluded_temporal_evidence')
    (height, width) = traffic.shape
    overview = np.full((height, width, 3), (134, 130, 126), np.uint8)
    overview[traffic != 0] = (76, 71, 66)
    model = {
        'schema_version': 1,
        'mode': 'neutral_auto',
        'grid': grid,
        'surface_kind': 'observed_traffic_envelope',
        'surface_rectangles_m': rectangles(traffic, grid),
        'markings': [],
        'physical_road_boundaries_reconstructed': False,
        'lane_topology_reconstructed': False,
        'legal_directions_inferred': False,
        'metric_calibration_validated': False,
        'vehicle_states_modified': False
    }
    if config['layout_enabled']:
        from app.reconstruction.road.layout import build_layout
        (layout, overview) = build_layout(traffic, grid, markings, frames, visibility, transform,
                                          config)
        model['schema_version'] = 2
        model['observed_traffic_rectangles_m'] = model['surface_rectangles_m']
        model['surface_rectangles_m'] = layout.pop('surface_rectangles_m')
        model['layout'] = layout
        model['surface_kind'] = 'continuous_display_corridor_estimate'
    image = cv2.imread(str(context['background']))
    if image is None and frames:
        image = frames[0].copy()
    for marking in markings:
        local = marking.pop('local_mask')
        (x, y, w, h) = marking['raster_bounds']
        full = np.zeros(traffic.shape, np.uint8)
        full[y:y + h, x:x + w] = local
        marking['rectangles_m'] = rectangles(local, grid, (x, y))
        model['markings'].append(marking)
        overview[full != 0] = (222, 226, 229) if marking['color'] == 'white' else (65, 188, 218)
        if image is not None:
            p = np.c_[marking['contour_world_m'], np.ones(len(marking['contour_world_m']))]
            projected = p @ np.linalg.inv(
                np.diag([scale, scale, 1.0]) @ np.asarray(camera['image_to_road_relative'])).T
            if np.all(np.abs(projected[:, 2]) > 1e-08):
                contour = np.rint(projected[:, :2] / projected[:, 2:3]).astype(np.int32)
                cv2.polylines(image, [contour], True, (60, 240, 100), 1, cv2.LINE_AA)
    status = 'paint_fragments_estimated' if markings else 'neutral_surface_only'
    summary = {
        'status': status,
        'automatic': True,
        'manual_annotations_required': False,
        'source_video_sha256': context['summary']['source']['sha256'],
        'sampled_frame_indices': decoded,
        'sampled_times_seconds': [float(scenario['metadata']['ts'][i]) for i in decoded],
        'temporal_sampling_independence_verified': False,
        'evidence_rule':
        'visible pixels only; minimum observations and temporal agreement; geometry and local motion-axis filters',
        'diagnostics': diagnostics,
        'fallback_reasons': fallbacks,
        'surface_area_estimate_m2': float(np.count_nonzero(traffic) * grid['resolution_m']**2),
        'vehicle_states_modified': False,
        'physical_boundaries_reconstructed': False,
        'lane_topology_reconstructed': False,
        'metric_calibration_validated': False
    }
    if 'layout' in model:
        summary['layout'] = {
            k: v
            for (k, v) in model['layout'].items() if k not in ('context_layers', 'vegetation')
        }
        summary['layout']['vegetation_symbols'] = len(model['layout']['vegetation'])
    write_json(output / 'model.json', model)
    write_json(output / 'config.json', config)
    write_json(output / 'summary.json', summary)
    cv2.imwrite(str(output / 'overview.png'), overview)
    if image is not None:
        cv2.putText(image, 'AUTO paint candidates | green: retained | no manual annotations',
                    (12, 28), cv2.FONT_HERSHEY_SIMPLEX, 0.6, (60, 240, 100), 2, cv2.LINE_AA)
        cv2.imwrite(str(output / 'diagnostic_image.jpg'), image)
    surface = np.dstack([overview, np.full(overview.shape[:2], 255, np.uint8)])
    metadata = {
        'mode':
        'neutral_auto',
        'bounds_m':
        grid['bounds_m'],
        'resolution_m':
        grid['resolution_m'],
        'image_to_texture':
        transform.tolist(),
        'texture_size_px': [width, height],
        'is_road_boundary':
        False,
        'road_geometry_reconstructed':
        False,
        'road_layer_status':
        status,
        'paint_fragment_count':
        len(markings),
        'interpretation':
        'neutral geometry from observed traffic footprints and temporal paint evidence; no video texture, curb or lane semantics'
    }
    metadata['context_is_schematic'] = bool(config['layout_enabled'])
    return (model, surface, metadata)
