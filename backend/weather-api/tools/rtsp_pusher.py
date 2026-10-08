"""
RTSP 推流模拟器
===============
使用 MediaMTX 作为 RTSP 服务器，用 FFmpeg 将本地视频文件循环推送为 RTSP 流。

用法:
    # 直接指定视频文件夹，自动模拟推流文件夹内所有视频
    python backend/weather-api/tools/rtsp_pusher.py --folder /path/to/videos

    # 从 JSON 配置文件读取推流配置
    python backend/weather-api/tools/rtsp_pusher.py --config backend/weather-api/tools/rtsp_config.json

    # 从数据库读取设备配置
    python backend/weather-api/tools/rtsp_pusher.py --db

依赖:
    brew install mediamtx ffmpeg

推流地址格式:
    rtsp://localhost:8554/{device_id}

例:
    rtsp://localhost:8554/cam_01
    rtsp://localhost:8554/cam_02
"""

import argparse
import json
import os
import signal
import subprocess
import sys
import time
import threading
from pathlib import Path
from typing import Dict, List, Optional

# ── 配置 ──────────────────────────────────────────────────────────────────────

MEDIAMTX_PORT = int(os.getenv("MEDIAMTX_PORT", "8554"))
MEDIAMTX_API_PORT = int(os.getenv("MEDIAMTX_API_PORT", "9997"))
MEDIAMTX_BIN = os.getenv("MEDIAMTX_BIN", "mediamtx")

# MediaMTX 配置模板（写入临时文件运行）
MEDIAMTX_CONFIG_TEMPLATE = """\
# MediaMTX 配置 - 由 rtsp_pusher.py 自动生成
logLevel: info
logDestinations: [stdout]

# RTSP
rtsp: yes
rtspAddress: :{rtsp_port}
rtspEncryption: "no"
rtspServerKey: ""
rtspServerCert: ""
rtspAuthMethods: [basic, digest]

# API
api: yes
apiAddress: :{api_port}

# 允许任意路径发布和读取（不需要预先配置每条路径）
paths:
  all_others:
"""


# ── 进程管理 ──────────────────────────────────────────────────────────────────

class RTSPPusher:
    def __init__(self, streams: List[dict], rtsp_base: str = "rtsp://localhost:8554"):
        """
        streams: [{"id": "cam_01", "video_path": "/path/to/video.mp4", "name": "..."}]
        """
        self.streams = streams
        self.rtsp_base = rtsp_base.rstrip("/")
        self.mediamtx_proc: Optional[subprocess.Popen] = None
        self.ffmpeg_procs: Dict[str, subprocess.Popen] = {}
        self._stop_event = threading.Event()

    # ── MediaMTX ──────────────────────────────────────────────────────────────

    def _write_mediamtx_config(self) -> str:
        """生成 MediaMTX 配置文件，返回路径"""
        cfg = MEDIAMTX_CONFIG_TEMPLATE.format(
            rtsp_port=MEDIAMTX_PORT,
            api_port=MEDIAMTX_API_PORT,
        )
        cfg_path = "/tmp/mediamtx_rtsp_pusher.yml"
        with open(cfg_path, "w") as f:
            f.write(cfg)
        return cfg_path

    def start_mediamtx(self):
        cfg_path = self._write_mediamtx_config()
        print(f"[MediaMTX] Starting on port {MEDIAMTX_PORT} ...")
        self.mediamtx_proc = subprocess.Popen(
            [MEDIAMTX_BIN, cfg_path],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )
        # 等待 MediaMTX 就绪
        for _ in range(30):
            if self.mediamtx_proc.poll() is not None:
                print("[MediaMTX] Process exited early. Check if port is in use.")
                sys.exit(1)
            time.sleep(0.2)
        print(f"[MediaMTX] Running (pid={self.mediamtx_proc.pid})")

    def stop_mediamtx(self):
        if self.mediamtx_proc and self.mediamtx_proc.poll() is None:
            self.mediamtx_proc.terminate()
            try:
                self.mediamtx_proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.mediamtx_proc.kill()
            print("[MediaMTX] Stopped.")

    # ── FFmpeg 推流 ────────────────────────────────────────────────────────────

    def _ffmpeg_cmd(self, stream_id: str, video_path: str) -> List[str]:
        """构建 FFmpeg 推流命令"""
        rtsp_url = f"{self.rtsp_base}/{stream_id}"
        return [
            "ffmpeg",
            "-loglevel", "warning",
            "-re",                          # 按真实帧率读取（模拟实时摄像头）
            "-stream_loop", "-1",           # 无限循环
            "-i", video_path,
            "-c:v", "libx264",
            "-profile:v", "baseline",       # baseline 兼容性最好，避免解码错误
            "-level", "3.1",
            "-preset", "ultrafast",
            "-tune", "zerolatency",
            "-b:v", "1500k",
            "-maxrate", "1500k",
            "-bufsize", "1500k",            # 缩小缓冲，减少延迟
            "-pix_fmt", "yuv420p",
            "-g", "15",                     # 关键帧间隔缩短到15帧，加速随机接入
            "-an",                          # 不推音频
            "-f", "rtsp",
            "-rtsp_transport", "tcp",
            rtsp_url,
        ]

    def start_stream(self, stream_id: str, video_path: str):
        """启动单路 FFmpeg 推流，自动重启"""
        rtsp_url = f"{self.rtsp_base}/{stream_id}"
        print(f"[FFmpeg] Starting push: {os.path.basename(video_path)} → {rtsp_url}")

        def _runner():
            while not self._stop_event.is_set():
                cmd = self._ffmpeg_cmd(stream_id, video_path)
                proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
                self.ffmpeg_procs[stream_id] = proc
                # 监控进程，异常退出则重启
                while not self._stop_event.is_set():
                    ret = proc.poll()
                    if ret is not None:
                        if ret != 0:
                            err = proc.stderr.read(500).decode(errors="replace") if proc.stderr else ""
                            print(f"[FFmpeg] {stream_id} exited (code={ret}): {err[:200]}")
                        break
                    time.sleep(1)
                if not self._stop_event.is_set():
                    print(f"[FFmpeg] Restarting {stream_id} in 2s ...")
                    time.sleep(2)

        t = threading.Thread(target=_runner, name=f"push-{stream_id}", daemon=True)
        t.start()

    def stop_all_streams(self):
        self._stop_event.set()
        for sid, proc in self.ffmpeg_procs.items():
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
        self.ffmpeg_procs.clear()
        print("[FFmpeg] All streams stopped.")

    # ── 主流程 ────────────────────────────────────────────────────────────────

    def start(self):
        valid_streams = []
        for s in self.streams:
            if not os.path.isfile(s["video_path"]):
                print(f"[Skip] Video not found: {s['video_path']} (id={s['id']})")
            else:
                valid_streams.append(s)

        if not valid_streams:
            print("[ERROR] No valid video files found.")
            sys.exit(1)

        self.start_mediamtx()
        time.sleep(1)  # 等 MediaMTX 完全启动

        for s in valid_streams:
            self.start_stream(s["id"], s["video_path"])
            time.sleep(0.3)  # 错开启动时间，避免同时冲击

        print("\n" + "="*60)
        print("RTSP 推流已启动：")
        for s in valid_streams:
            print(f"  {s.get('name', s['id']):20s}  →  {self.rtsp_base}/{s['id']}")
        print("="*60)
        print("\n按 Ctrl+C 停止所有推流\n")

    def stop(self):
        self.stop_all_streams()
        self.stop_mediamtx()

    def wait(self):
        """阻塞直到收到 SIGINT/SIGTERM"""
        try:
            while True:
                time.sleep(1)
                # 检查 mediamtx 是否还在
                if self.mediamtx_proc and self.mediamtx_proc.poll() is not None:
                    print("[MediaMTX] Unexpectedly exited, stopping.")
                    break
        except KeyboardInterrupt:
            print("\n[rtsp_pusher] Interrupted.")
        finally:
            self.stop()


# ── 从数据库读取设备 ──────────────────────────────────────────────────────────

def load_streams_from_db() -> List[dict]:
    """从 backend 数据库读取设备列表，返回推流配置"""
    try:
        # 需要 backend 模块在 sys.path 中
        backend_dir = Path(__file__).parent.parent
        sys.path.insert(0, str(backend_dir))

        from app.core.database import SessionLocal
        from app.models.models import Device

        db = SessionLocal()
        try:
            devices = db.query(Device).filter(
                Device.video_path != None,
                Device.video_path != "",
                Device.video_path != "simulation",
                Device.status != "maintenance",
            ).all()
            return [
                {"id": d.id, "name": d.name, "video_path": d.video_path}
                for d in devices
                if d.video_path
            ]
        finally:
            db.close()
    except Exception as e:
        print(f"[DB] Failed to load devices: {e}")
        return []


def load_streams_from_config(config_path: str) -> List[dict]:
    """从 JSON 配置文件读取推流配置"""
    with open(config_path) as f:
        return json.load(f)


def load_streams_from_folder(folder_path: str) -> List[dict]:
    """扫描文件夹，返回所有视频文件的推流配置。自动根据文件名生成 cam_id。"""
    folder = Path(folder_path)
    if not folder.is_dir():
        print(f"[ERROR] Folder not found: {folder_path}")
        return []

    VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm", ".flv", ".ts"}
    video_files = sorted(
        f for f in folder.iterdir()
        if f.is_file()
        and f.suffix.lower() in VIDEO_EXTENSIONS
        and not f.name.startswith("._")  # 排除 macOS 资源分支文件
    )

    if not video_files:
        print(f"[WARN] No video files found in: {folder_path}")
        return []

    streams = []
    for i, f in enumerate(video_files, start=1):
        cam_id = f"cam_{i:02d}"
        streams.append({
            "id": cam_id,
            "name": f"{cam_id} ({f.stem})",
            "video_path": str(f),
        })

    print(f"[Folder] Found {len(streams)} video(s) in {folder_path}")
    return streams


# ── 示例配置生成 ──────────────────────────────────────────────────────────────

def generate_example_config(output_path: str):
    """生成示例 JSON 配置文件"""
    example = [
        {
            "id": "cam_01",
            "name": "主干道摄像头1",
            "video_path": "/path/to/video1.mp4"
        },
        {
            "id": "cam_02",
            "name": "主干道摄像头2",
            "video_path": "/path/to/video2.mp4"
        }
    ]
    with open(output_path, "w", encoding="utf-8") as f:
        json.dump(example, f, ensure_ascii=False, indent=2)
    print(f"[Config] Example config written to: {output_path}")


# ── CLI 入口 ──────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="RTSP 推流模拟器 — 将本地视频文件循环推为 RTSP 流",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""\
示例:
  %(prog)s --folder /path/to/videos               # 推流文件夹内所有视频
  %(prog)s --folder /path/to/videos --list         # 仅列出文件夹内视频
  %(prog)s --config rtsp_config.json               # 从 JSON 配置文件加载
  %(prog)s --db                                    # 从数据库加载设备
        """,
    )
    parser.add_argument(
        "--folder", "-d",
        help="视频文件夹路径（扫描该文件夹下所有视频文件，自动推流）",
    )
    parser.add_argument(
        "--config", "-c",
        help="JSON 配置文件路径",
    )
    parser.add_argument(
        "--db", action="store_true",
        help="从数据库读取设备配置（默认行为）",
    )
    parser.add_argument(
        "--generate-config", metavar="PATH",
        help="生成示例配置文件",
    )
    parser.add_argument(
        "--rtsp-base", default=f"rtsp://localhost:{MEDIAMTX_PORT}",
        help=f"RTSP 基础 URL（默认: rtsp://localhost:{MEDIAMTX_PORT}）",
    )
    parser.add_argument(
        "--list", action="store_true",
        help="仅列出可推流的视频，不启动推流",
    )
    args = parser.parse_args()

    if args.generate_config:
        generate_example_config(args.generate_config)
        return

    # 加载推流配置（优先级：--folder > --config > --db）
    if args.folder:
        streams = load_streams_from_folder(args.folder)
    elif args.config:
        streams = load_streams_from_config(args.config)
        print(f"[Config] Loaded {len(streams)} stream(s) from {args.config}")
    else:
        print("[DB] Loading devices from database ...")
        streams = load_streams_from_db()
        print(f"[DB] Found {len(streams)} device(s) with video paths")

    if not streams:
        print("[ERROR] No streams configured. Use --generate-config to create a sample.")
        sys.exit(1)

    if args.list:
        print("\n可推流设备：")
        for s in streams:
            exists = "✓" if os.path.isfile(s["video_path"]) else "✗ (文件不存在)"
            print(f"  [{exists}] {s['id']:15s} {s.get('name',''):20s} {s['video_path']}")
        return

    pusher = RTSPPusher(streams, rtsp_base=args.rtsp_base)

    # 注册信号处理
    def _sig_handler(sig, frame):
        print(f"\n[Signal] Received {sig}, shutting down ...")
        pusher.stop()
        sys.exit(0)

    signal.signal(signal.SIGINT, _sig_handler)
    signal.signal(signal.SIGTERM, _sig_handler)

    pusher.start()
    pusher.wait()


if __name__ == "__main__":
    main()
