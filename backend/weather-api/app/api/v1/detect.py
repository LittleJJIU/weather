"""
实时帧检测代理接口
=================
二维逻辑：前端把 base64 帧 POST 过来，转发给统一 YOLO 推理服务，
         返回检测结果，根据规则触发异常事件写库。

新增逻辑：支持 model_type 参数
  - model_type="2d"（默认）→ 转发给统一 YOLO 推理服务
  - model_type="3d"        → 使用 MonoDINO SDK 进行3D检测，
                             返回格式与2D兼容，同时附带 bbox_3d 字段

新增接口：
  POST /detect/video/{video_id}          - 对已上传视频做3D批量检测（后台异步）
  GET  /detect/video/task/{task_id}      - 查询视频检测任务进度
"""

import os
import sys
import base64
import threading
import time
import requests

import cv2
import numpy as np
from fastapi import APIRouter, HTTPException, Depends, Query
from pydantic import BaseModel
from typing import Optional, List
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.models.models import Event, SourceVideo

router = APIRouter()

# ── 推理服务配置──────────────────────────────────────────────────────────────
INFERENCE_URL   = os.getenv("INFERENCE_SERVER_URL", "http://127.0.0.1:8000")
CROWD_THRESHOLD = 5      # 同帧检测到超过 N 个目标视为拥挤
CONF_THRESHOLD  = float(os.getenv("INFERENCE_CONF_THRESHOLD", "0.25"))

# ── MonoDINO SDK（延迟导入，不影响2D模式启动）────────────────────────────────
# monodino_sdk.py 放在 backend/weather-api/ 根目录
# 本文件位于 backend/weather-api/app/api/v1/，往上三级到达 backend/weather-api/
sys.path.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", ".."))
_monodino_client = None

def _get_monodino_client():
    global _monodino_client
    if _monodino_client is None:
        try:
            from monodino_sdk import MonoDINOClient
            url = os.getenv("MONODINO_SERVER_URL", "http://127.0.0.1:8003")
            _monodino_client = MonoDINOClient(url)
        except ImportError:
            print("[detect] monodino_sdk not found，3D模式不可用")
    return _monodino_client

# ── 各视频对应的 KITTI 相机内参（P0 左侧相机）───────────────────────────────
# video1/video4 → 2011_09_29，video2/video3 → 2011_09_26
VIDEO_CALIB = {
    "video_1.mp4": {"fx": 718.3351,  "fy": 718.3351,  "cx": 600.3891, "cy": 181.5122},
    "video_2.mp4": {"fx": 721.5377,  "fy": 721.5377,  "cx": 609.5593, "cy": 172.854 },
    "video_3.mp4": {"fx": 721.5377,  "fy": 721.5377,  "cx": 609.5593, "cy": 172.854 },
    "video_4.mp4": {"fx": 718.3351,  "fy": 718.3351,  "cx": 600.3891, "cy": 181.5122},
}
DEFAULT_CALIB = {"fx": 721.5377, "fy": 721.5377, "cx": 609.5593, "cy": 172.854}

def _get_calib(video_path: str) -> dict:
    filename = os.path.basename(video_path) if video_path else ""
    calib = VIDEO_CALIB.get(filename)
    if calib is None:
        print(f"[detect] 未找到 '{filename}' 的相机内参，使用默认值")
        return DEFAULT_CALIB
    return calib

# 视频检测任务进度缓存 task_id -> status dict
_video_tasks: dict = {}


# ── Pydantic 模型 ─────────────────────────────────────────────────────────────

class FrameRequest(BaseModel):
    image: str                              # base64 编码的 JPEG（原有字段）
    cam_id: Optional[str] = "default"
    confidence_threshold: Optional[float] = CONF_THRESHOLD
    model_type: Optional[str] = "2d"        # "2d"、未来的 "segmentation" 或 "3d"
    video_path: Optional[str] = ""          # 当前视频路径，用于查找相机内参（3D模式）


class Detection(BaseModel):                 # 原有模型，保持不变
    bbox: list
    class_id: int
    class_name: str
    score: float


class FrameResponse(BaseModel):
    detections: list
    anomaly: Optional[dict] = None
    detection_settings: Optional[dict] = None


class VideoDetectResponse(BaseModel):
    task_id: str
    status: str
    total_frames: Optional[int] = None
    processed_frames: Optional[int] = None
    total_time_sec: Optional[float] = None
    results: Optional[list] = None
    error: Optional[str] = None


# ── 实时帧检测（原有接口，叠加 model_type 判断）────────────────────────────────

@router.post("/detect/frame", response_model=FrameResponse)
def detect_frame(req: FrameRequest, db: Session = Depends(get_db)):
    """
    接收前端截帧（base64），返回检测结果，触发异常事件写库。
    model_type="2d"（默认）→ 转发统一 YOLO 推理服务
    model_type="3d"        → MonoDINO SDK 3D检测
    """
    from app.core.detection_settings import get_detection_profile
    profile = get_detection_profile(req.cam_id)

    if req.model_type == "3d":
        # ── 3D 分支：调用 MonoDINO SDK，传入对应相机内参 ──────────────────
        detections = _detect_frame_3d(
            req.image, req.confidence_threshold,
            video_path=req.video_path,
        )
    else:
        # ── 2D 分支：统一 YOLO 推理服务 ────────────────────────────────────
        inference_classes = profile["inference_classes"]
        if inference_classes:
            thresholds = profile["class_thresholds"]
            request_threshold = min(
                thresholds.get(name, CONF_THRESHOLD)
                for name in inference_classes
            )
            detections = _detect_frame_2d(
                req.image, request_threshold, inference_classes
            )
            detections = [
                detection for detection in detections
                if detection.get("class_name") in inference_classes
                and float(detection.get("score", 0.0))
                >= thresholds.get(detection.get("class_name"), CONF_THRESHOLD)
            ]
        else:
            detections = []

    # 异常判断（两个分支共用，逻辑不变）
    anomaly = None
    analytics_classes = set(profile["analytics_classes"])
    analytics_detections = [
        detection for detection in detections
        if detection.get("class_name", detection.get("class")) in analytics_classes
    ]
    if len(analytics_detections) >= CROWD_THRESHOLD:
        anomaly = _create_event(
            db, req.cam_id, "crowd",
            f"检测到 {len(analytics_detections)} 个交通参与者，疑似拥挤",
            analytics_detections,
        )

    return FrameResponse(
        detections=detections,
        anomaly=anomaly,
        detection_settings=profile,
    )


def _detect_frame_2d(
    image_b64: str,
    conf: float,
    classes: Optional[List[str]] = None,
) -> list:
    """调用二维推理服务；服务同时保留旧响应包装以兼容此代理。"""
    try:
        resp = requests.post(
            f"{INFERENCE_URL}/detect/base64",
            json={
                "image": image_b64,
                "confidence_threshold": conf,
                "classes": classes,
            },
            timeout=8.0,
        )
        resp.raise_for_status()
    except requests.exceptions.ConnectionError:
        raise HTTPException(status_code=503, detail="推理服务器不可达")
    except requests.exceptions.Timeout:
        raise HTTPException(status_code=504, detail="推理服务器超时")
    except Exception as e:
        raise HTTPException(status_code=502, detail=str(e))

    body = resp.json()
    return body.get("data", body).get("detections", [])


def _detect_frame_3d(image_b64: str, conf: float, video_path: str = "") -> list:
    """
    3D检测：base64 → numpy → MonoDINO SDK。
    根据 video_path 自动查找对应相机内参，确保3D框准确。
    返回格式与2D兼容（含 bbox 字段），同时附带 bbox_3d。
    """
    client = _get_monodino_client()
    if client is None:
        raise HTTPException(status_code=503, detail="MonoDINO SDK 未安装或服务不可达")

    # base64 解码为 numpy BGR
    try:
        img_bytes = base64.b64decode(image_b64)
        nparr = np.frombuffer(img_bytes, np.uint8)
        frame = cv2.imdecode(nparr, cv2.IMREAD_COLOR)
        if frame is None:
            raise ValueError("图片解码失败")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"图片解码失败: {e}")

    # 查找该视频的相机内参
    calib = _get_calib(video_path)

    try:
        result = client.detect_numpy(frame, threshold=conf, calib=calib)
    except Exception as e:
        raise HTTPException(status_code=503, detail=f"MonoDINO 推理失败: {e}")

    detections = []
    for d in result.get("detections", []):
        box = d["bbox_2d"]
        detections.append({
            "bbox":       box,
            "class_id":   d["class_id"],
            "class_name": d["class_name"],
            "score":      round(float(d["score"]), 4),
            "alpha":      d["alpha"],
            "bbox_2d":    box,
            "bbox_3d":    d["bbox_3d"],
        })
    return detections


# ── 视频3D检测（新增接口，不影响原有任何接口）────────────────────────────────

@router.post("/detect/video/{video_id}", response_model=VideoDetectResponse)
def detect_video(
    video_id: int,
    frame_interval: int = Query(5, description="每N帧处理一帧"),
    confidence_threshold: float = Query(CONF_THRESHOLD, description="置信度阈值"),
    db: Session = Depends(get_db),
):
    """
    对已上传视频执行 MonoDINO 3D 批量检测（后台异步）。
    立即返回 task_id，通过 /detect/video/task/{task_id} 轮询结果。
    """
    video = db.query(SourceVideo).filter(SourceVideo.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="视频不存在")

    # file_path 形如 /static/uploads/xxx.mp4，拼接为磁盘绝对路径
    disk_path = os.path.normpath(os.path.join(
        os.path.dirname(os.path.abspath(__file__)),
        "..", "..", "..",          # backend/weather-api/
        video.file_path.lstrip("/"),
    ))
    if not os.path.exists(disk_path):
        raise HTTPException(status_code=404, detail=f"视频文件不存在: {disk_path}")

    task_id = f"video_{video_id}_{int(time.time())}"
    _video_tasks[task_id] = {"status": "running"}

    def _run():
        client = _get_monodino_client()
        if client is None:
            _video_tasks[task_id] = {"status": "error", "error": "MonoDINO SDK 未安装"}
            return
        try:
            # 根据视频文件名查找相机内参
            calib = _get_calib(disk_path)
            result = client.detect_video(
                disk_path,
                frame_interval=frame_interval,
                threshold=confidence_threshold,
                calib=calib,
            )
            _video_tasks[task_id] = {
                "status":           "done",
                "total_frames":     result["total_frames"],
                "processed_frames": result["processed_frames"],
                "total_time_sec":   result["total_time_sec"],
                "results":          _serialize_video_results(result["results"]),
            }
        except Exception as e:
            _video_tasks[task_id] = {"status": "error", "error": str(e)}

    threading.Thread(target=_run, daemon=True).start()
    return VideoDetectResponse(task_id=task_id, status="running")


@router.get("/detect/video/task/{task_id}", response_model=VideoDetectResponse)
def get_video_task(task_id: str):
    """查询视频检测任务进度和结果"""
    task = _video_tasks.get(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    return VideoDetectResponse(task_id=task_id, **task)


# ── 工具函数（原有 _create_event 保持不变）────────────────────────────────────

def _create_event(db: Session, cam_id: str, event_type: str,
                  title: str, detections: list) -> dict:
    """写异常事件到数据库，60 秒内同类事件不重复写入。（原有逻辑，未改动）"""
    from datetime import datetime, timedelta
    now = datetime.now()
    recent = (
        db.query(Event)
        .filter(
            Event.device_id == cam_id,
            Event.type == event_type,
            Event.timestamp >= now - timedelta(seconds=60),
        )
        .first()
    )
    if recent:
        return None

    ev = Event(
        device_id=cam_id,
        type=event_type,
        title=title,
        description=f"目标数: {len(detections)}",
        meta_data={"count": len(detections)},
        status="pending",
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return {"id": ev.id, "type": event_type, "title": title}


def _serialize_video_results(results: list) -> list:
    """将视频检测结果序列化为可 JSON 化的格式"""
    serialized = []
    for frame in results:
        serialized.append({
            "frame_id":      frame["frame_id"],
            "timestamp_sec": frame.get("timestamp_sec"),
            "detections": [
                {
                    "bbox":       d["bbox_2d"],
                    "class_id":   d["class_id"],
                    "class_name": d["class_name"],
                    "score":      round(float(d["score"]), 4),
                    "alpha":      round(float(d["alpha"]), 4),
                    "bbox_2d":    d["bbox_2d"],
                    "bbox_3d":    d["bbox_3d"],
                }
                for d in frame["detections"]
            ],
        })
    return serialized
