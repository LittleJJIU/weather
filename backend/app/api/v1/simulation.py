from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from sqlalchemy import desc
from typing import List, Dict, Any, Optional
from app.core.database import get_db
from app.models.models import SimulationRecord
from app.models.schemas import SimulationRecordCreate, SimulationRecordResponse
from datetime import datetime
import uuid
import os
import cv2
import base64
import requests
import time

router = APIRouter()

@router.post("/simulation/record")
def save_simulation_record(record: SimulationRecordCreate, db: Session = Depends(get_db)):
    if record.created_at is None:
        record.created_at = datetime.now()

    db_record = db.query(SimulationRecord).filter(SimulationRecord.id == record.id).first()

    if db_record:
        # Update
        for key, value in record.dict(exclude_unset=True).items():
            setattr(db_record, key, value)
    else:
        # Create
        db_record = SimulationRecord(**record.dict())
        db.add(db_record)

    db.commit()
    db.refresh(db_record)
    return True

@router.get("/simulation/history")
def get_simulation_history(
    db: Session = Depends(get_db),
    page: int = 1,
    page_size: int = 20,
    map_type: Optional[str] = None,
) -> Dict[str, Any]:
    records = db.query(SimulationRecord).order_by(desc(SimulationRecord.created_at)).all()
    static_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../static"))

    def labels_url_for(video_url: str) -> str:
        """Return /static/… URL for the companion label JSON if it exists on disk."""
        if not video_url or not video_url.endswith(".mp4"):
            return ""
        labels_static_path = video_url.replace(".mp4", "_labels.json")
        # strip leading /static/ to get relative path inside static_dir
        rel = labels_static_path[len("/static/"):] if labels_static_path.startswith("/static/") else labels_static_path.lstrip("/")
        local = os.path.join(static_dir, rel)
        return labels_static_path if os.path.exists(local) else ""

    return {"files": [
        {
            "id": r.id,
            "mapType": r.mapType,
            "density": r.density,
            "duration": r.duration,
            "videoUrl": r.videoUrl,
            "thumbUrl": r.thumbUrl,
            "sizeBytes": r.sizeBytes,
            "status": r.status,
            "createdAt": r.created_at.isoformat() if r.created_at else None,
            "labelsUrl": labels_url_for(r.videoUrl or ""),
        } for r in records
    ]}


@router.delete("/simulation/{record_id}")
def delete_simulation_record(record_id: str, db: Session = Depends(get_db)):
    r = db.query(SimulationRecord).filter(SimulationRecord.id == record_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Record not found")
    # 删除磁盘文件
    for url in [r.videoUrl, r.thumbUrl]:
        if url:
            static_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../static"))
            local = os.path.join(static_dir, url.lstrip("/static/"))
            if os.path.exists(local):
                try:
                    os.remove(local)
                except Exception:
                    pass
    db.delete(r)
    db.commit()
    return {"deleted": record_id}


@router.delete("/simulation/bulk/delete")
def bulk_delete_records(body: dict, db: Session = Depends(get_db)):
    ids: List[str] = body.get("ids", [])
    deleted = 0
    for record_id in ids:
        r = db.query(SimulationRecord).filter(SimulationRecord.id == record_id).first()
        if r:
            for url in [r.videoUrl, r.thumbUrl]:
                if url:
                    static_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../static"))
                    local = os.path.join(static_dir, url.lstrip("/static/"))
                    if os.path.exists(local):
                        try:
                            os.remove(local)
                        except Exception:
                            pass
            db.delete(r)
            deleted += 1
    db.commit()
    return {"deleted": deleted}


@router.patch("/simulation/{record_id}")
def update_simulation_record(record_id: str, body: dict, db: Session = Depends(get_db)):
    r = db.query(SimulationRecord).filter(SimulationRecord.id == record_id).first()
    if not r:
        raise HTTPException(status_code=404, detail="Record not found")
    allowed = {"mapType", "density", "duration", "status"}
    for k, v in body.items():
        if k in allowed:
            setattr(r, k, v)
    db.commit()
    db.refresh(r)
    return {"id": r.id, "mapType": r.mapType, "density": r.density, "duration": r.duration, "status": r.status}


@router.get("/simulation/{record_id}/download")
def download_simulation_video(record_id: str, db: Session = Depends(get_db)):
    from fastapi.responses import FileResponse
    r = db.query(SimulationRecord).filter(SimulationRecord.id == record_id).first()
    if not r or not r.videoUrl:
        raise HTTPException(status_code=404, detail="Record or video not found")
    static_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "../../static"))
    rel = r.videoUrl[len("/static/"):] if r.videoUrl.startswith("/static/") else r.videoUrl.lstrip("/")
    local = os.path.join(static_dir, rel)
    if not os.path.exists(local):
        raise HTTPException(status_code=404, detail=f"File not found: {local}")
    filename = f"sim_{r.mapType}_{r.id}.mp4"
    return FileResponse(local, media_type="video/mp4", filename=filename)


@router.post("/simulation/detect/{record_id}")
def detect_simulation_video(record_id: str, db: Session = Depends(get_db)):
    """
    对指定仿真记录的视频执行目标检测。
    从视频中均匀抽取若干帧，发送到推理服务器，汇总统计结果。

    返回：
        - detections: 所有帧检测汇总
        - annotated_image: 最后一帧的标注图 (base64)
        - summary: 类别统计
    """
    # 1. 查找仿真记录
    db_record = db.query(SimulationRecord).filter(SimulationRecord.id == record_id).first()
    if not db_record:
        raise HTTPException(status_code=404, detail="Simulation record not found")

    video_url = db_record.videoUrl or ""
    if not video_url:
        raise HTTPException(status_code=400, detail="No video associated with this record")

    # 2. 解析本地文件路径
    # video_url 格式: /static/videos/generated/xxx.mp4 或 /uploads/scene/xxx.mp4
    static_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../static")
    )
    uploads_dir = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "../../../uploads")
    )

    if video_url.startswith("/static/"):
        local_path = os.path.join(static_dir, video_url[len("/static/"):])
    elif video_url.startswith("/uploads/"):
        local_path = os.path.join(uploads_dir, video_url[len("/uploads/"):])
    else:
        raise HTTPException(status_code=400, detail=f"Cannot resolve video path: {video_url}")

    if not os.path.exists(local_path):
        raise HTTPException(status_code=404, detail=f"Video file not found: {local_path}")

    # 3. 抽帧
    cap = cv2.VideoCapture(local_path)
    if not cap.isOpened():
        raise HTTPException(status_code=500, detail="Cannot open video file")

    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT))
    sample_count = min(10, max(1, total_frames // 30))  # 最多抽 10 帧
    step = max(1, total_frames // sample_count)

    frames_to_send = []
    for i in range(sample_count):
        frame_pos = i * step
        cap.set(cv2.CAP_PROP_POS_FRAMES, frame_pos)
        ret, frame = cap.read()
        if ret:
            frames_to_send.append(frame)
    cap.release()

    if not frames_to_send:
        raise HTTPException(status_code=500, detail="Could not extract frames from video")

    # 4. 调用推理服务器
    inference_url = os.getenv("INFERENCE_SERVER_URL", "http://localhost:8000")
    all_detections = []
    annotated_image = None
    last_annotated = None

    for i, frame in enumerate(frames_to_send):
        _, buffer = cv2.imencode('.jpg', frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        jpg_bytes = buffer.tobytes()

        try:
            is_last = (i == len(frames_to_send) - 1)
            if is_last:
                # 最后一帧用 /detect/visualize，返回标注图
                resp = requests.post(
                    f"{inference_url}/detect/visualize",
                    files={"file": ("frame.jpg", jpg_bytes, "image/jpeg")},
                    timeout=10.0,
                )
                resp.raise_for_status()
                last_annotated = base64.b64encode(resp.content).decode("utf-8")
                # 同时用 /detect/upload 拿检测结果
                resp2 = requests.post(
                    f"{inference_url}/detect/upload",
                    files={"file": ("frame.jpg", jpg_bytes, "image/jpeg")},
                    timeout=10.0,
                )
                resp2.raise_for_status()
                body = resp2.json()
                all_detections.extend(body.get("data", body).get("detections", []))
            else:
                resp = requests.post(
                    f"{inference_url}/detect/upload",
                    files={"file": ("frame.jpg", jpg_bytes, "image/jpeg")},
                    timeout=10.0,
                )
                resp.raise_for_status()
                body = resp.json()
                all_detections.extend(body.get("data", body).get("detections", []))
        except Exception as e:
            print(f"[SimDetect] Frame {i} inference error: {e}")
            continue

    # 5. 汇总统计（按类别计数）
    label_counts: Dict[str, int] = {}
    label_scores: Dict[str, list] = {}
    for d in all_detections:
        label = d.get("class_name", d.get("label", "unknown"))
        score = float(d.get("score", 0.0))
        label_counts[label] = label_counts.get(label, 0) + 1
        label_scores.setdefault(label, []).append(score)

    summary = [
        {
            "label": label,
            "count": cnt,
            "score": round(sum(label_scores[label]) / len(label_scores[label]), 3),
        }
        for label, cnt in sorted(label_counts.items(), key=lambda x: -x[1])
    ]

    # 6. 平均置信度
    avg_conf = 0.0
    if all_detections:
        avg_conf = round(
            sum(d.get("score", 0) for d in all_detections) / len(all_detections), 3
        )

    return {
        "record_id": record_id,
        "frames_analyzed": len(frames_to_send),
        "total_detections": len(all_detections),
        "avg_confidence": avg_conf,
        "summary": summary,
        "annotated_image": last_annotated,
    }
