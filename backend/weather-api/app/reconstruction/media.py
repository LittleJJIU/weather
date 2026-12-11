"""Weather video reconstruction: media."""
import hashlib
import json
import math
import re
import subprocess
from pathlib import Path
import cv2
import imageio_ffmpeg
import numpy as np


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def ffmpeg(arguments, timeout=20):
    result = subprocess.run(
        [imageio_ffmpeg.get_ffmpeg_exe(), '-nostdin', '-hide_banner', *arguments],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
        timeout=timeout,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    return (result, result.stderr.decode('utf-8', errors='replace'))


def probe_video(path, max_seconds=30):
    (_, text) = ffmpeg(['-protocol_whitelist', 'file,pipe', '-i', str(path)])
    duration = re.search('Duration:\\s*(\\d+):(\\d+):(\\d+(?:\\.\\d+)?)', text)
    stream = next((line for line in text.splitlines() if 'Video:' in line), '')
    size = re.search('\\b(\\d{2,5})x(\\d{2,5})\\b', stream)
    rate = re.search('\\b(\\d+(?:\\.\\d+)?) fps\\b', stream)
    if not duration or not size or (not rate):
        raise ValueError('Cannot read video duration, image size or frame rate')
    (hours, minutes, seconds) = map(float, duration.groups())
    seconds += hours * 3600 + minutes * 60
    (width, height) = map(int, size.groups())
    fps = float(rate[1])
    if not 0 < seconds <= max_seconds or not 0 < fps <= 120 or width * height > 9000000:
        raise ValueError('Stage 1 accepts a short video within configured duration/size limits')
    (result, text) = ffmpeg([
        '-protocol_whitelist', 'file,pipe', '-threads', '1', '-filter_threads', '1', '-i',
        str(path), '-map', '0:v:0', '-an', '-sn', '-dn', '-vf', 'showinfo', '-vsync', '0', '-f',
        'null', '-'
    ])
    pairs = [
        (int(index), float(stamp))
        for (index,
             stamp) in re.findall('\\bn:\\s*(\\d+)\\s+pts:\\s*-?\\d+\\s+pts_time:(-?[0-9.]+)', text)
    ]
    if result.returncode or not pairs or [p[0] for p in pairs] != list(range(len(pairs))):
        raise ValueError('Video frame timestamps could not be decoded completely')
    times = [stamp for (_, stamp) in pairs]
    if any((not math.isfinite(t) for t in times)) or any(
        (b <= a for (a, b) in zip(times, times[1:]))):
        raise ValueError('Video timestamps are not strictly increasing')
    relative = [t - times[0] for t in times]
    # Container averages can include an inaccurate final sample duration (for
    # example 30.09 fps for an otherwise exact 30 fps stream). Use decoded PTS
    # to recover the cadence, but still check every frame for variable timing.
    if len(relative) > 1:
        fps = (len(relative) - 1) / relative[-1]
        if not 0 < fps <= 120:
            raise ValueError('Decoded video frame rate exceeds configured limits')
    if any((abs(t - index / fps) > 0.001 for (index, t) in enumerate(relative))):
        raise ValueError('Variable-frame-rate input requires a timestamp-preserving writer')
    return {
        'width': width,
        'height': height,
        'fps': fps,
        'duration_seconds': len(times) / fps,
        'frame_count': len(times),
        'timestamps': relative
    }


def frame_timeline(info, manifest=None):
    times = info['timestamps']
    if manifest is None:
        return [{
            'frame_index': i,
            'video_time_seconds': t,
            'capture_time_seconds': None,
            'source_id': None,
            'repeated': False,
            'padded': False,
            'timing_basis': 'video_pts_repetition_unknown'
        } for (i, t) in enumerate(times)]
    entries = manifest.get('frame_map')
    if not isinstance(entries, list) or len(entries) != len(times) or manifest.get(
            'frame_count') != len(times) or (manifest.get('frame_size')
                                             != [info['width'], info['height']]):
        raise ValueError('Evidence manifest size/frame count does not match the video')
    captures = [e.get('captured_at') for e in entries]
    if any((type(t) not in (float, int) or not math.isfinite(t) for t in captures)):
        raise ValueError('Invalid capture timestamps in evidence manifest')
    origin = captures[0]
    (timeline, last_capture) = ([], None)
    for (i, (entry, timestamp, captured)) in enumerate(zip(entries, times, captures)):
        pts = entry.get('pts')
        if entry.get('index') != i or type(pts) not in (float, int) or (not math.isfinite(pts)) or (
                abs(pts - timestamp) > 0.001):
            raise ValueError('Evidence manifest frame indices/PTS do not match the video')
        (repeated, padded) = (bool(entry.get('repeated')), bool(entry.get('padded')))
        if not repeated and (not padded):
            if last_capture is not None and captured <= last_capture:
                raise ValueError('Independent capture timestamps must increase')
            last_capture = captured
        timeline.append({
            'frame_index':
            i,
            'video_time_seconds':
            timestamp,
            'capture_time_seconds':
            round(captured - origin, 6),
            'source_id':
            entry.get('source_id'),
            'repeated':
            repeated,
            'padded':
            padded,
            'timing_basis':
            manifest.get('timing_basis', 'video_pts_and_relative_capture_metadata')
        })
    return timeline


def load_timeline(video, info):
    sidecar = video.with_suffix('.json')
    if not sidecar.exists():
        return (frame_timeline(info), None)
    if sidecar.is_symlink() or sidecar.stat().st_size > 4 * 1024 * 1024:
        raise ValueError('Invalid evidence manifest')
    manifest = json.loads(sidecar.read_text(encoding='utf-8'))
    if not isinstance(manifest, dict) or Path(manifest.get('video_path', '')).name != video.name:
        raise ValueError('Evidence manifest references a different video')
    return (frame_timeline(info, manifest), sidecar)


class DiagnosticWriter:

    def __init__(self, path, size, fps):
        self.writer = imageio_ffmpeg.write_frames(
            str(path),
            size,
            fps=fps,
            codec='libx264',
            pix_fmt_in='bgr24',
            pix_fmt_out='yuv420p',
            macro_block_size=2,
            quality=None,
            ffmpeg_log_level='error',
            output_params=['-crf', '18', '-preset', 'fast', '-threads', '1'])
        self.writer.send(None)

    def write(self, frame):
        self.writer.send(np.ascontiguousarray(frame))

    def close(self):
        self.writer.close()


def make_preview(frames, target):
    if not frames:
        return
    tiles = [
        cv2.resize(frame, (640, round(frame.shape[0] * 640 / frame.shape[1]))) for frame in frames
    ]
    while len(tiles) % 2:
        tiles.append(np.zeros_like(tiles[0]))
    grid = np.vstack([np.hstack(tiles[i:i + 2]) for i in range(0, len(tiles), 2)])
    if not cv2.imwrite(str(target), grid):
        raise OSError('Could not write diagnostic preview')
