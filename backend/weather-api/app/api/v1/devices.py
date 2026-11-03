import os
from pathlib import Path
import re
from typing import List
import uuid

import cv2
from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.paths import migrated_backend_path
from app.models.models import Device as DeviceModel
from app.models.schemas import DeviceCreate, DeviceResponse

router = APIRouter()

BACKEND_ROOT = Path(__file__).resolve().parents[3]
DEVICE_VIDEO_DIR = BACKEND_ROOT / "uploads" / "device_videos"
DEVICE_VIDEO_DIR.mkdir(parents=True, exist_ok=True)
ALLOWED_VIDEO_EXTENSIONS = {".mp4", ".mov", ".avi", ".mkv", ".webm"}
MAX_DEVICE_VIDEO_BYTES = int(os.getenv(
    "DEVICE_VIDEO_MAX_BYTES", str(2 * 1024 * 1024 * 1024)
))


def _is_readable_video(path: Path) -> bool:
    """Accept only files that the same OpenCV runtime can later stream."""
    capture = cv2.VideoCapture(str(path))
    try:
        if not capture.isOpened():
            return False
        ok, _ = capture.read()
        return bool(ok)
    finally:
        capture.release()


def _uploaded_display_name(filename: str) -> str:
    """Remove the collision-resistant prefix used for uploaded files."""
    clean_name = re.sub(r"^[0-9a-f]{12}_", "", filename)
    return Path(clean_name).stem

@router.get("/", response_model=List[DeviceResponse])
async def get_devices(db: Session = Depends(get_db)):
    return db.query(DeviceModel).all()


@router.get("/{device_id}/rule-preview")
def get_device_rule_preview(device_id: str, db: Session = Depends(get_db)):
    """Return a current or representative JPEG for the rule editor."""
    device = db.query(DeviceModel).filter(DeviceModel.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")

    try:
        from app.core.streamer import stream_manager
        latest = stream_manager.get_latest_frame(device_id)
        if latest:
            return Response(
                content=latest,
                media_type="image/jpeg",
                headers={"Cache-Control": "no-store"},
            )
    except Exception as exc:
        print(f"[Devices] Latest preview unavailable for {device_id}: {exc}")

    video_path = migrated_backend_path(device.video_path or "")
    frame = None
    if video_path == "simulation":
        try:
            from app.core.simulation import sim_engine
            frame = sim_engine.get_frame()
        except Exception:
            frame = None
    elif video_path:
        capture = cv2.VideoCapture(video_path)
        try:
            if capture.isOpened() and hasattr(cv2, "CAP_PROP_ORIENTATION_AUTO"):
                capture.set(cv2.CAP_PROP_ORIENTATION_AUTO, 1)
            if capture.isOpened():
                ok, frame = capture.read()
                if not ok:
                    frame = None
        finally:
            capture.release()

    if frame is None:
        raise HTTPException(status_code=409, detail="当前设备没有可用的参考画面")

    height, width = frame.shape[:2]
    scale = min(1.0, 1280.0 / max(width, 1), 720.0 / max(height, 1))
    if scale < 1.0:
        frame = cv2.resize(frame, (int(width * scale), int(height * scale)))
    ok, encoded = cv2.imencode(".jpg", frame, [int(cv2.IMWRITE_JPEG_QUALITY), 85])
    if not ok:
        raise HTTPException(status_code=500, detail="参考画面编码失败")
    return Response(
        content=encoded.tobytes(),
        media_type="image/jpeg",
        headers={"Cache-Control": "no-store"},
    )

@router.post("/", response_model=DeviceResponse)
async def add_device(device: DeviceCreate, db: Session = Depends(get_db)):
    new_device = DeviceModel(
        id=device.id or f"dev_{str(uuid.uuid4())[:8]}",
        name=device.name,
        type=device.type,
        ip_address=device.ip_address,
        status=device.status or "online",
        location=device.location,
        video_path=device.video_path,
        ai_enabled=device.ai_enabled if device.ai_enabled is not None else True,
        model_type=device.model_type if device.model_type else "2d",
    )
    db.add(new_device)
    db.commit()
    db.refresh(new_device)
    try:
        from app.core.streamer import stream_manager
        stream_manager.reload_streams(db)
    except Exception:
        pass
    return new_device

@router.delete("/{device_id}")
async def delete_device(device_id: str, db: Session = Depends(get_db)):
    device = db.query(DeviceModel).filter(DeviceModel.id == device_id).first()
    if not device:
        raise HTTPException(status_code=404, detail="Device not found")
    db.delete(device)
    db.commit()
    try:
        from app.core.detection_settings import remove_device_override
        remove_device_override(device_id)
    except Exception as exc:
        print(f"[Devices] Detection settings cleanup for {device_id} failed: {exc}")
    try:
        from app.core.scheduling_settings import remove_scheduling_override
        remove_scheduling_override(device_id)
    except Exception:
        print(f"[Devices] Scheduling settings cleanup for {device_id} failed")
    try:
        from app.core.camera_rules import remove_camera_rules
        remove_camera_rules(device_id)
    except Exception as exc:
        print(f"[Devices] Camera-rule cleanup for {device_id} failed: {exc}")
    # Keep the running stream set in sync with the database.  Without this
    # reload the deleted camera worker keeps reading frames until restart.
    try:
        from app.core.streamer import stream_manager
        stream_manager.reload_streams(db)
    except Exception as exc:
        # The database deletion has already succeeded.  Surface the reload
        # issue in the server log without turning a successful DELETE into a
        # misleading client error.
        print(f"[Devices] Stream reload after deleting {device_id} failed: {exc}")
    return {"status": "success", "deleted": device_id}

@router.put("/{device_id}")
async def update_device(device_id: str, device: DeviceCreate, db: Session = Depends(get_db)):
    db_dev = db.query(DeviceModel).filter(DeviceModel.id == device_id).first()
    if not db_dev:
        raise HTTPException(status_code=404, detail="Device not found")
    db_dev.name = device.name
    db_dev.type = device.type
    db_dev.ip_address = device.ip_address
    db_dev.location = device.location
    db_dev.status = device.status
    db_dev.video_path = device.video_path
    db_dev.ai_enabled = device.ai_enabled if device.ai_enabled is not None else True
    db_dev.model_type = device.model_type if device.model_type else "2d"
    db.commit()
    db.refresh(db_dev)
    try:
        from app.core.streamer import stream_manager
        stream_manager.reload_streams(db)
    except Exception:
        pass
    return db_dev


# ── 新增：PATCH 接口，前端切换模型时只更新 model_type，无需传完整设备信息 ──────
class ModelTypePatch(BaseModel):
    model_type: str  # "2d" 或 "3d"

@router.patch("/{device_id}/model_type")
async def set_model_type(
    device_id: str,
    body: ModelTypePatch,
    db: Session = Depends(get_db),
):
    """
    前端在智能监控页面切换检测模型时调用。
    只更新 model_type 字段，其他设备信息保持不变。
    更新后自动通知 StreamManager 重载该设备的推流线程。
    """
    if body.model_type not in ("2d", "3d"):
        raise HTTPException(status_code=400, detail="model_type 必须是 '2d' 或 '3d'")

    db_dev = db.query(DeviceModel).filter(DeviceModel.id == device_id).first()
    if not db_dev:
        raise HTTPException(status_code=404, detail="Device not found")

    db_dev.model_type = body.model_type
    db.commit()

    # 通知 StreamManager 重启该设备的推流线程（携带新 model_type）
    try:
        from app.core.streamer import stream_manager
        stream_manager.reload_streams(db)
    except Exception:
        pass

    return {"status": "ok", "device_id": device_id, "model_type": body.model_type}


@router.post("/upload-video")
async def upload_device_video(file: UploadFile = File(...)):
    """Upload one browser-selected video and return a stream-readable path."""
    original_name = (file.filename or "").replace("\\", "/").split("/")[-1]
    suffix = Path(original_name).suffix.lower()
    if suffix not in ALLOWED_VIDEO_EXTENSIONS:
        allowed = ", ".join(sorted(ALLOWED_VIDEO_EXTENSIONS))
        raise HTTPException(
            status_code=400,
            detail=f"不支持该视频格式，允许格式：{allowed}",
        )

    stored_name = f"{uuid.uuid4().hex[:12]}_{original_name}"
    save_path = (DEVICE_VIDEO_DIR / stored_name).resolve()
    if save_path.parent != DEVICE_VIDEO_DIR.resolve():
        raise HTTPException(status_code=400, detail="无效的文件名")

    size = 0
    try:
        with save_path.open("xb") as target:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > MAX_DEVICE_VIDEO_BYTES:
                    raise HTTPException(status_code=413, detail="视频文件超过上传大小限制")
                target.write(chunk)
    except HTTPException:
        save_path.unlink(missing_ok=True)
        raise
    except Exception as exc:
        save_path.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"视频保存失败：{exc}") from exc
    finally:
        await file.close()

    if size == 0:
        save_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="视频文件为空")
    if not _is_readable_video(save_path):
        save_path.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="视频无法解码或文件内容损坏")

    return {
        "filename": stored_name,
        "original_name": original_name,
        "display_name": Path(original_name).stem,
        "path": str(save_path),
        "url": f"/uploads/device_videos/{stored_name}",
        "size_bytes": size,
    }


@router.get("/available-videos")
async def get_available_videos():
    """
    返回内置演示视频和此前从本机上传的视频。
    """
    project_root = BACKEND_ROOT.parent.parent
    builtin_dir = project_root / "frontend" / "public" / "videos"
    result = []

    if builtin_dir.is_dir():
        for path in sorted(builtin_dir.iterdir()):
            if path.is_file() and path.suffix.lower() in ALLOWED_VIDEO_EXTENSIONS:
                result.append({
                    "filename": path.name,
                    "path": str(path.resolve()),
                    "display_name": path.stem,
                    "url": f"/videos/{path.name}",
                    "source": "builtin",
                })

    for path in sorted(DEVICE_VIDEO_DIR.iterdir()):
        if path.is_file() and path.suffix.lower() in ALLOWED_VIDEO_EXTENSIONS:
            result.append({
                "filename": path.name,
                "path": str(path.resolve()),
                "display_name": _uploaded_display_name(path.name),
                "url": f"/uploads/device_videos/{path.name}",
                "source": "uploaded",
            })

    return result
