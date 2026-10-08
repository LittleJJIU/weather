"""
智能感知页面 (Monitor) 辅助接口
===============================
- 上传 source.mp4 到场景文件夹
- 自动查找同目录下的 bev.gif / main.mp4 并返回可访问 URL
"""

import os
from fastapi import APIRouter, UploadFile, File, HTTPException
from pydantic import BaseModel

router = APIRouter()

SCENE_ROOT = os.path.abspath(os.path.join(
    os.path.dirname(__file__), "..", "..", "..", "uploads", "scene"
))
os.makedirs(SCENE_ROOT, exist_ok=True)


class SceneResponse(BaseModel):
    scene_id: str
    source_url: str
    bev_url: str
    main_url: str
    has_bev: bool
    has_main: bool


def _find_in_dir(directory: str, name: str) -> str:
    """在目录中查找文件（不区分大小写），返回实际文件名"""
    if not os.path.isdir(directory):
        return ""
    lower = name.lower()
    for f in os.listdir(directory):
        if f.lower() == lower and os.path.isfile(os.path.join(directory, f)):
            return f
    return ""


@router.post("/monitor/upload-scene", response_model=SceneResponse)
async def upload_scene(file: UploadFile = File(...), scene_id: str = "scene1"):
    """
    上传 source.mp4，自动检测同目录的 bev.gif / main.mp4 并返回 URL。
    """
    if not file.filename or not file.filename.lower().endswith(('.mp4', '.mov', '.avi', '.mkv', '.webm')):
        raise HTTPException(status_code=400, detail="仅支持视频文件")

    scene_dir = os.path.join(SCENE_ROOT, scene_id)
    os.makedirs(scene_dir, exist_ok=True)

    # 保存上传文件为 source.mp4
    ext = file.filename.rsplit(".", 1)[-1]
    try:
        content = await file.read()
        with open(os.path.join(scene_dir, f"source.{ext}"), "wb") as f:
            f.write(content)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"文件保存失败: {e}")

    # 查找配套文件
    bev_file = _find_in_dir(scene_dir, "bev.gif") or _find_in_dir(scene_dir, "bev.mp4")
    main_file = _find_in_dir(scene_dir, "main.mp4")

    bev_url = f"/uploads/scene/{scene_id}/{bev_file}" if bev_file else ""
    main_url = f"/uploads/scene/{scene_id}/{main_file}" if main_file else ""

    return SceneResponse(
        scene_id=scene_id,
        source_url=f"/uploads/scene/{scene_id}/source.{ext}",
        bev_url=bev_url,
        main_url=main_url,
        has_bev=bool(bev_file),
        has_main=bool(main_file),
    )
