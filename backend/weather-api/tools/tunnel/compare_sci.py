"""Run the local official SCI enhancement networks on a video, without training.

Preserves source resolution and FPS. No traditional enhancement or detector is
applied. The original SCI source and checkpoints are not modified.
"""
import argparse
import hashlib
import json
import sys
import time
from pathlib import Path

import cv2
import numpy as np
import torch
from PIL import Image, ImageDraw, ImageFont

from compare_classical import encoder

PROJECT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(PROJECT / 'backend' / 'weather-api'))
from app.services.tunnel.sci import SciEnhancer

WEIGHTS = ('easy', 'medium', 'difficult')


def load_models(root, device):
    models, hashes = {}, {}
    for name in WEIGHTS:
        path = root / f'{name}.pt'
        models[name] = SciEnhancer(path, str(device)).network
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return models, hashes


def comparison_board(width, height):
    panel_w = 640
    panel_h = int(round(height / width * panel_w / 2)) * 2
    band = 34
    board = np.full((2 * (panel_h + band), panel_w * 2, 3), (26, 22, 18), np.uint8)
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    if font_path.exists():
        title = Image.fromarray(cv2.cvtColor(board, cv2.COLOR_BGR2RGB))
        draw, font = ImageDraw.Draw(title), ImageFont.truetype(str(font_path), 19)
        for index, label in enumerate(['原始视频', 'SCI · easy', 'SCI · medium', 'SCI · difficult']):
            draw.text((index % 2 * panel_w + 12, index // 2 * (panel_h + band) + 4),
                      label, font=font, fill=(221, 238, 243))
        board = cv2.cvtColor(np.asarray(title), cv2.COLOR_RGB2BGR)
    else:
        for index, label in enumerate(['Original', 'SCI easy', 'SCI medium', 'SCI difficult']):
            cv2.putText(board, label, (index % 2 * panel_w + 12, index // 2 * (panel_h + band) + 24),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (243, 238, 221), 1, cv2.LINE_AA)
    return board, panel_w, panel_h, band


def run(video, weights_dir, output, device_name):
    if not video.is_file():
        raise FileNotFoundError(video)
    device = torch.device('cuda:0' if device_name == 'auto' and torch.cuda.is_available()
                          else 'cpu' if device_name == 'auto' else device_name)
    torch.set_num_threads(2)
    cv2.setNumThreads(2)
    models, hashes = load_models(weights_dir, device)
    print(f'Loaded official SCI weights on {device}', flush=True)
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError(f'Cannot decode {video}')
    width, height = int(cap.get(3)), int(cap.get(4))
    fps, expected_frames = cap.get(cv2.CAP_PROP_FPS), int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if width < 2 or height < 2 or width % 2 or height % 2 or not 0 < fps <= 240:
        cap.release()
        raise ValueError('Expected even video dimensions and a valid FPS')
    output.mkdir(parents=True, exist_ok=True)
    paths = {'comparison': output / 'sci_comparison.mp4',
             **{name: output / f'sci_{name}.mp4' for name in WEIGHTS}}
    if video.resolve() in [p.resolve() for p in paths.values()]:
        cap.release()
        raise ValueError('Output must not overwrite source video')
    board, pw, ph, band = comparison_board(width, height)
    writers, count = {}, 0
    snapshots = {round(4 * fps): 'comparison_04s.png', round(8.2 * fps): 'comparison_082s.png'}
    elapsed = {name: 0.0 for name in WEIGHTS}
    if device.type == 'cuda':
        torch.cuda.reset_peak_memory_stats(device)
    try:
        with (output / 'encoding.log').open('w', encoding='utf-8') as log:
            for name, path in paths.items():
                w, h = (board.shape[1], board.shape[0]) if name == 'comparison' else (width, height)
                writers[name] = encoder(path, w, h, fps, log)
            with torch.inference_mode():
                while True:
                    ok, raw = cap.read()
                    if not ok:
                        break
                    rgb = cv2.cvtColor(raw, cv2.COLOR_BGR2RGB)
                    tensor = torch.from_numpy(np.ascontiguousarray(rgb.transpose(2, 0, 1)))
                    tensor = tensor.unsqueeze(0).to(device=device, dtype=torch.float32) / 255.0
                    results = []
                    for name, model in models.items():
                        if device.type == 'cuda':
                            torch.cuda.synchronize(device)
                        start = time.perf_counter()
                        # Exactly SCI Finetunemodel.forward: estimate illumination,
                        # divide the original RGB input by it, and clamp to [0, 1].
                        illumination = model(tensor)
                        enhanced = torch.clamp(tensor / illumination, 0, 1)
                        if device.type == 'cuda':
                            torch.cuda.synchronize(device)
                        elapsed[name] += time.perf_counter() - start
                        array = enhanced[0].permute(1, 2, 0).cpu().numpy()
                        array = (array * 255.0).clip(0, 255).astype(np.uint8)
                        frame = cv2.cvtColor(array, cv2.COLOR_RGB2BGR)
                        writers[name].stdin.write(frame.tobytes())
                        results.append(frame)
                    for index, frame in enumerate([raw, *results]):
                        x, y = index % 2 * pw, index // 2 * (ph + band) + band
                        board[y:y + ph, x:x + pw] = cv2.resize(frame, (pw, ph), interpolation=cv2.INTER_AREA)
                    writers['comparison'].stdin.write(board.tobytes())
                    if count in snapshots:
                        if not cv2.imwrite(str(output / snapshots[count]), board):
                            raise OSError('Could not save comparison image')
                        for name, frame in zip(WEIGHTS, results):
                            cv2.imwrite(str(output / f'{name}_{count:04d}.png'), frame)
                    count += 1
                    if count % 100 == 0:
                        print(f'Processed {count}/{expected_frames} frames with all three models', flush=True)
    finally:
        cap.release()
        for writer in writers.values():
            try:
                writer.stdin.close()
            except BrokenPipeError:
                pass
        for writer in writers.values():
            writer.wait()
    if not count or count != expected_frames or any(w.returncode for w in writers.values()):
        raise RuntimeError('Incomplete video processing; see encoding.log')
    for name, path in paths.items():
        check = cv2.VideoCapture(str(path))
        target_w, target_h = (board.shape[1], board.shape[0]) if name == 'comparison' else (width, height)
        valid = (check.isOpened() and int(check.get(cv2.CAP_PROP_FRAME_COUNT)) == count
                 and abs(check.get(cv2.CAP_PROP_FPS) - fps) < .001
                 and int(check.get(3)) == target_w and int(check.get(4)) == target_h)
        check.release()
        if not valid:
            raise RuntimeError(f'Output validation failed: {path}')
    report = {'source': str(video.resolve()), 'source_sha256': hashlib.sha256(video.read_bytes()).hexdigest(),
              'model_source': str((PROJECT / 'backend/weather-api/app/services/tunnel/sci.py').resolve()), 'weight_sha256': hashes,
              'torch': torch.__version__, 'device': str(device), 'precision': 'float32',
              'width': width, 'height': height, 'fps': fps, 'frames': count, 'duration': count / fps,
              'inference_ms_mean': {name: 1000 * seconds / count for name, seconds in elapsed.items()},
              'timing_scope': 'model forward and division only, includes cold first frame; excludes encoding and transfers',
              'peak_torch_allocated_mb': torch.cuda.max_memory_allocated(device) / 1024 ** 2 if device.type == 'cuda' else None,
              'outputs': {name: str(path.resolve()) for name, path in paths.items()}}
    (output / 'processing.json').write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(report, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', type=Path, default=PROJECT / 'artifacts/1.mp4')
    parser.add_argument('--weights-dir', type=Path, default=PROJECT / 'backend/weather-api/models/tunnel/sci')
    parser.add_argument('--output', type=Path, default=PROJECT / 'artifacts/tunnel_video/sci_enhancement')
    parser.add_argument('--device', default='auto')
    args = parser.parse_args()
    run(args.video, args.weights_dir, args.output, args.device)
