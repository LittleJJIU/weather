"""
视频管理 API
============
使用 SourceVideo 数据库模型持久化视频记录。
上传时自动用 cv2 读取真实时长。
"""

import os
import cv2
from datetime import datetime
from fastapi import APIRouter, UploadFile, File, HTTPException, Depends
from fastapi.responses import JSONResponse, StreamingResponse
from sqlalchemy.orm import Session
from typing import List

from app.core.database import get_db
from app.models.models import SourceVideo
from app.core.simulation import sim_engine
import time

router = APIRouter()

UPLOAD_DIR = os.path.abspath(os.path.join(os.getcwd(), "static", "uploads"))
os.makedirs(UPLOAD_DIR, exist_ok=True)

ALLOWED_EXT = {"mp4", "avi", "mov", "mkv"}


def _get_video_duration(file_path: str) -> float:
    """用 cv2 读取视频真实时长（秒）"""
    try:
        cap = cv2.VideoCapture(file_path)
        if cap.isOpened():
            fps = cap.get(cv2.CAP_PROP_FPS)
            frame_count = cap.get(cv2.CAP_PROP_FRAME_COUNT)
            cap.release()
            if fps > 0:
                return round(frame_count / fps, 2)
    except Exception:
        pass
    return 0.0


@router.get("/videos")
def list_videos(db: Session = Depends(get_db)):
    """列出所有已上传的视频"""
    videos = db.query(SourceVideo).order_by(SourceVideo.upload_time.desc()).all()
    return [
        {
            "id": v.id,
            "filename": v.filename,
            "file_path": v.file_path,
            "duration": v.duration,
            "upload_time": v.upload_time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        for v in videos
    ]


@router.post("/videos/upload")
async def upload_video(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
):
    """上传视频文件，持久化到数据库"""
    filename = file.filename or "unknown"
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else ''
    if ext not in ALLOWED_EXT:
        raise HTTPException(status_code=400, detail=f"Unsupported file type: .{ext}")

    timestamp = datetime.utcnow().strftime("%Y%m%d%H%M%S")
    saved_name = f"{timestamp}_{filename}"
    save_path = os.path.join(UPLOAD_DIR, saved_name)

    # 写文件
    with open(save_path, "wb") as f:
        content = await file.read()
        f.write(content)

    # 读取真实时长
    duration = _get_video_duration(save_path)

    # 持久化到 DB
    db_video = SourceVideo(
        filename=saved_name,
        file_path=f"/static/uploads/{saved_name}",
        duration=duration,
        upload_time=datetime.utcnow(),
    )
    db.add(db_video)
    db.commit()
    db.refresh(db_video)

    return JSONResponse({
        "message": "uploaded",
        "id": db_video.id,
        "filename": saved_name,
        "path": db_video.file_path,
        "duration": duration,
    })


@router.delete("/videos/{video_id}")
def delete_video(video_id: int, db: Session = Depends(get_db)):
    """删除视频记录（同时删除文件）"""
    video = db.query(SourceVideo).filter(SourceVideo.id == video_id).first()
    if not video:
        raise HTTPException(status_code=404, detail="Video not found")

    # 尝试删除磁盘文件
    disk_path = os.path.join(os.getcwd(), video.file_path.lstrip('/'))
    try:
        if os.path.exists(disk_path):
            os.remove(disk_path)
    except Exception as e:
        print(f"[Videos] Failed to delete file {disk_path}: {e}")

    db.delete(video)
    db.commit()
    return {"status": "deleted", "id": video_id}


# ---------- 仿真视频流（供 Simulation 预览页使用）----------

def gen_sim_frames():
    """MJPEG 流生成器：从仿真引擎取帧"""
    while True:
        if not sim_engine.is_running:
            time.sleep(1.0)
            continue

        frame = sim_engine.get_frame()
        if frame is None:
            time.sleep(0.1)
            continue

        ret, buffer = cv2.imencode('.jpg', frame)
        if not ret:
            continue

        frame_bytes = buffer.tobytes()
        yield (
            b'--frame\r\n'
            b'Content-Type: image/jpeg\r\n\r\n' + frame_bytes + b'\r\n'
        )
        time.sleep(0.04)  # ~25fps


@router.get("/videos/feed")
def video_feed():
    """仿真引擎的 MJPEG 预览流"""
    return StreamingResponse(
        gen_sim_frames(),
        media_type="multipart/x-mixed-replace; boundary=frame",
    )
