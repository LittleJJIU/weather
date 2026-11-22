"""Weather video reconstruction: pipeline.inputs."""
import json
from pathlib import Path
import re
import shutil
import cv2
import numpy as np
from app.reconstruction.paths import PROJECT_ROOT as ROOT
from app.reconstruction.camera_calibration import write_json
from app.reconstruction.timing import frame_mapping
from app.reconstruction.media import DiagnosticWriter, ffmpeg, load_timeline, probe_video, sha256


def read(path):
    return json.loads(Path(path).read_text(encoding='utf-8-sig'))


def file_reference(path):
    path = Path(path).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def decode_timestamps(video):
    (result, log) = ffmpeg([
        '-protocol_whitelist', 'file,pipe', '-threads', '1', '-filter_threads', '1', '-i',
        str(video), '-map', '0:v:0', '-an', '-sn', '-dn', '-vf', 'showinfo', '-vsync', '0', '-f',
        'null', '-'
    ],
                           timeout=60)
    pairs = [
        (int(i), float(t))
        for (i, t) in re.findall('\\bn:\\s*(\\d+)\\s+pts:\\s*-?\\d+\\s+pts_time:(-?[0-9.]+)', log)
    ]
    if result.returncode or len(pairs) < 2 or [i for (i, _) in pairs] != list(range(len(pairs))):
        raise ValueError('Cannot decode a continuous source timestamp sequence')
    return np.array([t - pairs[0][1] for (_, t) in pairs])


def convert_holds(video, target, original, original_hash, start):
    """Reuse the existing exact-grid hold policy, rejecting unsupported VFR timing."""
    timestamps = decode_timestamps(video)
    mapping = None
    fps = None
    for rate in (24, 25, 30, 50, 60):
        try:
            mapping = frame_mapping(timestamps, rate)
            fps = rate
            break
        except ValueError:
            continue
    if mapping is None:
        raise ValueError(
            'VFR timestamps cannot be preserved within 1ms on a supported grid; no frames were dropped. Use a shorter CFR source.'
        )
    capture = cv2.VideoCapture(str(video))
    writer = None
    try:
        (width, height) = (int(capture.get(3)), int(capture.get(4)))
        if width % 2 or height % 2:
            raise ValueError(
                'Even image dimensions are required; source pixels will not be silently resized')
        writer = DiagnosticWriter(target, (width, height), fps)
        previous = -1
        image = None
        entries = []
        for (index, source) in enumerate(mapping.tolist()):
            repeated = source == previous
            if not repeated:
                (ok, image) = capture.read()
                if not ok:
                    raise ValueError('VFR source ended before its declared timestamps')
            writer.write(image)
            entries.append({
                'index': index,
                'pts': index / fps,
                'captured_at': float(timestamps[source]),
                'source_id': source,
                'repeated': repeated,
                'padded': False
            })
            previous = source
        if capture.read()[0]:
            raise ValueError('Unaccounted source frames after CFR preparation')
    finally:
        capture.release()
        if writer is not None:
            writer.close()
    manifest = {
        'video_path': target.name,
        'frame_count': len(mapping),
        'frame_size': [width, height],
        'capture_independence_verified': False,
        'timing_basis': 'source_pts_with_explicit_cfr_holds',
        'original_video': file_reference(original),
        'original_sha256': original_hash,
        'requested_window_start_seconds': start,
        'frame_map': entries
    }
    write_json(target.with_suffix('.json'), manifest)
    return probe_video(target)


def prepare(video, folder, start=0.0, duration=30.0):
    original = Path(video).expanduser().resolve()
    if not original.is_file() or original.suffix.lower() not in ('.mp4', '.mov', '.mkv', '.avi',
                                                                 '.m4v'):
        raise ValueError('Provide an existing local MP4/MOV/MKV/AVI/M4V video')
    if not np.isfinite([start, duration]).all() or start < 0 or (not 0.2 <= duration <= 30):
        raise ValueError('start must be >=0; selected duration must be 0.2..30 seconds')
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    digest = sha256(original)
    target = folder / 'source.mp4'
    info = None
    try:
        info = probe_video(original)
    except ValueError:
        pass
    original_info = info
    sidecar = None
    if original_info is not None:
        (_, sidecar) = load_timeline(original, original_info)
    elif original.with_suffix('.json').exists():
        raise ValueError(
            'A manifest accompanies a video outside the bounded CFR input format. Prepare a <=30 second CFR clip with matching capture metadata first.'
        )
    full_source = info is not None and start == 0 and (info['duration_seconds'] <= duration + 0.001)
    if full_source and original.suffix.lower() == '.mp4':
        shutil.copyfile(original, target)
        if sidecar:
            manifest = read(sidecar)
            manifest['video_path'] = target.name
            write_json(target.with_suffix('.json'), manifest)
            shutil.copyfile(sidecar, folder / 'original_manifest.json')
    else:
        window = folder / 'window.mp4'
        (result, log) = ffmpeg([
            '-y', '-protocol_whitelist', 'file,pipe', '-threads', '1', '-filter_threads', '1',
            '-ss',
            str(start), '-i',
            str(original), '-t',
            str(duration), '-map', '0:v:0', '-an', '-sn', '-dn', '-vsync', '0', '-c:v', 'libx264',
            '-crf', '18', '-preset', 'fast', '-pix_fmt', 'yuv420p',
            str(window)
        ],
                               timeout=60)
        if result.returncode:
            raise ValueError('Cannot prepare selected video window: ' + log[-500:])
        try:
            info = probe_video(window)
            shutil.copyfile(window, target)
        except ValueError:
            info = convert_holds(window, target, original, digest, start)
        if sidecar:
            positions = [
                i for (i, t) in enumerate(original_info['timestamps'])
                if start - 0.0001 <= t < start + duration - 0.0001
            ]
            if len(positions) != info['frame_count'] or abs(info['fps'] -
                                                            original_info['fps']) > 1e-05:
                raise ValueError(
                    'Trimmed evidence no longer aligns with its capture manifest; no inference was performed'
                )
            manifest = read(sidecar)
            entries = manifest['frame_map']
            manifest['frame_map'] = [{
                **entries[source], 'index': i,
                'pts': i / info['fps']
            } for (i, source) in enumerate(positions)]
            manifest.update({'video_path': target.name, 'frame_count': len(positions)})
            write_json(target.with_suffix('.json'), manifest)
            shutil.copyfile(sidecar, folder / 'original_manifest.json')
    checked = probe_video(target)
    if checked['width'] % 2 or checked['height'] % 2:
        raise ValueError(
            'Even image dimensions are required; source pixels will not be silently resized')
    load_timeline(target, checked)
    if sha256(original) != digest:
        raise ValueError('Original video changed during preparation')
    result = {
        'original_video':
        file_reference(original),
        'original_sha256':
        digest,
        'prepared_video':
        file_reference(target),
        'prepared_sha256':
        sha256(target),
        'requested_start_seconds':
        start,
        'requested_duration_seconds':
        duration,
        'selected_duration_seconds':
        checked['duration_seconds'],
        'full_source_selected':
        full_source,
        'frame_size_px': [checked['width'], checked['height']],
        'frames':
        checked['frame_count'],
        'fps':
        checked['fps'],
        'source_manifest_sha256':
        sha256(sidecar) if sidecar else None,
        'original_unchanged':
        True,
        'capture_independence_verified':
        False if not sidecar else read(sidecar).get('capture_independence_verified', True)
    }
    write_json(folder / 'preparation.json', result)
    return (target, result)


def validate_tracking(folder, video):
    """Explicit cache reuse requires the identical full prepared-video content."""
    from app.reconstruction.camera_calibration import load_inputs
    loaded = load_inputs(Path(folder).resolve())
    summary = loaded[1]
    if summary['source']['sha256'] != sha256(video):
        raise ValueError('Tracking cache belongs to a different video/window')
    (timeline, _) = load_timeline(video, probe_video(video))
    keys = ('frame_index', 'video_time_seconds', 'capture_time_seconds', 'source_id', 'repeated',
            'padded', 'timing_basis')
    if [{k: r[k] for k in keys} for r in loaded[3]] != [{k: r[k] for k in keys} for r in timeline]:
        raise ValueError('Tracking cache capture timeline differs from prepared input')
    return loaded
