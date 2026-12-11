"""
流管理器 (Stream Manager)
==========================
从数据库读取设备配置，为每个设备启动独立的视频流处理线程。
每个设备绑定一个本地视频文件，用来模拟 RTSP 摄像头流。
"""

import base64
import cv2
import glob
import json
import logging
import math
import numpy as np
import os
import random
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Dict, List, Optional

from PIL import Image, ImageDraw, ImageFont

from app.core.perception import PerceptionEngine
from app.core.camera_scheduler import CameraScheduler, InferenceWorker
from app.core.camera_rules import get_camera_rules
from app.core.preview_overlay import PreviewOverlay
from app.core.ws import manager as ws_manager
from app.core.rules import AnomalyDetector, anomaly_config
from app.core.detection_settings import get_detection_profile
from app.core.traffic_diagnostics import (
    CameraDiagnostics, FRAME_FRESH_SECONDS, STATS_INTERVAL_SECONDS, class_counts, visible_detections,
)
from app.core.event_clips import EventClipRecorder
from app.models.traffic_situation import TrafficCongestionSample
from app.core.event_types import (
    CONGESTION_WARNING,
    ILLEGAL_LANE_CHANGE,
    ILLEGAL_PARKING,
    SPEEDING,
    TRAFFIC_STATE_EVENT_TITLES,
    VIOLATION_EVENT_TITLES,
    VIOLATION_TITLES,
    WRONG_WAY,
)

# ── DEMO 模式 ─────────────────────────────────────────────────────────────────
# 设置环境变量 DEMO_MODE=1 开启演示模式
# 演示模式下 WS 广播携带模拟统计数据，定期生成模拟告警事件
DEMO_MODE = os.getenv("DEMO_MODE", "0") == "1"
logger = logging.getLogger("uvicorn.error.streamer")

if DEMO_MODE:
    print("[StreamManager] 🎬 DEMO_MODE enabled — broadcasting simulated stats")


class DemoStatsSimulator:
    """
    全局单例，所有 camera worker 共享。
    统计数据以数据库为唯一真实来源，保证前端显示稳定单调递增。
    """

    HOURLY_SPEED = {
        0: 65, 1: 70, 2: 72, 3: 75, 4: 73, 5: 68,
        6: 55, 7: 42, 8: 35, 9: 40, 10: 48, 11: 46,
        12: 38, 13: 43, 14: 47, 15: 45, 16: 38, 17: 30,
        18: 28, 19: 35, 20: 48, 21: 55, 22: 60, 23: 62,
    }

    ALERT_TEMPLATES = [
        {"type": "danger", "event_code": SPEEDING,
         "title": VIOLATION_EVENT_TITLES[SPEEDING], "desc": "车速 {speed} km/h（限速 80，3D测速）"},
        {"type": "warning", "event_code": ILLEGAL_LANE_CHANGE,
         "title": VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE], "desc": "车辆在禁止变道区域变更车道"},
        {"type": "danger", "event_code": WRONG_WAY,
         "title": VIOLATION_EVENT_TITLES[WRONG_WAY], "desc": "车辆行驶方向与车道方向相反"},
        {"type": "warning", "event_code": ILLEGAL_PARKING,
         "title": VIOLATION_EVENT_TITLES[ILLEGAL_PARKING], "desc": "车辆在非停车区域长时间停留"},
        {"type": "warning", "event_code": CONGESTION_WARNING,
         "title": TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING],
         "desc": "当前区域车辆数 {count}，平均通行速度低"},
    ]

    _instance = None
    _lock = threading.Lock()

    def __new__(cls):
        with cls._lock:
            if cls._instance is None:
                cls._instance = super().__new__(cls)
                cls._instance._initialized = False
            return cls._instance

    def __init__(self):
        if self._initialized:
            return
        self._initialized = True

        self._data_lock = threading.Lock()  # 保护共享状态
        self._last_alert_time = 0
        self._last_db_stats_write = 0
        self._last_db_flow_read = 0
        self._last_flow_tick = time.time()  # 上次流量递增的时间
        self._cached_flow = 0         # 从 DB 读取的今日流量（唯一来源）
        self._flow_increment = 0      # 两次 DB 写入之间的帧内累积
        self._violations_from_db = {}  # 从 DB 读取的违规统计

        # 立即从 DB 读取当前状态
        self._sync_from_db()

        print(f"[DemoStats] Initialized. DB today_flow={self._cached_flow}")

    # ── 从 DB 同步（读） ──────────────────────────────────────────────────
    def _sync_from_db(self):
        """从数据库读取今日流量和违规统计，作为显示的唯一来源"""
        try:
            from app.core.database import SessionLocal
            from app.models.models import TrafficStats as TSModel, Event as EventModel
            from sqlalchemy import func

            db = SessionLocal()
            try:
                today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

                # 今日流量 = traffic_stats 今日所有记录的 vehicle_count 之和
                row = db.query(func.sum(TSModel.vehicle_count)).filter(
                    TSModel.timestamp >= today_start
                ).scalar()
                self._cached_flow = int(row or 0)

                # 违规统计（从 events 表按 title 统计）
                VTYPES = (*VIOLATION_TITLES, TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING])
                for vt in VTYPES:
                    cnt = db.query(EventModel).filter(
                        EventModel.title.like(f"%{vt}%")
                    ).count()
                    self._violations_from_db[vt] = cnt

                self._last_db_flow_read = time.time()
            finally:
                db.close()
        except Exception as e:
            print(f"[DemoStats] DB sync error: {e}")

    # ── 向 DB 写入统计（写） ──────────────────────────────────────────────
    def _write_stats_to_db(self, device_id: str):
        """定期将累积增量写入 traffic_stats 表"""
        if self._flow_increment <= 0:
            return
        try:
            from app.core.database import SessionLocal
            from app.models.models import TrafficStats as TSModel

            hour = datetime.now().hour
            speed = self.HOURLY_SPEED.get(hour, 50) + random.uniform(-3, 3)
            cong = min(self._flow_increment / 20.0, 1.0)

            db = SessionLocal()
            try:
                stat = TSModel(
                    device_id=device_id,
                    vehicle_count=self._flow_increment,
                    avg_speed=round(speed, 1),
                    congestion_level=round(cong, 3),
                )
                db.add(stat)
                db.commit()
            finally:
                db.close()

            self._cached_flow += self._flow_increment
            self._flow_increment = 0
            self._last_db_stats_write = time.time()
        except Exception as e:
            print(f"[DemoStats] DB write error: {e}")

    # ── 供 worker 调用的公开方法 ──────────────────────────────────────────

    def get_stats(self, real_detection_count: int = 0, device_id: str = "") -> dict:
        """返回当前帧的统计数据。所有 worker 调用同一个实例。"""
        with self._data_lock:
            now_ts = time.time()
            hour = datetime.now().hour

            # 每 30 秒写一次 DB + 重新同步
            if now_ts - self._last_db_stats_write >= 30:
                self._write_stats_to_db(device_id)
                self._sync_from_db()

            # ── 按真实时间间隔递增流量（不是每帧加一次）──
            elapsed_since_tick = now_ts - self._last_flow_tick
            if elapsed_since_tick >= 1.0:
                # 每小时基础流量 → 换算为每秒增量
                hourly_base = {
                    0: 80, 1: 45, 2: 30, 3: 25, 4: 35, 5: 90,
                    6: 280, 7: 620, 8: 850, 9: 680, 10: 520, 11: 580,
                    12: 720, 13: 610, 14: 550, 15: 580, 16: 700, 17: 880,
                    18: 950, 19: 780, 20: 520, 21: 380, 22: 240, 23: 150,
                }
                per_second = max(1, hourly_base.get(hour, 100) // 3600)
                seconds_passed = int(elapsed_since_tick)
                self._flow_increment += per_second * seconds_passed
                self._last_flow_tick = now_ts

            # 当前帧显示值 = DB 真实值 + 尚未写入的增量（只增不减）
            display_flow = self._cached_flow + self._flow_increment

            # 车速
            base_speed = self.HOURLY_SPEED.get(hour, 50)
            speed = base_speed + random.uniform(-2, 2)
            speed = max(15, min(85, speed))

            # 检测数
            sim_count = max(real_detection_count, random.randint(4, 12))

            # 拥堵指数 (0-1)
            cong = min(sim_count / 20.0, 1.0)
            cong += random.uniform(-0.05, 0.05)
            cong = max(0, min(1.0, cong))

            # 拥堵等级文字
            cong10 = cong * 10
            if cong10 > 7:
                level = "Jam"
            elif cong10 > 4:
                level = "Busy"
            else:
                level = "Free"

            # 违规统计（用 DB 短键名映射给前端 WS 雷达图）
            ws_violations = {
                title: self._violations_from_db.get(title, 0)
                for title in VIOLATION_TITLES
            }

            # 活跃告警 = DB 中 pending 事件数
            active_alerts = sum(ws_violations.values()) % 20 + 1

            # ── 瞬时流速（用于趋势图，带自然波动）──
            hourly_rate = {
                0: 80, 1: 45, 2: 30, 3: 25, 4: 35, 5: 90,
                6: 280, 7: 620, 8: 850, 9: 680, 10: 520, 11: 580,
                12: 720, 13: 610, 14: 550, 15: 580, 16: 700, 17: 880,
                18: 950, 19: 780, 20: 520, 21: 380, 22: 240, 23: 150,
            }
            minute = datetime.now().minute
            base_rate = hourly_rate.get(hour, 100)
            # 在小时内按分钟做正弦微调 + 随机噪声，模拟自然波动
            minute_wave = math.sin(minute / 60.0 * math.pi * 2) * base_rate * 0.15
            noise = random.uniform(-base_rate * 0.08, base_rate * 0.08)
            flow_rate = max(10, int(base_rate + minute_wave + noise))

            return {
                "count": sim_count,
                "speed": f"{int(speed)} km/h",
                "level": level,
                "traffic_state": {
                    "Free": "畅通", "Busy": "缓行", "Jam": "拥堵"
                }.get(level, "畅通"),
                "stopped_count": 0,
                "stopped_ratio": 0.0,
                "analytics_configured": True,
                "violations": ws_violations,
                "today_flow": display_flow,
                "flow_scope": "system",
                "flow_rate": flow_rate,
                "congestion": round(cong, 2),
                "active_alerts": active_alerts,
            }

    def maybe_generate_alert(self, cam_id: str, cam_name: str,
                              clip_recorder=None) -> list:
        """
        随机生成模拟告警，频率适中（全局约 60-120 秒一次）。
        clip_recorder: 当前摄像头的事件视频缓冲器。
        """
        with self._data_lock:
            now = time.time()

            # 全局冷却：至少 60 秒
            if now - self._last_alert_time < 60:
                return []

            # 10% 概率触发（每帧调用，冷却后平均约 90 秒）
            if random.random() > 0.10:
                return []

            self._last_alert_time = now

        template = random.choice(self.ALERT_TEMPLATES)
        speed = random.randint(85, 130)
        count = random.randint(13, 22)
        desc = template["desc"].format(speed=speed, count=count)

        if clip_recorder is None:
            return []

        meta = {
            "event_code": template["event_code"],
            "stats": {
                "vehicle_count": random.randint(5, 18),
                "avg_speed": speed if "超速" in template["title"] else random.randint(25, 55),
            },
            "track_duration": round(random.uniform(3.0, 20.0), 1),
        }

        evidence = SimpleNamespace(
            video_path=None,
            snapshot_path=None,
            meta_data=meta,
            type=template["type"],
            title=template["title"],
            description=desc,
            timestamp=datetime.now(),
        )
        clip_recorder.prepare_event_clip([evidence])

        # ── 先写入 DB，拿到真实 ID ──
        db_id = self._save_alert_to_db(cam_id, template["type"],
                                        template["title"], desc,
                                        evidence.video_path, evidence.meta_data)

        alert = {
            "id": db_id,
            "time": datetime.now().strftime("%H:%M:%S"),
            "timestamp": datetime.now().isoformat(),
            "type": template["type"],
            "title": template["title"],
            "description": desc,
            "snapshot_path": None,
            "video_path": evidence.video_path,
            "tag": "Alert",
            "location": cam_name,
            "device_id": cam_id,
            "status": "pending",
            "meta_data": evidence.meta_data,
        }

        return [alert]

    def _save_alert_to_db(self, cam_id, etype, title, desc, video_path, meta) -> int:
        """将告警写入 DB 并返回真实 ID"""
        try:
            from app.core.database import SessionLocal
            from app.models.models import Event as EventModel
            db = SessionLocal()
            try:
                event = EventModel(
                    device_id=cam_id,
                    type=etype,
                    title=title,
                    description=desc,
                    timestamp=datetime.now(),
                    snapshot_path=None,
                    video_path=video_path,
                    meta_data=meta,
                    status="pending",
                )
                db.add(event)
                db.commit()
                db.refresh(event)
                return event.id
            finally:
                db.close()
        except Exception as e:
            print(f"[DemoStats] DB save error: {e}")
            return int(time.time() * 1000)


# 全局 DEMO 模拟器单例（线程安全，所有 worker 共享）
_demo_simulator: Optional[DemoStatsSimulator] = None

def _get_demo_simulator() -> DemoStatsSimulator:
    global _demo_simulator
    if _demo_simulator is None:
        _demo_simulator = DemoStatsSimulator()
    return _demo_simulator

# ── 中文绘制工具 ─────────────────────────────────────────────────────────────
_CN_FONT_PATH = "/System/Library/Fonts/STHeiti Medium.ttc"
_cn_font_cache: Dict[int, ImageFont.FreeTypeFont] = {}

def _get_cn_font(size: int = 18) -> ImageFont.FreeTypeFont:
    if size not in _cn_font_cache:
        try:
            _cn_font_cache[size] = ImageFont.truetype(_CN_FONT_PATH, size)
        except Exception:
            _cn_font_cache[size] = ImageFont.load_default()
    return _cn_font_cache[size]

def put_cn_text(img: np.ndarray, text: str, pos: tuple, color=(255, 255, 255), size: int = 18):
    """在 OpenCV 图像上绘制中文文字（通过 PIL）。"""
    pil_img = Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB))
    draw = ImageDraw.Draw(pil_img)
    draw.text(pos, text, font=_get_cn_font(size), fill=color)
    img[:] = cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)
from app.models.models import Event as EventModel, Device as DeviceModel, TrafficStats
from app.core.tracker import create_tracker
from app.core.simulation import sim_engine


# ── 3D Bounding Box 投影工具 ──────────────────────────────────────────────────

# 帧尺寸 640×360 下的默认相机内参（近似值，可通过环境变量覆盖）
_DEFAULT_CALIB = {
    "fx": float(os.getenv("CALIB_FX", "500")),
    "fy": float(os.getenv("CALIB_FY", "500")),
    "cx": float(os.getenv("CALIB_CX", "320")),
    "cy": float(os.getenv("CALIB_CY", "180")),
}


def _compute_3d_corners(b3d: dict) -> np.ndarray:
    """
    根据 MonoDINO 输出的 bbox_3d 计算 3D 包围盒 8 个顶点（相机坐标系）。
    KITTI 相机坐标系：X→右, Y→下, Z→前
    (x,y,z) 为盒底面中心。
    """
    h, w, l = b3d["h"], b3d["w"], b3d["l"]
    x, y, z, ry = b3d["x"], b3d["y"], b3d["z"], b3d["ry"]

    # 局部坐标 8 个顶点（底面 0-3，顶面 4-7）
    dx, dy, dz = l / 2, 0, w / 2
    corners = np.array([
        [ dx, 0,  dz],
        [ dx, 0, -dz],
        [-dx, 0, -dz],
        [-dx, 0,  dz],
        [ dx, -h,  dz],
        [ dx, -h, -dz],
        [-dx, -h, -dz],
        [-dx, -h,  dz],
    ])

    # 绕 Y 轴旋转 ry
    c, s = np.cos(ry), np.sin(ry)
    R = np.array([[c, 0, s], [0, 1, 0], [-s, 0, c]])
    corners = corners @ R.T

    # 平移到相机坐标
    corners += np.array([x, y, z])
    return corners


def _project_to_2d(corners: np.ndarray, calib: dict) -> tuple:
    """将 3D 点投影到 2D 像素坐标。返回 (pts_2d, all_valid)。"""
    fx, fy, cx, cy = calib["fx"], calib["fy"], calib["cx"], calib["cy"]
    zs = corners[:, 2]
    if (zs < 0.1).any():
        return None, False
    pts = np.zeros((len(corners), 2), dtype=np.int32)
    pts[:, 0] = (fx * corners[:, 0] / zs + cx).astype(int)
    pts[:, 1] = (fy * corners[:, 1] / zs + cy).astype(int)
    return pts, True


def draw_3d_box(frame, b3d: dict, color=(0, 200, 255), thickness=2, calib=None):
    """
    在画面上绘制 3D 立体包围盒（12 条棱 + 半透明底面）。
    """
    if calib is None:
        calib = _DEFAULT_CALIB
    corners = _compute_3d_corners(b3d)
    pts, ok = _project_to_2d(corners, calib)
    if not ok:
        return

    # 底面 0-1-2-3
    for i in range(4):
        cv2.line(frame, tuple(pts[i]), tuple(pts[(i + 1) % 4]), color, thickness)
    # 顶面 4-5-6-7
    for i in range(4):
        cv2.line(frame, tuple(pts[4 + i]), tuple(pts[4 + (i + 1) % 4]), color, thickness)
    # 四根柱 0-4, 1-5, 2-6, 3-7
    for i in range(4):
        cv2.line(frame, tuple(pts[i]), tuple(pts[i + 4]), color, thickness)

    # 前脸高亮（0-1-5-4 面，用较亮颜色画两条对角线）
    bright = tuple(min(c + 60, 255) for c in color)
    cv2.line(frame, tuple(pts[0]), tuple(pts[5]), bright, 1)
    cv2.line(frame, tuple(pts[1]), tuple(pts[4]), bright, 1)


# --- 流管理器 ---
class StreamManager:

    def __init__(self):
        # cam_id -> cv2.VideoCapture 或 "simulation" 标记
        self.streams: Dict[str, any] = {}
        # cam_id -> 设备信息 dict
        self.stream_info: Dict[str, dict] = {}
        # Latest unannotated JPEG for the camera-rule editor preview.
        self.latest_frames: Dict[str, bytes] = {}
        self.diagnostics: Dict[str, CameraDiagnostics] = {}
        self.running = False
        self.lock = threading.Lock()
        self.main_loop = None
        self._last_loaded_device_count: Optional[int] = None
        # 工作线程列表（用于 stop 时等待）
        self._threads: List[threading.Thread] = []
        self.scheduler = CameraScheduler()

    # ---------- 公共接口 ----------

    def start(self, db=None):
        """启动流管理器。db 可选，若提供则从数据库加载设备。"""
        if self.running:
            return
        self.running = True
        self.scheduler.start()

        devices = self._load_devices(db)
        if not devices and (db is None or self._last_loaded_device_count == 0):
            print("[StreamManager] No devices found. Loading default demo streams.")
            devices = self._default_devices()

        for dev in devices:
            self._start_device_stream(dev)

        print(f"[StreamManager] Started {len(devices)} stream(s).")

    def stop(self):
        """停止所有流"""
        self.running = False
        self.scheduler.stop()
        time.sleep(0.5)
        with self.lock:
            for cap in self.streams.values():
                if cap not in ("simulation", None):
                    try:
                        cap.release()
                    except Exception:
                        pass
            self.streams.clear()
            self.stream_info.clear()
            self.latest_frames.clear()
            self.diagnostics.clear()
        print("[StreamManager] Stopped.")

    def reload_streams(self, db):
        """
        重新从数据库加载设备配置，对差异进行增删。
        新增设备启动新线程；移除设备停止其流（下次帧读取时线程自然退出）。
        model_type 变更的设备会被重启（先移除再新增）。
        """
        devices = self._load_devices(db)
        new_ids = {d["cam_id"] for d in devices}
        with self.lock:
            old_ids = set(self.streams)

        # 构建新设备配置索引
        new_dev_map = {d["cam_id"]: d for d in devices}

        # 检测 model_type 变更的设备（需要重启）
        changed_ids = set()
        for cid in old_ids & new_ids:
            old_config = self.stream_info.get(cid, {})
            if any(old_config.get(field) != new_dev_map[cid].get(field)
                   for field in ("model_type", "video_path", "is_sim")):
                changed_ids.add(cid)
                print(f"[StreamManager] Stream configuration changed for {cid}")

        # Refresh live metadata after comparing restart-sensitive fields.
        # Camera workers read ai_enabled from this mapping on every frame, so
        # the AI switch takes effect without restarting the video stream.
        with self.lock:
            for cid in (old_ids & new_ids) - changed_ids:
                if cid in self.stream_info:
                    self.stream_info[cid].update(new_dev_map[cid])

        # 检测流已断开（cap 为 None，worker 已退出）的设备
        dead_ids = set()
        for cid in old_ids & new_ids:
            observation = self.get_diagnostics(cid)
            if self.streams.get(cid) is None and (
                observation is None or observation.snapshot(time.time())["stages"].get("capture", {}).get("status")
                not in {"opening", "waiting_source"}
            ):
                dead_ids.add(cid)
        if dead_ids:
            print(f"[StreamManager] Dead streams detected, restarting: {dead_ids}")

        # 停止已删除 + model_type 变更 + 已断开的设备
        for cid in (old_ids - new_ids) | changed_ids | dead_ids:
            with self.lock:
                cap = self.streams.pop(cid, None)
                self.stream_info.pop(cid, None)
                self.latest_frames.pop(cid, None)
            if cap not in ("simulation", None):
                try:
                    cap.release()
                except Exception:
                    pass
            print(f"[StreamManager] Removed stream: {cid}")

        # 启动新增 + model_type 变更 + 已断开的设备
        for dev in devices:
            if dev["cam_id"] not in old_ids or dev["cam_id"] in (changed_ids | dead_ids):
                self._start_device_stream(dev)
        with self.lock:
            for cid in self.diagnostics.keys() - new_ids:
                self.diagnostics.pop(cid, None)

    # ---------- 内部逻辑 ----------

    def _load_devices(self, db) -> List[dict]:
        """从数据库读取设备列表，解析为流配置"""
        if db is None:
            return []
        try:
            db_devices = db.query(DeviceModel).all()
            self._last_loaded_device_count = len(db_devices)

            result = []
            for i, dev in enumerate(db_devices):
                # Only explicitly online devices are allowed to open streams,
                # run inference, or contribute traffic/event statistics.
                if str(dev.status or "").strip().lower() != "online":
                    continue
                video_path = dev.video_path or ""
                result.append({
                    "cam_id": dev.id,
                    "name": dev.name,
                    "video_path": video_path,
                    "is_sim": video_path == "simulation",
                    "ai_enabled": dev.ai_enabled is not False,
                    "model_type": dev.model_type or "2d",
                })
            return result
        except Exception as e:
            self._last_loaded_device_count = None
            print(f"[StreamManager] DB read failed: {e}")
            return []

    def _default_devices(self) -> List[dict]:
        """
        当数据库中没有设备时的默认配置：
        扫描 frontend/public/videos/ 下的 demo 文件。
        """
        base_dir = os.path.dirname(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        )
        frontend_videos = os.path.join(
            base_dir, "..", "..", "frontend", "public", "videos"
        )
        frontend_videos = os.path.normpath(frontend_videos)

        demo_files = sorted(
            glob.glob(os.path.join(frontend_videos, "demo*.mov"))
            + glob.glob(os.path.join(frontend_videos, "demo*.mp4"))
        )

        if not demo_files:
            print(f"[StreamManager] No demo files found at: {frontend_videos}")
            return []

        return [
            {
                "cam_id": f"cam_{i}",
                "name": f"Demo Camera {i + 1}",
                "video_path": fpath,
                "is_sim": False,
                "ai_enabled": True,
            }
            for i, fpath in enumerate(demo_files)
        ]

    @staticmethod
    def _open_capture(video_path: str) -> Optional[cv2.VideoCapture]:
        """打开视频源，支持本地文件和 RTSP URL"""
        from app.core.paths import migrated_backend_path
        video_path = migrated_backend_path(video_path)
        is_rtsp = video_path.lower().startswith("rtsp://")
        if is_rtsp:
            os.environ["OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp"
            cap = cv2.VideoCapture(video_path, cv2.CAP_FFMPEG)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        else:
            cap = cv2.VideoCapture(video_path)
        # 手机拍摄的 MOV/MP4 常以元数据记录 90/270 度方向。OpenCV 在部分
        # Windows 环境默认不应用该元数据，导致画面侧倒且检测坐标失配。
        if cap.isOpened() and hasattr(cv2, "CAP_PROP_ORIENTATION_AUTO"):
            cap.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
        return cap if cap.isOpened() else None

    def _start_device_stream(self, dev: dict):
        """为单个设备打开视频源并启动处理线程"""
        cam_id = dev["cam_id"]
        video_path = dev["video_path"]
        is_sim = dev.get("is_sim", False)
        model_type = dev.get("model_type", "2d")   # 从设备配置读取，默认 2D
        is_rtsp = bool(video_path and video_path.lower().startswith("rtsp://"))
        source = "simulation" if is_sim or video_path == "simulation" else (
            "rtsp" if is_rtsp else "file" if video_path else "missing"
        )
        diagnostics = CameraDiagnostics(source, model_type)
        diagnostics.record("capture", "opening" if source != "missing" else "source_missing")
        with self.lock:
            self.diagnostics[cam_id] = diagnostics

        if is_sim or video_path == "simulation":
            print(f"[StreamManager] Initializing sim stream: {cam_id}")
            with self.lock:
                self.streams[cam_id] = "simulation"
                self.stream_info[cam_id] = dev
            t = threading.Thread(
                target=self._camera_worker,
                args=(cam_id, "simulation", model_type, video_path, dev, diagnostics),
                daemon=True,
                name=f"stream-{cam_id}",
            )
            t.start()
            self._threads.append(t)
            return

        if not video_path:
            print(f"[StreamManager] Skip {cam_id}: no video_path configured.")
            return

        if is_rtsp:
            # RTSP 流：不等待立即可用，在 worker 内部重试连接
            print(f"[StreamManager] RTSP stream {cam_id}: {video_path}")
            with self.lock:
                self.streams[cam_id] = None   # 占位，worker 内部会建立连接
                self.stream_info[cam_id] = dev
            t = threading.Thread(
                target=self._camera_worker,
                args=(cam_id, "rtsp", model_type, video_path, dev, diagnostics),
                daemon=True,
                name=f"stream-{cam_id}",
            )
            t.start()
            self._threads.append(t)
        else:
            cap = StreamManager._open_capture(video_path)
            if cap:
                with self.lock:
                    self.streams[cam_id] = cap
                    self.stream_info[cam_id] = dev
                print(f"[StreamManager] Opened stream {cam_id}: {video_path}")
                t = threading.Thread(
                    target=self._camera_worker,
                    args=(cam_id, cap, model_type, video_path, dev, diagnostics),
                    daemon=True,
                    name=f"stream-{cam_id}",
                )
                t.start()
                self._threads.append(t)
            else:
                diagnostics.record("capture", "open_failed")
                print(f"[StreamManager] ERROR: Cannot open {video_path} for {cam_id}")

    def _camera_worker(self, cam_id: str, cap, model_type: str = "2d", video_path: str = "",
                       worker_info=None, diagnostics=None):
        """单路摄像头的帧读取、推理、广播主循环"""
        is_rtsp = (cap == "rtsp")
        src_label = video_path if is_rtsp else os.path.basename(video_path or "")
        print(f"[StreamWorker] Started: {cam_id} (model: {model_type}, src: {src_label})")

        if worker_info is None:
            worker_info = self.stream_info.get(cam_id)
        if diagnostics is None:
            diagnostics = self.get_diagnostics(cam_id) or CameraDiagnostics(
                "rtsp" if is_rtsp else "simulation" if cap == "simulation" else "file", model_type)
        if self.stream_info.get(cam_id) is not worker_info:
            return
        local_perception = PerceptionEngine()
        tracker = create_tracker()
        print(f"[StreamWorker] {cam_id} tracker: {tracker.name}")
        rule_engine = AnomalyDetector(device_id=cam_id)
        inf_worker = InferenceWorker(
            local_perception,
            model_type=model_type,
            video_path=video_path,
            device_id=cam_id,
            scheduler=self.scheduler if model_type != "3d" else None,
            tracking_low_confidence=getattr(tracker, "low_confidence_threshold", None),
        )
        inf_worker.start()
        diagnostics.scheduler = inf_worker.scheduler

        # DEMO 模式：使用全局共享模拟器（单例）
        demo_sim = _get_demo_simulator() if DEMO_MODE else None
        cam_name = self.stream_info.get(cam_id, {}).get("name", str(cam_id))

        # 获取该视频对应的相机内参，缩放到显示分辨率 640x360
        from app.core.perception import get_calib_for_video, scale_calib
        orig_calib = get_calib_for_video(video_path) if video_path else _DEFAULT_CALIB
        local_calib = scale_calib(orig_calib, 640, 360)

        # RTSP 模式：持续等待流就绪（不设超时上限，每5秒重试）
        if is_rtsp:
            cap = None
            print(f"[StreamWorker] {cam_id} waiting for RTSP stream: {video_path}")
            while cap is None:
                if not self.running or cam_id not in self.streams or self.stream_info.get(cam_id) is not worker_info:
                    inf_worker.running = False
                    return
                cap = StreamManager._open_capture(video_path)
                if cap:
                    # 跳过前几帧，避免接入点解码错误
                    for _ in range(3):
                        cap.read()
                    print(f"[StreamWorker] {cam_id} RTSP connected")
                    with self.lock:
                        if self.stream_info.get(cam_id) is not worker_info:
                            cap.release()
                            inf_worker.running = False
                            return
                        self.streams[cam_id] = cap
                    break
                diagnostics.record("capture", "waiting_source")
                time.sleep(5)
                print(f"[StreamWorker] {cam_id} RTSP still waiting ...")

        # 获取视频原始帧率
        if cap == "simulation":
            source_fps = 24.0
            frame_duration = 1.0 / source_fps
        else:
            source_fps = cap.get(cv2.CAP_PROP_FPS)
            if not math.isfinite(source_fps) or source_fps <= 0 or source_fps > 120:
                source_fps = 24.0
            frame_duration = 1.0 / source_fps
            print(f"[StreamWorker] {cam_id} source FPS: {source_fps}")

        fps_curr = 0.0
        fps_start_time = time.time()
        frame_count = 0
        last_stats_write = time.time()
        last_stats_attempt = 0.0
        stream_start_time = time.time()  # 推流开始时间

        # Scheduling retains only one pending frame and one completed result per camera.
        last_valid_inference = None
        last_observation_time = None
        last_inference_outcome = "waiting"
        inference_signature = None
        last_inference_frame_id = None
        ai_enabled = self.stream_info.get(cam_id, {}).get("ai_enabled", True)
        previous_ai_enabled = None
        # Display overlays follow the current image. Only real observations
        # update the tracker, traffic statistics and anomaly rules.
        clip_detections = []
        preview_overlay = PreviewOverlay()
        last_overlay_warning = -math.inf

        loop_mode = True  # 是否循环播放
        # Preview follows the source (up to 30 FPS) independently of inference.
        # An explicitly configured legacy STREAM_FPS remains an operator limit.
        default_preview_fps = "8" if model_type == "3d" else "30"
        target_fps = min(source_fps, float(os.getenv("STREAM_FPS", default_preview_fps)))
        inf_worker.set_source_fps(min(target_fps, source_fps))
        skip_fraction = 0.
        target_duration = 1.0 / target_fps
        next_frame_at = time.monotonic()
        clip_recorder = EventClipRecorder(
            cam_id,
            30.0,
            pre_seconds=anomaly_config.get("event_clip_pre_seconds", 5.0),
            post_seconds=anomaly_config.get("event_clip_post_seconds", 5.0),
            annotate_violations=False,
        )

        while self.running:
            if cam_id not in self.streams or self.stream_info.get(cam_id) is not worker_info:
                break

            loop_start = time.time()
            captured_at = loop_start
            has_new_inference = False
            final_detections = []
            triggered_events = []
            display_frame = None
            raw_preview = None
            inference_fresh = False
            should_infer = False
            overlay_status = "waiting_inference"
            active_stage = "capture"
            try:
                # --- 1. 读帧 ---
                if cap == "simulation":
                    frame = sim_engine.get_frame()
                    if frame is None:
                        diagnostics.record("capture", "waiting_source")
                        time.sleep(0.1)
                        continue
                else:
                    # 跳帧：以 target_fps 的速率读帧，丢弃中间帧
                    if source_fps > target_fps:
                        skip_fraction += max(0., source_fps / target_fps - 1)
                        skip = int(skip_fraction)
                        skip_fraction -= skip
                        for _ in range(skip):
                            cap.grab()  # 丢弃中间帧

                    # Each blocking grab consumes a source frame. Reading
                    # three per preview had divided live-camera FPS by three.
                    ret, frame = cap.read()

                    if not ret:
                        if is_rtsp:
                            diagnostics.record("capture", "reconnecting")
                            print(f"[StreamWorker] {cam_id} RTSP dropped, reconnecting ...")
                            cap.release()
                            cap = None
                            for _ in range(10):
                                if not self.running or cam_id not in self.streams or self.stream_info.get(cam_id) is not worker_info:
                                    break
                                time.sleep(1)
                                cap = StreamManager._open_capture(video_path)
                                if cap:
                                    with self.lock:
                                        if self.stream_info.get(cam_id) is not worker_info:
                                            cap.release()
                                            cap = None
                                            break
                                        self.streams[cam_id] = cap
                                    print(f"[StreamWorker] {cam_id} RTSP reconnected")
                                    break
                            if not cap:
                                diagnostics.record("capture", "reconnect_failed")
                                with self.lock:
                                    if self.stream_info.get(cam_id) is worker_info:
                                        self.streams[cam_id] = None
                                print(f"[StreamWorker] {cam_id} RTSP reconnect failed, stopping")
                                break
                            continue
                        elif loop_mode:
                            diagnostics.record("capture", "rewinding")
                            diagnostics.record("inference", "warming")
                            cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                            stream_start_time = time.time()
                            last_valid_inference = None
                            last_observation_time = None
                            inf_worker.reset_stream()
                            tracker.reset()
                            rule_engine.deactivate()
                            clip_recorder.reset_prebuffer()
                            clip_detections = []
                            preview_overlay.clear()
                            continue
                        else:
                            diagnostics.record("capture", "ended")
                            print(f"[StreamWorker] {cam_id} stream ended")
                            break

                captured_at = time.time()
                frame_count += 1
                diagnostics.record("capture", "reading", at=captured_at, success=True, frame_id=frame_count)

                # 计算实际 FPS
                if frame_count % 10 == 0:
                    now = time.time()
                    dur = now - fps_start_time
                    if dur > 0:
                        fps_curr = 10 / dur
                    fps_start_time = now

                # --- 2. 缩放 + 编码 ---
                active_stage = "preview"
                small_frame = cv2.resize(frame, (640, 360))
                encoded, buffer = cv2.imencode('.jpg', small_frame)
                if not encoded:
                    raise ValueError("Preview JPEG encoding failed")
                jpg_bytes = buffer.tobytes()
                raw_preview = jpg_bytes

                ai_enabled = self.stream_info.get(cam_id, {}).get("ai_enabled", True)
                profile = get_detection_profile(cam_id)
                signature = json.dumps({
                    "inference": profile["inference_classes"],
                    "analytics": profile["analytics_classes"],
                    "thresholds": profile["class_thresholds"],
                    "rules": get_camera_rules(cam_id).get("updated_at"),
                }, sort_keys=True)
                should_infer = ai_enabled and bool(profile["inference_classes"])
                if signature != inference_signature:
                    inf_worker.reset_stream(enabled=should_infer)
                    tracker.reset()
                    rule_engine.deactivate()
                    clip_detections = []
                    preview_overlay.clear()
                    last_valid_inference = None
                    last_observation_time = None
                    last_inference_outcome = "warming"
                    diagnostics.record("inference", "warming")
                    inference_signature = signature
                display_frame = small_frame.copy()
                active_stage = "inference"
                if should_infer:
                    inf_worker.process_frame(frame_count, jpg_bytes, captured_at=captured_at)
                    inference_result = inf_worker.get_result()
                    if inference_result is not None:
                        last_inference_outcome = inference_result.status
                        observation_time = inference_result.frame.captured_at
                        if last_inference_outcome == "ok" and not 0 <= captured_at - observation_time <= FRAME_FRESH_SECONDS:
                            last_inference_outcome = "stale"
                        if last_inference_outcome == "ok":
                            # Analyze the exact inference image without replaying
                            # it over the newer live preview.
                            matched = cv2.imdecode(np.frombuffer(inference_result.frame.jpeg, np.uint8), cv2.IMREAD_COLOR)
                            if matched is not None:
                                if (last_observation_time is not None
                                        and not 0 < observation_time - last_observation_time <= FRAME_FRESH_SECONDS):
                                    tracker.reset()
                                    rule_engine.deactivate()
                                last_observation_time = observation_time
                                last_valid_inference = time.monotonic()
                                has_new_inference = True
                                last_inference_frame_id = inference_result.frame.frame_id
                                final_detections = [detection for detection in tracker.update(
                                    inference_result.detections, frame=matched
                                ) if detection.get("observed", True)]
                                diagnostics.record("inference", "ok", success=True,
                                                   frame_id=inference_result.frame.frame_id,
                                                   captured_at=observation_time,
                                                   jpeg=inference_result.frame.jpeg,
                                                   service_counts=inference_result.service_counts,
                                                   detector_counts=class_counts(inference_result.detections),
                                                   tracking_only_counts=class_counts(
                                                       item for item in inference_result.detections if item.get("tracking_only")
                                                   ),
                                                   tracked_counts=class_counts(final_detections))
                                preview_overlay.observe(matched, final_detections, observation_time)
                            else:
                                diagnostics.record("inference", "invalid_frame")
                                last_inference_outcome = "invalid_frame"
                        else:
                            diagnostics.record("inference", last_inference_outcome,
                                               frame_id=inference_result.frame.frame_id, captured_at=observation_time)
                            clip_detections = []
                            preview_overlay.clear()
                else:
                    diagnostics.record("inference", "ai_disabled" if not ai_enabled else "no_classes")
                    inf_worker.get_result()
                    if previous_ai_enabled is not False:
                        inf_worker.reset_stream(enabled=False)
                        tracker.reset()
                        rule_engine.deactivate()
                    last_valid_inference = None
                    last_observation_time = None
                    clip_detections = []
                    preview_overlay.clear()
                previous_ai_enabled = should_infer
                inference_fresh = (
                    should_infer and last_valid_inference is not None
                    and time.monotonic() - last_valid_inference <= FRAME_FRESH_SECONDS
                    and last_observation_time is not None and 0 <= captured_at - last_observation_time <= FRAME_FRESH_SECONDS
                    and last_inference_outcome == "ok"
                )
                if not inference_fresh:
                    overlay_status = "waiting_inference" if should_infer else "disabled"
                    clip_detections = []
                    preview_overlay.clear()
                else:
                    try:
                        clip_detections = preview_overlay.render(display_frame, captured_at)
                        overlay_status = "ready"
                    except Exception:
                        overlay_status = "failed"
                        preview_overlay.clear()
                        clip_detections = []
                        if time.monotonic()-last_overlay_warning >= 30:
                            logger.warning("Preview tracking failed for camera %s", cam_id, exc_info=True)
                            last_overlay_warning = time.monotonic()

                active_stage = "rules"
                clip_recorder.configure(
                    anomaly_config.get("event_clip_pre_seconds", 5.0),
                    anomaly_config.get("event_clip_post_seconds", 5.0),
                )
                clip_recorder.add_frame(frame, clip_detections, captured_at=captured_at,
                                        detection_frame_size=(640, 360))

                if ai_enabled and has_new_inference and clip_recorder.pre_roll_ready():
                    triggered_events = rule_engine.update(
                        final_detections,
                        observation_time,
                        frame_size=(display_frame.shape[1], display_frame.shape[0]),
                    )
                    analytics = rule_engine.analytics_configured
                    diagnostics.record("rules", "evaluated" if analytics else "no_lane",
                                       success=analytics, captured_at=observation_time,
                                       lane_vehicle_count=rule_engine.current_vehicle_count if analytics else None,
                                       events=len(triggered_events) if analytics else None)
                else:
                    triggered_events = []
                    if not should_infer or not inference_fresh or has_new_inference:
                        diagnostics.record("rules", "disabled" if not should_infer else
                                           "waiting_inference" if not inference_fresh else "waiting_pre_roll")

                # --- 6. 处理事件快照 ---
                # The displayed frame enters the compressed pre-roll before
                # an event is scheduled, so the trigger moment is preserved.
                if triggered_events:
                    clip_recorder.prepare_event_clip(triggered_events, rules=get_camera_rules(cam_id),
                                                     settings=anomaly_config)

            except Exception as e:
                diagnostics.record(active_stage, "failed")
                if active_stage in ("capture", "preview", "inference"):
                    inference_fresh = False
                    clip_detections = []
                    preview_overlay.clear()
                    overlay_status = "failed"
                print(f"[StreamWorker] Error in {cam_id}: {e}")
                triggered_events = []
                if display_frame is None:
                    display_frame = np.zeros((360, 640, 3), dtype=np.uint8)

            if self.stream_info.get(cam_id) is not worker_info:
                break
            # 保存事件到 DB
            if triggered_events:
                event_saved = rule_engine.save_events(triggered_events)
                diagnostics.record("event_store", "written" if event_saved else "write_failed",
                                   success=bool(event_saved), count=len(triggered_events))

            # 每60秒写一条 traffic_stats 记录
            now_ts = time.time()
            if (now_ts - last_stats_write >= STATS_INTERVAL_SECONDS
                    and now_ts - last_stats_attempt >= 5 and inference_fresh):
                last_stats_attempt = now_ts
                write_stage = "traffic_stats"
                try:
                    from app.core.database import SessionLocal
                    g = rule_engine.get_global_stats()
                    db_s = SessionLocal()
                    try:
                        stat = TrafficStats(
                            device_id=cam_id,
                            vehicle_count=int(g.get('today_flow', 0)),
                            avg_speed=float(g.get('avg_speed', 0)),
                            congestion_level=float(g.get('congestion', 0)) / 10.0,
                        )
                        db_s.add(stat)
                        db_s.commit()
                        last_stats_write = now_ts
                        diagnostics.record(write_stage, "written", success=True)
                        write_stage = "congestion_sample"
                        monitor = rule_engine.congestion_monitor
                        observed_at = monitor.last_time
                        if (not DEMO_MODE and rule_engine.analytics_configured and monitor.metric_profile
                                and observed_at is not None and 0 <= now_ts - observed_at <= monitor.MAX_OBSERVATION_GAP):
                            db_s.add(TrafficCongestionSample(
                                device_id=cam_id,
                                observed_at=datetime.fromtimestamp(observed_at, timezone.utc).replace(tzinfo=None),
                                score=rule_engine.congestion_metrics["score"],
                                profile=monitor.metric_profile,
                                policy=monitor.metric_policy,
                            ))
                            db_s.commit()
                            diagnostics.record(write_stage, "written", success=True, captured_at=observed_at)
                        else:
                            diagnostics.record(write_stage, "demo_mode" if DEMO_MODE else
                                               "no_lane" if not rule_engine.analytics_configured else "no_fresh_observation")
                    finally:
                        db_s.close()
                except Exception as e:
                    diagnostics.record(write_stage, "write_failed")
                    print(f"[StreamWorker] Stats write error: {e}")

            # --- 7. 编码并广播 ---
            encoded, buffer = cv2.imencode(
                '.jpg', display_frame, [int(cv2.IMWRITE_JPEG_QUALITY), 60]
            )
            if not encoded:
                diagnostics.record("preview", "failed")
                continue
            jpeg_bytes = buffer.tobytes()
            with self.lock:
                if self.stream_info.get(cam_id) is not worker_info:
                    break
                self.latest_frames[cam_id] = jpeg_bytes
            b64_img = base64.b64encode(jpeg_bytes).decode('utf-8')

            g_stats = rule_engine.get_global_stats()

            ws_events = []
            for e in triggered_events:
                ws_events.append({
                    "id": e.id or int(time.time() * 1000),
                    "time": e.timestamp.strftime("%H:%M:%S"),
                    "timestamp": e.timestamp.isoformat(),
                    "type": e.type,
                    "title": e.title,
                    "description": e.description,
                    "snapshot_path": e.snapshot_path,
                    "video_path": e.video_path,
                    "tag": "Alert",
                })

            # ── DEMO 模式：用模拟统计数据覆盖真实数据 ──
            if demo_sim and ai_enabled and g_stats.get("analytics_configured", False):
                demo_stats = demo_sim.get_stats(len(final_detections), device_id=cam_id)
                broadcast_stats = demo_stats

                # 生成模拟告警事件（传入当前帧用于截图）
                demo_alerts = demo_sim.maybe_generate_alert(
                    cam_id, cam_name, clip_recorder=clip_recorder)
                ws_events.extend(demo_alerts)
            else:
                broadcast_stats = {
                    "count": int(g_stats['current_count']),
                    "speed": f"{int(g_stats['avg_speed'])} km/h",
                    "violations": g_stats['violations'],
                    "today_flow": int(g_stats['today_flow']),
                    "flow_scope": "camera",
                    "congestion": float(g_stats['congestion']),
                    "active_alerts": int(g_stats['active_alerts']),
                    "stopped_count": int(g_stats['stopped_count']),
                    "stopped_ratio": float(g_stats['stopped_ratio']),
                    "traffic_state": g_stats['traffic_state'],
                    "level": g_stats['traffic_state'],
                    "analytics_configured": bool(g_stats['analytics_configured']),
                }

            broadcast_stats["data_status"] = "ok" if inference_fresh else ("disabled" if not should_infer else "stale")
            payload = {
                "type": "frame_update",
                "cam_id": cam_id,
                "cam_name": self.stream_info.get(cam_id, {}).get("name", cam_id),
                "model_type": model_type,
                "ai_enabled": self.stream_info.get(cam_id, {}).get("ai_enabled", True),
                "inference_status": "ok" if inference_fresh else ("disabled" if not should_infer else "stale"),
                "frame_id": frame_count,
                "stream_generation": diagnostics.generation,
                "timestamp": captured_at,
                "detections": clip_detections,
                # Preview-only predictions must be replaced with every image;
                # failed/expired predictions explicitly clear old boxes.
                "detections_updated": True,
                "overlay_mode": "preview_tracking",
                "detection_settings": get_detection_profile(cam_id),
                "image": f"data:image/jpeg;base64,{b64_img}",
                "image_width": int(display_frame.shape[1]),
                "image_height": int(display_frame.shape[0]),
                "latest_events": ws_events,
                "stats": broadcast_stats,
            }
            handed_off = self._broadcast_safe(payload)
            diagnostics.record("preview", overlay_status, success=raw_preview is not None,
                               jpeg=raw_preview,
                               captured_at=captured_at, frame_id=frame_count, handed_off=handed_off,
                               basis_frame_id=last_inference_frame_id if inference_fresh else None,
                               overlay_counts=class_counts(clip_detections),
                               visible_counts=class_counts(visible_detections(clip_detections, payload["detection_settings"])))
            inf_worker.note_preview()
            # Pace against absolute deadlines: rounded OS sleeps must not
            # accumulate into a progressively slower video clock.
            next_frame_at += target_duration
            delay = next_frame_at - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            elif delay < -target_duration:
                next_frame_at = time.monotonic()

        clip_recorder.close()
        inf_worker.running = False
        owns_capture = False
        with self.lock:
            if self.stream_info.get(cam_id) is worker_info:
                owns_capture = self.streams.get(cam_id) is cap
                self.streams[cam_id] = None
        if owns_capture and cap not in (None, "simulation"):
            cap.release()
        print(f"[StreamWorker] Stopped: {cam_id}")

    def _broadcast_safe(self, payload):
        """线程安全广播"""
        try:
            if self.main_loop and self.main_loop.is_running():
                return ws_manager.broadcast_threadsafe(payload, self.main_loop)
        except Exception:
            pass
        return False

    def set_main_loop(self, loop):
        self.main_loop = loop

    def get_latest_frame(self, cam_id: str) -> Optional[bytes]:
        with self.lock:
            frame = self.latest_frames.get(cam_id)
            return bytes(frame) if frame is not None else None

    def get_diagnostics(self, cam_id: str) -> Optional[CameraDiagnostics]:
        with self.lock:
            return self.diagnostics.get(cam_id)


stream_manager = StreamManager()
