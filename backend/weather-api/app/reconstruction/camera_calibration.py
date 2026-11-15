"""Bounded road-plane calibration and reconstruction data interchange."""
import json
import math
from pathlib import Path
import numpy as np
from app.reconstruction.paths import CONFIG_ROOT, PROJECT_ROOT as ROOT
from app.reconstruction.paths import project_path
from app.reconstruction.media import sha256
from app.reconstruction.calibration.analysis import DEFAULTS, solve_relative_geometry
from app.reconstruction.calibration.features import extract_features


def serializable(value):
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, dict):
        return {str(k): serializable(v) for (k, v) in value.items()}
    if isinstance(value, (list, tuple)):
        return [serializable(v) for v in value]
    return value


def write_json(path, value):
    with path.open('x', encoding='utf-8') as handle:
        json.dump(serializable(value), handle, ensure_ascii=False, indent=2, allow_nan=False)


def load_config(path):
    supplied = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(supplied, dict) or set(supplied) - set(DEFAULTS):
        raise ValueError('Unknown calibration configuration fields')
    config = {**DEFAULTS, **supplied}
    if not isinstance(config['image_y_range'], list) or len(config['image_y_range']) != 2:
        raise ValueError('image_y_range must contain two normalized image coordinates')
    for (key, value) in config.items():
        if key != 'image_y_range' and isinstance(value, (list, dict)):
            raise ValueError(f'Calibration setting must be a number: {key}')
        values = value if isinstance(value, list) else [value]
        if not all((type(v) in (int, float) and math.isfinite(v) for v in values)):
            raise ValueError(f'Invalid numeric calibration setting: {key}')
    if not (0 < config['confidence'] <= 1 and 0.1 <= config['vp_threshold_degrees'] <= 5 and
            (0 < config['min_parallel_vehicle_fraction'] <= 1) and
            (len(config['image_y_range']) == 2) and
            (0 <= config['image_y_range'][0] < config['image_y_range'][1] <= 1) and
            (1 <= config['foreground_difference'] <= 100) and
            (config['min_klt_displacement_px'] > 0) and
            (config['min_track_displacement_px'] > 0) and
            (config['max_background_drift_px'] > 0) and
            (config['max_focal_subset_relative_spread'] > 0)):
        raise ValueError('Calibration thresholds are out of range')
    for (name, lower, upper) in [('min_track_observations', 3, 500),
                                 ('min_motion_segments_per_vehicle', 3, 150),
                                 ('stability_subsets', 10, 80)]:
        if type(config[name]) is not int or not lower <= config[name] <= upper:
            raise ValueError(f'Invalid integer calibration setting: {name}')
    return config


def load_inputs(run_path):
    candidates = [Path(run_path)]
    for directory in candidates:
        if directory is None or not directory.is_dir():
            continue
        summary_path = directory / 'summary.json'
        if not summary_path.is_file():
            continue
        summary = json.loads(summary_path.read_text(encoding='utf-8'))
        if summary.get('stage') != 1 or summary.get('status') != 'completed' or (not summary.get(
                'coverage', {}).get('full_clip')):
            continue
        video = project_path(summary['source']['video'])
        if not video.is_relative_to(ROOT) or not video.is_file() or sha256(
                video) != summary['source']['sha256']:
            raise ValueError('Stage 1 video is missing or its content changed')
        rows = [
            json.loads(line)
            for line in (directory / 'frames.jsonl').read_text(encoding='utf-8').splitlines()
        ]
        if len(rows) != summary['source']['frame_count'] or [r['frame_index'] for r in rows
                                                             ] != list(range(len(rows))):
            raise ValueError('Stage 1 observations do not cover the declared source frames')
        if any(
            (b['video_time_seconds'] <= a['video_time_seconds'] for (a, b) in zip(rows, rows[1:]))):
            raise ValueError('Stage 1 video timestamps are not strictly increasing')
        tracks = json.loads((directory / 'tracks.json').read_text(encoding='utf-8'))
        if tracks['source_sha256'] != summary['source']['sha256']:
            raise ValueError('Stage 1 tracks reference a different video')
        if summary['source'].get('manifest_sha256'):
            if sha256(video.with_suffix('.json')) != summary['source']['manifest_sha256']:
                raise ValueError('The original evidence manifest changed')
        return (directory, summary, video, rows, tracks['tracks'])
    raise ValueError(
        'A completed full-clip Stage 1 run is required; partial smoke tests are excluded')


def run(run_path, config_path=None, skip_video=True, *, output_dir):
    """Estimate geometry using the reviewed v2 numerical method; never search past runs."""
    (directory, summary, video, timeline, tracks) = load_inputs(Path(run_path))
    config = load_config(Path(config_path or CONFIG_ROOT / 'camera_config.json'))
    size = (summary['source']['width'], summary['source']['height'])
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=False)
    features = extract_features(video, timeline, tracks, size, config)
    geometry = solve_relative_geometry(features, size, config)
    write_json(output / 'calibration.json', {'calibration': geometry})
    write_json(output / 'feature_statistics.json', features['statistics'])
    write_json(
        output / 'summary.json', {
            'source': summary['source'],
            'configuration': config,
            'checks': geometry['checks'],
            'metric_calibration_validated': False
        })
    return output
