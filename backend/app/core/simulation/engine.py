"""
仿真引擎 (Simulation Engine)
==============================
管理 MetaDrive 子进程，提供统一的 start/stop/get_frame 接口。

架构：
    父进程 (FastAPI)  ←——→  SimulationEngine  ←→  子进程 (_metadrive_worker)
                                ↑ get_frame()
                           streamer.py

MetaDrive 运行在完全独立的子进程中，通过 multiprocessing.Queue 传送帧数据。
若 MetaDrive 不可用，则回退到播放本地视频文件。
"""

import threading
import time
import os
import cv2
import glob
import numpy as np
import multiprocessing as mp
from typing import Optional


class SimulationEngine:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(SimulationEngine, cls).__new__(cls)
            cls._instance.initialized = False
        return cls._instance

    def __init__(self):
        if self.initialized:
            return

        self.is_running = False
        self.latest_frame: Optional[np.ndarray] = None
        self.lock = threading.Lock()

        self.config = {"weather": "Sunny", "density": 0.1}

        # 子进程相关
        self._process: Optional[mp.Process] = None
        self._cmd_queue: Optional[mp.Queue] = None
        self._frame_queue: Optional[mp.Queue] = None
        self._reader_thread: Optional[threading.Thread] = None

        # 回退：本地视频循环播放
        self._fallback_cap: Optional[cv2.VideoCapture] = None
        self._fallback_thread: Optional[threading.Thread] = None
        self._use_fallback = False

        self.initialized = True

    # ---------- 公共接口 ----------

    def start(self, config_data: dict):
        """启动仿真。先尝试 MetaDrive 子进程，失败则回退到视频循环。"""
        if self.is_running:
            self.stop()

        self.config.update(config_data)
        self.is_running = True
        self._use_fallback = False

        # 尝试启动 MetaDrive 子进程
        if self._start_subprocess():
            print("[SimEngine] MetaDrive subprocess launched.")
        else:
            print("[SimEngine] MetaDrive unavailable. Using fallback video.")
            self._use_fallback = True
            self._start_fallback()

        return True

    def stop(self):
        """停止仿真"""
        self.is_running = False

        # 停止子进程
        if self._process and self._process.is_alive():
            try:
                if self._cmd_queue:
                    self._cmd_queue.put({"cmd": "exit"})
                self._process.join(timeout=3.0)
                if self._process.is_alive():
                    self._process.terminate()
            except Exception as e:
                print(f"[SimEngine] Error stopping subprocess: {e}")
        self._process = None
        self._cmd_queue = None
        self._frame_queue = None

        # 停止回退
        if self._fallback_cap:
            self._fallback_cap.release()
            self._fallback_cap = None

        with self.lock:
            self.latest_frame = None

        print("[SimEngine] Stopped.")

    def get_frame(self) -> Optional[np.ndarray]:
        """获取最新帧（线程安全）"""
        with self.lock:
            return self.latest_frame

    def trigger_event(self, event_type: str):
        """触发事件（预留接口，后续可通过 cmd_queue 传给子进程）"""
        print(f"[SimEngine] Event queued: {event_type}")
        return True

    # ---------- 子进程管理 ----------

    def _start_subprocess(self) -> bool:
        """启动 MetaDrive 子进程，返回是否成功"""
        try:
            from app.core.simulation.worker import _metadrive_worker

            # 使用 spawn context 避免 fork 污染
            ctx = mp.get_context("spawn")
            self._cmd_queue = ctx.Queue()
            self._frame_queue = ctx.Queue(maxsize=10)

            self._process = ctx.Process(
                target=_metadrive_worker,
                args=(self._cmd_queue, self._frame_queue),
                daemon=True,
            )
            self._process.start()

            # 发送启动命令
            self._cmd_queue.put({"cmd": "start", "config": self.config})

            # 启动帧读取线程
            self._reader_thread = threading.Thread(
                target=self._frame_reader_loop, daemon=True
            )
            self._reader_thread.start()

            # 等最多 15 秒看是否收到第一帧或 running 确认
            deadline = time.time() + 15
            while time.time() < deadline:
                with self.lock:
                    if self.latest_frame is not None:
                        return True
                time.sleep(0.2)
                if not self._process.is_alive():
                    print("[SimEngine] Subprocess died during startup.")
                    return False

            print("[SimEngine] Subprocess startup timeout.")
            return False

        except Exception as e:
            print(f"[SimEngine] Failed to start subprocess: {e}")
            return False

    def _frame_reader_loop(self):
        """从 frame_queue 读取帧并更新 latest_frame"""
        while self.is_running and self._frame_queue is not None:
            try:
                msg = self._frame_queue.get(timeout=1.0)
                if msg["type"] == "frame":
                    nparr = np.frombuffer(msg["data"], np.uint8)
                    frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
                    if frame is not None:
                        with self.lock:
                            self.latest_frame = frame
                elif msg["type"] == "status":
                    print(f"[SimEngine] Worker: {msg['msg']}")
                elif msg["type"] == "error":
                    print(f"[SimEngine] Worker error: {msg['msg']}")
            except Exception:
                pass

    # ---------- 回退：本地视频循环 ----------

    def _find_latest_video(self) -> Optional[str]:
        """查找最新生成的仿真视频"""
        try:
            base_dir = os.path.abspath(
                os.path.join(os.path.dirname(__file__), "../../static/videos/generated")
            )
            files = glob.glob(os.path.join(base_dir, "*.mp4"))
            if files:
                return max(files, key=os.path.getmtime)
        except Exception:
            pass
        return None

    def _start_fallback(self):
        """用本地视频文件循环模拟帧输出"""
        video_path = self._find_latest_video()

        if video_path:
            print(f"[SimEngine] Fallback: playing {video_path}")
            self._fallback_cap = cv2.VideoCapture(video_path)
        else:
            print("[SimEngine] Fallback: no video found, generating noise frames.")
            self._fallback_cap = None

        self._fallback_thread = threading.Thread(
            target=self._fallback_loop, daemon=True
        )
        self._fallback_thread.start()

    def _fallback_loop(self):
        while self.is_running and self._use_fallback:
            if self._fallback_cap and self._fallback_cap.isOpened():
                ret, frame = self._fallback_cap.read()
                if not ret:
                    self._fallback_cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                    continue
                with self.lock:
                    self.latest_frame = frame
                time.sleep(0.033)
            else:
                # 纯噪声帧（最后兜底）
                noise = np.random.randint(0, 255, (360, 640, 3), dtype=np.uint8)
                cv2.putText(
                    noise,
                    "SIMULATION NOT AVAILABLE",
                    (60, 180),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    1.0,
                    (0, 0, 255),
                    2,
                )
                with self.lock:
                    self.latest_frame = noise
                time.sleep(0.1)

    def _handle_event(self, evt):
        pass


# 全局单例
sim_engine = SimulationEngine()
