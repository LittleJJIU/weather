from fastapi import APIRouter, Depends, HTTPException
from typing import List, Optional
from sqlalchemy.orm import Session
from pydantic import BaseModel
from app.core.database import get_db
from app.models.models import Device as DeviceModel
from app.models.schemas import DeviceCreate, DeviceResponse
import uuid

router = APIRouter()

@router.get("/", response_model=List[DeviceResponse])
async def get_devices(db: Session = Depends(get_db)):
    return db.query(DeviceModel).all()

@router.post("/", response_model=DeviceResponse)
async def add_device(device: DeviceCreate, db: Session = Depends(get_db)):
    new_device = DeviceModel(
        id=device.id or f"dev_{str(uuid.uuid4())[:8]}",
        name=device.name,
        type=device.type,
        ip_address=device.ip_address,
        status=device.status,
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


@router.get("/available-videos")
async def get_available_videos():
    """
    扫描 frontend/public/videos/ 目录，返回可用的本地视频文件列表。
    供前端在「设备管理」中为摄像头选择绑定的本地视频。
    """
    import os
    import glob

    base_dir = os.path.dirname(os.path.dirname(os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )))
    videos_dir = os.path.join(base_dir, "frontend", "public", "videos")

    video_files = []
    for ext in ["*.mp4", "*.mov", "*.avi", "*.mkv"]:
        video_files.extend(glob.glob(os.path.join(videos_dir, ext)))

    return [
        {
            "filename": os.path.basename(f),
            "path": f,
            "display_name": os.path.splitext(os.path.basename(f))[0],
        }
        for f in sorted(video_files)
    ]
