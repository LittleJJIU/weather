#!/usr/bin/env python3
"""
演示数据生成器 (Demo Data Generator)
====================================
为录制演示视频注入逼真的伪造数据到数据库：
  1. 从源视频 (source-2d / compressed) 提取真实帧作为事件截图
  2. 事件记录（多种违规类型，数量适中，分布在今天各时段）
  3. 交通统计（今天各小时的流量/车速/拥堵数据）

使用方法：
  cd backend/weather-api
  python -m scripts.data.generate_demo_data          # 注入数据
  python -m scripts.data.generate_demo_data --clean  # 清空后重新注入
"""

import sys
import os
import random
import cv2
from pathlib import Path
from datetime import datetime, timedelta

BACKEND_ROOT = Path(__file__).resolve().parents[2]
PROJECT_ROOT = BACKEND_ROOT.parent.parent
sys.path.insert(0, str(BACKEND_ROOT))

from app.core.database import SessionLocal, engine
from app.core.event_types import (
    CONGESTION_WARNING,
    ILLEGAL_LANE_CHANGE,
    ILLEGAL_PARKING,
    SPEEDING,
    TRAFFIC_STATE_EVENT_TITLES,
    VIOLATION_EVENT_TITLES,
    WRONG_WAY,
)
from app.models.models import Event, TrafficStats, Device


# ── 配置 ──────────────────────────────────────────────────────────────────────
NUM_EVENTS = 35            # 事件总数（适中，不过多）
HOURS_BACK = 8             # 事件最早分布到今天多少小时前

# 源视频目录（用于提取截图）
SOURCE_VIDEO_DIRS = [
    str(PROJECT_ROOT / "frontend" / "public" / "rtsp_videos" / "compressed"),  # 带标注
    str(PROJECT_ROOT / "frontend" / "public" / "rtsp_videos" / "source-2d"),   # 无标注
]

# 截图保存目录
SNAPSHOT_DIR = str(BACKEND_ROOT / "app" / "static" / "events")

# 违规事件模板（保持原有标题不变）
VIOLATION_TEMPLATES = [
    {
        "type": "danger",
        "event_code": SPEEDING,
        "title": VIOLATION_EVENT_TITLES[SPEEDING],
        "descriptions": [
            "车速 {speed} km/h（限速 80，3D测速）",
            "车辆超速通过监控区域，实测 {speed} km/h",
            "检测到高速行驶车辆，时速 {speed} km/h，超出限速",
        ],
        "weight": 30,
        "speed_range": (85, 140),
    },
    {
        "type": "warning",
        "event_code": ILLEGAL_LANE_CHANGE,
        "title": VIOLATION_EVENT_TITLES[ILLEGAL_LANE_CHANGE],
        "descriptions": [
            "车辆在禁止变道区域变更车道",
            "检测到车辆违规变更车道，持续跟踪 {dur} 秒",
        ],
        "weight": 20,
        "speed_range": (30, 65),
    },
    {
        "type": "danger",
        "event_code": WRONG_WAY,
        "title": VIOLATION_EVENT_TITLES[WRONG_WAY],
        "descriptions": [
            "车辆行驶方向与车道方向相反",
            "检测到逆向行驶车辆，存在严重安全隐患",
        ],
        "weight": 10,
        "speed_range": (20, 50),
    },
    {
        "type": "warning",
        "event_code": ILLEGAL_PARKING,
        "title": VIOLATION_EVENT_TITLES[ILLEGAL_PARKING],
        "descriptions": [
            "车辆在非停车区域长时间停留",
            "车辆在主干道违规停车超过 {dur} 秒",
        ],
        "weight": 15,
        "speed_range": (0, 5),
    },
    {
        "type": "warning",
        "event_code": CONGESTION_WARNING,
        "title": TRAFFIC_STATE_EVENT_TITLES[CONGESTION_WARNING],
        "descriptions": [
            "当前区域车辆数 {count}，平均通行速度低",
            "检测到交通拥堵，区域内 {count} 辆车辆滞留",
        ],
        "weight": 15,
        "speed_range": (5, 25),
    },
]

# 状态分布
STATUS_WEIGHTS = {
    "pending": 40,
    "confirmed": 40,
    "ignored": 20,
}

# 每小时流量模板（模拟城市交通曲线）
HOURLY_TRAFFIC_PROFILE = {
    0: (80, 65, 0.1),    1: (45, 70, 0.05),   2: (30, 72, 0.03),
    3: (25, 75, 0.02),   4: (35, 73, 0.04),   5: (90, 68, 0.08),
    6: (280, 55, 0.25),  7: (620, 42, 0.55),  8: (850, 35, 0.78),
    9: (680, 40, 0.6),   10: (520, 48, 0.45), 11: (580, 46, 0.5),
    12: (720, 38, 0.62), 13: (610, 43, 0.52), 14: (550, 47, 0.48),
    15: (580, 45, 0.5),  16: (700, 38, 0.6),  17: (880, 30, 0.82),
    18: (950, 28, 0.9),  19: (780, 35, 0.7),  20: (520, 48, 0.45),
    21: (380, 55, 0.32), 22: (240, 60, 0.2),  23: (150, 62, 0.15),
}


# ── 从源视频提取截图 ──────────────────────────────────────────────────────────

def extract_snapshots_from_videos(num_snapshots: int) -> list:
    """
    从源视频中随机抽帧，保存为事件截图 jpg。
    优先使用带标注视频（compressed），其次无标注（source-2d）。
    返回 snapshot_path 列表（如 "/static/events/demo_snap_001.jpg"）。
    """
    # 收集所有可用的视频文件
    video_files = []
    for vdir in SOURCE_VIDEO_DIRS:
        if os.path.exists(vdir):
            for f in os.listdir(vdir):
                if f.endswith((".mp4", ".mov", ".avi")) and not f.startswith("."):
                    video_files.append(os.path.join(vdir, f))

    if not video_files:
        print("  ⚠️  未找到源视频，跳过截图提取")
        return []

    os.makedirs(SNAPSHOT_DIR, exist_ok=True)
    paths = []
    per_video = max(1, num_snapshots // len(video_files)) + 1

    print(f"  📹 从 {len(video_files)} 个视频提取截图...")

    for vpath in video_files:
        cap = cv2.VideoCapture(vpath)
        if not cap.isOpened():
            print(f"    ⚠️  无法打开: {os.path.basename(vpath)}")
            continue

        total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
        if total_frames < 10:
            cap.release()
            continue

        # 在视频中段取帧（避开开头和结尾）
        start = int(total_frames * 0.1)
        end = int(total_frames * 0.9)
        sample_positions = sorted(random.sample(range(start, end), min(per_video, end - start)))

        extracted = 0
        for pos in sample_positions:
            cap.set(cv2.CAP_PROP_POS_FRAMES, pos)
            ret, frame = cap.read()
            if not ret:
                continue

            # 缩放到 640x360（与系统显示分辨率一致）
            frame = cv2.resize(frame, (640, 360))

            filename = f"demo_snap_{len(paths):03d}.jpg"
            filepath = os.path.join(SNAPSHOT_DIR, filename)
            cv2.imwrite(filepath, frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
            paths.append(f"/static/events/{filename}")
            extracted += 1

            if len(paths) >= num_snapshots:
                break

        cap.release()
        vname = os.path.basename(vpath)
        print(f"    ✓ {vname}: 提取了 {extracted} 帧")

        if len(paths) >= num_snapshots:
            break

    print(f"  🖼️  共提取 {len(paths)} 张截图")
    return paths


# ── 工具函数 ──────────────────────────────────────────────────────────────────

def _weighted_choice(templates):
    total = sum(t["weight"] for t in templates)
    r = random.uniform(0, total)
    acc = 0
    for t in templates:
        acc += t["weight"]
        if r <= acc:
            return t
    return templates[-1]


def _random_status():
    total = sum(STATUS_WEIGHTS.values())
    r = random.uniform(0, total)
    acc = 0
    for status, weight in STATUS_WEIGHTS.items():
        acc += weight
        if r <= acc:
            return status
    return "pending"


# ── 生成事件 ──────────────────────────────────────────────────────────────────

def generate_events(db, device_ids, snapshot_paths):
    """生成事件记录，使用从源视频提取的截图"""
    now = datetime.now()
    events = []

    for i in range(NUM_EVENTS):
        template = _weighted_choice(VIOLATION_TEMPLATES)

        # 时间分布：偏向近期（指数衰减）
        hours_ago = min(random.expovariate(0.4), HOURS_BACK)
        ts = now - timedelta(hours=hours_ago,
                             minutes=random.randint(0, 59),
                             seconds=random.randint(0, 59))

        device_id = random.choice(device_ids) if device_ids else "cam-01"

        # 填充描述模板
        speed = random.randint(*template["speed_range"])
        dur = round(random.uniform(5.0, 60.0), 1)
        count = random.randint(13, 25)
        desc = random.choice(template["descriptions"]).format(
            speed=speed, dur=dur, count=count
        )

        # 截图：使用提取的真实帧
        snapshot = random.choice(snapshot_paths) if snapshot_paths else None

        meta = {
            "event_code": template["event_code"],
            "trigger_val": f"demo_{i}",
            "stats": {
                "vehicle_count": random.randint(3, 20),
                "avg_speed": speed,
            },
            "track_duration": round(random.uniform(2.0, 30.0), 1),
        }
        if template["event_code"] == SPEEDING:
            meta["bbox"] = [
                random.randint(50, 300), random.randint(50, 200),
                random.randint(350, 600), random.randint(250, 340),
            ]

        event = Event(
            device_id=device_id,
            type=template["type"],
            title=template["title"],
            description=desc,
            timestamp=ts,
            snapshot_path=snapshot,
            meta_data=meta,
            status=_random_status(),
        )
        events.append(event)

    db.add_all(events)
    db.commit()
    print(f"  ✅ 已注入 {len(events)} 条事件记录")

    # 打印分布
    from collections import Counter
    titles = Counter(e.title for e in events)
    for title, cnt in titles.most_common():
        print(f"     - {title}: {cnt} 条")


# ── 生成流量统计 ──────────────────────────────────────────────────────────────

def generate_traffic_stats(db, device_ids):
    """生成今日交通流量统计数据"""
    now = datetime.now()
    current_hour = now.hour
    records = []

    for hour in range(current_hour + 1):
        profile = HOURLY_TRAFFIC_PROFILE.get(hour, (100, 50, 0.2))
        base_flow, base_speed, base_cong = profile

        # 每小时 2-4 条记录
        num_records = random.randint(2, 4)
        for j in range(num_records):
            minute = random.randint(0, 59)
            ts = now.replace(hour=hour, minute=minute, second=0, microsecond=0)

            flow = max(0, base_flow + random.randint(-20, 20))
            speed = max(5, base_speed + random.uniform(-3, 3))
            cong = max(0, min(1.0, base_cong + random.uniform(-0.05, 0.05)))

            device_id = random.choice(device_ids) if device_ids else "global"

            stat = TrafficStats(
                device_id=device_id,
                timestamp=ts,
                vehicle_count=flow,
                avg_speed=round(speed, 1),
                congestion_level=round(cong, 3),
            )
            records.append(stat)

    db.add_all(records)
    db.commit()
    print(f"  ✅ 已注入 {len(records)} 条流量统计记录")


# ── 清理 ──────────────────────────────────────────────────────────────────────

def clean_demo_data(db):
    """清空现有的事件和统计数据"""
    today_start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0)

    deleted_events = db.query(Event).filter(
        Event.timestamp >= today_start
    ).delete(synchronize_session=False)

    deleted_stats = db.query(TrafficStats).filter(
        TrafficStats.timestamp >= today_start
    ).delete(synchronize_session=False)

    db.commit()
    print(f"  🗑️  已清理：{deleted_events} 条事件，{deleted_stats} 条统计")

    # 清理 demo 截图
    if os.path.exists(SNAPSHOT_DIR):
        removed = 0
        for f in os.listdir(SNAPSHOT_DIR):
            if f.startswith("demo_snap_"):
                os.remove(os.path.join(SNAPSHOT_DIR, f))
                removed += 1
        if removed:
            print(f"  🗑️  已清理 {removed} 张 demo 截图")


# ── 主入口 ────────────────────────────────────────────────────────────────────

def main():
    clean_mode = "--clean" in sys.argv

    db = SessionLocal()
    try:
        # 获取设备 ID 列表
        devices = db.query(Device).all()
        device_ids = [d.id for d in devices] if devices else ["cam-01", "cam-02", "cam-03", "cam-04"]
        print(f"📷 设备列表: {device_ids}")

        if clean_mode:
            print("\n🧹 清理模式 - 先清除旧数据...")
            clean_demo_data(db)

        # 从源视频提取截图
        print("\n🎞️  提取事件截图...")
        snapshot_paths = extract_snapshots_from_videos(NUM_EVENTS + 10)

        # 把已有的夜间标注截图也加入池子（保持事件标题不变）
        if os.path.exists(SNAPSHOT_DIR):
            for f in os.listdir(SNAPSHOT_DIR):
                if f.startswith("night_event_") and f.endswith(".jpg"):
                    snapshot_paths.append(f"/static/events/{f}")
                    print(f"  🌙 已加入夜间截图: {f}")

        print("\n📊 开始生成演示数据...")
        generate_events(db, device_ids, snapshot_paths)
        generate_traffic_stats(db, device_ids)

        print("\n🎬 演示数据注入完成！")
        print("   启动后端：DEMO_MODE=1 python3 run_server.py")

    finally:
        db.close()


if __name__ == "__main__":
    main()
