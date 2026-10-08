"""
离线视频标注工具
================
读取本地视频 → 逐帧调用推理服务器 → 将检测框画在帧上 → 保存为标注好的新视频。
前端直接播放标注视频，无任何同步问题。

用法:
    cd backend/weather-api && source .venv/bin/activate
    python3 tools/annotate_video.py \
        --input ../../frontend/public/videos/sunny_2_MVI_39051.mp4 \
        --output ../../frontend/public/videos/sunny_2_annotated.mp4 \
        --server http://127.0.0.1:8000 \
        --conf 0.5

    # 批量标注所有视频:
    python3 tools/annotate_video.py --batch --conf 0.5
"""

import argparse
import cv2
import numpy as np
import os
import requests
import sys
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

# 颜色方案 (BGR)
COLORS = {
    'car':        (255, 200, 0),    # 青蓝
    'truck':      (0, 200, 255),    # 橙黄
    'bus':        (0, 255, 100),    # 绿
    'person':     (0, 100, 255),    # 红橙
    'bicycle':    (255, 100, 200),  # 粉紫
    'motorcycle': (200, 255, 0),    # 青绿
    'default':    (0, 234, 255),    # 亮青
}


def get_color(label: str) -> tuple:
    return COLORS.get(label.lower(), COLORS['default'])


def draw_box(frame, x1, y1, x2, y2, label, score, color):
    """在帧上画一个检测框 + 标签"""
    x1, y1, x2, y2 = int(x1), int(y1), int(x2), int(y2)

    # 半透明填充
    overlay = frame.copy()
    cv2.rectangle(overlay, (x1, y1), (x2, y2), color, -1)
    cv2.addWeighted(overlay, 0.15, frame, 0.85, 0, frame)

    # 边框
    cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)

    # 角标
    corner_len = min(15, (x2 - x1) // 4, (y2 - y1) // 4)
    for (cx, cy, dx, dy) in [(x1, y1, 1, 1), (x2, y1, -1, 1),
                              (x1, y2, 1, -1), (x2, y2, -1, -1)]:
        cv2.line(frame, (cx, cy), (cx + dx * corner_len, cy), color, 3)
        cv2.line(frame, (cx, cy), (cx, cy + dy * corner_len), color, 3)

    # 标签背景
    text = f"{label} {score:.0%}"
    (tw, th), _ = cv2.getTextSize(text, cv2.FONT_HERSHEY_SIMPLEX, 0.5, 1)
    cv2.rectangle(frame, (x1, y1 - th - 8), (x1 + tw + 8, y1), color, -1)
    cv2.putText(frame, text, (x1 + 4, y1 - 4),
                cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 0, 0), 1, cv2.LINE_AA)


def detect_frame(server_url: str, frame: np.ndarray, conf: float) -> list:
    """调用推理服务器检测一帧，返回检测列表"""
    _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])

    try:
        resp = requests.post(
            f"{server_url}/detect/upload",
            files={"file": ("frame.jpg", buffer.tobytes(), "image/jpeg")},
            timeout=30.0,
        )
        resp.raise_for_status()
        data = resp.json()

        # 兼容两种返回格式
        dets = data.get("data", data).get("detections", [])
        return [d for d in dets if float(d.get("score", 0)) >= conf]
    except Exception as e:
        print(f"  [Inference Error] {e}")
        return []


def annotate_video(input_path: str, output_path: str, server_url: str,
                   conf: float = 0.5, frame_skip: int = 3, max_frames: int = 0,
                   workers: int = 4):
    """
    标注单个视频文件。
    frame_skip: 每 N 帧推理一次（中间帧复用上一次结果）
    workers:    并发推理线程数
    """
    cap = cv2.VideoCapture(input_path)
    if not cap.isOpened():
        print(f"[Error] Cannot open: {input_path}")
        return False

    fps = cap.get(cv2.CAP_PROP_FPS) or 24.0
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    if max_frames > 0:
        total = min(total, max_frames)

    print(f"\n[Annotate] {os.path.basename(input_path)}")
    print(f"  {w}x{h} | {fps:.1f}fps | {total} frames")
    print(f"  conf={conf} | skip={frame_skip} | workers={workers}")

    # ── Phase 1: 读取所有帧 ──────────────────────────────────────────────────
    print("  Reading frames ...", end=' ', flush=True)
    frames = []
    while True:
        ret, frame = cap.read()
        if not ret or (max_frames > 0 and len(frames) >= max_frames):
            break
        frames.append(frame)
    cap.release()
    total = len(frames)
    print(f"{total} frames loaded.")

    # ── Phase 2: 并发推理（只对需要推理的帧）────────────────────────────────────
    # 确定哪些帧需要推理
    infer_indices = list(range(0, total, frame_skip))
    print(f"  Inferring {len(infer_indices)} frames ({workers} threads) ...")
    t_start = time.time()

    # 结果存储: frame_idx -> detections
    det_results = {}
    done_count = [0]

    def _infer_one(idx):
        dets = detect_frame(server_url, frames[idx], conf)
        return idx, dets

    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {pool.submit(_infer_one, i): i for i in infer_indices}
        for fut in as_completed(futures):
            idx, dets = fut.result()
            det_results[idx] = dets
            done_count[0] += 1
            if done_count[0] % 20 == 0:
                elapsed = time.time() - t_start
                speed = done_count[0] / elapsed
                eta = (len(infer_indices) - done_count[0]) / speed if speed > 0 else 0
                print(f"  [{done_count[0]}/{len(infer_indices)}] "
                      f"{speed:.1f} infer/s | ETA: {eta:.0f}s", end='\r')

    infer_time = time.time() - t_start
    print(f"\n  Inference done: {infer_time:.1f}s "
          f"({len(infer_indices)/infer_time:.1f} frames/s)")

    # ── Phase 3: 画框 + 写视频 ───────────────────────────────────────────────
    print("  Drawing boxes & writing video ...")
    fourcc = cv2.VideoWriter_fourcc(*'mp4v')
    out = cv2.VideoWriter(output_path, fourcc, fps, (w, h))

    last_dets = []
    total_det_count = 0
    for i, frame in enumerate(frames):
        # 找到离当前帧最近的已推理帧的结果
        if i in det_results:
            last_dets = det_results[i]

        for d in last_dets:
            box = d.get("bbox", d.get("box", [0, 0, 0, 0]))
            label = d.get("class_name", d.get("label", "obj"))
            score = float(d.get("score", 0))
            draw_box(frame, box[0], box[1], box[2], box[3], label, score,
                     get_color(label))
            total_det_count += 1

        out.write(frame)

    out.release()

    print(f"  Written {total} frames, {total_det_count} box draws")

    # ── Phase 4: H.264 转码 ─────────────────────────────────────────────────
    h264_path = output_path.replace('.mp4', '_h264.mp4')
    print(f"  Converting to H.264 ...")
    ret = os.system(
        f'ffmpeg -y -loglevel warning -i "{output_path}" '
        f'-c:v libx264 -preset fast -crf 23 -pix_fmt yuv420p '
        f'-movflags +faststart "{h264_path}"'
    )
    if ret == 0:
        os.replace(h264_path, output_path)
        size_mb = os.path.getsize(output_path) / 1024 / 1024
        print(f"  Done! {output_path} ({size_mb:.1f} MB)")
    else:
        print(f"  [Warn] H.264 conversion failed")

    total_time = time.time() - t_start
    print(f"  Total: {total_time:.1f}s")
    return True


def batch_annotate(videos_dir: str, server_url: str, conf: float, frame_skip: int):
    """批量标注四个场景/天气的所有视频（sunny/cloudy/rainy/night）"""
    targets = [
        "sunny_1_MVI_39031.mp4",
        "sunny_2_MVI_39051.mp4",
        "cloudy_1_MVI_39501.mp4",
        "cloudy_2_MVI_39511.mp4",
        "rainy_1_MVI_40863.mp4",
        "rainy_2_MVI_40864.mp4",
        "night_1_MVI_40742.mp4",
        "night_2_MVI_40743.mp4",
        "night_3_MVI_40771.mp4",
    ]

    print(f"Batch annotating {len(targets)} scene videos in {videos_dir}")
    for name in targets:
        vf = os.path.join(videos_dir, name)
        if not os.path.isfile(vf):
            print(f"  [Skip] {name} not found")
            continue
        stem = Path(name).stem
        out_path = os.path.join(videos_dir, f"{stem}_annotated.mp4")
        if os.path.exists(out_path):
            print(f"  [Skip] {stem}_annotated.mp4 already exists")
            continue
        annotate_video(vf, out_path, server_url, conf, frame_skip)


def main():
    parser = argparse.ArgumentParser(description="离线视频标注工具")
    parser.add_argument("--input", "-i", help="输入视频路径")
    parser.add_argument("--output", "-o", help="输出视频路径（默认: {name}_annotated.mp4）")
    parser.add_argument("--server", "-s", default="http://127.0.0.1:8000",
                        help="推理服务器地址（默认: http://127.0.0.1:8000）")
    parser.add_argument("--conf", type=float, default=0.5, help="置信度阈值（默认: 0.5）")
    parser.add_argument("--skip", type=int, default=3,
                        help="每 N 帧推理一次，中间帧复用结果（默认: 3）")
    parser.add_argument("--max-frames", type=int, default=0,
                        help="最多处理 N 帧（0=全部）")
    parser.add_argument("--workers", "-w", type=int, default=1,
                        help="并发推理线程数（默认: 1，GPU 一次只能处理一帧）")
    parser.add_argument("--batch", action="store_true",
                        help="批量标注 frontend/public/videos/ 下所有视频")
    args = parser.parse_args()

    if args.batch:
        videos_dir = os.path.normpath(os.path.join(
            os.path.dirname(__file__), "..", "..", "..", "frontend", "public", "videos"
        ))
        batch_annotate(videos_dir, args.server, args.conf, args.skip)
        return

    if not args.input:
        parser.error("请指定 --input 或使用 --batch")

    output = args.output
    if not output:
        stem = Path(args.input).stem
        output = str(Path(args.input).parent / f"{stem}_annotated.mp4")

    annotate_video(args.input, output, args.server, args.conf, args.skip,
                   args.max_frames, args.workers)


if __name__ == "__main__":
    main()
