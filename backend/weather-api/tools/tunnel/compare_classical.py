"""Compare classical low-light processing on an unmodified source video.

Uses the existing OpenCV, Pillow and imageio-ffmpeg runtime; no model inference.
"""
import argparse
import json
import subprocess
from pathlib import Path

import cv2
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageDraw, ImageFont

PROJECT = Path(__file__).resolve().parents[4]


def gamma_lut(gamma):
    return np.rint((np.arange(256, dtype=np.float32) / 255) ** (1 / gamma) * 255).astype(np.uint8)


def encoder(path, width, height, fps, error_log):
    return subprocess.Popen(
        [imageio_ffmpeg.get_ffmpeg_exe(), '-hide_banner', '-loglevel', 'error', '-y',
         '-f', 'rawvideo', '-pix_fmt', 'bgr24', '-s', f'{width}x{height}', '-r', str(fps),
         '-i', '-', '-an', '-c:v', 'libx264', '-threads', '2', '-preset', 'fast',
         '-crf', '18', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', str(path)],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=error_log,
        creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))


def run(video, output):
    cv2.setNumThreads(2)
    cap = cv2.VideoCapture(str(video))
    if not cap.isOpened():
        raise ValueError(f'Cannot read video: {video}')
    width, height = int(cap.get(3)), int(cap.get(4))
    fps = cap.get(cv2.CAP_PROP_FPS)
    if width < 2 or height < 2 or not 0 < fps <= 240:
        cap.release()
        raise ValueError('Invalid video dimensions or FPS')
    output.mkdir(parents=True, exist_ok=True)
    comparison_path = output / 'classical_comparison.mp4'
    enhanced_path = output / 'classical_enhanced.mp4'
    if video.resolve() in (comparison_path.resolve(), enhanced_path.resolve()):
        cap.release()
        raise ValueError('Output must not overwrite source video')
    panel_w = 640
    panel_h = int(round(height / width * panel_w / 2)) * 2
    banner_h = 34
    board = np.full((2 * (panel_h + banner_h), panel_w * 2, 3), (26, 22, 18), np.uint8)
    labels = ['原始视频', '伽马校正  γ = 2.2', 'CLAHE 局部对比度增强', '中值降噪 + CLAHE + 亮度伽马']
    font_path = Path('C:/Windows/Fonts/msyh.ttc')
    if font_path.exists():
        title_image = Image.fromarray(cv2.cvtColor(board, cv2.COLOR_BGR2RGB))
        draw = ImageDraw.Draw(title_image)
        font = ImageFont.truetype(str(font_path), 19)
        for index, label in enumerate(labels):
            draw.text((index % 2 * panel_w + 12, index // 2 * (panel_h + banner_h) + 4), label,
                      font=font, fill=(221, 238, 243))
        board = cv2.cvtColor(np.asarray(title_image), cv2.COLOR_RGB2BGR)
    else:
        for index, label in enumerate(['Original', 'Gamma 2.2', 'CLAHE', 'Median + CLAHE + Gamma']):
            cv2.putText(board, label, (index % 2 * panel_w + 12, index // 2 * (panel_h + banner_h) + 24),
                        cv2.FONT_HERSHEY_SIMPLEX, .6, (243, 238, 221), 1, cv2.LINE_AA)
    clahe = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
    rgb_lut, lightness_lut = gamma_lut(2.2), gamma_lut(1.8)
    writers, count = [], 0
    selected = {round(4 * fps): 'comparison_04s.png', round(8.2 * fps): 'comparison_082s.png'}
    try:
        with (output / 'encoding.log').open('w', encoding='utf-8') as error_log:
            writers = [encoder(comparison_path, board.shape[1], board.shape[0], fps, error_log),
                       encoder(enhanced_path, width, height, fps, error_log)]
            while True:
                ok, raw = cap.read()
                if not ok:
                    break
                gamma = cv2.LUT(raw, rgb_lut)
                lab = cv2.cvtColor(raw, cv2.COLOR_BGR2LAB)
                local = lab.copy()
                local[:, :, 0] = clahe.apply(lab[:, :, 0])
                local = cv2.cvtColor(local, cv2.COLOR_LAB2BGR)
                denoised = cv2.medianBlur(raw, 3)
                combined = cv2.cvtColor(denoised, cv2.COLOR_BGR2LAB)
                combined[:, :, 0] = cv2.LUT(clahe.apply(combined[:, :, 0]), lightness_lut)
                combined = cv2.cvtColor(combined, cv2.COLOR_LAB2BGR)
                for index, frame in enumerate([raw, gamma, local, combined]):
                    x = index % 2 * panel_w
                    y = index // 2 * (panel_h + banner_h) + banner_h
                    board[y:y + panel_h, x:x + panel_w] = cv2.resize(frame, (panel_w, panel_h), interpolation=cv2.INTER_AREA)
                writers[0].stdin.write(board.tobytes())
                writers[1].stdin.write(combined.tobytes())
                if count in selected:
                    if not cv2.imwrite(str(output / selected[count]), board):
                        raise OSError('Could not save comparison image')
                count += 1
                if count % 150 == 0:
                    print(f'Processed {count} frames', flush=True)
    finally:
        cap.release()
        for writer in writers:
            try:
                writer.stdin.close()
            except BrokenPipeError:
                pass
        for writer in writers:
            writer.wait()
    if not count or any(writer.returncode for writer in writers):
        raise RuntimeError(f'Encoding failed; see {output / "encoding.log"}')
    for path in [comparison_path, enhanced_path]:
        check = cv2.VideoCapture(str(path))
        valid = (check.isOpened() and int(check.get(cv2.CAP_PROP_FRAME_COUNT)) == count
                 and abs(check.get(cv2.CAP_PROP_FPS) - fps) < .001)
        check.release()
        if not valid:
            raise RuntimeError(f'Output timing validation failed: {path}')
    result = {'source': str(video.resolve()), 'frames': count, 'fps': fps,
              'width': width, 'height': height, 'duration': count / fps,
              'gamma': 2.2, 'clahe': {'clip_limit': 2.0, 'tiles': [8, 8]},
              'combined': {'median_kernel': 3, 'lightness_gamma': 1.8},
              'comparison': str(comparison_path.resolve()), 'enhanced': str(enhanced_path.resolve())}
    (output / 'processing.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--video', type=Path, default=PROJECT / 'artifacts/1.mp4')
    parser.add_argument('--output', type=Path, default=PROJECT / 'artifacts/tunnel_video/classical_enhancement')
    args = parser.parse_args()
    run(args.video, args.output)
